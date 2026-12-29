/**
 * Стандартизованные UI-примитивы и повторяемые макро-паттерны Sentinel Music.
 *
 * Позволяют темам оформлять типовые примитивы (кнопки, поля ввода, чипы настроения,
 * карточки тем, модальные окна и списки) единообразно, не меняя JS-логику.
 */

export const BUTTON_VARIANTS = Object.freeze({
  PRIMARY: 'primary',
  SECONDARY: 'secondary',
  DANGER: 'danger',
  ICON: 'icon',
  NAV: 'nav',
  TAB: 'tab',
  CHIP: 'chip',
  PLAYER: 'player'
});

export const BUTTON_SIZES = Object.freeze({
  SM: 'sm',
  MD: 'md',
  LG: 'lg',
  BLOCK: 'block'
});

export const FIELD_CONTROLS = Object.freeze({
  TEXT: 'text',
  PASSWORD: 'password',
  EMAIL: 'email',
  URL: 'url',
  SEARCH: 'search',
  SWITCH: 'switch',
  CHECKBOX: 'checkbox',
  RANGE: 'range',
  FILE: 'file'
});

export const STATE_TONES = Object.freeze({
  ACTIVE: 'active',
  INACTIVE: 'inactive',
  PLAYING: 'playing',
  PAUSED: 'paused',
  SUCCESS: 'success',
  WARNING: 'warning',
  DANGER: 'danger',
  NEUTRAL: 'neutral'
});

export const UI_PRIMITIVES = Object.freeze({
  buttonVariants: Object.values(BUTTON_VARIANTS),
  buttonSizes: Object.values(BUTTON_SIZES),
  fieldControls: Object.values(FIELD_CONTROLS),
  stateTones: Object.values(STATE_TONES)
});

export const UI_PATTERNS = Object.freeze({
  themeCard: {
    description: 'Карточка выбора темы в настройках или чип на странице входа',
    slots: ['name', 'id', 'pill', 'description', 'mode', 'swatches'],
    actions: ['select-theme']
  },
  pluginExtensionAnchors: {
    description: 'Структурные контейнеры, с которыми работают плагины через Sentinel SDK',
    anchors: [
      { key: 'app.contentArea', id: 'contentArea' },
      { key: 'app.navGroup', selector: '.nav-group' },
      { key: 'tracksView.root', id: 'viewTracks' },
      { key: 'tracksView.searchTabsBar', id: 'searchTabsBar' },
      { key: 'tracksView.searchCandidatesView', id: 'searchCandidatesView' },
      { key: 'tracksView.moodBar', id: 'tracksMoodBar' },
      { key: 'tracksView.tableContainer', id: 'tracksTableContainer' },
      { key: 'tracksView.scrollSentinel', id: 'tracksScrollSentinel' },
      { key: 'settingsView.pluginExtensions', id: 'settingsPluginExtensions' },
      { key: 'uploadModal.root', id: 'uploadTracksModal' },
      { key: 'uploadModal.dropZone', id: 'uploadDropZone' },
      { key: 'uploadModal.fileInput', id: 'uploadFileInput' },
      { key: 'uploadModal.pluginExtensions', id: 'uploadModalPluginExtensions' }
    ]
  },
  requiredCssTokens: [
    '--bg-main', '--bg-sidebar', '--bg-card', '--bg-well', '--bg-input',
    '--bg-subtle', '--bg-subtle-hover', '--bg-table-head',
    '--border-color', '--border-subtle', '--border-strong', '--border-highlight',
    '--text-primary', '--text-secondary', '--text-muted', '--text-dim', '--text-on-accent',
    '--primary', '--primary-hover', '--primary-glow', '--primary-gradient',
    '--accent-cyan', '--accent-green', '--accent-rose',
    '--badge-info-bg', '--badge-info-text', '--badge-info-border',
    '--badge-cyan-bg', '--badge-cyan-text', '--badge-cyan-border',
    '--badge-success-bg', '--badge-success-text', '--badge-success-border',
    '--radius-sm', '--radius-md', '--radius-lg', '--radius-pill',
    '--glass-highlight', '--shadow-card', '--transition-fast'
  ]
});
