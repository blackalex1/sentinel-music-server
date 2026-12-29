"""Единая каноническая оценка качества аудиоверсий трека."""

from typing import Optional

LOSSLESS_FORMATS = frozenset({"flac", "wav", "alac", "aiff"})


def compute_track_quality_score(
    audio_format: Optional[str],
    bitrate: Optional[int],
    file_size: Optional[int],
    duration: Optional[float] = None,
) -> int:
    """
    Возвращает детерминированный численный индекс качества файла трека.
    Полноразмерный трек (>= 45с) строго выше короткого превью (< 45с),
    lossless (FLAC/WAV/ALAC/AIFF) строго выше lossy, далее учитывается
    битрейт и размер в КБ (вместо сырых байт, неспособных перевесить кодек).
    """
    fmt = (audio_format or "").strip().lower()
    is_lossless = 10_000_000 if fmt in LOSSLESS_FORMATS else 0

    dur_val = float(duration) if duration is not None else 0.0
    clip_penalty = -20_000_000 if 0.0 < dur_val < 45.0 else 0

    safe_bitrate = max(0, min(int(bitrate or 0), 1500))
    bitrate_score = safe_bitrate * 1000

    size_kb = max(0, min(int(file_size or 0) // 1024, 500_000))
    return clip_penalty + is_lossless + bitrate_score + size_kb
