/**
 * Модуль управления и отображения плейлистов (Сетка, сайдбар, просмотр треков плейлиста).
 */

import { state, updateState } from '../core/state.js';
import { fetchPlaylists, fetchPlaylistDetails, renamePlaylist } from '../api.js';
import { playTrack } from '../player.js';
import { showToast, escapeHtml } from './toast.js';
import { showPrompt } from './dialogs/notifications.js';
import { disconnectTracksScrollObserver, setHasMoreLibraryTracks, renderTracksTable } from './trackList.js';
import { switchView } from './navigation.js';
import { icon } from '../core/icons.js';
import { ui } from '../../facade/index.js';

const RESERVED_PLAYLIST_TITLES = new Set(['поток', 'stream', 'discovery_buffer']);

function filterUserPlaylists(playlists) {
  return (playlists || []).filter(
    pl => pl && pl.title && !RESERVED_PLAYLIST_TITLES.has(pl.title.trim().toLowerCase())
  );
}

function updatePlaylistDetailHeader(details) {
  const titleEl = ui.el('playlistsView.detailTitle');
  const tracks = details && Array.isArray(details.tracks) ? details.tracks : [];
  if (titleEl && details) {
    titleEl.innerHTML = `<span style="display: inline-flex; align-items: center; gap: 8px;">${icon('folder', { size: 20 })} <span>${escapeHtml(details.title)}</span></span> <span style="font-size: 0.88rem; font-weight: 500; color: var(--text-secondary); margin-left: 10px;">${tracks.length} треков</span>`;
  }
  ui.setVisible('playlistsView.renameBtn', Boolean(details && Number(details.id) > 0), { display: 'inline-flex' });
}

export async function promptRenamePlaylist(pl) {
  if (!pl || Number(pl.id) <= 0) return;

  const newTitle = await showPrompt({
    title: 'Переименовать плейлист',
    subtitle: 'Новое название синхронизируется со всеми устройствами',
    placeholder: 'Название плейлиста',
    defaultValue: pl.title || '',
    confirmText: 'Сохранить',
    cancelText: 'Отмена',
    icon: 'edit'
  });

  if (newTitle === null) return;
  const clean = String(newTitle).trim();
  if (!clean) {
    showToast('Название плейлиста не может быть пустым', 'alert');
    return;
  }
  if (clean.length > 200) {
    showToast('Название плейлиста слишком длинное (максимум 200 символов)', 'alert');
    return;
  }
  if (RESERVED_PLAYLIST_TITLES.has(clean.toLowerCase())) {
    showToast('Это название зарезервировано системой', 'alert');
    return;
  }
  if (clean === (pl.title || '').trim()) {
    return;
  }

  try {
    const updated = await renamePlaylist(pl.id, clean);
    const finalTitle = updated?.title || clean;

    const updatedPlaylists = (state.playlists || []).map(item =>
      item.id === pl.id ? { ...item, title: finalTitle, updated_at: updated?.updated_at || item.updated_at } : item
    );
    updateState('playlists', updatedPlaylists);

    if (state.activePlaylist && state.activePlaylist.id === pl.id) {
      const nextActive = { ...state.activePlaylist, title: finalTitle };
      updateState('activePlaylist', nextActive);
      updatePlaylistDetailHeader(nextActive);
    }

    await loadPlaylistsData();
    showToast(`Плейлист переименован в «${finalTitle}»`, 'checkCircle');
  } catch (err) {
    console.error('Ошибка переименования плейлиста:', err);
    showToast(err.message || 'Не удалось переименовать плейлист', 'xCircle');
  }
}

export async function loadPlaylistsData() {
  const playlists = await fetchPlaylists();
  updateState('playlists', playlists);
  renderPlaylistsGrid(playlists);
  renderSidebarPlaylists(playlists);
}

export function renderPlaylistsGrid(playlists) {
  const container = ui.el('playlistsView.gridContainer');
  if (!container) return;

  const validPlaylists = filterUserPlaylists(playlists);

  if (validPlaylists.length === 0) {
    container.innerHTML = `
      <div class="playlists-empty-state">
        <div style="font-size: 1.05rem; font-weight: 600; color: var(--text-secondary); margin-bottom: 8px;">У вас пока нет сохраненных плейлистов</div>
        <div style="font-size: 0.86rem; color: var(--text-muted); margin-bottom: 16px;">Создавайте собственные подборки и добавляйте любимые треки из коллекции через контекстное меню</div>
        <button type="button" class="btn-primary" data-action="create-playlist-empty">+ Создать первый плейлист</button>
      </div>
    `;
    const emptyCreateBtn = container.querySelector('[data-action="create-playlist-empty"]');
    if (emptyCreateBtn) {
      emptyCreateBtn.addEventListener('click', () => {
        window.dispatchEvent(new CustomEvent('modal:new-playlist'));
      });
    }
    return;
  }

  container.innerHTML = '';
  validPlaylists.forEach(pl => {
    const card = document.createElement('div');
    card.className = 'playlist-card';
    card.innerHTML = `
      <div class="playlist-card-cover">
        ${icon('music', { size: 34 })}
      </div>
      <div class="playlist-card-header">
        <div class="playlist-card-title">
          ${escapeHtml(pl.title)}
        </div>
        <button type="button" class="btn-icon btn-rename-playlist" title="Переименовать плейлист" aria-label="Переименовать плейлист" style="padding: 4px; flex-shrink: 0;">
          ${icon('edit', { size: 15 })}
        </button>
      </div>
      <div class="playlist-card-meta">
        ${pl.track_count} треков
      </div>
    `;

    const renameBtn = card.querySelector('.btn-rename-playlist');
    if (renameBtn) {
      renameBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        promptRenamePlaylist(pl);
      });
    }

    card.addEventListener('click', () => {
      openPlaylistDetails(pl);
    });

    container.appendChild(card);
  });
}

export async function openPlaylistDetails(pl) {
  try {
    const details = await fetchPlaylistDetails(pl.id);
    if (!details) return;

    disconnectTracksScrollObserver();
    setHasMoreLibraryTracks(false);

    updateState('activePlaylist', details);
    const tracks = Array.isArray(details.tracks) ? details.tracks : [];
    updateState('tracks', tracks);

    ui.hide('playlistsView.catalogSection');
    ui.show('playlistsView.detailSection', { display: 'block' });

    updatePlaylistDetailHeader(details);
    renderSidebarPlaylists(state.playlists);

    switchView('playlists', false);
    renderTracksTable(tracks, 'playlistTracksContainer');
    showToast(`Открыт плейлист «${details.title}»`);
  } catch (err) {
    console.error('Ошибка открытия плейлиста:', err);
  }
}

export function closePlaylistDetails() {
  updateState('activePlaylist', null);
  ui.show('playlistsView.catalogSection', { display: 'block' });
  ui.hide('playlistsView.detailSection');
  ui.setHtml('playlistsView.tracksContainer', '');
  renderSidebarPlaylists(state.playlists);
}

export function initPlaylistsUI() {
  ui.on('playlistsView.createPlaylistBtn', 'click', () => {
    window.dispatchEvent(new CustomEvent('modal:new-playlist'));
  });

  ui.on('playlistsView.backBtn', 'click', () => {
    closePlaylistDetails();
  });

  ui.on('playlistsView.renameBtn', 'click', () => {
    if (state.activePlaylist && Number(state.activePlaylist.id) > 0) {
      promptRenamePlaylist(state.activePlaylist);
    }
  });

  ui.on('playlistsView.playAllBtn', 'click', () => {
    const pl = state.activePlaylist;
    const tracks = pl && Array.isArray(pl.tracks) ? pl.tracks : [];
    if (tracks.length > 0) {
      playTrack(tracks[0], tracks, false);
    }
  });

  ui.on('playlistsView.shuffleBtn', 'click', () => {
    const pl = state.activePlaylist;
    const tracks = pl && Array.isArray(pl.tracks) ? [...pl.tracks] : [];
    if (tracks.length > 0) {
      for (let i = tracks.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [tracks[i], tracks[j]] = [tracks[j], tracks[i]];
      }
      playTrack(tracks[0], tracks, false);
      showToast(`Перемешан плейлист «${pl.title}»`);
    }
  });

  window.addEventListener('playlists:reload', () => {
    loadPlaylistsData();
  });

  window.addEventListener('view:changed', (e) => {
    const { viewName, shouldReload } = e.detail || {};
    if (viewName === 'playlists' && shouldReload) {
      closePlaylistDetails();
      loadPlaylistsData();
    }
  });

  window.addEventListener('track:removed-from-playlist', (e) => {
    if (state.activePlaylist && e.detail && e.detail.playlistId === state.activePlaylist.id) {
      openPlaylistDetails(state.activePlaylist);
      loadPlaylistsData();
    }
  });
}

export function renderSidebarPlaylists(playlists) {
  const list = ui.el('app.sidebarPlaylistsList');
  if (!list) return;

  const validPlaylists = filterUserPlaylists(playlists);

  list.innerHTML = '';
  validPlaylists.forEach(pl => {
    const item = document.createElement('div');
    item.className = 'playlist-nav-item';
    if (state.activePlaylist && state.activePlaylist.id === pl.id) {
      item.classList.add('active');
    }
    item.innerHTML = `
      <span class="playlist-nav-label">
        ${icon('folder', { size: 15 })}
        <span class="playlist-nav-title">${escapeHtml(pl.title)}</span>
      </span>
      <button type="button" class="btn-icon playlist-nav-rename-btn" title="Переименовать плейлист" aria-label="Переименовать плейлист">
        ${icon('edit', { size: 13 })}
      </button>
    `;
    item.title = pl.title;

    const renameBtn = item.querySelector('.playlist-nav-rename-btn');
    if (renameBtn) {
      renameBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        promptRenamePlaylist(pl);
      });
    }

    item.addEventListener('click', () => {
      openPlaylistDetails(pl);
    });

    list.appendChild(item);
  });
}
