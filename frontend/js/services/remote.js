/**
 * Sentinel Connect — Модуль удаленного управления и воспроизведения (Connect / Remote Control).
 * Поддерживает:
 * - Управление воспроизведением на других устройствах (Яндекс.Станция, Смартфон, другие ПК).
 * - Прием команд удаленного управления от других устройств.
 * - Двустороннюю синхронизацию состояний плееров через WebSocket / REST.
 */

import { state, updateState } from '../core/state.js';
import { getApiBase, getAuthToken, isTauri } from '../config.js';
import { fetchWsTicket } from '../api.js';
import { audioFx } from '../audioFx.js';
import { ui } from '../../facade/index.js';

let ws = null;
let reconnectTimer = null;
let pingIntervalTimer = null;
let lastProgressBroadcast = 0;
let isConnected = false;
let isConnecting = false;
let isApplyingRemoteState = false;
let remoteProgressTimer = null;
let remoteProgressAnchorMs = 0;
let remoteProgressBaseSec = 0;
let lastLocalFxInteractionAt = 0;

function applyRemoteFxSnapshot(dev) {
  if (!dev) return;
  if (Date.now() - lastLocalFxInteractionAt < 1200) return;
  if (dev.equalizer !== undefined || dev.limiter !== undefined) {
    audioFx.applyRemoteState(dev.equalizer, dev.limiter);
  }
  if (dev.limiter && typeof dev.limiter === 'object' && typeof dev.limiter.is_loudness === 'boolean') {
    const nextLoud = dev.limiter.is_loudness;
    if (Boolean(state.isLoudnessNormalization) !== nextLoud) {
      updateState('isLoudnessNormalization', nextLoud);
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('loudness:changed', { detail: nextLoud }));
      }
    }
  }
}

function stopRemoteProgressTicker() {
  if (remoteProgressTimer) {
    clearInterval(remoteProgressTimer);
    remoteProgressTimer = null;
  }
}

function resetRemoteProgressAnchor(seconds) {
  remoteProgressAnchorMs = Date.now();
  remoteProgressBaseSec = Math.max(0, Number(seconds) || 0);
}

function startRemoteProgressTicker() {
  if (remoteProgressTimer) return;
  remoteProgressTimer = setInterval(() => {
    if (!state.selectedRemoteDevice || !state.isPlaying) {
      stopRemoteProgressTicker();
      return;
    }
    const elapsedSec = Math.max(0, (Date.now() - remoteProgressAnchorMs) / 1000.0);
    let nextPos = remoteProgressBaseSec + elapsedSec;
    if (state.duration > 0) {
      nextPos = Math.min(state.duration, nextPos);
    }
    updateState('currentTime', nextPos);
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('remote:progress-tick'));
    }
  }, 250);
}

function getFreshDeviceSnapshot(device) {
  if (!device || !device.id) return device;
  const fresh = (state.availableDevices || []).find(d => d.id === device.id);
  return fresh ? { ...device, ...fresh } : device;
}

/**
 * Нормализует очередь удалённого устройства: поддерживает как полную очередь с current_track
 * (формат Яндекс.Станции), так и список только предстоящих треков (формат Web/Android).
 */
export function resolveDeviceQueue(curTrack, rawQueue, rawQueueIndex = null) {
  const list = Array.isArray(rawQueue) ? rawQueue.filter(Boolean) : [];
  if (!curTrack) {
    return { queue: list, queueIndex: list.length > 0 ? 0 : -1 };
  }
  if (
    typeof rawQueueIndex === 'number' &&
    rawQueueIndex >= 0 &&
    rawQueueIndex < list.length &&
    list[rawQueueIndex]?.id === curTrack.id
  ) {
    return { queue: list, queueIndex: rawQueueIndex };
  }
  const existingIdx = list.findIndex(t => t.id === curTrack.id);
  if (existingIdx >= 0) {
    return { queue: list, queueIndex: existingIdx };
  }
  const upcoming = list.filter(t => t.id !== curTrack.id);
  return { queue: [curTrack, ...upcoming], queueIndex: 0 };
}

function buildTransferPayloadQueue(curTrack, queue, queueIndex) {
  const list = Array.isArray(queue) ? queue.filter(Boolean) : [];
  if (!curTrack) return { queue: [], queue_index: 0 };

  let idx = typeof queueIndex === 'number' && queueIndex >= 0 && queueIndex < list.length && list[queueIndex]?.id === curTrack.id
    ? queueIndex
    : list.findIndex(t => t.id === curTrack.id);

  if (idx < 0) {
    const merged = [curTrack, ...list.filter(t => t.id !== curTrack.id)].slice(0, 50);
    return { queue: merged, queue_index: 0 };
  }

  const start = Math.max(0, idx - 10);
  const sliced = list.slice(start, idx + 40);
  return { queue: sliced, queue_index: idx - start };
}

function getQueueSignature(queue, queueIndex) {
  if (!Array.isArray(queue) || queue.length === 0) return `empty:${queueIndex}`;
  return `${queueIndex}:${queue.map(t => (t && t.id != null ? t.id : '')).join(',')}`;
}

function normalizeRemoteVolume(rawVol) {
  if (typeof rawVol !== 'number' || isNaN(rawVol)) return null;
  const normalized = rawVol > 1 ? rawVol / 100.0 : rawVol;
  return Math.max(0, Math.min(1, normalized));
}

/**
 * Получает или генерирует уникальный persistent ID текущего устройства.
 */
export function getOrCreateDeviceId() {
  let id = localStorage.getItem('sentinel_device_id');
  if (!id) {
    id = 'pc_' + Math.random().toString(36).substring(2, 9) + '_' + Date.now().toString(36);
    localStorage.setItem('sentinel_device_id', id);
  }
  return id;
}

/**
 * Определяет понятное имя устройства для отображения в домашней сети.
 */
export function getDeviceName() {
  if (isTauri) {
    return 'Windows ПК (Sentinel Desktop)';
  }
  const ua = navigator.userAgent;
  let browser = 'Web Браузер';
  if (ua.includes('Edg/')) browser = 'Edge';
  else if (ua.includes('Chrome/')) browser = 'Chrome';
  else if (ua.includes('Firefox/')) browser = 'Firefox';
  else if (ua.includes('Safari/')) browser = 'Safari';

  return `Компьютер (${browser})`;
}

/**
 * Отправляет удаленную команду конкретному целевому устройству (через WebSocket с фолбэком на REST).
 */
export function sendRemoteCommand(targetDeviceId, command, payload = {}) {
  if (!targetDeviceId) return false;

  const msg = {
    action: 'command',
    target_device_id: targetDeviceId,
    command: command.toUpperCase(),
    payload: payload || {}
  };

  if (ws && ws.readyState === WebSocket.OPEN) {
    try {
      ws.send(JSON.stringify(msg));
      return true;
    } catch (e) {
      console.warn('[Sentinel Connect] Ошибка отправки команды в WebSocket:', e);
    }
  }

  // Фолбэк на REST API
  const token = getAuthToken();
  if (token) {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      initRemoteConnect();
    }
    fetch(`${getApiBase()}/api/remote/command`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${token}`
      },
      body: JSON.stringify({
        target_device_id: targetDeviceId,
        command: command.toUpperCase(),
        payload: payload || {}
      })
    }).catch(err => console.warn('[Sentinel Connect] Ошибка отправки команды через REST:', err));
    return true;
  }

  return false;
}

/**
 * Запрашивает актуальный список устройств пользователя с сервера.
 */
export function requestDevices() {
  if (ws && ws.readyState === WebSocket.OPEN) {
    try {
      ws.send(JSON.stringify({ action: 'request_devices' }));
    } catch (_) {}
  }
  refreshDevicesHttp();
}

/**
 * HTTP-запрос списка онлайн-устройств.
 */
export async function refreshDevicesHttp() {
  const token = getAuthToken();
  if (!token) return;

  try {
    const res = await fetch(`${getApiBase()}/api/remote/devices`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (res.ok) {
      const data = await res.json();
      const myId = getOrCreateDeviceId();
      const raw = Array.isArray(data.devices) ? data.devices : [];
      const filtered = raw.filter(d => d.id !== myId);
      updateState('availableDevices', filtered);
      window.dispatchEvent(new CustomEvent('sentinel:devices-changed', { detail: filtered }));
    }
  } catch (e) {
    console.warn('[Sentinel Connect] Ошибка HTTP-запроса списка устройств:', e);
  }
}

/**
 * Переключает активное целевое устройство для воспроизведения (матрица Handoff).
 * @param {Object|null} device - объект устройства из availableDevices или null для возврата на этот компьютер
 */
export function selectPlaybackDevice(device) {
  const audio = typeof document !== 'undefined' ? ui.el('app.audioElement') : null;
  const previousRemote = state.selectedRemoteDevice;

  if (!device) {
    const prevSnapshot = previousRemote ? getFreshDeviceSnapshot(previousRemote) : null;
    const handoffQueue = prevSnapshot && prevSnapshot.current_track
      ? resolveDeviceQueue(prevSnapshot.current_track, prevSnapshot.queue, prevSnapshot.queue_index)
      : null;
    if (previousRemote) {
      sendRemoteCommand(previousRemote.id, 'PAUSE');
    }
    stopRemoteProgressTicker();
    audioFx.clearRemoteOverride();
    updateState('selectedRemoteDevice', null);
    updateDeviceIndicatorsUI();
    window.dispatchEvent(new CustomEvent('sentinel:device-selected', { detail: null }));
    window.dispatchEvent(new CustomEvent('remote:handoff-to-local', {
      detail: { device: prevSnapshot, handoffQueue }
    }));
    window.dispatchEvent(new CustomEvent('app:toast', { detail: '💻 Воспроизведение на этом компьютере' }));
    return;
  }

  const targetDevice = getFreshDeviceSnapshot(device);
  const isAlreadySelected = Boolean(previousRemote && previousRemote.id === targetDevice.id);
  const isLocalPlaying = Boolean(!previousRemote && audio && !audio.paused && state.currentTrack);
  const curTrack = state.currentTrack;
  const curPos = (audio && !isNaN(audio.currentTime) && audio.currentTime > 0) ? audio.currentTime : (state.currentTime || 0);
  const curQueue = Array.isArray(state.queue) ? state.queue : [];
  const curQueueIdx = typeof state.queueIndex === 'number' ? state.queueIndex : -1;

  if (previousRemote && previousRemote.id !== targetDevice.id && previousRemote.is_playing) {
    sendRemoteCommand(previousRemote.id, 'PAUSE');
  }

  // Переключаем selectedRemoteDevice до паузы локального <audio>,
  // чтобы асинхронное событие pause не перезаписало состояние нового устройства
  updateState('selectedRemoteDevice', targetDevice);
  lastLocalFxInteractionAt = 0;
  applyRemoteFxSnapshot(targetDevice);
  if (audio && !audio.paused) {
    audio.pause();
  }

  updateDeviceIndicatorsUI();
  window.dispatchEvent(new CustomEvent('sentinel:device-selected', { detail: targetDevice }));
  window.dispatchEvent(new CustomEvent('app:toast', {
    detail: isLocalPlaying && curTrack
      ? `🎧 Воспроизведение переключено на: ${targetDevice.name}`
      : `🎧 Подключено устройство: ${targetDevice.name}`
  }));

  if (isLocalPlaying && curTrack) {
    // Приоритет 1: На ПК реально играет музыка -> переносим трек, позицию и очередь с автозапуском
    const { queue: transferQueue, queue_index: transferIndex } = buildTransferPayloadQueue(curTrack, curQueue, curQueueIdx);
    const updatedTarget = {
      ...targetDevice,
      current_track: curTrack,
      position_ms: Math.round(curPos * 1000),
      is_playing: true,
      queue: transferQueue,
      queue_index: transferIndex
    };
    updateState('selectedRemoteDevice', updatedTarget);
    resetRemoteProgressAnchor(curPos);
    updateState('isPlaying', true);
    startRemoteProgressTicker();

    sendRemoteCommand(targetDevice.id, 'TRANSFER_PLAYBACK', {
      track: curTrack,
      queue: transferQueue,
      queue_index: transferIndex,
      position_seconds: curPos,
      position_ms: Math.round(curPos * 1000),
      auto_play: true,
      is_shuffle: Boolean(state.isShuffle),
      repeat_mode: state.repeatMode || 'off'
    });
  } else if (targetDevice.current_track) {
    // Приоритет 2: На ПК пауза/пусто, а на колонке уже есть трек -> подхватываем его в UI без перезаписи колонки
    syncRemoteStateToPlayerUI(targetDevice);
  } else if (curTrack && !isAlreadySelected) {
    // Приоритет 3: На обоих устройствах пауза и колонка пуста -> подготавливаем трек без автозапуска
    const { queue: transferQueue, queue_index: transferIndex } = buildTransferPayloadQueue(curTrack, curQueue, curQueueIdx);
    stopRemoteProgressTicker();
    sendRemoteCommand(targetDevice.id, 'TRANSFER_PLAYBACK', {
      track: curTrack,
      queue: transferQueue,
      queue_index: transferIndex,
      position_seconds: curPos,
      position_ms: Math.round(curPos * 1000),
      auto_play: false,
      is_shuffle: Boolean(state.isShuffle),
      repeat_mode: state.repeatMode || 'off'
    });
  } else {
    stopRemoteProgressTicker();
  }
}

/**
 * Синхронизирует состояние удаленного устройства с UI локального плеера.
 */
export function syncRemoteStateToPlayerUI(dev) {
  if (!dev) return;

  const prevTrack = state.currentTrack;
  const nextTrack = dev.current_track || null;
  const trackChanged = Boolean(nextTrack && (!prevTrack || prevTrack.id !== nextTrack.id));
  const reactionChanged = Boolean(
    nextTrack &&
    prevTrack &&
    prevTrack.id === nextTrack.id &&
    (Boolean(prevTrack.is_liked) !== Boolean(nextTrack.is_liked) ||
      Boolean(prevTrack.is_disliked) !== Boolean(nextTrack.is_disliked))
  );

  if (nextTrack) {
    if (trackChanged && prevTrack && !prevTrack.is_preview && !prevTrack.is_candidate) {
      const currentHist = Array.isArray(state.history) ? state.history : [];
      if (currentHist.length === 0 || currentHist[0].id !== prevTrack.id) {
        updateState('history', [prevTrack, ...currentHist].slice(0, 50));
      }
    }
    updateState('currentTrack', nextTrack);
  }

  let queueChanged = false;
  if (nextTrack && Array.isArray(dev.queue)) {
    const resolved = resolveDeviceQueue(nextTrack, dev.queue, dev.queue_index);
    const prevSig = getQueueSignature(state.queue, state.queueIndex);
    const nextSig = getQueueSignature(resolved.queue, resolved.queueIndex);
    if (prevSig !== nextSig) {
      updateState('queue', resolved.queue);
      updateState('queueIndex', resolved.queueIndex);
      queueChanged = true;
    }
  }

  if (typeof dev.is_flow === 'boolean') {
    updateState('isStreamActive', dev.is_flow);
  }

  if (typeof dev.duration_ms === 'number' && dev.duration_ms > 0) {
    updateState('duration', dev.duration_ms / 1000.0);
  } else if (nextTrack && typeof nextTrack.duration === 'number' && nextTrack.duration > 0) {
    updateState('duration', nextTrack.duration);
  }

  if (typeof dev.position_ms === 'number') {
    const posSec = Math.max(0, dev.position_ms / 1000.0);
    resetRemoteProgressAnchor(posSec);
    updateState('currentTime', posSec);
  }

  if (typeof dev.is_playing === 'boolean') {
    updateState('isPlaying', dev.is_playing);
  }

  const normalizedVol = normalizeRemoteVolume(dev.volume);
  if (normalizedVol !== null) {
    updateState('volume', normalizedVol);
  }
  if (typeof dev.is_muted === 'boolean') {
    updateState('isMuted', dev.is_muted);
  }

  if (typeof dev.is_shuffle === 'boolean') {
    updateState('isShuffle', dev.is_shuffle);
    const btnShuffle = ui.el('player.shuffleBtn');
    if (btnShuffle) btnShuffle.classList.toggle('active', dev.is_shuffle);
  }
  if (dev.repeat_mode && ['off', 'all', 'one'].includes(dev.repeat_mode)) {
    updateState('repeatMode', dev.repeat_mode);
    const btnRepeat = ui.el('player.repeatBtn');
    if (btnRepeat) btnRepeat.classList.toggle('active', dev.repeat_mode !== 'off');
  }

  applyRemoteFxSnapshot(dev);

  if (state.selectedRemoteDevice && state.isPlaying) {
    startRemoteProgressTicker();
  } else {
    stopRemoteProgressTicker();
  }

  // Обновляем плашку и индикаторы и уведомляем слой плеера и караоке
  updateDeviceIndicatorsUI();
  if (trackChanged && nextTrack) {
    window.dispatchEvent(new CustomEvent('track:changed', { detail: nextTrack }));
  } else if (reactionChanged && nextTrack) {
    window.dispatchEvent(new CustomEvent('player:reaction-sync', {
      detail: {
        trackId: nextTrack.id,
        isLiked: Boolean(nextTrack.is_liked),
        isDisliked: Boolean(nextTrack.is_disliked)
      }
    }));
  }
  if (queueChanged) {
    window.dispatchEvent(new CustomEvent('queue:updated'));
  }
  window.dispatchEvent(new CustomEvent('remote:state-synced', {
    detail: { device: dev, trackChanged, queueChanged }
  }));
}

/**
 * Обновляет иконку и плашку выбранного устройства в плеере.
 */
export function updateDeviceIndicatorsUI() {
  const dev = state.selectedRemoteDevice;
  const btn = ui.el('player.connectBtn');
  const pill = ui.el('player.devicePill');
  const pillName = ui.el('player.devicePillName');

  if (btn) {
    btn.classList.toggle('active', Boolean(dev));
    btn.title = dev ? `Воспроизведение на: ${dev.name} (нажмите для выбора)` : 'Устройства Sentinel Connect (D)';
  }
  if (pill && pillName) {
    if (dev) {
      pill.style.display = 'inline-flex';
      pillName.textContent = dev.name;
    } else {
      pill.style.display = 'none';
    }
  }
}

/**
 * Инициализирует WebSocket-подключение Sentinel Connect.
 */
export async function initRemoteConnect() {
  const token = getAuthToken();
  if (!token) return;

  if (isConnecting || (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING))) {
    return;
  }

  isConnecting = true;
  let ticket = '';
  try {
    ticket = await fetchWsTicket();
  } catch (_) {
    ticket = '';
  }

  if (!ticket) {
    isConnecting = false;
    scheduleReconnect();
    return;
  }

  const deviceId = getOrCreateDeviceId();
  const deviceName = getDeviceName();

  const base = getApiBase().replace(/\/+$/, '');
  let wsUrl = base.replace(/^http:/, 'ws:').replace(/^https:/, 'wss:');
  wsUrl += `/api/remote/ws?ticket=${encodeURIComponent(ticket)}&device_id=${encodeURIComponent(deviceId)}&device_name=${encodeURIComponent(deviceName)}&device_type=hybrid`;

  try {
    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
      isConnecting = false;
      isConnected = true;
      console.log('[Sentinel Connect] Подключено к серверу как hybrid:', deviceName, deviceId);
      updateConnectIndicatorUI(true);
      updateDeviceIndicatorsUI();

      if (pingIntervalTimer) clearInterval(pingIntervalTimer);
      pingIntervalTimer = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ action: 'ping' }));
          } catch (_) {}
        }
      }, 15000);

      // Запрашиваем устройства сразу после подключения
      requestDevices();

      const audio = ui.el('app.audioElement');
      if (audio && !audio._remoteListenersAttached) {
        audio._remoteListenersAttached = true;
        audio.addEventListener('play', () => {
          if (!isApplyingRemoteState && !state.selectedRemoteDevice) broadcastCurrentState(true);
        });
        audio.addEventListener('pause', () => {
          if (!isApplyingRemoteState && !state.selectedRemoteDevice) broadcastCurrentState(true);
        });
        audio.addEventListener('seeked', () => {
          if (!isApplyingRemoteState && !state.selectedRemoteDevice) broadcastCurrentState(true);
        });
        audio.addEventListener('timeupdate', () => {
          if (!isApplyingRemoteState && !state.selectedRemoteDevice) broadcastCurrentState(false);
        });
      }
      if (!window._remoteTrackListenerAttached) {
        window._remoteTrackListenerAttached = true;
        window.addEventListener('track:changed', () => {
          if (!isApplyingRemoteState && !state.selectedRemoteDevice) broadcastCurrentState(true);
        });
      }

      if (!state.selectedRemoteDevice) {
        broadcastCurrentState(true);
      }
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        handleIncomingMessage(msg);
      } catch (err) {
        console.warn('[Sentinel Connect] Ошибка разбора сообщения:', err);
      }
    };

    ws.onclose = (ev) => {
      isConnecting = false;
      isConnected = false;
      if (pingIntervalTimer) {
        clearInterval(pingIntervalTimer);
        pingIntervalTimer = null;
      }
      updateConnectIndicatorUI(false);
      // 1008 = ошибка токена / Origin — не входим в бесконечный цикл переподключений
      if (ev && ev.code === 1008) {
        console.warn('[Sentinel Connect] Соединение отклонено сервером (1008). Переподключение остановлено.');
        return;
      }
      scheduleReconnect();
    };

    ws.onerror = (err) => {
      console.warn('[Sentinel Connect] Ошибка сокета:', err);
      try { ws.close(); } catch (_) {}
    };
  } catch (e) {
    isConnecting = false;
    console.error('[Sentinel Connect] Не удалось открыть WebSocket:', e);
    scheduleReconnect();
  }
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    initRemoteConnect();
  }, 4000);
}

function handleIncomingMessage(msg) {
  if (!msg || !msg.type) return;

  switch (msg.type) {
    case 'welcome':
    case 'devices_update': {
      const myId = getOrCreateDeviceId();
      const raw = Array.isArray(msg.devices) ? msg.devices : [];
      const filtered = raw.filter(d => d.id !== myId);
      updateState('availableDevices', filtered);
      window.dispatchEvent(new CustomEvent('sentinel:devices-changed', { detail: filtered }));

      if (state.selectedRemoteDevice) {
        const stillOnline = filtered.find(d => d.id === state.selectedRemoteDevice.id);
        if (!stillOnline) {
          const prevDev = state.selectedRemoteDevice;
          const devName = prevDev.name;
          const handoffQueue = prevDev.current_track
            ? resolveDeviceQueue(prevDev.current_track, prevDev.queue, prevDev.queue_index)
            : null;
          stopRemoteProgressTicker();
          updateState('selectedRemoteDevice', null);
          updateDeviceIndicatorsUI();
          window.dispatchEvent(new CustomEvent('sentinel:device-selected', { detail: null }));
          window.dispatchEvent(new CustomEvent('remote:handoff-to-local', {
            detail: { device: prevDev, handoffQueue }
          }));
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: `⚠️ Устройство «${devName}» отключилось. Воспроизведение переключено на этот компьютер.`
          }));
        } else {
          updateState('selectedRemoteDevice', stillOnline);
          syncRemoteStateToPlayerUI(stillOnline);
        }
      }
      break;
    }

    case 'command':
      executeRemoteCommand(msg.command, msg.payload, msg.from_device_id);
      break;

    case 'device_state': {
      const devId = msg.device_id;
      const dev = msg.device;
      if (!devId || !dev) break;

      const curList = state.availableDevices || [];
      const updatedList = curList.map(d => d.id === devId ? { ...d, ...dev } : d);
      updateState('availableDevices', updatedList);
      window.dispatchEvent(new CustomEvent('sentinel:devices-changed', { detail: updatedList }));

      // Если это активное выбранное устройство — синхронизируем UI плеера
      if (state.selectedRemoteDevice && state.selectedRemoteDevice.id === devId) {
        updateState('selectedRemoteDevice', { ...state.selectedRemoteDevice, ...dev });
        syncRemoteStateToPlayerUI(dev);
      }
      break;
    }

    case 'pong':
      break;
  }
}

function executeRemoteCommand(command, payload = {}, fromDeviceId = '') {
  console.log('[Sentinel Connect] Получена удаленная команда:', command, payload);

  let toastText = null;
  isApplyingRemoteState = true;

  try {
    window.dispatchEvent(new CustomEvent('remote:execute-command', {
      detail: {
        command,
        payload,
        fromDeviceId,
        setToast: (msg) => { toastText = msg; }
      }
    }));
  } catch (err) {
    console.error('[Sentinel Connect] Ошибка обработки команды:', err);
  } finally {
    if (toastText) {
      window.dispatchEvent(new CustomEvent('app:toast', { detail: `📱 ${toastText}` }));
    }
    setTimeout(() => {
      isApplyingRemoteState = false;
      if (!state.selectedRemoteDevice) {
        broadcastCurrentState(true);
      }
    }, 80);
  }
}

/**
 * Отправляет актуальное состояние воспроизведения ПК всем клиентам в сети.
 */
export function broadcastCurrentState(force = false) {
  if (isApplyingRemoteState) return;
  if (state.selectedRemoteDevice) return; // Не перезаписываем статус удаленного устройства
  if (!ws || ws.readyState !== WebSocket.OPEN) return;

  const audio = ui.el('app.audioElement');
  const now = Date.now();

  if (!force && now - lastProgressBroadcast < 1000) {
    return;
  }
  lastProgressBroadcast = now;

  const isRemote = Boolean(state.selectedRemoteDevice);
  const isPlaying = (!isRemote && audio && !audio.paused) || Boolean(state.isPlaying);
  const posSec = (!isRemote && audio && audio.currentTime > 0) ? audio.currentTime : (state.currentTime || 0);
  const positionMs = Math.round(posSec * 1000);
  const durSec = (!isRemote && audio && audio.duration) ? audio.duration : (state.duration || (state.currentTrack ? state.currentTrack.duration : 0));
  const durationMs = Math.round(durSec * 1000);

  const upcomingQueue = (Array.isArray(state.queue) && state.queueIndex >= 0)
    ? state.queue.slice(state.queueIndex + 1)
    : (Array.isArray(state.queue) ? state.queue : []);

  const payload = {
    action: 'state_update',
    state: {
      is_playing: isPlaying,
      current_track: state.currentTrack ? { ...state.currentTrack, audio_format: state.currentTrack.audio_format || state.currentTrack.format || 'mp3' } : null,
      position_ms: positionMs,
      duration_ms: durationMs,
      queue: upcomingQueue.slice(0, 100),
      volume: state.volume,
      is_muted: Boolean(state.isMuted),
      repeat_mode: state.repeatMode || 'off',
      is_shuffle: Boolean(state.isShuffle),
      equalizer: audioFx.getState(),
      limiter: {
        mode: audioFx.getState().currentLimiterMode,
        is_loudness: Boolean(state.isLoudnessNormalization)
      }
    }
  };

  try {
    ws.send(JSON.stringify(payload));
  } catch (e) {
    console.warn('[Sentinel Connect] Не удалось отправить статус:', e);
  }
}

function updateConnectIndicatorUI(online) {
  const indicator = document.getElementById('sentinelConnectBadge');
  if (indicator) {
    indicator.classList.toggle('active', online);
    indicator.title = online
      ? `Sentinel Connect активен`
      : `Sentinel Connect подключается...`;
  }
}

// Слушатели событий плеера для автоматической синхронизации
if (typeof window !== 'undefined') {
  window.addEventListener('remote:mark-fx-interaction', () => {
    lastLocalFxInteractionAt = Date.now();
  });
  window.addEventListener('remote:send-command', (e) => {
    const { targetDeviceId, command, payload } = e.detail || {};
    if (targetDeviceId && command) {
      sendRemoteCommand(targetDeviceId, command, payload);
    }
  });
  window.addEventListener('remote:local-seek', (e) => {
    if (state.selectedRemoteDevice && e.detail && typeof e.detail.seconds === 'number') {
      resetRemoteProgressAnchor(e.detail.seconds);
    }
  });
  window.addEventListener('player:state-change', () => broadcastCurrentState(true));
  window.addEventListener('player:track-change', () => broadcastCurrentState(true));
  window.addEventListener('loudness:changed', () => broadcastCurrentState(true));
  window.addEventListener('online', () => initRemoteConnect());
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') {
        if (!ws || ws.readyState !== WebSocket.OPEN) {
          initRemoteConnect();
        } else {
          requestDevices();
        }
      }
    });
  }
  window.addEventListener('focus', () => {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      initRemoteConnect();
    }
  });

  try {
    audioFx.subscribe(() => broadcastCurrentState(true));
  } catch (_) {}

  setInterval(() => {
    const audio = ui.el('app.audioElement');
    if (audio && !audio.paused && isConnected && !state.selectedRemoteDevice) {
      broadcastCurrentState(false);
    }
  }, 3000);
}
