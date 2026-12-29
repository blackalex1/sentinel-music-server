/**
 * Модуль навигации по разделам интерфейса и переключения экранов (через UI-фасад).
 */

import { updateState } from '../core/state.js';
import { ui } from '../../facade/index.js';

const pluginViews = new Map(); // viewId -> { containerId, onShow, onHide }

const CORE_VIEW_FACADE_KEYS = Object.freeze({
  main: 'mainView.root',
  stream: 'streamView.root',
  tracks: 'tracksView.root',
  playlists: 'playlistsView.root',
  duplicates: 'duplicatesView.root',
  settings: 'settingsView.root'
});

export function registerPluginNavigation(viewId, containerId, hooks = {}) {
  pluginViews.set(viewId, { containerId, ...hooks });
}

export function switchView(viewName, shouldReload = true) {
  updateState('currentView', viewName);

  // Обновляем активный пункт в боковом меню
  ui.all('app.navItems').forEach((item) => {
    item.classList.toggle('active', item.dataset.view === viewName);
  });

  // Скрываем все экраны ядра
  Object.values(CORE_VIEW_FACADE_KEYS).forEach((facadeKey) => {
    const el = ui.el(facadeKey);
    if (el) el.style.setProperty('display', 'none', 'important');
  });

  // Скрываем все зарегистрированные экраны плагинов
  pluginViews.forEach((info, vId) => {
    const el = document.getElementById(info.containerId);
    if (el) el.style.setProperty('display', 'none', 'important');
    if (info.onHide && vId !== viewName) {
      try { info.onHide(); } catch (err) { console.error(err); }
    }
  });

  const contentArea = ui.el('app.contentArea');
  if (contentArea) {
    contentArea.querySelectorAll('.plugin-view-page').forEach((el) => {
      el.style.setProperty('display', 'none', 'important');
    });
  }

  let targetEl = CORE_VIEW_FACADE_KEYS[viewName] ? ui.el(CORE_VIEW_FACADE_KEYS[viewName]) : null;
  let pluginHook = null;

  if (pluginViews.has(viewName)) {
    pluginHook = pluginViews.get(viewName);
    targetEl = document.getElementById(pluginHook.containerId);
  }

  if (targetEl) {
    if (contentArea && targetEl.parentNode !== contentArea) {
      contentArea.appendChild(targetEl);
    }
    const displayVal = (targetEl.id === 'viewStream' || targetEl.classList.contains('view-stream-container'))
      ? 'flex'
      : 'block';
    targetEl.style.setProperty('display', displayVal, 'important');
  }

  if (pluginHook && typeof pluginHook.onShow === 'function') {
    try { pluginHook.onShow(); } catch (err) { console.error(err); }
  }

  window.dispatchEvent(new CustomEvent('view:changed', { detail: { viewName, shouldReload } }));
  if (viewName === 'settings') {
    window.dispatchEvent(new CustomEvent('settings:opened'));
  }
}

export function setupNavigation() {
  ui.all('app.navItems').forEach((item) => {
    item.addEventListener('click', (e) => {
      e.preventDefault();
      const view = item.dataset.view;
      if (view) switchView(view);
    });
  });

  ui.on('app.brandLogo', 'click', () => switchView('main'));
  ui.on('player.lyricsBtn', 'click', () => {
    window.dispatchEvent(new CustomEvent('lyrics:toggle'));
  });
  ui.on('app.addPlaylistBtn', 'click', () => {
    window.dispatchEvent(new CustomEvent('modal:new-playlist'));
  });
}
