import pytest
from recommendations.vibe_engine import cosine_similarity, VibeEngine
from database.models import Track, UserReaction


def test_cosine_similarity_math():
    v1 = [1.0, 2.0, 3.0]
    v2 = [1.0, 2.0, 3.0]
    # Одинаковые векторы
    assert pytest.approx(cosine_similarity(v1, v2), 0.001) == 1.0

    # Противоположные / ортогональные
    v_orth = [-3.0, 0.0, 1.0]  # dot = -3 + 3 = 0
    assert pytest.approx(cosine_similarity(v1, v_orth), 0.001) == 0.0

    # Разная длина
    assert cosine_similarity([1.0], [1.0, 2.0]) == 0.0
    assert cosine_similarity([], []) == 0.0


def test_vibe_engine_dislike_filtering(db_session):
    # Создаем 2 трека
    t1 = Track(title="Good Song", artist="Artist A", duration=180, audio_format="mp3", file_path="t1.mp3")
    t2 = Track(title="Bad Song", artist="Artist B", duration=180, audio_format="mp3", file_path="t2.mp3")
    db_session.add_all([t1, t2])
    db_session.commit()

    # Ставим дизлайк на t2
    reaction = UserReaction(track_id=t2.id, is_disliked=True, is_liked=False)
    db_session.add(reaction)
    db_session.commit()

    engine = VibeEngine(db_session)
    # Запрашиваем трек для Потока: Bad Song никогда не должен быть выбран
    for _ in range(5):
        next_track = engine.get_next_vibe_track(discovery_ratio=0.0)
        assert next_track is not None
        assert next_track.id == t1.id
        assert next_track.title == "Good Song"


def test_vibe_engine_mood_filters(db_session):
    # Создаем треки с разными настроениями, каждый строго попадает только в свою категорию
    fast_energetic = Track(
        title="Banger", artist="DJ Fast", duration=150, audio_format="flac",
        file_path="fast.flac", bpm=140.0, energy=0.95, valence=0.51, danceability=0.5, loudness_lufs=-5.0
    )
    slow_chill = Track(
        title="Ambient Calm", artist="Lofi Chill", duration=200, audio_format="flac",
        file_path="chill.flac", bpm=75.0, energy=0.2, valence=0.51, danceability=0.3, loudness_lufs=-12.0
    )
    bright_happy = Track(
        title="Sunshine", artist="Sunny Band", duration=180, audio_format="flac",
        file_path="sunny.flac", bpm=95.0, energy=0.85, valence=0.85, danceability=0.7, loudness_lufs=-8.0
    )
    dark_sad = Track(
        title="Rainy Tears", artist="Sad Singer", duration=210, audio_format="flac",
        file_path="sad.flac", bpm=100.0, energy=0.75, valence=0.20, danceability=0.4, loudness_lufs=-8.0
    )
    db_session.add_all([fast_energetic, slow_chill, bright_happy, dark_sad])
    db_session.commit()

    engine = VibeEngine(db_session)

    # 1. Запрос бодрого трека
    track_energy = engine.get_next_vibe_track(mood="energy", discovery_ratio=0.0)
    assert track_energy is not None
    assert track_energy.id == fast_energetic.id

    # 2. Запрос спокойного трека
    track_chill = engine.get_next_vibe_track(mood="chill", discovery_ratio=0.0)
    assert track_chill is not None
    assert track_chill.id == slow_chill.id

    # 3. Запрос радостного трека
    track_happy = engine.get_next_vibe_track(mood="happy", discovery_ratio=0.0)
    assert track_happy is not None
    assert track_happy.id == bright_happy.id

    # 4. Запрос грустного трека
    track_sad = engine.get_next_vibe_track(mood="sad", discovery_ratio=0.0)
    assert track_sad is not None
    assert track_sad.id == dark_sad.id


def test_vibe_engine_anti_repeat_recent_ids(db_session):
    t1 = Track(title="Track 1", artist="Artist 1", duration=180, audio_format="mp3", file_path="t1.mp3")
    t2 = Track(title="Track 2", artist="Artist 2", duration=180, audio_format="mp3", file_path="t2.mp3")
    db_session.add_all([t1, t2])
    db_session.commit()

    engine = VibeEngine(db_session)

    # Если t1 уже в recent_track_ids, двигатель обязан выбрать t2
    next_track = engine.get_next_vibe_track(recent_track_ids=[t1.id], discovery_ratio=0.0)
    assert next_track is not None
    assert next_track.id == t2.id


def test_reaction_endpoint_and_stream_api(client, auth_headers, sample_track):
    # 1. Запрос следующего трека для Потока
    res = client.get("/api/stream/next?mood=default&discovery_ratio=0.0", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["id"] == sample_track.id

    # 2. Установка лайка
    like_res = client.post(f"/api/reaction/{sample_track.id}?is_like=true", headers=auth_headers)
    assert like_res.status_code == 200
    assert like_res.json()["is_liked"] is True
    assert like_res.json()["is_disliked"] is False

    # 3. Смена на дизлайк: лайк должен автоматически сброситься
    dislike_res = client.post(f"/api/reaction/{sample_track.id}?is_like=false", headers=auth_headers)
    assert dislike_res.status_code == 200
    assert dislike_res.json()["is_liked"] is False
    assert dislike_res.json()["is_disliked"] is True


def test_analytics_endpoints(client, auth_headers, sample_track):
    # Статус аналитики
    res = client.get("/api/stream/analytics/status", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert "total_tracks" in data
    assert "moods" in data
    assert "progress_percent" in data


def test_discovery_delivers_full_unplayed_tracks(db_session):
    from recommendations.discovery import discovery_engine
    # Создаем трек в библиотеке
    unplayed = Track(
        title="Unexplored Masterpiece",
        artist="Underground Artist",
        duration=240.0,
        audio_format="flac",
        file_path="/music/unexplored.flac",
        bpm=128.0,
        energy=0.8,
        valence=0.7
    )
    db_session.add(unplayed)
    db_session.commit()

    cand = discovery_engine.get_discovery_candidate(db_session, mood="energy")
    assert cand is not None
    assert cand["is_discovery"] is True
    assert cand["id"] == unplayed.id
    assert cand["duration"] == 240.0
    assert cand["audio_format"] == "flac"
    assert cand["discovery_reason"] == "Открытие из вашей коллекции"


def test_discovery_import_endpoint(client, auth_headers, monkeypatch):
    from unittest.mock import AsyncMock
    from plugin_system.manager import plugin_manager
    mock_import = AsyncMock(return_value=True)
    monkeypatch.setattr(plugin_manager, "request_track_import", mock_import)

    # Тест вызова импорта через API
    res = client.post(
        "/api/stream/discovery/import",
        json={"artist": "Test Artist", "title": "Test Title"},
        headers=auth_headers
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "queued"
    assert data["artist"] == "Test Artist"
    assert data["title"] == "Test Title"
    mock_import.assert_awaited_once_with("Test Artist", "Test Title")


def test_library_analyzer_worker_progress(db_session, tmp_path):
    import math
    import struct
    import wave
    from recommendations.analyzer import LibraryAnalyzer
    from database.db import SessionLocal

    # 1. Генерируем реальный валидный аудиофайл (3 сек гармонического тона с битом)
    real_wav = str(tmp_path / "real_signal.wav")
    sr = 22050
    dur = 3.0
    n_samples = int(sr * dur)
    with wave.open(real_wav, "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_samples):
            t_sec = i / sr
            beat_env = 1.0 if (t_sec % 0.5) < 0.1 else 0.45
            val = beat_env * 0.45 * (math.sin(2 * math.pi * 261.63 * t_sec) + 0.5 * math.sin(2 * math.pi * 329.63 * t_sec))
            sample = max(-32767, min(32767, int(val * 32767)))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))

    t_valid = Track(
        title="Real Signal",
        artist="Test Synth",
        duration=dur,
        audio_format="wav",
        file_path=real_wav,
    )
    t_broken = Track(
        title="Missing File",
        artist="Ghost",
        duration=120.0,
        audio_format="mp3",
        file_path="/nonexistent/missing_track.mp3",
    )
    db_session.add_all([t_valid, t_broken])
    db_session.commit()
    valid_id, broken_id = t_valid.id, t_broken.id

    analyzer = LibraryAnalyzer(session_factory=SessionLocal)
    assert analyzer._process_single_track(valid_id) is True
    assert analyzer._process_single_track(broken_id) is False

    with SessionLocal() as verify_db:
        status = analyzer.get_status(verify_db)
        assert status["analyzed_tracks"] >= 1
        assert status["errors_count"] >= 1

        ok_track = verify_db.query(Track).filter(Track.id == valid_id).first()
        assert ok_track.bpm is not None and ok_track.bpm > 0
        assert ok_track.energy is not None
        assert ok_track.valence is not None
        assert ok_track.danceability is not None
        assert ok_track.loudness_lufs is not None
        assert ok_track.embedding_json is not None
        assert ok_track.analysis_error is None

        # Строгий отказ от фоллбэков: битый файл НЕ получает ложные 120.0 / 0.5 / -14.0
        bad_track = verify_db.query(Track).filter(Track.id == broken_id).first()
        assert bad_track.bpm is None
        assert bad_track.energy is None
        assert bad_track.valence is None
        assert bad_track.loudness_lufs is None
        assert bad_track.analysis_error == "missing_file"


def test_stream_capability_and_preview_fallback(client, auth_headers, db_session, monkeypatch):
    """Проверяет эндпоинт /api/stream/capability и отдачу 30с демо при отсутствии плагинов скачивания."""
    from plugin_system.manager import plugin_manager
    from recommendations.discovery import discovery_engine

    # 1. Проверяем эндпоинт capability
    res = client.get("/api/stream/capability", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert "has_ingestion_plugins" in data
    assert "library_tracks_count" in data
    assert data["preview_fallback"] is True

    # 2. Мокаем отсутствие плагинов скачивания
    monkeypatch.setattr(plugin_manager, "has_ingestion_plugins", lambda: False)

    # Заполняем кэш сетевых кандидатов с отрицательными ID
    discovery_engine.set_cached_candidates([
        {
            "id": -1001,
            "title": "Network Demo Track",
            "artist": "Demo Artist",
            "duration": 30.0,
            "preview_url": "https://cdns-preview.stream/track.mp3",
            "file_path": "https://cdns-preview.stream/track.mp3",
            "is_discovery": True,
            "discovery_reason": "Top Hits"
        }
    ])

    cand = discovery_engine.get_discovery_candidate(db_session, allow_preview_fallback=True)
    assert cand is not None
    assert cand["id"] == -1001
    assert cand["is_preview"] is True
    assert "30с демо" in cand["discovery_reason"]
    assert cand["preview_url"] == "https://cdns-preview.stream/track.mp3"


def test_vibe_engine_100_percent_discovery_never_returns_local_tracks(db_session, monkeypatch):
    """
    Проверяет, что при discovery_ratio=1.0 Поток возвращает ТОЛЬКО новинки из сети / буфера
    и ни при каких обстоятельствах не подмешивает треки из локальной медиатеки.
    """
    from recommendations.vibe_engine import VibeEngine
    from recommendations.discovery import discovery_engine

    # Добавляем локальные треки в фонотеку
    t_local = Track(
        title="My Local Song",
        artist="Local Artist",
        duration=200.0,
        audio_format="mp3",
        file_path="/music/local.mp3",
        is_discovery=False
    )
    db_session.add(t_local)
    db_session.commit()

    engine = VibeEngine(db_session)

    # 1. При наличии сетевого кандидата — возвращается сетевой кандидат
    discovery_engine.set_cached_candidates([
        {
            "id": -2001,
            "title": "Internet Fresh Hit",
            "artist": "Internet Artist",
            "duration": 30.0,
            "preview_url": "https://network.preview/hit.mp3",
            "file_path": "https://network.preview/hit.mp3",
            "is_discovery": True,
            "discovery_reason": "Fresh from web"
        }
    ])

    track_100 = engine.get_next_vibe_track(discovery_ratio=1.0)
    assert track_100 is not None
    assert track_100["id"] == -2001
    assert track_100["artist"] == "Internet Artist"

    # 2. Если сетевых треков нет (пустой кэш и сеть не вернула) — возвращает None, а НЕ локальную медиатеку!
    discovery_engine.set_cached_candidates([])
    monkeypatch.setattr(discovery_engine, "_fetch_candidates_from_network", lambda seeds, db: [])

    track_empty = engine.get_next_vibe_track(discovery_ratio=1.0)
    assert track_empty is None  # Ни в коем случае не t_local!

    # 3. При 0% (Только знакомое) — штатно играет локальная медиатека
    track_0 = engine.get_next_vibe_track(discovery_ratio=0.0)
    assert track_0 is not None
    assert track_0.id == t_local.id


def test_stream_api_100_percent_discovery_status(client, auth_headers, db_session, monkeypatch):
    """Проверяет корректное сообщение об ошибке в API при недоступности сети на 100% новизне."""
    from recommendations.discovery import discovery_engine

    discovery_engine.set_cached_candidates([])
    monkeypatch.setattr(discovery_engine, "_fetch_candidates_from_network", lambda seeds, db: [])

    res = client.get("/api/stream/next?discovery_ratio=1.0", headers=auth_headers)
    assert res.status_code == 404
    assert "интернета" in res.json()["detail"]


def test_vibe_engine_personalization_boosts_liked_track(db_session):
    """Проверяет, что конкретный лайкнутый трек получает приоритетный персональный буст."""
    from recommendations.vibe_engine import VibeEngine
    from database.models import UserReaction

    t1 = Track(title="Liked Hit", artist="Same Artist", duration=180, audio_format="mp3", file_path="t1.mp3", bpm=120.0, energy=0.7)
    t2 = Track(title="Normal Track", artist="Same Artist", duration=180, audio_format="mp3", file_path="t2.mp3", bpm=120.0, energy=0.7)
    db_session.add_all([t1, t2])
    db_session.commit()

    # Лайкаем именно t1
    rx = UserReaction(track_id=t1.id, is_liked=True)
    db_session.add(rx)
    db_session.commit()

    engine = VibeEngine(db_session)
    # Запускаем выборку для статистической надежности
    results = [engine.get_next_vibe_track(discovery_ratio=0.0).id for _ in range(25)]
    assert t1.id in results
    assert results.count(t1.id) > results.count(t2.id)


def test_seed_artists_filter_by_mood(db_session):
    """Проверяет, что сид-артисты для рекомендаций из интернета фильтруются по целевому настроению."""
    from recommendations.discovery import discovery_engine
    from database.models import UserReaction

    t_chill = Track(title="Chill Track", artist="Chill Master", duration=180, audio_format="mp3", file_path="c.mp3", bpm=80.0, energy=0.3, loudness_lufs=-12.0)
    t_energy = Track(title="Energy Track", artist="Energy Rocker", duration=180, audio_format="mp3", file_path="e.mp3", bpm=135.0, energy=0.9, loudness_lufs=-5.0)
    db_session.add_all([t_chill, t_energy])
    db_session.commit()

    db_session.add_all([
        UserReaction(track_id=t_chill.id, is_liked=True),
        UserReaction(track_id=t_energy.id, is_liked=True)
    ])
    db_session.commit()

    seeds_chill = discovery_engine.get_seed_artists(db_session, limit=2, mood="chill")
    assert "Chill Master" in seeds_chill

    seeds_energy = discovery_engine.get_seed_artists(db_session, limit=2, mood="energy")
    assert "Energy Rocker" in seeds_energy


def test_parallel_library_analyzer(db_session, monkeypatch):
    """Проверяет параллельный анализ фонотеки пулом воркеров и детальный статус."""
    from recommendations.analyzer import LibraryAnalyzer
    import time

    tracks = [
        Track(title=f"Song {i}", artist="Artist", duration=180, audio_format="mp3", file_path=f"fake_{i}.mp3")
        for i in range(8)
    ]
    db_session.add_all(tracks)
    db_session.commit()

    # Мокаем извлечение характеристик, чтобы не вызывать реальный ffmpeg
    def mock_extract(path, **kwargs):
        return {"bpm": 128.0, "energy": 0.8, "valence": 0.6, "danceability": 0.7, "vector": [0.5]*16}

    def mock_loudness(path, **kwargs):
        return {"loudness_lufs": -9.0, "gain_db": 0.0, "peak_db": -1.0}

    monkeypatch.setattr("recommendations.analyzer.extract_audio_features", mock_extract)
    monkeypatch.setattr("recommendations.analyzer.measure_track_loudness", mock_loudness)
    monkeypatch.setattr("os.path.exists", lambda p: True)

    # Используем правильную потокобезопасную фабрику сессий SessionLocal
    from database.db import SessionLocal
    analyzer = LibraryAnalyzer(session_factory=SessionLocal)
    assert analyzer.start_analysis(batch_size=8, max_workers=3) is True

    # Ждем завершения анализа
    for _ in range(50):
        if not analyzer.is_running:
            break
        time.sleep(0.05)

    status = analyzer.get_status(db_session)
    assert status["is_running"] is False
    assert status["total_tracks"] >= 8
    assert status["analyzed_tracks"] >= 8
    assert "active_workers" in status
    assert "current_tracks" in status

    # Проверяем, что в БД у всех треков проставились BPM и Loudness
    for t in tracks:
        db_session.refresh(t)
        assert t.bpm == 128.0
        assert t.loudness_lufs == -9.0


def test_vibe_engine_skip_penalty_and_playback_event(client, auth_headers, db_session):
    """Проверяет эндпоинт событий воспроизведения и штраф за пропуск трека в Потоке."""
    from database.models import PlayHistory
    from recommendations.vibe_engine import VibeEngine

    t_good = Track(title="Keep Listening", artist="Good Artist", duration=180, audio_format="mp3", file_path="g.mp3", bpm=120.0, energy=0.7)
    t_skip = Track(title="Skip Me Fast", artist="Skipped Artist", duration=180, audio_format="mp3", file_path="s.mp3", bpm=120.0, energy=0.7)
    db_session.add_all([t_good, t_skip])
    db_session.commit()

    # 1. Отправляем событие раннего пропуска для t_skip через API
    event_res = client.post("/api/stream/playback-event", headers=auth_headers, json={
        "track_id": t_skip.id,
        "listened_duration": 5.2,
        "completed": False,
        "skipped": True
    })
    assert event_res.status_code == 200
    assert event_res.json()["skipped"] is True

    # 2. Добавляем еще один скип для накопления штрафа
    client.post("/api/stream/playback-event", headers=auth_headers, json={
        "track_id": t_skip.id,
        "listened_duration": 8.0,
        "completed": False,
        "skipped": True
    })

    # 3. Запрашиваем трек у VibeEngine
    engine = VibeEngine(db_session)
    picks = [engine.get_next_vibe_track(discovery_ratio=0.0).id for _ in range(10)]

    # Трек t_good с нулевым числом скипов должен выбираться намного чаще, чем t_skip со штрафом
    assert picks.count(t_good.id) > picks.count(t_skip.id)


def test_vibe_engine_dayparting_night_vs_morning(db_session):
    """Проверяет адаптацию потока под время суток (Dayparting)."""
    from recommendations.vibe_engine import VibeEngine

    # t_calm: тихий, низкоэнергичный (идеален для ночи)
    t_calm = Track(title="Night Ambient", artist="Chill Guy", duration=200, audio_format="flac", file_path="calm.flac", bpm=85.0, energy=0.25, loudness_lufs=-14.0)
    # t_energetic: громкий, клубный (подходит для утра/дня)
    t_energetic = Track(title="Morning Booster", artist="Club Master", duration=180, audio_format="mp3", file_path="booster.mp3", bpm=130.0, energy=0.88, loudness_lufs=-6.0)
    db_session.add_all([t_calm, t_energetic])
    db_session.commit()

    engine = VibeEngine(db_session)

    # Имитируем ночь: смещение часового пояса так, чтобы получилось 02:00
    # Вычисляем смещение от текущего часа UTC
    import datetime
    cur_utc_hour = datetime.datetime.now(datetime.timezone.utc).hour
    night_offset = (2 - cur_utc_hour) * 60
    night_picks = [
        engine.get_next_vibe_track(discovery_ratio=0.0, tz_offset_minutes=night_offset).id
        for _ in range(15)
    ]
    assert night_picks.count(t_calm.id) > night_picks.count(t_energetic.id)


def test_user_taste_centroid_computation(db_session):
    """Проверяет вычисление математического центроида вкуса пользователя (User Taste Centroid)."""
    from recommendations.embeddings import compute_user_taste_centroid, serialize_vector, cosine_similarity
    from database.models import UserReaction

    # Создаем 2 трека с разными акустическими векторами
    # v1: темп 140, высокая энергия
    v1 = [1.0, 0.9, 0.8, 0.7] + [0.1] * 12
    # v2: темп 80, низкая энергия
    v2 = [0.2, 0.2, 0.3, 0.4] + [0.0] * 12

    t1 = Track(title="Heavy Rock", artist="Rocker", duration=210, audio_format="flac", file_path="t1_rock.flac", embedding_json=serialize_vector(v1), bpm=140.0, energy=0.9)
    t2 = Track(title="Lofi Beat", artist="Beater", duration=160, audio_format="flac", file_path="t2_lofi.flac", embedding_json=serialize_vector(v2), bpm=80.0, energy=0.2)
    db_session.add_all([t1, t2])
    db_session.commit()

    # Ставим лайк треку t1
    db_session.add(UserReaction(track_id=t1.id, is_liked=True))
    db_session.commit()

    centroid = compute_user_taste_centroid(db_session)
    assert len(centroid) == 16

    # Длина вектора L2 должна быть близка к 1.0 (нормализация)
    norm = sum(x * x for x in centroid) ** 0.5
    assert abs(norm - 1.0) < 0.01

    # Из-за лайка центроид должен быть значительно ближе к v1, чем к v2
    sim_v1 = cosine_similarity(centroid, v1)
    sim_v2 = cosine_similarity(centroid, v2)
    assert sim_v1 > sim_v2


def test_dynamic_session_drift_updates():
    """Проверяет дрейф сессионного вектора предпочтений при лайке, дослушивании и скипе."""
    from recommendations.embeddings import update_session_drift_vector, cosine_similarity

    # Ортогональные векторы: начальное сходство = 0.0
    base_session = [1.0 if i < 8 else 0.0 for i in range(16)]
    track_v = [0.0 if i < 8 else 1.0 for i in range(16)]
    assert cosine_similarity(base_session, track_v) == 0.0

    # Лайк трека должен приблизить сессионный вектор к треку
    liked_session = update_session_drift_vector(base_session, track_v, action="like")
    assert cosine_similarity(liked_session, track_v) > cosine_similarity(base_session, track_v)

    # Скип трека должен оттолкнуть сессионный вектор
    skip_track = [1.0 if i < 4 else 0.0 for i in range(16)]
    skipped_session = update_session_drift_vector(base_session, skip_track, action="skip")
    assert cosine_similarity(skipped_session, skip_track) < cosine_similarity(base_session, skip_track)


def test_collaborative_graph_client_parsing_and_fallback(monkeypatch):
    """Проверяет парсинг коллаборативного графа ассоциаций и работу прерывателя цепи."""
    from recommendations.collaborative import CollaborativeGraphClient

    client = CollaborativeGraphClient(api_key="test_key")

    class MockResponse:
        status_code = 200

        def json(self):
            return {
                "similartracks": {
                    "track": [
                        {
                            "name": "Breathe",
                            "artist": {"name": "The Prodigy"},
                            "match": "0.95"
                        },
                        {
                            "name": "Block Rockin' Beats",
                            "artist": {"name": "The Chemical Brothers"},
                            "match": "0.82"
                        }
                    ]
                }
            }

    monkeypatch.setattr("requests.get", lambda *args, **kwargs: MockResponse())

    similars = client.get_similar_tracks("The Prodigy", "Firestarter", limit=5)
    assert len(similars) == 2
    assert similars[0]["title"] == "Breathe"
    assert similars[0]["artist"] == "The Prodigy"
    assert similars[0]["match"] == 0.95
    assert similars[1]["artist"] == "The Chemical Brothers"


def test_vector_index_nearest_tracks_search(db_session):
    """Проверяет работу векторного поиска ближайших треков (Nearest Neighbors)."""
    from database.vector_index import find_nearest_tracks, sync_track_embedding_vec
    from recommendations.embeddings import serialize_vector

    target = [1.0, 0.9, 0.8, 0.7] + [0.0] * 12
    close_v = [0.95, 0.88, 0.75, 0.68] + [0.0] * 12
    far_v = [0.1, 0.05, 0.1, 0.0] + [0.0] * 12

    t_close = Track(title="Near Song", artist="Acoustic Twin", duration=180, audio_format="flac", file_path="near.flac", embedding_json=serialize_vector(close_v))
    t_far = Track(title="Distant Song", artist="Stranger", duration=240, audio_format="flac", file_path="far.flac", embedding_json=serialize_vector(far_v))
    db_session.add_all([t_close, t_far])
    db_session.commit()
    sync_track_embedding_vec(db_session, t_close)
    sync_track_embedding_vec(db_session, t_far)
    db_session.commit()

    nearest = find_nearest_tracks(db_session, target_vector=target, limit=2)
    assert len(nearest) >= 1
    # Первый ближайший должен быть именно t_close
    assert nearest[0].id == t_close.id

