import time
import asyncio
import threading
import concurrent.futures
from typing import Optional, Callable
from sqlalchemy.orm import Session

from plugin_system.manager import plugin_manager
from recommendations.discovery import discovery_engine
from recommendations.buffer.constants import safe_print
from recommendations.buffer.history import BufferHistory


def _run_coro_sync(coro):
    """Безопасно выполняет корутину синхронно, даже если в потоке уже активен event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class BufferRefiller:
    """
    Отвечает за фоновое пополнение буфера и апгрейд качества треков:
    - Пополнение автономного буфера Потока до TARGET_BUFFER_SIZE (2-3 трека).
    - Фоновый поиск и апгрейд качества трека по лайку через доступные модули импорта.
    """

    def __init__(self, lock: Optional[threading.RLock] = None):
        self._lock = lock or threading.RLock()
        self._is_refilling = False

    @property
    def is_refilling(self) -> bool:
        with self._lock:
            return self._is_refilling

    def refill_buffer(
        self,
        db: Session,
        history: BufferHistory,
        buffer_subdir: str,
        target_size: int,
        sync_callback: Optional[Callable[[Session], None]] = None
    ):
        """
        Проверяет наполненность буфера и докачивает до target_size (2-3 трека).
        """
        with self._lock:
            if self._is_refilling:
                return
            self._is_refilling = True

        try:
            if sync_callback:
                sync_callback(db)

            records = history.load_history()
            buffered_count = sum(1 for r in records if r.get("status") == "buffered")
            needed = target_size - buffered_count

            if needed <= 0:
                return

            # Находим похожих артистов через DiscoveryEngine
            seeds = discovery_engine.get_seed_artists(db)
            candidates = discovery_engine._fetch_candidates_from_network(seeds, db)

            # Собираем список всех названий, которые когда-либо были в Потоке
            history_keys = {
                f"{r.get('artist', '').lower()} - {r.get('title', '').lower()}"
                for r in records
            }

            queued = 0
            for cand in candidates:
                if queued >= needed:
                    break

                artist = (cand.get("artist") or "").strip()
                title = (cand.get("title") or "").strip()
                if not artist or not title:
                    continue
                key = f"{artist.lower()} - {title.lower()}"

                if key in history_keys:
                    continue

                # Отправляем в очередь загрузки без тяжелых P2P источников для экономии места
                success = _run_coro_sync(
                    plugin_manager.request_track_import(
                        artist,
                        title,
                        destination=buffer_subdir,
                        exclude_sources=["slskd", "soulseek"]
                    )
                )

                if success:
                    queued += 1
                    safe_print(f"[DiscoveryBuffer] Предзагрузка MP3 поставлена в очередь (экономия места): {artist} - {title}")
                    time.sleep(2)

        except Exception as e:
            safe_print(f"[DiscoveryBuffer] Ошибка при дозаполнении буфера: {e}")
        finally:
            with self._lock:
                self._is_refilling = False

    def trigger_background_refill(self, session_factory, refill_fn: Callable[[Session], None]):
        """Запускает дозаполнение буфера в отдельном фоновом потоке."""
        if not session_factory:
            return

        def _worker():
            db = session_factory()
            try:
                refill_fn(db)
            finally:
                db.close()

        t = threading.Thread(target=_worker, daemon=True, name="DiscoveryBufferRefiller")
        t.start()

    def trigger_background_upgrade(
        self,
        track_id: int,
        artist: Optional[str],
        title: Optional[str],
        destination: str = "Saved_Discoveries"
    ):
        """
        Фоновый поиск и апгрейд качества трека по лайку:
        Опрашивает зарегистрированные плагины импорта по их приоритетам для поиска наилучшей HQ/Lossless версии в постоянную фонотеку.
        """
        if not artist or not title:
            return

        def _worker():
            try:
                from core.quality import LOSSLESS_FORMATS
                from database.db import SessionLocal
                from database.models import Track

                should_force = False
                with SessionLocal() as check_db:
                    existing = check_db.query(Track).filter(Track.id == track_id).first()
                    if existing:
                        fmt = (existing.audio_format or "").lower()
                        if fmt in LOSSLESS_FORMATS:
                            safe_print(f"[DiscoveryBuffer] [❤️ Upgrade] Трек #{track_id} уже в lossless ({fmt.upper()}), апгрейд не требуется.")
                            return
                        should_force = (existing.bitrate or 0) < 320

                safe_print(f"[DiscoveryBuffer] [❤️ Upgrade] Запуск поиска HQ/Lossless версии для: {artist} - {title}")
                success = _run_coro_sync(
                    plugin_manager.request_track_import(
                        artist=artist,
                        title=title,
                        destination=destination,
                        force_replace=should_force,
                    )
                )
                if success:
                    safe_print(f"[DiscoveryBuffer] [❤️ Upgrade] Трек {artist} - {title} успешно поставлен в очередь загрузки HQ версий")
                    try:
                        import os
                        from core.config import get_music_dir
                        from database.db import SessionLocal
                        from streaming.scanner import scan_single_file
                        from recommendations.embeddings import invalidate_centroid_cache
                        saved_dir = os.path.join(get_music_dir(), destination)
                        if os.path.isdir(saved_dir):
                            with SessionLocal() as sdb:
                                for fname in os.listdir(saved_dir):
                                    fpath = os.path.join(saved_dir, fname)
                                    if os.path.isfile(fpath):
                                        scan_single_file(fpath, sdb)
                            invalidate_centroid_cache()
                    except Exception as se:
                        safe_print(f"[DiscoveryBuffer] Ошибка пост-сканирования апгрейда: {se}")
                else:
                    safe_print(f"[DiscoveryBuffer] [❤️ Upgrade] Альтернативных HQ версий для {artist} - {title} не найдено, сохранена текущая версия из буфера.")
            except Exception as e:
                safe_print(f"[DiscoveryBuffer] Ошибка при фоновом апгрейде трека #{track_id}: {e}")

        t = threading.Thread(target=_worker, daemon=True, name=f"TrackUpgrade_{track_id}")
        t.start()
