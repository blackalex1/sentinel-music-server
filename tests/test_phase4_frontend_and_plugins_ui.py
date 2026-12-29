import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest


SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SERVER_ROOT = Path(SERVER_DIR)
REPO_ROOT = os.path.abspath(os.path.join(SERVER_DIR, ".."))
SERVER_FE = os.path.join(SERVER_DIR, "frontend")
DESKTOP_FE = os.path.join(REPO_ROOT, "desktop", "frontend")
PLUGINS_DIR = os.path.join(SERVER_DIR, "plugins")


def _walk_files(root: str):
    out = {}
    for dp, _, fns in os.walk(root):
        for fn in fns:
            p = os.path.join(dp, fn)
            rel = os.path.relpath(p, root).replace("\\", "/")
            out[rel] = p
    return out


def test_desktop_and_server_frontend_byte_parity():
    if not os.path.isdir(DESKTOP_FE):
        pytest.skip("desktop/frontend отсутствует в текущем окружении")
    s_files = _walk_files(SERVER_FE)
    d_files = _walk_files(DESKTOP_FE)
    assert set(s_files.keys()) == set(d_files.keys())

    mismatches = []
    for rel in sorted(s_files):
        with open(s_files[rel], "rb") as fs, open(d_files[rel], "rb") as fd:
            if hashlib.sha1(fs.read()).hexdigest() != hashlib.sha1(fd.read()).hexdigest():
                mismatches.append(rel)
    assert mismatches == []


def test_plugin_ui_has_no_absolute_js_imports_and_aligns_search_threshold():
    plugin_js_files = []
    for root_dir in (os.path.join(PLUGINS_DIR, "batch_import", "ui"), os.path.join(PLUGINS_DIR, "hybrid_search", "ui")):
        if os.path.isdir(root_dir):
            for dp, _, fns in os.walk(root_dir):
                for fn in fns:
                    if fn.endswith(".js"):
                        plugin_js_files.append(os.path.join(dp, fn))

    if not plugin_js_files:
        pytest.skip("Приватные UI-плагины (batch_import/hybrid_search) отсутствуют в текущем окружении")

    assert len(plugin_js_files) >= 3
    for path in plugin_js_files:
        with open(path, "r", encoding="utf-8") as f:
            src = f.read()
        assert not re.search(r"""from\s+['"]/js/""", src), f"Found /js/ import in {path}"

    hs_index = os.path.join(PLUGINS_DIR, "hybrid_search", "ui", "index.js")
    if os.path.exists(hs_index):
        with open(hs_index, "r", encoding="utf-8") as f:
            txt = f.read()
        assert "cleanQuery.length < 2" in txt
        assert "cleanQuery.length < 3" not in txt


def test_frontend_no_fake_320_and_playlists_and_player_guards():
    checks = {
        os.path.join(SERVER_FE, "js", "candidatePreview.js"): ("bitrate: candidate.bitrate || 320",),
        os.path.join(SERVER_FE, "js", "ui", "expandedPlayer.js"): ("btnExpandedLoudnessNorm", ": 320"),
        os.path.join(SERVER_FE, "js", "ui", "duplicates.js"): ("bitrate || 320",),
        os.path.join(SERVER_FE, "js", "ui", "search.js"): (": 320",),
    }
    for path, forbidden in checks.items():
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        for pat in forbidden:
            assert pat not in content, f"Forbidden stale pattern {pat!r} in {path}"

    # Плейлисты: удаление должно целиться в #playlistTracksContainer и #playlistDetailTitle
    with open(os.path.join(SERVER_FE, "js", "ui", "trackList.js"), "r", encoding="utf-8") as f:
        tl = f.read()
    assert "playlistsView.tracksContainer" in tl
    assert "playlistsView.detailTitle" in tl
    playlists_html = (SERVER_ROOT / "frontend" / "themes" / "obsidian-glass" / "components" / "views" / "playlists.html").read_text(encoding="utf-8")
    assert "playlistTracksContainer" in playlists_html
    assert "playlistDetailTitle" in playlists_html

    # Player: MediaSession разделена и playTrack имеет request-ID гард
    with open(os.path.join(SERVER_FE, "js", "player.js"), "r", encoding="utf-8") as f:
        pl = f.read()
    assert "setActionHandler('play', resumeTrack)" in pl
    assert "setActionHandler('pause', pauseTrack)" in pl
    assert "activePlayRequestId" in pl


def test_node_syntax_and_plugin_sdk_runtime_behavior():
    if not shutil.which("node"):
        pytest.skip("Node.js не установлен")

    js_files = []
    for base in (os.path.join(SERVER_FE, "js"), os.path.join(PLUGINS_DIR, "batch_import", "ui"), os.path.join(PLUGINS_DIR, "hybrid_search", "ui")):
        if os.path.isdir(base):
            for dp, _, fns in os.walk(base):
                for fn in fns:
                    if fn.endswith(".js"):
                        js_files.append(os.path.join(dp, fn))

    for jf in js_files:
        res = subprocess.run(["node", "--check", jf], capture_output=True, text=True)
        assert res.returncode == 0, f"node --check failed for {jf}: {res.stderr}"

    hs_path = Path(PLUGINS_DIR) / "hybrid_search" / "ui" / "index.js"
    bi_path = Path(PLUGINS_DIR) / "batch_import" / "ui" / "index.js"
    if not (hs_path.is_file() and bi_path.is_file()):
        pytest.skip("Приватные UI-плагины (hybrid_search/batch_import) отсутствуют в текущем окружении")

    # Функциональная проверка загрузки UI-плагинов через мок Sentinel SDK в Node.js
    hs_url = hs_path.resolve().as_uri()
    bi_url = bi_path.resolve().as_uri()
    script = f"""
import assert from 'node:assert/strict';

const events = new Map();
const elements = new Map();
function makeEl(id = '') {{
  return {{
    id,
    style: {{ setProperty() {{}} }},
    dataset: {{}},
    classList: {{ toggle() {{}}, add() {{}}, remove() {{}} }},
    innerHTML: '',
    textContent: '',
    value: '',
    accept: '.mp3',
    children: [],
    addEventListener() {{}},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
    appendChild() {{}},
    insertBefore() {{}},
    closest() {{ return null; }},
  }};
}}

globalThis.document = {{
  hidden: false,
  getElementById(id) {{
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  }},
  createElement(tag) {{ return makeEl(tag); }},
  querySelector() {{ return makeEl('qs'); }},
  querySelectorAll() {{ return []; }},
  addEventListener() {{}},
}};

let searchCalls = [];
let registeredView = null;
const mockSDK = {{
  ui: {{
    icon: (n) => `<svg data-i="${{n}}"/>`,
    escapeHtml: (s) => String(s ?? '').replace(/</g, '&lt;').replace(/>/g, '&gt;'),
    showToast: () => {{}},
    showAlert: async () => {{}},
    showConfirm: async () => false,
    registerView: (cfg) => {{
      registeredView = cfg;
      const page = makeEl('view_' + cfg.id);
      cfg.render(page);
      return {{ setVisible() {{}}, setBadge() {{}}, setWarning() {{}}, onClose() {{}} }};
    }},
    registerExtensionPoint: () => {{}},
  }},
  navigation: {{ switchView() {{}}, getCurrentView() {{ return 'tracks'; }} }},
  api: {{
    fetch: async () => ({{ ok: true, json: async () => ({{ has_task: false }}) }}),
    searchCandidates: async (a, t, q) => {{ searchCalls.push(q); return {{ candidates: [] }}; }},
    downloadCandidate: async () => ({{ status: 'queued' }}),
  }},
  auth: {{ isAdmin: () => false, getUser: () => ({{ username: 'user', is_admin: false }}) }},
  utils: {{ formatTime: (s) => `${{s}}`, parseCandidateDuration: (d) => Number(d) || 0 }},
  player: {{
    stopPreview: () => {{}},
    playCandidate: () => {{}},
    isCandidatePlaying: () => false,
    isCandidatePreviewSupported: () => true,
  }},
}};

globalThis.window = {{
  Sentinel: mockSDK,
  addEventListener(name, fn) {{
    if (!events.has(name)) events.set(name, []);
    events.get(name).push(fn);
  }},
  dispatchEvent(ev) {{
    const list = events.get(ev.type) || [];
    for (const fn of list) fn(ev);
  }},
}};
globalThis.CustomEvent = class {{ constructor(type, init) {{ this.type = type; this.detail = init?.detail; }} }};

const hsMod = await import({hs_url!r});
hsMod.init(mockSDK);
assert.equal(globalThis.window.__sentinelHybridSearchPluginActive, true);

// 2-символьный запрос должен запускать поиск (не < 3!)
await globalThis.window.dispatchEvent(new CustomEvent('search:performed', {{ detail: {{ query: 'ab', localResults: [] }} }}));
await new Promise(r => setTimeout(r, 15));
assert.deepEqual(searchCalls, ['ab']);

// batch_import инициализируется без /js/ импортов и учитывает non-admin RBAC
const biMod = await import({bi_url!r});
biMod.init(mockSDK);
assert.ok(registeredView && registeredView.id === 'batchImport');
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Node plugin runtime check failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def _build_temp_themes_tree(tmp_path):
    """Копирует реальные темы во временную директорию и добавляет тестовую кастомную тему с overlay/custom HTML."""
    themes_dir = tmp_path / "themes"
    shutil.copytree(SERVER_ROOT / "frontend" / "themes", themes_dir)

    custom_dir = themes_dir / "custom-neon-test"
    (custom_dir / "css").mkdir(parents=True, exist_ok=True)
    (custom_dir / "components" / "views").mkdir(parents=True, exist_ok=True)

    (custom_dir / "css" / "custom.css").write_text(":root { --primary: #ff00ff; }\n", encoding="utf-8")
    (custom_dir / "css" / "login.css").write_text("body { background: #111; }\n", encoding="utf-8")
    (custom_dir / "theme.json").write_text(json.dumps({
        "id": "custom-neon-test",
        "name": "Custom Neon Test",
        "badge": "Тест",
        "description": "Пользовательская тема для автотеста",
        "isDark": True,
        "swatches": ["#111111", "#ff00ff"],
        "stylesheets": ["css/custom.css", "../../etc/evil.css", "css/missing.css"],
        "loginStylesheets": ["css/login.css", "../escape.css"],
    }, ensure_ascii=False), encoding="utf-8")
    (custom_dir / "index.html").write_text("<html><body>CUSTOM_INDEX_MARKER</body></html>", encoding="utf-8")
    (custom_dir / "login.html").write_text("<html><body>CUSTOM_LOGIN_MARKER</body></html>", encoding="utf-8")
    (custom_dir / "components" / "views" / "tracks.html").write_text(
        '<div class="view-section" id="viewTracks" data-ui="tracksView.root">CUSTOM_TRACKS_OVERRIDE</div>',
        encoding="utf-8"
    )
    return themes_dir


def test_theme_pack_discovery_validation_and_overlay_bundles(tmp_path, monkeypatch):
    """Проверяет автообнаружение тем, защиту от path traversal, санитизацию CSS и сборку HTML-оверлеев."""
    import core.themes as core_themes

    themes = core_themes.list_themes()
    theme_ids = [item["id"] for item in themes]
    assert theme_ids[:4] == ["obsidian-glass", "cyberpunk-dark", "minimal-blueprint", "light-clean"]

    assert core_themes.resolve_theme_id("../etc/passwd") == "obsidian-glass"
    assert core_themes.resolve_theme_id("_private") == "obsidian-glass"
    assert core_themes.resolve_theme_id("nonexistent-theme") == "obsidian-glass"
    assert core_themes.get_theme_manifest("../bad")["id"] == "obsidian-glass"

    temp_themes = _build_temp_themes_tree(tmp_path)
    monkeypatch.setattr(core_themes, "THEMES_DIR", temp_themes)
    monkeypatch.setattr(core_themes, "_THEME_BUNDLE_CACHE", {})

    discovered_ids = [item["id"] for item in core_themes.list_themes()]
    assert "custom-neon-test" in discovered_ids

    manifest = core_themes.get_theme_manifest("custom-neon-test")
    assert manifest["mode"] == "full"
    assert manifest["hasCustomIndex"] is True
    assert manifest["hasCustomLogin"] is True
    assert manifest["stylesheets"] == ["themes/custom-neon-test/css/custom.css"]
    assert manifest["loginStylesheets"] == ["themes/custom-neon-test/css/login.css"]
    assert manifest["overriddenComponents"] == ["components/views/tracks.html"]

    resolved_id, bundle = core_themes.get_bundled_components("custom-neon-test")
    assert resolved_id == "custom-neon-test"
    assert "CUSTOM_TRACKS_OVERRIDE" in bundle["components/views/tracks.html"]
    assert "components/shell/layout.html" in bundle

    override_file = temp_themes / "custom-neon-test" / "components" / "views" / "tracks.html"
    override_file.write_text(
        '<div class="view-section" id="viewTracks" data-ui="tracksView.root">UPDATED_TRACKS_OVERRIDE_V2</div>',
        encoding="utf-8"
    )
    os.utime(override_file, ns=(override_file.stat().st_atime_ns, override_file.stat().st_mtime_ns + 2_000_000))
    _, updated_bundle = core_themes.get_bundled_components("custom-neon-test")
    assert "UPDATED_TRACKS_OVERRIDE_V2" in updated_bundle["components/views/tracks.html"]

    assert core_themes.get_theme_entry_path("custom-neon-test", "index.html") == (temp_themes / "custom-neon-test" / "index.html").resolve()
    assert core_themes.get_theme_entry_path("custom-neon-test", "evil.py") is None


def test_theme_api_and_themed_entry_routes(client, auth_headers, tmp_path, monkeypatch):
    """Проверяет эндпоинты /api/themes, /api/components/bundle и выдачу index.html/login.html по активной теме."""
    import core.themes as core_themes

    temp_themes = _build_temp_themes_tree(tmp_path)
    monkeypatch.setattr(core_themes, "THEMES_DIR", temp_themes)
    monkeypatch.setattr(core_themes, "_THEME_BUNDLE_CACHE", {})

    res_list = client.get("/api/themes?theme=custom-neon-test")
    assert res_list.status_code == 200
    payload = res_list.json()
    assert payload["success"] is True
    assert payload["active_theme"] == "custom-neon-test"
    assert payload["theme"]["id"] == "custom-neon-test"
    assert "no-store" in res_list.headers.get("cache-control", "")

    unauth_bundle = client.get("/api/components/bundle?theme=custom-neon-test")
    assert unauth_bundle.status_code == 401

    auth_bundle = client.get("/api/components/bundle?theme=custom-neon-test", headers=auth_headers)
    assert auth_bundle.status_code == 200
    bundle_data = auth_bundle.json()
    assert bundle_data["success"] is True
    assert bundle_data["theme"] == "custom-neon-test"
    assert "CUSTOM_TRACKS_OVERRIDE" in bundle_data["components"]["components/views/tracks.html"]

    res_default_idx = client.get("/")
    assert res_default_idx.status_code == 200
    assert 'id="app"' in res_default_idx.text

    res_custom_idx = client.get("/?theme=custom-neon-test")
    assert res_custom_idx.status_code == 200
    assert "CUSTOM_INDEX_MARKER" in res_custom_idx.text

    res_custom_login = client.get("/login.html", cookies={"sentinel_ui_theme": "custom-neon-test"})
    assert res_custom_login.status_code == 200
    assert "CUSTOM_LOGIN_MARKER" in res_custom_login.text

    res_bad_theme = client.get("/index.html?theme=../bad")
    assert res_bad_theme.status_code == 200
    assert 'id="app"' in res_bad_theme.text


def test_facade_contracts_css_tokens_and_js_integrity():
    """Проверяет синтаксис facade/js, полное соответствие data-ui в HTML, CSS-токены и отсутствие регрессий."""
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js не установлен в тестовом окружении")

    js_targets = sorted(
        list((SERVER_ROOT / "frontend" / "facade").rglob("*.js"))
        + list((SERVER_ROOT / "frontend" / "facade").rglob("*.mjs"))
        + list((SERVER_ROOT / "frontend" / "js").rglob("*.js"))
        + list((SERVER_ROOT / "frontend" / "js").rglob("*.mjs"))
    )
    assert js_targets, "Ожидались JS-модули во frontend/facade и frontend/js"
    for fpath in js_targets:
        syntax_res = subprocess.run([node_exe, "--check", str(fpath)], capture_output=True, text=True, timeout=15)
        assert syntax_res.returncode == 0, f"Syntax error in {fpath}: {syntax_res.stderr}"

    remote_js = (SERVER_ROOT / "frontend" / "js" / "services" / "remote.js").read_text(encoding="utf-8")
    assert "facade/index.js" in remote_js
    for stale_id in ("btnShuffle", "btnRepeat", "btnPlayerConnect", "playerDevicePill"):
        assert f"getElementById('{stale_id}')" not in remote_js

    audit_script = f"""
import fs from 'node:fs';
import path from 'node:path';
import {{ pathToFileURL }} from 'node:url';

const frontendDir = {json.dumps(str(SERVER_ROOT / "frontend"))};
const {{ UI_FIELDS, UI_PATTERNS, UI_ELEMENT_KINDS }} = await import(
  pathToFileURL(path.join(frontendDir, 'facade', 'index.js')).href
);

function walkFiles(dir, ext) {{
  const out = [];
  for (const ent of fs.readdirSync(dir, {{ withFileTypes: true }})) {{
    const p = path.join(dir, ent.name);
    if (ent.isDirectory()) out.push(...walkFiles(p, ext));
    else if (ent.name.endsWith(ext)) out.push(p);
  }}
  return out;
}}

const compDir = path.join(frontendDir, 'themes', 'obsidian-glass', 'components');
const htmlFiles = walkFiles(compDir, '.html');
const authHtml = fs.readFileSync(path.join(frontendDir, 'login.html'), 'utf8') + '\\n'
  + fs.readFileSync(path.join(compDir, 'auth', 'login.html'), 'utf8');
const mainHtml = fs.readFileSync(path.join(frontendDir, 'index.html'), 'utf8') + '\\n'
  + htmlFiles.filter(f => !f.endsWith('login.html')).map(f => fs.readFileSync(f, 'utf8')).join('\\n');

const extractDataUi = (html) => new Set([...html.matchAll(/data-ui="([^"]+)"/g)].map(m => m[1]));
const authSet = extractDataUi(authHtml);
const mainSet = extractDataUi(mainHtml);

const missingHtml = [];
for (const [key, spec] of UI_FIELDS.entries()) {{
  if (spec.dynamic || spec.optional) continue;
  if (spec.kind === UI_ELEMENT_KINDS.COLLECTION && spec.selector) {{
    const targetHtml = spec.section === 'auth' ? authHtml : mainHtml;
    const cls = spec.selector.match(/^\\.([a-zA-Z0-9_-]+)/);
    if (cls && targetHtml.includes(cls[1])) continue;
  }}
  const targetSet = spec.section === 'auth' ? authSet : mainSet;
  if (!targetSet.has(key)) missingHtml.push(key);
}}
if (missingHtml.length > 0) {{
  console.error('Missing data-ui attributes in HTML:', missingHtml);
  process.exit(1);
}}

for (const anchor of UI_PATTERNS.pluginExtensionAnchors.anchors) {{
  if (!mainSet.has(anchor.key)) {{
    console.error('Missing plugin anchor data-ui:', anchor);
    process.exit(2);
  }}
  if (anchor.id && !mainHtml.includes(`id="${{anchor.id}}"`)) {{
    console.error('Missing plugin anchor DOM id:', anchor);
    process.exit(3);
  }}
}}

const varsCss = fs.readFileSync(path.join(frontendDir, 'themes', 'obsidian-glass', 'css', 'variables.css'), 'utf8');
const missingTokens = UI_PATTERNS.requiredCssTokens.filter(t => !varsCss.includes(t));
if (missingTokens.length > 0) {{
  console.error('Missing required CSS tokens:', missingTokens);
  process.exit(4);
}}

const jsFiles = walkFiles(path.join(frontendDir, 'js'), '.js');
const callRe = /\\bui\\.(?:el|all|exists|getValue|setValue|setText|setHtml|toggleClass|setDisabled|on|delegate|renderList|fillTemplate|requireMeta|getMeta)\\(\\s*['"]([^'"]+)['"]/g;
const bindRe = /\\bui\\.bindActions\\(\\s*\\{{([^}}]+)\\}}/gs;
const unknownKeys = [];
for (const jf of jsFiles) {{
  const code = fs.readFileSync(jf, 'utf8');
  for (const m of code.matchAll(callRe)) {{
    if (!UI_FIELDS.has(m[1])) unknownKeys.push({{ file: path.basename(jf), key: m[1] }});
  }}
  for (const bm of code.matchAll(bindRe)) {{
    for (const km of bm[1].matchAll(/['"]([a-zA-Z0-9_.]+)['"]\\s*:/g)) {{
      if (!UI_FIELDS.has(km[1])) unknownKeys.push({{ file: path.basename(jf), key: km[1] }});
    }}
  }}
}}
if (unknownKeys.length > 0) {{
  console.error('Unknown UI facade keys in JS controllers:', unknownKeys);
  process.exit(5);
}}
console.log(`FACADE_AUDIT_OK:${{UI_FIELDS.size}}:${{htmlFiles.length}}`);
"""
    res = subprocess.run([node_exe, "--input-type=module", "-"], input=audit_script, capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"Facade contract audit failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "FACADE_AUDIT_OK:" in res.stdout
