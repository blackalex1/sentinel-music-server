from typing import List
from database.models import Track
from database.mood import apply_mood_filter  # noqa: F401 - re-export for backwards compatibility


def classify_track_moods(track: Track) -> List[str]:
    """Возвращает список подходящих категорий настроений для конкретного трека."""
    bpm = track.bpm if track.bpm is not None else 120.0
    val = track.valence if track.valence is not None else 0.5
    dance = track.danceability if track.danceability is not None else 0.5
    lufs = track.loudness_lufs if track.loudness_lufs is not None else -9.0
    energy = track.energy if track.energy is not None else 0.8

    moods = []

    # 1. Бодрое
    if bpm >= 118.0 or lufs >= -7.2 or (bpm >= 100.0 and dance >= 0.75):
        moods.append("energy")

    # 2. Радостное
    if (dance >= 0.66 and bpm >= 100.0) or (val >= 0.52 and bpm >= 80.0):
        moods.append("happy")

    # 3. Грустное
    is_rave = bpm >= 125.0 and dance >= 0.70
    if not is_rave:
        if (val <= 0.45 and bpm <= 118.0 and lufs <= -7.0) or (bpm <= 95.0 and dance <= 0.65 and val <= 0.50):
            moods.append("sad")

    # 4. Спокойное
    if lufs <= -7.5 and ((lufs <= -10.2 and bpm <= 115.0) or (bpm <= 92.0 and dance <= 0.60) or energy <= 0.65):
        moods.append("chill")

    return moods
