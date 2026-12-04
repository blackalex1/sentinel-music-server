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

const RESERVED_PLAYLIST_TITLES = new Set(['поток', 'stream', 'discovery_buffer']);

function filterUserPlaylists(playlists) {
  return (playlists || []).filter(
    pl => pl && pl.title && !RESERVED_PLAYLIST_TITLES.has(pl.title.trim().toLowerCase())
  );
}

function updatePlaylistDetailHeader(details) {
  const titleEl = document.getElementById('playlistDetailTitle');
  const tracks = details && Array.isArray(details.tracks) ? details.tracks : [];
  if (titleEl && details) {
    titleEl.innerHTML = `<span style="display: inline-flex; align-items: center; gap: 8px;">${icon('folder', { size: 20 })} <span>${escapeHtml(details.title)}</span></span> <span style="font-size: 0.88rem; font-weight: 500; color: var(--text-secondary); margin-left: 10px;">${tracks.length} треков</span>`;
  }
  const btnRename = document.getElementById('btnRenamePlaylist');
  if (btnRename) {
    btnRename.style.display = details && Number(details.id) > 0 ? 'inline-flex' : 'none';
  }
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
  const container = document.getElementById('playlistsGridContainer');
  if (!container) return;

  const validPlaylists = filterUserPlaylists(playlists);

  if (validPlaylists.length === 0) {
    container.innerHTML = `
      <div style="grid-column: 1/-1; text-align: center; color: var(--text-muted); padding: 50px 20px; background: rgba(255,255,255,0.02); border-radius: var(--radius-md); border: 1px dashed rgba(255,255,255,0.08);">
        <div style="font-size: 1.1rem; font-weight: 600; color: var(--text-secondary); margin-bottom: 8px;">У вас пока нет сохраненных плейлистов</div>
        <div style="font-size: 0.88rem; color: var(--text-muted); margin-bottom: 16px;">Создавайте собственные подборки и добавляйте любимые треки из коллекции через контекстное меню</div>
        <button class="btn-primary" onclick="window.showPlaylistModal && window.showPlaylistModal()">+ Создать первый плейлист</button>
      </div>
    `;
    return;
  }

  container.innerHTML = '';
  validPlaylists.forEach(pl => {
    const card = document.createElement('div');
    card.style.cssText = `
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: var(--radius-md);
      padding: 18px;
      cursor: pointer;
      transition: all var(--transition-fast);
      display: flex;
      flex-direction: column;
      gap: 8px;
    `;
    card.innerHTML = `
      <div style="width: 100%; aspect-ratio: 1; background: #252525; border-radius: var(--radius-sm); display: flex; align-items: center; justify-content: center; color: var(--primary);">
        ${icon('music', { size: 36 })}
      </div>
      <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-top: 6px;">
        <div style="font-weight: 700; font-size: 1rem; color: #fff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;">
          ${escapeHtml(pl.title)}
        </div>
        <button type="button" class="btn-icon btn-rename-playlist" title="Переименовать плейлист" aria-label="Переименовать плейлист" style="padding: 4px; flex-shrink: 0;">
          ${icon('edit', { size: 15 })}
        </button>
      </div>
      <div style="font-size: 0.8rem; color: var(--text-secondary);">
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

    card.addEventListener('mouseenter', () => {
      card.style.background = '#282828';
      card.style.transform = 'translateY(-4px)';
    });
    card.addEventListener('mouseleave', () => {
      card.style.background = 'var(--bg-card)';
      card.style.transform = 'none';
    });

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

    const catalog = document.getElementById('playlistsCatalogSection');
    const detail = document.getElementById('playlistDetailSection');

    if (catalog) catalog.style.display = 'none';
    if (detail) detail.style.display = 'block';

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
  const catalog = document.getElementById('playlistsCatalogSection');
  const detail = document.getElementById('playlistDetailSection');
  if (catalog) catalog.style.display = 'block';
  if (detail) detail.style.display = 'none';
  const container = document.getElementById('playlistTracksContainer');
  if (container) container.innerHTML = '';
  renderSidebarPlaylists(state.playlists);
}

export function initPlaylistsUI() {
  const btnBack = document.getElementById('btnBackToPlaylists');
  if (btnBack) {
    btnBack.addEventListener('click', () => {
      closePlaylistDetails();
    });
  }

  const btnRename = document.getElementById('btnRenamePlaylist');
  if (btnRename) {
    btnRename.addEventListener('click', () => {
      if (state.activePlaylist && Number(state.activePlaylist.id) > 0) {
        promptRenamePlaylist(state.activePlaylist);
      }
    });
  }

  const btnPlayAll = document.getElementById('btnPlayAllPlaylist');
  if (btnPlayAll) {
    btnPlayAll.addEventListener('click', () => {
      const pl = state.activePlaylist;
      const tracks = pl && Array.isArray(pl.tracks) ? pl.tracks : [];
      if (tracks.length > 0) {
        playTrack(tracks[0], tracks, false);
      }
    });
  }

  const btnShuffle = document.getElementById('btnShufflePlaylist');
  if (btnShuffle) {
    btnShuffle.addEventListener('click', () => {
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
  }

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
  const list = document.getElementById('sidebarPlaylistsList');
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
