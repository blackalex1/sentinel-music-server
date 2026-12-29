import os
import logging
from typing import Optional, List, Union
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

logger = logging.getLogger("sentinel.stream")

from database.db import get_db, SessionLocal
from database.models import User, UserReaction, Track, PlayHistory, apply_user_reactions_to_tracks
from recommendations.vibe_engine import VibeEngine
from recommendations.analyzer import library_analyzer
from recommendations.discovery import discovery_engine
from recommendations.embeddings import invalidate_centroid_cache
from plugin_system.manager import plugin_manager
from api.deps import get_current_user, get_current_admin_user

router = APIRouter(tags=["Поток и Реакции"])


class PlaybackEventRequest(BaseModel):
    track_id: int
    listened_duration: float = 0.0
    completed: bool = False
    skipped: bool = False
    tz_offset_minutes: Optional[int] = None
    skipped_artists: Optional[Union[List[str], str]] = None
    consecutive_count: Optional[int] = None


@router.get("/stream/next")
def get_next_stream_track(
    current_track_id: Optional[int] = None,
    mood: Optional[str] = Query("default", description="Настроение: default, energy, chill, happy, sad"),
    mood_energy: Optional[float] = Query(None, description="Обратная совместимость: 0.0 - 1.0"),
    recent_ids: Optional[str] = Query(None, description="Список недавних ID через запятую: 1,2,3"),
    discovery_ratio: float = Query(0.2, ge=0.0, le=1.0, description="Частота новых треков: 0.0 - 1.0"),
    consecutive_artist: Optional[str] = Query(None, description="Имя артиста текущего трека"),
    consecutive_count: int = Query(0, ge=0, description="Сколько раз подряд играл этот артист"),
    skipped_artists: Optional[str] = Query(None, description="Список артистов с недавними скипами через запятую"),
    tz_offset_minutes: int = Query(0, description="Смещение часового пояса клиента в минутах"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Возвращает следующий трек для бесконечного умного потока «Поток».
    Поддерживает ранжирование по настроению, времени суток (Dayparting), темпу,
    исключение повторов, штрафы за пропуск (Skip Penalty) и управляемую частоту открытий.
    """
    parsed_recent_ids: List[int] = []
    if recent_ids:
        try:
            parsed_recent_ids = [int(i.strip()) for i in recent_ids.split(",") if i.strip().isdigit()]
        except Exception:
            parsed_recent_ids = []

    parsed_skipped_artists: List[str] = []
    if skipped_artists:
        parsed_skipped_artists = [a.strip() for a in skipped_artists.split(",") if a.strip()]

    engine = VibeEngine(db, session_factory=SessionLocal, user_id=current_user.id)
    next_track = engine.get_next_vibe_track(
        current_track_id=current_track_id,
        recent_track_ids=parsed_recent_ids,
        mood=mood,
        mood_energy=mood_energy,
        discovery_ratio=discovery_ratio,
        consecutive_artist=consecutive_artist,
        consecutive_count=consecutive_count,
        skipped_artists=parsed_skipped_artists,
        tz_offset_minutes=tz_offset_minutes
    )

    if not next_track:
        if discovery_ratio >= 1.0:
            raise HTTPException(status_code=404, detail="Нет доступных новых треков из интернета. Проверьте подключение к сети.")
        raise HTTPException(status_code=404, detail="Нет доступных треков для Потока")

    if isinstance(next_track, Track):
        apply_user_reactions_to_tracks(db, [next_track], current_user.id)

    return next_track


@router.post("/stream/playback-event")
def log_playback_event(
    payload: PlaybackEventRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Фиксирует событие воспроизведения (дослушивание, скип, прогресс) для аналитики и рекомендаций."""
    track = db.query(Track).filter(Track.id == payload.track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден")

    ph = PlayHistory(
        user_id=current_user.id,
        track_id=payload.track_id,
        listened_duration=max(0.0, float(payload.listened_duration)),
        completed=bool(payload.completed),
        skipped=bool(payload.skipped)
    )
    db.add(ph)
    db.commit()
    invalidate_centroid_cache()
    return {
        "status": "recorded",
        "track_id": payload.track_id,
        "completed": ph.completed,
        "skipped": ph.skipped
    }


@router.get("/stream/analytics/status")
def get_analytics_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Возвращает текущий прогресс психоакустического анализа фонотеки и распределение настроений."""
    return library_analyzer.get_status(db)


@router.post("/stream/analytics/start")
def start_analytics(
    max_workers: Optional[int] = None,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Запускает фоновый расчет характеристик (BPM, Energy, Valence) для всех неразмеченных треков (требуются права администратора)."""
    started = library_analyzer.start_analysis(max_workers=max_workers)
    return {
        "status": "ok" if started else "already_running",
        "details": library_analyzer.get_status(db)
    }


@router.post("/stream/analytics/stop")
def stop_analytics(
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Останавливает фоновый анализ (требуются права администратора)."""
    library_analyzer.stop_analysis()
    return {"status": "stopped", "details": library_analyzer.get_status(db)}


class TrackImportRequest(BaseModel):
    artist: str
    title: str


@router.get("/stream/discovery/candidates")
def get_discovery_candidates(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Возвращает список актуальных рекомендаций и открытий из музыкального графа."""
    seeds = discovery_engine.get_seed_artists(db, user_id=current_user.id)
    total_cached, candidates = discovery_engine.get_cached_candidates_snapshot(15, user_id=current_user.id)
    return {
        "seed_artists": seeds,
        "cached_candidates_count": total_cached,
        "candidates": candidates
    }


@router.post("/stream/discovery/import")
async def import_discovery_track(
    payload: TrackImportRequest,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """
    Запускает поиск и фоновую загрузку трека в фонотеку через активные модули импорта (требуются права администратора).
    """
    success = await plugin_manager.request_track_import(payload.artist, payload.title)
    return {
        "status": "queued" if success else "not_found",
        "artist": payload.artist,
        "title": payload.title,
        "message": "Трек найден и поставлен в очередь фоновой загрузки" if success else "Трек не найден у доступных источников импорта"
    }


@router.post("/reaction/{track_id}")
async def set_reaction(
    track_id: int,
    is_like: bool,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Установка лайка/дизлайка для трека.
    Обучает персональный профиль рекомендаций и оповещает подключенные плагины.
    """
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден")

    reaction = (
        db.query(UserReaction)
        .filter(UserReaction.track_id == track_id, UserReaction.user_id == current_user.id)
        .first()
    )
    if not reaction:
        reaction = UserReaction(
            user_id=current_user.id,
            track_id=track_id,
            is_liked=False,
            is_disliked=False,
        )
        db.add(reaction)

    if is_like:
        reaction.is_liked = not reaction.is_liked
        reaction.is_disliked = False
    else:
        reaction.is_disliked = not reaction.is_disliked
        reaction.is_liked = False

    db.commit()
    invalidate_centroid_cache()

    # Оповещаем все зарегистрированные плагины
    await plugin_manager.notify_reaction(track_id, reaction.is_liked, reaction.is_disliked)

    # Синхронизируем реакцию со всеми активными удаленными устройствами в Sentinel Connect
    try:
        from api.remote import remote_manager
        await remote_manager.sync_track_reaction(current_user.id, track_id, reaction.is_liked, reaction.is_disliked)
    except Exception as e:
        logger.debug(f"[Stream] Ошибка синхронизации реакции в Sentinel Connect: {e}")

    # Если это трек из буфера Потока, закрепляем в фонотеке при лайке или удаляем при дизлайке (с учетом прав)
    from recommendations.buffer_manager import discovery_buffer_manager
    saved_permanent = discovery_buffer_manager.handle_user_reaction(
        track_id,
        is_like=reaction.is_liked,
        is_disliked=reaction.is_disliked,
        db=db,
        user_id=current_user.id,
        is_admin=bool(current_user.is_admin),
    )

    return {
        "status": "ok",
        "is_liked": reaction.is_liked,
        "is_disliked": reaction.is_disliked,
        "saved_permanent": saved_permanent
    }


@router.get("/stream/discovery/buffer/history")
def get_stream_buffer_history(
    current_user: User = Depends(get_current_user)
):
    """
    Возвращает постоянный JSON-журнал всех треков, которые когда-либо были в Потоке.
    """
    from recommendations.buffer_manager import discovery_buffer_manager
    return discovery_buffer_manager.load_history()


@router.get("/stream/discovery/buffer/status")
def get_stream_buffer_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Возвращает статус автономного буфера предзагрузки: сколько готово, сколько сыграло, сколько сохранено.
    """
    from recommendations.buffer_manager import discovery_buffer_manager
    return discovery_buffer_manager.get_status(db)


@router.get("/stream/capability")
def get_stream_capability(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Проверяет возможности сервера для работы режима «Поток»:
    - Наличие установленных плагинов скачивания/импорта музыки.
    - Общее количество треков в фонотеке.
    - Доступность фоллбэка на внешние превью-потоки.
    """
    ingestion_plugins = plugin_manager.list_ingestion_plugin_names()

    has_ingestion = len(ingestion_plugins) > 0
    total_tracks = db.query(Track).count()

    return {
        "has_ingestion_plugins": has_ingestion,
        "ingestion_plugins": ingestion_plugins,
        "library_tracks_count": total_tracks,
        "preview_fallback": True,
        "status": "full" if has_ingestion else "preview_mode"
    }
