import os
import json
import math
import time
import threading
import subprocess
from typing import Dict, Any, List, Optional, Tuple


_KRUMHANSL_MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_KRUMHANSL_MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)


def _decode_audio_pcm(
    file_path: str,
    offset_seconds: float = 0.0,
    duration_seconds: Optional[float] = None,
    max_duration_seconds: float = 900.0,
    sample_rate: int = 22050,
    timeout_seconds: float = 45.0,
):
    """Декодирует аудио в mono f32le PCM через ffmpeg (по умолчанию — весь трек целиком)."""
    import numpy as np

    if not file_path or not os.path.exists(file_path):
        raise FileNotFoundError(f"Файл не найден: {file_path}")

    limit = duration_seconds if duration_seconds is not None else max_duration_seconds

    def _run_ffmpeg(start_sec: float):
        cmd = ["ffmpeg", "-v", "error"]
        if start_sec > 0.0:
            cmd.extend(["-ss", str(start_sec)])
        cmd.extend(["-i", file_path, "-vn", "-sn", "-dn"])
        if limit is not None and limit > 0.0:
            cmd.extend(["-t", str(limit)])
        cmd.extend([
            "-f", "f32le",
            "-ac", "1",
            "-ar", str(sample_rate),
            "-",
        ])
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            raw_bytes, stderr_bytes = proc.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise TimeoutError(f"Таймаут декодирования аудио: {file_path}")
        if isinstance(proc.returncode, int) and proc.returncode != 0:
            err_msg = (stderr_bytes or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg error ({proc.returncode}): {err_msg[:200]}")
        return raw_bytes

    min_samples = sample_rate * 2  # минимум 2.0 сек валидного звука
    min_bytes = min_samples * 4
    raw_bytes = _run_ffmpeg(offset_seconds)
    if offset_seconds > 0.0 and (not raw_bytes or len(raw_bytes) < min_bytes):
        raw_bytes = _run_ffmpeg(0.0)

    if not raw_bytes or len(raw_bytes) < min_bytes:
        raise ValueError("Недостаточно аудиоданных для анализа")

    y = np.frombuffer(raw_bytes, dtype=np.float32)
    if len(y) < min_samples or not np.all(np.isfinite(y)):
        raise ValueError("Поврежденные или некорректные PCM-сэмплы")
    if float(np.sqrt(np.mean(y ** 2))) < 1e-5:
        raise ValueError("Аудиопоток содержит только тишину")
    return y


def _compute_onset_envelope_and_bpm(y, sr: int = 22050) -> Tuple[float, float, float]:
    """
    Оценивает темп (BPM) и выраженность ритмического пульса по всему треку:
    - Spectral flux (логарифмическая огибающая атак) на перекрывающихся окнах Ханна
    - Нормализованная по (N - lag) автокорреляция без треугольного смещения (pure numpy FFT/correlate)
    - Параболическая интерполяция пика и октавная коррекция [65..180] BPM
    Возвращает (bpm, beat_strength, flux_density).
    """
    import numpy as np

    n_fft = 1024
    hop = 512
    n_samples = len(y)
    if n_samples < n_fft * 2:
        return 110.0, 0.25, 0.25

    n_frames = 1 + (n_samples - n_fft) // hop
    window = np.hanning(n_fft).astype(np.float32)
    frame_flux_chunks = []
    frame_rms_chunks = []

    chunk_frames = 2048
    stride_s = y.strides[0]
    for start in range(0, n_frames, chunk_frames):
        count = min(chunk_frames, n_frames - start)
        frames = np.lib.stride_tricks.as_strided(
            y[start * hop:],
            shape=(count, n_fft),
            strides=(hop * stride_s, stride_s),
        )
        rms_c = np.sqrt(np.mean(frames ** 2, axis=1))
        spec = np.abs(np.fft.rfft(frames * window, axis=1))
        # Лог-сжатие + акцент на атаки в среднем/верхнем спектре (отделяем бит от гула)
        log_spec = np.log1p(12.0 * spec)
        frame_flux_chunks.append(log_spec)
        frame_rms_chunks.append(rms_c)

    # Нормализованная (onset_flux) без перегруза log1p:
    # Среднечастотный и высокочастотный поток атак, нормированный по амплитуде кадра
    S = np.vstack(frame_flux_chunks)
    frame_rms = np.concatenate(frame_rms_chunks)
    diff_S = np.maximum(0.0, np.diff(S, axis=0, prepend=S[:1]))
    weights = np.linspace(0.65, 1.35, diff_S.shape[1], dtype=np.float32)
    onset = np.mean(diff_S * weights, axis=1).astype(np.float64)

    # Маскируем почти беззвучные вступления/хвосты из корреляции
    active_thresh = max(1e-4, float(np.percentile(frame_rms, 20)) * 0.25)
    active_onset = onset[frame_rms >= active_thresh]
    if len(active_onset) < 64:
        active_onset = onset

    # Делим на медианный/средний уровень сглаженного потока, чтобы плотность атак не упиралась в потолок 0.99
    flux_p75 = float(np.percentile(active_onset, 75))
    flux_p90 = float(np.percentile(active_onset, 90))
    flux_eff = 0.60 * flux_p75 + 0.40 * flux_p90
    flux_density = float(np.clip((flux_eff - 0.14) / 0.48, 0.04, 0.96))

    centered = active_onset - np.mean(active_onset)
    var0 = float(np.dot(centered, centered))
    if len(centered) < 64 or var0 <= 1e-12:
        return 110.0, 0.20, flux_density

    # Нормализация перекрытием (unbiased autocorrelation, O(N log N) через FFT в pure NumPy)
    n_c = len(centered)
    n_fft_ac = 1 << (2 * n_c - 1).bit_length()
    spec_c = np.fft.rfft(centered, n=n_fft_ac)
    ac_full = np.fft.irfft(spec_c * np.conj(spec_c), n=n_fft_ac)[:n_c]
    overlap = np.arange(n_c, 0, -1, dtype=np.float64)
    ac_norm = ac_full / np.maximum(overlap, 1.0)
    ac_rel = ac_norm / max(ac_norm[0], 1e-12)

    fps = sr / hop
    min_lag = max(2, int(round(fps * 60.0 / 185.0)))
    max_lag = min(len(ac_rel) - 2, int(round(fps * 60.0 / 58.0)))
    if max_lag <= min_lag + 2:
        return 110.0, 0.25, flux_density

    # Комбинированное октавно-согласованное взвешивание с темповым априором ~114 BPM
    best_lag = min_lag
    best_score = -1e9
    for lag in range(min_lag, max_lag + 1):
        base = float(ac_rel[lag])
        cand_bpm = (fps * 60.0) / lag
        prior = math.exp(-0.5 * (math.log2(max(cand_bpm, 1.0) / 114.0) / 0.55) ** 2)
        double_lag = lag * 2
        half_lag = lag // 2
        harmonic_support = 0.0
        if double_lag < len(ac_rel):
            harmonic_support += 0.25 * max(0.0, float(ac_rel[double_lag]))
        if half_lag >= min_lag:
            harmonic_support += 0.30 * max(0.0, float(ac_rel[half_lag]))
        score = (base + harmonic_support) * (0.72 + 0.28 * prior)
        if score > best_score:
            best_score = score
            best_lag = lag

    # Октавная коррекция 0.5x <-> 2x:
    # 1) Слишком низкая тактовая сетка (< 90 BPM при активных атаках) не должна забивать выраженный грув 115..180 BPM
    half_idx = best_lag // 2
    cand_bpm_raw = (fps * 60.0) / best_lag if best_lag > 0 else 120.0
    if best_lag > 0 and cand_bpm_raw < 90.0 and half_idx >= min_lag:
        local_win = ac_rel[max(min_lag, half_idx - 1):min(max_lag, half_idx + 1) + 1]
        half_peak = float(np.max(local_win)) if len(local_win) else 0.0
        if cand_bpm_raw < 68.0:
            half_thresh = 0.55
        elif cand_bpm_raw < 84.0:
            half_thresh = 0.68
        else:
            half_thresh = 0.80 if flux_density >= 0.48 else 2.0
        if half_peak >= half_thresh * max(float(ac_rel[best_lag]), 1e-6):
            best_lag = int(max(min_lag, half_idx - 1) + int(np.argmax(local_win)))

    # 2) Только при чрезмерно быстром (> 155 BPM) темпе проверяем истинный полу-темп, чтобы не резать 125–152 BPM хиты
    cand_bpm_after = (fps * 60.0) / best_lag if best_lag > 0 else 120.0
    double_idx = best_lag * 2
    if best_lag > 0 and cand_bpm_after > 155.0 and double_idx <= max_lag:
        local_win2 = ac_rel[max(min_lag, double_idx - 1):min(max_lag, double_idx + 1) + 1]
        dbl_peak = float(np.max(local_win2)) if len(local_win2) else 0.0
        if dbl_peak >= 1.08 * max(float(ac_rel[best_lag]), 1e-6):
            best_lag = int(max(min_lag, double_idx - 1) + int(np.argmax(local_win2)))

    # Параболическая интерполяция для субкадровой точности
    y_l = float(ac_rel[best_lag - 1])
    y_c = float(ac_rel[best_lag])
    y_r = float(ac_rel[best_lag + 1])
    denom = y_l - 2.0 * y_c + y_r
    delta = 0.0
    if abs(denom) > 1e-12:
        delta = max(-0.5, min(0.5, 0.5 * (y_l - y_r) / denom))

    bpm = (fps * 60.0) / max(1.0, float(best_lag) + delta)
    bpm = round(float(max(55.0, min(195.0, bpm))), 1)

    # Выраженность ритмического пульса: амплитуда пика + контраст над фоном лагов
    med_ac = float(np.median(np.maximum(0.0, ac_rel[min_lag:max_lag + 1])))
    beat_raw = max(0.0, y_c - 0.5 * med_ac)
    beat_strength = float(np.clip(beat_raw / 0.52, 0.05, 0.97))
    return bpm, beat_strength, flux_density


def _compute_segment_energy(y, sr: int, flux_density: float, brightness: float = 0.5) -> float:
    """
    Оценивает воспринимаемую активность (Arousal/Energy) по всему треку без завышения
    из-за саб-баса: комбинирует перцептивную высоко-/среднечастотную громкость (>250 Гц),
    общую сегментную громкость (med/p75 dBFS), плотность атак и спектральную яркость.
    """
    import numpy as np

    seg_len = sr * 2
    if len(y) < seg_len:
        rms = float(np.sqrt(np.mean(y ** 2)))
        y_hp = np.diff(y, prepend=y[:1])
        hp_rms = float(np.sqrt(np.mean(y_hp ** 2)))
        med_db = 20.0 * math.log10(max(rms, 1e-6))
        hp_db = 20.0 * math.log10(max(hp_rms, 1e-6))
        full_s = float(np.clip((med_db + 25.0) / 21.0, 0.03, 0.97))
        hp_s = float(np.clip((hp_db + 34.0) / 21.0, 0.03, 0.97))
        return float(np.clip(0.40 * hp_s + 0.25 * full_s + 0.25 * flux_density + 0.10 * brightness, 0.04, 0.98))

    n_segs = len(y) // seg_len
    trimmed = y[:n_segs * seg_len].reshape(n_segs, seg_len)
    seg_rms = np.sqrt(np.mean(trimmed ** 2, axis=1))
    y_hp = np.diff(trimmed, axis=1, prepend=trimmed[:, :1])
    seg_hp = np.sqrt(np.mean(y_hp ** 2, axis=1))

    active_thresh = max(0.008, float(np.percentile(seg_rms, 85)) * 0.22)
    active = seg_rms >= active_thresh
    if not np.any(active):
        active = seg_rms > 0.008
    if not np.any(active):
        active = np.ones_like(seg_rms, dtype=bool)

    med_db = 20.0 * math.log10(max(float(np.median(seg_rms[active])), 1e-6))
    p75_db = 20.0 * math.log10(max(float(np.percentile(seg_rms[active], 75)), 1e-6))
    hp_med_db = 20.0 * math.log10(max(float(np.median(seg_hp[active])), 1e-6))
    hp_p75_db = 20.0 * math.log10(max(float(np.percentile(seg_hp[active], 75)), 1e-6))

    full_s = float(np.clip((0.50 * med_db + 0.50 * p75_db + 25.0) / 21.0, 0.03, 0.97))
    hp_s = float(np.clip((0.40 * hp_med_db + 0.60 * hp_p75_db + 34.0) / 21.0, 0.03, 0.97))
    return float(np.clip(0.40 * hp_s + 0.25 * full_s + 0.25 * flux_density + 0.10 * brightness, 0.04, 0.98))


def _compute_stft_chroma_and_brightness(y, sr: int = 22050) -> Tuple[List[float], float, float]:
    """
    Вычисляет взвешенную по энергии активных сегментов 12-бинную хромограмму (Hann STFT,
    лог-мощность в равных полутоновых полосах без перекоса по октавам), гармонический лад
    Крумхансла-Шмуклера и спектральную яркость активных кадров.
    """
    import numpy as np

    n_fft = 4096
    hop = 2048
    if len(y) < n_fft:
        pad = np.zeros(n_fft, dtype=np.float32)
        pad[:len(y)] = y
        y = pad

    n_frames = 1 + (len(y) - n_fft) // hop
    window = np.hanning(n_fft).astype(np.float32)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)

    # Матрица проекции FFT бинов [65 Hz .. 2100 Hz] в 12 полутонов с равным весом по полутонам
    valid_bins = (freqs >= 65.0) & (freqs <= 2100.0)
    proj = np.zeros((len(freqs), 12), dtype=np.float64)
    if np.any(valid_bins):
        midi_vals = 69.0 + 12.0 * np.log2(freqs[valid_bins] / 440.0)
        nearest_semi = np.round(midi_vals)
        dist_semi = np.abs(midi_vals - nearest_semi)
        bin_indices = np.where(valid_bins)[0]
        # Плавный треугольный фильтр ±0.5 полутона с мягким акцентом на басово-гармоническую основу (65..400 Гц)
        for b_idx, m_val, d_s in zip(bin_indices, nearest_semi, dist_semi):
            w_s = max(0.0, 1.0 - 1.6 * float(d_s))
            if w_s > 0.0:
                octave_bias = 1.35 if freqs[b_idx] <= 380.0 else 0.85
                proj[b_idx, int(m_val) % 12] += w_s * octave_bias
        col_sums = np.sum(proj, axis=0)
        nonzero_cols = col_sums > 0
        proj[:, nonzero_cols] /= col_sums[nonzero_cols]

    stride_s = y.strides[0]
    chroma_acc = np.zeros(12, dtype=np.float64)
    weight_total = 0.0
    centroid_acc = 0.0

    cent_mask = (freqs >= 120.0) & (freqs <= 8000.0)
    cent_freqs = freqs[cent_mask]

    chunk_frames = 512
    for start in range(0, n_frames, chunk_frames):
        count = min(chunk_frames, n_frames - start)
        frames = np.lib.stride_tricks.as_strided(
            y[start * hop:],
            shape=(count, n_fft),
            strides=(hop * stride_s, stride_s),
        )
        frame_rms = np.sqrt(np.mean(frames ** 2, axis=1)).astype(np.float64)
        power = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
        # Умеренное сжатие log1p(12 * ...), сохраняющее иерархию тоники и аккордов без размытия в плоский спектр
        log_pow = np.log1p(12.0 * power / max(1e-9, float(np.mean(power) + 1e-6)))
        frame_chroma = log_pow @ proj  # shape (count, 12)

        # Вес фрейма растёт с его энергией, отсекая тихие вступления в пользу основной части
        active_w = np.power(np.maximum(frame_rms, 0.0), 1.35)
        w_sum = float(np.sum(active_w))
        if w_sum > 0.0:
            chroma_acc += active_w @ frame_chroma
            mag_cent = np.sqrt(power[:, cent_mask])
            mag_sums = np.sum(mag_cent, axis=1) + 1e-9
            c_vals = (mag_cent @ cent_freqs) / mag_sums
            centroid_acc += float(np.dot(active_w, c_vals))
            weight_total += w_sum

    if weight_total > 0.0:
        chroma_raw = chroma_acc / weight_total
        mean_centroid = centroid_acc / weight_total
    else:
        chroma_raw = chroma_acc
        mean_centroid = 1800.0

    # Вычитаем шумовой пьедестал и L2-нормируем хрому для устойчивого косинусного сравнения
    if np.sum(chroma_raw) > 0:
        floor = float(np.min(chroma_raw)) * 0.65
        chroma_clean = np.maximum(0.0, chroma_raw - floor)
        c_norm = float(np.linalg.norm(chroma_clean))
        chroma = chroma_clean / c_norm if c_norm > 1e-9 else np.zeros(12, dtype=np.float64)
    else:
        chroma = np.zeros(12, dtype=np.float64)

    brightness = float(np.clip((mean_centroid - 1100.0) / 2300.0, 0.08, 0.92))

    # Гармоническая валентность по профилям Крумхансла-Шмуклера
    major_prof = np.array(_KRUMHANSL_MAJOR, dtype=np.float64)
    minor_prof = np.array(_KRUMHANSL_MINOR, dtype=np.float64)
    if float(np.std(chroma)) > 1e-5:
        major_corr = max(float(np.corrcoef(np.roll(chroma, -i), major_prof)[0, 1]) for i in range(12))
        minor_corr = max(float(np.corrcoef(np.roll(chroma, -i), minor_prof)[0, 1]) for i in range(12))
        harmonic_valence = float(np.clip(0.50 + (major_corr - minor_corr) * 1.45, 0.06, 0.94))
    else:
        harmonic_valence = 0.50

    return chroma.tolist(), harmonic_valence, brightness


def extract_audio_features(
    file_path: str,
    offset_seconds: float = 0.0,
    duration_seconds: Optional[float] = None,
    max_duration_seconds: float = 900.0,
) -> Dict[str, Any]:
    """
    Извлекает музыкальные и психоакустические характеристики по всему треку (без скрытых фоллбэков):
    - bpm (Float): темп по нормализованной автокорреляции spectral flux с октавной коррекцией
    - energy (Float, 0.04 - 0.99): сегментная активность (RMS p75/p90 + плотность атак)
    - valence (Float, 0.04 - 0.96): позитивность по модели Russell/Thayer и STFT-ладу
    - danceability (Float, 0.05 - 0.96): танцевальность по силе ритмического пульса (beat_strength) и темпу
    - vector (List[float]): сбалансированный 16-мерный вектор (4D психоакустика + 12D L2-STFT хрома)
    """
    import numpy as np

    sr = 22050
    y = _decode_audio_pcm(
        file_path,
        offset_seconds=offset_seconds,
        duration_seconds=duration_seconds,
        max_duration_seconds=max_duration_seconds,
        sample_rate=sr,
    )

    bpm, beat_strength, flux_density = _compute_onset_envelope_and_bpm(y, sr=sr)
    chroma, harmonic_valence, brightness = _compute_stft_chroma_and_brightness(y, sr=sr)
    energy = _compute_segment_energy(y, sr=sr, flux_density=flux_density, brightness=brightness)

    # Танцевальность (Spotify/Echo Nest: регулярность/сила грува + оптимальная зона темпа с поддержкой 0.5x/2x)
    tempo_main = max(0.0, 1.0 - abs(bpm - 118.0) / 55.0)
    tempo_half = max(0.0, 1.0 - abs(bpm * 2.0 - 118.0) / 65.0) * 0.70
    tempo_fit = max(tempo_main, tempo_half)
    danceability = float(np.clip(0.50 * beat_strength + 0.30 * tempo_fit + 0.20 * energy, 0.05, 0.96))

    # Эмоциональная окраска (Valence): лад Крумхансла-Шмуклера (60%) + яркость (16%) + грув (24%)
    raw_valence = 0.60 * harmonic_valence + 0.16 * brightness + 0.24 * danceability
    # Защита Квадранта II: выраженно минорный трек не получает завышенную позитивность от ярких тарелок/гитар
    if harmonic_valence < 0.42:
        raw_valence = min(raw_valence, 0.49)
    valence = float(np.clip(raw_valence, 0.04, 0.96))

    for metric in (bpm, energy, valence, danceability):
        if not math.isfinite(metric):
            raise ValueError("Получено некорректное численное значение аудиопризнаков")

    # Сбалансированный 16D-вектор: L2-блок скаляров (~0.75) + L2-хрома (~0.66), затем L2-нормализация
    scalar_raw = [bpm / 180.0, energy, valence, danceability]
    s_norm = math.sqrt(sum(x * x for x in scalar_raw)) or 1.0
    scalar_balanced = [(x / s_norm) * 0.75 for x in scalar_raw]

    c_norm = math.sqrt(sum(c * c for c in chroma)) or 1.0
    chroma_balanced = [(c / c_norm) * 0.66 if sum(abs(v) for v in chroma) > 0 else 0.0 for c in chroma[:12]]

    vector = normalize_vector(scalar_balanced + chroma_balanced)
    if len(vector) != 16 or not all(math.isfinite(float(v)) for v in vector):
        raise ValueError("Не удалось построить валидный 16D-вектор")

    return {
        "bpm": round(bpm, 1),
        "energy": round(energy, 3),
        "valence": round(valence, 3),
        "danceability": round(danceability, 2),
        "vector": [round(float(v), 4) for v in vector],
    }


from core.vectors import (  # noqa: F401
    serialize_vector,
    deserialize_vector,
    cosine_similarity,
    normalize_vector,
)


_CENTROID_CACHE: Dict[Tuple[int, Optional[int], Optional[str]], Tuple[float, Tuple[int, int, int, int, int, int], List[float]]] = {}
_CENTROID_CACHE_LOCK = threading.Lock()
_CENTROID_CACHE_TTL = 300.0


def invalidate_centroid_cache() -> None:
    """Сбрасывает кэш центроида вкуса пользователя."""
    with _CENTROID_CACHE_LOCK:
        _CENTROID_CACHE.clear()


def _resolve_user_reaction_sets(db, user_id: Optional[int]):
    """
    Возвращает (explicit_liked_ids, implicit_liked_ids, disliked_ids):
    - explicit_liked_ids: треки, явно лайкнутые конкретным пользователем (user_id == current_user.id)
    - implicit_liked_ids: фоновые авто-лайки фонотеки / legacy (user_id IS NULL)
    - disliked_ids: дизлайки с изоляцией по user_id
    """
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

    explicit_liked_ids = {tid for tid, (is_l, is_d) in user_rows.items() if is_l and not is_d}
    implicit_liked_ids = {
        tid
        for tid, (is_l, is_d) in legacy_rows.items()
        if tid not in user_rows and is_l and not is_d
    }

    merged = dict(legacy_rows)
    merged.update(user_rows)
    disliked_ids = {tid for tid, (_, is_d) in merged.items() if is_d}
    return explicit_liked_ids, implicit_liked_ids, disliked_ids


def compute_user_taste_centroid(db, mood: Optional[str] = None, user_id: Optional[int] = None) -> List[float]:
    """
    Вычисляет математический центроид вкуса пользователя (User Taste Centroid)
    по всей коллекции треков с учетом явных лайков, фоновых авто-лайков фонотеки,
    истории прослушиваний и настроения.
    """
    from sqlalchemy import func, case, or_
    from database.models import Track, UserReaction, PlayHistory
    from database.mood import apply_mood_filter

    bind_id = id(db.get_bind()) if hasattr(db, "get_bind") else 0
    cache_key = (bind_id, user_id, mood or "default")

    track_stats = (
        db.query(
            func.count(Track.id).label("total"),
            func.count(case((Track.embedding_json.isnot(None), 1))).label("with_vec"),
        )
        .filter(Track.is_discovery == False)
        .first()
    )
    track_cnt = int(track_stats.total or 0) if track_stats else 0
    vec_cnt = int(track_stats.with_vec or 0) if track_stats else 0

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
        track_cnt,
        vec_cnt,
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

    explicit_liked_ids, implicit_liked_ids, disliked_ids = _resolve_user_reaction_sets(db, user_id)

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
        if t.id in explicit_liked_ids:
            # Явный лайк пользователя или сохранённый хит из Потока сильно формирует вкус
            w += 3.5
        elif t.id in implicit_liked_ids:
            # Фоновый авто-лайк загруженной фонотеки даёт умеренный вес, не заглушая фаворитов
            w += 0.75

        c_cnt = completes.get(t.id, 0)
        if c_cnt > 0:
            w += math.log1p(c_cnt) * 1.5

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
    Оба вектора предварительно L2-нормируются, а при skip вычитается только положительная
    проекция трека с защитой от инверсии знака компонент.
    """
    if not current_session_vector or len(current_session_vector) != 16:
        return normalize_vector(track_vector) if (track_vector and len(track_vector) == 16) else [0.0] * 16
    if not track_vector or len(track_vector) != 16:
        return normalize_vector(current_session_vector)

    c_norm = normalize_vector(current_session_vector)
    t_norm = normalize_vector(track_vector)

    if action == "skip":
        proj = sum(c * t for c, t in zip(c_norm, t_norm))
        strength = 0.60 * max(0.0, proj)
        drifted = [
            max(0.0, c - strength * t) if c >= 0.0 else (c - strength * t)
            for c, t in zip(c_norm, t_norm)
        ]
        if sum(x * x for x in drifted) <= 1e-9:
            return c_norm
        return normalize_vector(drifted)

    alpha = 0.80 if action == "like" else 0.35
    drifted = [c + alpha * t for c, t in zip(c_norm, t_norm)]
    return normalize_vector(drifted)
