/**
 * Единый фасад управления темами оформления и загрузки HTML-компонентов (Sentinel Music).
 *
 * Работает одинаково в двух средах без привязки к сборщику:
 *  - Web (FastAPI): динамический каталог `/api/themes` + `/api/components/bundle`
 *  - Desktop (Tauri): локальный каталог `themes/catalog.json` + прямые файлы `themes/<id>/...`
 */

import { apiFetch } from '../api.js';
import { isTauri } from '../config.js';

export const THEME_STORAGE_KEY = 'sentinel_ui_theme';
export const THEME_META_STORAGE_KEY = 'sentinel_ui_theme_meta';
export const DEFAULT_THEME_ID = 'obsidian-glass';
const THEME_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

export const COMPONENT_PATHS = Object.freeze([
  'components/shell/layout.html',
  'components/shell/sidebar.html',
  'components/shell/header.html',
  'components/shell/playerBar.html',
  'components/shell/queueDrawer.html',
  'components/shell/lyricsOverlay.html',
  'components/shell/expandedPlayer.html',
  'components/views/main.html',
  'components/views/stream.html',
  'components/views/tracks.html',
  'components/views/playlists.html',
  'components/views/duplicates.html',
  'components/views/settings.html',
  'components/modals/authModal.html',
  'components/modals/playlistModal.html',
  'components/modals/addToPlaylistModal.html',
  'components/modals/trackVersionsModal.html',
  'components/modals/deleteTrackModal.html',
  'components/modals/uploadTracksModal.html',
  'components/modals/qrConnectModal.html',
  'components/modals/equalizerModal.html',
  'components/modals/devicesModal.html'
]);

export const LOGIN_COMPONENT_PATH = 'components/auth/login.html';

const FALLBACK_BUILTIN_META = Object.freeze({
  id: DEFAULT_THEME_ID,
  name: 'Obsidian Glass',
  badge: 'По умолчанию',
  description: 'Глубокий графитовый фон, сетка, стеклянные слои и индиго-акцент',
  isDark: true,
  swatches: ['#0c0d11', '#5e6ad2', '#38bdf8'],
  mode: 'builtin',
  replaceDefaultStyles: false,
  stylesheets: [],
  loginStylesheets: [],
  hasCustomIndex: false,
  hasCustomLogin: false,
  overriddenComponents: []
});

let themesCatalog = [FALLBACK_BUILTIN_META];
let currentPage = 'app';
let engineInitialized = false;

export function isValidThemeId(themeId) {
  return typeof themeId === 'string' && THEME_ID_RE.test(themeId.trim());
}

export function getThemesCatalog() {
  return themesCatalog.slice();
}

export function getThemeMeta(themeId) {
  return themesCatalog.find((t) => t.id === themeId) || themesCatalog[0] || FALLBACK_BUILTIN_META;
}

export function getActiveThemeId() {
  const fromDom = document.documentElement?.dataset?.theme;
  if (isValidThemeId(fromDom) && themesCatalog.some((t) => t.id === fromDom)) {
    return fromDom;
  }
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (isValidThemeId(saved) && themesCatalog.some((t) => t.id === saved)) {
      return saved;
    }
  } catch (_) {}
  return DEFAULT_THEME_ID;
}

function getRequestedQueryTheme() {
  try {
    if (!window.location || typeof window.location.search !== 'string') return null;
    const params = new URLSearchParams(window.location.search);
    const q = params.get('theme');
    return isValidThemeId(q) ? q.trim() : null;
  } catch (_) {
    return null;
  }
}

function persistThemeSelection(themeMeta) {
  const id = themeMeta?.id || DEFAULT_THEME_ID;
  try {
    localStorage.setItem(THEME_STORAGE_KEY, id);
    localStorage.setItem(THEME_META_STORAGE_KEY, JSON.stringify({
      id,
      isDark: Boolean(themeMeta?.isDark ?? true),
      replaceDefaultStyles: Boolean(themeMeta?.replaceDefaultStyles),
      stylesheets: Array.isArray(themeMeta?.stylesheets) ? themeMeta.stylesheets : [],
      loginStylesheets: Array.isArray(themeMeta?.loginStylesheets) ? themeMeta.loginStylesheets : []
    }));
  } catch (_) {}

  if (typeof document !== 'undefined') {
    document.cookie = `${THEME_STORAGE_KEY}=${encodeURIComponent(id)}; path=/; max-age=31536000; SameSite=Lax`;
  }
}

function normalizeStaticThemeManifest(raw, tid) {
  const sheets = Array.isArray(raw?.stylesheets) && raw.stylesheets.length
    ? raw.stylesheets
    : (tid !== DEFAULT_THEME_ID ? [`themes/${tid}/css/theme.css`] : []);
  const loginSheets = Array.isArray(raw?.loginStylesheets) ? raw.loginStylesheets : [];

  return {
    id: tid,
    name: String(raw?.name || tid),
    badge: String(raw?.badge || (tid === DEFAULT_THEME_ID ? 'По умолчанию' : 'Тема')),
    description: String(raw?.description || ''),
    isDark: raw?.isDark !== undefined ? Boolean(raw.isDark) : true,
    swatches: Array.isArray(raw?.swatches) && raw.swatches.length ? raw.swatches : FALLBACK_BUILTIN_META.swatches,
    mode: String(raw?.mode || (tid === DEFAULT_THEME_ID ? 'builtin' : 'overlay')),
    replaceDefaultStyles: Boolean(raw?.replaceDefaultStyles),
    stylesheets: sheets,
    loginStylesheets: loginSheets,
    hasCustomIndex: Boolean(raw?.hasCustomIndex),
    hasCustomLogin: Boolean(raw?.hasCustomLogin),
    overriddenComponents: Array.isArray(raw?.overriddenComponents) ? raw.overriddenComponents : []
  };
}

async function fetchStaticCatalog() {
  const res = await fetch(`themes/catalog.json?_t=${Date.now()}`, { cache: 'no-store' });
  if (!res.ok) {
    throw new Error(`Не удалось загрузить themes/catalog.json: ${res.status}`);
  }
  const catalog = await res.json();
  const ids = Array.isArray(catalog?.themes) ? catalog.themes.filter(isValidThemeId) : [DEFAULT_THEME_ID];
  if (!ids.includes(DEFAULT_THEME_ID)) ids.unshift(DEFAULT_THEME_ID);

  const manifests = await Promise.all(
    ids.map(async (tid) => {
      const mRes = await fetch(`themes/${encodeURIComponent(tid)}/theme.json?_t=${Date.now()}`, { cache: 'no-store' });
      if (!mRes.ok) return null;
      const json = await mRes.json();
      return normalizeStaticThemeManifest(json, tid);
    })
  );
  const valid = manifests.filter(Boolean);
  return valid.length > 0 ? valid : [FALLBACK_BUILTIN_META];
}

export async function refreshThemesCatalog() {
  const requested = getRequestedQueryTheme() || (() => {
    try {
      const s = localStorage.getItem(THEME_STORAGE_KEY);
      return isValidThemeId(s) ? s : null;
    } catch (_) {
      return null;
    }
  })();

  if (!isTauri && window.location?.protocol?.startsWith('http')) {
    const query = requested ? `?theme=${encodeURIComponent(requested)}` : '';
    const res = await fetch(`/api/themes${query}`, { cache: 'no-store' });
    if (res.ok) {
      const payload = await res.json();
      if (payload && Array.isArray(payload.themes) && payload.themes.length > 0) {
        themesCatalog = payload.themes;
        return themesCatalog;
      }
    }
  }

  themesCatalog = await fetchStaticCatalog();
  return themesCatalog;
}

async function syncThemeStylesheets(themeMeta, page = currentPage) {
  const head = document.head || document.querySelector('head');
  if (!head) return;

  const shouldDisableBase = Boolean(themeMeta?.replaceDefaultStyles) && themeMeta?.id !== DEFAULT_THEME_ID;
  const loadedBase = new Set();

  document.querySelectorAll('link[rel="stylesheet"][data-base-theme-stylesheet="true"]').forEach((linkEl) => {
    linkEl.disabled = shouldDisableBase;
    if (!shouldDisableBase) {
      const cleanHref = (linkEl.getAttribute('href') || '').split('?')[0];
      if (cleanHref) loadedBase.add(cleanHref);
    }
  });

  const targetSheets = page === 'login' && Array.isArray(themeMeta?.loginStylesheets) && themeMeta.loginStylesheets.length
    ? themeMeta.loginStylesheets
    : (Array.isArray(themeMeta?.stylesheets) ? themeMeta.stylesheets : []);

  const toLoad = targetSheets
    .map((h) => String(h || '').split('?')[0])
    .filter((h) => h && !loadedBase.has(h));

  // Проверяем, не подключены ли уже ровно те же стили из themeBoot.js
  const existingCustom = Array.from(document.querySelectorAll('link[data-theme-stylesheet="true"]'))
    .map((el) => (el.getAttribute('href') || '').split('?')[0]);

  if (existingCustom.length === toLoad.length && existingCustom.every((h, idx) => h === toLoad[idx])) {
    return;
  }

  document.querySelectorAll('link[data-theme-stylesheet="true"]').forEach((el) => el.remove());

  await Promise.all(
    toLoad.map((href) => new Promise((resolve) => {
      const link = document.createElement('link');
      link.rel = 'stylesheet';
      link.href = `${href}?_v=${Date.now()}`;
      link.setAttribute('data-theme-stylesheet', 'true');
      const done = () => resolve();
      link.addEventListener('load', done, { once: true });
      link.addEventListener('error', done, { once: true });
      setTimeout(done, 1500);
      head.appendChild(link);
    }))
  );
}

function themeRequiresDocumentReload(fromMeta, toMeta, page) {
  if (!fromMeta || !toMeta || fromMeta.id === toMeta.id) return false;
  if (page === 'login') {
    if (Boolean(fromMeta.hasCustomLogin) || Boolean(toMeta.hasCustomLogin)) return true;
    const fromAuth = Array.isArray(fromMeta.overriddenComponents) && fromMeta.overriddenComponents.includes(LOGIN_COMPONENT_PATH);
    const toAuth = Array.isArray(toMeta.overriddenComponents) && toMeta.overriddenComponents.includes(LOGIN_COMPONENT_PATH);
    return fromAuth !== toAuth;
  }

  if (Boolean(fromMeta.hasCustomIndex) || Boolean(toMeta.hasCustomIndex)) return true;
  const fromCount = Array.isArray(fromMeta.overriddenComponents) ? fromMeta.overriddenComponents.length : 0;
  const toCount = Array.isArray(toMeta.overriddenComponents) ? toMeta.overriddenComponents.length : 0;
  return fromCount > 0 || toCount > 0;
}

export async function applyTheme(themeId, { persist = true, page = currentPage, allowReload = true } = {}) {
  const prevMeta = getThemeMeta(document.documentElement?.dataset?.theme || DEFAULT_THEME_ID);
  const nextMeta = getThemeMeta(isValidThemeId(themeId) ? themeId.trim() : DEFAULT_THEME_ID);
  const root = document.documentElement;

  if (persist) {
    persistThemeSelection(nextMeta);
  }

  if (allowReload && themeRequiresDocumentReload(prevMeta, nextMeta, page)) {
    window.location.reload();
    return nextMeta.id;
  }

  root.dataset.theme = nextMeta.id;
  root.style.colorScheme = nextMeta.isDark ? 'dark' : 'light';
  window.sentinelActiveTheme = nextMeta;

  await syncThemeStylesheets(nextMeta, page);

  window.dispatchEvent(new CustomEvent('theme:changed', {
    detail: { themeId: nextMeta.id, theme: nextMeta }
  }));

  return nextMeta.id;
}

export async function loadComponentsBundle(themeId, { paths = COMPONENT_PATHS, forceStatic = false } = {}) {
  const activeId = themesCatalog.some((t) => t.id === themeId) ? themeId : DEFAULT_THEME_ID;
  const themeMeta = getThemeMeta(activeId);

  if (!forceStatic && !isTauri && window.location?.protocol?.startsWith('http')) {
    const res = await apiFetch(`/api/components/bundle?theme=${encodeURIComponent(activeId)}&_t=${Date.now()}`);
    if (res.ok) {
      const payload = await res.json();
      if (payload && payload.success && payload.components) {
        return payload.components;
      }
    }
    if (res.status === 401) {
      return null;
    }
  }

  const overridden = new Set(Array.isArray(themeMeta.overriddenComponents) ? themeMeta.overriddenComponents : []);
  const entries = await Promise.all(
    paths.map(async (relPath) => {
      const useCustom = activeId !== DEFAULT_THEME_ID && overridden.has(relPath);
      const url = useCustom
        ? `themes/${encodeURIComponent(activeId)}/${relPath}`
        : `themes/${encodeURIComponent(DEFAULT_THEME_ID)}/${relPath}`;

      const res = await fetch(`${url}?_t=${Date.now()}`);
      if (!res.ok) {
        throw new Error(`Не удалось загрузить компонент ${url}: ${res.status}`);
      }
      return [relPath, await res.text()];
    })
  );

  return Object.fromEntries(entries);
}

export async function initThemeEngine({ page = 'app' } = {}) {
  currentPage = page;
  await refreshThemesCatalog();

  const targetId = getRequestedQueryTheme() || getActiveThemeId();
  const resolvedId = await applyTheme(targetId, { persist: true, page, allowReload: false });

  if (!engineInitialized) {
    engineInitialized = true;
    window.addEventListener('storage', (e) => {
      if (e.key === THEME_STORAGE_KEY && e.newValue) {
        applyTheme(e.newValue, { persist: false, page: currentPage, allowReload: true });
      }
    });
  }

  return resolvedId;
}
