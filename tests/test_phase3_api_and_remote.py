import os
from unittest.mock import patch

from database.models import Track, User, SessionToken
from core.security import hash_password, generate_session_token
from core.config import get_data_dir, settings
from core.vectors import serialize_vector
from api.remote import remote_manager
from streaming.streamer import mark_track_streaming, clear_active_streams
from streaming.scanner import cleanup_missing_tracks


def _make_user_headers(db_session, username: str, is_admin: bool = False):
    salt, p_hash = hash_password("secret123")
    u = User(username=username, password_hash=p_hash, salt=salt, is_admin=is_admin)
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    tok = generate_session_token()
    db_session.add(SessionToken(token=tok, user_id=u.id, device_name="Phone Device"))
    db_session.commit()
    return u, {"Authorization": f"Bearer {tok}"}


def test_delete_active_streaming_track_schedules_delayed_removal(client, auth_headers, sample_track):
    clear_active_streams()
    mark_track_streaming(sample_track.id, sample_track.file_path)

    scheduled = []
    with patch("streaming.streamer.schedule_delayed_removal", side_effect=lambda p, delay_seconds=180.0, track_id=None: scheduled.append((p, track_id))):
        res = client.delete(f"/api/tracks/{sample_track.id}", headers=auth_headers)
        assert res.status_code == 200
        assert res.json()["status"] == "deleted"

    clear_active_streams()
    # Файл еще должен существовать на диске, так как отложенное удаление замокано и трек стримился
    assert os.path.exists(sample_track.file_path)
    assert len(scheduled) == 1
    assert scheduled[0][1] == sample_track.id


def test_resolve_duplicate_group_rejects_missing_keep_track(client, auth_headers, db_session):
    t1 = Track(title="KeepSafe", artist="Artist", duration=120.0, audio_format="mp3", file_path="/music/ks1.mp3")
    db_session.add(t1)
    db_session.commit()
    db_session.refresh(t1)

    res = client.post(
        "/api/tracks/duplicates/resolve-group",
        json={"keep_track_id": 99999999, "delete_track_ids": [t1.id], "delete_files": False},
        headers=auth_headers,
    )
    assert res.status_code == 404
    assert db_session.query(Track).filter(Track.id == t1.id).first() is not None


def test_cleanup_missing_tracks_clears_cover_cache_and_centroid(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    cache_dir = os.path.join(get_data_dir(), "covers_cache")
    os.makedirs(cache_dir, exist_ok=True)

    missing = Track(
        title="Missing Track",
        artist="Ghost",
        duration=150.0,
        audio_format="flac",
        file_path=str(tmp_path / "nonexistent_song.flac"),
    )
    db_session.add(missing)
    db_session.commit()
    db_session.refresh(missing)
    tid = missing.id

    img_file = os.path.join(cache_dir, f"{tid}.jpg")
    thumb_file = os.path.join(cache_dir, f"{tid}_thumb_160.jpg")
    with open(img_file, "wb") as f:
        f.write(b"fakeimg")
    with open(thumb_file, "wb") as f:
        f.write(b"fakethumb")

    invalidated = []
    monkeypatch.setattr("recommendations.embeddings.invalidate_centroid_cache", lambda: invalidated.append(True))

    deleted = cleanup_missing_tracks(None, db_session)
    assert deleted == 1
    assert not os.path.exists(img_file)
    assert not os.path.exists(thumb_file)
    assert invalidated == [True]


def test_search_mood_sort_case_insensitive_and_deferred_embedding(client, auth_headers, db_session):
    vec = serialize_vector([0.1] * 16)
    t1 = Track(
        title="zeta chill",
        artist="Vibe Band",
        duration=180.0,
        audio_format="flac",
        file_path="/music/z_chill.flac",
        bpm=78.0,
        energy=0.25,
        valence=0.5,
        loudness_lufs=-14.0,
        embedding_json=vec,
        is_discovery=False,
    )
    t2 = Track(
        title="Alpha chill",
        artist="Vibe Band",
        duration=180.0,
        audio_format="flac",
        file_path="/music/a_chill.flac",
        bpm=80.0,
        energy=0.30,
        valence=0.5,
        loudness_lufs=-13.0,
        embedding_json=vec,
        is_discovery=False,
    )
    t3 = Track(
        title="Omega rave",
        artist="Vibe Band",
        duration=180.0,
        audio_format="flac",
        file_path="/music/o_rave.flac",
        bpm=140.0,
        energy=0.92,
        valence=0.5,
        loudness_lufs=-6.0,
        embedding_json=vec,
        is_discovery=False,
    )
    db_session.add_all([t1, t2, t3])
    db_session.commit()

    res_search = client.get("/api/tracks/search?q=Vibe&mood=chill&sort=title", headers=auth_headers)
    assert res_search.status_code == 200
    items = res_search.json()
    assert [it["title"] for it in items] == ["Alpha chill", "zeta chill"]
    assert "embedding_json" not in items[0]

    res_list = client.get("/api/tracks?mood=chill&sort=title", headers=auth_headers)
    assert res_list.status_code == 200
    assert [it["title"] for it in res_list.json()] == ["Alpha chill", "zeta chill"]

    res_detail = client.get(f"/api/tracks/{t2.id}", headers=auth_headers)
    assert res_detail.status_code == 200
    assert "embedding_json" not in res_detail.json()


def test_rbac_duplicates_and_batch_import_and_playback_event_context(client, auth_headers, db_session, sample_track):
    _, regular_headers = _make_user_headers(db_session, "listener_phase3", is_admin=False)

    d1 = Track(title="Same", artist="Band", duration=200.0, audio_format="mp3", bitrate=192, file_size=2000000, file_path="/music/folder_a/s.mp3")
    d2 = Track(title="Same", artist="Band", duration=200.0, audio_format="flac", bitrate=1000, file_size=20000000, file_path="/music/folder_b/s.flac")
    db_session.add_all([d1, d2])
    db_session.commit()

    # Не-админ не может смотреть дубликаты и batch-import
    assert client.get("/api/tracks/duplicates", headers=regular_headers).status_code == 403

    admin_dups = client.get("/api/tracks/duplicates", headers=auth_headers)
    assert admin_dups.status_code == 200
    dup_tracks = admin_dups.json()["groups"][0]["tracks"]
    assert all("file_path" in t and t["file_path"] for t in dup_tracks)

    registered_paths = {getattr(r, "path", None) for r in client.app.routes}
    if "/api/batch-import/status" in registered_paths:
        assert client.get("/api/batch-import/status", headers=regular_headers).status_code == 403
        assert client.get("/api/batch-import/download-found", headers=regular_headers).status_code == 403
        assert client.get("/api/batch-import/status", headers=auth_headers).status_code == 200

    # Расширенные клиентские поля в playback-event
    ev_res = client.post(
        "/api/stream/playback-event",
        headers=regular_headers,
        json={
            "track_id": sample_track.id,
            "listened_duration": 42.5,
            "completed": False,
            "skipped": True,
            "tz_offset_minutes": 180,
            "skipped_artists": ["Test Artist"],
            "consecutive_count": 2,
        },
    )
    assert ev_res.status_code == 200
    assert ev_res.json()["skipped"] is True


def test_remote_connect_adaptive_limiter_pc_device_defaults_and_track_meta_cache(client, db_session, monkeypatch):
    user, headers = _make_user_headers(db_session, "connect_phase3", is_admin=True)
    remote_manager.clear_user_data(user.id)

    flac_track = Track(
        title="Crystal",
        artist="AudioLab",
        album="Masters",
        year=2025,
        duration=215.0,
        audio_format="flac",
        bitrate=980,
        gain_db=-3.2,
        loudness_lufs=-10.8,
        peak_db=-0.3,
        file_path="/music/crystal.flac",
    )
    db_session.add(flac_track)
    db_session.commit()
    db_session.refresh(flac_track)

    fetch_calls = []
    orig_fetch = remote_manager._fetch_tracks_meta_map

    def _spy_fetch(track_ids, uid):
        fetch_calls.append((list(track_ids), uid))
        return orig_fetch(track_ids, uid)

    monkeypatch.setattr(remote_manager, "_fetch_tracks_meta_map", _spy_fetch)

    try:
        with client.websocket_connect(
            "/api/remote/ws?device_id=sentinel-station-1&device_name=YandexStation&device_type=station",
            headers=headers,
        ) as ws_station:
            ws_station.receive_json()  # welcome

            with client.websocket_connect(
                "/api/remote/ws?device_id=android_pixel&device_name=PixelPhone&device_type=hybrid",
                headers=headers,
            ) as ws_phone:
                ws_phone.receive_json()  # welcome
                ws_station.receive_json()  # devices_update

                # 1. Станция шлёт строковый limiter, raw SET_EQUALIZER echo и урезанный TrackMeta
                ws_station.send_json({
                    "action": "state_update",
                    "state": {
                        "is_playing": True,
                        "position_ms": 1000,
                        "limiter": "soft",
                        "equalizer": {"band_index": 1, "level_db": 3.5},
                        "current_track": {
                            "id": flac_track.id,
                            "title": flac_track.title,
                            "artist": flac_track.artist,
                        },
                    },
                })
                msg_on_phone = ws_phone.receive_json()
                assert msg_on_phone["type"] == "device_state"
                dev_for_phone = msg_on_phone["device"]
                assert dev_for_phone["can_play"] is True
                # Для Android limiter обязан быть объектом, а equalizer — полной структурой
                assert dev_for_phone["limiter"] == {"mode": "soft", "is_loudness": True}
                assert dev_for_phone["equalizer"]["bandLevels"][1] == 3.5
                # Дообогащение TrackMeta из PostgreSQL
                cur = dev_for_phone["current_track"]
                assert cur["audio_format"] == "flac"
                assert cur["gain_db"] == -3.2
                assert cur["loudness_lufs"] == -10.8
                assert cur["is_liked"] is True

                # 2. Повторный 500ms тик по тому же треку должен брать метаданные из кэша устройства без SQL
                ws_station.send_json({
                    "action": "state_update",
                    "state": {
                        "is_playing": True,
                        "position_ms": 1500,
                        "current_track": {"id": flac_track.id, "title": flac_track.title, "artist": flac_track.artist},
                    },
                })
                msg_tick2 = ws_phone.receive_json()
                assert msg_tick2["device"]["position_ms"] == 1500
                assert msg_tick2["device"]["current_track"]["audio_format"] == "flac"
                assert len(fetch_calls) == 1

                # 3. Телефон (Android/PC) шлёт объектный limiter -> Станция получает строку "hard"
                ws_phone.send_json({
                    "action": "state_update",
                    "state": {
                        "is_playing": True,
                        "volume": 0.85,
                        "limiter": {"mode": "hard", "is_loudness": False},
                    },
                })
                msg_on_station = ws_station.receive_json()
                assert msg_on_station["type"] == "device_state"
                assert msg_on_station["device"]["limiter"] == "hard"

            # ПК/Hybrid отключился -> в /api/remote/status pc_device все равно содержит полный набор полей (офлайн)
            with client.websocket_connect(
                "/api/remote/ws?device_id=pc_desktop_win&device_name=DesktopPC&device_type=player",
                headers=headers,
            ) as ws_pc:
                ws_pc.receive_json()
                st_online = client.get("/api/remote/status", headers=headers).json()
                pc_dev = st_online["pc_device"]
                for key in ("volume", "is_muted", "repeat_mode", "is_shuffle", "is_flow", "queue_index", "equalizer", "limiter"):
                    assert key in pc_dev

            st_offline = client.get("/api/remote/status", headers=headers).json()
            pc_off = st_offline["pc_device"]
            assert st_offline["is_pc_online"] is False
            for key in ("volume", "is_muted", "repeat_mode", "is_shuffle", "is_flow", "queue_index", "equalizer", "limiter"):
                assert key in pc_off
            assert pc_off["volume"] == 1.0
    finally:
        remote_manager.clear_user_data(user.id)
