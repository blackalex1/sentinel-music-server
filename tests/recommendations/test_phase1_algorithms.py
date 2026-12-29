import math
import struct
import wave
from unittest.mock import MagicMock

import pytest

from core.quality import compute_track_quality_score
from core.vectors import cosine_similarity, serialize_vector
from database.models import Track, User, UserReaction
from database.mood import apply_mood_filter
from recommendations.analyzer import LibraryAnalyzer
from recommendations.discovery import DiscoveryEngine, _is_track_in_library
from recommendations.embeddings import extract_audio_features, update_session_drift_vector
from recommendations.loudness import measure_track_loudness
from recommendations.mood import classify_track_moods
from recommendations.vibe_engine import VibeEngine


def _write_test_wav(path, duration_sec: float, quiet_intro_sec: float = 0.0, major: bool = True, bpm: float = 120.0):
    sr = 22050
    n_samples = int(sr * duration_sec)
    beat_period = 60.0 / bpm
    third = 329.63 if major else 311.13  # E4 vs D#4 (C major vs C minor)
    with wave.open(str(path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_samples):
            t = i / sr
            if t < quiet_intro_sec:
                amp = 0.03
                perc = 0.0
            else:
                phase = t % beat_period
                amp = 0.90 if phase < 0.12 else 0.55
                perc = 0.32 * math.sin(2 * math.pi * 3200.0 * t) if phase < 0.06 else 0.0
            harm = 0.28 * math.sin(2 * math.pi * (261.63 * 4) * t) if t >= quiet_intro_sec else 0.0
            sig = amp * (
                0.55 * math.sin(2 * math.pi * 261.63 * t)
                + 0.35 * math.sin(2 * math.pi * third * t)
                + 0.25 * math.sin(2 * math.pi * 392.00 * t)
                + harm
            ) + perc
            frames.extend(struct.pack("<h", max(-32767, min(32767, int(sig * 32767)))))
        wf.writeframes(bytes(frames))


def test_extract_audio_features_no_fallback_and_full_track_handles_quiet_intro(tmp_path):
    with pytest.raises(FileNotFoundError):
        extract_audio_features(str(tmp_path / "does_not_exist.flac"))

    # 31-секундный трек (ранее падал из-за 30s сдвига) с тихим интро 18 сек и активным дропом в конце
    wav_31s = tmp_path / "crescendo_31s.wav"
    _write_test_wav(wav_31s, duration_sec=31.0, quiet_intro_sec=18.0, major=True, bpm=124.0)
    wav_quiet = tmp_path / "quiet_10s.wav"
    _write_test_wav(wav_quiet, duration_sec=10.0, quiet_intro_sec=10.0, major=True, bpm=124.0)

    feat = extract_audio_features(str(wav_31s))
    feat_q = extract_audio_features(str(wav_quiet))
    assert len(feat["vector"]) == 16
    assert abs(feat["bpm"] - 124.0) <= 5.0
    # Активная концовка отражается в energy и заметно превосходит чисто тихое вступление
    assert feat["energy"] > 0.35
    assert feat["energy"] > feat_q["energy"] + 0.15
    # Минорный трек получает более низкую harmonic valence, чем идентичный мажорный
    wav_minor = tmp_path / "minor_10s.wav"
    _write_test_wav(wav_minor, duration_sec=10.0, quiet_intro_sec=0.0, major=False, bpm=100.0)
    wav_major = tmp_path / "major_10s.wav"
    _write_test_wav(wav_major, duration_sec=10.0, quiet_intro_sec=0.0, major=True, bpm=100.0)
    assert extract_audio_features(str(wav_major))["valence"] > extract_audio_features(str(wav_minor))["valence"]


def test_loudness_positive_true_peak_and_summary_section(tmp_path, monkeypatch):
    fake_file = tmp_path / "clip.mp3"
    fake_file.write_bytes(b"dummy")

    # Имитируем stderr, где промежуточные логи содержат другие числа, а Summary имеет положительный True Peak +1.8 dBFS
    stderr_out = """[Parsed_ebur128] t: 1.0  M: -18.0 S: -18.0
Summary:
  Integrated loudness:
    I:         -7.5 LUFS
    Threshold: -18.0 LUFS
  Loudness range:
    LRA:         6.2 LU
  True peak:
    Peak:        +1.8 dBFS
"""
    proc_ok = MagicMock()
    proc_ok.returncode = 0
    proc_ok.communicate.return_value = ("", stderr_out)
    monkeypatch.setattr("recommendations.loudness.subprocess.Popen", lambda *a, **kw: proc_ok)

    res = measure_track_loudness(str(fake_file), target_lufs=-14.0)
    assert res is not None
    assert res["loudness_lufs"] == -7.5
    assert res["peak_db"] == 1.8
    # При peak=+1.8 и gain=-6.5 итоговый peak+gain <= -1.0 (-2.8 или -6.5) — не обрезается ложным clamp 0.0
    assert res["gain_db"] == -6.5

    # При ненулевом коде возврата ffmpeg возвращается None (без -14 LUFS заглушки)
    proc_err = MagicMock()
    proc_err.returncode = 1
    proc_err.communicate.return_value = ("", "Summary:\n  Integrated loudness:\n    I: -14.0 LUFS")
    monkeypatch.setattr("recommendations.loudness.subprocess.Popen", lambda *a, **kw: proc_err)
    assert measure_track_loudness(str(fake_file)) is None


def test_mood_sql_and_python_parity(db_session):
    tracks = [
        Track(title="Unanalyzed", artist="A", duration=120, file_path="/m/u.flac"),
        Track(title="Quiet120", artist="B", duration=180, file_path="/m/q120.flac", bpm=120.0, energy=0.25, valence=0.48, danceability=0.40, loudness_lufs=-16.0),
        Track(title="DarkClub", artist="C", duration=180, file_path="/m/dc.flac", bpm=128.0, energy=0.88, valence=0.18, danceability=0.85, loudness_lufs=-6.5),
        Track(title="FastChillNoLeak", artist="D", duration=180, file_path="/m/fc.flac", bpm=160.0, energy=0.45, valence=0.50, danceability=0.60, loudness_lufs=-9.0),
        Track(title="TrueChill", artist="E", duration=180, file_path="/m/tc.flac", bpm=82.0, energy=0.28, valence=0.55, danceability=0.35, loudness_lufs=-13.0),
        Track(title="TrueHappy", artist="F", duration=180, file_path="/m/th.flac", bpm=118.0, energy=0.72, valence=0.82, danceability=0.78, loudness_lufs=-8.0),
        Track(title="TrueSad", artist="G", duration=180, file_path="/m/ts.flac", bpm=85.0, energy=0.35, valence=0.22, danceability=0.40, loudness_lufs=-11.5),
    ]
    db_session.add_all(tracks)
    db_session.commit()

    for mood in ("energy", "chill", "happy", "sad"):
        sql_titles = {t.title for t in apply_mood_filter(db_session.query(Track), mood).all()}
        py_titles = {t.title for t in tracks if mood in classify_track_moods(t)}
        assert sql_titles == py_titles, f"Mismatch for mood={mood}: sql={sql_titles} vs py={py_titles}"

    assert classify_track_moods(tracks[0]) == []
    assert "energy" not in classify_track_moods(tracks[1])
    assert "happy" not in classify_track_moods(tracks[2])
    assert "chill" not in classify_track_moods(tracks[3])
    assert "sad" not in classify_track_moods(tracks[2])

    # Защита Квадранта II (Till I Collapse) от утечки в sad и попадание мечтательного инди (Apocalypse) в chill
    aggressive_drive = Track(title="TillICollapse", artist="H", duration=200, file_path="/m/q2.flac", bpm=85.5, energy=0.78, valence=0.38, danceability=0.47, loudness_lufs=-6.4)
    dreamy_chill = Track(title="DreamyCalm", artist="I", duration=200, file_path="/m/dc2.flac", bpm=94.0, energy=0.53, valence=0.38, danceability=0.58, loudness_lufs=-9.0)
    assert "energy" in classify_track_moods(aggressive_drive)
    assert "sad" not in classify_track_moods(aggressive_drive)
    assert "chill" in classify_track_moods(dreamy_chill)
    assert "energy" not in classify_track_moods(dreamy_chill)


def test_session_drift_skip_never_inverts_sign():
    base = [0.5, 0.5, 0.5, 0.5] + [0.0] * 12
    strong_aligned_high_norm = [2.0, 2.0, 2.0, 2.0] + [0.0] * 12
    drifted = update_session_drift_vector(base, strong_aligned_high_norm, action="skip")
    assert len(drifted) == 16
    assert all(x >= 0.0 for x in drifted)


def test_quality_score_canonical_ordering():
    flac_20mb = compute_track_quality_score("flac", 950, 20 * 1024 * 1024, duration=210.0)
    mp3_30mb = compute_track_quality_score("mp3", 320, 30 * 1024 * 1024, duration=210.0)
    clip_flac = compute_track_quality_score("flac", 1000, 5 * 1024 * 1024, duration=30.0)
    mp3_192 = compute_track_quality_score("mp3", 192, 4 * 1024 * 1024, duration=210.0)

    assert flac_20mb > mp3_30mb > mp3_192 > clip_flac


def test_analyzer_reprocesses_missing_embedding_without_loop(db_session, tmp_path, monkeypatch):
    from database.db import SessionLocal

    wav_path = tmp_path / "valid_audio.wav"
    _write_test_wav(wav_path, duration_sec=4.0, bpm=120.0)

    # Трек с заполненным bpm/energy/valence, но embedding_json=None
    t = Track(
        title="Half Analyzed",
        artist="Artist",
        duration=4.0,
        audio_format="wav",
        file_path=str(wav_path),
        bpm=120.0,
        energy=0.7,
        valence=0.6,
        danceability=None,
        loudness_lufs=-10.0,
        embedding_json=None,
    )
    db_session.add(t)
    db_session.commit()
    tid = t.id

    called = {"count": 0}
    orig_extract = extract_audio_features

    def spy_extract(fp):
        called["count"] += 1
        return orig_extract(fp)

    monkeypatch.setattr("recommendations.analyzer.extract_audio_features", spy_extract)
    analyzer = LibraryAnalyzer(session_factory=SessionLocal)
    assert analyzer._process_single_track(tid) is True
    assert called["count"] == 1

    db_session.refresh(t)
    assert t.danceability is not None
    assert t.embedding_json is not None


def test_discovery_mood_cache_isolation_and_exact_dedup(db_session):
    db_session.add(Track(title="Go", artist="Art", duration=180, file_path="/m/art_go.mp3"))
    db_session.commit()

    assert _is_track_in_library(db_session, "Art", "Go") is True
    # Короткое название НЕ должно блокировать другой длинный трек через substring LIKE
    assert _is_track_in_library(db_session, "Artist", "Go Ahead") is False

    eng = DiscoveryEngine()
    eng.set_cached_candidates(
        [{"id": -10, "artist": "Metallica", "title": "Fuel", "preview_url": "https://cdn.example/fuel.mp3"}],
        user_id=1,
        mood="energy",
    )
    eng.set_cached_candidates(
        [{"id": -11, "artist": "Bonobo", "title": "Kiara", "preview_url": "https://cdn.example/kiara.mp3"}],
        user_id=1,
        mood="chill",
    )

    c_chill = eng.get_discovery_candidate(db_session, mood="chill", only_network=True, user_id=1)
    assert c_chill is not None and c_chill["artist"] == "Bonobo"
    c_energy = eng.get_discovery_candidate(db_session, mood="energy", only_network=True, user_id=1)
    assert c_energy is not None and c_energy["artist"] == "Metallica"


def test_vibe_engine_explicit_like_beats_library_auto_like(db_session):
    u = User(username="pref_tester", password_hash="x", salt="y", is_admin=False)
    db_session.add(u)
    db_session.commit()

    v = serialize_vector([0.7, 0.7, 0.7, 0.7] + [0.0] * 12)
    t_auto = Track(title="AutoLiked", artist="Art1", duration=180, file_path="/m/a.flac", embedding_json=v, bpm=120.0, energy=0.7)
    t_explicit = Track(title="ManualHeart", artist="Art2", duration=180, file_path="/m/b.flac", embedding_json=v, bpm=120.0, energy=0.7)
    db_session.add_all([t_auto, t_explicit])
    db_session.commit()

    db_session.add_all([
        UserReaction(track_id=t_auto.id, user_id=None, is_liked=True),
        UserReaction(track_id=t_explicit.id, user_id=u.id, is_liked=True),
    ])
    db_session.commit()

    eng = VibeEngine(db_session, user_id=u.id)
    picks = [eng.get_next_vibe_track(discovery_ratio=0.0).id for _ in range(30)]
    assert picks.count(t_explicit.id) > picks.count(t_auto.id)
