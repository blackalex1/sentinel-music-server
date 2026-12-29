import json
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
THEMES_DIR = FRONTEND_DIR / "themes"
DEFAULT_THEME_ID = "obsidian-glass"
THEME_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
CUSTOM_THEME_MODES = {"overlay", "full"}

DEFAULT_THEME_META: Dict = {
    "id": DEFAULT_THEME_ID,
    "name": "Obsidian Glass",
    "badge": "По умолчанию",
    "description": "Глубокий графитовый фон, сетка, стеклянные слои и индиго-акцент",
    "isDark": True,
    "swatches": ["#0c0d11", "#5e6ad2", "#38bdf8"],
    "mode": "builtin",
    "replaceDefaultStyles": False,
    "stylesheets": [],
    "loginStylesheets": [],
    "hasCustomIndex": False,
    "hasCustomLogin": False,
    "overriddenComponents": [],
}

_THEME_BUNDLE_CACHE: Dict[str, Tuple[Tuple[Tuple[str, int], ...], Dict[str, str]]] = {}


def is_valid_theme_id(theme_id: Optional[str]) -> bool:
    return bool(theme_id and THEME_ID_RE.match(str(theme_id).strip()))


def _sanitize_text(value: object, fallback: str = "") -> str:
    if not isinstance(value, str):
        return fallback
    cleaned = _CONTROL_CHARS_RE.sub("", value).strip()
    return cleaned if cleaned else fallback


def _safe_theme_dir(theme_id: Optional[str]) -> Optional[Path]:
    if not is_valid_theme_id(theme_id) or str(theme_id).strip().startswith("_"):
        return None
    if not THEMES_DIR.is_dir():
        return None
    try:
        themes_root = THEMES_DIR.resolve()
        candidate = (THEMES_DIR / str(theme_id).strip()).resolve()
        if not candidate.is_relative_to(themes_root) or candidate == themes_root:
            return None
        if candidate.is_dir():
            return candidate
    except OSError:
        return None
    return None


def _sanitize_stylesheets(theme_dir: Path, theme_id: str, raw_list) -> List[str]:
    result: List[str] = []
    if not isinstance(raw_list, list):
        return result

    theme_root = theme_dir.resolve()
    prefix = f"themes/{theme_id}/"
    for rel in raw_list:
        if not isinstance(rel, str):
            continue
        norm_rel = rel.replace("\\", "/").lstrip("/")
        if norm_rel.startswith(prefix):
            norm_rel = norm_rel[len(prefix):]
        if not norm_rel.endswith(".css"):
            continue
        try:
            resolved = (theme_dir / norm_rel).resolve()
            if resolved.is_relative_to(theme_root) and resolved.is_file():
                result.append(f"themes/{theme_id}/{norm_rel}")
        except OSError:
            continue
    return result


def _sanitize_swatches(raw_swatches) -> List[str]:
    if not isinstance(raw_swatches, list):
        return list(DEFAULT_THEME_META["swatches"])
    cleaned = [
        _sanitize_text(item)
        for item in raw_swatches
        if isinstance(item, str) and re.match(r"^#[0-9A-Fa-f]{3,8}\Z|^rgba?\([^)]+\)\Z", item.strip())
    ]
    return cleaned[:4] if cleaned else list(DEFAULT_THEME_META["swatches"])


def _is_theme_pack_dir(theme_dir: Path) -> bool:
    return (
        (theme_dir / "theme.json").is_file()
        or (theme_dir / "index.html").is_file()
        or (theme_dir / "css").is_dir()
        or (theme_dir / "components").is_dir()
    )


def get_theme_manifest(theme_id: Optional[str]) -> Dict:
    theme_dir = _safe_theme_dir(theme_id)
    if not theme_dir:
        return dict(DEFAULT_THEME_META)

    tid = theme_dir.name
    manifest_data: Dict = {}
    manifest_file = theme_dir / "theme.json"
    if manifest_file.is_file():
        try:
            loaded = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest_data = loaded
        except (OSError, json.JSONDecodeError):
            manifest_data = {}

    stylesheets = _sanitize_stylesheets(theme_dir, tid, manifest_data.get("stylesheets"))
    if not stylesheets and (theme_dir / "css" / "theme.css").is_file():
        stylesheets = [f"themes/{tid}/css/theme.css"]

    login_stylesheets = _sanitize_stylesheets(theme_dir, tid, manifest_data.get("loginStylesheets"))

    overridden: List[str] = []
    if tid != DEFAULT_THEME_ID:
        comp_dir = theme_dir / "components"
        if comp_dir.is_dir():
            for full_path in sorted(comp_dir.rglob("*.html")):
                if full_path.is_file():
                    overridden.append(f"components/{full_path.relative_to(comp_dir).as_posix()}")

    default_mode = "builtin" if tid == DEFAULT_THEME_ID else ("full" if (theme_dir / "index.html").is_file() else "overlay")
    raw_mode = _sanitize_text(manifest_data.get("mode"), "").lower()
    mode = "builtin" if tid == DEFAULT_THEME_ID else (raw_mode if raw_mode in CUSTOM_THEME_MODES else default_mode)

    return {
        "id": tid,
        "name": _sanitize_text(manifest_data.get("name"), tid),
        "badge": _sanitize_text(manifest_data.get("badge"), "Тема" if tid != DEFAULT_THEME_ID else "По умолчанию"),
        "description": _sanitize_text(manifest_data.get("description"), ""),
        "isDark": bool(manifest_data.get("isDark", True)),
        "swatches": _sanitize_swatches(manifest_data.get("swatches")),
        "mode": mode,
        "replaceDefaultStyles": bool(manifest_data.get("replaceDefaultStyles", False)),
        "stylesheets": stylesheets,
        "loginStylesheets": login_stylesheets,
        "hasCustomIndex": (theme_dir / "index.html").is_file(),
        "hasCustomLogin": (theme_dir / "login.html").is_file(),
        "overriddenComponents": overridden,
    }


def list_themes() -> List[Dict]:
    base_dir = _safe_theme_dir(DEFAULT_THEME_ID)
    themes: List[Dict] = [get_theme_manifest(DEFAULT_THEME_ID) if base_dir else dict(DEFAULT_THEME_META)]
    if not THEMES_DIR.is_dir():
        return themes

    # Поддерживаем порядок из catalog.json, но автоматически добавляем новые папки с диска
    preferred_order: List[str] = []
    catalog_path = THEMES_DIR / "catalog.json"
    if catalog_path.is_file():
        try:
            catalog_data = json.loads(catalog_path.read_text(encoding="utf-8"))
            if isinstance(catalog_data, dict) and isinstance(catalog_data.get("themes"), list):
                preferred_order = [str(item) for item in catalog_data["themes"] if isinstance(item, str)]
        except (OSError, json.JSONDecodeError):
            preferred_order = []

    discovered = {}
    for entry in sorted(THEMES_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name == DEFAULT_THEME_ID or entry.name.startswith(("_", ".")):
            continue
        candidate = _safe_theme_dir(entry.name)
        if candidate and _is_theme_pack_dir(candidate):
            discovered[entry.name] = get_theme_manifest(entry.name)

    for tid in preferred_order:
        if tid in discovered:
            themes.append(discovered.pop(tid))
    for tid in sorted(discovered):
        themes.append(discovered[tid])
    return themes


def resolve_theme_id(requested_theme: Optional[str] = None) -> str:
    if requested_theme:
        req = str(requested_theme).strip()
        if req == DEFAULT_THEME_ID:
            return DEFAULT_THEME_ID
        if _safe_theme_dir(req):
            return req
    return DEFAULT_THEME_ID


def get_theme_entry_path(theme_id: Optional[str], page: str = "index.html") -> Optional[Path]:
    if page not in ("index.html", "login.html"):
        return None
    active = resolve_theme_id(theme_id)
    theme_dir = _safe_theme_dir(active)
    if not theme_dir:
        return None
    candidate = (theme_dir / page).resolve()
    if candidate.is_relative_to(theme_dir.resolve()) and candidate.is_file():
        return candidate
    return None


def _collect_html_files(base_dir: Path) -> List[Tuple[str, Path, int]]:
    items: List[Tuple[str, Path, int]] = []
    if not base_dir.is_dir():
        return items
    resolved_base = base_dir.resolve()
    for root, _, files in os.walk(base_dir):
        for file in files:
            if not file.endswith(".html"):
                continue
            full_path = (Path(root) / file).resolve()
            if not full_path.is_relative_to(resolved_base):
                continue
            rel = f"components/{full_path.relative_to(resolved_base).as_posix()}"
            try:
                mtime_ns = full_path.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0
            items.append((rel, full_path, mtime_ns))
    items.sort(key=lambda item: item[0])
    return items


def get_bundled_components(theme_id: Optional[str] = None, nocache: bool = False) -> Tuple[str, Dict[str, str]]:
    active_theme = resolve_theme_id(theme_id)
    base_comp_dir = THEMES_DIR / DEFAULT_THEME_ID / "components"
    base_files = _collect_html_files(base_comp_dir)

    overlay_files: List[Tuple[str, Path, int]] = []
    if active_theme != DEFAULT_THEME_ID:
        theme_dir = _safe_theme_dir(active_theme)
        if theme_dir:
            overlay_files = _collect_html_files(theme_dir / "components")

    signature = tuple(
        [(f"base:{rel}", mtime) for rel, _, mtime in base_files]
        + [(f"theme:{active_theme}:{rel}", mtime) for rel, _, mtime in overlay_files]
    )

    if not nocache and active_theme in _THEME_BUNDLE_CACHE:
        cached_sig, cached_components = _THEME_BUNDLE_CACHE[active_theme]
        if cached_sig == signature:
            return active_theme, cached_components

    components: Dict[str, str] = {}
    for rel, full_path, _ in base_files + overlay_files:
        try:
            components[rel] = full_path.read_text(encoding="utf-8")
        except OSError:
            pass

    _THEME_BUNDLE_CACHE[active_theme] = (signature, components)
    return active_theme, components
