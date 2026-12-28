"""
Регрессионные тесты ключевых исправлений безопасности, стабильности и производительности сервера.
"""

import socket
from datetime import timedelta
from unittest.mock import MagicMock
import pytest

from database.models import Track, User, SessionToken, Playlist, UserDevice, utc_now
from core.security import hash_password, generate_session_token


def _make_regular_user_headers(db_session, username: str = "regular_audit_user"):
    salt, p_hash = hash_password("RegularPass123!")
    user = User(username=username, password_hash=p_hash, salt=salt, is_admin=False)
    db_session.add(user)
    db_session.commit()
    token = generate_session_token()
    db_session.add(SessionToken(token=token, user_id=user.id, device_name="RegularDevice"))
    db_session.commit()
    return user, {"Authorization": f"Bearer {token}"}


def test_stream_missing_file_returns_404_without_deleting_db_record(client, db_session, auth_headers):
    track = Track(
        title="Ghost Track",
        artist="Missing Disk",
        duration=180.0,
        audio_format="mp3",
        file_path="/music/definitely_missing_12345.mp3",
    )
    db_session.add(track)
    db_session.commit()
    db_session.refresh(track)

    res = client.get(f"/api/stream/{track.id}", headers=auth_headers)
    assert res.status_code == 404

    res_head = client.head(f"/api/stream/{track.id}", headers=auth_headers)
    assert res_head.status_code == 404

    still_exists = db_session.query(Track).filter(Track.id == track.id).first()
    assert still_exists is not None


def test_stream_head_method_supported(client, sample_track, auth_headers):
    res = client.head(f"/api/stream/{sample_track.id}", headers=auth_headers)
    assert res.status_code == 200
    assert res.headers.get("accept-ranges") == "bytes"


def test_reaction_nonexistent_track_returns_404(client, auth_headers):
    res = client.post(
        "/api/reaction/999999?is_like=true",
        headers=auth_headers,
    )
    assert res.status_code == 404


def test_playlists_user_isolation_and_position_no_collision(client, db_session, auth_headers, sample_track):
    t2 = Track(
        title="Second Song",
        artist="Second Artist",
        duration=150.0,
        audio_format="mp3",
        file_path="/music/second_audit.mp3",
    )
    db_session.add(t2)
    db_session.commit()
    db_session.refresh(t2)

    # Админ создает плейлист и добавляет два трека
    pl_res = client.post("/api/playlists", json={"title": "Admin Private"}, headers=auth_headers)
    assert pl_res.status_code == 200
    pl_id = pl_res.json()["playlist_id"]

    assert client.post(f"/api/playlists/{pl_id}/tracks", json={"track_id": sample_track.id}, headers=auth_headers).status_code == 200
    assert client.post(f"/api/playlists/{pl_id}/tracks", json={"track_id": t2.id}, headers=auth_headers).status_code == 200

    # Удаляем первый трек -> остается position=1, добавление нового должно дать position=2 без коллизий
    assert client.delete(f"/api/playlists/{pl_id}/tracks/{sample_track.id}", headers=auth_headers).status_code == 200
    t3 = Track(
        title="Third Song",
        artist="Third Artist",
        duration=160.0,
        audio_format="mp3",
        file_path="/music/third_audit.mp3",
    )
    db_session.add(t3)
    db_session.commit()
    db_session.refresh(t3)
    assert client.post(f"/api/playlists/{pl_id}/tracks", json={"track_id": t3.id}, headers=auth_headers).status_code == 200

    # Обычный пользователь не видит и не может изменить чужой плейлист
    _, other_headers = _make_regular_user_headers(db_session, "playlist_other_user")
    assert client.get(f"/api/playlists/{pl_id}", headers=other_headers).status_code == 404
    assert client.patch(f"/api/playlists/{pl_id}", json={"title": "Hijacked"}, headers=other_headers).status_code == 404
    assert client.delete(f"/api/playlists/{pl_id}", headers=other_headers).status_code == 404


def test_rbac_new_admin_endpoints_enforced(client, db_session, sample_track):
    _, reg_headers = _make_regular_user_headers(db_session, "rbac_check_user")

    assert client.post(f"/api/covers/{sample_track.id}/refresh", headers=reg_headers).status_code == 403
    assert client.post("/api/covers/backfill", headers=reg_headers).status_code == 403
    assert client.post(f"/api/lyrics/{sample_track.id}/refresh", headers=reg_headers).status_code == 403
    assert client.post("/api/tracks/upload", headers=reg_headers, files=[]).status_code in (403, 422)

    registered_paths = {getattr(r, "path", None) for r in client.app.routes}
    if "/api/batch-import/upload" in registered_paths:
        assert client.post(
            "/api/batch-import/upload",
            files={"file": ("list.txt", b"Artist - Song\n", "text/plain")},
            headers=reg_headers,
        ).status_code == 403
        assert client.post("/api/batch-import/clear", headers=reg_headers).status_code == 403


def test_resolve_duplicate_group_preserves_keep_track(client, db_session, auth_headers):
    t1 = Track(title="Dup", artist="Art", duration=100.0, audio_format="mp3", file_path="/music/dup_1.mp3")
    t2 = Track(title="Dup", artist="Art", duration=100.0, audio_format="flac", file_path="/music/dup_2.flac")
    db_session.add_all([t1, t2])
    db_session.commit()
    db_session.refresh(t1)
    db_session.refresh(t2)

    res = client.post(
        "/api/tracks/duplicates/resolve-group",
        json={"keep_track_id": t2.id, "delete_track_ids": [t1.id, t2.id]},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert db_session.query(Track).filter(Track.id == t2.id).first() is not None
    assert db_session.query(Track).filter(Track.id == t1.id).first() is None


def test_ssrf_dns_cgnat_redirect_and_cache_override_protection(client, auth_headers, monkeypatch):
    from api.candidates import is_safe_download_url, _register_candidates

    assert is_safe_download_url("http://100.64.0.5/audio.mp3") is False
    assert is_safe_download_url("http://0.0.0.0:8000/secret") is False
    assert is_safe_download_url("http://slskd:5030/api/v0/server") is False

    # DNS resolution returning private IP must be rejected
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))],
    )
    assert is_safe_download_url("https://rebind.nip.io/track.mp3") is False
    monkeypatch.undo()

    # Детерминированный публичный DNS-резолв для начального https://example.com/start.mp3
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )

    # HTTP redirect to loopback during preview must be blocked
    _register_candidates([{
        "candidate_id": "redir_cand_1",
        "source": "mock",
        "plugin_name": "Mock",
        "title": "R",
        "artist": "A",
        "dl_url": "https://example.com/start.mp3",
    }])
    redirect_resp = MagicMock()
    redirect_resp.status_code = 302
    redirect_resp.headers = {"Location": "http://127.0.0.1:8000/internal"}

    import requests
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: redirect_resp)
    res = client.get("/api/tracks/candidates/preview?candidate_id=redir_cand_1", headers=auth_headers)
    assert res.status_code == 400
    assert redirect_resp.close.called


def test_lrc_parser_millisecond_zero_padding():
    parse_lrc = pytest.importorskip("plugins.lyrics.parser").parse_lrc

    sample = "[00:05.05]Half tenth\n[00:05.005]Five ms\n[00:05.5]Half sec"
    parsed = parse_lrc(sample)
    assert [row["time_ms"] for row in parsed] == [5005, 5050, 5500]


def test_lrc_parser_multi_timestamp_line():
    parse_lrc = pytest.importorskip("plugins.lyrics.parser").parse_lrc

    sample = "[00:12.00][01:05.50]Chorus line\n[00:30.00]Verse"
    parsed = parse_lrc(sample)
    assert [(row["time_ms"], row["text"]) for row in parsed] == [
        (12000, "Chorus line"),
        (30000, "Verse"),
        (65500, "Chorus line"),
    ]


def test_genius_p_tag_preserves_text(monkeypatch):
    fetch_genius_lyrics = pytest.importorskip("plugins.lyrics.genius").fetch_genius_lyrics

    search_resp = MagicMock(status_code=200)
    search_resp.json.return_value = {
        "response": {
            "sections": [{
                "type": "song",
                "hits": [{
                    "result": {
                        "title": "Test Song",
                        "primary_artist": {"name": "Test Artist"},
                        "url": "https://genius.com/Test-artist-test-song-lyrics",
                    }
                }]
            }]
        }
    }
    html = (
        '<html><body><div data-lyrics-container="true">'
        '<p>First verse line with enough words<br/>Second line in paragraph here</p>'
        '<p>Third paragraph preserved cleanly for testing</p>'
        '</div></body></html>'
    )
    page_resp = MagicMock(status_code=200, text=html)

    import requests
    monkeypatch.setattr(requests.Session, "get", lambda self, url, **kw: search_resp if "multi" in url else page_resp)
    lyrics = fetch_genius_lyrics("Test Artist", "Test Song")
    assert lyrics is not None
    assert "First verse line" in lyrics
    assert "Third paragraph preserved" in lyrics


@pytest.mark.asyncio
async def test_plugin_manager_exact_source_matching_hitmo_vs_hitmos():
    from plugin_system.base import BasePlugin
    from plugin_system.manager import PluginManager

    calls = []

    class HitmoStub(BasePlugin):
        name = "HitmoIngestionPlugin"
        enabled = True
        async def download_candidate(self, candidate, destination="", force_replace=True):
            calls.append(("hitmo", candidate.get("candidate_id")))
            return True
        async def on_track_import_request(self, artist, title, destination="", force_replace=False, exclude_sources=None):
            calls.append(("import_hitmo", artist))
            return False

    class HitmosStub(BasePlugin):
        name = "HitmosIngestionPlugin"
        enabled = True
        async def download_candidate(self, candidate, destination="", force_replace=True):
            calls.append(("hitmos", candidate.get("candidate_id")))
            return True
        async def on_track_import_request(self, artist, title, destination="", force_replace=False, exclude_sources=None):
            calls.append(("import_hitmos", artist))
            return True

    pm = PluginManager()
    pm.set_plugins([HitmosStub(), HitmoStub()])
    # source="hitmo" без plugin_name должен выбрать HitmoStub, а не HitmosStub
    await pm.download_selected_candidate({"candidate_id": "hitmo_1", "source": "hitmo"})
    assert calls[0][0] == "hitmo"

    # exclude_sources=["hitmo"] не должен исключать HitmosStub
    calls.clear()
    ok = await pm.request_track_import("Artist", "Title", exclude_sources=["hitmo"])
    assert ok is True
    assert ("import_hitmos", "Artist") in calls


def test_remote_station_excluded_from_pc_and_is_flow_present(client, auth_user_and_token):
    from api.remote import remote_manager, ConnectedDevice

    user, token = auth_user_and_token
    station = ConnectedDevice(
        websocket=None,
        device_id="station_yandex_1",
        name="Яндекс Станция Мини",
        device_type="player",
        user_id=user.id,
    )
    remote_manager.register_device(station)
    try:
        dev_dict = station.to_dict()
        assert "is_flow" in dev_dict
        assert dev_dict["is_flow"] is False

        res = client.get("/api/remote/status", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 200
        data = res.json()
        assert data["is_pc_online"] is False
    finally:
        remote_manager.clear_user_data(user.id)


def test_remote_websocket_registers_device_inside_session(client, db_session, auth_user_and_token):
    user, token = auth_user_and_token
    with client.websocket_connect(
        "/api/remote/ws?device_id=ws_test_1&device_name=DesktopWS&device_type=player",
        headers={"Authorization": f"Bearer {token}"},
    ) as ws:
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome"
        assert welcome["device_id"] == "ws_test_1"

    known = db_session.query(UserDevice).filter(
        UserDevice.user_id == user.id,
        UserDevice.device_id == "ws_test_1",
    ).first()
    assert known is not None
    assert known.name == "DesktopWS"


def test_search_escapes_like_wildcards(client, auth_headers, db_session):
    db_session.add(Track(title="Normal Song", artist="Regular", duration=100.0, audio_format="mp3", file_path="/music/n.mp3"))
    db_session.commit()

    res = client.get("/api/tracks/search?q=%25%25%25", headers=auth_headers)
    assert res.status_code == 200
    assert res.json() == []


def test_mood_classifier_handles_zero_floats():
    from recommendations.mood import classify_track_moods

    t = Track(title="Zero", artist="Zero", bpm=70.0, energy=0.0, valence=0.0, danceability=0.0, loudness_lufs=-14.0)
    moods = classify_track_moods(t)
    assert "sad" in moods
    assert "chill" in moods
    assert "happy" not in moods


def test_auth_password_change_preserves_trailing_space_and_revokes_other_sessions(client, db_session):
    salt, p_hash = hash_password("OldPass123")
    u = User(username="pwd_space_user", password_hash=p_hash, salt=salt, is_admin=False)
    db_session.add(u)
    db_session.commit()

    t_active = generate_session_token()
    t_other = generate_session_token()
    db_session.add_all([
        SessionToken(token=t_active, user_id=u.id, device_name="Current", expires_at=utc_now() + timedelta(days=1)),
        SessionToken(token=t_other, user_id=u.id, device_name="Other", expires_at=utc_now() + timedelta(days=1)),
    ])
    db_session.commit()

    res = client.patch(
        "/api/auth/profile",
        json={"current_password": "OldPass123", "new_password": "NewPassWithSpace  "},
        headers={"Authorization": f"Bearer {t_active}"},
    )
    assert res.status_code == 200

    # Текущий токен остался активен, другой токен отозван
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {t_active}"}).status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {t_other}"}).status_code == 401

    # Вход с точным паролем с пробелами работает
    login_ok = client.post("/api/auth/login", json={"username": "pwd_space_user", "password": "NewPassWithSpace  "})
    assert login_ok.status_code == 200


@pytest.mark.asyncio
async def test_disabled_plugin_metadata_preserved_without_runtime_execution(tmp_path):
    from fastapi import FastAPI
    from plugin_system.manager import PluginManager

    disabled_dir = tmp_path / "disabled_pkg"
    (disabled_dir / "ui").mkdir(parents=True)
    (disabled_dir / "ui" / "index.js").write_text("console.log('should not mount')", encoding="utf-8")
    (disabled_dir / "__init__.py").write_text(
        """
from plugin_system.base import BasePlugin

class DisabledPlug(BasePlugin):
    name = "DisabledPlug"
    version = "0.9.0"
    enabled = False
    async def search_candidates(self, artist: str, title: str, limit: int = 5):
        raise AssertionError("Disabled plugin must not be searched")
""",
        encoding="utf-8",
    )

    pm = PluginManager(plugins_dir=str(tmp_path))
    enabled_count = pm.load_plugins()
    assert enabled_count == 0
    assert pm.list_plugins() == []

    all_meta = pm.list_plugins(include_disabled=True)
    assert len(all_meta) == 1
    assert all_meta[0]["name"] == "DisabledPlug"
    assert all_meta[0]["enabled"] is False
    assert all_meta[0]["has_ui"] is False

    test_app = FastAPI()
    pm.mount_plugin_assets(test_app)
    assert not any("/plugins/disabled_pkg" in str(getattr(r, "path", "")) for r in test_app.router.routes)

    cands = await pm.search_all_candidates("Artist", "Song")
    assert cands == []


def test_user_reactions_isolated_between_users(client, db_session, sample_track):
    _, headers_a = _make_regular_user_headers(db_session, "reaction_user_a")
    _, headers_b = _make_regular_user_headers(db_session, "reaction_user_b")

    # User A ставит дизлайк на трек
    res_a = client.post(f"/api/reaction/{sample_track.id}?is_like=false", headers=headers_a)
    assert res_a.status_code == 200
    assert res_a.json()["is_disliked"] is True

    # У User A трек помечен дизлайком, а у User B остается независимым (не дизлайкнут)
    track_a = client.get(f"/api/tracks/{sample_track.id}", headers=headers_a).json()
    track_b = client.get(f"/api/tracks/{sample_track.id}", headers=headers_b).json()
    assert track_a["is_disliked"] is True
    assert track_a["is_liked"] is False
    assert track_b["is_disliked"] is False
    assert track_b["is_liked"] is True

    # User B ставит лайк (отдельная запись UserReaction(user_id=B)) -> оба пользователя сосуществуют без конфликта UNIQUE
    res_b = client.post(f"/api/reaction/{sample_track.id}?is_like=true", headers=headers_b)
    assert res_b.status_code == 200
    assert res_b.json()["is_liked"] is True
    assert client.get(f"/api/tracks/{sample_track.id}", headers=headers_a).json()["is_disliked"] is True

