/**
 * Динамический загрузчик модульных UI-плагинов Sentinel Music.
 * Запрашивает активные плагины с сервера (/api/plugins)
 * и монтирует их скрипты и стили без хардкода в ядре.
 */
import { apiFetch } from './api.js';
import { getApiBase } from './config.js';
import { Sentinel } from './pluginConnector.js';

const loadedPlugins = new Map();

function resolvePluginAssetUrl(rawUrl) {
  if (!rawUrl || typeof rawUrl !== 'string') return '';
  if (rawUrl.startsWith('/plugins/')) {
    return `${getApiBase()}${rawUrl}`;
  }
  return '';
}

export async function loadFrontendPlugins() {
  try {
    const res = await apiFetch('/api/plugins');
    if (!res.ok) return;

    const plugins = await res.json();
    for (const p of plugins) {
      if (!p.enabled || !p.has_ui || !p.ui_entry) continue;

      // Пропускаем уже загруженные модули
      if (loadedPlugins.has(p.name)) continue;

      const entryUrl = resolvePluginAssetUrl(p.ui_entry);
      const stylesUrl = resolvePluginAssetUrl(p.ui_styles);
      if (!entryUrl) continue;

      // 1. Динамическое подключение стилей плагина (если есть)
      if (stylesUrl && !document.querySelector(`link[href="${stylesUrl}"]`)) {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = stylesUrl;
        document.head.appendChild(link);
      }

      // 2. Динамический импорт JS модуля плагина с передачей Sentinel SDK
      try {
        const module = await import(entryUrl);
        if (typeof module.init === 'function') {
          module.init(Sentinel);
        }
        loadedPlugins.set(p.name, module);
        console.log('[PluginLoader] UI плагин успешно активирован:', p.name, p.version);
      } catch (err) {
        console.error('[PluginLoader] Ошибка загрузки UI плагина:', p.name, err);
      }
    }
  } catch (err) {
    console.warn('[PluginLoader] Не удалось загрузить список плагинов:', err);
  }
}
