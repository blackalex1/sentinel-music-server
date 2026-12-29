from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database.db import get_db
from database.models import User, apply_user_reactions_to_tracks
from database.search_index import search_tracks
from api.deps import get_current_user

router = APIRouter(tags=["Поиск треков"])


@router.get("/tracks/search")
def search_tracks_endpoint(
    q: str = Query(..., min_length=1, max_length=100, description="Поисковый запрос"),
    mood: str | None = Query(None, description="Фильтр по настроению: energy, chill, happy, sad"),
    sort: str | None = Query(None, description="Сортировка: relevance, recent, oldest, title, artist"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Быстрый полнотекстовый поиск по названию, артисту, альбому и текстам песен.
    Включает поддержку русской морфологии (е/ё, окончания, опечатки) и транслитерации.
    """
    effective_sort = None if (not sort or sort == "relevance") else sort
    tracks = search_tracks(db, q, limit=limit, offset=offset, mood=mood, sort=effective_sort)
    return apply_user_reactions_to_tracks(db, tracks, current_user.id)
