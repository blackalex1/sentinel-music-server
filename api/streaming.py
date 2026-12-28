import os
import logging
from fastapi import APIRouter, Depends, HTTPException, Header, Request, Response
from sqlalchemy.orm import Session

from core.config import get_music_dir
from database.db import get_db
from database.models import Track, User
from streaming.streamer import (
    stream_audio_file,
    mark_track_streaming,
    get_active_stream_path
)
from core.security import is_safe_track_file_path
from api.deps import get_media_user

logger = logging.getLogger("sentinel.streaming")

router = APIRouter(tags=["Аудиостриминг"])


@router.get("/stream/{track_id}")
@router.head("/stream/{track_id}", include_in_schema=False)
def stream_track(
    track_id: int,
    request: Request,
    range: str | None = Header(None),
    current_user: User = Depends(get_media_user),
    db: Session = Depends(get_db)
):
    """Потоковый стриминг аудиофайла (FLAC / MP3) с поддержкой перемотки (HTTP 206)."""
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден в фонотеке")

    target_path = track.file_path

    # Если это повторный Range-запрос в рамках уже активного стриминга (буферизация/перемотка),
    # проверяем активный файл сессии (защита от сбоя декодера при фоновом авто-апгрейде качества)
    if range is not None:
        active_path = get_active_stream_path(track.id)
        if active_path and os.path.exists(active_path) and os.path.dirname(active_path) == os.path.dirname(target_path or ""):
            target_path = active_path

    # Самовосстановление пути при перемещении трека между discovery_buffer и Saved_Discoveries
    if not target_path or not os.path.exists(target_path):
        recovered_path = None
        if track.file_path:
            filename = os.path.basename(track.file_path)
            music_dir = get_music_dir()
            candidates = [
                os.path.join(music_dir, "Saved_Discoveries", filename),
                os.path.join(music_dir, "discovery_buffer", filename),
                os.path.join(music_dir, filename),
            ]
            for cand in candidates:
                if os.path.exists(cand) and is_safe_track_file_path(cand):
                    recovered_path = cand
                    break

        if recovered_path:
            track.file_path = recovered_path
            try:
                db.commit()
            except Exception:
                db.rollback()
            target_path = recovered_path
        else:
            logger.warning(
                f"[Stream] Аудиофайл трека #{track_id} ({track.artist} - {track.title}) не найден по пути: {track.file_path}"
            )
            raise HTTPException(
                status_code=404,
                detail="Аудиофайл трека не найден на диске."
            )

    if not is_safe_track_file_path(target_path):
        raise HTTPException(
            status_code=403,
            detail="Доступ к аудиофайлу запрещен (путь находится за пределами фонотеки)"
        )

    # Регистрируем трек как активно воспроизводимый
    mark_track_streaming(track.id, target_path)

    # Определяем MIME-тип по реальному заголовку контейнера (с картой расширений для бесзаголовочных потоков)
    ext = os.path.splitext(target_path)[1].lower()
    mime_by_ext = {
        ".flac": "audio/flac",
        ".ogg": "audio/ogg",
        ".opus": "audio/opus",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".aac": "audio/aac",
    }
    mime_type = mime_by_ext.get(ext, "audio/mpeg")
    try:
        with open(target_path, "rb") as af:
            head = af.read(64)
        if head.startswith(b"fLaC"):
            mime_type = "audio/flac"
        elif len(head) >= 8 and head[4:8] == b"ftyp":
            mime_type = "audio/mp4"
        elif head.startswith(b"OggS"):
            mime_type = "audio/opus" if b"OpusHead" in head else "audio/ogg"
        elif head.startswith(b"RIFF") and len(head) >= 12 and head[8:12] == b"WAVE":
            mime_type = "audio/wav"
        elif head.startswith(b"ID3"):
            mime_type = "audio/mpeg"
    except OSError:
        pass

    gain_db = track.gain_db
    loudness_lufs = track.loudness_lufs
    peak_db = track.peak_db

    # Освобождаем сессию БД перед началом длительной отдачи аудио-потока
    db.close()

    extra_headers = {}
    if gain_db is not None:
        extra_headers["X-Audio-Gain-dB"] = str(gain_db)
    if loudness_lufs is not None:
        extra_headers["X-Audio-Loudness-LUFS"] = str(loudness_lufs)
    if peak_db is not None:
        extra_headers["X-Audio-Peak-dB"] = str(peak_db)
    if extra_headers:
        extra_headers["Access-Control-Expose-Headers"] = "X-Audio-Gain-dB, X-Audio-Loudness-LUFS, X-Audio-Peak-dB"

    if request.method == "HEAD":
        file_size = os.path.getsize(target_path)
        head_headers = {
            "Accept-Ranges": "bytes",
            "Content-Type": mime_type,
            "Content-Length": str(file_size),
            **extra_headers,
        }
        return Response(status_code=200, headers=head_headers)

    return stream_audio_file(target_path, range, mime_type=mime_type, extra_headers=extra_headers, track_id=track.id)
