from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from api.deps import get_current_user
from core.themes import (
    get_bundled_components,
    get_theme_manifest,
    list_themes,
    resolve_theme_id,
)
from database.models import User

router = APIRouter(tags=["Темы оформления"])

_NO_CACHE_HEADERS = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}


@router.get("/themes")
async def list_ui_themes(request: Request):
    """Возвращает каталог доступных тем оформления из папки themes/ и метаданные активной темы."""
    requested = request.query_params.get("theme") or request.cookies.get("sentinel_ui_theme")
    active_theme_id = resolve_theme_id(requested)
    return JSONResponse(
        content={
            "success": True,
            "active_theme": active_theme_id,
            "theme": get_theme_manifest(active_theme_id),
            "themes": list_themes(),
        },
        headers=_NO_CACHE_HEADERS,
    )


@router.get("/components/bundle")
async def get_components_bundle(
    request: Request,
    current_user: User = Depends(get_current_user),
):
    """Возвращает HTML-шаблоны компонентов с наложением переопределений активной темы."""
    del current_user
    requested = request.query_params.get("theme") or request.cookies.get("sentinel_ui_theme")
    nocache = bool(request.query_params.get("nocache"))
    active_theme, components = get_bundled_components(requested, nocache=nocache)
    return JSONResponse(
        content={
            "success": True,
            "theme": active_theme,
            "components": components,
        },
        headers=_NO_CACHE_HEADERS,
    )
