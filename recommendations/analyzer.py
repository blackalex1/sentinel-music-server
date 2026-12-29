import os
import time
import threading
import concurrent.futures
from typing import Dict, Any, Optional, Set
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy import func, or_, case

from database.models import Track
from database.db import SessionLocal
from database.mood import build_mood_conditions
from database.vector_index import sync_track_embedding_vec
from recommendations.embeddings import (
    extract_audio_features,
    serialize_vector,
    invalidate_centroid_cache,
)
from recommendations.loudness import measure_track_loudness


def _is_track_fully_analyzed(track: Track) -> bool:
    """Проверяет полноту всех 6 анализируемых полей и отсутствие зафиксированной ошибки."""
    return (
        track.analysis_error is None
        and track.bpm is not None
        and track.energy is not None
        and track.valence is not None
        and track.danceability is not None
        and track.loudness_lufs is not None
        and bool(track.embedding_json)
    )


class LibraryAnalyzer:
    """
    Фоновый воркер для полнотрекового психоакустического анализа фонотеки:
    - Извлекает BPM, Energy, Valence, Danceability, 16D-эмбеддинг и EBU R128 громкость
    - Не подставляет фейковые заглушки при сбое: фиксирует ошибку в БД
    - Выполняет параллельный анализ с безопасным перезапуском и инвалидацией кэша
    """

    def __init__(self, session_factory=SessionLocal):
        self.session_factory = session_factory
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._run_id: int = 0
        self._failed_track_ids: Set[int] = set()
        self._active_jobs: Dict[int, str] = {}

        self.max_workers = min(4, max(1, (os.cpu_count() or 2) - 1))
        self.is_running = False
        self.total_tracks = 0
        self.analyzed_count = 0
        self.current_track: Optional[str] = None
        self.errors_count = 0
        self.last_started_at: Optional[float] = None
        self.last_completed_at: Optional[float] = None

    def start_analysis(self, batch_size: int = 25, max_workers: Optional[int] = None) -> bool:
        """Запускает фоновый анализ треков, у которых еще не рассчитаны характеристики."""
        with self._lock:
            if self.is_running:
                return False
            self._run_id += 1
            run_id = self._run_id
            self.is_running = True
            self.analyzed_count = 0
            self.errors_count = 0
            self._stop_event.clear()
            self._failed_track_ids.clear()
            self._active_jobs.clear()
            if max_workers is not None and max_workers > 0:
                self.max_workers = max_workers
            else:
                self.max_workers = min(4, max(1, (os.cpu_count() or 2) - 1))
            self.last_started_at = time.time()

        self._thread = threading.Thread(
            target=self._worker_loop,
            args=(batch_size, run_id),
            name=f"LibraryAnalyzerWorker-{run_id}",
            daemon=True,
        )
        self._thread.start()
        print(f"[Analyzer] Фоновый анализ фонотеки запущен (воркеров: {self.max_workers})...")
        return True

    def stop_analysis(self):
        """Останавливает фоновый анализ."""
        self._stop_event.set()
        with self._lock:
            was_active = self.is_running or (self._thread is not None and self._thread.is_alive())
            self._run_id += 1
            self.is_running = False
            self._active_jobs.clear()
            thread = self._thread
            self._thread = None
        if thread and thread.is_alive():
            thread.join(timeout=3.0)
        if was_active:
            print("[Analyzer] Фоновый анализ остановлен.")

    def _apply_audio_features(self, track: Track) -> bool:
        """
        Извлекает психоакустические признаки и EBU R128 громкость без скрытых заглушек.
        Возвращает True, если все нужные поля заполнены валидно, и False при ошибке.
        """
        file_path = track.file_path
        if not file_path or not os.path.exists(file_path):
            track.analysis_error = "missing_file"
            return False

        err_reason: Optional[str] = None
        needs_features = (
            track.bpm is None
            or track.energy is None
            or track.valence is None
            or track.danceability is None
            or not track.embedding_json
        )
        if needs_features:
            try:
                features = extract_audio_features(file_path)
                track.apply_audio_features(features, serialize_vector(features["vector"]))
            except Exception as fe:
                err_reason = f"features:{str(fe)[:160]}"
                print(f"[Analyzer] Ошибка извлечения признаков {file_path}: {fe}")

        if track.loudness_lufs is None and err_reason is None:
            try:
                loudness = measure_track_loudness(file_path)
                if loudness:
                    track.apply_loudness(
                        loudness["loudness_lufs"],
                        loudness["gain_db"],
                        loudness["peak_db"],
                    )
                else:
                    err_reason = "loudness_failed"
            except Exception as le:
                err_reason = f"loudness:{str(le)[:160]}"
                print(f"[Analyzer] Ошибка замера громкости {file_path}: {le}")

        if err_reason is not None:
            track.analysis_error = err_reason
            return False

        track.analysis_error = None
        return True

    def _process_single_track(self, track_id: int) -> bool:
        """Обрабатывает один трек с немедленной фиксацией в БД."""
        if self._stop_event.is_set():
            return False

        db: Session = self.session_factory()
        try:
            track = db.query(Track).filter(Track.id == track_id).first()
            if not track:
                return False

            label = f"{track.artist} - {track.title}"
            with self._lock:
                self._active_jobs[track_id] = label
                self.current_track = label

            self._apply_audio_features(track)
            if self._stop_event.is_set():
                db.rollback()
                with self._lock:
                    self._active_jobs.pop(track_id, None)
                return False

            db.flush()
            if track.embedding_json:
                sync_track_embedding_vec(db, track)
            db.commit()

            succeeded = _is_track_fully_analyzed(track)
            with self._lock:
                if succeeded:
                    self.analyzed_count += 1
                else:
                    self.errors_count += 1
                    self._failed_track_ids.add(track_id)
                self._active_jobs.pop(track_id, None)
            return succeeded
        except StaleDataError:
            db.rollback()
            with self._lock:
                self._active_jobs.pop(track_id, None)
            return False
        except Exception as e:
            db.rollback()
            with self._lock:
                self.errors_count += 1
                self._failed_track_ids.add(track_id)
                self._active_jobs.pop(track_id, None)
            print(f"[Analyzer Error]: Не удалось зафиксировать трек #{track_id}: {e}")
            return False
        finally:
            db.close()

    def _worker_loop(self, batch_size: int, run_id: int):
        try:
            while not self._stop_event.is_set():
                with self._lock:
                    if self._run_id != run_id:
                        break
                    failed = set(self._failed_track_ids)

                with self.session_factory() as db:
                    query = db.query(Track.id).filter(
                        Track.analysis_error.is_(None),
                        or_(
                            Track.bpm.is_(None),
                            Track.energy.is_(None),
                            Track.valence.is_(None),
                            Track.danceability.is_(None),
                            Track.loudness_lufs.is_(None),
                            Track.embedding_json.is_(None),
                        ),
                    )
                    if failed:
                        query = query.filter(~Track.id.in_(failed))

                    track_ids = [row[0] for row in query.order_by(Track.id.asc()).limit(batch_size).all()]

                if not track_ids:
                    invalidate_centroid_cache()
                    with self._lock:
                        if self._run_id == run_id:
                            self.is_running = False
                            self.last_completed_at = time.time()
                            self.current_track = None
                            self._active_jobs.clear()
                    print("[Analyzer] Анализ фонотеки завершен!")
                    break

                any_updated = False
                with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                    futures = {executor.submit(self._process_single_track, tid): tid for tid in track_ids}
                    for future in concurrent.futures.as_completed(futures):
                        if self._stop_event.is_set():
                            executor.shutdown(wait=False, cancel_futures=True)
                            break
                        try:
                            if future.result():
                                any_updated = True
                        except Exception as fe:
                            tid = futures[future]
                            print(f"[Analyzer Error]: Непредвиденная ошибка воркера для трека #{tid}: {fe}")

                if any_updated:
                    invalidate_centroid_cache()

                self._stop_event.wait(0.01)

        finally:
            with self._lock:
                if self._run_id == run_id:
                    self.is_running = False
                    self.current_track = None
                    self._active_jobs.clear()

    def analyze_single_track(self, track_id: int, db: Session) -> Optional[Track]:
        """Анализирует один трек и сохраняет характеристики и громкость в БД."""
        track = db.query(Track).filter(Track.id == track_id).first()
        if not track:
            return None

        try:
            self._apply_audio_features(track)
            db.flush()
            if track.embedding_json:
                sync_track_embedding_vec(db, track)
            db.commit()
            db.refresh(track)
            if _is_track_fully_analyzed(track):
                invalidate_centroid_cache()
            return track
        except StaleDataError:
            db.rollback()
            return None
        except Exception as e:
            db.rollback()
            print(f"[Analyzer] Ошибка при анализе трека #{track_id}: {e}")
            return None

    def reset_analysis_metrics(self, db: Session) -> int:
        """Сбрасывает рассчитанные психоакустические метрики, pgvector и статусы ошибок перед полным переанализом."""
        from sqlalchemy import text
        from database.vector_index import is_pgvector_active

        updated = db.query(Track).update(
            {
                Track.bpm: None,
                Track.energy: None,
                Track.valence: None,
                Track.danceability: None,
                Track.embedding_json: None,
                Track.loudness_lufs: None,
                Track.gain_db: None,
                Track.peak_db: None,
                Track.analysis_error: None,
            },
            synchronize_session=False,
        )
        if is_pgvector_active(db):
            db.execute(text("UPDATE tracks SET embedding_vec = NULL"))
        db.commit()
        invalidate_centroid_cache()
        return int(updated or 0)

    def get_status(self, db: Session) -> Dict[str, Any]:
        """Возвращает актуальный статус анализа и распределение фонотеки по настроениям."""
        mood_conds = build_mood_conditions()
        analyzed_cond = (
            Track.analysis_error.is_(None)
            & Track.bpm.is_not(None)
            & Track.energy.is_not(None)
            & Track.valence.is_not(None)
            & Track.danceability.is_not(None)
            & Track.loudness_lufs.is_not(None)
            & Track.embedding_json.is_not(None)
        )

        row = (
            db.query(
                func.count(Track.id).label("total"),
                func.count(case((analyzed_cond, Track.id))).label("analyzed"),
                func.count(case((Track.analysis_error.is_not(None), Track.id))).label("db_errors"),
                func.count(case((mood_conds["energy"], Track.id))).label("energy"),
                func.count(case((mood_conds["chill"], Track.id))).label("chill"),
                func.count(case((mood_conds["happy"], Track.id))).label("happy"),
                func.count(case((mood_conds["sad"], Track.id))).label("sad"),
            )
            .filter(Track.is_discovery == False)
            .first()
        )

        total = row.total if row else 0
        analyzed = row.analyzed if row else 0
        db_errors = row.db_errors if row else 0
        unanalyzed = max(0, total - analyzed)
        energy_count = row.energy if row else 0
        chill_count = row.chill if row else 0
        happy_count = row.happy if row else 0
        sad_count = row.sad if row else 0

        with self._lock:
            running = self.is_running
            current = self.current_track
            active_jobs = list(self._active_jobs.values())
            errors = max(self.errors_count, int(db_errors))
            workers = self.max_workers if running else 0

        progress_pct = round((analyzed / total * 100.0), 1) if total > 0 else 100.0

        return {
            "is_running": running,
            "total_tracks": total,
            "analyzed_tracks": analyzed,
            "unanalyzed_tracks": unanalyzed,
            "progress_percent": progress_pct,
            "current_track": current,
            "current_tracks": active_jobs,
            "active_workers": workers,
            "errors_count": errors,
            "moods": {
                "energy": energy_count,
                "chill": chill_count,
                "happy": happy_count,
                "sad": sad_count,
            },
        }


library_analyzer = LibraryAnalyzer(session_factory=SessionLocal)
