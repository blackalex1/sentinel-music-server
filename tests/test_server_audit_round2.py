"""
Регрессионные тесты для исправлений аудита сервера (мультипользовательская изоляция,
IDOR, SSRF, отзыв media-токена, Sentinel Connect, поиск и целостность файлов).
"""

import os
import socket
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import pytest

from database.models import Track, User, SessionToken, Playlist, UserReaction
from core.security import (
    hash_password,
    generate_session_token,
    create_media_token,
    is_safe_track_file_path,
)
from api.deps import _authenticate_session_token
from api.remote import remote_manager, ConnectedDevice
from recommendations.vibe_engine import VibeEngine
from recommendations.embeddings import compute_user_taste_centroid, serialize_vector, invalidate_centroid_cache
from recommendations.buffer_manager import DiscoveryBufferManager


def _create_user_with_headers(db_session, username: str, is_admin: bool = False):
    salt, p_hash = hash_password("TestPass123!")
    u = User(username=username, password_hash=p_hash, salt=salt, is_admin=is_admin)
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)

    tok = generate_session_token()
    sess = SessionToken(token=tok, user_id=u.id, device_name=f"{username}_dev")
    db_session.add(sess)
    db_session.commit()
    db_session.refresh(sess)
    return u, sess, {"Authorization": f"Bearer {tok}"}


def test_vibe_engine_and_centroid_isolated_between_users(client, db_session):
    invalidate_centroid_cache()
    u_a, _, headers_a = _create_user_with_headers(db_session, "iso_user_a")
    u_b, _, headers_b = _create_user_with_headers(db_session, "iso_user_b")

    v1 = [1.0, 0.9, 0.8, 0.7] + [0.0] * 12
    v2 = [0.1, 0.1, 0.2, 0.3] + [0.0] * 12
    t1 = Track(title="Track One", artist="Art A", duration=180, audio_format="mp3", file_path="/music/iso_1.mp3", embedding_json=serialize_vector(v1))
    t2 = Track(title="Track Two", artist="Art B", duration=180, audio_format="mp3", file_path="/music/iso_2.mp3", embedding_json=serialize_vector(v2))
    db_session.add_all([t1, t2])
    db_session.commit()

    # User A дизлайкает t1 и лайкает t2; User B лайкает t1 и не дизлайкает ничего
    assert client.post(f"/api/reaction/{t1.id}?is_like=false", headers=headers_a).status_code == 200
    assert client.post(f"/api/reaction/{t2.id}?is_like=true", headers=headers_a).status_code == 200
    assert client.post(f"/api/reaction/{t1.id}?is_like=true", headers=headers_b).status_code == 200

    # Поток для User A НИКОГДА не отдаёт t1
    for _ in range(8):
        res_a = client.get("/api/stream/next?discovery_ratio=0.0", headers=headers_a)
        assert res_a.status_code == 200
        assert res_a.json()["id"] == t2.id

    # Для User B трек t1 доступен и в Потоке (изоляция от дизлайка User A)
    eng_b = VibeEngine(db_session, user_id=u_b.id)
    picks_b = {eng_b.get_next_vibe_track(discovery_ratio=0.0).id for _ in range(12)}
    assert t1.id in picks_b

    c_a = compute_user_taste_centroid(db_session, user_id=u_a.id)
    c_b = compute_user_taste_centroid(db_session, user_id=u_b.id)
    assert c_a != c_b


def test_discovery_buffer_dislike_respects_other_users_and_non_admin(tmp_path, db_session):
    music_dir = str(tmp_path / "music_multi")
    buf_manager = DiscoveryBufferManager(music_dir=music_dir)
    f_path = os.path.join(buf_manager.buffer_dir, "shared_buf.mp3")
    os.makedirs(buf_manager.buffer_dir, exist_ok=True)
    with open(f_path, "wb") as f:
        f.write(b"ID3dummy_content")

    u_reg, _, _ = _create_user_with_headers(db_session, "buf_regular", is_admin=False)
    u_adm, _, _ = _create_user_with_headers(db_session, "buf_admin", is_admin=True)

    tr = Track(title="Shared Discovery", artist="Artist", duration=120, audio_format="mp3", file_path=f_path)
    db_session.add(tr)
    db_session.commit()
    buf_manager.sync_buffer_files(db_session)

    # Обычный пользователь не может удалить общий трек буфера дизлайком
    res_reg = buf_manager.handle_user_reaction(
        tr.id, is_like=False, is_disliked=True, db=db_session, user_id=u_reg.id, is_admin=False
    )
    assert res_reg is False
    assert os.path.exists(f_path)
    assert db_session.query(Track).filter(Track.id == tr.id).first() is not None

    # Даже админ не должен сносить трек, если другой пользователь уже поставил лайк
    db_session.add(UserReaction(user_id=u_reg.id, track_id=tr.id, is_liked=True, is_disliked=False))
    db_session.commit()
    res_adm = buf_manager.handle_user_reaction(
        tr.id, is_like=False, is_disliked=True, db=db_session, user_id=u_adm.id, is_admin=True
    )
    assert res_adm is False
    assert os.path.exists(f_path)


def test_shared_legacy_playlist_idor_blocked_for_regular_users(client, db_session, sample_track):
    shared_pl = Playlist(user_id=None, title="Legacy Shared", description="Public")
    db_session.add(shared_pl)
    db_session.commit()
    db_session.refresh(shared_pl)

    _, _, reg_headers = _create_user_with_headers(db_session, "pl_reg_user", is_admin=False)
    _, _, adm_headers = _create_user_with_headers(db_session, "pl_adm_user", is_admin=True)

    # Чтение общего legacy-плейлиста разрешено, но изменение/удаление не-админу запрещено (403)
    assert client.get(f"/api/playlists/{shared_pl.id}", headers=reg_headers).status_code == 200
    assert client.patch(f"/api/playlists/{shared_pl.id}", json={"title": "Pwned"}, headers=reg_headers).status_code == 403
    assert client.post(f"/api/playlists/{shared_pl.id}/tracks", json={"track_id": sample_track.id}, headers=reg_headers).status_code == 403
    assert client.delete(f"/api/playlists/{shared_pl.id}", headers=reg_headers).status_code == 403

    # Администратор может управлять legacy-плейлистом
    assert client.patch(f"/api/playlists/{shared_pl.id}", json={"title": "Admin Renamed"}, headers=adm_headers).status_code == 200


def test_ssrf_gaierror_fail_closed_and_redirect_strips_sensitive_headers(client, auth_headers, monkeypatch):
    from api.candidates import is_safe_download_url, _register_candidates
    import requests

    def _fail_dns(*args, **kwargs):
        raise socket.gaierror("DNS failed")

    monkeypatch.setattr(socket, "getaddrinfo", _fail_dns)
    assert is_safe_download_url("https://unresolvable-domain.invalid/a.mp3") is False

    # Разрешаем DNS для example.com и cdn.other.org
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )

    _register_candidates([{
        "candidate_id": "hdr_strip_cand",
        "source": "mock_web",
        "plugin_name": "MockWeb",
        "title": "Song",
        "artist": "Artist",
        "dl_url": "https://origin-a.example/start.mp3",
        "headers": {"Cookie": "secret=1", "Referer": "https://origin-a.example/"},
    }])

    observed_headers = []

    def _fake_get(url, headers=None, **kwargs):
        observed_headers.append((url, dict(headers or {})))
        resp = MagicMock()
        if "origin-a.example" in url:
            resp.status_code = 302
            resp.headers = {"Location": "https://cdn-b.example/audio.mp3"}
        else:
            resp.status_code = 206
            resp.headers = {"Content-Type": "audio/mpeg", "Content-Length": "4"}
            resp.iter_content.return_value = [b"DATA"]
        return resp

    monkeypatch.setattr(requests, "get", _fake_get)
    res = client.get("/api/tracks/candidates/preview?candidate_id=hdr_strip_cand", headers=auth_headers)
    assert res.status_code == 206
    assert len(observed_headers) == 2
    assert "Cookie" not in observed_headers[1][1]
    assert "Referer" not in observed_headers[1][1]


def test_download_candidate_flac_root_and_replace_keeps_old_on_db_error(client, auth_headers, db_session, tmp_path, monkeypatch):
    from plugin_system.manager import plugin_manager
    import streaming.scanner as scanner_module

    music_root = os.environ["MUSIC_DIR"]
    non_flac_dir = os.path.join(music_root, "non-flac")
    os.makedirs(non_flac_dir, exist_ok=True)

    async def mock_dl(candidate, destination, force_replace=True):
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        with open(destination, "wb") as f:
            f.write(b"fLaC_MOCK")
        return True

    monkeypatch.setattr(plugin_manager, "download_selected_candidate", mock_dl)
    monkeypatch.setattr(scanner_module, "extract_metadata", lambda p: {
        "title": "Flac Track",
        "artist": "Flac Artist",
        "duration": 180.0,
        "audio_format": "flac",
        "bitrate": 1000,
    })

    dl_res = client.post(
        "/api/tracks/candidates/download",
        json={"candidate": {"candidate_id": "flac_1", "source": "provider_web", "artist": "Flac Artist", "title": "Flac Track", "format": "flac"}},
        headers=auth_headers,
    )
    assert dl_res.status_code == 200
    saved_path = dl_res.json()["track"]["file_path"]
    assert os.path.basename(os.path.dirname(saved_path)) != "non-flac"
    assert os.path.exists(saved_path)

    # Проверяем сохранность old_path при сбое db.commit() в replace_track_version
    orig_file = os.path.join(music_root, "keep_old.mp3")
    with open(orig_file, "wb") as f:
        f.write(b"OLD_MP3")
    tr = Track(title="Keep Old", artist="Artist", duration=120.0, audio_format="mp3", file_path=orig_file, file_size=7)
    db_session.add(tr)
    db_session.commit()

    def _fail_commit():
        raise RuntimeError("Simulated commit failure")

    monkeypatch.setattr(db_session, "commit", _fail_commit)
    rep_res = client.post(
        f"/api/tracks/{tr.id}/replace",
        json={"candidate": {"candidate_id": "fail_rep", "source": "provider_web", "artist": "New", "title": "Track", "format": "flac"}},
        headers=auth_headers,
    )
    assert rep_res.status_code == 500
    monkeypatch.undo()
    db_session.rollback()
    assert os.path.exists(orig_file)


def test_session_aware_expires_and_revocable_media_token(client, db_session, sample_track):
    u, sess, headers = _create_user_with_headers(db_session, "media_revoke_user")
    # Проверяем совместимость с timezone-aware datetime
    sess.expires_at = datetime.now(timezone.utc) + timedelta(hours=2)
    db_session.commit()
    assert _authenticate_session_token(sess.token, db_session).id == u.id

    # media_token, привязанный к session_id
    mt = create_media_token(u.id, session_id=sess.id)
    assert client.get(f"/api/stream/{sample_track.id}?mt={mt}").status_code == 200

    # После logout media_token отзывается немедленно
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get(f"/api/stream/{sample_track.id}?mt={mt}").status_code == 401


def test_var_media_allowed_when_music_dir_and_var_run_blocked(monkeypatch):
    if os.name != "nt":
        monkeypatch.setenv("MUSIC_DIR", "/var/media/sentinel_music")
        assert is_safe_track_file_path("/var/media/sentinel_music/song.flac") is True
    assert is_safe_track_file_path("/var/run/docker.sock") is False


def test_remote_connect_null_position_queue_index_station_and_set_reaction(client, db_session, sample_track):
    u, _, headers = _create_user_with_headers(db_session, "remote_round2_user")

    with client.websocket_connect(
        "/api/remote/ws?device_id=sentinel-station-livingroom&device_name=Column&device_type=station",
        headers=headers,
    ) as ws:
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome"
        assert welcome["devices"][0]["type"] == "station"
        assert "queue_index" in welcome["devices"][0]

        # position_ms = null не должен ронять сервер
        ws.send_json({
            "action": "state_update",
            "state": {
                "is_playing": True,
                "position_ms": None,
                "queue_index": 2,
                "current_track": {"id": sample_track.id, "title": sample_track.title, "artist": sample_track.artist},
            },
        })
        ws.send_json({"action": "ping"})
        assert ws.receive_json()["type"] == "pong"

        devs = remote_manager.get_user_devices(u.id)
        assert devs[0]["position_ms"] == 0
        assert devs[0]["queue_index"] == 2

        # Станция с device_type="station" не считается ПК
        st_res = client.get("/api/remote/status", headers=headers)
        assert st_res.status_code == 200
        assert st_res.json()["is_pc_online"] is False

        # SET_REACTION должен сохраняться в БД
        cmd_res = client.post(
            "/api/remote/command",
            json={
                "target_device_id": "sentinel-station-livingroom",
                "command": "SET_REACTION",
                "payload": {"track_id": sample_track.id, "is_liked": False, "is_disliked": True},
            },
            headers=headers,
        )
        assert cmd_res.status_code == 200

    rx = db_session.query(UserReaction).filter(
        UserReaction.user_id == u.id, UserReaction.track_id == sample_track.id
    ).first()
    assert rx is not None
    assert rx.is_disliked is True


def test_tracks_search_applies_mood_and_sort_and_csp_allows_https_media(client, auth_headers, db_session):
    t_chill = Track(title="Search Alpha", artist="Artist", duration=180, audio_format="mp3", file_path="/music/s_a.mp3", bpm=75.0, energy=0.2)
    t_energy = Track(title="Search Beta", artist="Artist", duration=180, audio_format="mp3", file_path="/music/s_b.mp3", bpm=140.0, energy=0.95)
    t_energy2 = Track(title="Search AlphaFast", artist="Artist", duration=180, audio_format="mp3", file_path="/music/s_af.mp3", bpm=138.0, energy=0.9)
    db_session.add_all([t_chill, t_energy, t_energy2])
    db_session.commit()

    res = client.get("/api/tracks?q=Search&mood=energy&sort=title", headers=auth_headers)
    assert res.status_code == 200
    titles = [t["title"] for t in res.json()]
    assert "Search Alpha" not in titles
    assert titles == ["Search AlphaFast", "Search Beta"]

    status_res = client.get("/api/auth/status")
    csp = status_res.headers.get("content-security-policy", "")
    assert "media-src" in csp and "https:" in csp


def test_reject_unregistered_client_public_dl_url_and_allow_registered(client, auth_headers, sample_track, monkeypatch):
    """Даже при публичном DNS неподтверждённый клиентский dl_url отклоняется как HTTP 400."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )

    forged_payload = {
        "candidate": {
            "candidate_id": "forged_unregistered_cand",
            "dl_url": "https://evil-attacker.com/song.mp3",
            "artist": "A",
            "title": "B",
        }
    }
    rep = client.post(f"/api/tracks/{sample_track.id}/replace", json=forged_payload, headers=auth_headers)
    assert rep.status_code == 400
    assert "недопустимый" in rep.json().get("detail", "").lower()

    dl = client.post("/api/tracks/candidates/download", json=forged_payload, headers=auth_headers)
    assert dl.status_code == 400


def test_analyzer_handles_concurrent_track_delete_and_watcher_shared_session(db_session, tmp_path, monkeypatch):
    """Удаление трека во время анализа не приводит к ошибке StaleDataError, а Watchdog не делит fixture-сессию с фоновым потоком."""
    from database.db import SessionLocal
    from recommendations.analyzer import LibraryAnalyzer
    from streaming.watcher import MusicLibraryWatcher

    tr = Track(title="Vanishing Track", artist="Ghost", duration=120.0, audio_format="mp3", file_path=str(tmp_path / "ghost.mp3"))
    db_session.add(tr)
    db_session.commit()
    tid = tr.id

    analyzer = LibraryAnalyzer(session_factory=SessionLocal)
    orig_apply = analyzer._apply_audio_features

    def _delete_during_apply(track_obj):
        orig_apply(track_obj)
        with SessionLocal() as killer:
            killer.query(Track).filter(Track.id == tid).delete()
            killer.commit()

    monkeypatch.setattr(analyzer, "_apply_audio_features", _delete_during_apply)
    analyzer._process_single_track(tid)
    assert analyzer.errors_count == 0
    db_session.expunge_all()

    audio_file = tmp_path / "Watcher Artist - Safe Debounce.mp3"
    import subprocess
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "0.2", "-c:a", "libmp3lame", str(audio_file)],
        check=True,
        capture_output=True,
    )
    watcher_shared = MusicLibraryWatcher(music_dir=str(tmp_path), debounce_seconds=0.0, session_factory=lambda: db_session)
    watcher_shared.queue_file(str(audio_file))
    assert watcher_shared.process_pending_files() == 1
    assert watcher_shared._analyze_threads == []
    watcher_shared.stop()


def test_stream_mime_uses_container_magic_bytes(client, auth_headers, db_session, monkeypatch):
    """Стриминг отдаёт корректный Content-Type по заголовку контейнера (напр. audio/mp4 для AAC в .flac)."""
    import subprocess
    from core.config import settings

    music_root = os.path.abspath(settings.MUSIC_DIR)
    os.makedirs(music_root, exist_ok=True)
    misnamed = os.path.join(music_root, "magic_container_check.flac")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "0.2", "-f", "mp4", "-c:a", "aac", misnamed],
        check=True,
        capture_output=True,
    )
    try:
        tr = Track(title="Magic Check", artist="Artist", duration=0.2, audio_format="aac", file_path=misnamed)
        db_session.add(tr)
        db_session.commit()

        res = client.get(f"/api/stream/{tr.id}", headers=auth_headers)
        assert res.status_code == 200
        assert res.headers.get("content-type", "").startswith("audio/mp4")
    finally:
        if os.path.exists(misnamed):
            os.remove(misnamed)
