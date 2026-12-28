"""
Sentinel Connect — Модуль удаленного управления воспроизведением (Remote Control / Connect).
Позволяет устройствам пользователя (Android, PC Desktop, Web) обнаруживать друг друга
и синхронизировать воспроизведение через двусторонний WebSocket-канал.
"""

import time
import asyncio
import logging
import secrets
import threading
import urllib.parse
from typing import Optional, Dict, Any, List, Callable
from collections import defaultdict
from pydantic import BaseModel
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from core.config import settings
from database.db import get_db, SessionLocal
from database.models import User, SessionToken, UserDevice, Track, UserReaction, utc_now, apply_user_reactions_to_tracks
from api.deps import get_current_user, _extract_bearer_token, _authenticate_session_token
from recommendations.embeddings import invalidate_centroid_cache

logger = logging.getLogger("sentinel.remote")


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default

router = APIRouter(prefix="/remote", tags=["Sentinel Connect (Remote Control)"])


class ConnectedDevice:
    """Представление подключенного устройства в сессии пользователя."""
    def __init__(
        self,
        websocket: WebSocket,
        device_id: str,
        name: str,
        device_type: str,
        user_id: int
    ):
        self._websocket = websocket
        self.device_id = device_id
        self.name = name
        self.device_type = device_type  # "player", "remote", "hybrid"
        self.user_id = user_id
        self.connected_at = time.time()
        self._last_seen = time.time()
        self._state: Dict[str, Any] = {
            "is_playing": False,
            "is_flow": False,
            "current_track": None,
            "position_ms": 0,
            "duration_ms": 0,
            "queue_index": 0,
            "queue": [],
            "volume": 1.0,
            "is_muted": False,
            "repeat_mode": "off",
            "is_shuffle": False,
            "equalizer": None,
            "limiter": None,
        }

    def is_same_socket(self, websocket: WebSocket) -> bool:
        return self._websocket == websocket

    async def send_json(self, data: Dict[str, Any]) -> bool:
        try:
            await self._websocket.send_json(data)
            return True
        except Exception as e:
            logger.debug(f"[Remote] Ошибка отправки в сокет: {e}")
            return False

    async def close_socket(self, code: int = status.WS_1000_NORMAL_CLOSURE) -> None:
        try:
            await self._websocket.close(code=code)
        except Exception:
            pass

    def get_playback_snapshot(self) -> Optional[Dict[str, Any]]:
        cur_track = self._state.get("current_track")
        if not cur_track:
            return None
        return {
            "current_track": cur_track,
            "position_ms": _safe_int(self._state.get("position_ms"), 0),
            "duration_ms": _safe_int(self._state.get("duration_ms"), 0),
            "queue_index": _safe_int(self._state.get("queue_index"), 0),
            "queue": self._state.get("queue", []),
            "device_name": self.name,
            "saved_at": time.time(),
        }

    def get_party_seed(self) -> tuple[Optional[Any], bool, int]:
        return (
            self._state.get("current_track"),
            bool(self._state.get("is_playing", False)),
            _safe_int(self._state.get("position_ms"), 0),
        )

    def update_track_reaction(self, track_id: int, is_liked: bool, is_disliked: bool) -> bool:
        updated = False
        cur_t = self._state.get("current_track")
        if isinstance(cur_t, dict) and cur_t.get("id") == track_id:
            cur_t["is_liked"] = is_liked
            cur_t["is_disliked"] = is_disliked
            updated = True

        queue = self._state.get("queue")
        if isinstance(queue, list):
            for item in queue:
                if isinstance(item, dict) and item.get("id") == track_id:
                    item["is_liked"] = is_liked
                    item["is_disliked"] = is_disliked
                    updated = True
        return updated

    def collect_tracks_for_enrichment(self, new_state: Dict[str, Any]) -> List[int]:
        """Собирает положительные ID треков из payload для пакетного обогащения реакций вне lock."""
        tids: set[int] = set()
        cur_t = new_state.get("current_track")
        if isinstance(cur_t, dict) and cur_t.get("id") is not None:
            try:
                tid = int(cur_t["id"])
                if tid > 0:
                    tids.add(tid)
            except (ValueError, TypeError):
                pass
        queue = new_state.get("queue")
        if isinstance(queue, list):
            for q_t in queue:
                if isinstance(q_t, dict) and q_t.get("id") is not None and ("is_liked" not in q_t or q_t["is_liked"] is None):
                    try:
                        qid = int(q_t["id"])
                        if qid > 0:
                            tids.add(qid)
                    except (ValueError, TypeError):
                        pass
        return list(tids)

    def apply_state_update(
        self,
        new_state: Dict[str, Any],
        enrich_fn: Optional[Callable[[Dict[str, Any], int], None]] = None,
        enrich_batch_fn: Optional[Callable[[List[tuple[Dict[str, Any], int]]], None]] = None,
        prefetched_reactions: Optional[Dict[int, tuple[bool, bool]]] = None,
    ) -> None:
        self._last_seen = time.time()
        for k, v in new_state.items():
            if k in self._state:
                if k in ("position_ms", "duration_ms", "queue_index"):
                    self._state[k] = _safe_int(v, 0)
                else:
                    self._state[k] = v

        to_enrich: List[tuple[Dict[str, Any], int]] = []

        def _apply_or_queue(t_dict: Dict[str, Any], tid: int, force_check: bool) -> None:
            if prefetched_reactions is not None and tid in prefetched_reactions:
                is_l, is_d = prefetched_reactions[tid]
                t_dict["is_liked"] = is_l
                t_dict["is_disliked"] = is_d
            elif enrich_batch_fn or enrich_fn:
                to_enrich.append((t_dict, tid))
            elif force_check:
                t_dict.setdefault("is_liked", False)
                t_dict.setdefault("is_disliked", False)

        cur_t = self._state.get("current_track")
        if isinstance(cur_t, dict):
            if not cur_t.get("audio_format"):
                cur_t["audio_format"] = cur_t.get("format") or "mp3"
            raw_id = cur_t.get("id")
            if raw_id is not None:
                try:
                    tid = int(raw_id)
                except (ValueError, TypeError):
                    tid = None
                if tid and tid > 0:
                    _apply_or_queue(cur_t, tid, True)
                else:
                    cur_t.setdefault("is_liked", False)
                    cur_t.setdefault("is_disliked", False)

        queue = self._state.get("queue")
        if isinstance(queue, list):
            for q_t in queue:
                if isinstance(q_t, dict):
                    if not q_t.get("audio_format"):
                        q_t["audio_format"] = q_t.get("format") or "mp3"
                    raw_qid = q_t.get("id")
                    if raw_qid is not None:
                        try:
                            qid = int(raw_qid)
                        except (ValueError, TypeError):
                            qid = None
                        if qid and qid > 0 and ("is_liked" not in q_t or q_t["is_liked"] is None or (prefetched_reactions and qid in prefetched_reactions)):
                            _apply_or_queue(q_t, qid, False)

        if to_enrich:
            if enrich_batch_fn:
                enrich_batch_fn(to_enrich)
            elif enrich_fn:
                for t_dict, t_id in to_enrich:
                    enrich_fn(t_dict, t_id)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.device_id,
            "name": self.name,
            "type": self.device_type,
            "connected_at": self.connected_at,
            "last_seen": self._last_seen,
            "can_play": self.device_type in ("player", "hybrid"),
            **self._state
        }


class RemoteConnectionManager:
    """Менеджер активных подключений Sentinel Connect, сгруппированных по пользователям."""
    def __init__(self):
        # user_id -> dict[device_id, ConnectedDevice]
        self._connections: Dict[int, Dict[str, ConnectedDevice]] = defaultdict(dict)
        self._last_playback_session: Dict[int, Dict[str, Any]] = {}
        self._party_sessions: Dict[int, Dict[str, Any]] = {}
        self._ws_tickets: Dict[str, tuple[int, float]] = {}
        self._state_lock = threading.RLock()
        self._lock = asyncio.Lock()

    def create_ws_ticket(self, user_id: int, ttl_seconds: float = 60.0) -> str:
        now = time.time()
        with self._state_lock:
            if len(self._ws_tickets) >= 1000:
                expired = [k for k, (_, exp) in self._ws_tickets.items() if exp < now]
                for k in expired:
                    self._ws_tickets.pop(k, None)
                if len(self._ws_tickets) >= 1000:
                    self._ws_tickets.clear()
            ticket = secrets.token_urlsafe(32)
            self._ws_tickets[ticket] = (int(user_id), now + max(10.0, float(ttl_seconds)))
            return ticket

    def consume_ws_ticket(self, ticket: Optional[str]) -> Optional[int]:
        if not ticket or not isinstance(ticket, str):
            return None
        with self._state_lock:
            entry = self._ws_tickets.pop(ticket.strip(), None)
        if not entry:
            return None
        user_id, expires_at = entry
        if expires_at < time.time():
            return None
        return user_id

    async def connect(self, device: ConnectedDevice):
        with self._state_lock:
            existing = self._connections[device.user_id].get(device.device_id)
            self._connections[device.user_id][device.device_id] = device

        # Закрываем старый сокет за пределами блокировки
        if existing:
            await existing.close_socket(code=status.WS_1000_NORMAL_CLOSURE)

        logger.info(f"[Remote] Устройство подключено: {device.name} ({device.device_id}) для пользователя {device.user_id}")

        # Отправляем вновь подключенному устройству список всех устройств и его подтверждение
        await device.send_json({
            "type": "welcome",
            "device_id": device.device_id,
            "devices": self.get_user_devices(device.user_id)
        })

        # Уведомляем все остальные устройства пользователя о появлении нового
        await self.broadcast_devices(device.user_id, exclude_device_id=device.device_id)

    async def disconnect(self, user_id: int, device_id: str, websocket: Optional[WebSocket] = None):
        with self._state_lock:
            user_devs = self._connections.get(user_id)
            if user_devs and device_id in user_devs:
                dev = user_devs[device_id]
                if websocket is not None and not dev.is_same_socket(websocket):
                    return

                snapshot = dev.get_playback_snapshot()
                if snapshot:
                    self._last_playback_session[user_id] = snapshot
                del user_devs[device_id]
                if not user_devs:
                    del self._connections[user_id]
                logger.info(f"[Remote] Устройство отключено: {device_id} (user {user_id})")

        # Оповещаем оставшиеся устройства
        await self.broadcast_devices(user_id)
        # Выход из активной сессии совместного воспроизведения Party Mode
        await self.leave_party(user_id, device_id)

    async def disconnect_user(self, user_id: int):
        """Принудительно отключает все активные устройства и очищает сессии пользователя."""
        with self._state_lock:
            devs = list(self._connections.pop(user_id, {}).values())
            self._last_playback_session.pop(user_id, None)
            self._party_sessions.pop(user_id, None)

        for dev in devs:
            await dev.close_socket(code=1008)

    def register_device(self, device: ConnectedDevice) -> None:
        """Регистрирует устройство в пуле активных подключений без отправки WebSocket-сообщений."""
        with self._state_lock:
            self._connections[device.user_id][device.device_id] = device

    def set_last_playback_session(self, user_id: int, session: Dict[str, Any]) -> None:
        """Сохраняет последнюю сессию воспроизведения пользователя."""
        with self._state_lock:
            self._last_playback_session[user_id] = session

    def clear_user_data(self, user_id: int) -> None:
        """Очищает подключения и кэш сессии пользователя (без закрытия сокетов)."""
        with self._state_lock:
            self._connections.pop(user_id, None)
            self._last_playback_session.pop(user_id, None)
            self._party_sessions.pop(user_id, None)

    def get_party_info(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._state_lock:
            party = self._party_sessions.get(user_id)
            if not party:
                return None
            now = time.time()
            elapsed_ms = int((now - party["anchor_server_time"]) * 1000) if party["is_playing"] else 0
            computed_pos_ms = _safe_int(party.get("anchor_position_ms"), 0) + elapsed_ms
            if party.get("track") and isinstance(party["track"], dict) and party["track"].get("duration"):
                try:
                    dur_ms = int(float(party["track"]["duration"]) * 1000)
                    if dur_ms > 0:
                        computed_pos_ms = min(computed_pos_ms, dur_ms)
                except Exception:
                    pass

            user_devs = self._connections.get(user_id, {})
            members_list = [
                {
                    "device_id": did,
                    "name": user_devs[did].name if did in user_devs else did,
                    "is_host": did == party["host_device_id"]
                }
                for did in list(party["members"])
            ]
            return {
                "party_id": party["party_id"],
                "name": party["name"],
                "host_device_id": party["host_device_id"],
                "is_playing": party["is_playing"],
                "current_track": party["track"],
                "anchor_position_ms": party["anchor_position_ms"],
                "anchor_server_time": party["anchor_server_time"],
                "computed_position_ms": computed_pos_ms,
                "members": members_list
            }

    async def create_party(self, user_id: int, host_device_id: str, name: Optional[str] = None) -> Dict[str, Any]:
        with self._state_lock:
            user_devs = self._connections.get(user_id, {})
            host = user_devs.get(host_device_id)
            cur_track, is_playing, pos_ms = host.get_party_seed() if host else (None, False, 0)

            party_id = f"party_{user_id}_{int(time.time())}"
            party = {
                "party_id": party_id,
                "name": name or f"Party ({host.name if host else 'Master'})",
                "host_device_id": host_device_id,
                "user_id": user_id,
                "members": {host_device_id},
                "track": cur_track,
                "is_playing": is_playing,
                "anchor_position_ms": pos_ms,
                "anchor_server_time": time.time(),
                "created_at": time.time()
            }
            self._party_sessions[user_id] = party
            info = self.get_party_info(user_id)
        await self._broadcast_party_update(user_id, exclude_device_id=host_device_id)
        return info

    async def join_party(self, user_id: int, device_id: str) -> Optional[Dict[str, Any]]:
        with self._state_lock:
            party = self._party_sessions.get(user_id)
            if not party:
                return None
            party["members"].add(device_id)
            info = self.get_party_info(user_id)
        await self._broadcast_party_update(user_id, exclude_device_id=device_id)
        return info

    async def leave_party(self, user_id: int, device_id: str) -> bool:
        closed = False
        with self._state_lock:
            party = self._party_sessions.get(user_id)
            if not party or device_id not in party["members"]:
                return False
            party["members"].remove(device_id)
            if not party["members"] or device_id == party["host_device_id"]:
                del self._party_sessions[user_id]
                closed = True
        if closed:
            await self._broadcast_to_user(user_id, {"type": "party_closed"})
            return True
        await self._broadcast_party_update(user_id, exclude_device_id=device_id)
        return True

    async def _broadcast_party_update(self, user_id: int, exclude_device_id: Optional[str] = None):
        info = self.get_party_info(user_id)
        if info:
            msg = {"type": "party_update", "party": info}
            await self._broadcast_to_user(user_id, msg, exclude_device_id=exclude_device_id)

    async def broadcast_party_sync(self, user_id: int):
        info = self.get_party_info(user_id)
        if not info:
            return
        msg = {"type": "party_sync", "party": info}
        with self._state_lock:
            party = self._party_sessions.get(user_id)
            if not party:
                return
            user_devs = self._connections.get(user_id, {})
            member_devs = [user_devs[did] for did in list(party["members"]) if did in user_devs]
        tasks = [dev.send_json(msg) for dev in member_devs]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def get_last_playback_session(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._state_lock:
            sess = self._last_playback_session.get(user_id)
            return dict(sess) if isinstance(sess, dict) else sess

    def get_user_devices(self, user_id: int) -> List[Dict[str, Any]]:
        with self._state_lock:
            user_devs = self._connections.get(user_id, {})
            return [dev.to_dict() for dev in list(user_devs.values())]

    async def broadcast_devices(self, user_id: int, exclude_device_id: Optional[str] = None):
        """Отправляет обновленный список устройств всем подключенным клиентам пользователя."""
        devices_list = self.get_user_devices(user_id)
        msg = {
            "type": "devices_update",
            "devices": devices_list
        }
        await self._broadcast_to_user(user_id, msg, exclude_device_id=exclude_device_id)

    def _fetch_reactions_map(self, track_ids: List[int], user_id: Optional[int]) -> Dict[int, tuple[bool, bool]]:
        """Читает актуальные реакции треков из БД одним SQL-запросом (без удерживания lock)."""
        clean_ids = list({tid for tid in track_ids if tid and tid > 0})
        if not clean_ids:
            return {}
        reactions_map: Dict[int, tuple[bool, bool]] = {}
        try:
            with SessionLocal() as db:
                tracks = db.query(Track).filter(Track.id.in_(clean_ids)).all()
                apply_user_reactions_to_tracks(db, tracks, user_id)
                for tr in tracks:
                    reactions_map[tr.id] = (bool(tr.is_liked), bool(tr.is_disliked))
        except Exception as e:
            logger.debug(f"[Remote] Ошибка пакетного чтения реакций: {e}")
        return reactions_map

    def _enrich_tracks_reactions(self, pairs: List[tuple[Dict[str, Any], int]], user_id: Optional[int] = None) -> None:
        """Пакетно обогащает словари треков актуальным статусом реакций (1 SQL-запрос вместо N+1)."""
        track_ids = list({tid for _, tid in pairs if tid and tid > 0})
        if not track_ids:
            return
        reactions_map = self._fetch_reactions_map(track_ids, user_id)
        for track_dict, tid in pairs:
            if tid in reactions_map:
                is_l, is_d = reactions_map[tid]
                track_dict["is_liked"] = is_l
                track_dict["is_disliked"] = is_d
            else:
                track_dict.setdefault("is_liked", False)
                track_dict.setdefault("is_disliked", False)

    def _enrich_track_reactions(self, track_dict: Dict[str, Any], track_id: int, user_id: Optional[int] = None):
        """Обогащает словарь трека актуальным статусом реакций (is_liked, is_disliked) из БД."""
        self._enrich_tracks_reactions([(track_dict, track_id)], user_id=user_id)

    def _persist_user_reaction_sync(self, user_id: int, track_id: int, is_liked: bool, is_disliked: bool) -> None:
        """Сохраняет реакцию из Sentinel Connect SET_REACTION в БД."""
        try:
            with SessionLocal() as db:
                track = db.query(Track).filter(Track.id == track_id).first()
                if not track:
                    return
                rx = (
                    db.query(UserReaction)
                    .filter(UserReaction.user_id == user_id, UserReaction.track_id == track_id)
                    .first()
                )
                if not rx:
                    rx = UserReaction(user_id=user_id, track_id=track_id, is_liked=bool(is_liked), is_disliked=bool(is_disliked))
                    db.add(rx)
                else:
                    rx.is_liked = bool(is_liked)
                    rx.is_disliked = bool(is_disliked)
                db.commit()
                invalidate_centroid_cache()

                try:
                    from recommendations.buffer_manager import discovery_buffer_manager
                    user_row = db.query(User.is_admin).filter(User.id == user_id).first()
                    is_admin = bool(user_row[0]) if user_row else False
                    discovery_buffer_manager.handle_user_reaction(
                        track_id,
                        is_like=bool(is_liked),
                        is_disliked=bool(is_disliked),
                        db=db,
                        user_id=user_id,
                        is_admin=is_admin,
                    )
                except Exception as be:
                    logger.debug(f"[Remote] Ошибка буфера при SET_REACTION: {be}")
        except Exception as e:
            logger.debug(f"[Remote] Ошибка сохранения SET_REACTION в БД: {e}")

    async def sync_track_reaction(self, user_id: int, track_id: int, is_liked: bool, is_disliked: bool):
        """Мгновенно обновляет реакцию в активном треке и очередях всех устройств пользователя."""
        msgs: List[Dict[str, Any]] = []
        with self._state_lock:
            user_devs = self._connections.get(user_id, {})
            for dev in list(user_devs.values()):
                if dev.update_track_reaction(track_id, is_liked, is_disliked):
                    msgs.append({
                        "type": "device_state",
                        "device_id": dev.device_id,
                        "device": dev.to_dict(),
                    })

        for msg in msgs:
            await self._broadcast_to_user(user_id, msg)

    async def update_device_state(self, user_id: int, device_id: str, new_state: Dict[str, Any]):
        """Обновляет состояние плеера устройства и транслирует его всем остальным устройствам."""
        party_sync_needed = False
        device_dict = None

        with self._state_lock:
            device = self._connections.get(user_id, {}).get(device_id)
            if not device:
                return
            tids_to_fetch = device.collect_tracks_for_enrichment(new_state)

        # Обогащение из БД выполняется строго ВНЕ _state_lock и ВНЕ event loop
        prefetched_reactions: Dict[int, tuple[bool, bool]] = {}
        if tids_to_fetch:
            prefetched_reactions = await asyncio.to_thread(self._fetch_reactions_map, tids_to_fetch, user_id)

        with self._state_lock:
            user_devs = self._connections.get(user_id, {})
            device = user_devs.get(device_id)
            if not device:
                return

            device.apply_state_update(new_state, prefetched_reactions=prefetched_reactions)

            snapshot = device.get_playback_snapshot()
            if snapshot:
                self._last_playback_session[user_id] = snapshot

            # Синхронизация Party Mode, если данное устройство является хостом группы
            party = self._party_sessions.get(user_id)
            if party and party["host_device_id"] == device_id:
                if "current_track" in new_state:
                    party["track"] = new_state["current_track"]
                if "is_playing" in new_state:
                    party["is_playing"] = bool(new_state["is_playing"])
                if "position_ms" in new_state:
                    party["anchor_position_ms"] = _safe_int(new_state.get("position_ms"), party.get("anchor_position_ms", 0))
                party["anchor_server_time"] = time.time()
                party_sync_needed = True

            device_dict = device.to_dict()

        if party_sync_needed:
            await self.broadcast_party_sync(user_id)

        msg = {
            "type": "device_state",
            "device_id": device_id,
            "device": device_dict
        }
        await self._broadcast_to_user(user_id, msg, exclude_device_id=device_id)

    async def send_command(
        self,
        user_id: int,
        from_device_id: str,
        target_device_id: str,
        command: str,
        payload: Optional[Dict[str, Any]] = None
    ) -> bool:
        """Пересылает команду управления целевому плееру."""
        cmd_upper = command.upper()
        if cmd_upper == "SET_REACTION" and payload and "track_id" in payload:
            try:
                t_id = int(payload.get("track_id"))
                is_l = bool(payload.get("is_liked", False))
                is_d = bool(payload.get("is_disliked", False))
                if t_id > 0:
                    await asyncio.to_thread(self._persist_user_reaction_sync, user_id, t_id, is_l, is_d)
                await self.sync_track_reaction(user_id, t_id, is_l, is_d)
            except Exception:
                pass

        party_sync_needed = False
        target = None
        with self._state_lock:
            party = self._party_sessions.get(user_id)
            if party and (from_device_id == party["host_device_id"] or target_device_id == party["host_device_id"]):
                party["anchor_server_time"] = time.time()
                if payload and "position_ms" in payload:
                    party["anchor_position_ms"] = _safe_int(payload.get("position_ms"), party.get("anchor_position_ms", 0))
                if cmd_upper == "PAUSE":
                    party["is_playing"] = False
                elif cmd_upper in ("PLAY", "PLAY_TRACK"):
                    party["is_playing"] = True
                party_sync_needed = True

            user_devs = self._connections.get(user_id, {})
            target = user_devs.get(target_device_id)

        if party_sync_needed:
            await self.broadcast_party_sync(user_id)

        if not target:
            logger.warning(f"[Remote] Целевое устройство {target_device_id} не найдено в сети")
            return False

        msg = {
            "type": "command",
            "from_device_id": from_device_id,
            "command": cmd_upper,
            "payload": payload or {}
        }
        return await target.send_json(msg)

    async def _broadcast_to_user(self, user_id: int, message: Dict[str, Any], exclude_device_id: Optional[str] = None):
        with self._state_lock:
            user_devs = [
                dev for dev in list(self._connections.get(user_id, {}).values())
                if not (exclude_device_id and dev.device_id == exclude_device_id)
            ]
        if not user_devs:
            return
        tasks = [dev.send_json(message) for dev in user_devs]
        await asyncio.gather(*tasks, return_exceptions=True)


# Глобальный инстанс менеджера удаленных подключений
remote_manager = RemoteConnectionManager()


# --- Pydantic Схемы для REST API ---

class RemoteCommandRequest(BaseModel):
    target_device_id: str
    command: str  # PLAY, PAUSE, TOGGLE_PLAY, NEXT, PREV, SEEK, SET_VOLUME, PLAY_TRACK, SHUFFLE, REPEAT
    payload: Optional[Dict[str, Any]] = None


class PartyActionRequest(BaseModel):
    device_id: str
    name: Optional[str] = None


# --- REST Эндпоинты ---

@router.get("/party")
async def get_party_status(current_user: User = Depends(get_current_user)):
    """Возвращает статус текущей сессии совместного синхронного воспроизведения (Party Mode)."""
    info = remote_manager.get_party_info(current_user.id)
    return {"active": bool(info), "party": info}


@router.post("/party/create")
async def create_party_endpoint(payload: PartyActionRequest, current_user: User = Depends(get_current_user)):
    """Создает сессию Party Mode, назначая вызывающее устройство хостом."""
    party = await remote_manager.create_party(current_user.id, payload.device_id, payload.name)
    return {"status": "created", "party": party}


@router.post("/party/join")
async def join_party_endpoint(payload: PartyActionRequest, current_user: User = Depends(get_current_user)):
    """Подключает устройство к активной сессии совместного воспроизведения."""
    party = await remote_manager.join_party(current_user.id, payload.device_id)
    if not party:
        raise HTTPException(status_code=404, detail="Активная сессия Party Mode не найдена")
    return {"status": "joined", "party": party}


@router.post("/party/leave")
async def leave_party_endpoint(payload: PartyActionRequest, current_user: User = Depends(get_current_user)):
    """Отключает устройство от сессии совместного воспроизведения."""
    left = await remote_manager.leave_party(current_user.id, payload.device_id)
    return {"status": "left" if left else "not_in_party"}


def _is_station_device(device_id: Optional[str], name: Optional[str], device_type: Optional[str] = None) -> bool:
    did = (device_id or "").lower()
    dname = (name or "").lower()
    dtype = (device_type or "").lower()
    if dtype == "station" or did.startswith(("station_", "yandex_", "speaker_", "sentinel-station")):
        return True
    return any(k in dname for k in ("станц", "station", "яндекс", "alice", "алис", "колонк"))


@router.get("/status")
async def get_remote_status(
    device_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Проверяет:
    1. Существует ли вообще ПК у пользователя (в базе известных устройств или истории сессий).
    2. Находится ли ПК прямо сейчас в сети (активен ли сокет Sentinel Connect).
    3. Возвращает данные об устройстве для предложения выбора воспроизведения на клиенте.
    """
    online_devices = remote_manager.get_user_devices(current_user.id)
    # Исключаем отправляющее запрос устройство и умные колонки из кандидатов ПК
    candidate_devices = [
        d for d in online_devices
        if not (device_id and d.get("id") == device_id)
        and not _is_station_device(d.get("id"), d.get("name"), d.get("type"))
    ]

    # Находим онлайн-плеер (ПК / Desktop / Браузер), приоритет отдается dedicated плеерам
    online_pc = next((d for d in candidate_devices if d.get("type") == "player"), None)
    if not online_pc:
        online_pc = next((d for d in candidate_devices if any(k in (d.get("name") or "").lower() for k in ["компьютер", "desktop", "пк", "pc", "web", "windows", "linux", "mac"])), None)
    if not online_pc:
        online_pc = next((d for d in candidate_devices if d.get("can_play")), None)

    # Ищем в базе сохраненных устройств, исключая колонки
    known_pcs = [
        d for d in db.query(UserDevice).filter(
            UserDevice.user_id == current_user.id,
            UserDevice.device_type.in_(["player", "hybrid"])
        ).all()
        if not _is_station_device(d.device_id, d.name, d.device_type)
    ]

    # Проверяем токены сессий (если ПК входил ранее, но сокет еще не регистрировался)
    has_pc_in_sessions = False
    session_pc_name = "Windows ПК (Desktop)"
    sessions = db.query(SessionToken).filter(SessionToken.user_id == current_user.id).all()
    for s in sessions:
        d_name = (s.device_name or "").lower()
        if _is_station_device(None, s.device_name):
            continue
        if any(keyword in d_name for keyword in ["desktop", "web", "pc", "пк", "windows", "linux", "mac"]):
            has_pc_in_sessions = True
            session_pc_name = s.device_name
            break

    has_pc = bool(online_pc) or bool(known_pcs) or has_pc_in_sessions
    is_pc_online = bool(online_pc)

    pc_info = None
    if online_pc:
        pc_info = {
            "id": online_pc["id"],
            "name": online_pc["name"],
            "type": online_pc.get("type", "player"),
            "can_play": True,
            "is_online": True,
            "is_playing": online_pc.get("is_playing", False),
            "current_track": online_pc.get("current_track"),
            "position_ms": online_pc.get("position_ms", 0),
            "duration_ms": online_pc.get("duration_ms", 0),
            "queue": online_pc.get("queue", []),
            "equalizer": online_pc.get("equalizer"),
            "limiter": online_pc.get("limiter")
        }
    elif known_pcs:
        last_pc = sorted(known_pcs, key=lambda x: str(x.last_seen_at or ""), reverse=True)[0]
        pc_info = {
            "id": last_pc.device_id,
            "name": last_pc.name,
            "type": last_pc.device_type,
            "can_play": True,
            "is_online": False,
            "is_playing": False,
            "current_track": None,
            "position_ms": 0,
            "duration_ms": 0,
            "queue": []
        }
    elif has_pc_in_sessions:
        pc_info = {
            "id": "known_pc_session",
            "name": session_pc_name,
            "type": "player",
            "can_play": True,
            "is_online": False,
            "is_playing": False,
            "current_track": None,
            "position_ms": 0,
            "duration_ms": 0,
            "queue": []
        }

    last_session = remote_manager.get_last_playback_session(current_user.id)
    # Если есть активное онлайн-устройство с треком (например, мобильный телефон), используем его сессию, если она новее
    active_device = next((d for d in online_devices if d.get("current_track")), None)
    if active_device:
        dev_time = active_device.get("last_seen", time.time())
        if not last_session or dev_time >= last_session.get("saved_at", 0):
            last_session = {
                "current_track": active_device.get("current_track"),
                "position_ms": active_device.get("position_ms", 0),
                "duration_ms": active_device.get("duration_ms", 0),
                "queue": active_device.get("queue", []),
                "device_name": active_device.get("name"),
                "saved_at": dev_time
            }

    return {
        "has_pc": has_pc,
        "is_pc_online": is_pc_online,
        "pc_device": pc_info,
        "online_devices": online_devices,
        "last_playback_session": last_session
    }


@router.get("/devices")
async def get_online_devices(current_user: User = Depends(get_current_user)):
    """Возвращает список всех активных устройств текущего пользователя."""
    return {"devices": remote_manager.get_user_devices(current_user.id)}


@router.post("/command")
async def send_remote_command(
    req: RemoteCommandRequest,
    current_user: User = Depends(get_current_user)
):
    """Отправляет команду воспроизведения целевому устройству через REST (альтернатива сокету)."""
    success = await remote_manager.send_command(
        user_id=current_user.id,
        from_device_id="rest_api",
        target_device_id=req.target_device_id,
        command=req.command,
        payload=req.payload
    )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Устройство не найдено или офлайн"
        )
    return {"status": "ok", "delivered": True}


# --- WebSocket Эндпоинт ---

@router.post("/ws-ticket")
def issue_ws_ticket(current_user: User = Depends(get_current_user)):
    """Выдает одноразовый короткоживущий тикет (60 сек) для подключения к WebSocket без передачи токен-сессии в URL."""
    return {
        "ticket": remote_manager.create_ws_ticket(current_user.id),
        "expires_in": 60,
    }


@router.websocket("/ws")
async def remote_websocket_endpoint(
    websocket: WebSocket,
    ticket: Optional[str] = Query(None),
    device_id: str = Query(...),
    device_name: str = Query("Устройство"),
    device_type: str = Query("hybrid")  # "player", "remote", "hybrid"
):
    """
    Полнодуплексный WebSocket шлюз Sentinel Connect.
    Аутентификация: заголовок Authorization: Bearer <token> (Desktop/Android/Station)
    или одноразовый короткоживущий ?ticket=<ws_ticket> (браузерный WebSocket).
    """
    clean_device_id = str(device_id).strip()[:128]
    clean_device_name = str(device_name).strip()[:128] or "Устройство"
    clean_device_type = str(device_type).strip()[:32]
    if clean_device_type not in ("player", "remote", "hybrid", "station"):
        clean_device_type = "hybrid"

    origin = websocket.headers.get("origin")
    if origin:
        import re
        cors_origins = settings.get_cors_origins()
        req_host = (websocket.headers.get("host") or "").strip().lower()
        try:
            origin_netloc = urllib.parse.urlparse(origin).netloc.lower()
        except Exception:
            origin_netloc = ""
        is_same_origin = bool(req_host and origin_netloc and origin_netloc == req_host)
        is_allowed = (
            is_same_origin
            or (origin in cors_origins)
            or bool(
                re.match(r"^(https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|100\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+|([a-z0-9-]+\.)?localhost)(:\d+)?|(tauri|https?)://([a-z0-9-]+\.)*localhost(:\d+)?)$", origin)
            )
        )
        if not is_allowed:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

    await websocket.accept()

    # Аутентификация пользователя по Bearer-заголовку или одноразовому WS-тикету
    user_id: Optional[int] = None
    bearer = _extract_bearer_token(websocket.headers.get("authorization"))
    ticket_user_id = remote_manager.consume_ws_ticket(ticket) if (not bearer and ticket) else None

    if bearer or ticket_user_id is not None:
        with SessionLocal() as db:
            if bearer:
                try:
                    auth_user = _authenticate_session_token(bearer, db)
                    user_id = auth_user.id
                except HTTPException:
                    user_id = None
            elif ticket_user_id is not None:
                user_row = db.query(User.id).filter(User.id == ticket_user_id).first()
                if user_row:
                    user_id = user_row[0]

            # Фиксируем устройство в базе известных устройств внутри открытой сессии БД
            if user_id:
                try:
                    known = db.query(UserDevice).filter(
                        UserDevice.user_id == user_id,
                        UserDevice.device_id == clean_device_id
                    ).first()
                    if known:
                        known.name = clean_device_name
                        known.device_type = clean_device_type
                        known.last_seen_at = utc_now()
                    else:
                        known = UserDevice(
                            user_id=user_id,
                            device_id=clean_device_id,
                            name=clean_device_name,
                            device_type=clean_device_type,
                            last_seen_at=utc_now()
                        )
                        db.add(known)
                    db.commit()
                except Exception as e:
                    db.rollback()
                    logger.warning(f"[Remote] Ошибка регистрации устройства: {e}")

    if not user_id:
        await websocket.send_json({
            "type": "error",
            "message": "Недействительный или истекший токен авторизации"
        })
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    device = ConnectedDevice(
        websocket=websocket,
        device_id=clean_device_id,
        name=clean_device_name,
        device_type=clean_device_type,
        user_id=user_id
    )

    await remote_manager.connect(device)

    try:
        while True:
            data = await websocket.receive_json()
            if not isinstance(data, dict):
                continue
            action = str(data.get("action") or "").lower()

            if action == "state_update":
                # Обновление состояния текущего плеера (прогресс, трек, статус)
                state_data = data.get("state")
                if isinstance(state_data, dict):
                    await remote_manager.update_device_state(user_id, device.device_id, state_data)

            elif action == "command":
                # Отправка команды конкретному устройству
                target_id = data.get("target_device_id")
                cmd = data.get("command")
                payload = data.get("payload")
                if target_id and cmd and isinstance(target_id, str) and isinstance(cmd, str):
                    clean_payload = payload if isinstance(payload, dict) else {}
                    await remote_manager.send_command(
                        user_id=user_id,
                        from_device_id=device.device_id,
                        target_device_id=target_id.strip(),
                        command=cmd.strip(),
                        payload=clean_payload
                    )

            elif action == "ping":
                await websocket.send_json({"type": "pong", "time": time.time()})

            elif action == "request_devices":
                await websocket.send_json({
                    "type": "devices_update",
                    "devices": remote_manager.get_user_devices(user_id)
                })

            elif action == "party_create":
                name = data.get("name")
                p = await remote_manager.create_party(user_id, device.device_id, name)
                await websocket.send_json({"type": "party_created", "party": p})

            elif action == "party_join":
                p = await remote_manager.join_party(user_id, device.device_id)
                if p:
                    await websocket.send_json({"type": "party_joined", "party": p})
                else:
                    await websocket.send_json({"type": "error", "message": "Сессия Party Mode не найдена"})

            elif action == "party_leave":
                await remote_manager.leave_party(user_id, device.device_id)
                await websocket.send_json({"type": "party_left"})

            elif action == "party_info":
                p = remote_manager.get_party_info(user_id)
                await websocket.send_json({"type": "party_info", "party": p})

    except WebSocketDisconnect:
        await remote_manager.disconnect(user_id, device.device_id, websocket)
    except Exception as e:
        logger.warning(f"[Remote] Ошибка соединения {device.device_id}: {e}")
        await remote_manager.disconnect(user_id, device.device_id, websocket)
