import json
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional
from sqlalchemy.orm import Session

from database.models import Track
from core.security import is_safe_track_file_path


def _has_dir_segment(file_path: str | None, segment_name: str) -> bool:
    if not file_path:
        return False
    target = segment_name.lower()
    return target in {p.lower() for p in Path(str(file_path)).parts[:-1]}


def _escape_like_prefix(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def sanitize_str(val: Optional[str]) -> Optional[str]:
    """Удаляет NUL (0x00) байты, несовместимые с PostgreSQL."""
    if val is None:
        return None
    cleaned = str(val).replace("\x00", "").strip()
    return cleaned if cleaned else None


_CODEC_FORMAT_MAP = {
    "flac": "flac",
    "alac": "alac",
    "mp3": "mp3",
    "mp2": "mp2",
    "opus": "opus",
    "vorbis": "ogg",
    "wavpack": "wv",
    "wmav1": "wma",
    "wmav2": "wma",
    "wmapro": "wma",
    "wmalossless": "wma",
}


def _resolve_audio_format(codec_name: str, file_path: str) -> str:
    """Определяет канонический формат аудио по реальному кодеку потока ffprobe."""
    codec = (codec_name or "").strip().lower()
    ext = Path(file_path).suffix.lstrip(".").lower()
    if codec in _CODEC_FORMAT_MAP:
        return _CODEC_FORMAT_MAP[codec]
    if codec == "aac":
        return "m4a" if ext == "m4a" else "aac"
    if codec.startswith("pcm_"):
        return "wav"
    return codec or ext


def _parse_positive_float(val: Any) -> Optional[float]:
    try:
        num = float(val)
        return num if math.isfinite(num) and num > 0 else None
    except (TypeError, ValueError):
        return None


def _parse_bitrate_kbps(val: Any) -> Optional[int]:
    try:
        bps = int(float(val))
        return max(1, round(bps / 1000)) if bps > 0 else None
    except (TypeError, ValueError):
        return None


def _parse_year(val: Any) -> Optional[int]:
    match = re.search(r"\b(1[89]\d{2}|20\d{2})\b", str(val or ""))
    return int(match.group(1)) if match else None


def _probe_audio_file(file_path: str) -> Optional[Dict[str, Any]]:
    """Читает метаданные и параметры потока через единый универсальный анализатор ffprobe."""
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_format",
                "-show_streams",
                "-of", "json",
                file_path,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("ffprobe не найден в системе; установите ffmpeg") from exc
    except subprocess.TimeoutExpired:
        return None

    if proc.returncode != 0 or not proc.stdout:
        return None

    try:
        return json.loads(proc.stdout)
    except (TypeError, ValueError):
        return None


_IGNORED_RELEASE_FOLDERS = {
    "music", "non-flac", "shared", "shared2", "saved_discoveries", "discovery_buffer", "downloads",
}


def _is_placeholder_artist(val: Optional[str]) -> bool:
    s = (val or "").strip()
    return not s or s.lower() == "unknown artist" or s.isdigit()


def _is_placeholder_title(val: Optional[str]) -> bool:
    s = (val or "").strip()
    return not s or s.lower() in ("unknown title", "cover")


def _strip_track_prefix(name: str) -> str:
    """Убирает ведущий номер трека / BPM / Camelot-ключ вида '01. ', '06 - ', '124 - 8A - '."""
    cleaned = re.sub(r"^\d{1,3}(?:\.\s+|\s+-\s+)", "", (name or "").strip()).strip()
    cleaned = re.sub(r"^\d{1,2}[AB]\s+-\s+", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned or (name or "").strip()


def _extract_release_folder_hints(file_path: str) -> tuple[Optional[str], Optional[str], Optional[int]]:
    """Извлекает исполнителя, альбом и год из структурированного имени каталога релиза."""
    parent_name = os.path.basename(os.path.dirname(file_path)).strip()
    if not parent_name or parent_name.lower() in _IGNORED_RELEASE_FOLDERS:
        return None, None, None

    # Шаблон вида "[2021] Оттепель (MiyaGi & Andy Panda feat. TumaniYO)"
    m_tagged = re.match(r"^\[(\d{4})\]\s+(.+?)\s+\(([^()]+)\)\s*$", parent_name)
    if m_tagged:
        artist_hint = m_tagged.group(3).strip()
        if artist_hint and not _is_placeholder_artist(artist_hint):
            return artist_hint, m_tagged.group(2).strip(), int(m_tagged.group(1))

    # Шаблон вида "Любэ - Полустаночки  2000(2014,LP)"
    m_split = re.match(r"^(?:\[(\d{4})\]\s*)?(.+?)\s+-\s+(.+)$", parent_name)
    if m_split:
        year_hint = int(m_split.group(1)) if m_split.group(1) else None
        left = m_split.group(2).strip()
        right = m_split.group(3).strip()
        if left and not re.fullmatch(r"\d{1,4}", left) and not _is_placeholder_artist(left):
            return left, right or None, year_hint

    return None, None, None


def extract_metadata(file_path: str) -> Optional[dict]:
    """
    Универсально извлекает длительность, битрейт, реальный формат кодека и теги
    для любого аудиоконтейнера через единый движок ffprobe.
    """
    if not file_path or not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return None

    probe = _probe_audio_file(file_path)
    if not probe:
        return None

    fmt_info = probe.get("format") or {}
    streams = probe.get("streams") or []
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not audio_stream:
        return None

    duration = (
        _parse_positive_float(audio_stream.get("duration"))
        or _parse_positive_float(fmt_info.get("duration"))
    )
    if not duration:
        return None

    bitrate = (
        _parse_bitrate_kbps(audio_stream.get("bit_rate"))
        or _parse_bitrate_kbps(fmt_info.get("bit_rate"))
    )

    # Объединяем теги потока (Ogg/Opus) и контейнера (FLAC/MP3/MP4/WAV) без учёта регистра
    tags: Dict[str, Any] = {}
    for source_tags in (audio_stream.get("tags"), fmt_info.get("tags")):
        if isinstance(source_tags, dict):
            for k, v in source_tags.items():
                if v is not None:
                    tags[str(k).strip().lower()] = v

    raw_tag_title = sanitize_str(tags.get("title") or tags.get("tit2"))
    raw_tag_artist = sanitize_str(
        tags.get("artist")
        or tags.get("tpe1")
        or tags.get("album_artist")
        or tags.get("albumartist")
    )
    if _is_placeholder_artist(raw_tag_artist):
        raw_tag_artist = None

    filename_base = os.path.splitext(os.path.basename(file_path))[0]
    cleaned_name = _strip_track_prefix(filename_base)
    parsed_artist = None
    parsed_title = cleaned_name or filename_base
    if " - " in cleaned_name:
        cand_artist, cand_title = cleaned_name.split(" - ", 1)
        if not _is_placeholder_artist(cand_artist) and cand_title.strip():
            parsed_artist = cand_artist.strip()
            parsed_title = cand_title.strip()

    title = raw_tag_title
    if _is_placeholder_title(title):
        title = parsed_title

    artist = raw_tag_artist
    if not artist and raw_tag_title and " - " in _strip_track_prefix(raw_tag_title):
        cand_artist, cand_title = _strip_track_prefix(raw_tag_title).split(" - ", 1)
        if not _is_placeholder_artist(cand_artist) and cand_title.strip():
            artist = cand_artist.strip()
            title = cand_title.strip()

    if not artist:
        artist = parsed_artist

    album = sanitize_str(tags.get("album") or tags.get("talb"))
    year = _parse_year(tags.get("date") or tags.get("year") or tags.get("tdrc") or tags.get("tyer"))

    if not artist:
        folder_artist, folder_album, folder_year = _extract_release_folder_hints(file_path)
        if folder_artist:
            artist = folder_artist
            if not album and folder_album:
                album = folder_album
            if not year and folder_year:
                year = folder_year

    audio_format = _resolve_audio_format(audio_stream.get("codec_name") or "", file_path)

    # Проверка наличия уже сохраненного .lrc файла рядом с музыкой
    lyrics_synced = None
    lrc_candidate = os.path.splitext(file_path)[0] + ".lrc"
    if os.path.exists(lrc_candidate):
        try:
            with open(lrc_candidate, "r", encoding="utf-8") as lf:
                lyrics_synced = lf.read().strip()
        except Exception:
            pass

    return {
        "title": sanitize_str(title) or "Unknown Title",
        "artist": sanitize_str(artist) or "Unknown Artist",
        "album": sanitize_str(album),
        "year": year,
        "duration": duration,
        "audio_format": audio_format,
        "bitrate": bitrate,
        "file_size": os.path.getsize(file_path),
        "file_path": file_path,
        "lyrics_synced": sanitize_str(lyrics_synced),
    }


def _apply_repaired_metadata(track: Track, meta: dict) -> bool:
    """Обновляет технические параметры и проблемные метаданные у уже проиндексированного трека."""
    changed = False
    if track.duration is None or track.duration <= 0:
        track.duration = meta["duration"]
        changed = True
    if meta.get("bitrate") and not track.bitrate:
        track.bitrate = meta["bitrate"]
        changed = True
    if meta.get("audio_format") and track.audio_format != meta["audio_format"]:
        track.audio_format = meta["audio_format"]
        changed = True
    if meta.get("file_size") and track.file_size != meta["file_size"]:
        track.file_size = meta["file_size"]
        changed = True

    was_broken_artist = _is_placeholder_artist(track.artist)
    if was_broken_artist and not _is_placeholder_artist(meta.get("artist")):
        track.artist = meta["artist"]
        changed = True
        if meta.get("title") and not _is_placeholder_title(meta["title"]) and track.title != meta["title"]:
            track.title = meta["title"]
    elif _is_placeholder_title(track.title) and meta.get("title") and track.title != meta["title"]:
        track.title = meta["title"]
        changed = True

    if not track.album and meta.get("album"):
        track.album = meta["album"]
        changed = True
    if not track.year and meta.get("year"):
        track.year = meta["year"]
        changed = True
    if not track.lyrics_synced and meta.get("lyrics_synced"):
        track.lyrics_synced = meta["lyrics_synced"]
        changed = True
    return changed


def scan_single_file(file_path: str, db: Session) -> Optional[Track]:
    """
    Сканирует один аудиофайл и регистрирует его в базе данных,
    либо обновляет существующий трек при апгрейде качества / обнаружении дубликата.
    """
    supported_exts = {".flac", ".mp3", ".m4a", ".wav", ".ogg", ".opus", ".aac"}
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in supported_exts:
        return None

    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return None

    full_path = os.path.abspath(file_path)
    existing = db.query(Track).filter(Track.file_path == full_path).first()
    if existing:
        needs_repair = (
            existing.duration is None
            or existing.duration <= 0
            or _is_placeholder_artist(existing.artist)
            or _is_placeholder_title(existing.title)
        )
        if not needs_repair:
            return existing
        meta = extract_metadata(full_path)
        if not meta:
            return existing
        if _apply_repaired_metadata(existing, meta):
            db.commit()
            db.refresh(existing)
        return existing

    meta = extract_metadata(full_path)
    if not meta:
        return None

    artist = (meta.get("artist") or "").strip()
    title = (meta.get("title") or "").strip()

    if artist and title:
        from sqlalchemy import func
        # Ищем существующие треки с совпадающим исполнителем и названием
        existing_candidates = db.query(Track).filter(
            func.lower(func.trim(Track.artist)) == func.lower(func.trim(artist)),
            func.lower(func.trim(Track.title)) == func.lower(func.trim(title))
        ).all()

        if existing_candidates:
            from core.quality import compute_track_quality_score

            new_score = compute_track_quality_score(
                meta.get("audio_format"),
                meta.get("bitrate"),
                meta.get("file_size"),
                meta.get("duration"),
            )
            is_new_buffer = _has_dir_segment(full_path, "discovery_buffer") or _has_dir_segment(full_path, "saved_discoveries")

            # 1. Проверяем кандидатов: если существующий трек в Saved_Discoveries или discovery_buffer —
            # обновляем его при лучшем качестве нового файла или замене на библиотечный
            for cand in existing_candidates:
                cand_score = compute_track_quality_score(
                    cand.audio_format,
                    cand.bitrate,
                    cand.file_size,
                    cand.duration,
                )
                is_cand_saved = _has_dir_segment(cand.file_path, "saved_discoveries")
                is_cand_buffer = _has_dir_segment(cand.file_path, "discovery_buffer") or cand.is_discovery

                if is_cand_saved or is_cand_buffer:
                    if new_score > cand_score or not is_new_buffer:
                        old_path = cand.file_path
                        cand.file_path = full_path
                        cand.audio_format = meta.get("audio_format") or cand.audio_format
                        cand.bitrate = meta.get("bitrate") or cand.bitrate
                        cand.duration = meta.get("duration") or cand.duration
                        cand.file_size = meta.get("file_size") or cand.file_size
                        cand.is_discovery = _has_dir_segment(full_path, "discovery_buffer")
                        if meta.get("album"):
                            cand.album = meta["album"]
                        if meta.get("year"):
                            cand.year = meta["year"]
                        if meta.get("lyrics_synced"):
                            cand.lyrics_synced = meta["lyrics_synced"]

                        db.commit()
                        db.refresh(cand)

                        # Удаляем старый файл буфера более низкого качества
                        if old_path and os.path.exists(old_path) and os.path.abspath(old_path) != full_path and is_safe_track_file_path(old_path):
                            from streaming.streamer import is_track_streaming, schedule_delayed_removal
                            if is_track_streaming(cand.id, file_path=old_path):
                                print(f"[Scanner] Трек #{cand.id} сейчас активно стримится. Откладываем удаление старого файла: {old_path}")
                                schedule_delayed_removal(old_path, delay_seconds=300, track_id=cand.id)
                            else:
                                try:
                                    os.remove(old_path)
                                    print(f"[Scanner] [🗑️] Устаревший аудиофайл буфера удален при авто-апгрейде: {old_path}")
                                except Exception as e:
                                    print(f"[Scanner] Ошибка удаления устаревшего файла {old_path}: {e}")

                            old_lrc = os.path.splitext(old_path)[0] + ".lrc"
                            if os.path.exists(old_lrc) and is_safe_track_file_path(old_lrc):
                                try:
                                    os.remove(old_lrc)
                                except Exception:
                                    pass

                        try:
                            from recommendations.buffer_manager import discovery_buffer_manager
                            discovery_buffer_manager.update_track_path(cand.id, full_path)
                        except Exception:
                            pass

                        print(f"[Scanner] [❤️ Upgrade] Трек #{cand.id} '{cand.artist} - {cand.title}' успешно обновлен до {(cand.audio_format or '').upper()} ({cand.bitrate} kbps).")
                        return cand

            # 2. Если новый файл — из буфера (discovery), а в фонотеке уже есть постоянный трек:
            if is_new_buffer:
                try:
                    os.remove(full_path)
                    print(f"[Scanner] [Дубликат] Удален избыточный трек из буфера рекомендаций: {full_path}")
                except Exception:
                    pass
                return existing_candidates[0]

            # 3. Если и существующий трек, и новый файл — постоянные библиотечные файлы фонотеки (например, MP3 и FLAC):
            # Мы НЕ удаляем старый файл! Мы регистрируем новый файл в БД как отдельный Track,
            # чтобы оба файла отобразились в разделе «Дубликаты» (/tracks/duplicates),
            # где пользователь сможет визуально сравнить спектры/битрейты и выбрать, какую версию сохранить.
            print(f"[Scanner] [Дубликат] Обнаружена новая версия трека '{artist} - {title}' ({meta.get('audio_format')}, {meta.get('bitrate')} kbps). Добавлен в фонотеку для выбора в «Дубликаты».")

    meta["is_discovery"] = _has_dir_segment(full_path, "discovery_buffer")
    track = Track(**meta)
    db.add(track)
    db.commit()
    db.refresh(track)

    # Треки в основной папке фонотеки считаются лайкнутыми по умолчанию
    if not track.is_discovery:
        from database.models import UserReaction
        existing_reaction = db.query(UserReaction).filter(UserReaction.track_id == track.id).first()
        if not existing_reaction:
            db.add(UserReaction(track_id=track.id, is_liked=True, is_disliked=False))
            db.commit()

    return track


def scan_directory(music_dir: str, db: Session, batch_size: int = 50) -> int:
    """Рекурсивно сканирует директорию с музыкой и добавляет новые треки в БД с дедупликацией."""
    supported_exts = {".flac", ".mp3", ".m4a", ".wav", ".ogg", ".opus", ".aac"}
    added_count = 0

    if not os.path.exists(music_dir):
        return 0

    # Пропускаем уже здоровые треки; записи с duration <= 0 или заглушечными artist/title пересканируются автоматически
    all_rows = db.query(Track.file_path, Track.duration, Track.artist, Track.title).all()
    existing_all_paths = {p for p, _, _, _ in all_rows}
    existing_paths = {
        p
        for p, dur, art, tit in all_rows
        if dur is not None and dur > 0 and not _is_placeholder_artist(art) and not _is_placeholder_title(tit)
    }

    for root, _, files in os.walk(music_dir):
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext in supported_exts:
                full_path = os.path.abspath(os.path.join(root, f))
                if full_path in existing_paths:
                    continue
                try:
                    track = scan_single_file(full_path, db)
                    if track and track.duration is not None and track.duration > 0:
                        existing_paths.add(full_path)
                        if full_path not in existing_all_paths:
                            added_count += 1
                            existing_all_paths.add(full_path)
                            if added_count % batch_size == 0:
                                print(f"[Scanner] Проиндексировано: {added_count} треков...", flush=True)
                except Exception as e:
                    db.rollback()
                    print(f"[Scanner] Пропуск файла {f} из-за ошибки: {e}", flush=True)

    # Удаляем из БД записи треков, файлы которых были физически удалены с диска
    cleanup_missing_tracks(music_dir, db)

    return added_count


def cleanup_missing_tracks(music_dir: Optional[str] = None, db: Session = None) -> int:
    """
    Сканирует треки в базе данных и удаляет те, чьи физические файлы отсутствуют на диске.
    Если music_dir передан — ограничивает проверку указанным каталогом.
    Если music_dir=None — проверяет всю базу данных.
    Пакетно удаляет зависимые записи в 4 запросах вместо N*4 одиночных запросов.
    """
    from database.models import PlayHistory, UserReaction, PlaylistTrack

    query = db.query(Track)
    norm_bases: list[str] = []
    if music_dir:
        abs_music = os.path.abspath(music_dir)
        esc_raw = _escape_like_prefix(music_dir)
        esc_abs = _escape_like_prefix(abs_music)
        query = query.filter(
            Track.file_path.ilike(f"{esc_raw}%", escape="\\")
            | Track.file_path.ilike(f"{esc_abs}%", escape="\\")
        )
        norm_bases = [
            os.path.normcase(music_dir.rstrip("/\\")),
            os.path.normcase(abs_music.rstrip("/\\")),
        ]

    tracks = query.all()
    if norm_bases:
        filtered = []
        for t in tracks:
            tp = os.path.normcase(str(t.file_path or ""))
            if any(tp == base or tp.startswith(base + os.sep) or tp.startswith(base + "/") or tp.startswith(base + "\\") for base in norm_bases):
                filtered.append(t)
        tracks = filtered
    missing_tracks = []
    missing_ids = []

    for t in tracks:
        if not t.file_path or not os.path.exists(t.file_path):
            missing_tracks.append(t)
            missing_ids.append(t.id)
            print(f"[Scanner] Очищен отсутствующий на диске трек #{t.id}: {t.artist} - {t.title}")
            try:
                from recommendations.buffer_manager import discovery_buffer_manager
                discovery_buffer_manager.handle_track_deletion(t.id)
            except Exception:
                pass

    if missing_ids:
        db.query(PlayHistory).filter(PlayHistory.track_id.in_(missing_ids)).delete(synchronize_session=False)
        db.query(UserReaction).filter(UserReaction.track_id.in_(missing_ids)).delete(synchronize_session=False)
        db.query(PlaylistTrack).filter(PlaylistTrack.track_id.in_(missing_ids)).delete(synchronize_session=False)
        for t in missing_tracks:
            db.delete(t)
        db.commit()

        import glob
        from core.config import get_data_dir
        cache_dir = os.path.join(get_data_dir(), "covers_cache")
        for tid in missing_ids:
            try:
                from plugin_system.manager import plugin_manager
                plugin_manager.clear_cover_cache(tid)
            except Exception:
                pass
            try:
                for ext in (".jpg", ".jpeg", ".png", ".webp", ".none"):
                    c_path = os.path.join(cache_dir, f"{tid}{ext}")
                    if os.path.exists(c_path):
                        os.remove(c_path)
                for thumb in glob.glob(os.path.join(cache_dir, f"{tid}_thumb_*")):
                    os.remove(thumb)
            except Exception:
                pass

        try:
            from recommendations.embeddings import invalidate_centroid_cache
            invalidate_centroid_cache()
        except Exception:
            pass

    return len(missing_ids)
