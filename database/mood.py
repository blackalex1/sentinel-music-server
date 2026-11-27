from typing import Optional
from sqlalchemy import or_, and_, not_, func
from database.models import Track


def apply_mood_filter(query, mood: Optional[str]):
    """
    Применяет многофакторный фильтр настроения по психоакустической модели Рассела
    (BPM x Danceability x Valence x LUFS Loudness).
    """
    if not mood or mood in ("default", "all"):
        return query

    if mood == "energy":
        return query.filter(
            or_(
                Track.bpm >= 118.0,
                Track.loudness_lufs >= -7.2,
                and_(Track.bpm >= 100.0, Track.danceability >= 0.75)
            )
        )
    elif mood == "chill":
        return query.filter(
            and_(
                func.coalesce(Track.loudness_lufs, -9.0) <= -7.5,
                or_(
                    and_(Track.loudness_lufs <= -10.2, Track.bpm <= 115.0),
                    and_(Track.bpm <= 92.0, Track.danceability <= 0.60),
                    Track.energy <= 0.65
                )
            )
        )
    elif mood == "happy":
        return query.filter(
            or_(
                and_(Track.danceability >= 0.66, Track.bpm >= 100.0),
                and_(Track.valence >= 0.52, Track.bpm >= 80.0)
            )
        )
    elif mood == "sad":
        is_not_rave = not_(and_(Track.bpm >= 125.0, Track.danceability >= 0.70))
        sad_conditions = or_(
            and_(Track.valence <= 0.45, Track.bpm <= 118.0, func.coalesce(Track.loudness_lufs, -9.0) <= -7.0),
            and_(Track.bpm <= 95.0, Track.danceability <= 0.65, Track.valence <= 0.50)
        )
        return query.filter(is_not_rave, sad_conditions)

    return query
