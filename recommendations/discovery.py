import time
import json
import logging
import requests
import urllib.parse
import threading
import base64
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import func, or_

from database.models import Track, UserReaction, PlayHistory
from recommendations.mood import apply_mood_filter
from recommendations.collaborative import collab_graph_client

logger = logging.getLogger("sentinel.discovery")


def _escape_like(val: str) -> str:
    return (val or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_mood_key(mood: Optional[str]) -> str:
    if not mood or mood in ("default", "all"):
        return "default"
    return str(mood).strip().lower()


def _is_track_in_library(db: Session, artist: str, title: str) -> bool:
    """Точная нормализованная проверка наличия трека в фонотеке без ложных подстрочных срабатываний."""
    a_norm = (artist or "").strip().lower()
    t_norm = (title or "").strip().lower()
    if not a_norm or not t_norm:
        return False
    return (
        db.query(Track.id)
        .filter(
            func.lower(func.trim(Track.artist)) == a_norm,
            func.lower(func.trim(Track.title)) == t_norm,
        )
        .first()
        is not None
    )


class DiscoveryEngine:
    """
    Движок умных открытий («Новая музыка»):
    - Анализирует музыкальное ядро пользователя (лайки, история, топовые исполнители фонотеки)
    - Разделяет кэш открытий строго по ключу (user_id, mood)
    - Исключает треки, уже присутствующие в локальной библиотеке, и невоспроизводимые заглушки
    """

    def __init__(self):
        self._cache_candidates: List[Dict[str, Any]] = []
        self._last_refresh_ts = 0.0
        self._user_caches: Dict[Tuple[Optional[int], str], List[Dict[str, Any]]] = {}
        self._user_refresh_ts: Dict[Tuple[Optional[int], str], float] = {}
        self._user_refreshing: set[Tuple[Optional[int], str]] = set()
        self._inflight_locks: Dict[Tuple[Optional[int], str], threading.Lock] = {}
        self._synth_counter = 0
        self._cache_ttl = 1800  # 30 минут
        self._lock = threading.RLock()
        self._http = requests.Session()
        self._http.headers.update({"User-Agent": "SentinelMusic/2.0"})

    def _next_candidate_id(self) -> int:
        with self._lock:
            self._synth_counter += 1
            return -(1000 + self._synth_counter)

    def _get_fetch_lock(self, key: Tuple[Optional[int], str]) -> threading.Lock:
        with self._lock:
            lock = self._inflight_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._inflight_locks[key] = lock
            return lock

    def get_cached_candidates_snapshot(
        self,
        limit: int = 15,
        user_id: Optional[int] = None,
        mood: Optional[str] = None,
    ) -> Tuple[int, List[Dict[str, Any]]]:
        """Возвращает общее число закэшированных кандидатов и их срез для API."""
        m_key = _normalize_mood_key(mood)
        with self._lock:
            pool = self._user_caches.get((user_id, m_key))
            if not pool and m_key == "default" and user_id is not None:
                pool = self._user_caches.get((None, "default"), self._cache_candidates)
            pool = pool or []
            return len(pool), list(pool[:limit])

    def set_cached_candidates(
        self,
        candidates: List[Dict[str, Any]],
        user_id: Optional[int] = None,
        mood: Optional[str] = None,
    ) -> None:
        """Обновляет кэш сетевых кандидатов для (user_id, mood)."""
        m_key = _normalize_mood_key(mood)
        c_copy = list(candidates)
        with self._lock:
            self._user_caches[(user_id, m_key)] = c_copy
            self._user_refresh_ts[(user_id, m_key)] = time.time()
            if user_id is None and m_key == "default":
                self._cache_candidates = c_copy
                self._last_refresh_ts = self._user_refresh_ts[(user_id, m_key)]

    def get_seed_artists(self, db: Session, limit: int = 5, mood: Optional[str] = None, user_id: Optional[int] = None) -> List[str]:
        """Определяет ключевых исполнителей вкусового профиля с соблюдением mood и изоляции user_id."""
        seeds: List[str] = []
        active_mood = mood if (mood and mood not in ("default", "all")) else None

        disliked_sub = db.query(UserReaction.track_id).filter(UserReaction.is_disliked == True)
        if user_id is not None:
            disliked_sub = disliked_sub.filter(or_(UserReaction.user_id == user_id, UserReaction.user_id.is_(None)))
        else:
            disliked_sub = disliked_sub.filter(UserReaction.user_id.is_(None))

        # 1. Сначала лайкнутые треки (строго внутри active_mood при его наличии)
        liked_q = (
            db.query(Track.artist)
            .join(UserReaction, UserReaction.track_id == Track.id)
            .filter(UserReaction.is_liked == True, ~Track.id.in_(disliked_sub))
        )
        if user_id is not None:
            liked_q = liked_q.filter(or_(UserReaction.user_id == user_id, UserReaction.user_id.is_(None)))
        else:
            liked_q = liked_q.filter(UserReaction.user_id.is_(None))
        if active_mood:
            liked_q = apply_mood_filter(liked_q, active_mood)

        liked_artists = (
            liked_q
            .group_by(Track.artist)
            .order_by(func.count(Track.id).desc())
            .limit(limit)
            .all()
        )
        for a in liked_artists:
            if a[0] and a[0] not in seeds:
                seeds.append(a[0])

        # 2. Добираем из истории прослушиваний с соблюдением того же настроения
        if len(seeds) < limit:
            hist_q = db.query(Track.artist).join(PlayHistory, PlayHistory.track_id == Track.id).filter(~Track.id.in_(disliked_sub))
            if user_id is not None:
                hist_q = hist_q.filter(or_(PlayHistory.user_id == user_id, PlayHistory.user_id.is_(None)))
            else:
                hist_q = hist_q.filter(PlayHistory.user_id.is_(None))
            if active_mood:
                hist_q = apply_mood_filter(hist_q, active_mood)
            hist_artists = (
                hist_q
                .group_by(Track.artist)
                .order_by(func.count(PlayHistory.id).desc())
                .limit(limit)
                .all()
            )
            for a in hist_artists:
                if a[0] and a[0] not in seeds:
                    seeds.append(a[0])

        # 3. Топ исполнители библиотеки внутри того же настроения
        if len(seeds) < limit:
            lib_q = db.query(Track.artist).filter(Track.is_discovery == False, ~Track.id.in_(disliked_sub))
            if active_mood:
                lib_q = apply_mood_filter(lib_q, active_mood)
            lib_artists = (
                lib_q
                .group_by(Track.artist)
                .order_by(func.count(Track.id).desc())
                .limit(limit)
                .all()
            )
            for a in lib_artists:
                if a[0] and a[0] not in seeds:
                    seeds.append(a[0])

        # 4. Эталонные сиды настроения, только если в локальной базе вообще нет артистов
        if not seeds:
            mood_defaults = {
                "energy": ["The Prodigy", "Metallica", "Skrillex", "AC/DC", "Linkin Park"],
                "chill": ["Bonobo", "Tycho", "Massive Attack", "Norah Jones", "Moby"],
                "happy": ["Pharrell Williams", "Bruno Mars", "Daft Punk", "Earth, Wind & Fire", "Dua Lipa"],
                "sad": ["Radiohead", "Adele", "Lana Del Rey", "Billie Eilish", "Coldplay"],
            }
            seeds = mood_defaults.get(active_mood, ["Queen", "The Weeknd", "Daft Punk", "Nirvana", "Michael Jackson"])

        return seeds[:limit]

    def get_seed_tracks(self, db: Session, limit: int = 5, mood: Optional[str] = None, user_id: Optional[int] = None) -> List[Tuple[str, str]]:
        """Определяет ключевые композиции вкусового профиля пользователя (артист, название)."""
        seeds: List[Tuple[str, str]] = []
        active_mood = mood if (mood and mood not in ("default", "all")) else None

        disliked_sub = db.query(UserReaction.track_id).filter(UserReaction.is_disliked == True)
        if user_id is not None:
            disliked_sub = disliked_sub.filter(or_(UserReaction.user_id == user_id, UserReaction.user_id.is_(None)))
        else:
            disliked_sub = disliked_sub.filter(UserReaction.user_id.is_(None))

        # 1. Лайкнутые треки (сначала с явным user_id, иначе авто-лайки)
        liked_q = (
            db.query(Track.artist, Track.title)
            .join(UserReaction, UserReaction.track_id == Track.id)
            .filter(UserReaction.is_liked == True, ~Track.id.in_(disliked_sub))
        )
        if user_id is not None:
            liked_q = liked_q.filter(or_(UserReaction.user_id == user_id, UserReaction.user_id.is_(None)))
            liked_q = liked_q.order_by(UserReaction.user_id.is_(None).asc())
        else:
            liked_q = liked_q.filter(UserReaction.user_id.is_(None))
        if active_mood:
            liked_q = apply_mood_filter(liked_q, active_mood)
        liked_tracks = liked_q.limit(limit).all()
        for a, t in liked_tracks:
            if a and t:
                seeds.append((a.strip(), t.strip()))

        if len(seeds) >= limit:
            return seeds[:limit]

        # 2. Часто прослушиваемые треки
        hist_q = (
            db.query(Track.artist, Track.title)
            .join(PlayHistory, PlayHistory.track_id == Track.id)
            .filter(PlayHistory.completed == True)
        )
        if user_id is not None:
            hist_q = hist_q.filter(or_(PlayHistory.user_id == user_id, PlayHistory.user_id.is_(None)))
        if active_mood:
            hist_q = apply_mood_filter(hist_q, active_mood)
        hist_tracks = (
            hist_q
            .group_by(Track.artist, Track.title)
            .order_by(func.count(PlayHistory.id).desc())
            .limit(limit)
            .all()
        )
        for a, t in hist_tracks:
            if a and t:
                pair = (a.strip(), t.strip())
                if pair not in seeds:
                    seeds.append(pair)
                    if len(seeds) >= limit:
                        break

        return seeds[:limit]

    def _fetch_candidates_from_network(
        self,
        seed_artists: List[str],
        db: Session,
        seed_tracks: Optional[List[Tuple[str, str]]] = None
    ) -> List[Dict[str, Any]]:
        """Запрашивает глобальный музыкальный граф и отбирает новые треки, отсутствующие в фонотеке."""
        new_candidates = []
        headers = {"User-Agent": "SentinelMusic/2.0"}
        api_base = base64.b64decode("aHR0cHM6Ly9hcGkuZGVlemVyLmNvbQ==").decode("utf-8")
        seen_keys = set()

        # 1. Сначала опрашиваем коллаборативный граф ассоциаций треков (высокая точность)
        active_seed_tracks = seed_tracks if seed_tracks is not None else self.get_seed_tracks(db, limit=4)
        for seed_art, seed_tit in active_seed_tracks:
            try:
                similars = collab_graph_client.get_similar_tracks(seed_art, seed_tit, limit=6)
                for item in similars:
                    c_art = item.get("artist", "").strip()
                    c_tit = item.get("title", "").strip()
                    c_match = float(item.get("match", 0.5))
                    if not c_art or not c_tit:
                        continue

                    key = f"{c_art.lower()} - {c_tit.lower()}"
                    if key in seen_keys:
                        continue

                    if _is_track_in_library(db, c_art, c_tit):
                        continue

                    seen_keys.add(key)
                    preview_url = None
                    cover_url = None
                    album_title = "Discovery Single"
                    duration = 30.0

                    try:
                        q_str = urllib.parse.quote(f"{c_art} {c_tit}")
                        s_resp = self._http.get(f"{api_base}/search?q={q_str}&limit=1", headers=headers, timeout=3.0)
                        if s_resp.status_code == 200:
                            s_data = s_resp.json().get("data", [])
                            if s_data:
                                top_match = s_data[0]
                                preview_url = top_match.get("preview")
                                cover_url = top_match.get("album", {}).get("cover_medium") or top_match.get("album", {}).get("cover_big")
                                album_title = top_match.get("album", {}).get("title") or album_title
                                duration = float(top_match.get("duration", 30.0))
                    except Exception as e:
                        logger.debug(f"[Discovery] Ошибка обогащения превью для {c_art} - {c_tit}: {e}")

                    # Не добавляем мертвые невоспроизводимые карточки без preview_url
                    if not preview_url:
                        continue

                    reason = f"Ассоциация с «{seed_tit}» (схожесть {int(c_match * 100)}%)"
                    candidate = {
                        "id": self._next_candidate_id(),
                        "title": c_tit,
                        "artist": c_art,
                        "album": album_title,
                        "duration": duration,
                        "audio_format": "mp3",
                        "file_path": preview_url,
                        "preview_url": preview_url,
                        "cover_url": cover_url,
                        "is_discovery": True,
                        "is_preview": True,
                        "discovery_reason": reason,
                        "collab_match": c_match
                    }
                    new_candidates.append(candidate)
                    if len(new_candidates) >= 12:
                        break
            except Exception as e:
                logger.debug(f"[Discovery] Ошибка поиска похожего трека {seed_art} - {seed_tit}: {e}")
                continue

        # 2. Если кандидатов из коллаборативного графа пока мало — дополняем графом связанных артистов
        if len(new_candidates) < 8:
            for seed in seed_artists:
                try:
                    q = urllib.parse.quote(seed)
                    url = f"{api_base}/search/artist?q={q}"
                    resp = self._http.get(url, headers=headers, timeout=4)
                    if resp.status_code != 200:
                        continue
                    data = resp.json()
                    artists = data.get("data", [])
                    if not artists:
                        continue

                    exact_matches = [a for a in artists if a.get("name", "").strip().lower() == seed.strip().lower()]
                    chosen = max(exact_matches, key=lambda a: a.get("nb_fan", 0)) if exact_matches else max(artists, key=lambda a: a.get("nb_fan", 0))

                    artist_id = chosen["id"]
                    seed_name = chosen["name"]

                    rel_url = f"{api_base}/artist/{artist_id}/related"
                    resp_rel = self._http.get(rel_url, headers=headers, timeout=4)
                    if resp_rel.status_code != 200:
                        continue
                    rel_data = resp_rel.json()

                    related_artists = rel_data.get("data", [])[:4]
                    target_artists = [{"id": artist_id, "name": seed_name}] + related_artists

                    for rel in target_artists:
                        rel_id = rel.get("id")
                        rel_name = rel.get("name")
                        if not rel_id or not rel_name:
                            continue

                        top_url = f"{api_base}/artist/{rel_id}/top?limit=5"
                        resp_top = self._http.get(top_url, headers=headers, timeout=4)
                        if resp_top.status_code != 200:
                            continue
                        top_data = resp_top.json()

                        for item in top_data.get("data", []):
                            track_title = item.get("title", "").strip()
                            preview_url = item.get("preview")
                            if not track_title or not preview_url:
                                continue

                            key = f"{rel_name.lower()} - {track_title.lower()}"
                            if key in seen_keys:
                                continue

                            if _is_track_in_library(db, rel_name, track_title):
                                continue

                            seen_keys.add(key)
                            reason = f"Похоже на {seed_name}" if rel_name != seed_name else f"Открытие от {seed_name}"
                            candidate = {
                                "id": self._next_candidate_id(),
                                "title": track_title,
                                "artist": rel_name,
                                "album": item.get("album", {}).get("title", "Discovery Single"),
                                "duration": float(item.get("duration", 30.0)),
                                "audio_format": "mp3",
                                "file_path": preview_url,
                                "preview_url": preview_url,
                                "cover_url": item.get("album", {}).get("cover_medium") or item.get("album", {}).get("cover_big"),
                                "is_discovery": True,
                                "is_preview": True,
                                "discovery_reason": reason,
                                "collab_match": 0.5
                            }
                            new_candidates.append(candidate)
                            if len(new_candidates) >= 20:
                                break
                except Exception as e:
                    logger.debug(f"[Discovery] Ошибка обхода графа артиста {seed}: {e}")
                    continue

        return new_candidates

    def refresh_cache_in_background(self, db_factory, user_id: Optional[int] = None, mood: Optional[str] = None):
        """Фоновое обновление пула открытий для конкретного (user_id, mood) без блокировки воспроизведения."""
        m_key = _normalize_mood_key(mood)
        cache_key = (user_id, m_key)
        with self._lock:
            if cache_key in self._user_refreshing:
                return
            self._user_refreshing.add(cache_key)

        def _run():
            try:
                db = db_factory()
                try:
                    seeds = self.get_seed_artists(db, mood=m_key, user_id=user_id)
                    seed_tracks = self.get_seed_tracks(db, limit=4, mood=m_key, user_id=user_id)
                    try:
                        candidates = self._fetch_candidates_from_network(seeds, db, seed_tracks=seed_tracks)
                    except TypeError:
                        candidates = self._fetch_candidates_from_network(seeds, db)
                    if candidates:
                        self.set_cached_candidates(candidates, user_id=user_id, mood=m_key)
                finally:
                    db.close()
            except Exception as e:
                logger.warning(f"[Discovery] Ошибка обновления пула ({cache_key}): {e}")
            finally:
                with self._lock:
                    self._user_refreshing.discard(cache_key)

        t = threading.Thread(target=_run, daemon=True, name=f"DiscoveryRefresher_{user_id or 'global'}_{m_key}")
        t.start()

    def get_discovery_candidate(
        self,
        db: Session,
        mood: Optional[str] = "default",
        session_factory=None,
        allow_preview_fallback: bool = True,
        only_network: bool = False,
        user_id: Optional[int] = None,
        recent_track_ids: Optional[List[int]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Возвращает один трек-открытие с изоляцией по (user_id, mood):
        1. Сначала отдает треки-кандидаты из внешнего музыкального графа и коллаборативного пула.
        2. При only_network=True гарантирует, что трек НИКОГДА не будет взят из локальной фонотеки.
        3. Если only_network=False и сеть недоступна, может вернуть непрослушанный трек из фонотеки в рамках mood.
        """
        has_ingestion = True
        try:
            from plugin_system.manager import plugin_manager
            has_ingestion = plugin_manager.has_ingestion_plugins()
        except Exception:
            has_ingestion = True

        m_key = _normalize_mood_key(mood)
        cache_key = (user_id, m_key)
        now = time.time()
        with self._lock:
            cache_pool = self._user_caches.get(cache_key)
            if not cache_pool and user_id is not None and m_key == "default":
                # Обратная совместимость со старыми тестами, заполняющими (None, "default")
                cache_pool = self._user_caches.get((None, "default"), self._cache_candidates)
                if cache_pool:
                    cache_key = (None, "default")
            refresh_ts = self._user_refresh_ts.get(cache_key, 0.0)
            cache_empty = not cache_pool
            need_bg_refresh = (not cache_empty) and (now - refresh_ts > self._cache_ttl) and bool(session_factory)

        if cache_empty:
            fetch_lock = self._get_fetch_lock((user_id, m_key))
            with fetch_lock:
                with self._lock:
                    still_empty = not self._user_caches.get((user_id, m_key))
                if still_empty:
                    seeds = self.get_seed_artists(db, mood=m_key, user_id=user_id)
                    seed_tracks = self.get_seed_tracks(db, limit=4, mood=m_key, user_id=user_id)
                    try:
                        fetched = self._fetch_candidates_from_network(seeds, db, seed_tracks=seed_tracks)
                    except TypeError:
                        fetched = self._fetch_candidates_from_network(seeds, db)
                    with self._lock:
                        cur_u = self._user_caches.setdefault((user_id, m_key), [])
                        if not cur_u:
                            self._user_caches[(user_id, m_key)] = list(fetched)
                        elif fetched:
                            cur_u.extend(fetched)
                        self._user_refresh_ts[(user_id, m_key)] = time.time()
                    cache_key = (user_id, m_key)
        elif need_bg_refresh:
            self.refresh_cache_in_background(session_factory, user_id=user_id, mood=m_key)

        # 1. Извлекаем воспроизводимого кандидата из сети
        while True:
            with self._lock:
                pool = self._user_caches.get(cache_key)
                if not pool:
                    break
                cand = dict(pool.pop(0))

            if not (cand.get("preview_url") or cand.get("file_path")):
                continue

            if not _is_track_in_library(db, cand.get("artist", ""), cand.get("title", "")):
                cand["is_preview"] = True
                reason_base = cand.get("discovery_reason", "Новая музыка")
                if not has_ingestion:
                    cand["discovery_reason"] = f"30с демо (нет плагинов скачивания) • {reason_base}"
                elif "30с демо" not in reason_base:
                    cand["discovery_reason"] = f"30с демо (пока буфер загружается) • {reason_base}"
                return cand

        if only_network:
            return None

        # Фоллбэк (только если не строгий сетевой режим): неслушанный трек фонотеки в том же mood
        disliked_sub = db.query(UserReaction.track_id).filter(UserReaction.is_disliked == True)
        if user_id is not None:
            disliked_sub = disliked_sub.filter(or_(UserReaction.user_id == user_id, UserReaction.user_id.is_(None)))
        else:
            disliked_sub = disliked_sub.filter(UserReaction.user_id.is_(None))

        history_join_cond = PlayHistory.track_id == Track.id
        if user_id is not None:
            history_join_cond = (PlayHistory.track_id == Track.id) & (PlayHistory.user_id == user_id)

        query = (
            db.query(Track)
            .outerjoin(PlayHistory, history_join_cond)
            .filter(PlayHistory.id.is_(None), Track.is_discovery == False, ~Track.id.in_(disliked_sub))
        )
        if recent_track_ids:
            query = query.filter(~Track.id.in_(set(recent_track_ids)))

        query = apply_mood_filter(query, mood)
        unplayed_local = query.order_by(func.random()).first()

        # Без активного настроения можно взять любой неслушанный трек; с активным mood чужое настроение не смешиваем
        if not unplayed_local and m_key == "default":
            fb_q = (
                db.query(Track)
                .outerjoin(PlayHistory, history_join_cond)
                .filter(PlayHistory.id.is_(None), Track.is_discovery == False, ~Track.id.in_(disliked_sub))
            )
            if recent_track_ids:
                fb_q = fb_q.filter(~Track.id.in_(set(recent_track_ids)))
            unplayed_local = fb_q.order_by(func.random()).first()

        if unplayed_local:
            return {
                "id": unplayed_local.id,
                "title": unplayed_local.title,
                "artist": unplayed_local.artist,
                "album": unplayed_local.album,
                "duration": unplayed_local.duration,
                "audio_format": unplayed_local.audio_format,
                "file_path": unplayed_local.file_path,
                "bpm": unplayed_local.bpm,
                "energy": unplayed_local.energy,
                "valence": unplayed_local.valence,
                "is_discovery": True,
                "discovery_reason": "Открытие из вашей коллекции"
            }

        return None


# Глобальный синглтон движка открытий
discovery_engine = DiscoveryEngine()
