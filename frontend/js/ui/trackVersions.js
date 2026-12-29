
import { ui } from '../../facade/index.js';

function updateDynamicFilterChips(candidates) {
  const container = ui.el('trackVersionsModal.dynamicSourceChips');
  if (!container) return;
  container.innerHTML = '';

  const sources = Array.from(new Set((candidates || []).map(c => (c.source || '').trim()).filter(Boolean)));
  sources.forEach(src => {
    const chip = document.createElement('button');
    chip.className = 'version-filter-chip';
    chip.dataset.filter = `source:${src}`;
    const label = src.charAt(0).toUpperCase() + src.slice(1);
    chip.textContent = label;
    chip.addEventListener('click', () => {
      ui.all('trackVersionsModal.filterChipItems').forEach(c => c.classList.remove('active'));
      container.querySelectorAll('.version-filter-chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      currentCandidateFilter = chip.dataset.filter;
      renderCandidateList(currentCandidates, currentCandidateFilter);
    });
    container.appendChild(chip);
  });
}
/**
 * Модуль выбора альтернативных версий трека (Не та версия / Заменить).
 */

import { state, updateState } from '../core/state.js';
import { fetchTrackCandidates, replaceTrackWithCandidate } from '../api.js';
import { formatTime, playTrack, updateTrackInfoUI, applyTrackLoudnessGain } from '../player.js';
import { buildCoverUrl } from '../config.js';
import { showToast, escapeHtml } from './toast.js';
import { icon } from '../core/icons.js';
import { isCandidatePreviewSupported, toggleCandidatePreview, stopCandidatePreview, isCandidatePlaying, parseCandidateDuration } from '../candidatePreview.js';

let currentModalTrack = null;
let currentCandidates = [];
let currentCandidateFilter = 'all';
let versionModalReqId = 0;
let versionAbortController = null;

/**
 * Открывает модальное окно выбора версии трека (Не та версия / Заменить).
 */
export async function openTrackVersionModal(track) {
  stopCandidatePreview(true);
  const reqId = ++versionModalReqId;
  if (versionAbortController) {
    versionAbortController.abort();
  }
  versionAbortController = new AbortController();

  currentModalTrack = track;
  currentCandidateFilter = 'all';

  const modal = ui.el('trackVersionsModal.root');
  const currentText = ui.el('trackVersionsModal.currentText');
  const candidatesList = ui.el('trackVersionsModal.candidatesList');
  if (!modal || !candidatesList) return;

  const brVal = Number(track.bitrate);
  const currentBitrate = Number.isFinite(brVal) && brVal > 0 ? `${brVal} kbps` : '';
  const currentFmt = (track.audio_format || 'MP3').toUpperCase();
  currentText.innerHTML = `Текущий трек: <strong>${escapeHtml(track.artist)} — ${escapeHtml(track.title)}</strong> <span class="cand-badge badge-source" style="margin-left: 6px;">${escapeHtml(currentFmt)}${currentBitrate ? ' ' + escapeHtml(currentBitrate) : ''}</span>`;

  // Сброс активного фильтра в чипах
  ui.all('trackVersionsModal.filterChipItems').forEach(chip => {
    chip.classList.toggle('active', chip.dataset.filter === 'all');
  });

  candidatesList.innerHTML = `
    <div class="candidate-loading-state">
      <div class="spinner"></div>
      <div>Поиск альтернативных версий по источникам...</div>
    </div>
  `;

  ui.openModalElement(modal);

  try {
    const data = await fetchTrackCandidates(track.id, 10, { signal: versionAbortController.signal });
    if (reqId !== versionModalReqId) return;
    currentCandidates = (data && data.candidates) ? data.candidates : [];
    updateDynamicFilterChips(currentCandidates);
    renderCandidateList(currentCandidates, currentCandidateFilter);
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (reqId !== versionModalReqId) return;
    candidatesList.innerHTML = `
      <div class="candidate-empty-state">
        <div>${icon('alert', { size: 16, className: 'icon-danger' })} Ошибка поиска версий: ${escapeHtml(err.message || 'Сбой соединения')}</div>
      </div>
    `;
  }
}

/**
 * Отрисовка списка найденных версий-кандидатов с фильтрацией.
 */
function renderCandidateList(candidates, filter = 'all') {
  const container = ui.el('trackVersionsModal.candidatesList');
  if (!container) return;

  const filtered = (candidates || []).filter(c => {
    if (filter === 'all') return true;
    const vType = (c.version_type || '').toLowerCase();
    const fmt = (c.format || '').toLowerCase();
    const src = (c.source || '').toLowerCase();
    if (filter === 'flac') {
      return ['flac', 'wav', 'alac', 'aiff'].includes(fmt) || vType.includes('flac') || vType.includes('lossless');
    }
    if (filter === 'explicit') return c.explicit || vType.includes('explicit');
    if (filter === 'remix') return vType.includes('remix') || vType.includes('slowed') || vType.includes('speed');
    if (filter.startsWith('source:')) {
      return src === filter.slice(7).toLowerCase();
    }
    if (src === filter.toLowerCase()) return true;
    return true;
  });

  if (filtered.length === 0) {
    container.innerHTML = `
      <div class="candidate-empty-state">
        <div>По выбранному фильтру версий не найдено.</div>
      </div>
    `;
    return;
  }

  container.innerHTML = '';
  filtered.forEach(cand => {
    const card = document.createElement('div');
    card.className = 'candidate-card';

    const fmt = (cand.format || 'mp3').toLowerCase();
    const isLossless = ['flac', 'wav', 'alac', 'aiff'].includes(fmt) || vType.includes('flac') || vType.includes('lossless');
    const vBadgeClassBase = isLossless ? 'badge-version-flac' : 'badge-version-original';
    let vBadgeClass = vBadgeClassBase;
    let vLabel = isLossless ? `${fmt.toUpperCase()} Lossless` : (cand.version_label || 'Оригинал');
    if (vType.includes('explicit') || cand.explicit) {
      vBadgeClass = 'badge-version-explicit';
      vLabel = 'Explicit (18+)';
    } else if (vType.includes('slowed')) {
      vBadgeClass = 'badge-version-slowed';
      vLabel = 'Slowed';
    } else if (vType.includes('speed') || vType.includes('sped')) {
      vBadgeClass = 'badge-version-speedup';
      vLabel = 'Speed Up';
    } else if (vType.includes('remix')) {
      vBadgeClass = 'badge-version-remix';
      vLabel = 'Remix';
    }

    const sourceName = cand.source_name || cand.source || 'Источник';
    const brVal = Number(cand.bitrate);
    const bitrateStr = Number.isFinite(brVal) && brVal > 0 ? `${brVal} kbps` : '';
    const formatStr = fmt.toUpperCase();
    const parsedDur = parseCandidateDuration(cand.duration);
    const durationStr = parsedDur > 0 ? formatTime(parsedDur) : (typeof cand.duration === 'string' ? cand.duration.trim() : '');

    const canPreview = isCandidatePreviewSupported(cand);
    const isPlaying = canPreview && isCandidatePlaying(cand);
    if (isPlaying) {
      card.classList.add('preview-playing');
    }
    const previewBtnClass = isPlaying ? 'btn-secondary cand-btn-preview btn-preview-playing' : 'btn-secondary cand-btn-preview';
    const previewBtnIcon = isPlaying ? 'pause' : 'play';
    const previewBtnText = isPlaying ? 'Пауза' : 'Слушать';

    card.innerHTML = `
      <div class="candidate-main">
        <div class="candidate-header-line">
          <span class="cand-badge badge-source">${escapeHtml(sourceName)}</span>
          <span class="cand-badge ${vBadgeClass}">${escapeHtml(vLabel)}</span>
          <span class="cand-badge badge-source">${escapeHtml(formatStr)} ${escapeHtml(bitrateStr)}</span>
        </div>
        <div class="candidate-title" title="${escapeHtml(cand.title)}">${escapeHtml(cand.title)}</div>
        <div class="candidate-artist">${escapeHtml(cand.artist)}</div>
        ${durationStr ? `<div class="candidate-meta-line">${icon('clock', { size: 12 })} Длительность: ${escapeHtml(durationStr)}</div>` : ''}
      </div>
      <div class="candidate-actions">
        ${canPreview ? `
          <button class="${previewBtnClass}" data-candidate-id="${escapeHtml(cand.candidate_id || cand.id || '')}">
            ${icon(previewBtnIcon, { size: 13 })} <span>${previewBtnText}</span>
          </button>
        ` : ''}
        <button class="btn-primary cand-btn-select">Заменить</button>
      </div>
    `;

    const btnPreview = card.querySelector('.cand-btn-preview');
    if (btnPreview) {
      btnPreview.addEventListener('click', (e) => {
        e.stopPropagation();
        toggleCandidatePreview(cand, btnPreview, card);
      });
    }

    const btnSelect = card.querySelector('.cand-btn-select');
    btnSelect.addEventListener('click', async (e) => {
      e.stopPropagation();
      stopCandidatePreview(true);
      btnSelect.disabled = true;
      btnSelect.innerHTML = `${icon('loader', { size: 13, className: 'icon-spin' })} Загрузка...`;
      try {
        const res = await replaceTrackWithCandidate(currentModalTrack.id, cand);
        showToast(`Версия трека заменена на "${cand.title}"!`, 'checkCircle');

        ui.closeModal('trackVersionsModal.root');

        if (res.track) {
          const cacheBust = Date.now();
          Object.assign(currentModalTrack, res.track);

          // Обновление строки трека и обложки в DOM
          const row = document.querySelector(`.track-row[data-id="${currentModalTrack.id}"]`);
          if (row) {
            const titleSpan = row.querySelector('.track-cell-title');
            if (titleSpan) titleSpan.textContent = res.track.title;
            const artistSpan = row.querySelector('.track-cell-artist');
            if (artistSpan) artistSpan.textContent = res.track.artist;
            const albumDiv = row.querySelector('.track-cell-album');
            if (albumDiv && res.track.album) albumDiv.textContent = res.track.album;
            const durDiv = row.querySelector('.track-cell-duration');
            if (durDiv && res.track.duration) durDiv.textContent = formatTime(res.track.duration);
            const coverImg = row.querySelector('.track-row-cover');
            if (coverImg) {
              const baseCov = buildCoverUrl(res.track);
              if (baseCov) coverImg.src = `${baseCov}${baseCov.includes('?') ? '&' : '?'}v=${cacheBust}`;
            }
            const flacBadge = row.querySelector('.flac-badge');
            const newFmt = (res.track.audio_format || '').toLowerCase();
            const isNowLossless = ['flac', 'wav', 'alac', 'aiff'].includes(newFmt);
            if (isNowLossless) {
              if (flacBadge) {
                flacBadge.textContent = newFmt.toUpperCase();
              } else {
                const line = row.querySelector('.track-title-line');
                if (line) line.insertAdjacentHTML('beforeend', `<span class="flac-badge">${escapeHtml(newFmt.toUpperCase())}</span>`);
              }
            } else if (flacBadge) {
              flacBadge.remove();
            }
          }

          // Если заменяемый трек сейчас играет или на паузе в плеере — полностью перезагружаем поток и UI
          if (state.currentTrack && state.currentTrack.id === currentModalTrack.id) {
            const wasPlaying = Boolean(state.isPlaying);
            const updated = { ...state.currentTrack, ...res.track };
            updateState('currentTrack', updated);

            if (Array.isArray(state.queue)) {
              const qIdx = state.queue.findIndex(t => t.id === currentModalTrack.id);
              if (qIdx >= 0) {
                state.queue[qIdx] = updated;
              }
            }

            await playTrack(updated, null, Boolean(state.isStreamActive), wasPlaying, 0);
            updateTrackInfoUI(updated);
            const playerCover = ui.el('player.trackCover');
            if (playerCover && playerCover.getAttribute('src')) {
              const baseCov = buildCoverUrl(updated);
              if (baseCov) playerCover.src = `${baseCov}${baseCov.includes('?') ? '&' : '?'}v=${cacheBust}`;
            }
            window.dispatchEvent(new CustomEvent('queue:updated'));
          }
        }
      } catch (err) {
        showToast(`Ошибка замены: ${err.message || 'Сбой'}`, 'xCircle');
        btnSelect.disabled = false;
        btnSelect.innerHTML = 'Заменить';
      }
    });

    container.appendChild(card);
  });
}

export function setupTrackVersionFilters() {
  const chipsContainer = ui.el('trackVersionsModal.filterChips');
  if (chipsContainer) {
    chipsContainer.addEventListener('click', (e) => {
      const chip = e.target.closest('.version-filter-chip');
      if (!chip) return;
      stopCandidatePreview(true);
      chipsContainer.querySelectorAll('.version-filter-chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      currentCandidateFilter = chip.dataset.filter;
      renderCandidateList(currentCandidates, currentCandidateFilter);
    });
  }

  ui.on('trackVersionsModal.closeBtn', 'click', () => {
    stopCandidatePreview(true);
    ui.closeModal('trackVersionsModal.root');
  });

  const modal = ui.el('trackVersionsModal.root');
  if (modal) {
    modal.addEventListener('click', (e) => {
      if (e.target === modal) {
        stopCandidatePreview(true);
      }
    });
  }
}
