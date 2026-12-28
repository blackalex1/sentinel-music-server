import os
import json
import time
import threading
import subprocess
from typing import Dict, Any, List, Optional, Tuple


def extract_audio_features(file_path: str, offset_seconds: float = 30.0, duration_seconds: float = 30.0) -> Dict[str, Any]:
    """
    Извлекает музыкальные и психоакустические характеристики трека:
    - bpm (Float): темп по автокорреляции огибающей темпа
    - energy (Float, 0.05 - 0.99): плотность и среднеквадратичная громкость (RMS)
    - valence (Float, 0.05 - 0.95): позитивность/мажорность по профилям Крумхансла-Шмуклера
    - danceability (Float, 0.05 - 0.95): танцевальность по регулярности и темпу
    - vector (List[float]): 16-мерный вектор признаков для косинусного сравнения
    """
    try:
        import numpy as np
        from scipy.signal import correlate

        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Файл не найден: {file_path}")

        # 1. Читаем фрагмент в raw float32 PCM через ffmpeg (mono, 22050 Hz)
        cmd = [
            "ffmpeg",
            "-ss", str(offset_seconds),
            "-t", str(duration_seconds),
            "-i", file_path,
            "-f", "f32le",
            "-ac", "1",
            "-ar", "22050",
            "-loglevel", "quiet",
            "-"
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            raw_bytes, _ = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            raw_bytes, _ = proc.communicate()

        if not raw_bytes or len(raw_bytes) < 44100:
            # Если трек короче 30 секунд или смещение слишком велико, пробуем с 0 секунды
            cmd[2] = "0"
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                raw_bytes, _ = proc.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                raw_bytes, _ = proc.communicate()

        y = np.frombuffer(raw_bytes, dtype=np.float32)
        if len(y) < 44100:
            raise ValueError("Недостаточно аудиоданных для анализа")

        sr = 22050

        # 2. Энергия (Root Mean Square Loudness)
        rms = float(np.sqrt(np.mean(y ** 2)))
        energy = float(np.clip((rms - 0.03) / 0.28, 0.05, 0.99))

        # 3. Темп (BPM) через автокорреляцию огибающей
        hop = 512
        frames = [y[i:i + hop] for i in range(0, len(y) - hop, hop)]
        env = np.array([np.sqrt(np.mean(f ** 2)) for f in frames])
        diff_env = np.maximum(0, np.diff(env))
        if len(diff_env) > 1:
            diff_env = diff_env - np.mean(diff_env)
            autocorr = correlate(diff_env, diff_env, mode="full")
            autocorr = autocorr[len(autocorr) // 2:]

            fps = sr / hop
            min_lag = int(fps * 60 / 180)  # max 180 BPM
            max_lag = int(fps * 60 / 65)   # min 65 BPM
            lags = autocorr[min_lag:max_lag]
            if len(lags) > 0 and np.max(lags) > 0:
                best_lag = min_lag + int(np.argmax(lags))
                bpm = round(float((fps * 60) / best_lag), 1)
            else:
                bpm = 120.0
        else:
            bpm = 120.0

        # 4. Тональность и Valence (Мажорность / Позитивность)
        # Спектральная хромограмма 12 полутонов
        freqs = np.fft.rfftfreq(len(y), 1 / sr)
        fft_mag = np.abs(np.fft.rfft(y))

        chroma = np.zeros(12, dtype=np.float64)
        for p in range(48, 84):  # MIDI ноты C3..B5 (130 - 1000 Hz)
            f0 = 440.0 * (2.0 ** ((p - 69) / 12.0))
            band_mask = (freqs >= f0 * 0.975) & (freqs <= f0 * 1.025)
            if np.any(band_mask):
                chroma[p % 12] += np.sum(fft_mag[band_mask])

        chroma_sum = np.sum(chroma)
        if chroma_sum > 0:
            chroma /= chroma_sum

        # Профили тональностей Крумхансла-Шмуклера
        major_prof = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
        minor_prof = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

        if chroma_sum > 0 and np.std(chroma) > 1e-5:
            major_corr = max(
                float(np.corrcoef(np.roll(chroma, -i), major_prof)[0, 1])
                for i in range(12)
            )
            minor_corr = max(
                float(np.corrcoef(np.roll(chroma, -i), minor_prof)[0, 1])
                for i in range(12)
            )
            harmonic_valence = float(np.clip(0.5 + (major_corr - minor_corr) * 1.2, 0.1, 0.9))
        else:
            harmonic_valence = 0.5

        # Спектральная яркость (Spectral Centroid / Тональный баланс высоких частот)
        centroid = float(np.sum(freqs * fft_mag) / (np.sum(fft_mag) + 1e-9))
        brightness = float(np.clip((centroid - 1200.0) / 2400.0, 0.1, 0.9))

        # 5. Танцевальность (Danceability)
        tempo_factor = max(0.0, 1.0 - abs(bpm - 122.5) / 55.0)
        danceability = float(np.clip(0.35 * energy + 0.65 * tempo_factor, 0.05, 0.95))

        # Интегральный Valence (35% гармонический лад, 35% яркость спектра, 30% танцевальный кач)
        valence = float(np.clip(0.35 * harmonic_valence + 0.35 * brightness + 0.30 * danceability, 0.05, 0.95))

        import math
        bpm = bpm if math.isfinite(bpm) and bpm > 0 else 120.0
        energy = energy if math.isfinite(energy) else 0.5
        valence = valence if math.isfinite(valence) else 0.5
        danceability = danceability if math.isfinite(danceability) else 0.5

        # 6. Вектор признаков (16D)
        vector = [
            round(bpm / 180.0, 3),
            round(energy, 3),
            round(valence, 3),
            round(danceability, 3)
        ] + [round(float(c), 3) if math.isfinite(float(c)) else 0.0 for c in chroma[:12]]

        return {
            "bpm": round(bpm, 1),
            "energy": round(energy, 3),
            "valence": round(valence, 3),
            "danceability": round(danceability, 2),
            "vector": vector
        }

    except Exception:
        # Надежный фоллбэк при отсутствии ffmpeg, numpy/scipy или битом файле
        return {
            "bpm": 120.0,
            "energy": 0.5,
            "valence": 0.5,
            "danceability": 0.5,
            "vector": [0.667, 0.5, 0.5, 0.5] + [0.0] * 12
        }


from core.vectors import (  # noqa: F401
    serialize_vector,
    deserialize_vector,
    cosine_similarity,
    normalize_vector,
)


_CENTROID_CACHE: Dict[Tuple[int, Optional[int], Optional[str]], Tuple[float, Tuple[int, int, int, int, int], List[float]]] = {}
_CENTROID_CACHE_LOCK = threading.Lock()
_CENTROID_CACHE_TTL = 300.0


def invalidate_centroid_cache() -> None:
    """Сбрасывает кэш центроида вкуса пользователя."""
    with _CENTROID_CACHE_LOCK:
        _CENTROID_CACHE.clear()


def _resolve_user_reaction_sets(db, user_id: Optional[int]):
    """Возвращает (liked_ids, disliked_ids) с учетом изоляции по user_id и приоритета над legacy user_id=None."""
    from sqlalchemy import or_
    from database.models import UserReaction

    rx_query = db.query(
        UserReaction.track_id,
        UserReaction.user_id,
        UserReaction.is_liked,
        UserReaction.is_disliked,
    )
    if user_id is not None:
        rx_query = rx_query.filter(or_(UserReaction.user_id == user_id, UserReaction.user_id.is_(None)))
    else:
        rx_query = rx_query.filter(UserReaction.user_id.is_(None))

    user_rows = {}
    legacy_rows = {}
    for tid, rx_uid, is_liked, is_disliked in rx_query.all():
        if user_id is not None and rx_uid == user_id:
            user_rows[tid] = (bool(is_liked), bool(is_disliked))
        else:
            legacy_rows[tid] = (bool(is_liked), bool(is_disliked))

    merged = dict(legacy_rows)
    merged.update(user_rows)
    liked_ids = {tid for tid, (is_l, is_d) in merged.items() if is_l and not is_d}
    disliked_ids = {tid for tid, (_, is_d) in merged.items() if is_d}
    return liked_ids, disliked_ids


def compute_user_taste_centroid(db, mood: Optional[str] = None, user_id: Optional[int] = None) -> List[float]:
    """
    Вычисляет математический центроид вкуса пользователя (User Taste Centroid)
    по всей коллекции треков с учетом лайков, истории прослушиваний и настроения.
    Кэшируется с проверкой актуальности счетчиков в БД (изолированно по user_id).
    """
    import math
    from sqlalchemy import func, case, or_
    from database.models import Track, UserReaction, PlayHistory
    from database.mood import apply_mood_filter

    bind_id = id(db.get_bind()) if hasattr(db, "get_bind") else 0
    cache_key = (bind_id, user_id, mood or "default")

    track_cnt = db.query(func.count(Track.id)).filter(Track.is_discovery == False).scalar() or 0
    react_q = db.query(
        func.count(case((UserReaction.is_liked == True, 1))).label("likes"),
        func.count(case((UserReaction.is_disliked == True, 1))).label("dislikes"),
    )
    play_q = db.query(
        func.count(case((PlayHistory.completed == True, 1))).label("completes"),
        func.count(case((PlayHistory.skipped == True, 1))).label("skips"),
    )
    if user_id is not None:
        react_q = react_q.filter(or_(UserReaction.user_id == user_id, UserReaction.user_id.is_(None)))
        play_q = play_q.filter(or_(PlayHistory.user_id == user_id, PlayHistory.user_id.is_(None)))
    else:
        react_q = react_q.filter(UserReaction.user_id.is_(None))
        play_q = play_q.filter(PlayHistory.user_id.is_(None))

    react_row = react_q.first()
    play_row = play_q.first()
    fingerprint = (
        int(track_cnt),
        int(react_row.likes or 0) if react_row else 0,
        int(react_row.dislikes or 0) if react_row else 0,
        int(play_row.completes or 0) if play_row else 0,
        int(play_row.skips or 0) if play_row else 0,
    )

    now = time.time()
    with _CENTROID_CACHE_LOCK:
        cached = _CENTROID_CACHE.get(cache_key)
        if cached:
            ts, cached_fp, cached_vec = cached
            if cached_fp == fingerprint and (now - ts) < _CENTROID_CACHE_TTL:
                return list(cached_vec)

    liked_ids, disliked_ids = _resolve_user_reaction_sets(db, user_id)

    # Статистика дослушиваний и скипов (строго в контексте пользователя)
    play_rows_q = db.query(
        PlayHistory.track_id,
        PlayHistory.completed,
        PlayHistory.skipped,
    )
    if user_id is not None:
        play_rows_q = play_rows_q.filter(or_(PlayHistory.user_id == user_id, PlayHistory.user_id.is_(None)))
    else:
        play_rows_q = play_rows_q.filter(PlayHistory.user_id.is_(None))
    play_rows = play_rows_q.all()
    completes: Dict[int, int] = {}
    skips: Dict[int, int] = {}
    for tid, is_comp, is_skip in play_rows:
        if not tid:
            continue
        if is_comp:
            completes[tid] = completes.get(tid, 0) + 1
        if is_skip:
            skips[tid] = skips.get(tid, 0) + 1

    query = (
        db.query(Track)
        .filter(Track.is_discovery == False)
        .filter(Track.embedding_json.isnot(None))
    )
    if mood and mood not in ("default", "all"):
        query = apply_mood_filter(query, mood)

    tracks = query.all()
    if not tracks:
        default_v = normalize_vector([0.667, 0.5, 0.5, 0.5] + [0.0] * 12)
        with _CENTROID_CACHE_LOCK:
            _CENTROID_CACHE[cache_key] = (now, fingerprint, list(default_v))
        return default_v

    accumulated = [0.0] * 16
    total_weight = 0.0

    for t in tracks:
        if t.id in disliked_ids:
            continue
        vec = deserialize_vector(t.embedding_json)
        if not vec or len(vec) != 16:
            continue

        w = 1.0
        if t.id in liked_ids:
            w += 3.5

        c_cnt = completes.get(t.id, 0)
        if c_cnt > 0:
            w += math.log1p(c_cnt) * 1.2

        s_cnt = skips.get(t.id, 0)
        if s_cnt > 0:
            w -= min(2.0, s_cnt * 1.4)

        if w < 0.1:
            w = 0.1

        for i in range(16):
            accumulated[i] += vec[i] * w
        total_weight += w

    if total_weight <= 0.0:
        result = normalize_vector([0.667, 0.5, 0.5, 0.5] + [0.0] * 12)
    else:
        mean_vec = [accumulated[i] / total_weight for i in range(16)]
        result = normalize_vector(mean_vec)

    with _CENTROID_CACHE_LOCK:
        if len(_CENTROID_CACHE) >= 32:
            _CENTROID_CACHE.clear()
        _CENTROID_CACHE[cache_key] = (now, fingerprint, list(result))
    return result


def update_session_drift_vector(
    current_session_vector: List[float],
    track_vector: List[float],
    action: str = "complete"
) -> List[float]:
    """
    Вычисляет динамический дрейф сессионного вектора предпочтений в реальном времени.
    - like: сильное притяжение к акустическому профилю трека (+0.8)
    - complete: умеренное плавное смещение вектора (+0.35)
    - skip: отталкивание от звучания пропущенного трека (-0.6)
    """
    if not current_session_vector or len(current_session_vector) != 16:
        return track_vector if (track_vector and len(track_vector) == 16) else [0.0] * 16
    if not track_vector or len(track_vector) != 16:
        return current_session_vector

    alpha = 0.35
    if action == "like":
        alpha = 0.80
    elif action == "skip":
        alpha = -0.60

    drifted = [
        c + alpha * t
        for c, t in zip(current_session_vector, track_vector)
    ]
    return normalize_vector(drifted)


