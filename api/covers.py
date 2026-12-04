import io
import os
import uuid
import asyncio
from typing import Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from core.config import get_data_dir
from database.db import get_db
from database.models import Track, User
from core.security import is_safe_track_file_path
from api.deps import get_current_admin_user, get_media_user
from plugin_system.manager import plugin_manager

router = APIRouter(prefix="/covers", tags=["Обложки"])

ALLOWED_THUMB_SIZES = (64, 128, 160, 256, 320, 512)


def _normalize_thumb_size(size: Optional[int]) -> Optional[int]:
    """Приводит запрошенный размер к ближайшему белому размеру миниатюры для защиты от раздувания диска."""
    if not size or size < 32 or size > 1024:
        return None
    return min(ALLOWED_THUMB_SIZES, key=lambda bucket: abs(bucket - size))


def extract_embedded_cover(file_path: str):
    """
    Резервный метод извлечения встроенной обложки альбома (на случай отсутствия плагина).
    """
    try:
        from mutagen import File as MutagenFile
        from mutagen.id3 import APIC

        audio = MutagenFile(file_path)
        if audio is None:
            return None, None

        if hasattr(audio, "pictures") and audio.pictures:
            pic = audio.pictures[0]
            return pic.data, pic.mime

        if audio.tags:
            for tag in audio.tags.values():
                if isinstance(tag, APIC):
                    return tag.data, tag.mime
    except Exception:
        pass

    parent_dir = os.path.dirname(file_path)
    for name in ["cover.jpg", "cover.png", "folder.jpg", "folder.png", "album.jpg"]:
        candidate = os.path.join(parent_dir, name)
        if os.path.exists(candidate):
            try:
                mime = "image/png" if name.endswith(".png") else "image/jpeg"
                with open(candidate, "rb") as f:
                    return f.read(), mime
            except Exception:
                pass

    return None, None


DEFAULT_COVER_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">'
    '<rect width="100%" height="100%" fill="#202020"/>'
    '<circle cx="150" cy="150" r="70" fill="#282828"/>'
    '<path d="M130 185 A 18 14 0 1 1 112 171 A 18 14 0 1 1 130 185 Z M130 185 L130 115 L180 102 L180 170 A 18 14 0 1 1 162 156 A 18 14 0 1 1 180 170 Z M130 115 L180 102" fill="#555" stroke="#ffcc00" stroke-width="4" stroke-linejoin="round"/>'
    '</svg>'
).encode("utf-8")


def generate_thumbnail(data: bytes, mime: str, max_size: int = 160) -> Tuple[bytes, str]:
    """Быстрое масштабирование обложки до миниатюры (Pillow) для списков треков."""
    if not data or "svg" in (mime or "").lower():
        return data, mime
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            w, h = img.size
            if w <= max_size and h <= max_size:
                return data, mime
            img.thumbnail((max_size, max_size), Image.Resampling.BILINEAR)
            out = io.BytesIO()
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGB")
            img.save(out, format="JPEG", quality=80, optimize=True)
            return out.getvalue(), "image/jpeg"
    except Exception:
        return data, mime


def _read_bytes_sync(path: str) -> Optional[bytes]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as f:
            return f.read()
    except Exception:
        return None


def _write_bytes_atomic_sync(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "wb") as f:
            f.write(data)
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


@router.get("/{track_id}")
async def get_track_cover(
    track_id: int,
    size: Optional[int] = Query(None, description="Размер миниатюры в пикселях (например 160)"),
    current_user: User = Depends(get_media_user),
    db: Session = Depends(get_db)
):
    """
    Возвращает изображение обложки альбома через модульную систему плагинов.
    Если передан параметр size (например size=160), отдает оптимизированную миниатюру
    из кэша диска для достижения 120 FPS скроллинга без лагов.
    """
    cache_dir = os.path.join(get_data_dir(), "covers_cache")
    norm_size = _normalize_thumb_size(size)

    # 0. Мгновенный возврат кэшированной миниатюры с диска без запросов к БД
    if norm_size:
        thumb_path = os.path.join(cache_dir, f"{track_id}_thumb_{norm_size}.jpg")
        thumb_bytes = await asyncio.to_thread(_read_bytes_sync, thumb_path)
        if thumb_bytes:
            return Response(
                content=thumb_bytes,
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=604800, immutable"}
            )

    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден")

    # 1. Запрашиваем обложку через систему плагинов
    data, mime = await plugin_manager.get_track_cover(track)

    # 2. Резервный поиск, если плагины отключены или не вернули результат
    if not data or not mime:
        if track.file_path and os.path.exists(track.file_path) and is_safe_track_file_path(track.file_path):
            data, mime = await asyncio.to_thread(extract_embedded_cover, track.file_path)

    # 3. Fallback SVG, если обложку найти не удалось
    if not data or not mime:
        return Response(
            content=DEFAULT_COVER_SVG,
            media_type="image/svg+xml",
            headers={"Cache-Control": "private, max-age=86400"}
        )

    # 4. Если запрошена миниатюра — сжимаем и атомарно кэшируем на диске
    if norm_size:
        thumb_data, thumb_mime = await asyncio.to_thread(generate_thumbnail, data, mime, norm_size)
        if thumb_mime == "image/jpeg":
            thumb_path = os.path.join(cache_dir, f"{track_id}_thumb_{norm_size}.jpg")
            await asyncio.to_thread(_write_bytes_atomic_sync, thumb_path, thumb_data)
        return Response(
            content=thumb_data,
            media_type=thumb_mime,
            headers={"Cache-Control": "private, max-age=604800, immutable"}
        )

    return Response(
        content=data,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=604800, immutable"}
    )


@router.post("/backfill")
async def backfill_covers(
    limit: int = 50,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user)
):
    """
    Запускает фоновое/пакетное заполнение обложек для треков фонотеки,
    у которых они пока отсутствуют (требуются права администратора).
    """
    result = await plugin_manager.backfill_covers(db, limit=limit)
    if result.get("status") == "no_provider":
        raise HTTPException(status_code=503, detail=result.get("message", "Модуль заполнения обложек не активен"))
    return result


@router.post("/{track_id}/refresh")
async def refresh_track_cover(
    track_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user)
):
    """
    Сбрасывает кэш обложки для указанного трека и выполняет повторный поиск.
    """
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден")

    plugin_manager.clear_cover_cache(track_id)

    data, mime = await plugin_manager.get_track_cover(track)
    if data and mime:
        return {"status": "ok", "message": "Обложка успешно обновлена", "mime": mime}

    return {"status": "not_found", "message": "Обложка не найдена"}
