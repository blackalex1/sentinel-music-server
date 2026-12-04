import os
import re
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database.db import get_db
from database.models import Track, User
from core.security import is_safe_track_file_path
from api.deps import get_current_user, get_current_admin_user
from plugin_system.manager import plugin_manager

router = APIRouter(prefix="/lyrics", tags=["Тексты песен"])

_LRC_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


def _parse_basic_lrc(raw_lrc: str) -> list[dict]:
    """Базовый разбор LRC из БД на случай отсутствия или отключения плагина текстов."""
    entries: list[dict] = []
    for raw_line in (raw_lrc or "").splitlines():
        timestamps = list(_LRC_TS_RE.finditer(raw_line))
        if not timestamps:
            continue
        text = _LRC_TS_RE.sub("", raw_line).strip()
        if not text:
            continue
        for m in timestamps:
            minutes = int(m.group(1))
            seconds = int(m.group(2))
            frac = m.group(3) or ""
            ms_part = int(frac.ljust(3, "0")[:3]) if frac else 0
            time_ms = (minutes * 60 + seconds) * 1000 + ms_part
            entries.append({"time_ms": time_ms, "time_sec": time_ms / 1000.0, "text": text})
    entries.sort(key=lambda item: item["time_ms"])
    return entries


@router.get("/{track_id}")
async def get_track_lyrics(
    track_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Получает синхронизированный караоке-текст песни через систему плагинов.
    Каскадный поиск: БД -> .lrc файл -> Встроенные теги -> LRCLIB -> NetEase -> Региональный каталог -> Genius.
    """
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден")

    is_synced, lines, raw_text = await plugin_manager.get_track_lyrics(track)

    if not raw_text:
        if track.lyrics_synced:
            parsed = _parse_basic_lrc(track.lyrics_synced)
            if parsed:
                return {"synced": True, "lines": parsed, "raw": track.lyrics_synced}
            return {"synced": False, "lines": [], "raw": track.lyrics_synced}
        if track.lyrics_plain:
            return {"synced": False, "lines": [], "raw": track.lyrics_plain}

    return {
        "synced": is_synced,
        "lines": lines,
        "raw": raw_text
    }


@router.post("/{track_id}/refresh")
async def refresh_track_lyrics(
    track_id: int,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """
    Сбрасывает сохраненный текст в БД и удаляет файл .lrc, запуская повторный поиск по всем источникам.
    Требуются права администратора.
    """
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден")

    track.lyrics_synced = None
    track.lyrics_plain = None
    db.commit()
    plugin_manager.clear_lyrics_cache(track_id)

    if track.file_path:
        base, _ = os.path.splitext(track.file_path)
        lrc_path = base + ".lrc"
        if os.path.exists(lrc_path) and is_safe_track_file_path(lrc_path):
            try:
                os.remove(lrc_path)
            except Exception:
                pass

    is_synced, lines, raw_text = await plugin_manager.get_track_lyrics(track)

    return {
        "status": "ok",
        "synced": is_synced,
        "lines": lines,
        "raw": raw_text
    }
