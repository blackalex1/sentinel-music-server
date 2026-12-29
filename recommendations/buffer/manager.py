import os
import time
import shutil
import threading
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional, Callable
from sqlalchemy.orm import Session

from database.models import Track, UserReaction
from core.config import get_music_dir
from recommendations.buffer.constants import (
    BUFFER_SUBDIR,
    TARGET_BUFFER_SIZE,
    RETENTION_DAYS,
    HISTORY_FILENAME,
    SAVED_DISCOVERIES_DIRNAME,
    safe_print
)
from recommendations.buffer.history import BufferHistory
from recommendations.buffer.cleaner import BufferCleaner
from recommendations.buffer.refiller import BufferRefiller


class DiscoveryBufferManager:
    """
    Координатор автономного буфера Потока:
    - В фоне держит 2-3 готовых трека (FLAC/MP3) в буферной папке discovery_buffer.
    - Треки стартуют в Потоке мгновенно и играют на 100% длительности.
    - Ведет на диске постоянный stream_history.json со всей историей треков в потоке.
    - При лайке (❤️) трек переносится в постоянную фонотеку навсегда и запрашивается поиск HQ/Lossless версии.
    - Нелайкнутые треки автоматически удаляются с диска и из БД через 3 дня (TTL).
    - Журнал stream_history.json сохраняется навсегда.
    """

    BUFFER_SUBDIR = BUFFER_SUBDIR
    TARGET_BUFFER_SIZE = TARGET_BUFFER_SIZE
    RETENTION_DAYS = RETENTION_DAYS
    HISTORY_FILENAME = HISTORY_FILENAME

    def __init__(self, music_dir: Optional[str] = None, session_factory=None):
        self.music_dir = os.path.abspath(music_dir or get_music_dir())
        self.buffer_dir = os.path.join(self.music_dir, self.BUFFER_SUBDIR)
        self._session_factory = session_factory
        self._stream_hooks: Dict[str, Any] = {}
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        self.history = BufferHistory(buffer_dir=self.buffer_dir, lock=self._lock)
        self.cleaner = BufferCleaner()
        self.refiller = BufferRefiller(lock=self._lock)

    def configure_stream_hooks(
        self,
        is_streaming_fn: Callable[[int], bool],
        schedule_removal_fn: Optional[Callable[..., None]] = None
    ):
        """Регистрирует внешние обработчики активных потоков для безопасного удаления файлов."""
        self._stream_hooks["is_streaming"] = is_streaming_fn
        self._stream_hooks["schedule_removal"] = schedule_removal_fn

    def ensure_session_factory(self, session_factory):
        """Устанавливает фабрику сессий БД для фонового воркера и дозагрузки."""
        if session_factory is not None:
            self._session_factory = session_factory

    def history_exists(self) -> bool:
        """Проверяет наличие файла истории буфера на диске."""
        return self.history.exists()

    def get_status(self, db: Session) -> Dict[str, Any]:
        """Синхронизирует буфер и возвращает сводный статус для API."""
        self.sync_buffer_files(db)
        records = self.load_history()

        buffered = sum(1 for r in records if r.get("status") == "buffered")
        played = sum(1 for r in records if r.get("status") == "played")
        saved = sum(1 for r in records if r.get("status") == "saved_permanent" or r.get("liked") is True)
        expired = sum(1 for r in records if r.get("status") == "expired_deleted")

        return {
            "target_buffer_size": self.TARGET_BUFFER_SIZE,
            "retention_days": self.RETENTION_DAYS,
            "counts": {
                "buffered_ready": buffered,
                "played": played,
                "saved_permanent": saved,
                "expired_deleted": expired,
                "total_history": len(records)
            },
            "history_file": self.history.get_history_filename()
        }

    @property
    def is_refilling(self) -> bool:
        return self.refiller.is_refilling

    def _ensure_dir(self):
        """Создает буферную директорию и при необходимости мигрирует устаревший файл истории."""
        self.history._ensure_dir()

    def load_history(self) -> List[Dict[str, Any]]:
        """Загружает журнал треков Потока из JSON-файла на диске."""
        return self.history.load_history()

    def save_history(self, records: List[Dict[str, Any]]):
        """Атомарно сохраняет журнал треков Потока в JSON на диск."""
        self.history.save_history(records)

    def sync_buffer_files(self, db: Session):
        """
        Сканирует буферную папку и связывает скачанные файлы с базой данных и журналом.
        """
        with self._lock:
            self.cleaner.sync_buffer_files(
                db=db,
                history=self.history,
                buffer_subdir=self.BUFFER_SUBDIR,
                retention_days=self.RETENTION_DAYS
            )

    def get_next_buffered_track(self, db: Session, mood: Optional[str] = None, user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """
        Возвращает следующий готовый к воспроизведению трек из автономного буфера.
        Трек играет мгновенно на 100% длительности без ожидания сети.
        """
        self.sync_buffer_files(db)
        records = self.load_history()

        # Исключаем дизлайкнутые (изолированно по user_id при наличии)
        disliked_q = db.query(UserReaction.track_id).filter(UserReaction.is_disliked == True)
        if user_id is not None:
            disliked_q = disliked_q.filter(UserReaction.user_id == user_id)
        disliked_ids = {r.track_id for r in disliked_q.all()}

        # Кандидаты со статусом 'buffered' (готовы к воспроизведению)
        candidates = [
            r for r in records
            if r.get("status") == "buffered"
            and r.get("track_id") not in disliked_ids
            and r.get("file_path")
            and os.path.exists(r.get("file_path"))
        ]

        if not candidates:
            return None

        # Пакетная загрузка метаданных кандидатов из БД (без N+1 запросов)
        cand_ids = [r.get("track_id") for r in candidates if r.get("track_id") is not None]
        tracks_by_id = {
            t.id: t
            for t in db.query(Track).filter(Track.id.in_(cand_ids)).all()
        } if cand_ids else {}

        chosen_rec = None
        chosen_track = None
        if mood and mood not in ("default", "all"):
            from recommendations.mood import classify_track_moods
            for cand_rec in candidates:
                t = tracks_by_id.get(cand_rec.get("track_id"))
                if t and mood in classify_track_moods(t):
                    chosen_rec = cand_rec
                    chosen_track = t
                    break
            if not chosen_rec:
                return None
        else:
            for cand_rec in candidates:
                t = tracks_by_id.get(cand_rec.get("track_id"))
                if t:
                    chosen_rec = cand_rec
                    chosen_track = t
                    break

        if not chosen_track:
            return None

        track = chosen_track

        # Переводим статус в 'played' под блокировкой (reload чтобы не потерять параллельные правки)
        from datetime import timezone
        with self._lock:
            fresh_records = self.load_history()
            chosen_key = chosen_rec.get("track_id")
            for rec in fresh_records:
                if rec.get("track_id") == chosen_key and rec.get("status") == "buffered":
                    rec["status"] = "played"
                    rec["played_in_stream_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                    break
            self.save_history(fresh_records)

        # Запускаем фоновую дозагрузку буфера до TARGET_BUFFER_SIZE (по умолчанию 10 треков)
        if self._session_factory:
            self.trigger_background_refill()

        return track.to_discovery_dict()

    def handle_user_reaction(
        self,
        track_id: int,
        is_like: bool = False,
        is_disliked: bool = False,
        db: Session = None,
        user_id: Optional[int] = None,
        is_admin: bool = True,
    ) -> bool:
        """
        Обрабатывает лайк / дизлайк с учетом изоляции пользователей:
        - При лайке (❤️) трек закрепляется в постоянной коллекции фонотеки навсегда (is_discovery=False).
        - При дизлайке (💔) в многопользовательской среде файл/трек удаляется только если трек
          остаётся временным, пользователь имеет права и нет лайков от других пользователей;
          иначе скрывается персональной реакцией UserReaction.
        - При снятии лайка/дизлайка файл НЕ удаляется.
        """
        with self._lock:
            records = self.load_history()
            target_rec = None
            for r in records:
                if r.get("track_id") == track_id:
                    target_rec = r
                    break

            if not target_rec:
                return False

            if is_like:
                target_rec["liked"] = True
                target_rec["liked_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                target_rec["status"] = "saved_permanent"

                # Опционально перемещаем файл из discovery_buffer в основную папку фонотеки
                old_path = target_rec.get("file_path")
                is_in_buffer = bool(old_path and self.BUFFER_SUBDIR.lower() in {p.lower() for p in Path(old_path).parts[:-1]})
                if old_path and os.path.exists(old_path) and is_in_buffer:
                    try:
                        fav_dir = os.path.join(self.music_dir, SAVED_DISCOVERIES_DIRNAME)
                        os.makedirs(fav_dir, exist_ok=True)
                        filename = os.path.basename(old_path)
                        new_path = os.path.join(fav_dir, filename)
                        if os.path.exists(new_path) and os.path.abspath(old_path) != os.path.abspath(new_path):
                            stem, ext = os.path.splitext(filename)
                            new_path = os.path.join(fav_dir, f"{stem}_{track_id}{ext}")

                        is_streaming_fn = self._stream_hooks.get("is_streaming")
                        schedule_removal_fn = self._stream_hooks.get("schedule_removal")
                        if is_streaming_fn and is_streaming_fn(track_id):
                            shutil.copy2(old_path, new_path)
                            if schedule_removal_fn:
                                schedule_removal_fn(old_path, delay_seconds=300, track_id=track_id)
                        else:
                            try:
                                shutil.move(old_path, new_path)
                            except (PermissionError, OSError):
                                shutil.copy2(old_path, new_path)
                                if schedule_removal_fn:
                                    schedule_removal_fn(old_path, delay_seconds=300, track_id=track_id)

                        old_lrc = os.path.splitext(old_path)[0] + ".lrc"
                        if os.path.exists(old_lrc):
                            new_lrc = os.path.splitext(new_path)[0] + ".lrc"
                            try:
                                shutil.copy2(old_lrc, new_lrc)
                            except Exception:
                                pass

                        target_rec["file_path"] = new_path
                        if db:
                            track = db.query(Track).filter(Track.id == track_id).first()
                            if track:
                                track.file_path = new_path
                                track.is_discovery = False
                                db.commit()
                        safe_print(f"[DiscoveryBuffer] [❤️] Трек {target_rec.get('artist')} - {target_rec.get('title')} навсегда перенесен в основную фонотеку: {new_path}")
                    except Exception as me:
                        safe_print(f"[DiscoveryBuffer] Ошибка перемещения файла: {me}")
                elif db:
                    track = db.query(Track).filter(Track.id == track_id).first()
                    if track:
                        track.is_discovery = False
                        db.commit()

                # Закрепляем лайк в таблице UserReaction базы данных строго для текущего user_id
                if db:
                    rx_q = db.query(UserReaction).filter(UserReaction.track_id == track_id)
                    if user_id is not None:
                        rx_q = rx_q.filter(UserReaction.user_id == user_id)
                    else:
                        rx_q = rx_q.filter(UserReaction.user_id.is_(None))
                    reaction = rx_q.first()
                    if not reaction:
                        db.add(UserReaction(user_id=user_id, track_id=track_id, is_liked=True, is_disliked=False))
                    else:
                        reaction.is_liked = True
                        reaction.is_disliked = False
                    db.commit()

                self.save_history(records)

                # Запускаем фоновый апгрейд качества трека по лайку через модули импорта
                self.trigger_background_upgrade(
                    track_id=track_id,
                    artist=target_rec.get("artist"),
                    title=target_rec.get("title")
                )
                return True

            elif is_disliked:
                other_liked = False
                if db and user_id is not None:
                    other_liked = (
                        db.query(UserReaction.id)
                        .filter(
                            UserReaction.track_id == track_id,
                            UserReaction.is_liked == True,
                            UserReaction.user_id != user_id,
                        )
                        .first()
                        is not None
                    )
                can_delete_globally = (user_id is None) or (is_admin and not other_liked and target_rec.get("status") != "saved_permanent")
                if not can_delete_globally:
                    safe_print(f"[DiscoveryBuffer] [💔] Дизлайк пользователя #{user_id} учтен персонально без глобального удаления трека #{track_id}.")
                    return False

                # При дизлайке удаляем трек только если это безопасно для остальных пользователей
                old_path = target_rec.get("file_path")
                if old_path and os.path.exists(old_path):
                    try:
                        os.remove(old_path)
                    except Exception:
                        pass
                if db:
                    track = db.query(Track).filter(Track.id == track_id).first()
                    if track:
                        try:
                            db.delete(track)
                            db.commit()
                        except Exception as de:
                            db.rollback()
                            safe_print(f"[DiscoveryBuffer] Ошибка удаления трека {track_id} из БД: {de}")

                target_rec["status"] = "disliked_deleted"
                target_rec["deleted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self.save_history(records)
                safe_print(f"[DiscoveryBuffer] [💔] Трек {target_rec.get('artist')} - {target_rec.get('title')} удален из буфера по дизлайку.")
                return True

            else:
                # Снятие лайка или дизлайка — не удаляем файл и запись
                target_rec["liked"] = False
                self.save_history(records)
                safe_print(f"[DiscoveryBuffer] Реакция снята для трека {target_rec.get('artist')} - {target_rec.get('title')}.")
                return True

    def handle_track_deletion(self, track_id: int):
        """
        Обновляет статус трека в истории потока (stream_history.json) при ручном удалении пользователем.
        """
        self.history.handle_track_deletion(track_id)

    def update_track_path(self, track_id: int, new_path: str):
        """
        Обновляет путь к файлу трека в stream_history.json при его перемещении или апгрейде качества.
        """
        self.history.update_track_path(track_id, new_path)

    def cleanup_expired_tracks(self, db: Session) -> int:
        """
        Проверяет срок жизни нелайкнутых треков (TTL = 3 дня).
        Удаляет файл с диска и запись из БД, но сохраняет метаданные в журнале навсегда.
        """
        with self._lock:
            return self.cleaner.cleanup_expired_tracks(
                db,
                self.history,
                is_streaming_fn=self._stream_hooks.get("is_streaming")
            )

    def refill_buffer(self, db: Session):
        """
        Проверяет наполненность буфера и докачивает до TARGET_BUFFER_SIZE (2-3 трека).
        """
        self.refiller.refill_buffer(
            db=db,
            history=self.history,
            buffer_subdir=self.BUFFER_SUBDIR,
            target_size=self.TARGET_BUFFER_SIZE,
            sync_callback=self.sync_buffer_files
        )

    def trigger_background_refill(self):
        """Запускает дозаполнение буфера в отдельном фоновом потоке."""
        self.refiller.trigger_background_refill(
            session_factory=self._session_factory,
            refill_fn=self.refill_buffer
        )

    def trigger_background_upgrade(self, track_id: int, artist: Optional[str], title: Optional[str]):
        """
        Фоновый поиск и апгрейд качества трека по лайку через подключенные модули.
        """
        self.refiller.trigger_background_upgrade(
            track_id=track_id,
            artist=artist,
            title=title,
            destination=SAVED_DISCOVERIES_DIRNAME
        )

    def backfill_main_folder_likes(self, db: Session) -> int:
        """
        Проставляет статус 'лайкнуто' (is_liked=True) по умолчанию для всех треков,
        находящихся в основной папке фонотеки (вне временного discovery_buffer).
        """
        return self.cleaner.backfill_main_folder_likes(db, self.BUFFER_SUBDIR)

    def start_worker(self):
        """Запускает периодический фоновый цикл очистки устаревших треков и синхронизации."""
        if self._worker_thread and self._worker_thread.is_alive():
            return

        self._stop_event.clear()

        def _loop():
            # При запуске сервера единоразово проставляем лайки для всех треков основной папки
            if self._session_factory:
                try:
                    with self._session_factory() as db:
                        self.backfill_main_folder_likes(db)
                except Exception as be:
                    safe_print(f"[DiscoveryBuffer] Ошибка первичного авто-лайка фонотеки: {be}")

            while not self._stop_event.is_set():
                if self._session_factory:
                    try:
                        db = self._session_factory()
                        try:
                            self.cleanup_expired_tracks(db)
                            self.sync_buffer_files(db)
                        finally:
                            db.close()
                    except Exception as e:
                        safe_print(f"[DiscoveryBufferWorker Error]: {e}")

                # Проверка каждые 60 секунд
                for _ in range(60):
                    if self._stop_event.is_set():
                        break
                    time.sleep(1)

        self._worker_thread = threading.Thread(target=_loop, daemon=True, name="DiscoveryBufferJanitor")
        self._worker_thread.start()
        safe_print("[DiscoveryBuffer] Фоновый воркер очистки и синхронизации буфера запущен.")

    def stop_worker(self):
        """Останавливает фоновый воркер."""
        self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)


# Глобальный синглтон менеджера буфера открытий
discovery_buffer_manager = DiscoveryBufferManager()
