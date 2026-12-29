from typing import Optional, Dict, Any
from sqlalchemy import or_, and_, not_, func
from database.models import Track


def build_mood_conditions() -> Dict[str, Any]:
    """
    Единый источник истины SQL-фильтров настроений по двумерной модели Russell / Thayer
    (Valence x Arousal) и дескрипторам Tempo / Energy / Danceability / LUFS.
    Используется одновременно в фильтрах выдачи и в статистике LibraryAnalyzer.
    """
    lufs_safe = func.coalesce(Track.loudness_lufs, -9.0)
    energy_safe = func.coalesce(Track.energy, 0.5)
    dance_safe = func.coalesce(Track.danceability, 0.5)

    # Квадрант I / II (High Arousal): Бодрое — высокий перцептивный драйв (>= 0.70),
    # быстрый темп при подтверждённой активности или громкий мастер (>= -7.2 LUFS) с энергией.
    energy_cond = and_(
        Track.bpm.is_not(None),
        or_(
            and_(Track.bpm >= 118.0, func.coalesce(Track.energy, 0.0) >= 0.64),
            and_(Track.loudness_lufs >= -7.2, energy_safe >= 0.60),
            and_(Track.bpm >= 100.0, Track.danceability >= 0.75, func.coalesce(Track.energy, 0.0) >= 0.64),
            and_(Track.energy >= 0.72, or_(Track.bpm >= 105.0, Track.loudness_lufs >= -7.5)),
            Track.energy >= 0.86,
        ),
    )

    # Квадрант IV (Low Arousal / Calm): Спокойное — потолок темпа, невысокая перцептивная энергия,
    # без утечки энергичных или гипергромких композиций.
    chill_cond = and_(
        Track.bpm.is_not(None),
        Track.bpm <= 118.0,
        lufs_safe <= -7.5,
        energy_safe <= 0.62,
        not_(and_(Track.bpm >= 112.0, energy_safe >= 0.56)),
        or_(
            Track.energy <= 0.54,
            and_(Track.bpm <= 105.0, lufs_safe <= -10.0),
            and_(Track.bpm <= 96.0, dance_safe <= 0.76),
        ),
    )

    # Квадрант I (Positive Valence + Groove): Радостное — чёткий положительный лад/валентность,
    # исключающая попадание мрачного рока с border-line valence ~0.50.
    happy_cond = and_(
        Track.valence.is_not(None),
        Track.bpm.is_not(None),
        or_(
            and_(Track.valence >= 0.61, Track.bpm >= 80.0, energy_safe >= 0.22),
            and_(Track.danceability >= 0.76, Track.bpm >= 105.0, Track.valence >= 0.52, energy_safe >= 0.50),
        ),
    )

    # Квадрант III (Low/Moderate Arousal + Negative Valence): Грустное — низкая валентность,
    # с отсечкой громких агрессивных боевиков (> -7.2 LUFS / > 0.70 energy) и быстрых клубных треков.
    sad_cond = and_(
        Track.valence.is_not(None),
        Track.bpm.is_not(None),
        lufs_safe <= -7.2,
        or_(
            and_(
                Track.valence <= 0.43,
                energy_safe <= 0.70,
                or_(
                    and_(Track.bpm <= 120.0, not_(and_(Track.bpm >= 110.0, dance_safe >= 0.80))),
                    and_(Track.bpm <= 128.0, energy_safe <= 0.62, lufs_safe <= -9.0, dance_safe <= 0.85),
                ),
            ),
            and_(Track.valence <= 0.26, Track.bpm <= 100.0, energy_safe <= 0.76),
        ),
    )

    return {
        "energy": energy_cond,
        "chill": chill_cond,
        "happy": happy_cond,
        "sad": sad_cond,
    }


def apply_mood_filter(query, mood: Optional[str]):
    """
    Применяет многофакторный фильтр настроения по стандарту Russell / Thayer
    (BPM x Energy x Danceability x Valence x LUFS).
    """
    if not mood or mood in ("default", "all"):
        return query

    cond = build_mood_conditions().get(mood)
    if cond is not None:
        return query.filter(cond)
    return query
