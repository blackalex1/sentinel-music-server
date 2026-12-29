/**
 * Модуль сборки и монтирования разметки Sentinel Music из активной темы (`themes/<id>/components/`).
 */

import { getActiveThemeId, loadComponentsBundle } from '../core/themes.js';
import { hydrateIcons } from '../core/icons.js';
import { ui } from '../../facade/index.js';

const VIEW_COMPONENTS = Object.freeze([
  'components/views/main.html',
  'components/views/stream.html',
  'components/views/tracks.html',
  'components/views/playlists.html',
  'components/views/duplicates.html',
  'components/views/settings.html'
]);

const MODAL_COMPONENTS = Object.freeze([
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

function expandComponentPlaceholders(root, bundle) {
  let guard = 0;
  while (guard++ < 10) {
    const placeholders = Array.from(root.querySelectorAll('template[data-component]'));
    if (placeholders.length === 0) break;
    placeholders.forEach((tpl) => {
      const compPath = tpl.getAttribute('data-component');
      const html = compPath ? bundle[compPath] : '';
      if (html) {
        tpl.insertAdjacentHTML('afterend', html);
      }
      tpl.remove();
    });
  }
}

export async function mountLayout(target = ui.el('app.root') || document.getElementById('app')) {
  if (!target) {
    target = document.createElement('div');
    target.id = 'app';
    target.setAttribute('data-ui', 'app.root');
    target.setAttribute('data-ui-kind', 'container');
    document.body.prepend(target);
  }

  const bundle = await loadComponentsBundle(getActiveThemeId());
  if (!bundle) {
    return false;
  }

  const layoutHtml = bundle['components/shell/layout.html'];
  if (!layoutHtml) {
    throw new Error('Отсутствует корневой шаблон components/shell/layout.html');
  }

  target.innerHTML = layoutHtml;
  expandComponentPlaceholders(target, bundle);

  const contentArea = ui.el('app.contentArea', target);
  if (contentArea) {
    contentArea.innerHTML = VIEW_COMPONENTS.map((path) => bundle[path] || '').join('\n');
  }

  const modalsContainer = ui.el('app.modalsContainer', target);
  if (modalsContainer) {
    modalsContainer.innerHTML = MODAL_COMPONENTS.map((path) => bundle[path] || '').join('\n');
  }

  hydrateIcons(target);
  ui.applyContract(target);
  return true;
}
