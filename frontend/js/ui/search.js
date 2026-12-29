/**
 * Модуль поиска по фонотеке и внешним онлайн-источникам (кандидаты с сервера).
 * Предоставляет мгновенный поиск:
 * - Поиск по локальной фонотеке («В фонотеке»)
 * - Поиск по динамическим источникам сервера («В сети»)
 * - Предпрослушивание и сохранение треков в фонотеку в 1 клик
 */

import { state, updateState } from '../core/state.js';
import { fetchTracks, searchCandidates, downloadCandidate } from '../api.js';
import { icon } from '../core/icons.js';
import { showToast, escapeHtml } from './toast.js';
import { formatTime } from '../player.js';
import { stopCandidatePreview, toggleCandidatePreview, isCandidatePreviewSupported, isCandidatePlaying, parseCandidateDuration } from '../candidatePreview.js';
import {
  disconnectTracksScrollObserver,
  setHasMoreLibraryTracks,
  renderTracksTable,
  loadLibraryTracks,
  getCurrentLibraryMood
} from './trackList.js';
import { switchView } from './navigation.js';
import { ui } from '../../facade/index.js';

let searchTimer = null;
let currentSearchId = 0;
let libraryAbortController = null;
let candidateAbortController = null;

let activeSearchTab = 'library'; // 'library' | 'network'
let activeCandidateFilter = 'all'; // 'all' | 'flac' | source_name
let currentLibraryResults = [];
let currentCandidates = [];
let isSearchingCandidates = false;

export function setupSearch() {
  const input = ui.el('header.searchInput');
  const clearBtn = ui.el('header.searchClear');

  if (!input) return;

  async function executeSearch(query) {
    const trimmed = (query || '').trim();
    const searchId = ++currentSearchId;

    if (libraryAbortController) {
      libraryAbortController.abort();
      libraryAbortController = null;
    }
    if (candidateAbortController) {
      candidateAbortController.abort();
      candidateAbortController = null;
    }

    if (trimmed.length === 0) {
      updateState('searchQuery', '');
      updateState('activePlaylist', null);
      disconnectTracksScrollObserver();
      stopCandidatePreview();
      handleClearSearch();
      return;
    }

    // Единый порог поиска: минимум 2 символа
    if (trimmed.length < 2) {
      updateState('searchQuery', trimmed);
      return;
    }

    updateState('searchQuery', trimmed);
    updateState('activePlaylist', null);
    disconnectTracksScrollObserver();
    stopCandidatePreview();

    setHasMoreLibraryTracks(false);
    if (state.currentView !== 'tracks') {
      switchView('tracks', false);
    }

    ui.setText('tracksView.title', `Результаты поиска: «${trimmed}»`);

    const useHybridPlugin = Boolean(window.__sentinelHybridSearchPluginActive);

    currentLibraryResults = [];
    currentCandidates = [];
    activeSearchTab = 'library';
    activeCandidateFilter = 'all';
    isSearchingCandidates = !useHybridPlugin;

    if (useHybridPlugin) {
      ui.hide('tracksView.searchTabsBar');
      ui.hide('tracksView.searchCandidatesView');
      ui.show('tracksView.tableContainer', { display: 'block' });
    } else {
      renderSearchTabsBar(trimmed);
      showTabContent();
    }

    const libMood = getCurrentLibraryMood();
    const effectiveMood = (libMood && libMood !== 'all') ? libMood : null;
    libraryAbortController = new AbortController();

    const localPromise = fetchTracks(trimmed, 100, 0, 'relevance', effectiveMood, {
      signal: libraryAbortController.signal
    }).then((results) => {
      if (searchId !== currentSearchId) return;
      currentLibraryResults = results || [];
      updateState('tracks', currentLibraryResults);
      renderTracksTable(currentLibraryResults, 'tracksTableContainer');
      if (useHybridPlugin) {
        window.dispatchEvent(new CustomEvent('search:performed', {
          detail: { query: trimmed, localResults: currentLibraryResults }
        }));
      } else {
        renderSearchTabsBar(trimmed);
      }
    }).catch((err) => {
      if (err && err.name === 'AbortError') return;
      if (searchId !== currentSearchId) return;
      console.warn('[Search] Ошибка поиска в фонотеке:', err);
      currentLibraryResults = [];
      renderTracksTable([], 'tracksTableContainer');
      if (!useHybridPlugin) {
        renderSearchTabsBar(trimmed);
      }
    });

    let networkPromise = Promise.resolve();
    if (!useHybridPlugin) {
      candidateAbortController = new AbortController();
      networkPromise = searchCandidates('', '', trimmed, 20, {
        signal: candidateAbortController.signal
      }).then((data) => {
        if (searchId !== currentSearchId) return;
        isSearchingCandidates = false;
        currentCandidates = (data && data.candidates) ? data.candidates : [];

        if (currentLibraryResults.length === 0 && currentCandidates.length > 0 && activeSearchTab === 'library') {
          activeSearchTab = 'network';
          showTabContent();
        }

        renderSearchTabsBar(trimmed);
        if (activeSearchTab === 'network') {
          renderCandidatesList();
        }
      }).catch((err) => {
        if (err && err.name === 'AbortError') return;
        if (searchId !== currentSearchId) return;
        isSearchingCandidates = false;
        renderSearchTabsBar(trimmed);
      });
    } else {
      isSearchingCandidates = false;
    }

    try {
      await Promise.all([localPromise, networkPromise]);
    } catch (err) {
      if (!err || err.name !== 'AbortError') {
        console.warn('[Search] Ошибка выполнения поиска:', err);
      }
    }
  }

  function handleClearSearch() {
    if (candidateAbortController) {
      candidateAbortController.abort();
      candidateAbortController = null;
    }
    stopCandidatePreview();
    currentLibraryResults = [];
    currentCandidates = [];
    activeSearchTab = 'library';
    activeCandidateFilter = 'all';
    isSearchingCandidates = false;

    ui.setText('tracksView.title', 'Коллекция треков');
    ui.hide('tracksView.searchTabsBar');
    ui.hide('tracksView.searchCandidatesView');
    ui.show('tracksView.moodBar', { display: 'flex' });
    ui.show('tracksView.tableContainer', { display: 'block' });
    ui.hide('tracksView.scrollSentinel');

    window.dispatchEvent(new CustomEvent('search:cleared'));
    loadLibraryTracks(true);
  }

  function renderSearchTabsBar(query) {
    const tabsBar = ui.el('tracksView.searchTabsBar');
    if (!tabsBar) return;
    if (window.__sentinelHybridSearchPluginActive) {
      tabsBar.style.display = 'none';
      return;
    }

    tabsBar.style.display = 'flex';

    const localCount = currentLibraryResults.length;
    const netCount = currentCandidates.length;

    let netBadge = '';
    if (isSearchingCandidates) {
      netBadge = `<span class="search-tab-spinner"></span>`;
    } else {
      netBadge = `<span class="search-tab-badge">${netCount}</span>`;
    }

    tabsBar.innerHTML = `
      <button type="button" class="search-tab-btn ${activeSearchTab === 'library' ? 'active' : ''}" id="tabSearchLibrary">
        ${icon('server', { size: 15 })} <span>В фонотеке</span>
        <span class="search-tab-badge">${localCount}</span>
      </button>
      <button type="button" class="search-tab-btn ${activeSearchTab === 'network' ? 'active' : ''}" id="tabSearchNetwork">
        ${icon('globe', { size: 15 })} <span>В сети</span>
        ${netBadge}
      </button>
    `;

    const btnLib = tabsBar.querySelector('#tabSearchLibrary');
    if (btnLib) {
      btnLib.addEventListener('click', () => {
        stopCandidatePreview();
        activeSearchTab = 'library';
        renderSearchTabsBar(query);
        showTabContent();
      });
    }

    const btnNet = tabsBar.querySelector('#tabSearchNetwork');
    if (btnNet) {
      btnNet.addEventListener('click', () => {
        stopCandidatePreview();
        activeSearchTab = 'network';
        renderSearchTabsBar(query);
        showTabContent();
        renderCandidatesList();
      });
    }
  }

  function showTabContent() {
    if (window.__sentinelHybridSearchPluginActive) {
      ui.hide('tracksView.searchCandidatesView');
      ui.show('tracksView.tableContainer', { display: 'block' });
      return;
    }

    if (activeSearchTab === 'library') {
      ui.show('tracksView.moodBar', { display: 'flex' });
      ui.show('tracksView.tableContainer', { display: 'block' });
      ui.hide('tracksView.searchCandidatesView');
    } else {
      ui.hide('tracksView.moodBar');
      ui.hide('tracksView.tableContainer');
      ui.hide('tracksView.scrollSentinel');
      if (ui.exists('tracksView.searchCandidatesView')) {
        ui.show('tracksView.searchCandidatesView', { display: 'block' });
        renderCandidatesList();
      }
    }
  }

  function renderCandidatesList() {
    const candView = ui.el('tracksView.searchCandidatesView');
    if (!candView) return;
    if (window.__sentinelHybridSearchPluginActive) {
      candView.style.display = 'none';
      return;
    }

    if (isSearchingCandidates && currentCandidates.length === 0) {
      candView.innerHTML = `
        <div style="padding: 48px; text-align: center; color: var(--text-muted);">
          <div class="search-tab-spinner" style="width: 24px; height: 24px; margin: 0 auto 12px auto;"></div>
          <div>Поиск треков в сети по внешним источникам...</div>
        </div>
      `;
      return;
    }

    if (!isSearchingCandidates && currentCandidates.length === 0) {
      candView.innerHTML = `
        <div style="padding: 48px; text-align: center; color: var(--text-muted);">
          ${icon('alert', { size: 32, className: 'icon-muted' })}
          <div style="margin-top: 12px; font-size: 1rem; font-weight: 600; color: var(--text-primary);">В сети ничего не найдено</div>
          <div style="font-size: 0.85rem; margin-top: 4px;">Попробуйте уточнить поисковый запрос</div>
        </div>
      `;
      return;
    }

    // Собираем уникальные динамические источники из результатов
    const dynamicSources = [];
    currentCandidates.forEach((cand) => {
      const src = (cand.source_name || cand.source || '').trim();
      if (src && !dynamicSources.includes(src)) {
        dynamicSources.push(src);
      }
    });

    // Фильтрация
    const filtered = currentCandidates.filter((cand) => {
      if (activeCandidateFilter === 'all') return true;
      if (activeCandidateFilter === 'flac') {
        const fmt = (cand.format || '').toLowerCase();
        const vtype = (cand.version_type || '').toLowerCase();
        return fmt === 'flac' || vtype.includes('flac');
      }
      const s = (cand.source_name || cand.source || '').toLowerCase();
      return s === activeCandidateFilter.toLowerCase();
    });

    let chipsHtml = `
      <div class="candidates-filter-bar">
        <button type="button" class="candidate-chip ${activeCandidateFilter === 'all' ? 'active' : ''}" data-filter="all">
          <span>Все (${currentCandidates.length})</span>
        </button>
        <button type="button" class="candidate-chip ${activeCandidateFilter === 'flac' ? 'active' : ''}" data-filter="flac">
          ${icon('sparkles', { size: 13 })} <span>FLAC Lossless</span>
        </button>
    `;

    dynamicSources.forEach((src) => {
      const count = currentCandidates.filter(c => (c.source_name || c.source || '').toLowerCase() === src.toLowerCase()).length;
      chipsHtml += `
        <button type="button" class="candidate-chip ${activeCandidateFilter.toLowerCase() === src.toLowerCase() ? 'active' : ''}" data-filter="${escapeHtml(src)}">
          <span>${escapeHtml(src)} (${count})</span>
        </button>
      `;
    });

    chipsHtml += `</div>`;

    let cardsHtml = `<div class="candidates-list">`;
    filtered.forEach((cand, idx) => {
      const fmt = (cand.format || 'mp3').toLowerCase();
      const vtype = (cand.version_type || '').toLowerCase();
      const isLossless = ['flac', 'wav', 'alac', 'aiff'].includes(fmt) || vtype.includes('flac') || vtype.includes('lossless');
      const badgeClass = isLossless ? 'badge-flac' : 'badge-mp3';
      const bitrateVal = Number(cand.bitrate);
      const fmtUpper = fmt.toUpperCase();
      const badgeText = isLossless
        ? `${fmtUpper} Lossless`
        : (Number.isFinite(bitrateVal) && bitrateVal > 0 ? `${fmtUpper} ${bitrateVal} kbps` : fmtUpper);
      const durSec = parseCandidateDuration(cand.duration);
      const durDisplay = durSec > 0
        ? formatTime(durSec)
        : (typeof cand.duration === 'string' && cand.duration.trim() ? cand.duration.trim() : '');
      const durationText = durDisplay ? ` • ${icon('clock', { size: 13 })} ${escapeHtml(durDisplay)}` : '';
      const sizeNum = Number(cand.size);
      const sizeText = Number.isFinite(sizeNum) && sizeNum > 0 ? ` • ${icon('database', { size: 13 })} ${(sizeNum / 1024 / 1024).toFixed(1)} MB` : '';
      const sourceLabel = cand.source_name || cand.source || 'В сети';
      const candUid = cand.candidate_id || cand.id || '';
      const canPreview = isCandidatePreviewSupported(cand);
      const isPlaying = canPreview && isCandidatePlaying(cand);
      const cardClass = isPlaying ? 'candidate-card preview-playing' : 'candidate-card';
      const previewBtnClass = isPlaying ? 'btn-secondary candidate-preview-btn btn-preview-playing' : 'btn-secondary candidate-preview-btn';
      const previewBtnIcon = isPlaying ? 'pause' : 'play';
      const previewBtnText = isPlaying ? 'Пауза' : 'Слушать';

      cardsHtml += `
        <div class="${cardClass}" id="candidateCard_${idx}">
          <div class="candidate-info">
            <div class="candidate-title">${escapeHtml(cand.title || 'Без названия')}</div>
            <div class="candidate-meta">
              <span class="candidate-artist">${escapeHtml(cand.artist || 'Неизвестный исполнитель')}</span>
              <span class="candidate-source-badge">${escapeHtml(sourceLabel)}</span>
              <span class="candidate-badge ${badgeClass}">${escapeHtml(badgeText)}</span>
              <span class="candidate-meta-details">${durationText}${sizeText}</span>
            </div>
          </div>
          <div class="candidate-actions">
            ${canPreview ? `
              <button class="${previewBtnClass}" data-idx="${idx}" data-candidate-id="${escapeHtml(candUid)}">
                ${icon(previewBtnIcon, { size: 14 })} <span>${previewBtnText}</span>
              </button>
            ` : ''}
            <button class="btn-primary candidate-download-btn" data-idx="${idx}">
              ${icon('download', { size: 15 })} <span>Скачать в фонотеку</span>
            </button>
          </div>
        </div>
      `;
    });
    cardsHtml += `</div>`;

    candView.innerHTML = chipsHtml + cardsHtml;

    // Слушатели фильтров
    candView.querySelectorAll('.candidate-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeCandidateFilter = btn.dataset.filter;
        renderCandidatesList();
      });
    });

    // Слушатели предпрослушивания
    candView.querySelectorAll('.candidate-preview-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const index = parseInt(btn.dataset.idx, 10);
        const cand = filtered[index];
        const card = btn.closest('.candidate-card');
        if (cand) {
          toggleCandidatePreview(cand, btn, card);
        }
      });
    });

    // Слушатели скачивания
    candView.querySelectorAll('.candidate-download-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const index = parseInt(btn.dataset.idx, 10);
        const cand = filtered[index];
        if (!cand) return;

        btn.disabled = true;
        btn.innerHTML = `${icon('loader', { size: 14, className: 'icon-spin' })} <span>Загрузка...</span>`;

        try {
          const dlRes = await downloadCandidate(cand);
          if (dlRes && dlRes.status === 'queued') {
            btn.innerHTML = `${icon('clock', { size: 14 })} <span>В очереди</span>`;
            showToast(dlRes.message || `«${cand.artist} - ${cand.title}» поставлен в очередь загрузки`);
          } else {
            btn.innerHTML = `${icon('check', { size: 14, className: 'icon-success' })} <span>Скачано</span>`;
            showToast(`«${cand.artist} - ${cand.title}» скачан в фонотеку!`);
            if (dlRes && dlRes.track && dlRes.track.id) {
              currentLibraryResults.push(dlRes.track);
              window.dispatchEvent(new CustomEvent('library:reload'));
            }
          }
          btn.classList.remove('btn-primary');
          btn.classList.add('btn-secondary');

          const query = (input.value || '').trim();
          renderSearchTabsBar(query);
        } catch (err) {
          btn.disabled = false;
          btn.innerHTML = `${icon('alert', { size: 14 })} <span>Повторить</span>`;
          showToast(`Ошибка загрузки: ${err.message || 'Сбой сети'}`);
        }
      });
    });
  }

  input.addEventListener('input', () => {
    const query = input.value.trim();
    if (clearBtn) clearBtn.style.display = query ? 'block' : 'none';

    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      executeSearch(query);
    }, 450);
  });

  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      clearTimeout(searchTimer);
      executeSearch(input.value.trim());
    }
  });

  if (clearBtn) {
    clearBtn.addEventListener('click', () => {
      clearTimeout(searchTimer);
      currentSearchId++;
      if (libraryAbortController) {
        libraryAbortController.abort();
        libraryAbortController = null;
      }
      if (candidateAbortController) {
        candidateAbortController.abort();
        candidateAbortController = null;
      }
      input.value = '';
      clearBtn.style.display = 'none';
      updateState('searchQuery', '');
      handleClearSearch();
    });
  }

  window.addEventListener('search:mood-filter', async (e) => {
    const activeQ = (input.value || state.searchQuery || '').trim();
    if (activeQ.length < 2) return;
    const mood = e.detail?.mood || 'all';
    const effectiveMood = (mood && mood !== 'all') ? mood : null;
    if (libraryAbortController) libraryAbortController.abort();
    libraryAbortController = new AbortController();
    const filterReqId = ++currentSearchId;
    try {
      const results = await fetchTracks(activeQ, 100, 0, 'relevance', effectiveMood, {
        signal: libraryAbortController.signal
      });
      if (filterReqId !== currentSearchId) return;
      currentLibraryResults = results || [];
      updateState('tracks', currentLibraryResults);
      renderTracksTable(currentLibraryResults, 'tracksTableContainer');
      renderSearchTabsBar(activeQ);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      console.warn('[Search] Ошибка фильтрации поиска по настроению:', err);
    }
  });
}
