/**
 * Sentinel Music — Модуль караоке-текстов песен (Lyrics Controller).
 * Управляет всплывающим окном текста с динамической фоновой обложкой,
 * плавной автопрокруткой и подсветкой активной строки без смены страницы.
 */

import { state, updateState, onStateChange } from './core/state.js';
import { buildCoverUrl } from './config.js';
import { fetchLyrics, refreshLyrics } from './api.js';
import { seekTime } from './player.js';

let currentLyricsTrackId = null;
let lyricsFetchInFlightTrackId = null;
let lyricsAbortController = null;

export function initLyrics() {
  const closeBtn = document.getElementById('btnCloseLyrics');
  if (closeBtn) {
    closeBtn.addEventListener('click', () => {
      toggleLyricsOverlay(false);
    });
  }

  // Кнопка принудительного повторного поиска текста песни (сброс кэша и .lrc)
  const refreshBtn = document.getElementById('btnRefreshLyrics');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', async () => {
      const cur = state.currentTrack;
      if (!cur || !cur.id) return;
      refreshBtn.classList.add('spinning');
      try {
        await refreshTrackLyrics(cur.id);
      } finally {
        refreshBtn.classList.remove('spinning');
      }
    });
  }

  // Закрытие всплывающего окна по Escape
  window.addEventListener('keydown', (e) => {
    const overlay = document.getElementById('lyricsOverlay');
    if (e.key === 'Escape' && overlay && overlay.classList.contains('active')) {
      toggleLyricsOverlay(false);
    }
  });

  window.addEventListener('lyrics:toggle', (e) => {
    toggleLyricsOverlay(e.detail);
  });

  // Слушаем смену трека для автоматической предзагрузки текстов и обновления фона
  window.addEventListener('track:changed', (e) => {
    const track = e.detail;
    if (track && track.id) {
      updateLyricsOverlayTrackInfo(track);
      if (typeof track.id === 'number' && track.id > 0) {
        loadTrackLyrics(track.id);
      } else {
        renderLyricsEmpty('Текст песни недоступен в режиме предпрослушивания');
      }
    }
  });

  onStateChange('currentTrack', (track) => {
    if (track) {
      updateLyricsOverlayTrackInfo(track);
      if (track.id && currentLyricsTrackId !== track.id) {
        if (typeof track.id === 'number' && track.id > 0) {
          loadTrackLyrics(track.id);
        } else {
          renderLyricsEmpty('Текст песни недоступен в режиме предпрослушивания');
        }
      }
    }
  });

  // Синхронизация времени воспроизведения со строками текста
  onStateChange('currentTime', (curTime) => {
    syncLyricsWithTime(curTime);
  });
}

/**
 * Открытие/закрытие всплывающего окна текстов песен.
 */
export function toggleLyricsOverlay(forceState = null) {
  const overlay = document.getElementById('lyricsOverlay');
  const btnLyrics = document.getElementById('btnPlayerLyrics');
  if (!overlay) return;

  const isOpen = overlay.classList.contains('active');
  const nextState = forceState !== null ? forceState : !isOpen;

  if (nextState) {
    overlay.classList.add('active');
    if (state.currentTrack) {
      updateLyricsOverlayTrackInfo(state.currentTrack);
      if (
        typeof state.currentTrack.id === 'number' &&
        state.currentTrack.id > 0 &&
        currentLyricsTrackId !== state.currentTrack.id
      ) {
        loadTrackLyrics(state.currentTrack.id);
      } else if (!(typeof state.currentTrack.id === 'number' && state.currentTrack.id > 0)) {
        renderLyricsEmpty('Текст песни недоступен в режиме предпрослушивания');
      }
    }

    const container = document.getElementById('lyricsContainer');
    // Если трек в самом начале или активная строка не определена — всегда открываем с самого начала (scrollTop = 0)
    if (!state.currentTime || state.currentTime <= 2 || state.activeLyricIndex <= 0) {
      if (container) {
        container.scrollTop = 0;
      }
    } else if (state.activeLyricIndex > 0 && container) {
      const activeLine = document.getElementById(`lyric-line-${state.activeLyricIndex}`);
      if (activeLine) {
        const targetScroll = Math.max(0, activeLine.offsetTop - (container.clientHeight / 2) + (activeLine.clientHeight / 2));
        container.scrollTo({ top: targetScroll, behavior: 'smooth' });
      }
    }
  } else {
    overlay.classList.remove('active');
  }

  if (btnLyrics) {
    btnLyrics.classList.toggle('active', nextState);
  }
}

/**
 * Обновление метаданных трека и обложки на фоне всплывающего окна текстов.
 */
function updateLyricsOverlayTrackInfo(track) {
  if (!track) return;

  const headerTitle = document.getElementById('lyricsHeaderTitle');
  const headerArtist = document.getElementById('lyricsHeaderArtist');
  const headerCover = document.getElementById('lyricsHeaderCover');
  const backdropCover = document.getElementById('lyricsBackdropCover');

  if (headerTitle) headerTitle.textContent = track.title || 'Трек не выбран';
  if (headerArtist) headerArtist.textContent = track.artist || 'Sentinel Music';

  const coverUrl = buildCoverUrl(track);

  if (headerCover) {
    if (coverUrl) {
      headerCover.onerror = () => { headerCover.style.display = 'none'; };
      headerCover.src = coverUrl;
      headerCover.style.display = 'block';
    } else {
      headerCover.style.display = 'none';
    }
  }

  if (backdropCover) {
    if (coverUrl) {
      backdropCover.onerror = () => { backdropCover.style.display = 'none'; };
      backdropCover.onload = () => { backdropCover.style.display = 'block'; };
      backdropCover.src = coverUrl;
      backdropCover.style.display = 'block';
    } else {
      backdropCover.style.display = 'none';
    }
  }
}

/**
 * Загрузка текста песни для указанного трека с защитой от Race Condition.
 */
export async function loadTrackLyrics(trackId) {
  if (
    currentLyricsTrackId === trackId &&
    (lyricsFetchInFlightTrackId === trackId || (state.lyrics && state.lyrics.length > 0))
  ) {
    return;
  }

  if (lyricsAbortController) {
    lyricsAbortController.abort();
  }
  lyricsAbortController = new AbortController();
  const currentSignal = lyricsAbortController.signal;

  currentLyricsTrackId = trackId;
  lyricsFetchInFlightTrackId = trackId;

  const container = document.getElementById('lyricsContainer');
  if (container) {
    container.innerHTML = '<div class="lyrics-empty-state">Загрузка текста...</div>';
    container.scrollTop = 0;
  }

  updateState('lyrics', []);
  updateState('activeLyricIndex', -1);

  try {
    const data = await fetchLyrics(trackId, currentSignal);
    if (currentSignal.aborted || currentLyricsTrackId !== trackId) {
      return;
    }

    if (!data) {
      renderLyricsEmpty('Текст песни пока не найден в базе');
      return;
    }

    if (data.synced && Array.isArray(data.lines) && data.lines.length > 0) {
      updateState('lyrics', data.lines);
      renderSyncedLyrics(data.lines);
      if (state.currentTime > 0) {
        syncLyricsWithTime(state.currentTime);
      }
    } else if (data.raw) {
      renderRawLyrics(data.raw);
    } else {
      renderLyricsEmpty('Для этого трека текст отсутствует');
    }
  } catch (err) {
    if (err.name === 'AbortError' || currentLyricsTrackId !== trackId) return;
    console.warn('Ошибка при получении текста песни:', err);
    renderLyricsEmpty('Не удалось загрузить текст песни');
  } finally {
    if (lyricsFetchInFlightTrackId === trackId) {
      lyricsFetchInFlightTrackId = null;
    }
  }
}

/**
 * Принудительный сброс и повторный поиск текста песни через API.
 */
export async function refreshTrackLyrics(trackId) {
  if (lyricsAbortController) {
    lyricsAbortController.abort();
  }
  lyricsAbortController = new AbortController();

  currentLyricsTrackId = trackId;

  const container = document.getElementById('lyricsContainer');
  if (container) {
    container.innerHTML = '<div class="lyrics-empty-state">Повторный поиск правильного текста...</div>';
    container.scrollTop = 0;
  }

  updateState('lyrics', []);
  updateState('activeLyricIndex', -1);

  try {
    const data = await refreshLyrics(trackId);
    if (currentLyricsTrackId !== trackId) return;

    if (!data) {
      renderLyricsEmpty('Текст песни пока не найден в базе');
      return;
    }

    if (data.synced && Array.isArray(data.lines) && data.lines.length > 0) {
      updateState('lyrics', data.lines);
      renderSyncedLyrics(data.lines);
      if (state.currentTime > 0) {
        syncLyricsWithTime(state.currentTime);
      }
    } else if (data.raw) {
      renderRawLyrics(data.raw);
    } else {
      renderLyricsEmpty('Для этого трека текст отсутствует');
    }
  } catch (err) {
    console.warn('Ошибка при повторном поиске текста песни:', err);
    if (currentLyricsTrackId === trackId) {
      renderLyricsEmpty('Не удалось обновить текст песни');
    }
  }
}

/**
 * Отрисовка синхронизированных караоке-строк.
 */
function renderSyncedLyrics(lines) {
  const container = document.getElementById('lyricsContainer');
  if (!container) return;

  container.innerHTML = '';
  container.scrollTop = 0;

  lines.forEach((line, index) => {
    const lineEl = document.createElement('div');
    lineEl.className = 'lyric-line-item';
    lineEl.id = `lyric-line-${index}`;
    lineEl.dataset.index = index;
    lineEl.dataset.time = line.time_sec ?? line.time ?? 0;
    lineEl.textContent = line.text;

    lineEl.addEventListener('click', () => {
      const targetTime = parseFloat(lineEl.dataset.time);
      if (!isNaN(targetTime)) {
        seekTime(targetTime);
      }
    });

    container.appendChild(lineEl);
  });
}

/**
 * Отрисовка несинхронизированного простого текста.
 */
function renderRawLyrics(rawText) {
  const container = document.getElementById('lyricsContainer');
  if (!container) return;

  container.innerHTML = `
    <div style="white-space: pre-line; line-height: 1.8; font-size: 1.25rem; color: rgba(255, 255, 255, 0.85); max-width: 680px; margin: 40px auto; text-shadow: 0 2px 10px rgba(0, 0, 0, 0.6);">
      ${escapeHtml(rawText)}
    </div>
  `;
  container.scrollTop = 0;
}

function renderLyricsEmpty(msg) {
  const container = document.getElementById('lyricsContainer');
  if (!container) return;
  container.innerHTML = `<div class="lyrics-empty-state">${escapeHtml(msg)}</div>`;
  container.scrollTop = 0;
}

/**
 * Синхронизация времени воспроизведения со строками текста.
 */
function syncLyricsWithTime(currentTime) {
  const lines = state.lyrics;
  if (!lines || lines.length === 0) return;

  let activeIdx = -1;
  for (let i = 0; i < lines.length; i++) {
    const lineTime = lines[i].time_sec ?? lines[i].time ?? 0;
    if (currentTime >= lineTime) {
      activeIdx = i;
    } else {
      break;
    }
  }

  if (activeIdx === state.activeLyricIndex) return;

  updateState('activeLyricIndex', activeIdx);

  const container = document.getElementById('lyricsContainer');

  // Если трек в самом начале (до первой строчки текста), сбрасываем активные классы и держим вверху
  if (activeIdx < 0) {
    document.querySelectorAll('.lyric-line-item').forEach((el) => {
      el.classList.remove('active', 'passed');
    });
    if (container && currentTime <= 1.5) {
      container.scrollTop = 0;
    }
    return;
  }

  // Обновляем визуальные классы строк
  document.querySelectorAll('.lyric-line-item').forEach((el, idx) => {
    if (idx === activeIdx) {
      el.classList.add('active');
      el.classList.remove('passed');

      // Плавная прокрутка внутри контейнера строк караоке
      if (container) {
        const targetScroll = Math.max(0, el.offsetTop - (container.clientHeight / 2) + (el.clientHeight / 2));
        container.scrollTo({ top: targetScroll, behavior: 'smooth' });
      }
    } else if (idx < activeIdx) {
      el.classList.remove('active');
      el.classList.add('passed');
    } else {
      el.classList.remove('active', 'passed');
    }
  });
}

function escapeHtml(text) {
  if (!text) return '';
  const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' };
  return String(text).replace(/[&<>"']/g, m => map[m]);
}
