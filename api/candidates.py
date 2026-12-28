import ipaddress
import socket
import os
import re
import time
import asyncio
import urllib.parse
import requests
from typing import Dict, Any, Optional, Tuple, List
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query, Header
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core.config import get_music_dir
from core.security import is_safe_track_file_path
from database.db import get_db
from database.models import Track, User, apply_user_reactions_to_tracks
from api.deps import get_current_user, get_current_admin_user, get_media_user
from recommendations.embeddings import invalidate_centroid_cache

router = APIRouter(tags=["Кандидаты и Импорт версий"])

_SINGLE_LABEL_RESERVED = {"localhost", "local", "internal", "intranet"}


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        if _is_forbidden_ip(ip_obj.ipv4_mapped):
            return True
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    if isinstance(ip_obj, ipaddress.IPv4Address):
        # CGNAT (Tailscale/ISP RFC 6598 100.64.0.0/10)
        if ip_obj in ipaddress.ip_network("100.64.0.0/10"):
            return True
    return False


def is_safe_download_url(url: str | None) -> bool:
    """
    Универсальная защита от SSRF: блокирует обращения к приватным/локальным IP-адресам,
    loopback, link-local, CGNAT, cloud metadata и внутренним сетям, включая обязательную проверку DNS.
    """
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme not in ("http", "https"):
            return False

        hostname = parsed.hostname
        if not hostname:
            return False

        # Запрет userinfo в netloc (user:pass@host)
        if "@" in parsed.netloc:
            return False

        host_lower = hostname.lower().rstrip(".")
        if (
            host_lower in ("localhost", "host.docker.internal", "metadata.google.internal")
            or host_lower.endswith(".local")
            or host_lower.endswith(".internal")
            or host_lower.endswith(".localhost")
        ):
            return False

        # Прямая проверка IP-адресов
        try:
            ip = ipaddress.ip_address(hostname)
            return not _is_forbidden_ip(ip)
        except ValueError:
            pass

        # Однокомпонентные имена (redis, postgres, slskd и т.п.) не могут быть публичными доменами
        if "." not in host_lower or host_lower in _SINGLE_LABEL_RESERVED:
            return False

        # Обязательная DNS-проверка (fail-closed при сбое резолвинга)
        addr_info = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
        if not addr_info:
            return False
        for item in addr_info:
            sockaddr = item[4]
            if sockaddr:
                resolved_ip = sockaddr[0].split("%")[0]
                ip_obj = ipaddress.ip_address(resolved_ip)
                if _is_forbidden_ip(ip_obj):
                    return False

        return True
    except Exception:
        return False


def _verify_connected_peer_ip(resp: Any) -> bool:
    """Проверяет IP фактически открытого TCP-сокета после подключения для защиты от DNS rebinding TOCTOU."""
    try:
        raw = getattr(resp, "raw", None)
        conn = getattr(raw, "_connection", None)
        sock = getattr(conn, "sock", None)
        if sock is not None and hasattr(sock, "getpeername"):
            peer = sock.getpeername()
            if isinstance(peer, tuple) and peer and isinstance(peer[0], str):
                ip_obj = ipaddress.ip_address(peer[0].split("%")[0])
                if _is_forbidden_ip(ip_obj):
                    return False
    except Exception:
        pass
    return True


def _strip_cross_origin_headers(headers: Dict[str, str], prev_url: str, next_url: str) -> Dict[str, str]:
    """Удаляет чувствительные заголовки плагинов при кросс-доменных HTTP-редиректах."""
    cleaned = dict(headers)
    try:
        p1 = urllib.parse.urlparse(prev_url)
        p2 = urllib.parse.urlparse(next_url)
        if (p1.scheme.lower(), p1.netloc.lower()) != (p2.scheme.lower(), p2.netloc.lower()):
            for sensitive in ("Cookie", "cookie", "Authorization", "authorization", "Referer", "referer", "Proxy-Authorization"):
                cleaned.pop(sensitive, None)
    except Exception:
        for sensitive in ("Cookie", "cookie", "Authorization", "authorization", "Referer", "referer", "Proxy-Authorization"):
            cleaned.pop(sensitive, None)
    return cleaned


_CANDIDATE_URL_CHECKS = (
    ("dl_url", "Недопустимый или небезопасный URL источника аудио"),
    ("preview_url", "Недопустимый или небезопасный URL предпрослушивания аудио"),
    ("song_url", "Недопустимый или небезопасный URL страницы трека"),
)


def _resolve_authoritative_candidate_with_status(raw_candidate: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """
    Восстанавливает серверные данные кандидата из кэша плагина и очищает невалидные
    или небезопасные клиентские переопределения. Возвращает `(candidate, is_authoritative)`.
    """
    cid = raw_candidate.get("candidate_id")
    protected_keys = {
        "dl_url", "song_url", "img_url", "preview_url", "source", "source_name",
        "plugin_name", "peer", "filename", "track_id", "can_preview", "headers",
        "format", "bitrate", "size",
    }
    if cid:
        orig = _get_candidate_by_id(str(cid))
        if orig:
            merged = dict(orig)
            for k, v in raw_candidate.items():
                if k not in protected_keys and k not in merged and v is not None:
                    merged[k] = v
            return merged, True

    sanitized = dict(raw_candidate)
    sanitized.pop("headers", None)
    sanitized.pop("can_preview", None)
    return sanitized, False


def _resolve_authoritative_candidate(raw_candidate: Dict[str, Any]) -> Dict[str, Any]:
    """Восстанавливает серверные данные кандидата из кэша плагина."""
    resolved, _ = _resolve_authoritative_candidate_with_status(raw_candidate)
    return resolved


def _resolve_and_validate_candidate(raw_candidate: Dict[str, Any]) -> Dict[str, Any]:
    """
    Разрешает кандидата через серверный кэш/плагины, отклоняет произвольные клиентские URL
    для неподтверждённых кандидатов и проверяет все URL на SSRF.
    """
    candidate, is_authoritative = _resolve_authoritative_candidate_with_status(raw_candidate)

    for url_key, msg in _CANDIDATE_URL_CHECKS:
        url_val = candidate.get(url_key)
        if url_val:
            if not is_safe_download_url(url_val):
                raise HTTPException(status_code=400, detail=msg)
            if not is_authoritative:
                raise HTTPException(status_code=400, detail="Недопустимый или неподтверждённый URL кандидата")

    img_url = candidate.get("img_url")
    if img_url and isinstance(img_url, str) and "://" in img_url:
        if not is_safe_download_url(img_url):
            raise HTTPException(status_code=400, detail="Недопустимый или небезопасный URL обложки")
        if not is_authoritative:
            raise HTTPException(status_code=400, detail="Недопустимый или неподтверждённый URL обложки кандидата")

    return candidate

# Высокоскоростной кэш результатов поиска плагинов (TTL 3 минуты)
_CANDIDATES_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_CANDIDATES_BY_ID: Dict[str, Tuple[float, Dict[str, Any]]] = {}
CACHE_TTL_SECONDS = 180
MAX_CACHE_ENTRIES = 500

def _get_cached_candidates(key: str) -> Optional[List[Dict[str, Any]]]:
    now = time.time()
    if key in _CANDIDATES_CACHE:
        ts, data = _CANDIDATES_CACHE[key]
        if now - ts < CACHE_TTL_SECONDS:
            return data
        else:
            _CANDIDATES_CACHE.pop(key, None)
    return None

def _set_cached_candidates(key: str, data: List[Dict[str, Any]]):
    now = time.time()
    if len(_CANDIDATES_CACHE) > MAX_CACHE_ENTRIES:
        keys_to_del = [k for k, (ts, _) in list(_CANDIDATES_CACHE.items()) if now - ts >= CACHE_TTL_SECONDS]
        if not keys_to_del:
            keys_to_del = list(_CANDIDATES_CACHE.keys())[:50]
        for k in keys_to_del:
            _CANDIDATES_CACHE.pop(k, None)
    _CANDIDATES_CACHE[key] = (now, data)

def _register_candidates(candidates: List[Dict[str, Any]]):
    now = time.time()
    for c in candidates:
        cid = c.get("candidate_id")
        from plugin_system.manager import plugin_manager
        c["can_preview"] = plugin_manager.can_preview_candidate(c)
        if cid:
            _CANDIDATES_BY_ID[cid] = (now, c)
    if len(_CANDIDATES_BY_ID) > 2000:
        keys_to_del = [k for k, (ts, _) in list(_CANDIDATES_BY_ID.items()) if now - ts >= CACHE_TTL_SECONDS]
        if not keys_to_del:
            keys_to_del = list(_CANDIDATES_BY_ID.keys())[:100]
        for k in keys_to_del:
            _CANDIDATES_BY_ID.pop(k, None)

def _get_candidate_by_id(cid: str) -> Optional[Dict[str, Any]]:
    now = time.time()
    if cid in _CANDIDATES_BY_ID:
        ts, c = _CANDIDATES_BY_ID[cid]
        if now - ts < CACHE_TTL_SECONDS:
            return c
        else:
            _CANDIDATES_BY_ID.pop(cid, None)

    # Восстановление кандидата через плагины без хардкода префиксов в ядре
    from plugin_system.manager import plugin_manager
    cand = plugin_manager.resolve_candidate(cid)
    if cand:
        _CANDIDATES_BY_ID[cid] = (now, cand)
        return cand
    return None


class ReplaceTrackRequest(BaseModel):
    candidate: Dict[str, Any]


class DownloadCandidateRequest(BaseModel):
    candidate: Dict[str, Any]
    destination: Optional[str] = ""


@router.get("/tracks/{track_id}/candidates")
async def get_track_candidates(
    track_id: int,
    limit: int = Query(5, ge=1, le=20, description="Лимит кандидатов на источник"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Поиск альтернативных вариантов трека (оригинал, explicit, slowed, remix, lossless)
    для интерактивного выбора и замены.
    """
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден")

    from plugin_system.manager import plugin_manager
    cache_key = f"track_{track.id}|{limit}"
    cached = _get_cached_candidates(cache_key)
    if cached is None:
        cached = _get_cached_candidates(f"{track.artist.lower().strip()}|{track.title.lower().strip()}|{limit}")

    if cached is not None:
        candidates = cached
    else:
        candidates = await plugin_manager.search_all_candidates(track.artist, track.title, limit=limit)
        if candidates:
            _set_cached_candidates(cache_key, candidates)

    _register_candidates(candidates)

    return {
        "track_id": track.id,
        "current_artist": track.artist,
        "current_title": track.title,
        "current_format": track.audio_format,
        "candidates": candidates
    }


@router.post("/tracks/{track_id}/replace")
async def replace_track_version(
    track_id: int,
    payload: ReplaceTrackRequest,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """
    Заменяет аудиофайл трека на сервере выбранной версией кандидата
    и обновляет метаданные в базе данных (требуются права администратора).
    """
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Трек не найден")

    if not payload.candidate:
        raise HTTPException(status_code=400, detail="Кандидат не указан")

    from plugin_system.manager import plugin_manager
    from streaming.scanner import extract_metadata
    from streaming.streamer import is_track_streaming, schedule_delayed_removal

    # Восстановление серверного кандидата и валидация URL (SSRF + неподтверждённые клиентские URL)
    candidate = _resolve_and_validate_candidate(payload.candidate)

    old_path = track.file_path
    base_dir = os.path.dirname(old_path) if old_path and os.path.exists(os.path.dirname(old_path)) else get_music_dir()
    new_fmt = re.sub(r"[^a-z0-9]", "", str(candidate.get("format", "mp3")).lower()) or "mp3"

    # Безопасное имя файла без перезаписи чужих треков
    c_art = candidate.get("artist") or track.artist
    c_tit = candidate.get("title") or track.title
    safe_fn = f"{c_art} - {c_tit}.{new_fmt}"
    for ch in r'\/:*?"<>|':
        safe_fn = safe_fn.replace(ch, '_')
    new_file_path = os.path.join(base_dir, safe_fn)

    same_as_old = bool(old_path and os.path.abspath(old_path) == os.path.abspath(new_file_path))
    colliding_other = (
        db.query(Track.id)
        .filter(Track.file_path == new_file_path, Track.id != track.id)
        .first()
    )
    if (colliding_other is not None) or (not same_as_old and os.path.exists(new_file_path)):
        stem, ext = os.path.splitext(safe_fn)
        new_file_path = os.path.join(base_dir, f"{stem} (v{track.id}_{int(time.time())}){ext}")

    success = await plugin_manager.download_selected_candidate(
        candidate=candidate,
        destination=new_file_path,
        force_replace=True
    )

    if not success or not os.path.exists(new_file_path):
        raise HTTPException(status_code=500, detail="Не удалось загрузить выбранную версию трека")

    # Сначала фиксируем новые метаданные в БД (если commit упадёт или файл повреждён, старый файл останется цел)
    meta = extract_metadata(new_file_path)
    if not meta:
        if (not old_path or os.path.abspath(new_file_path) != os.path.abspath(old_path)) and os.path.exists(new_file_path):
            try:
                os.remove(new_file_path)
            except Exception:
                pass
        raise HTTPException(status_code=500, detail="Загруженный аудиофайл поврежден или не содержит аудиопотока")
    track.file_path = new_file_path
    track.title = meta.get("title") or c_tit
    track.artist = meta.get("artist") or c_art
    if meta.get("album"):
        track.album = meta["album"]
    if meta.get("duration"):
        track.duration = meta["duration"]
    track.audio_format = meta.get("audio_format") or new_fmt
    if meta.get("bitrate"):
        track.bitrate = meta["bitrate"]
    track.file_size = os.path.getsize(new_file_path)

    try:
        db.commit()
        db.refresh(track)
    except Exception as e:
        db.rollback()
        if (not old_path or os.path.abspath(new_file_path) != os.path.abspath(old_path)) and os.path.exists(new_file_path):
            try:
                os.remove(new_file_path)
            except Exception:
                pass
        raise HTTPException(status_code=500, detail=f"Ошибка сохранения обновлённой версии в БД: {e}")

    # Удаляем старый файл только после успешного commit в БД
    if old_path and os.path.exists(old_path) and os.path.abspath(old_path) != os.path.abspath(new_file_path) and is_safe_track_file_path(old_path):
        if is_track_streaming(track.id, file_path=old_path):
            schedule_delayed_removal(old_path, delay_seconds=300, track_id=track.id)
        else:
            try:
                os.remove(old_path)
            except Exception as e:
                print(f"[ReplaceTrack] Ошибка удаления устаревшего файла {old_path}: {e}")

    plugin_manager.clear_cover_cache(track.id)
    invalidate_centroid_cache()
    apply_user_reactions_to_tracks(db, [track], current_user.id)

    return {
        "status": "success",
        "message": "Версия трека успешно обновлена",
        "track": track
    }


@router.get("/tracks/candidates/search")
async def search_candidates_query(
    artist: Optional[str] = Query(None),
    title: Optional[str] = Query(None),
    q: Optional[str] = Query(None, description="Единый поисковый запрос (артист и трек)"),
    limit: int = Query(5, ge=1, le=20),
    current_user: User = Depends(get_current_user)
):
    """
    Поиск вариантов трека по подключенным модулям источников.
    Поддерживает как раздельные artist/title, так и единую поисковую строку q.
    """
    from plugin_system.manager import plugin_manager
    
    search_art = (artist or "").strip()
    search_tit = (title or "").strip()

    if not search_art and not search_tit and q:
        q_str = q.strip()
        if " - " in q_str:
            search_art, search_tit = [p.strip() for p in q_str.split(" - ", 1)]
        else:
            search_art = ""
            search_tit = q_str

    if not search_art and not search_tit:
        raise HTTPException(status_code=400, detail="Необходимо указать artist/title или q")

    # Предотвращаем спам внешних источников и P2P короткими запросами (менее 2 символов)
    if len(search_art) < 2 and len(search_tit) < 2:
        return {
            "artist": search_art,
            "title": search_tit,
            "query": q,
            "candidates": [],
            "cached": False,
            "message": "Слишком короткий поисковый запрос"
        }

    cache_key = f"{q.lower().strip()}|{limit}" if q else f"{search_art.lower().strip()}|{search_tit.lower().strip()}|{limit}"
    cached = _get_cached_candidates(cache_key)
    if cached is not None:
        _register_candidates(cached)
        return {"artist": search_art, "title": search_tit, "query": q, "candidates": cached, "cached": True}

    candidates = await plugin_manager.search_all_candidates(search_art, search_tit, limit=limit)
    if candidates:
        _set_cached_candidates(cache_key, candidates)
    _register_candidates(candidates)
    return {"artist": search_art, "title": search_tit, "query": q, "candidates": candidates, "cached": False}


@router.post("/tracks/candidates/download")
async def download_candidate_endpoint(
    payload: DownloadCandidateRequest,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """
    Скачивает выбранного кандидата из подключенных источников
    напрямую в фонотеку сервера и регистрирует трек в базе данных.
    """
    if not payload.candidate:
        raise HTTPException(status_code=400, detail="Кандидат не указан")

    from plugin_system.manager import plugin_manager
    from streaming.scanner import extract_metadata

    # Восстановление серверного кандидата и валидация URL (SSRF + неподтверждённые клиентские URL)
    candidate = _resolve_and_validate_candidate(payload.candidate)

    source = candidate.get("source", "").lower()
    fmt = re.sub(r"[^a-z0-9]", "", str(candidate.get("format", "mp3")).lower()) or "mp3"
    music_root = get_music_dir()

    src_label = candidate.get("source_name") or candidate.get("source") or "внешний источник"

    # Если источник фоновый/очередной (не поддерживает прямой предпросмотр и синхронную запись)
    if not plugin_manager.can_preview_candidate(candidate):
        dest = "" if fmt == "flac" else "non-flac"
        success = await plugin_manager.download_selected_candidate(candidate, destination=dest)
        if not success:
            raise HTTPException(status_code=500, detail=f"Ошибка постановки в очередь загрузки ({src_label})")
        return {
            "status": "queued",
            "source": src_label,
            "destination": dest or "flac-root",
            "message": f"Файл успешно поставлен в очередь фоновой загрузки сервера ({src_label})"
        }

    # Для синхронных веб-источников: FLAC -> корень фонотеки, остальные форматы -> non-flac/
    if fmt == "flac":
        target_dir = music_root
    else:
        non_flac_dir = os.path.join(music_root, "non-flac")
        target_dir = non_flac_dir if os.path.exists(non_flac_dir) else music_root
    os.makedirs(target_dir, exist_ok=True)

    c_art = candidate.get("artist", "Unknown")
    c_tit = candidate.get("title", "Unknown")
    safe_fn = f"{c_art} - {c_tit}.{fmt}"
    for ch in r'\/:*?"<>|':
        safe_fn = safe_fn.replace(ch, '_')
    target_path = os.path.join(target_dir, safe_fn)
    if os.path.exists(target_path) or db.query(Track.id).filter(Track.file_path == target_path).first():
        stem, ext = os.path.splitext(safe_fn)
        counter = 1
        while os.path.exists(target_path) or db.query(Track.id).filter(Track.file_path == target_path).first():
            target_path = os.path.join(target_dir, f"{stem} ({counter}){ext}")
            counter += 1

    success = await plugin_manager.download_selected_candidate(
        candidate=candidate,
        destination=target_path,
        force_replace=True
    )

    if not success or not os.path.exists(target_path):
        raise HTTPException(status_code=500, detail="Не удалось загрузить аудиофайл с выбранного источника")

    # Проверяем и регистрируем в БД
    meta = extract_metadata(target_path)
    if not meta:
        if os.path.exists(target_path):
            try:
                os.remove(target_path)
            except Exception:
                pass
        raise HTTPException(status_code=500, detail="Загруженный аудиофайл поврежден или не содержит аудиопотока")
    track = Track(
        title=meta.get("title") or c_tit,
        artist=meta.get("artist") or c_art,
        album=meta.get("album"),
        duration=meta.get("duration") or 0.0,
        file_path=target_path,
        audio_format=meta.get("audio_format") or fmt,
        bitrate=meta.get("bitrate") or candidate.get("bitrate", 320),
        file_size=os.path.getsize(target_path)
    )
    db.add(track)
    db.commit()
    db.refresh(track)
    invalidate_centroid_cache()
    apply_user_reactions_to_tracks(db, [track], current_user.id)

    src_name = candidate.get("source_name") or source.upper()
    return {
        "status": "success",
        "message": f"Трек успешно скачан и добавлен в фонотеку ({src_name})",
        "track": track
    }


@router.get("/tracks/candidates/preview")
async def preview_candidate_stream(
    candidate_id: str = Query(..., description="ID кандидата для предпрослушивания"),
    range_header: Optional[str] = Header(None, alias="Range"),
    current_user: User = Depends(get_media_user)
):
    """
    Потоковое предпрослушивание аудиофайла кандидата без его предварительного скачивания на диск.
    Проксирует аудиопоток выбранного кандидата с поддержкой Range-запросов.
    Проксирует аудиопоток с поддержкой Range-запросов (HTTP 206 Partial Content).
    """
    candidate = _get_candidate_by_id(candidate_id)
    if not candidate:
        raise HTTPException(status_code=404, detail="Кандидат не найден или срок действия ссылки истек")

    from plugin_system.manager import plugin_manager
    if not plugin_manager.can_preview_candidate(candidate):
        raise HTTPException(status_code=400, detail="Предпрослушивание треков из этого источника не поддерживается")

    preview_url = await plugin_manager.get_candidate_preview_url(candidate)
    if not preview_url:
        raise HTTPException(status_code=404, detail="Не удалось получить поток для прослушивания")

    if not is_safe_download_url(preview_url):
        raise HTTPException(status_code=400, detail="Недопустимый или небезопасный URL аудиопотока")

    # Получаем специфичные заголовки напрямую от плагина-источника
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    plugin_headers = plugin_manager.get_candidate_preview_headers(candidate)
    if plugin_headers:
        headers.update(plugin_headers)

    if range_header:
        headers["Range"] = range_header

    current_url = preview_url
    current_headers = dict(headers)
    upstream_resp = None
    try:
        for _ in range(4):
            resp = await asyncio.to_thread(
                requests.get,
                current_url,
                headers=current_headers,
                stream=True,
                timeout=12,
                allow_redirects=False,
            )
            if not _verify_connected_peer_ip(resp):
                resp.close()
                raise HTTPException(status_code=400, detail="Небезопасный IP-адрес удалённого сервера")
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location")
                resp.close()
                if not loc:
                    raise HTTPException(status_code=502, detail="Некорректный редирект источника аудио")
                next_url = urllib.parse.urljoin(current_url, loc)
                if not is_safe_download_url(next_url):
                    raise HTTPException(status_code=400, detail="Небезопасный адрес перенаправления аудиопотока")
                current_headers = _strip_cross_origin_headers(current_headers, current_url, next_url)
                current_url = next_url
                continue
            upstream_resp = resp
            break
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Ошибка подключения к источнику аудио: {e}")

    if upstream_resp is None:
        raise HTTPException(status_code=502, detail="Слишком много перенаправлений у источника аудио")

    if upstream_resp.status_code not in (200, 206):
        code = upstream_resp.status_code
        upstream_resp.close()
        raise HTTPException(status_code=code, detail="Источник вернул ошибку воспроизведения")

    resp_headers = {}
    for h in ("Content-Type", "Content-Range", "Accept-Ranges", "Content-Length"):
        if h in upstream_resp.headers:
            resp_headers[h] = upstream_resp.headers[h]

    if "Content-Type" not in resp_headers:
        resp_headers["Content-Type"] = "audio/mpeg"

    def iter_stream():
        try:
            for chunk in upstream_resp.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            upstream_resp.close()

    return StreamingResponse(
        iter_stream(),
        status_code=upstream_resp.status_code,
        headers=resp_headers
    )
