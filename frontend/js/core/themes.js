/**
 * Движок тем оформления Sentinel Music (синхронизирован с Sentinel Control Panel и Mobile).
 * Поддерживает мгновенное переключение тем без перезагрузки и сохранение выбора в localStorage.
 */

export const THEME_STORAGE_KEY = 'sentinel_ui_theme';
export const DEFAULT_THEME_ID = 'obsidian-glass';

export const SENTINEL_THEMES = [
  {
    id: 'obsidian-glass',
    name: 'Obsidian Glass',
    badge: 'По умолчанию',
    description: 'Графитовое стекло, сетка 24px, верхний блик и акценты Linear Indigo',
    isDark: true,
    swatches: ['#0c0d11', '#5e6ad2', '#38bdf8']
  },
  {
    id: 'cyberpunk-dark',
    name: 'Cosmic Cyberpunk',
    badge: 'Классика',
    description: 'Глубокий космос, двойные свечения и электрический неон Sentinel',
    isDark: true,
    swatches: ['#060812', '#8b5cf6', '#06b6d4']
  },
  {
    id: 'minimal-blueprint',
    name: 'Minimal Blueprint',
    badge: 'Сетка',
    description: 'Чёткая инженерная сетка, строгие контуры и акценты Sky Blue',
    isDark: true,
    swatches: ['#090d16', '#0ea5e9', '#38bdf8']
  },
  {
    id: 'light-clean',
    name: 'Light Clean',
    badge: 'Светлая',
    description: 'Светлый минимализм с высокой читаемостью и мягкими тенями',
    isDark: false,
    swatches: ['#f1f5f9', '#4f46e5', '#0891b2']
  }
];

const THEME_MAP = new Map(SENTINEL_THEMES.map((t) => [t.id, t]));

export function isValidThemeId(themeId) {
  return Boolean(themeId && THEME_MAP.has(String(themeId)));
}

export function getThemeMeta(themeId) {
  return THEME_MAP.get(themeId) || THEME_MAP.get(DEFAULT_THEME_ID);
}

export function getActiveThemeId() {
  const domTheme = document.documentElement?.dataset?.theme;
  if (isValidThemeId(domTheme)) {
    return domTheme;
  }
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY);
    if (isValidThemeId(stored)) {
      return stored;
    }
  } catch (_) {}
  return DEFAULT_THEME_ID;
}

export function applyTheme(themeId, { persist = true } = {}) {
  const resolved = isValidThemeId(themeId) ? String(themeId) : DEFAULT_THEME_ID;
  const meta = getThemeMeta(resolved);
  const root = document.documentElement;

  if (root) {
    root.dataset.theme = resolved;
    root.style.colorScheme = meta.isDark ? 'dark' : 'light';
  }

  if (persist) {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, resolved);
    } catch (_) {}
  }

  try {
    window.dispatchEvent(new CustomEvent('theme:changed', {
      detail: { themeId: resolved, theme: meta }
    }));
  } catch (_) {}

  return meta;
}

let _themeEngineInitialized = false;

export function initThemeEngine() {
  const active = applyTheme(getActiveThemeId(), { persist: false });

  if (!_themeEngineInitialized) {
    _themeEngineInitialized = true;
    window.addEventListener('storage', (e) => {
      if (e.key === THEME_STORAGE_KEY && isValidThemeId(e.newValue)) {
        applyTheme(e.newValue, { persist: false });
      }
    });
  }

  return active;
}
