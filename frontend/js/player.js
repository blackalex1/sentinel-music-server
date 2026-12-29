/**
 * Модуль аудио-плеера и управления потоковым воспроизведением.
 */

import { state, updateState } from './core/state.js';
import { getApiBase, getAuthToken, buildCoverUrl, buildStreamUrl, buildPreviewUrl, isMediaTokenStale } from './config.js';
import { sendReaction, fetchShuffleTracks, ensureMediaToken } from './api.js';
import { icon } from './core/icons.js';
import { audioFx } from './audioFx.js';
import { ui } from '../facade/index.js';

function emitRemoteCommand(targetDeviceId, command, payload = {}) {
  if (!targetDeviceId || typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent('remote:send-command', {
    detail: { targetDeviceId, command, payload }
  }));
}

let audio = null;
let audioCtx = null;
let audioSourceNode = null;
let trackGainNode = null;
let masterGainNode = null;
let isAudioGraphInitialized = false;
let playbackRetryCount = 0;
let isRetryingPlayback = false;
let activePlayRequestId = 0;
let preservedSessionTimestamp = null;
let preservedSessionUntil = 0;

function hasPlayableAudioSource() {
  if (!audio) return false;
  const rawAttr = audio.getAttribute('src');
  if (!rawAttr || !rawAttr.trim()) return false;
  const resolved = audio.src || '';
  return Boolean(resolved && resolved !== window.location.href && !resolved.endsWith('/null'));
}

export function ensureAudioGraph() {
  if (!audio) return;
  if (!audioCtx) {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return;
    try {
      audioCtx = new AudioContextClass();
    } catch (e) {
      console.warn('Не удалось создать AudioContext:', e);
      return;
    }
  }

  if (audioCtx.state === 'suspended') {
    audioCtx.resume().catch(() => {});
  }

  if (!isAudioGraphInitialized && audioCtx) {
    try {
      audioSourceNode = audioCtx.createMediaElementSource(audio);
      trackGainNode = audioCtx.createGain();
      masterGainNode = audioCtx.createGain();

      audioSourceNode.connect(trackGainNode);

      // Полная DSP-цепочка: Bass Boost -> 5 полос эквалайзера -> Лимитер (DSP как в Android)
      audioFx.init(audioCtx, trackGainNode, masterGainNode);

      masterGainNode.connect(audioCtx.destination);

      audio.volume = 1.0;
      masterGainNode.gain.setValueAtTime(state.isMuted ? 0 : state.volume, audioCtx.currentTime);
      isAudioGraphInitialized = true;
    } catch (e) {
      console.warn('Ошибка инициализации Web Audio API графа:', e);
    }
  }
}

export function applyTrackLoudnessGain(track) {
  ensureAudioGraph();

  const gainDb = track && typeof track.gain_db === 'number' ? track.gain_db : 0.0;
  const loudnessLufs = track && typeof track.loudness_lufs === 'number' ? track.loudness_lufs : null;

  updateState('currentTrackGain', gainDb);
  updateState('currentTrackLoudness', loudnessLufs);

  const isEnabled = state.isLoudnessNormalization;
  const targetLinearGain = isEnabled ? Math.pow(10, gainDb / 20.0) : 1.0;

  if (trackGainNode && audioCtx) {
    try {
      trackGainNode.gain.setTargetAtTime(targetLinearGain, audioCtx.currentTime, 0.04);
    } catch (e) {
      trackGainNode.gain.value = targetLinearGain;
    }
  } else if (audio) {
    audio.volume = state.isMuted ? 0 : Math.min(1.0, state.volume * targetLinearGain);
  }

  updateLoudnessBadgeUI();
}

export function toggleLoudnessNormalization() {
  const next = !state.isLoudnessNormalization;
  updateState('isLoudnessNormalization', next);
  if (state.selectedRemoteDevice) {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('remote:mark-fx-interaction'));
    }
    emitRemoteCommand(state.selectedRemoteDevice.id, 'SET_LIMITER', {
      loudness_enabled: next
    });
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('loudness:changed', { detail: next }));
    }
    updateLoudnessBadgeUI();
    return;
  }
  localStorage.setItem('sentinel_loudness_norm', next ? 'true' : 'false');
  applyTrackLoudnessGain(state.currentTrack);
  window.dispatchEvent(new CustomEvent('loudness:changed', { detail: next }));
  updateLoudnessBadgeUI();
}

export function updateLoudnessBadgeUI() {
  const isEnabled = state.isLoudnessNormalization;
  const gain = state.currentTrackGain;
  const lufs = state.currentTrackLoudness;

  const btnMain = ui.el('equalizerModal.loudnessToggle');
  const btnExp = null;

  let title = 'Нормализация громкости EBU R128 (-14 LUFS): ';
  if (isEnabled) {
    title += 'ВКЛЮЧЕНА';
    if (lufs !== null) {
      const sign = gain >= 0 ? '+' : '';
      title += ` (Громкость: ${lufs} LUFS, поправка: ${sign}${gain} дБ)`;
    } else {
      title += ' (Трек еще не размечен, активен защитный пик-лимитер)';
    }
  } else {
    title += 'ВЫКЛЮЧЕНА (оригинальная громкость файла)';
  }

  [btnMain, btnExp].forEach(btn => {
    if (btn) {
      btn.classList.toggle('active', isEnabled);
      btn.title = title;
    }
  });

  // Синхронизируем тумблер и бейдж в окне настроек звука/эквалайзера
  const loudnessToggle = ui.el('equalizerModal.loudnessToggle');
  const loudnessStatus = ui.el('equalizerModal.loudnessStatus');
  const loudnessBadge = ui.el('equalizerModal.loudnessBadge');

  if (loudnessToggle) loudnessToggle.checked = isEnabled;
  if (loudnessStatus) {
    loudnessStatus.textContent = isEnabled ? 'Включена' : 'Выключена';
    loudnessStatus.style.color = isEnabled ? 'var(--accent-cyan)' : 'var(--text-muted)';
  }
  if (loudnessBadge) {
    if (!isEnabled) {
      loudnessBadge.textContent = 'Режим: Оригинальный уровень громкости (без коррекции)';
      loudnessBadge.style.color = 'var(--text-muted)';
    } else if (lufs !== null && lufs !== undefined) {
      const sign = (gain || 0) >= 0 ? '+' : '';
      loudnessBadge.textContent = `Текущий трек: ${lufs} LUFS (коррекция: ${sign}${gain} дБ до -14 LUFS)`;
      loudnessBadge.style.color = 'var(--accent-cyan)';
    } else {
      loudnessBadge.textContent = 'Текущий трек: без EBU-разметки (активен защитный пик-лимитер)';
      loudnessBadge.style.color = 'var(--text-secondary)';
    }
  }

  // Обновляем состояние единой кнопки эквалайзера в панели плеера
  const btnPlayerEq = ui.el('player.equalizerBtn');
  const btnExpandedEq = ui.el('expandedPlayer.equalizerBtn');
  const fxState = audioFx.getState();
  const isActive = fxState.isEnabled || fxState.currentLimiterMode !== 'off' || isEnabled;
  [btnPlayerEq, btnExpandedEq].forEach(btn => {
    if (btn) btn.classList.toggle('active', isActive);
  });
}

export function getAudioElement() {
  return audio;
}

export function initPlayer() {
  audio = ui.el('app.audioElement');
  if (!audio) {
    audio = new Audio();
    audio.id = 'audioElement';
    document.body.appendChild(audio);
  }

  audio.crossOrigin = 'anonymous';
  audio.volume = state.volume;

  let lastTimeUpdateSave = 0;
  audio.addEventListener('timeupdate', () => {
    if (state.selectedRemoteDevice) return;
    updateState('currentTime', audio.currentTime);
    updateTimelineUI();
    const now = Date.now();
    if (now - lastTimeUpdateSave > 1200) {
      lastTimeUpdateSave = now;
      savePlaybackSession(false);
    }
  });

  audio.addEventListener('loadedmetadata', () => {
    if (state.selectedRemoteDevice) return;
    updateState('duration', audio.duration);
    updateTimelineUI();
    savePlaybackSession(false);
  });

  audio.addEventListener('play', () => {
    if (state.selectedRemoteDevice) {
      if (!audio.paused) audio.pause();
      return;
    }
    ensureAudioGraph();
    updateState('isPlaying', true);
    updatePlayButtonsUI(true);
    window.dispatchEvent(new CustomEvent('playback:play', { detail: state.currentTrack }));
    window.dispatchEvent(new CustomEvent('playback:state', { detail: { isPlaying: true, track: state.currentTrack } }));
  });

  audio.addEventListener('playing', () => {
    if (state.selectedRemoteDevice) return;
    playbackRetryCount = 0;
    isRetryingPlayback = false;
  });

  audio.addEventListener('pause', () => {
    if (state.selectedRemoteDevice) return;
    updateState('isPlaying', false);
    updatePlayButtonsUI(false);
    savePlaybackSession(true);
    window.dispatchEvent(new CustomEvent('playback:pause', { detail: state.currentTrack }));
    window.dispatchEvent(new CustomEvent('playback:state', { detail: { isPlaying: false, track: state.currentTrack } }));
  });

  audio.addEventListener('seeked', () => {
    if (state.selectedRemoteDevice) return;
    updateTimelineUI();
    savePlaybackSession(true);
  });

  window.addEventListener('beforeunload', () => {
    if (!state.selectedRemoteDevice) savePlaybackSession(true);
  });
  window.addEventListener('pagehide', () => {
    if (!state.selectedRemoteDevice) savePlaybackSession(true);
  });

  audio.addEventListener('ended', () => {
    if (state.selectedRemoteDevice) return;
    onTrackEnded();
  });

  audio.addEventListener('error', async (e) => {
    if (state.selectedRemoteDevice) return;
    const err = audio.error;
    const current = state.currentTrack;
    console.warn('[Player] Ошибка воспроизведения медиаресурса:', err, current);

    // 1. Игнорируем ошибку MEDIA_ERR_ABORTED (код 1) при штатной смене трека или паузе
    if (err && err.code === 1) {
      return;
    }

    if (!current) {
      updateState('isPlaying', false);
      updatePlayButtonsUI(false);
      return;
    }

    const trackName = `${current.artist || ''} - ${current.title || 'Трек'}`.trim();

    // Если ошибка произошла при предпрослушивании кандидата (не локальный трек фонотеки)
    if (current.is_preview || current.is_candidate || current.preview_url || !current.id || (typeof current.id === 'string' && current.id.startsWith('candidate_')) || (typeof current.id === 'number' && current.id <= 0)) {
      isRetryingPlayback = false;
      updateState('isPlaying', false);
      updatePlayButtonsUI(false);
      window.dispatchEvent(new CustomEvent('playback:pause', { detail: current }));
      window.dispatchEvent(new CustomEvent('playback:state', { detail: { isPlaying: false, track: current } }));
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: `Не удалось загрузить поток предпрослушивания «${trackName}»`
      }));
      return;
    }
    const resumePos = state.currentTime || audio.currentTime || 0;

    // 2. Если лимит попыток не исчерпан — проверяем источник на сервере и пробуем возобновить стрим
    if (playbackRetryCount < 2 && !isRetryingPlayback) {
      isRetryingPlayback = true;
      playbackRetryCount++;

      console.log(`[Player] Попытка восстановления потока (${playbackRetryCount}/2) для «${trackName}» с позиции ${resumePos.toFixed(1)} сек...`);

      try {
        if (getAuthToken() && isMediaTokenStale()) {
          await ensureMediaToken(true);
        }
        const token = getAuthToken();
        const base = getApiBase();
        const checkUrl = `${base}/api/stream/${current.id}`;

        let resp = await fetch(checkUrl, {
          method: 'HEAD',
          headers: token ? { 'Authorization': `Bearer ${token}` } : {}
        }).catch(() => null);

        if (resp && (resp.status === 401 || resp.status === 403) && getAuthToken()) {
          await ensureMediaToken(true);
          resp = await fetch(checkUrl, {
            method: 'HEAD',
            headers: { 'Authorization': `Bearer ${getAuthToken()}` }
          }).catch(() => null);
        }

        // Сервер явно подтвердил 404 (файл действительно отсутствует)
        if (resp && resp.status === 404) {
          isRetryingPlayback = false;
          updateState('isPlaying', false);
          updatePlayButtonsUI(false);

          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: `Аудиофайл «${trackName}» отсутствует на сервере (404)`
          }));

          // Удаляем подтвержденно отсутствующий трек из очереди и сдвигаем queueIndex без пропуска следующего трека
          if (current.id) {
            const currentQueue = Array.isArray(state.queue) ? state.queue : [];
            const removedIdx = currentQueue.findIndex(t => t.id === current.id);
            const updatedTracks = (state.tracks || []).filter(t => t.id !== current.id);
            const updatedQueue = currentQueue.filter(t => t.id !== current.id);
            updateState('tracks', updatedTracks);
            updateState('queue', updatedQueue);
            if (removedIdx >= 0 && removedIdx <= state.queueIndex) {
              updateState('queueIndex', Math.max(-1, state.queueIndex - 1));
            }

            window.dispatchEvent(new CustomEvent('track:deleted', { detail: { trackId: current.id } }));
            window.dispatchEvent(new CustomEvent('queue:updated'));

            const row = document.querySelector(`.track-row[data-id="${current.id}"]`);
            if (row) {
              row.style.opacity = '0.35';
              row.style.filter = 'grayscale(1)';
              row.style.pointerEvents = 'none';
              const titleCell = row.querySelector('.track-cell-title');
              if (titleCell && !titleCell.innerHTML.includes('(файл удален)')) {
                titleCell.innerHTML += ' <span style="font-size: 0.72rem; color: #ef4444; font-weight: normal;">(файл отсутствует на диске)</span>';
              }
            }
          }

          if (state.queue && state.queue.length > 0) {
            nextTrack();
          } else {
            updateState('currentTrack', null);
            updateTrackInfoUI(null);
            if (audio) {
              audio.pause();
              audio.removeAttribute('src');
              audio.load();
            }
          }
          return;
        }

        // Если файл доступен (200 / 206) или токен ?mt= обновлён — перезапускаем поток со свежим URL
        setTimeout(() => {
          if (state.currentTrack && state.currentTrack.id === current.id) {
            if (!current.is_preview && !current.is_candidate && current.id > 0) {
              audio.src = buildStreamUrl(current.id);
            } else {
              audio.load();
            }
            if (resumePos > 0) {
              const onMetadata = () => {
                try {
                  audio.currentTime = resumePos;
                } catch (err) {
                  console.warn('[Player] Не удалось восстановить позицию:', err);
                }
              };
              if (audio.readyState >= 1) {
                onMetadata();
              } else {
                audio.addEventListener('loadedmetadata', onMetadata, { once: true });
              }
            }
            audio.play().then(() => {
              isRetryingPlayback = false;
              updateState('isPlaying', true);
              updatePlayButtonsUI(true);
              console.log(`[Player] Воспроизведение «${trackName}» успешно возобновлено`);
            }).catch(playErr => {
              isRetryingPlayback = false;
              console.warn('[Player] Ошибка при автоматическом возобновлении:', playErr);
              updateState('isPlaying', false);
              updatePlayButtonsUI(false);
            });
          } else {
            isRetryingPlayback = false;
          }
        }, 800);
        return;
      } catch (checkErr) {
        console.warn('[Player] Ошибка проверки доступности трека:', checkErr);
      }
      isRetryingPlayback = false;
    }

    // 3. Если восстановление исчерпано (повторные сбои соединения / декодирования)
    updateState('isPlaying', false);
    updatePlayButtonsUI(false);

    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: `Временный сбой воспроизведения «${trackName}». Нажмите Play для повтора.`
    }));
  });

  updateLoudnessBadgeUI();

  if (typeof window !== 'undefined' && !window._playerRemoteListenersAttached) {
    window._playerRemoteListenersAttached = true;

    window.addEventListener('remote:state-synced', (e) => {
      const { trackChanged } = e.detail || {};
      if (trackChanged && state.currentTrack) {
        updateTrackInfoUI(state.currentTrack);
      }
      if (typeof state.isPlaying === 'boolean') {
        updatePlayButtonsUI(state.isPlaying);
      }
      const isDraggingVol = typeof document !== 'undefined' && typeof document.querySelector === 'function'
        && Boolean(document.querySelector('#volumeSlider.is-dragging, #expandedVolumeBar.is-dragging'));
      if (!isDraggingVol) {
        updateVolumeControlsUI(state.volume, Boolean(state.isMuted));
      }
      updateShuffleControlsUI(Boolean(state.isShuffle));
      updateRepeatControlsUI(state.repeatMode || 'off');
      updateLoudnessBadgeUI();
      updateTimelineUI();
    });

    window.addEventListener('remote:progress-tick', () => {
      updateTimelineUI();
    });

    window.addEventListener('remote:handoff-to-local', (e) => {
      const dev = e.detail?.device || null;
      const handoffQueue = e.detail?.handoffQueue || null;
      restoreLocalPlaybackPreferences();
      if (dev && dev.current_track && (!audio || audio.paused)) {
        const track = dev.current_track;
        const queue = Array.isArray(handoffQueue?.queue) && handoffQueue.queue.length > 0
          ? handoffQueue.queue
          : [track];
        const qIndex = typeof handoffQueue?.queueIndex === 'number' && handoffQueue.queueIndex >= 0
          ? handoffQueue.queueIndex
          : 0;
        const posSec = Math.max(0, (dev.position_ms || 0) / 1000.0);
        updateState('queue', queue);
        updateState('queueIndex', qIndex);
        playTrack(track, null, Boolean(dev.is_flow), false, posSec, true);
      } else {
        updatePlayButtonsUI(Boolean(audio && !audio.paused));
        updateTimelineUI();
      }
    });

    window.addEventListener('remote:execute-command', (e) => {
      const { command, payload = {}, setToast } = e.detail || {};
      handleIncomingRemoteCommand(command, payload, setToast);
    });
  }
}

function handleIncomingRemoteCommand(command, payload = {}, setToast = () => {}) {
  switch (command) {
    case 'PLAY': {
      if (!hasPlayableAudioSource()) {
        if (state.currentTrack) {
          playTrack(state.currentTrack, state.queue, Boolean(state.isStreamActive), true, state.currentTime || 0);
        } else if (state.tracks && state.tracks.length > 0) {
          playTrack(state.tracks[0], state.tracks, false, true, 0);
        }
      } else if (audio.paused) {
        audio.play().catch(e => {
          console.warn('[Sentinel Connect] Ошибка запуска аудио:', e);
          if (state.currentTrack) {
            playTrack(state.currentTrack, state.queue, Boolean(state.isStreamActive), true, state.currentTime || 0);
          }
        });
      }
      updateState('isPlaying', true);
      updatePlayButtonsUI(true);
      setToast('Воспроизведение запущено удаленно');
      break;
    }

    case 'PAUSE': {
      if (audio && !audio.paused) {
        audio.pause();
      }
      updateState('isPlaying', false);
      updatePlayButtonsUI(false);
      setToast('Пауза (удаленно)');
      break;
    }

    case 'TOGGLE_PLAY': {
      if (audio && !audio.paused) {
        audio.pause();
        updateState('isPlaying', false);
        updatePlayButtonsUI(false);
        setToast('Пауза (удаленно)');
      } else {
        if (!hasPlayableAudioSource()) {
          if (state.currentTrack) {
            playTrack(state.currentTrack, state.queue, Boolean(state.isStreamActive), true, state.currentTime || 0);
          } else if (state.tracks && state.tracks.length > 0) {
            playTrack(state.tracks[0], state.tracks, false, true, 0);
          }
        } else {
          audio.play().catch(e => {
            console.warn('[Sentinel Connect] Ошибка запуска аудио при toggle:', e);
            if (state.currentTrack) {
              playTrack(state.currentTrack, state.queue, Boolean(state.isStreamActive), true, state.currentTime || 0);
            }
          });
        }
        updateState('isPlaying', true);
        updatePlayButtonsUI(true);
        setToast('Воспроизведение запущено удаленно');
      }
      break;
    }

    case 'NEXT':
      nextTrack();
      setToast('Следующий трек (удаленно)');
      break;

    case 'PREV':
      prevTrack();
      setToast('Предыдущий трек (удаленно)');
      break;

    case 'SEEK': {
      const posSec = (payload.position_seconds !== undefined)
        ? Number(payload.position_seconds)
        : ((payload.position_ms !== undefined) ? Number(payload.position_ms) / 1000.0 : 0);
      seekTime(posSec);
      break;
    }

    case 'SET_VOLUME':
      if (payload.volume !== undefined) {
        setVolume(Number(payload.volume));
      }
      break;

    case 'MUTE':
      if (payload.muted !== undefined || payload.is_muted !== undefined) {
        const targetMuted = payload.muted !== undefined ? Boolean(payload.muted) : Boolean(payload.is_muted);
        updateState('isMuted', targetMuted);
        updateVolumeControlsUI(state.volume, targetMuted);
        if (!state.selectedRemoteDevice) {
          try {
            localStorage.setItem('sentinel_muted', targetMuted ? 'true' : 'false');
          } catch (_) {}
          applyLocalAudioGain(state.volume, targetMuted);
        }
      } else {
        toggleMute();
      }
      break;

    case 'PREPARE_TRACK':
    case 'TRANSFER_PLAYBACK':
    case 'PLAY_TRACK': {
      if (payload.track) {
        const track = { ...payload.track };
        const cid = payload.candidate_id || payload.candidateId;
        if (cid && !track.candidate_id && !track.candidateId) track.candidate_id = cid;
        const isPrev = payload.is_preview ?? payload.isPreview;
        if (isPrev !== undefined && track.is_preview === undefined && track.isPreview === undefined) track.is_preview = isPrev;
        const cov = payload.cover_url || payload.coverUrl;
        if (cov && !track.cover_url && !track.coverUrl) track.cover_url = cov;

        const isTransfer = (command === 'PREPARE_TRACK' || command === 'TRANSFER_PLAYBACK');
        const autoPlay = payload.auto_play !== undefined
          ? Boolean(payload.auto_play)
          : !isTransfer;
        const posSec = (payload.position_seconds !== undefined)
          ? Number(payload.position_seconds)
          : ((payload.position_ms !== undefined) ? Number(payload.position_ms) / 1000.0 : 0);

        const isRemoteFlow = Boolean(payload.is_flow ?? payload.is_stream ?? state.isStreamActive);
        playTrack(track, payload.queue || null, isRemoteFlow, autoPlay, posSec);
        setToast(autoPlay
          ? `Удаленный запуск: ${track.artist || ''} - ${track.title || ''}`
          : `Передано на ПК: ${track.artist || ''} - ${track.title || ''}`);
      }
      break;
    }

    case 'SHUFFLE':
      if (payload.is_shuffle !== undefined) {
        setShuffle(Boolean(payload.is_shuffle));
      } else {
        toggleShuffle();
      }
      break;

    case 'REPEAT':
      if (payload.repeat_mode) {
        setRepeatMode(payload.repeat_mode);
      } else {
        toggleRepeat();
      }
      break;

    case 'SET_LIMITER':
      if (payload.loudness_enabled !== undefined) {
        const targetState = Boolean(payload.loudness_enabled);
        if (targetState !== Boolean(state.isLoudnessNormalization)) {
          toggleLoudnessNormalization();
        }
      }
      break;

    case 'SET_QUEUE': {
      if (Array.isArray(payload.queue)) {
        updateState('queue', payload.queue);
        if (payload.queue_index !== undefined && payload.queue_index !== null) {
          updateState('queueIndex', Number(payload.queue_index) || 0);
        }
        window.dispatchEvent(new CustomEvent('queue:updated'));
      }
      break;
    }

    case 'START_FLOW': {
      if (payload.mood) updateState('streamMood', payload.mood);
      if (payload.discovery_ratio !== undefined) updateState('discoveryRatio', Number(payload.discovery_ratio));
      window.dispatchEvent(new CustomEvent('stream:remote-start', { detail: payload || {} }));
      break;
    }
  }
}

export function shuffleListWithFirst(firstTrack, list) {
  if (!Array.isArray(list) || list.length <= 1) return list ? [...list] : [];
  const others = list.filter(t => t.id !== firstTrack.id);
  for (let i = others.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [others[i], others[j]] = [others[j], others[i]];
  }
  return [firstTrack, ...others];
}

let isInitializingShuffle = false;

/**
 * Инициализирует очередь перемешивания случайными треками со всего сервера (всей фонотеки).
 * Запускается асинхронно при старте трека с включенным режимом Shuffle,
 * гарантируя, что перемешивается вся коллекция, сохраняя при этом историю прослушанных треков.
 */
export async function initServerShuffleQueue(seedTrack) {
  if (!seedTrack || !state.isShuffle || state.activePlaylist || state.isStreamActive) return;

  const curIdx = Array.isArray(state.queue) ? state.queue.findIndex(t => t.id === seedTrack.id) : -1;

  // Если трек уже присутствует в текущей очереди:
  if (curIdx >= 0 && state.queue.length > 1) {
    const remainingUpcoming = state.queue.length - (curIdx + 1);
    // Если впереди достаточно треков, сохраняем очередь и историю (0..curIdx) без изменений!
    if (remainingUpcoming >= 10) {
      return;
    }

    if (isInitializingShuffle) return;
    isInitializingShuffle = true;
    try {
      const existingIds = state.queue.map(t => t.id);
      const mood = state.streamMood && state.streamMood !== 'default' && state.streamMood !== 'all' ? state.streamMood : null;
      const serverTracks = await fetchShuffleTracks(30, mood, existingIds.slice(-100));
      if (serverTracks && serverTracks.length > 0 && state.isShuffle && !state.activePlaylist && !state.isStreamActive) {
        const existingSet = new Set(existingIds);
        const filtered = serverTracks.filter(t => !existingSet.has(t.id));
        if (filtered.length > 0) {
          const updatedQueue = [...state.queue, ...filtered];
          updateState('queue', updatedQueue);
          updateState('queueIndex', curIdx);
          savePlaybackSession(true);
          window.dispatchEvent(new CustomEvent('queue:updated'));
          if (state.selectedRemoteDevice) {
            emitRemoteCommand(state.selectedRemoteDevice.id, 'SET_QUEUE', {
              queue: updatedQueue.slice(Math.max(0, curIdx - 10), curIdx + 40),
              track_id: seedTrack.id
            });
          }
        }
      }
    } catch (err) {
      console.warn('[Shuffle] Ошибка дозагрузки треков в shuffle очередь:', err);
    } finally {
      isInitializingShuffle = false;
    }
    return;
  }

  // Если трека нет в очереди (запуск нового трека из поиска или медиатеки с включенным shuffle):
  if (isInitializingShuffle) return;
  isInitializingShuffle = true;

  try {
    const mood = state.streamMood && state.streamMood !== 'default' && state.streamMood !== 'all' ? state.streamMood : null;
    const serverTracks = await fetchShuffleTracks(50, mood, [seedTrack.id]);
    if (serverTracks && serverTracks.length > 0 && state.isShuffle && state.currentTrack && state.currentTrack.id === seedTrack.id && !state.activePlaylist && !state.isStreamActive) {
      const filtered = serverTracks.filter(t => t.id !== seedTrack.id);

      // Если в истории есть ранее игравшие треки, подставляем их перед seedTrack,
      // чтобы пользователь мог сразу нажать "Предыдущий трек" и вернуться к ним!
      const pastTracks = (Array.isArray(state.history) && state.history.length > 0)
        ? state.history.slice(0, 10).reverse()
        : [];

      const newQueue = [...pastTracks, seedTrack, ...filtered];
      const newQueueIndex = pastTracks.length;
      updateState('queue', newQueue);
      updateState('queueIndex', newQueueIndex);
      savePlaybackSession(true);
      window.dispatchEvent(new CustomEvent('queue:updated'));
      console.log(`[Shuffle] Очередь случайного порядка инициализирована со всего сервера (${filtered.length} новых треков, история: ${pastTracks.length})`);

      // Синхронизируем новую случайную очередь со всем сервером на удаленном устройстве (колонке/смартфоне)
      if (state.selectedRemoteDevice) {
        emitRemoteCommand(state.selectedRemoteDevice.id, 'SET_QUEUE', {
          queue: newQueue.slice(Math.max(0, newQueueIndex - 10), newQueueIndex + 40),
          track_id: seedTrack.id
        });
      }
    }
  } catch (err) {
    console.warn('[Shuffle] Ошибка загрузки серверного микса всей фонотеки:', err);
  } finally {
    isInitializingShuffle = false;
  }
}

export async function playTrack(track, queueList = null, isStream = false, autoPlay = true, startPosition = 0, isNavigatingBack = false, options = {}) {
  if (!track) return;
  const reqId = ++activePlayRequestId;
  if (options && options.sessionTimestamp) {
    preservedSessionTimestamp = options.sessionTimestamp;
    preservedSessionUntil = Date.now() + 3000;
  } else {
    preservedSessionTimestamp = null;
    preservedSessionUntil = 0;
  }

  // 1. Всегда сохраняем предыдущий трек в историю (если не возвращаемся назад по истории)
  if (!isNavigatingBack && state.currentTrack && state.currentTrack.id !== track.id) {
    const currentHist = Array.isArray(state.history) ? state.history : [];
    if (currentHist.length === 0 || currentHist[0].id !== state.currentTrack.id) {
      if (!state.currentTrack.is_preview && !state.currentTrack.is_candidate) {
        updateState('history', [state.currentTrack, ...currentHist].slice(0, 50));
      }
    }
  }

  // Если активно удаленное устройство Sentinel Connect (колонка или смартфон)
  if (state.selectedRemoteDevice) {
    const targetId = state.selectedRemoteDevice.id;
    let effectiveQueue = queueList || state.queue || [track];
    // Перемешиваем очередь только если передан новый явный список треков (например, запуск плейлиста или альбома в shuffle)
    if (queueList && state.isShuffle && effectiveQueue.length > 1) {
      effectiveQueue = shuffleListWithFirst(track, effectiveQueue);
    }
    const effectiveIdx = effectiveQueue.findIndex(t => t.id === track.id);
    const resolvedIdx = effectiveIdx >= 0 ? effectiveIdx : 0;
    updateState('queueIndex', resolvedIdx);

    emitRemoteCommand(targetId, 'PLAY_TRACK', {
      track,
      queue: effectiveQueue.slice(Math.max(0, resolvedIdx - 10), resolvedIdx + 40),
      auto_play: autoPlay,
      position_seconds: startPosition || 0,
      position_ms: Math.round((startPosition || 0) * 1000)
    });
    updateState('currentTrack', track);
    updateState('queue', effectiveQueue);
    updateState('isPlaying', autoPlay);
    updateState('currentTime', startPosition || 0);
    if (track.duration) updateState('duration', track.duration);
    updateTrackInfoUI(track);
    updatePlayButtonsUI(autoPlay);
    updateTimelineUI();
    if (audio && !audio.paused) audio.pause();
    window.dispatchEvent(new CustomEvent('track:changed', { detail: track }));
    window.dispatchEvent(new CustomEvent('queue:updated'));

    // Если режим Shuffle включен и мы в общей фонотеке/поиске (не в плейлисте и не в стриме):
    // наполняем очередь случайными треками со всего сервера для удаленного устройства!
    if (state.isShuffle && !state.activePlaylist && !isStream) {
      initServerShuffleQueue(track);
    }
    return;
  }

  if (track.is_preview || track.is_candidate) {
    // Для трека предпрослушивания: не изменяем основную очередь медиатеки,
    // но если очередь пуста — устанавливаем трек
    if (!state.queue || state.queue.length === 0) {
      updateState('queue', [track]);
      updateState('queueIndex', 0);
    }
  } else if (queueList) {
    const hasTrack = queueList.some(t => t.id === track.id);
    const effectiveQueue = hasTrack ? queueList : [track, ...queueList];
    if (state.isShuffle) {
      if (effectiveQueue.length > 1) {
        const shuffledQueue = shuffleListWithFirst(track, effectiveQueue);
        updateState('queue', shuffledQueue);
        updateState('queueIndex', 0);
      } else {
        updateState('queue', effectiveQueue);
        updateState('queueIndex', 0);
      }

      // Если режим Shuffle включен и мы в общей фонотеке (не в плейлисте и не в стриме):
      // наполняем очередь случайными треками со всего сервера (всей медиатеки)!
      if (!state.activePlaylist && !isStream) {
        initServerShuffleQueue(track);
      }
    } else {
      updateState('queue', effectiveQueue);
      const idx = effectiveQueue.findIndex(t => t.id === track.id);
      updateState('queueIndex', idx >= 0 ? idx : 0);
    }
  } else if (isStream && !isNavigatingBack) {
    // В режиме Потока изолируем очередь от основной медиатеки!
    const q = (state.isStreamActive && Array.isArray(state.queue)) ? state.queue : [];
    if (q.length === 0 || q[q.length - 1].id !== track.id) {
      const newQ = [...q, track];
      updateState('queue', newQ);
      updateState('queueIndex', newQ.length - 1);
    }
    updateState('activePlaylist', null);
  } else if (state.queue.length > 0) {
    const idx = state.queue.findIndex(t => t.id === track.id);
    if (idx >= 0) {
      updateState('queueIndex', idx);
    } else {
      // Трек не в текущей очереди: вставляем после текущего
      const newQ = [...state.queue];
      const insertAt = Math.max(0, state.queueIndex + 1);
      newQ.splice(insertAt, 0, track);
      updateState('queue', newQ);
      updateState('queueIndex', insertAt);
    }
    if (state.isShuffle && !state.activePlaylist && !isStream) {
      initServerShuffleQueue(track);
    }
  } else {
    updateState('queue', [track]);
    updateState('queueIndex', 0);
    if (state.isShuffle && !state.activePlaylist && !isStream) {
      initServerShuffleQueue(track);
    }
  }

  playbackRetryCount = 0;
  isRetryingPlayback = false;

  updateState('currentTrack', track);
  updateState('lyrics', []);
  updateState('activeLyricIndex', -1);
  updateState('isStreamActive', isStream);
  updateState('currentTime', startPosition || 0);
  if (track.duration) {
    updateState('duration', track.duration);
  }
  if (!autoPlay && audio && !audio.paused) {
    audio.pause();
  }
  updateState('isPlaying', Boolean(autoPlay));
  updatePlayButtonsUI(Boolean(autoPlay));

  // Сохраняем историю сессии Потока для защиты от повторов
  if (isStream && track && track.id > 0) {
    const recents = Array.isArray(state.recentStreamIds) ? [...state.recentStreamIds] : [];
    if (!recents.includes(track.id)) {
      recents.push(track.id);
      updateState('recentStreamIds', recents.slice(-50));
    }
  }

  if (getAuthToken() && isMediaTokenStale()) {
    await ensureMediaToken(true);
  }
  if (reqId !== activePlayRequestId) return;
  const cid = track.candidate_id || track.candidateId;
  const isPreview = Boolean(
    track.is_preview ||
    track.isPreview ||
    track.is_candidate ||
    track.isCandidate ||
    track.preview_url ||
    (cid != null && String(cid).length > 0) ||
    (typeof track.id === 'number' && track.id < 0) ||
    (typeof track.id === 'string' && track.id.startsWith('candidate_')) ||
    (track.file_path && track.file_path.startsWith('http'))
  );
  let streamUrl;
  if (cid) {
    streamUrl = buildPreviewUrl(cid);
  } else if (isPreview && (track.preview_url || track.stream_url || (track.file_path && track.file_path.startsWith('http')))) {
    streamUrl = track.preview_url || track.stream_url || track.file_path;
  } else {
    streamUrl = buildStreamUrl(track.id);
  }

  // Внешние CDN preview_url без ACAO ломаются при audio.crossOrigin = 'anonymous'
  const isExternalUrl = Boolean(streamUrl && /^https?:\/\//i.test(streamUrl) && !streamUrl.startsWith(getApiBase()));
  audio.crossOrigin = isExternalUrl ? null : 'anonymous';
  audio.src = streamUrl;

  if (startPosition > 0) {
    const applySeek = () => {
      if (reqId !== activePlayRequestId) return;
      try {
        audio.currentTime = startPosition;
        updateState('currentTime', startPosition);
        updateTimelineUI();
      } catch (e) {
        console.warn('[Player] Ошибка установки позиции воспроизведения:', e);
      }
    };
    if (audio.readyState >= 1) {
      applySeek();
    } else {
      audio.addEventListener('loadedmetadata', applySeek, { once: true });
    }
  }

  if (autoPlay) {
    audio.play().catch(e => {
      console.warn('Автовоспроизведение заблокировано браузером', e);
      if (reqId === activePlayRequestId) {
        updateState('isPlaying', false);
        updatePlayButtonsUI(false);
      }
    });
    updateState('isPlaying', true);
    updatePlayButtonsUI(true);
  } else {
    audio.pause();
    updateState('isPlaying', false);
    updatePlayButtonsUI(false);
  }

  applyTrackLoudnessGain(track);

  if (track.is_discovery) {
    const reason = track.discovery_reason ? ` • ${track.discovery_reason}` : '';
    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: `Новое открытие: ${track.artist} - ${track.title}${reason}`
    }));
  }

  updateTrackInfoUI(track);
  updateTimelineUI();
  setupMediaSession(track);

  // Оповещения об изменении трека и обновлении очереди
  window.dispatchEvent(new CustomEvent('track:changed', { detail: track }));
  window.dispatchEvent(new CustomEvent('queue:updated'));
  savePlaybackSession(true, options?.sessionTimestamp || null);
}

export function togglePlay() {
  if (state.selectedRemoteDevice) {
    emitRemoteCommand(state.selectedRemoteDevice.id, 'TOGGLE_PLAY');
    const nextState = !state.isPlaying;
    updateState('isPlaying', nextState);
    updatePlayButtonsUI(nextState);
    if (audio && !audio.paused) audio.pause();
    return;
  }
  if (!hasPlayableAudioSource()) {
    if (state.currentTrack) {
      playTrack(state.currentTrack, state.queue, Boolean(state.isStreamActive), true, state.currentTime || 0);
    } else if (state.tracks && state.tracks.length > 0) {
      playTrack(state.tracks[0], state.tracks);
    }
    return;
  }
  if (audio.paused) {
    audio.play().catch((e) => {
      console.warn('[Player] Ошибка запуска воспроизведения:', e);
      if (state.currentTrack) {
        playTrack(state.currentTrack, state.queue, Boolean(state.isStreamActive), true, state.currentTime || 0);
      }
    });
  } else {
    audio.pause();
  }
}

export function pauseTrack() {
  if (state.selectedRemoteDevice) {
    emitRemoteCommand(state.selectedRemoteDevice.id, 'PAUSE');
    updateState('isPlaying', false);
    updatePlayButtonsUI(false);
    return;
  }
  if (audio && !audio.paused) {
    audio.pause();
  }
}

export function resumeTrack() {
  if (state.selectedRemoteDevice) {
    emitRemoteCommand(state.selectedRemoteDevice.id, 'PLAY');
    updateState('isPlaying', true);
    updatePlayButtonsUI(true);
    return;
  }
  if (!hasPlayableAudioSource()) {
    if (state.currentTrack) {
      playTrack(state.currentTrack, state.queue, Boolean(state.isStreamActive), true, state.currentTime || 0);
    } else if (state.tracks && state.tracks.length > 0) {
      playTrack(state.tracks[0], state.tracks);
    }
    return;
  }
  if (audio && audio.paused) {
    audio.play().catch(e => {
      console.warn('[Player] Ошибка возобновления воспроизведения:', e);
    });
  }
}

export async function nextTrack() {
  if (state.selectedRemoteDevice) {
    emitRemoteCommand(state.selectedRemoteDevice.id, 'NEXT');
    return;
  }
  if (state.isStreamActive) {
    window.dispatchEvent(new CustomEvent('stream:request-next'));
    return;
  }

  // Если играл трек предпрослушивания — возвращаемся к текущей очереди медиатеки без перетасовки
  if (state.currentTrack && (state.currentTrack.is_preview || state.currentTrack.is_candidate)) {
    if (state.queue && state.queue.length > 0) {
      const targetIdx = (typeof state.queueIndex === 'number' && state.queueIndex >= 0 && state.queueIndex < state.queue.length) ? state.queueIndex : 0;
      playTrack(state.queue[targetIdx], null, Boolean(state.isStreamActive));
      return;
    }
  }

  if (state.queue.length === 0) return;

  // Динамическая серверная подгрузка для бесконечного воспроизведения Shuffle
  if (state.isShuffle && !state.activePlaylist && state.queueIndex >= state.queue.length - 3) {
    try {
      const existingIds = state.queue.map(t => t.id);
      const mood = state.streamMood && state.streamMood !== 'default' && state.streamMood !== 'all' ? state.streamMood : null;
      const more = await fetchShuffleTracks(30, mood, existingIds.slice(-100));
      if (more && more.length > 0) {
        const existingSet = new Set(existingIds);
        const filtered = more.filter(t => !existingSet.has(t.id));
        if (filtered.length > 0) {
          updateState('queue', [...state.queue, ...filtered]);
        }
      }
    } catch (e) {
      console.warn('Ошибка автоподгрузки shuffle очереди:', e);
    }
  }

  let nextIdx = state.queueIndex + 1;
  if (nextIdx >= state.queue.length) {
    if (state.repeatMode === 'all') {
      if (state.isShuffle && state.queue.length > 1) {
        const reShuffled = shuffleListWithFirst(state.queue[0], state.queue);
        updateState('queue', reShuffled);
      }
      nextIdx = 0;
    } else {
      return;
    }
  }

  updateState('queueIndex', nextIdx);
  playTrack(state.queue[nextIdx]);
}

export function prevTrack() {
  if (state.selectedRemoteDevice) {
    if (state.currentTime > 3) {
      updateState('currentTime', 0);
      updateTimelineUI();
      emitRemoteCommand(state.selectedRemoteDevice.id, 'SEEK', { position_ms: 0, position_seconds: 0 });
      return;
    }
    emitRemoteCommand(state.selectedRemoteDevice.id, 'PREV');
    return;
  }
  if (audio && audio.currentTime > 3) {
    audio.currentTime = 0;
    return;
  }

  // Если играл трек предпрослушивания — возвращаемся к текущей очереди медиатеки без перетасовки
  if (state.currentTrack && (state.currentTrack.is_preview || state.currentTrack.is_candidate)) {
    if (state.queue && state.queue.length > 0) {
      const targetIdx = (typeof state.queueIndex === 'number' && state.queueIndex >= 0 && state.queueIndex < state.queue.length) ? state.queueIndex : 0;
      playTrack(state.queue[targetIdx], null, Boolean(state.isStreamActive));
      return;
    }
  }

  if (state.queue.length === 0) return;

  let prevIdx = state.queueIndex - 1;
  if (prevIdx < 0) {
    if (state.history && state.history.length > 0) {
      const prevTrackFromHistory = state.history[0];
      updateState('history', state.history.slice(1));
      const newQueue = [prevTrackFromHistory, ...state.queue];
      updateState('queue', newQueue);
      updateState('queueIndex', 0);
      playTrack(prevTrackFromHistory, null, Boolean(state.isStreamActive), true, 0, true);
      return;
    }
    // В режиме Shuffle не прыгаем в случайный конец очереди при отсутствии истории
    if (state.isShuffle) {
      if (audio) audio.currentTime = 0;
      return;
    }
    prevIdx = state.repeatMode === 'all' ? state.queue.length - 1 : 0;
  }

  updateState('queueIndex', prevIdx);
  playTrack(state.queue[prevIdx], null, Boolean(state.isStreamActive), true, 0, true);
}

let timelineDragging = false;
let lastRemoteVolumeSyncAt = 0;

export function isTimelineDragging() {
  return timelineDragging;
}

export function setTimelineDragging(active) {
  timelineDragging = Boolean(active);
}

export function previewTimelinePercentage(pct) {
  const clamped = Math.max(0, Math.min(1, Number(pct) || 0));
  const isRemote = Boolean(state.selectedRemoteDevice);
  const durSec = (!isRemote && audio && !isNaN(audio.duration) && audio.duration > 0)
    ? audio.duration
    : (state.duration || (state.currentTrack ? state.currentTrack.duration : 0));

  const pctStr = `${clamped * 100}%`;
  const fill = ui.el('player.timelineFill');
  if (fill) fill.style.width = pctStr;
  const expFill = ui.el('expandedPlayer.timelineFill');
  if (expFill) expFill.style.width = pctStr;

  if (durSec > 0) {
    const previewTime = formatTime(clamped * durSec);
    const cur = ui.el('player.timeCurrent');
    if (cur) cur.textContent = previewTime;
    const expCur = ui.el('expandedPlayer.timeCurrent');
    if (expCur) expCur.textContent = previewTime;
  }
}

export function seekPercentage(pct) {
  const isRemote = Boolean(state.selectedRemoteDevice);
  const durSec = (!isRemote && audio && !isNaN(audio.duration) && audio.duration > 0)
    ? audio.duration
    : (state.duration || (state.currentTrack ? state.currentTrack.duration : 0));
  if (!durSec || durSec <= 0) return;
  const target = Math.max(0, Math.min(1, pct)) * durSec;
  seekTime(target);
}

export function seekTime(seconds) {
  const target = Math.max(0, Number(seconds) || 0);
  updateState('currentTime', target);
  updateTimelineUI();
  if (state.selectedRemoteDevice) {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('remote:local-seek', { detail: { seconds: target } }));
    }
    emitRemoteCommand(state.selectedRemoteDevice.id, 'SEEK', {
      position_seconds: target,
      position_ms: Math.round(target * 1000)
    });
    return;
  }
  if (audio) {
    try {
      audio.currentTime = target;
    } catch (_) {}
  }
}

function updateVolumeControlsUI(volume, isMuted) {
  const raw = Number(volume);
  const v = Number.isFinite(raw) ? Math.max(0, Math.min(1, raw)) : 0;
  const muted = Boolean(isMuted) || v === 0;
  const pctInt = muted ? 0 : Math.round(v * 100);
  const width = muted ? '0%' : `${v * 100}%`;
  const pctLabel = `${pctInt}%`;
  const ariaText = muted ? 'Без звука' : pctLabel;

  const fill = ui.el('player.volumeFill');
  if (fill) fill.style.width = width;
  const expFill = ui.el('expandedPlayer.volumeFill');
  if (expFill) expFill.style.width = width;

  const slider = ui.el('player.volumeSlider');
  if (slider) {
    if (typeof slider.setAttribute === 'function') {
      slider.setAttribute('aria-valuenow', String(pctInt));
      slider.setAttribute('aria-valuetext', ariaText);
    }
    if (slider.dataset) slider.dataset.volumePct = pctLabel;
  }

  const expSlider = ui.el('expandedPlayer.volumeBar');
  if (expSlider) {
    if (typeof expSlider.setAttribute === 'function') {
      expSlider.setAttribute('aria-valuenow', String(pctInt));
      expSlider.setAttribute('aria-valuetext', ariaText);
    }
    if (expSlider.dataset) expSlider.dataset.volumePct = pctLabel;
  }

  const volTextEl = typeof document !== 'undefined' ? document.getElementById('volumePercentLabel') : null;
  if (volTextEl) {
    volTextEl.textContent = pctLabel;
    if (volTextEl.classList) volTextEl.classList.toggle('is-muted', muted);
  }
  const expVolTextEl = typeof document !== 'undefined' ? document.getElementById('expandedVolumePercentLabel') : null;
  if (expVolTextEl) {
    expVolTextEl.textContent = pctLabel;
    if (expVolTextEl.classList) expVolTextEl.classList.toggle('is-muted', muted);
  }

  const btnVol = ui.el('player.volumeBtn');
  if (btnVol) btnVol.innerHTML = muted ? icon('volumeMute', { size: 18 }) : icon('volume', { size: 18 });
  const btnExpVol = ui.el('expandedPlayer.volumeBtn');
  if (btnExpVol) btnExpVol.innerHTML = muted ? icon('volumeMute', { size: 18 }) : icon('volume', { size: 18 });
}

function updateShuffleControlsUI(isShuffle) {
  ui.toggleClass('player.shuffleBtn', 'active', Boolean(isShuffle));
  ui.toggleClass('expandedPlayer.shuffleBtn', 'active', Boolean(isShuffle));
}

function updateRepeatControlsUI(mode) {
  const valid = ['off', 'all', 'one'].includes(mode) ? mode : 'off';
  const btn = ui.el('player.repeatBtn');
  if (btn) {
    btn.classList.toggle('active', valid !== 'off');
    btn.innerHTML = valid === 'one' ? icon('repeatOne', { size: 17 }) : icon('repeat', { size: 17 });
  }
  const expBtn = ui.el('expandedPlayer.repeatBtn');
  if (expBtn) {
    expBtn.classList.toggle('active', valid !== 'off');
    expBtn.innerHTML = valid === 'one' ? icon('repeatOne', { size: 20 }) : icon('repeat', { size: 20 });
  }
}

function applyLocalAudioGain(volume, isMuted) {
  if (masterGainNode && audioCtx) {
    if (audio) audio.volume = 1.0;
    try {
      masterGainNode.gain.setTargetAtTime(isMuted ? 0 : volume, audioCtx.currentTime, 0.02);
    } catch (e) {
      masterGainNode.gain.value = isMuted ? 0 : volume;
    }
  } else if (audio) {
    const gainDb = typeof state.currentTrackGain === 'number' ? state.currentTrackGain : 0.0;
    const linearGain = state.isLoudnessNormalization ? Math.pow(10, gainDb / 20.0) : 1.0;
    audio.volume = isMuted ? 0 : Math.max(0, Math.min(1.0, volume * linearGain));
  }
  if (audio) {
    audio.muted = Boolean(isMuted);
  }
}

function restoreLocalPlaybackPreferences() {
  const rawVol = parseFloat(localStorage.getItem('sentinel_volume'));
  const savedVol = !isNaN(rawVol) ? Math.max(0, Math.min(1, rawVol)) : 0.8;
  const savedMuted = localStorage.getItem('sentinel_muted') === 'true';
  const rawRepeat = localStorage.getItem('sentinel_repeat_mode') || 'off';
  const savedRepeat = ['off', 'all', 'one'].includes(rawRepeat) ? rawRepeat : 'off';

  updateState('volume', savedVol);
  updateState('isMuted', savedMuted);
  updateState('repeatMode', savedRepeat);
  const savedLoudness = localStorage.getItem('sentinel_loudness_norm') === 'true';
  updateState('isLoudnessNormalization', savedLoudness);
  applyTrackLoudnessGain(state.currentTrack);
  applyLocalAudioGain(savedVol, savedMuted);
  updateVolumeControlsUI(savedVol, savedMuted);
  updateRepeatControlsUI(savedRepeat);
  updateLoudnessBadgeUI();
}

export function setVolume(val, options = {}) {
  const { commitRemote = true } = options;
  const num = Number(val);
  const v = Number.isFinite(num) ? Math.max(0, Math.min(1, num)) : 0;
  updateState('volume', v);
  if (v > 0 && state.isMuted) {
    updateState('isMuted', false);
    if (!state.selectedRemoteDevice) {
      try { localStorage.setItem('sentinel_muted', 'false'); } catch (_) {}
    }
  }
  updateVolumeControlsUI(v, Boolean(state.isMuted));
  if (state.selectedRemoteDevice) {
    const now = Date.now();
    if (commitRemote || now - lastRemoteVolumeSyncAt >= 90) {
      lastRemoteVolumeSyncAt = now;
      emitRemoteCommand(state.selectedRemoteDevice.id, 'SET_VOLUME', { volume: v });
    }
    return;
  }
  try {
    localStorage.setItem('sentinel_volume', v.toString());
  } catch (_) {}
  ensureAudioGraph();
  applyLocalAudioGain(v, Boolean(state.isMuted));
}

export function toggleMute() {
  const nextMuted = !state.isMuted;
  updateState('isMuted', nextMuted);
  updateVolumeControlsUI(state.volume, nextMuted);
  if (state.selectedRemoteDevice) {
    emitRemoteCommand(state.selectedRemoteDevice.id, 'MUTE', { muted: nextMuted, is_muted: nextMuted });
    return;
  }
  try {
    localStorage.setItem('sentinel_muted', nextMuted ? 'true' : 'false');
  } catch (_) {}
  ensureAudioGraph();
  applyLocalAudioGain(state.volume, nextMuted);
}

export async function setShuffle(enabled) {
  const target = Boolean(enabled);
  if (state.isShuffle === target) return;
  await toggleShuffle();
}

export async function toggleShuffle() {
  if (state.selectedRemoteDevice) {
    const next = !state.isShuffle;
    updateState('isShuffle', next);
    updateShuffleControlsUI(next);
    emitRemoteCommand(state.selectedRemoteDevice.id, 'SHUFFLE', { is_shuffle: next });
    return;
  }
  const next = !state.isShuffle;
  updateState('isShuffle', next);
  updateShuffleControlsUI(next);
  savePlaybackSession(true);

  if (next) {
    window.dispatchEvent(new CustomEvent('app:toast', { detail: 'Случайный порядок включен' }));
    if (state.currentTrack && state.queue && state.queue.length > 1) {
      const curIdx = state.queue.findIndex(t => t.id === state.currentTrack.id);
      if (curIdx >= 0) {
        // Сохраняем историю воспроизведения (все треки от 0 до текущего включительно)
        const pastAndCurrent = state.queue.slice(0, curIdx + 1);
        const upcoming = state.queue.slice(curIdx + 1);
        for (let i = upcoming.length - 1; i > 0; i--) {
          const j = Math.floor(Math.random() * (i + 1));
          [upcoming[i], upcoming[j]] = [upcoming[j], upcoming[i]];
        }
        const newQueue = [...pastAndCurrent, ...upcoming];
        updateState('queue', newQueue);
        updateState('queueIndex', curIdx);
      } else {
        const shuffled = shuffleListWithFirst(state.currentTrack, state.queue);
        updateState('queue', shuffled);
        updateState('queueIndex', 0);
      }
      savePlaybackSession(true);
      if (!state.activePlaylist && !state.isStreamActive) {
        initServerShuffleQueue(state.currentTrack);
      }
    } else if (!state.activePlaylist && !state.isStreamActive) {
      if (state.currentTrack) {
        initServerShuffleQueue(state.currentTrack);
      } else if (!state.isPlaying) {
        await playShuffleTracks();
      }
    }
  } else {
    window.dispatchEvent(new CustomEvent('app:toast', { detail: 'Случайный порядок выключен' }));
  }
}

export async function playShuffleTracks(mood = null) {
  try {
    const shuffled = await fetchShuffleTracks(50, mood);
    if (!shuffled || shuffled.length === 0) return;

    updateState('isShuffle', true);
    ui.toggleClass('player.shuffleBtn', 'active', true);

    playTrack(shuffled[0], shuffled, false);
    const moodNameMap = { energy: 'бодрых треков', chill: 'спокойных треков', happy: 'радостных треков', sad: 'грустных треков' };
    const label = mood && moodNameMap[mood] ? `Запущен случайный микс ${moodNameMap[mood]}` : 'Запущен случайный микс всей фонотеки';
    window.dispatchEvent(new CustomEvent('app:toast', { detail: label }));
  } catch (err) {
    console.error('Ошибка запуска серверного шаффла:', err);
  }
}

export function setRepeatMode(mode) {
  const valid = ['off', 'all', 'one'].includes(mode) ? mode : 'off';
  updateState('repeatMode', valid);
  updateRepeatControlsUI(valid);
  if (state.selectedRemoteDevice) {
    emitRemoteCommand(state.selectedRemoteDevice.id, 'REPEAT', { repeat_mode: valid, mode: valid });
    return;
  }
  try {
    localStorage.setItem('sentinel_repeat_mode', valid);
  } catch (_) {}
  savePlaybackSession(true);
}

export function toggleRepeat() {
  const modes = ['off', 'all', 'one'];
  const cur = modes.indexOf(state.repeatMode);
  const next = modes[(cur + 1) % modes.length];
  setRepeatMode(next);
}

function onTrackEnded() {
  if (state.repeatMode === 'one') {
    audio.currentTime = 0;
    audio.play();
  } else if (state.isStreamActive) {
    // В режиме Потока по окончании любого трека (включая демо-превью из интернета) переходим к следующему
    nextTrack();
  } else if (state.currentTrack && (state.currentTrack.is_preview || state.currentTrack.is_candidate)) {
    audio.currentTime = 0;
    updateState('isPlaying', false);
    updateState('currentTime', 0);
    updatePlayButtonsUI(false);
    updateTimelineUI();
    window.dispatchEvent(new CustomEvent('playback:pause', { detail: state.currentTrack }));
    window.dispatchEvent(new CustomEvent('playback:state', { detail: { isPlaying: false, track: state.currentTrack } }));
  } else {
    nextTrack();
  }
}

export function formatTime(seconds) {
  if (!seconds || isNaN(seconds)) return '0:00';
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s < 10 ? '0' : ''}${s}`;
}

export function updateTimelineUI() {
  if (timelineDragging) return;
  const cur = ui.el('player.timeCurrent');
  const dur = ui.el('player.timeTotal');
  const fill = ui.el('player.timelineFill');

  const isRemote = Boolean(state.selectedRemoteDevice);
  const curSec = (!isRemote && audio && !isNaN(audio.currentTime) && audio.currentTime > 0) ? audio.currentTime : (state.currentTime || 0);
  const durSec = (!isRemote && audio && !isNaN(audio.duration) && audio.duration > 0) ? audio.duration : (state.duration || (state.currentTrack ? state.currentTrack.duration : 0));

  if (cur) cur.textContent = formatTime(curSec);
  if (dur && durSec > 0) dur.textContent = formatTime(durSec);
  if (fill && durSec > 0) {
    const pct = (curSec / durSec) * 100;
    fill.style.width = `${Math.min(100, Math.max(0, pct))}%`;
  }
}

export function updatePlayButtonsUI(isPlaying) {
  const mainBtn = ui.el('player.playBtn');
  if (mainBtn) mainBtn.innerHTML = isPlaying ? icon('pause', { size: 18 }) : icon('play', { size: 18 });

  // Сфера и виджет Потока должны отражать паузу/воспроизведение ТОЛЬКО если активен сам Поток!
  const isStreamPlaying = isPlaying && !!state.isStreamActive;

  const streamLargeIcon = ui.el('streamView.orbIcon');
  if (streamLargeIcon) {
    streamLargeIcon.innerHTML = isStreamPlaying ? icon('pause', { size: 38 }) : icon('play', { size: 38 });
  }

  const streamOrbLargeBtn = ui.el('streamView.orbBtn');
  if (streamOrbLargeBtn) {
    if (isStreamPlaying) {
      streamOrbLargeBtn.title = 'Приостановить Поток (Пробел)';
    } else if (state.currentTrack) {
      streamOrbLargeBtn.title = `Запустить Поток на основе «${state.currentTrack.title}»`;
    } else {
      streamOrbLargeBtn.title = 'Включить Поток (Пробел)';
    }
  }

  ui.toggleClass('streamView.orbStage', 'playing', isStreamPlaying);
}

export function updateTrackInfoUI(track) {
  const title = ui.el('player.trackTitle');
  const artist = ui.el('player.trackArtist');
  const cover = ui.el('player.trackCover');

  if (!track) {
    if (title) title.textContent = 'Трек не выбран';
    if (artist) artist.textContent = 'Sentinel Music';
    if (cover) {
      cover.removeAttribute('src');
      cover.style.display = 'none';
    }
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('player:reaction-sync', { detail: { trackId: null, isLiked: false, isDisliked: false } }));
    }
    return;
  }

  if (title) title.textContent = track.title || 'Без названия';
  if (artist) artist.textContent = track.artist || 'Неизвестный исполнитель';
  if (cover) {
    const coverUrl = buildCoverUrl(track);
    if (coverUrl) {
      cover.src = coverUrl;
      cover.style.display = 'block';
    } else {
      cover.removeAttribute('src');
      cover.style.display = 'none';
    }
  }

  // Сквозная синхронизация состояния лайка во всех компонентах интерфейса
  if (typeof window !== 'undefined') {
    const detail = (typeof track.id === 'number' && track.id > 0)
      ? { trackId: track.id, isLiked: !!track.is_liked, isDisliked: !!track.is_disliked }
      : { trackId: null, isLiked: false, isDisliked: false };
    window.dispatchEvent(new CustomEvent('player:reaction-sync', { detail }));
  }
}

function setupMediaSession(track) {
  if ('mediaSession' in navigator) {
    const artwork = [];
    const coverUrl = buildCoverUrl(track);
    if (coverUrl) {
      artwork.push({ src: coverUrl, sizes: '512x512', type: 'image/jpeg' });
    }
    navigator.mediaSession.metadata = new MediaMetadata({
      title: track.title || 'Без названия',
      artist: track.artist || 'Неизвестный исполнитель',
      album: track.album || track.source_name || 'Фонотека',
      artwork
    });

    navigator.mediaSession.setActionHandler('play', resumeTrack);
    navigator.mediaSession.setActionHandler('pause', pauseTrack);
    navigator.mediaSession.setActionHandler('previoustrack', prevTrack);
    navigator.mediaSession.setActionHandler('nexttrack', nextTrack);
  }
}

/**
 * Добавление трека в конец очереди воспроизведения.
 */
function syncRemoteQueueIfNeeded() {
  if (!state.selectedRemoteDevice) return;
  const currentQueue = Array.isArray(state.queue) ? state.queue : [];
  const curIdx = typeof state.queueIndex === 'number' && state.queueIndex >= 0 ? state.queueIndex : 0;
  emitRemoteCommand(state.selectedRemoteDevice.id, 'SET_QUEUE', {
    queue: currentQueue.slice(Math.max(0, curIdx - 10), curIdx + 40),
    track_id: state.currentTrack?.id || 0
  });
}

export function addToQueue(track) {
  if (!track) return;

  if (!state.currentTrack || (!state.selectedRemoteDevice && (!audio || !audio.src))) {
    playTrack(track, [track], false);
    window.dispatchEvent(new CustomEvent('app:toast', { detail: `Воспроизведение «${track.title}»` }));
    return;
  }

  const currentQueue = Array.isArray(state.queue) ? [...state.queue] : [];
  currentQueue.push(track);
  updateState('queue', currentQueue);
  syncRemoteQueueIfNeeded();
  window.dispatchEvent(new CustomEvent('queue:updated'));
  window.dispatchEvent(new CustomEvent('app:toast', { detail: `«${track.title}» добавлен в очередь` }));
}

/**
 * Вставка трека для воспроизведения следующим.
 */
export function playNextInQueue(track) {
  if (!track) return;

  if (!state.currentTrack || (!state.selectedRemoteDevice && (!audio || !audio.src))) {
    playTrack(track, [track], false);
    window.dispatchEvent(new CustomEvent('app:toast', { detail: `Воспроизведение «${track.title}»` }));
    return;
  }

  const currentQueue = Array.isArray(state.queue) ? [...state.queue] : [];
  const insertIndex = Math.max(0, state.queueIndex + 1);
  currentQueue.splice(insertIndex, 0, track);
  updateState('queue', currentQueue);
  syncRemoteQueueIfNeeded();
  window.dispatchEvent(new CustomEvent('queue:updated'));
  window.dispatchEvent(new CustomEvent('app:toast', { detail: `«${track.title}» будет воспроизведен следующим` }));
}

/**
 * Удаление трека из списка предстоящих (Upcoming) очереди.
 */
export function removeFromQueue(relativeUpcomingIndex) {
  const currentQueue = Array.isArray(state.queue) ? [...state.queue] : [];
  const absoluteIndex = state.queueIndex + 1 + relativeUpcomingIndex;
  if (absoluteIndex >= 0 && absoluteIndex < currentQueue.length) {
    const removed = currentQueue.splice(absoluteIndex, 1)[0];
    updateState('queue', currentQueue);
    syncRemoteQueueIfNeeded();
    window.dispatchEvent(new CustomEvent('queue:updated'));
    if (removed) {
      window.dispatchEvent(new CustomEvent('app:toast', { detail: `Удалено из очереди: «${removed.title}»` }));
    }
  }
}

/**
 * Очистка всех предстоящих треков в очереди.
 */
export function clearUpcomingQueue() {
  if (!state.queue || state.queue.length === 0) return;
  const kept = state.queue.slice(0, state.queueIndex + 1);
  updateState('queue', kept);
  syncRemoteQueueIfNeeded();
  window.dispatchEvent(new CustomEvent('queue:updated'));
  window.dispatchEvent(new CustomEvent('app:toast', { detail: 'Очередь следующих треков очищена' }));
}

/**
 * Очистка истории воспроизведения.
 */
export function clearHistory() {
  updateState('history', []);
  if (state.queue && state.queue.length > 0 && state.queueIndex > 0) {
    const kept = state.queue.slice(state.queueIndex);
    updateState('queue', kept);
    updateState('queueIndex', 0);
  }
  window.dispatchEvent(new CustomEvent('queue:updated'));
  window.dispatchEvent(new CustomEvent('app:toast', { detail: 'История воспроизведения очищена' }));
}

/**
 * Прямой переход к треку в очереди по абсолютному индексу.
 */
export function playQueueTrackAt(absoluteIndex) {
  if (!state.queue || absoluteIndex < 0 || absoluteIndex >= state.queue.length) return;
  updateState('queueIndex', absoluteIndex);
  playTrack(state.queue[absoluteIndex], null, Boolean(state.isStreamActive));
}

/**
 * Воспроизведение трека из истории.
 */
export function playHistoryTrack(track) {
  if (!track) return;
  playTrack(track, null, false, true, 0);
}

/**
 * Очистка удаленного трека из текущего воспроизведения, очереди и истории.
 */
export function handleTrackDeleted(trackId) {
  const curQueue = Array.isArray(state.queue) ? state.queue : [];
  const removedIdx = curQueue.findIndex(t => t.id === trackId);
  const isDeletingCurrent = Boolean(state.currentTrack && state.currentTrack.id === trackId);

  if (curQueue.length > 0 && removedIdx >= 0) {
    const newQueue = curQueue.filter(t => t.id !== trackId);
    updateState('queue', newQueue);
    if (removedIdx < state.queueIndex) {
      updateState('queueIndex', Math.max(0, state.queueIndex - 1));
    } else if (isDeletingCurrent) {
      updateState('queueIndex', Math.max(-1, removedIdx - 1));
    } else if (state.queueIndex >= newQueue.length) {
      updateState('queueIndex', Math.max(0, newQueue.length - 1));
    }
    window.dispatchEvent(new CustomEvent('queue:updated'));
  }

  if (isDeletingCurrent) {
    if (Array.isArray(state.queue) && state.queue.length > 0) {
      nextTrack();
    } else {
      if (audio) {
        audio.pause();
        audio.removeAttribute('src');
        audio.load();
      }
      updateState('currentTrack', null);
      updateState('isPlaying', false);
      updateState('currentTime', 0);
      updateState('duration', 0);
      updateTrackInfoUI(null);
      updatePlayButtonsUI(false);
      updateTimelineUI();
    }
  }

  // 3. Удаляем из истории
  if (Array.isArray(state.history)) {
    const newHist = state.history.filter(t => t.id !== trackId);
    if (newHist.length !== state.history.length) {
      updateState('history', newHist);
      window.dispatchEvent(new CustomEvent('queue:updated'));
    }
  }
}

let lastSavePlaybackTime = 0;

/**
 * Сохраняет текущую сессию воспроизведения (трек, очередь, позиция, настройки) в localStorage браузера.
 */
export function savePlaybackSession(force = false, customTimestamp = null) {
  if (!state.currentTrack || state.currentTrack.is_preview || state.currentTrack.is_candidate) {
    if (!state.currentTrack) {
      try {
        localStorage.removeItem('sentinel_playback_session');
      } catch (_) {}
    }
    return;
  }

  const activePreserved = (Date.now() < preservedSessionUntil && preservedSessionTimestamp) ? preservedSessionTimestamp : null;
  const effectiveCustomTs = customTimestamp || activePreserved;
  const now = effectiveCustomTs || Date.now();
  if (!force && !effectiveCustomTs && Date.now() - lastSavePlaybackTime < 1000) {
    return;
  }
  if (!effectiveCustomTs) {
    lastSavePlaybackTime = Date.now();
  }

  try {
    const curTime = (audio && !isNaN(audio.currentTime) && audio.currentTime > 0) ? audio.currentTime : (state.currentTime || 0);
    const durTime = (audio && !isNaN(audio.duration) && audio.duration > 0) ? audio.duration : (state.duration || (state.currentTrack ? state.currentTrack.duration : 0));

    const session = {
      currentTrack: state.currentTrack,
      queue: Array.isArray(state.queue) ? state.queue.slice(0, 500) : [],
      queueIndex: typeof state.queueIndex === 'number' ? state.queueIndex : 0,
      currentTime: curTime,
      duration: durTime,
      isShuffle: Boolean(state.isShuffle),
      repeatMode: state.repeatMode || 'off',
      history: Array.isArray(state.history) ? state.history.slice(0, 50) : [],
      timestamp: now
    };
    localStorage.setItem('sentinel_playback_session', JSON.stringify(session));
  } catch (err) {
    console.warn('[Player] Не удалось сохранить сессию воспроизведения в localStorage:', err);
  }
}

/**
 * Восстанавливает сохраненную сессию воспроизведения из localStorage при загрузке или F5.
 */
export function restorePlaybackSession() {
  try {
    const raw = localStorage.getItem('sentinel_playback_session');
    if (!raw) return false;
    const session = JSON.parse(raw);
    if (!session || !session.currentTrack) return false;

    if (session.repeatMode) {
      updateState('repeatMode', session.repeatMode);
      const btnRepeat = ui.el('player.repeatBtn');
      if (btnRepeat) {
        btnRepeat.classList.toggle('active', session.repeatMode !== 'off');
        btnRepeat.innerHTML = session.repeatMode === 'one' ? icon('repeatOne', { size: 17 }) : icon('repeat', { size: 17 });
      }
    }
    if (typeof session.isShuffle === 'boolean') {
      updateState('isShuffle', session.isShuffle);
      ui.toggleClass('player.shuffleBtn', 'active', session.isShuffle);
    }
    if (Array.isArray(session.history)) {
      updateState('history', session.history);
    }

    const queue = Array.isArray(session.queue) && session.queue.length > 0 ? session.queue : [session.currentTrack];
    const qIndex = typeof session.queueIndex === 'number' && session.queueIndex >= 0 && session.queueIndex < queue.length
      ? session.queueIndex
      : Math.max(0, queue.findIndex(t => t.id === session.currentTrack.id));

    const pos = typeof session.currentTime === 'number' && session.currentTime > 0 ? session.currentTime : 0;
    const originalTimestamp = session.timestamp || 0;

    // Выставляем очередь и индекс до playTrack
    updateState('queue', queue);
    updateState('queueIndex', qIndex);

    // Восстанавливаем плеер в режиме паузы на точной секунде (autoPlay = false) с сохранением исходного timestamp
    playTrack(session.currentTrack, null, false, false, pos, false, { sessionTimestamp: originalTimestamp });

    // Гарантируем сохранение очереди и индекса
    updateState('queue', queue);
    updateState('queueIndex', qIndex);

    // Обновляем отображение очереди
    window.dispatchEvent(new CustomEvent('queue:updated'));

    // Восстанавливаем исходный timestamp сессии, чтобы не затирать реальное время последнего прослушивания
    savePlaybackSession(true, originalTimestamp);

    console.log('[Player] Сессия успешно восстановлена из localStorage:', session.currentTrack.title, `(${pos}с, треков в очереди: ${queue.length})`);
    return true;
  } catch (err) {
    console.warn('[Player] Ошибка при восстановлении сессии воспроизведения:', err);
    return false;
  }
}

/**
 * Восстанавливает воспроизведение из серверной сессии (Handoff с Android-устройства).
 */
export function restorePlaybackFromRemote(session) {
  if (!session || !session.current_track) return false;
  try {
    const track = session.current_track;
    const queue = Array.isArray(session.queue) && session.queue.length > 0 ? session.queue : [track];
    const qIndex = Math.max(0, queue.findIndex(t => t.id === track.id));
    const posSec = (session.position_ms || 0) / 1000.0;
    const remoteTimestamp = session.saved_at ? (session.saved_at * 1000) : Date.now();

    updateState('queue', queue);
    updateState('queueIndex', qIndex);
    playTrack(track, null, false, false, posSec, false, { sessionTimestamp: remoteTimestamp });
    updateState('queue', queue);
    updateState('queueIndex', qIndex);
    window.dispatchEvent(new CustomEvent('queue:updated'));
    savePlaybackSession(true, remoteTimestamp);
    console.log('[Player] Серверная сессия (Handoff) успешно восстановлена:', track.title, `(${posSec}с, треков в очереди: ${queue.length})`);
    return true;
  } catch (err) {
    console.warn('[Player] Ошибка восстановления серверной сессии:', err);
    return false;
  }
}

