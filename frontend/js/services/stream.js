/**
 * Модуль «Поток» (Sentinel Vibe Stream 2.0).
 * Персональный адаптивный поток с ранжированием по настроению, темпу,
 * сессионным кулдауном и управляемой частотой открытий новых треков.
 */

import { state, updateState, onStateChange } from '../core/state.js';
import { fetchStreamNext, fetchStreamCapability, fetchAnalyticsStatus, startAnalytics, sendReaction } from '../api.js';
import { getApiBase, buildCoverUrl } from '../config.js';
import { playTrack, togglePlay } from '../player.js';
import { escapeHtml } from '../ui/toast.js';
import { icon } from '../core/icons.js';
import { ui } from '../../facade/index.js';

function notifyToast(message, toastIcon) {
  window.dispatchEvent(new CustomEvent('app:toast', { detail: { message, icon: toastIcon } }));
}

let isLoadingStreamTrack = false;
let pendingStreamReload = false;
let streamLoadGeneration = 0;
let analyticsPollingTimer = null;
let streamCapability = null;

export async function checkStreamCapability() {
  try {
    const data = await fetchStreamCapability();
    if (data) {
      streamCapability = data;
      ui.setVisible('streamView.pluginWarning', !data.has_ingestion_plugins, { display: 'flex' });
    }
  } catch (err) {
    console.warn('Не удалось проверить возможности Потока:', err);
  }
}

export function initStream() {
  // Слушаем запрос следующего трека от плеера
  window.addEventListener('stream:request-next', () => {
    loadNextStreamTrack();
  });

  // Синхронизация состояния воспроизведения с анимацией сферы Потока
  onStateChange('isPlaying', (isPlaying) => {
    updateOrbUI(isPlaying);
    updateStreamStatusUI();
  });

  onStateChange('currentTrack', () => {
    updateStreamStatusUI();
  });

  onStateChange('isStreamActive', (isActive) => {
    updateStreamStatusUI();
    updateOrbUI(state.isPlaying);
    updateStreamButtonsUI(isActive);
  });

  onStateChange('currentView', (view) => {
    if (view === 'stream') {
      updateStreamStatusUI();
      updateOrbUI(state.isPlaying);
      checkStreamCapability();
    }
  });

  // Кнопка запуска Потока на основе текущего трека
  ui.on('streamView.seedBtn', 'click', (e) => {
    e.stopPropagation();
    if (state.currentTrack) {
      startStreamFromCurrentTrack(state.currentTrack);
    } else {
      startStream();
    }
  });

  // Привязка клика по сфере Потока
  ui.on('streamView.orbContainer', 'click', () => handleOrbClick());
  ui.on('streamView.orbBtn', 'click', (e) => {
    e.stopPropagation();
    handleOrbClick();
  });

  // Привязка действий карточки текущего трека в Потоке
  const btnLike = ui.el('streamView.npLikeBtn');
  const btnDislike = ui.el('streamView.npDislikeBtn');
  const btnNext = ui.el('streamView.npNextBtn');

  if (btnLike) {
    btnLike.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!state.currentTrack) return;
      window.dispatchEvent(new CustomEvent('track:toggle-like', {
        detail: { trackId: state.currentTrack.id }
      }));
    });
  }

  if (btnDislike) {
    btnDislike.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!state.currentTrack) return;
      window.dispatchEvent(new CustomEvent('track:toggle-dislike', {
        detail: {
          trackId: state.currentTrack.id,
          onDone: () => loadNextStreamTrack()
        }
      }));
    });
  }

  if (btnNext) {
    btnNext.addEventListener('click', (e) => {
      e.stopPropagation();
      loadNextStreamTrack();
    });
  }

  // Привязка чипов настроения
  initMoodChips();

  // Привязка селектора частоты новых треков
  initDiscoveryChips();

  // Инициализация виджета аналитики фонотеки
  initAnalyticsWidget();

  // Первичная синхронизация состояния интерфейса
  updateStreamStatusUI();
  checkStreamCapability();
}

/**
 * Запуск или пауза Потока по клику на сферу.
 */
export async function handleOrbClick() {
  if (!state.isStreamActive) {
    await startStream();
  } else {
    togglePlay();
  }
}

/**
 * Запускает Поток на основе уже играющего трека (Seed Track).
 * Не прерывает воспроизведение текущего трека, но изолирует очередь от медиатеки
 * и активирует алгоритмический поток для всех последующих рекомендаций.
 */
export async function startStreamFromCurrentTrack(track) {
  if (!track) {
    await startStream();
    return;
  }

  // 1. Активируем режим Потока и сбрасываем старую очередь библиотеки
  updateState('isStreamActive', true);
  updateStreamButtonsUI(true);
  updateState('queue', [track]);
  updateState('queueIndex', 0);
  updateState('activePlaylist', null);
  window.dispatchEvent(new CustomEvent('queue:updated'));

  // 2. Добавляем трек в недавние ID потока, чтобы избежать повторов
  if (track.id > 0) {
    const recents = Array.isArray(state.recentStreamIds) ? [...state.recentStreamIds] : [];
    if (!recents.includes(track.id)) {
      recents.push(track.id);
      updateState('recentStreamIds', recents.slice(-50));
    }
  }

  // 3. Если трек стоял на паузе — запускаем
  if (!state.isPlaying) {
    togglePlay();
  }

  // 4. Мгновенно синхронизируем интерфейс
  updateStreamStatusUI();
  updateOrbUI(true);

  notifyToast(`✨ Поток запущен на основе «${track.artist} — ${track.title}»`, 'sparkles');
}

/**
 * Активирует режим «Поток», сбрасывает старую очередь и запускает первый трек рекомендаций.
 */
export async function startStream() {
  updateState('isStreamActive', true);
  updateStreamButtonsUI(true);
  updateState('queue', []);
  updateState('queueIndex', -1);
  updateState('activePlaylist', null);
  window.dispatchEvent(new CustomEvent('queue:updated'));
  await loadNextStreamTrack();
}

/**
 * Останавливает режим «Поток».
 */
export function stopStream() {
  updateState('isStreamActive', false);
  updateStreamButtonsUI(false);
}

/**
 * Переключает активность режима Потока.
 */
export async function toggleStream() {
  if (state.isStreamActive) {
    stopStream();
  } else {
    await startStream();
  }
}

/**
 * Загрузка следующего трека Потока с учетом настроения, недавних треков и частоты открытий.
 */
export async function loadNextStreamTrack(forceReload = false) {
  if (forceReload) {
    streamLoadGeneration++;
  }
  if (isLoadingStreamTrack) {
    pendingStreamReload = true;
    streamLoadGeneration++;
    return;
  }
  isLoadingStreamTrack = true;
  const reqGen = streamLoadGeneration;

  try {
    const curId = state.currentTrack ? state.currentTrack.id : null;
    const mood = state.streamMood || 'default';
    const discoveryRatio = typeof state.discoveryRatio === 'number' ? state.discoveryRatio : 0.2;
    const recentIds = Array.isArray(state.recentStreamIds) ? state.recentStreamIds : [];
    const consecutiveArtist = state.currentTrack ? state.currentTrack.artist : null;

    // Вычисляем сколько раз подряд играл этот артист (новые треки в начале массива history)
    let consecutiveCount = 1;
    if (state.history && state.history.length > 0 && consecutiveArtist) {
      for (let i = 0; i < state.history.length; i++) {
        if (state.history[i].artist === consecutiveArtist) {
          consecutiveCount++;
        } else {
          break;
        }
      }
    }

    const track = await fetchStreamNext({
      currentTrackId: curId,
      mood: mood,
      recentIds: recentIds,
      discoveryRatio: discoveryRatio,
      consecutiveArtist: consecutiveArtist,
      consecutiveCount: consecutiveCount,
      tzOffsetMinutes: -(new Date().getTimezoneOffset())
    });

    if (reqGen !== streamLoadGeneration) {
      pendingStreamReload = true;
      return;
    }

    if (track) {
      playTrack(track, null, true);
    } else {
      if (discoveryRatio >= 1.0) {
        notifyToast('Не удалось загрузить новые треки из интернета. Проверьте сеть или работу плагинов.', 'alert');
      } else {
        notifyToast('Нет доступных треков для Потока', 'alert');
      }
    }
  } catch (err) {
    console.warn('Не удалось загрузить следующий трек Потока:', err);
  } finally {
    isLoadingStreamTrack = false;
    if (pendingStreamReload) {
      pendingStreamReload = false;
      loadNextStreamTrack();
    }
  }
}

/**
 * Установка фильтра настроения для Потока.
 */
export function setStreamMood(mood) {
  updateState('streamMood', mood);

  // Обновляем визуальный активный чип на всех экранах
  ui.all('streamView.moodChips').forEach(chip => {
    chip.classList.toggle('active', chip.dataset.mood === mood);
  });

  // Динамически меняем свечение ауры на экране Потока
  const streamContainer = ui.el('streamView.root');
  if (streamContainer) {
    streamContainer.dataset.mood = mood;
  }

  // Оповещаем UI о смене настроения для фильтрации треков на главной
  window.dispatchEvent(new CustomEvent('stream:mood-changed', { detail: { mood } }));

  // Если Поток уже играет, плавно переключаем на трек в новом настроении (даже во время текущей загрузки)
  if (state.isStreamActive) {
    loadNextStreamTrack(true);
  }
}

function initMoodChips() {
  const chips = ui.all('streamView.moodChips');
  chips.forEach(chip => {
    chip.addEventListener('click', () => {
      const mood = chip.dataset.mood || 'default';
      setStreamMood(mood);
    });
  });
}

/**
 * Настройка селектора частоты новых треков (Discovery Ratio).
 */
function initDiscoveryChips() {
  const chips = ui.all('streamView.discoveryChips');
  chips.forEach(chip => {
    chip.addEventListener('click', () => {
      const ratio = parseFloat(chip.dataset.ratio ?? '0.2');
      updateState('discoveryRatio', ratio);

      ui.all('streamView.discoveryChips').forEach(c => {
        c.classList.toggle('active', parseFloat(c.dataset.ratio) === ratio);
      });

      const label = chip.querySelector('span') ? chip.querySelector('span').textContent.trim() : chip.textContent.trim();
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: `Частота новых треков: ${label}`
      }));

      // Если Поток уже активен — немедленно переключаем трек в соответствии с новой частотой открытий!
      if (state.isStreamActive) {
        loadNextStreamTrack(true);
      }
    });
  });
}

let isPollingAnalytics = false;
let analyticsTimeoutId = null;

function scheduleNextAnalyticsPoll(delayMs) {
  if (analyticsTimeoutId) {
    clearTimeout(analyticsTimeoutId);
    analyticsTimeoutId = null;
  }
  if (typeof document !== 'undefined' && document.hidden) {
    return;
  }
  analyticsTimeoutId = setTimeout(() => {
    pollAnalyticsStatus();
  }, delayMs);
}

/**
 * Инициализация и динамическое обновление виджета психоакустической аналитики в реальном времени.
 */
export async function initAnalyticsWidget() {
  const btnStart = ui.el('mainView.startAnalyticsBtn');
  const resetStartBtn = () => {
    if (!btnStart) return;
    btnStart.disabled = false;
    btnStart.innerHTML = `${icon('zap', { size: 14 })} Запустить анализ`;
  };

  if (btnStart) {
    btnStart.addEventListener('click', async () => {
      btnStart.disabled = true;
      btnStart.innerHTML = `${icon('loader', { size: 14, className: 'icon-spin' })} Запуск...`;
      try {
        const startRes = await startAnalytics();
        if (startRes) {
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: 'Психоакустический анализ фонотеки запущен в фоне'
          }));
        } else {
          resetStartBtn();
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { message: 'Недостаточно прав или не удалось запустить анализ', icon: 'alert' }
          }));
        }
        await pollAnalyticsStatus();
      } catch (err) {
        console.error('Ошибка старта аналитики:', err);
        resetStartBtn();
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { message: 'Не удалось запустить анализ фонотеки', icon: 'alert' }
        }));
      }
    });
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) {
        if (analyticsTimeoutId) {
          clearTimeout(analyticsTimeoutId);
          analyticsTimeoutId = null;
        }
      } else {
        pollAnalyticsStatus();
      }
    });
  }

  await pollAnalyticsStatus();
}

export async function pollAnalyticsStatus() {
  if (typeof document !== 'undefined' && document.hidden) return;
  if (isPollingAnalytics) return;
  isPollingAnalytics = true;

  try {
    const data = await fetchAnalyticsStatus();
    if (data) {
      updateAnalyticsUI(data);
      const nextDelay = data.is_running ? 2500 : 30000;
      scheduleNextAnalyticsPoll(nextDelay);
    } else {
      scheduleNextAnalyticsPoll(30000);
    }
  } catch (e) {
    console.warn('Не удалось обновить статус аналитики:', e);
    scheduleNextAnalyticsPoll(30000);
  } finally {
    isPollingAnalytics = false;
  }
}

function updateAnalyticsUI(data) {
  const statusEl = ui.el('mainView.analyticsStatusText');
  const moodsEl = ui.el('mainView.analyticsMoodsText');
  const btnStart = ui.el('mainView.startAnalyticsBtn');
  const progressFill = ui.el('mainView.analyticsProgressFill');

  if (progressFill) {
    progressFill.style.width = `${data.progress_percent}%`;
  }

  if (statusEl) {
    if (data.is_running) {
      const curr = data.current_track ? ` <span style="color: var(--text-secondary); font-size: 0.8rem; font-weight: normal;">• ${escapeHtml(data.current_track)}</span>` : '';
      statusEl.innerHTML = `<span class="analytics-live-badge"><span class="pulse-dot"></span> АНАЛИЗ</span> &nbsp; ${Number(data.analyzed_tracks) || 0} / ${Number(data.total_tracks) || 0} (${Number(data.progress_percent) || 0}%)${curr}`;
    } else if (data.unanalyzed_tracks > 0) {
      statusEl.innerHTML = `Размечено: <strong>${Number(data.analyzed_tracks) || 0} / ${Number(data.total_tracks) || 0}</strong> (${Number(data.progress_percent) || 0}%) • Не размечено: ${Number(data.unanalyzed_tracks) || 0}`;
    } else {
      statusEl.innerHTML = `${icon('check', { size: 15, className: 'icon-success' })} <strong>Фонотека полностью проанализирована:</strong> ${Number(data.total_tracks) || 0} треков (100%)`;
    }
  }

  if (moodsEl && data.moods) {
    moodsEl.innerHTML = `${icon('flame', { size: 14 })} ${data.moods.energy} &nbsp;•&nbsp; ${icon('moon', { size: 14 })} ${data.moods.chill} &nbsp;•&nbsp; ${icon('sun', { size: 14 })} ${data.moods.happy} &nbsp;•&nbsp; ${icon('cloudRain', { size: 14 })} ${data.moods.sad}`;
  }

  if (btnStart) {
    const isAdminUser = Boolean(state.currentUser?.is_admin);
    if (!isAdminUser || data.is_running) {
      btnStart.style.display = 'none';
    } else if (data.unanalyzed_tracks > 0) {
      btnStart.style.display = 'inline-flex';
      btnStart.disabled = false;
      btnStart.innerHTML = `${icon('zap', { size: 14 })} Запустить анализ`;
    } else {
      btnStart.style.display = 'none';
    }
  }
}

function updateOrbUI(isPlaying) {
  const isStreamPlaying = isPlaying && !!state.isStreamActive;

  const streamStage = ui.el('streamView.orbStage');
  const streamLargeIcon = ui.el('streamView.orbIcon');
  const streamOrbLargeBtn = ui.el('streamView.orbBtn');
  const streamEq = ui.el('streamView.npEq');

  if (streamStage) {
    streamStage.classList.toggle('playing', isStreamPlaying);
  }

  if (streamLargeIcon) {
    streamLargeIcon.innerHTML = isStreamPlaying ? icon('pause', { size: 38 }) : icon('play', { size: 38 });
  }

  if (streamOrbLargeBtn) {
    if (isStreamPlaying) {
      streamOrbLargeBtn.title = 'Приостановить Поток (Пробел)';
    } else if (state.currentTrack) {
      streamOrbLargeBtn.title = `Запустить Поток на основе «${state.currentTrack.title}»`;
    } else {
      streamOrbLargeBtn.title = 'Включить Поток (Пробел)';
    }
  }

  if (streamEq) {
    streamEq.classList.toggle('active', isStreamPlaying);
  }
}

export function updateStreamStatusUI() {
  const isStream = !!state.isStreamActive;
  const track = state.currentTrack;

  const headerBadge = ui.el('streamView.headerBadge');
  const badgeText = ui.el('streamView.badgeText');
  const badgePulse = ui.el('streamView.badgePulse');
  const heroSubtitle = ui.el('streamView.heroSubtitle');
  const seedWrapper = ui.el('streamView.seedWrapper');
  const seedBtnLabel = ui.el('streamView.seedLabel');
  const nowPlayingCard = ui.el('streamView.nowPlaying');

  const npTitle = ui.el('streamView.npTitle');
  const npArtist = ui.el('streamView.npArtist');
  const npCover = ui.el('streamView.npCover');
  const npPlaceholder = ui.el('streamView.npPlaceholder');
  const npActions = ui.el('streamView.npActions');
  const btnLike = ui.el('streamView.npLikeBtn');

  if (isStream) {
    // === РЕЖИМ: АКТИВНЫЙ ПОТОК ===
    if (headerBadge) {
      headerBadge.classList.remove('stream-idle');
    }
    if (badgeText) badgeText.textContent = 'УМНЫЙ AI ПОТОК АКТИВЕН';
    if (badgePulse) badgePulse.style.display = 'inline-block';

    if (seedWrapper) seedWrapper.style.display = 'none';
    if (nowPlayingCard) nowPlayingCard.style.display = 'flex';
    if (npActions) npActions.style.display = 'flex';

    if (track) {
      const isDemo = !!(track.is_preview || (track.id < 0) || (track.preview_url && (!track.file_path || track.file_path.startsWith('http'))));
      if (npTitle) {
        if (isDemo) {
          npTitle.innerHTML = `${escapeHtml(track.title)} <span class="stream-preview-badge" title="30-секундное демо Deezer">Демо 30с</span>`;
        } else {
          npTitle.textContent = track.title;
        }
      }
      if (npArtist) npArtist.textContent = track.artist;
      if (heroSubtitle) {
        const demoNote = isDemo ? ' [30с Демо]' : '';
        const discoveryReason = track.discovery_reason ? ` • ${track.discovery_reason}` : '';
        heroSubtitle.textContent = `В Потоке: ${track.artist} — ${track.title}${demoNote}${discoveryReason}`;
      }

      const coverUrl = buildCoverUrl(track);
      if (npCover) {
        if (coverUrl) {
          npCover.src = coverUrl;
          npCover.style.display = 'block';
          if (npPlaceholder) npPlaceholder.style.display = 'none';
        } else {
          npCover.style.display = 'none';
          if (npPlaceholder) npPlaceholder.style.display = 'flex';
        }
      }

      if (btnLike) {
        btnLike.classList.toggle('liked', !!track.is_liked);
        btnLike.innerHTML = track.is_liked ? icon('heartFilled', { size: 18 }) : icon('heart', { size: 18 });
      }
    }
  } else {
    // === РЕЖИМ: ОБЫЧНОЕ ВОСПРОИЗВЕДЕНИЕ ИЛИ ОЖИДАНИЕ ===
    if (headerBadge) {
      headerBadge.classList.add('stream-idle');
    }
    if (badgeText) badgeText.textContent = 'УМНЫЙ AI ПОТОК (В ОЖИДАНИИ)';
    if (badgePulse) badgePulse.style.display = 'none';

    // В режиме ожидания скрываем карточку воспроизведения Потока, чтобы не путать с запущенным Потоком!
    if (nowPlayingCard) nowPlayingCard.style.display = 'none';

    if (track) {
      // Обычный трек из медиатеки
      if (heroSubtitle) {
        heroSubtitle.textContent = `Поток не запущен • В фонотеке играет: ${track.artist} — ${track.title}`;
      }
      if (seedWrapper) seedWrapper.style.display = 'flex';
      const seedBtn = ui.el('streamView.seedBtn');
      if (seedBtn) {
        seedBtn.title = `Запустить Поток на основе «${track.artist} — ${track.title}»`;
      }
      if (seedBtnLabel) {
        seedBtnLabel.innerHTML = `Запустить Поток на основе <span class="seed-btn-track-name">«${escapeHtml(track.artist)} — ${escapeHtml(track.title)}»</span>`;
      }
    } else {
      // Ничего не играет
      if (heroSubtitle) {
        heroSubtitle.textContent = 'Музыка подстраивается под ваш ритм, вкусы и реакции в реальном времени';
      }
      if (seedWrapper) seedWrapper.style.display = 'none';
    }
  }
}

// Алиас для обратной совместимости
function updateStreamCardTrackInfo(track) {
  updateStreamStatusUI();
}

function updateStreamButtonsUI(isActive) {
  ui.toggleClass('app.navStreamBtn', 'active', isActive);
}
