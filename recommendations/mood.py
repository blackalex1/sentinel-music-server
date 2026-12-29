from typing import List
from database.models import Track
from database.mood import apply_mood_filter, build_mood_conditions  # noqa: F401 - re-export


def classify_track_moods(track: Track) -> List[str]:
    """
    Возвращает список подходящих категорий настроений для трека
    в полном паритете с SQL-фильтром (database/mood.py).
    Неанализированные треки (bpm is None) не классифицируются ни в одну категорию.
    """
    bpm = track.bpm
    if bpm is None:
        return []

    lufs = track.loudness_lufs if track.loudness_lufs is not None else -9.0
    energy_safe = track.energy if track.energy is not None else 0.5
    energy_strict = track.energy if track.energy is not None else 0.0
    dance = track.danceability
    dance_safe = dance if dance is not None else 0.5
    val = track.valence

    moods: List[str] = []

    # 1. Бодрое (High Arousal)
    is_energy = (
        (bpm >= 118.0 and energy_strict >= 0.64)
        or (track.loudness_lufs is not None and track.loudness_lufs >= -7.2 and energy_safe >= 0.60)
        or (bpm >= 100.0 and dance is not None and dance >= 0.75 and energy_strict >= 0.64)
        or (track.energy is not None and track.energy >= 0.72 and (bpm >= 105.0 or (track.loudness_lufs is not None and track.loudness_lufs >= -7.5)))
        or (track.energy is not None and track.energy >= 0.86)
    )
    if is_energy:
        moods.append("energy")

    # 2. Радостное (Positive Valence + Groove)
    if val is not None:
        is_happy = (
            (val >= 0.61 and bpm >= 80.0 and energy_safe >= 0.22)
            or (dance is not None and dance >= 0.76 and bpm >= 105.0 and val >= 0.52 and energy_safe >= 0.50)
        )
        if is_happy:
            moods.append("happy")

    # 3. Грустное (Quadrant III: Low/Mod Arousal + Negative Valence)
    if val is not None and lufs <= -7.2:
        is_sad = (
            (
                val <= 0.43
                and energy_safe <= 0.70
                and (
                    (bpm <= 120.0 and not (bpm >= 110.0 and dance_safe >= 0.80))
                    or (bpm <= 128.0 and energy_safe <= 0.62 and lufs <= -9.0 and dance_safe <= 0.85)
                )
            )
            or (val <= 0.26 and bpm <= 100.0 and energy_safe <= 0.76)
        )
        if is_sad:
            moods.append("sad")

    # 4. Спокойное (Quadrant IV: Low Arousal / Calm)
    is_chill = (
        bpm <= 118.0
        and lufs <= -7.5
        and energy_safe <= 0.62
        and not (bpm >= 112.0 and energy_safe >= 0.56)
        and (
            (track.energy is not None and track.energy <= 0.54)
            or (bpm <= 105.0 and lufs <= -10.0)
            or (bpm <= 96.0 and dance_safe <= 0.76)
        )
    )
    if is_chill:
        moods.append("chill")

    return moods
