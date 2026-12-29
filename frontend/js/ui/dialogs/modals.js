/**
 * Модуль управления модальными окнами (Авторизация, Плейлисты, Настройки сервера).
 */

import { state, updateState } from '../../core/state.js';
import { apiFetch, apiLogin, apiRegister, createPlaylist, addTrackToPlaylist, deleteTrack, uploadTrackFiles, fetchQrCode, fetchQrHosts } from '../../api.js';
import { setAuthToken, setMediaToken, getServerHost, setServerHost, getApiBase, API_BASE, buildCoverUrl } from '../../config.js';
import { showToast, escapeHtml } from '../toast.js';
import { handleTrackDeleted } from '../../player.js';
import { icon } from '../../core/icons.js';
import { initRemoteConnect, selectPlaybackDevice, refreshDevicesHttp, requestDevices, getOrCreateDeviceId } from '../../services/remote.js';
import { switchView } from '../navigation.js';
import { ui } from '../../../facade/index.js';

let pendingTrackForPlaylist = null;
let pendingTrackToDelete = null;
let onDeleteTrackCallback = null;
let onAuthSuccessCallback = null;
let onPlaylistCreatedCallback = null;

let selectedUploadFiles = [];
const ALLOWED_UPLOAD_EXTS = ['.flac', '.mp3', '.m4a', '.wav', '.ogg'];

function formatFileSize(bytes) {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  let val = bytes;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${val.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function isAudioFile(file) {
  if (!file || !file.name) return false;
  const ext = '.' + file.name.split('.').pop().toLowerCase();
  return ALLOWED_UPLOAD_EXTS.includes(ext) || (file.type && file.type.startsWith('audio/'));
}

function updateUploadModalUI() {
  const selectedSec = ui.el('uploadModal.selectedSection');
  const filesList = ui.el('uploadModal.filesList');

  ui.setText('uploadModal.selectedCount', selectedUploadFiles.length);
  ui.setDisabled('uploadModal.submitBtn', selectedUploadFiles.length === 0);

  if (selectedSec && filesList) {
    if (selectedUploadFiles.length === 0) {
      selectedSec.style.display = 'none';
      filesList.innerHTML = '';
    } else {
      selectedSec.style.display = 'block';
      filesList.innerHTML = selectedUploadFiles.map((f, idx) => `
        <div class="upload-file-item" data-index="${idx}">
          <div class="upload-file-info">
            <span style="display: flex; align-items: center; color: var(--primary);">${icon('music', { size: 16 })}</span>
            <span class="upload-file-name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</span>
            <span class="upload-file-size">(${formatFileSize(f.size)})</span>
          </div>
          <button type="button" class="upload-file-remove" data-index="${idx}" title="Удалить из очереди">${icon('close', { size: 14 })}</button>
        </div>
      `).join('');
    }
  }

  ui.hide('uploadModal.error');
  ui.setText('uploadModal.error', '');
}

function addFilesToUploadQueue(files) {
  if (!files || files.length === 0) return;
  let addedCount = 0;
  let rejectedCount = 0;
  const acceptsTxt = Boolean(
    ui.el('uploadModal.fileInput')?.accept?.toLowerCase().includes('.txt')
  );

  for (let i = 0; i < files.length; i++) {
    const file = files[i];
    if (acceptsTxt && file?.name?.toLowerCase().endsWith('.txt')) {
      continue;
    }
    if (!isAudioFile(file)) {
      rejectedCount++;
      continue;
    }
    const alreadyInQueue = selectedUploadFiles.some(f => f.name === file.name && f.size === file.size);
    if (!alreadyInQueue) {
      selectedUploadFiles.push(file);
      addedCount++;
    }
  }

  if (rejectedCount > 0) {
    showToast(`Пропущено файлов неподдерживаемого формата: ${rejectedCount} (разрешены: FLAC, MP3, M4A, WAV, OGG)`, 'alert');
  }

  updateUploadModalUI();
}

export function setModalsCallbacks(callbacks = {}) {
  if (callbacks.onAuthSuccess) onAuthSuccessCallback = callbacks.onAuthSuccess;
  if (callbacks.onPlaylistCreated) onPlaylistCreatedCallback = callbacks.onPlaylistCreated;
}

export function setupModals() {
  window.addEventListener('modal:new-playlist', () => {
    showPlaylistModal();
  });

  // Закрытие по клику на фон
  const uploadModalEl = ui.el('uploadModal.root');
  document.querySelectorAll('.modal-overlay').forEach(modal => {
    modal.addEventListener('click', (e) => {
      if (e.target === modal) {
        if (modal === uploadModalEl) {
          const submitBtn = ui.el('uploadModal.submitBtn');
          const progressSec = ui.el('uploadModal.progressSection');
          if (submitBtn && submitBtn.disabled && progressSec && progressSec.style.display !== 'none') {
            return;
          }
          hideUploadTracksModal();
          return;
        }
        ui.closeModalElement(modal);
      }
    });
  });

  // Авторизация / Регистрация
  const authForm = ui.el('authModal.form');
  if (authForm) {
    authForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const u = String(ui.getValue('authModal.username') || '').trim();
      const p = String(ui.getValue('authModal.password') || '').trim();
      const errEl = ui.el('authModal.error');
      if (errEl) errEl.style.display = 'none';

      if (!u || !p) {
        if (errEl) {
          errEl.textContent = 'Заполните логин и пароль';
          errEl.style.display = 'block';
        }
        return;
      }

      try {
        const isRegister = authForm.dataset.mode === 'register';
        const res = isRegister ? await apiRegister(u, p) : await apiLogin(u, p);
        const data = await res.json();

        if (res.ok && data.token) {
          setAuthToken(data.token);
          if (data.media_token) setMediaToken(data.media_token);
          updateState('isAuthenticated', true);
          updateState('currentUser', { username: data.username });
          initRemoteConnect();
          hideAuthModal();
          showToast(`Добро пожаловать, ${data.username}!`);
          if (onAuthSuccessCallback) onAuthSuccessCallback(data);
        } else {
          if (errEl) {
            errEl.textContent = data.detail || 'Неверный логин или пароль';
            errEl.style.display = 'block';
          }
        }
      } catch (err) {
        if (errEl) {
          errEl.textContent = 'Ошибка сети или соединения с сервером';
          errEl.style.display = 'block';
        }
      }
    });
  }

  // Создание плейлиста
  ui.on('playlistModal.cancelBtn', 'click', () => hidePlaylistModal());
  ui.on('addToPlaylistModal.closeBtn', 'click', () => ui.closeModal('addToPlaylistModal.root'));

  ui.on('playlistModal.form', 'submit', async (e) => {
    e.preventDefault();
    const input = ui.el('playlistModal.titleInput');
    const title = input ? input.value.trim() : '';
    if (!title) return;

    const res = await createPlaylist(title);
    if (res && res.status === 'created') {
      if (input) input.value = '';
      hidePlaylistModal();
      showToast(`Плейлист «${title}» создан`);
      if (onPlaylistCreatedCallback) onPlaylistCreatedCallback();
    }
  });

  // QR Сопряжение мобильного приложения
  const btnCopyQrPayload = ui.el('qrConnectModal.copyPayloadBtn');
  const qrPayloadInput = ui.el('qrConnectModal.payloadInput');
  const qrServerUrlInput = ui.el('qrConnectModal.serverUrlInput');

  ui.on('qrConnectModal.closeBtn', 'click', () => hideQrModal());
  ui.on('qrConnectModal.doneBtn', 'click', () => hideQrModal());

  async function performCopyQrPayload() {
    if (!qrPayloadInput || !qrPayloadInput.value) return;
    const text = qrPayloadInput.value;
    let copied = false;

    // 1. Попытка через Clipboard API (работает в безопасном HTTPS-контексте)
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch (_) {
        copied = false;
      }
    }

    // 2. Надежный fallback для HTTP (локальная сеть LAN, http://192.168.1.X)
    if (!copied) {
      try {
        qrPayloadInput.focus();
        qrPayloadInput.select();
        if (typeof qrPayloadInput.setSelectionRange === 'function') {
          qrPayloadInput.setSelectionRange(0, 99999);
        }
        copied = document.execCommand('copy');
      } catch (err) {
        console.warn('[QR Copy] Fallback execCommand failed:', err);
      }
    }

    // 3. Fallback через временный textarea, если input не сработал
    if (!copied) {
      try {
        const temp = document.createElement('textarea');
        temp.value = text;
        temp.style.position = 'fixed';
        temp.style.top = '-9999px';
        temp.style.left = '-9999px';
        temp.style.opacity = '0';
        document.body.appendChild(temp);
        temp.focus();
        temp.select();
        temp.setSelectionRange(0, 99999);
        copied = document.execCommand('copy');
        document.body.removeChild(temp);
      } catch (_) {}
    }

    if (copied) {
      showToast('Строка сопряжения скопирована', 'checkCircle');
      if (btnCopyQrPayload) {
        btnCopyQrPayload.classList.add('copied');
        ui.setText('qrConnectModal.copyPayloadText', 'Скопировано!');
        setTimeout(() => {
          btnCopyQrPayload.classList.remove('copied');
          ui.setText('qrConnectModal.copyPayloadText', 'Копировать');
        }, 2000);
      }
    } else {
      showToast('Выделите текст и нажмите Ctrl+C', 'alert');
    }
  }

  if (btnCopyQrPayload) {
    btnCopyQrPayload.addEventListener('click', () => performCopyQrPayload());
  }

  if (qrPayloadInput) {
    qrPayloadInput.addEventListener('click', () => performCopyQrPayload());
  }

  ui.on('qrConnectModal.refreshBtn', 'click', async () => {
    const host = qrServerUrlInput ? qrServerUrlInput.value.trim() : null;
    await openQrModal(host, true);
    showToast('Сгенерирован новый токен сопряжения', 'refresh');
  });

  ui.on('qrConnectModal.applyHostBtn', 'click', () => {
    if (qrServerUrlInput) {
      openQrModal(qrServerUrlInput.value.trim(), false);
    }
  });

  // Модальное окно подтверждения удаления трека
  const deleteModal = ui.el('deleteTrackModal.root');
  const btnCancelDelete = ui.el('deleteTrackModal.cancelBtn');
  const btnConfirmDelete = ui.el('deleteTrackModal.confirmBtn');

  if (btnCancelDelete && deleteModal) {
    btnCancelDelete.addEventListener('click', () => {
      ui.closeModalElement(deleteModal);
      pendingTrackToDelete = null;
      onDeleteTrackCallback = null;
    });
  }

  if (btnConfirmDelete && deleteModal) {
    btnConfirmDelete.addEventListener('click', async () => {
      if (!pendingTrackToDelete) return;
      const track = pendingTrackToDelete;
      const fileCheckbox = ui.el('deleteTrackModal.deleteFileCheckbox');
      const deleteFile = fileCheckbox ? fileCheckbox.checked : true;

      btnConfirmDelete.disabled = true;
      btnConfirmDelete.innerHTML = '<span class="spinner" style="width: 14px; height: 14px; display: inline-block; border-width: 2px;"></span> Удаление...';

      try {
        await deleteTrack(track.id, deleteFile);
        ui.closeModalElement(deleteModal);
        showToast(`Трек «${track.artist} — ${track.title}» удален`, 'trash');

        // Очистка воспроизведения и очередей
        handleTrackDeleted(track.id);

        // Уведомление через глобальное событие
        window.dispatchEvent(new CustomEvent('track:deleted', { detail: { track, trackId: track.id } }));

        if (onDeleteTrackCallback) {
          onDeleteTrackCallback(track);
        }
      } catch (err) {
        console.error('Ошибка удаления трека:', err);
        showToast(err.message || 'Не удалось удалить трек');
      } finally {
        btnConfirmDelete.disabled = false;
        btnConfirmDelete.textContent = 'Удалить';
        pendingTrackToDelete = null;
        onDeleteTrackCallback = null;
      }
    });
  }

  // Модальное окно ручной загрузки треков с компьютера
  const uploadFilesList = ui.el('uploadModal.filesList');
  const dropZone = ui.el('uploadModal.dropZone');
  const fileInput = ui.el('uploadModal.fileInput');
  const submitUploadBtn = ui.el('uploadModal.submitBtn');

  ui.on('tracksView.uploadBtn', 'click', () => openUploadTracksModal());
  ui.on('uploadModal.closeBtn', 'click', () => hideUploadTracksModal());
  ui.on('uploadModal.cancelBtn', 'click', () => hideUploadTracksModal());

  ui.on('uploadModal.clearFilesBtn', 'click', () => {
    selectedUploadFiles = [];
    if (fileInput) fileInput.value = '';
    updateUploadModalUI();
  });

  if (uploadFilesList) {
    uploadFilesList.addEventListener('click', (e) => {
      const btn = e.target.closest('.upload-file-remove');
      if (btn) {
        const idx = parseInt(btn.dataset.index, 10);
        if (!isNaN(idx) && idx >= 0 && idx < selectedUploadFiles.length) {
          selectedUploadFiles.splice(idx, 1);
          updateUploadModalUI();
        }
      }
    });
  }

  if (dropZone && fileInput) {
    dropZone.addEventListener('click', (e) => {
      if (e.target !== fileInput) {
        fileInput.click();
      }
    });

    fileInput.addEventListener('change', (e) => {
      if (e.target.files && e.target.files.length > 0) {
        addFilesToUploadQueue(e.target.files);
        // Откладываем сброс value после завершения текущей диспетчеризации,
        // чтобы слушатели плагинов (например, batch_import для .txt) успели прочитать FileList.
        setTimeout(() => {
          fileInput.value = '';
        }, 0);
      }
    });

    ['dragenter', 'dragover'].forEach(eventName => {
      dropZone.addEventListener(eventName, (e) => {
        e.preventDefault();
        e.stopPropagation();
        dropZone.classList.add('dragover');
      });
    });

    ['dragleave', 'dragend'].forEach(eventName => {
      dropZone.addEventListener(eventName, (e) => {
        e.preventDefault();
        e.stopPropagation();
        dropZone.classList.remove('dragover');
      });
    });

    dropZone.addEventListener('drop', (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropZone.classList.remove('dragover');
      if (e.dataTransfer && e.dataTransfer.files) {
        addFilesToUploadQueue(e.dataTransfer.files);
      }
    });
  }

  // Безопасная обработка перетаскивания файлов в окно браузера
  window.addEventListener('dragover', (e) => {
    e.preventDefault();
  });
  window.addEventListener('drop', (e) => {
    e.preventDefault();
  });

  const tracksView = ui.el('tracksView.root');
  if (tracksView) {
    tracksView.addEventListener('drop', (e) => {
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        const hasAudio = Array.from(e.dataTransfer.files).some(isAudioFile);
        if (hasAudio) {
          openUploadTracksModal(e.dataTransfer.files);
        }
      }
    });
  }

  if (submitUploadBtn) {
    submitUploadBtn.addEventListener('click', async () => {
      if (selectedUploadFiles.length === 0) return;

      const filesToUpload = [...selectedUploadFiles];
      const progressSec = ui.el('uploadModal.progressSection');
      const progressBar = ui.el('uploadModal.progressBar');
      const progressPercent = ui.el('uploadModal.progressPercent');
      const progressStatus = ui.el('uploadModal.progressStatus');
      const errorEl = ui.el('uploadModal.error');
      const cancelBtn = ui.el('uploadModal.cancelBtn');

      submitUploadBtn.disabled = true;
      if (cancelBtn) cancelBtn.disabled = true;
      if (dropZone) dropZone.style.pointerEvents = 'none';
      if (errorEl) {
        errorEl.style.display = 'none';
        errorEl.textContent = '';
      }

      if (progressSec) progressSec.style.display = 'block';
      if (progressBar) progressBar.style.width = '0%';
      if (progressPercent) progressPercent.textContent = '0%';
      if (progressStatus) {
        progressStatus.textContent = `Загрузка ${filesToUpload.length} аудиофайлов...`;
      }

      try {
        const res = await uploadTrackFiles(filesToUpload, (percent, loaded, total) => {
          if (progressBar) progressBar.style.width = `${percent}%`;
          if (progressPercent) progressPercent.textContent = `${percent}%`;
          if (progressStatus) {
            if (percent >= 100) {
              progressStatus.textContent = 'Обработка и сохранение метаданных на сервере...';
            } else {
              progressStatus.textContent = `Загрузка: ${formatFileSize(loaded)} из ${formatFileSize(total)}`;
            }
          }
        });

        const uploaded = res.uploaded || [];
        const failed = res.failed || [];

        if (uploaded.length > 0) {
          let msg = `Загружено треков в фонотеку: ${uploaded.length}`;
          if (failed.length > 0) {
            msg += ` (${failed.length} с ошибками)`;
          }
          showToast(msg, 'checkCircle');
        } else if (failed.length > 0) {
          showToast(`Не удалось загрузить файлы: ${failed[0].error}`, 'xCircle');
        }

        hideUploadTracksModal();
        window.dispatchEvent(new CustomEvent('library:reload'));
      } catch (err) {
        console.error('Ошибка загрузки файлов:', err);
        if (errorEl) {
          errorEl.textContent = err.message || 'Ошибка при загрузке аудиофайлов на сервер';
          errorEl.style.display = 'block';
        }
        submitUploadBtn.disabled = false;
        if (cancelBtn) cancelBtn.disabled = false;
        if (dropZone) dropZone.style.pointerEvents = 'auto';
      }
    });
  }

  // --- Настройка модального окна Sentinel Connect (Выбор устройств) ---
  const modalDevices = ui.el('devicesModal.root');
  ui.on('player.connectBtn', 'click', () => openDevicesModal());
  ui.on('player.devicePill', 'click', () => openDevicesModal());
  ui.on('devicesModal.closeBtn', 'click', () => hideDevicesModal());
  if (modalDevices) {
    modalDevices.addEventListener('click', (e) => {
      if (e.target === modalDevices) hideDevicesModal();
    });
  }
  ui.on('devicesModal.refreshBtn', 'click', () => {
    refreshDevicesHttp();
    requestDevices();
  });
  ui.on('devicesModal.localCard', 'click', () => {
    selectPlaybackDevice(null);
    hideDevicesModal();
  });

  ui.delegate('devicesModal.remoteList', '.device-card', 'click', (_e, card) => {
    const devId = card.getAttribute('data-device-id');
    if (!devId) return;
    const targetDev = (state.availableDevices || []).find(d => d.id === devId);
    if (targetDev) {
      selectPlaybackDevice(targetDev);
      hideDevicesModal();
    }
  });

  window.addEventListener('sentinel:devices-changed', (e) => {
    if (modalDevices && modalDevices.classList.contains('active')) {
      renderDevicesListUI(e.detail || state.availableDevices);
    }
  });

  window.addEventListener('sentinel:device-selected', () => {
    if (modalDevices && modalDevices.classList.contains('active')) {
      renderDevicesListUI(state.availableDevices);
    }
  });
}


export function showAuthModal(isRegister = false) {
  window.location.replace('login.html');
}

export function hideAuthModal() {
  ui.closeModal('authModal.root');
}

export function showPlaylistModal() {
  if (ui.openModal('playlistModal.root')) {
    ui.el('playlistModal.titleInput')?.focus();
  }
}
window.showPlaylistModal = showPlaylistModal;

export function hidePlaylistModal() {
  ui.closeModal('playlistModal.root');
}

export function openAddToPlaylistModal(track) {
  pendingTrackForPlaylist = track;
  const modal = ui.el('addToPlaylistModal.root');
  const listContainer = ui.el('addToPlaylistModal.list');

  if (!modal || !listContainer) return;

  listContainer.innerHTML = '';
  if (state.playlists.length === 0) {
    listContainer.innerHTML = '<div style="color: var(--text-muted); padding: 12px;">Сначала создайте плейлист</div>';
  } else {
    state.playlists.forEach(pl => {
      const item = document.createElement('div');
      item.className = 'playlist-nav-item';
      item.style.padding = '10px 14px';
      item.innerHTML = `<span style="display: flex; align-items: center; gap: 8px;">${icon('folder', { size: 16 })} <span>${escapeHtml(pl.title)}</span></span>`;

      item.addEventListener('click', async () => {
        await addTrackToPlaylist(pl.id, track.id);
        ui.closeModalElement(modal);
        showToast(`Добавлено в плейлист «${pl.title}»`);
        if (onPlaylistCreatedCallback) onPlaylistCreatedCallback();
      });

      listContainer.appendChild(item);
    });
  }

  ui.openModalElement(modal);
}

export function openDeleteTrackModal(track, onDeleted = null) {
  pendingTrackToDelete = track;
  onDeleteTrackCallback = onDeleted;

  const modal = ui.el('deleteTrackModal.root');
  const coverEl = ui.el('deleteTrackModal.cover');
  if (!modal) return;

  if (coverEl) coverEl.src = buildCoverUrl(track);
  ui.setText('deleteTrackModal.title', track.title || 'Без названия');
  ui.setText('deleteTrackModal.artist', track.artist || 'Неизвестный исполнитель');
  ui.setValue('deleteTrackModal.deleteFileCheckbox', true);

  ui.openModalElement(modal);
}

export function hideDeleteTrackModal() {
  ui.closeModal('deleteTrackModal.root');
  pendingTrackToDelete = null;
  onDeleteTrackCallback = null;
}

export function openUploadTracksModal(initialFiles = null) {
  const modal = ui.el('uploadModal.root');
  if (!modal) return;

  const progressBar = ui.el('uploadModal.progressBar');
  const submitBtn = ui.el('uploadModal.submitBtn');
  const dropZone = ui.el('uploadModal.dropZone');
  const fileInput = ui.el('uploadModal.fileInput');

  ui.hide('uploadModal.progressSection');
  if (progressBar) progressBar.style.width = '0%';
  ui.setText('uploadModal.progressPercent', '0%');
  ui.setText('uploadModal.progressStatus', 'Загрузка файлов...');
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = 'Начать загрузку';
  }
  ui.setDisabled('uploadModal.cancelBtn', false);
  if (dropZone) dropZone.style.pointerEvents = 'auto';
  if (fileInput) fileInput.value = '';

  if (initialFiles) {
    addFilesToUploadQueue(initialFiles);
  } else {
    updateUploadModalUI();
  }

  // Динамический рендеринг расширений плагинов
  const uploadExtContainer = ui.el('uploadModal.pluginExtensions');
  if (uploadExtContainer && window.Sentinel && window.Sentinel.ui) {
    uploadExtContainer.innerHTML = '';
    window.Sentinel.ui.renderExtensionPoints('upload:modal', uploadExtContainer);
  }

  ui.openModalElement(modal);
}

export function hideUploadTracksModal() {
  ui.closeModal('uploadModal.root');
  selectedUploadFiles = [];
  updateUploadModalUI();
}

let cachedQrHosts = null;

function isDockerOrLoopbackHost(hostname) {
  if (!hostname) return true;
  if (hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '0.0.0.0') return true;
  const parts = hostname.split('.');
  if (parts.length === 4) {
    const p0 = parseInt(parts[0], 10);
    const p1 = parseInt(parts[1], 10);
    if (p0 === 172 && p1 >= 16 && p1 <= 31) return true;
  }
  return false;
}

export async function openQrModal(requestedHost = null, createNewSession = false) {
  if (!state.isAuthenticated) {
    showToast('Сначала выполните вход на сервере', 'alert');
    showAuthModal();
    return;
  }

  const modal = ui.el('qrConnectModal.root');
  const imgEl = ui.el('qrConnectModal.qrImg');
  const spinnerEl = ui.el('qrConnectModal.spinner');
  const errEl = ui.el('qrConnectModal.error');
  const hostInput = ui.el('qrConnectModal.serverUrlInput');
  const payloadInput = ui.el('qrConnectModal.payloadInput');
  const downloadBtn = ui.el('qrConnectModal.downloadBtn');

  if (!modal) return;
  modal.classList.add('active');

  if (errEl) {
    errEl.style.display = 'none';
    errEl.textContent = '';
  }
  if (imgEl) imgEl.style.display = 'none';
  if (spinnerEl) spinnerEl.style.display = 'flex';

  try {
    if (!cachedQrHosts) {
      cachedQrHosts = await fetchQrHosts();
    }

    let lanCandidate = cachedQrHosts ? cachedQrHosts.lan_url : null;
    if (window.location && window.location.hostname && !isDockerOrLoopbackHost(window.location.hostname)) {
      const port = window.location.port ? `:${window.location.port}` : '';
      const browserUrl = `${window.location.protocol}//${window.location.hostname}${port}`;
      if (!lanCandidate) {
        lanCandidate = browserUrl;
      } else {
        try {
          const parsed = new URL(lanCandidate);
          if (isDockerOrLoopbackHost(parsed.hostname)) {
            lanCandidate = browserUrl;
          }
        } catch (_) {
          lanCandidate = browserUrl;
        }
      }
    }

    let hostToUse = requestedHost;
    if (!hostToUse && hostInput && hostInput.value.trim()) {
      const val = hostInput.value.trim();
      try {
        const parsed = new URL(val);
        if (!isDockerOrLoopbackHost(parsed.hostname)) {
          hostToUse = val;
        }
      } catch (_) {}
    }
    if (!hostToUse) {
      hostToUse = lanCandidate;
    }

    const data = await fetchQrCode(hostToUse, createNewSession);

    if (hostInput && data.server_url) {
      hostInput.value = data.server_url;
    }
    if (payloadInput && data.payload_json) {
      payloadInput.value = data.payload_json;
    }
    if (imgEl && data.qr_image) {
      imgEl.src = data.qr_image;
      imgEl.style.display = 'block';
    }
    if (downloadBtn && data.qr_image) {
      downloadBtn.href = data.qr_image;
    }
    if (spinnerEl) spinnerEl.style.display = 'none';
  } catch (err) {
    console.error('Ошибка загрузки QR-кода:', err);
    if (spinnerEl) spinnerEl.style.display = 'none';
    if (errEl) {
      errEl.textContent = 'Не удалось загрузить QR-код: ' + (err.message || 'Ошибка сети');
      errEl.style.display = 'block';
    }
  }
}

export function hideQrModal() {
  ui.closeModal('qrConnectModal.root');
}

export function openDevicesModal() {
  const modal = ui.el('devicesModal.root');
  if (!modal) return;
  ui.openModalElement(modal);
  renderDevicesListUI(state.availableDevices);
  refreshDevicesHttp();
  requestDevices();
}
window.openDevicesModal = openDevicesModal;

export function hideDevicesModal() {
  ui.closeModal('devicesModal.root');
}
window.hideDevicesModal = hideDevicesModal;

export function renderDevicesListUI(devices) {
  const container = ui.el('devicesModal.remoteList');
  if (!container) return;

  const currentSelectedId = state.selectedRemoteDevice ? state.selectedRemoteDevice.id : null;
  const localCard = ui.el('devicesModal.localCard');
  const localActiveBadge = ui.el('devicesModal.localActiveBadge');
  const btnSelectLocal = ui.el('devicesModal.selectLocalBtn');

  if (localCard && localActiveBadge && btnSelectLocal) {
    const isLocalActive = !currentSelectedId;
    localCard.classList.toggle('active', isLocalActive);
    localActiveBadge.style.display = isLocalActive ? 'inline-block' : 'none';
    btnSelectLocal.style.display = isLocalActive ? 'none' : 'inline-block';
  }

  const rawList = Array.isArray(devices) ? devices : (state.availableDevices || []);
  const myId = getOrCreateDeviceId();
  const remoteList = rawList.filter(d => d.id !== myId);

  if (remoteList.length === 0) {
    container.innerHTML = `
      <div class="devices-empty-state">
        <span>Нет доступных устройств в домашней сети</span>
        <span style="font-size: 0.72rem; color: var(--text-muted, #94a3b8);">Включите Яндекс.Станцию или откройте Sentinel Music на телефоне</span>
      </div>
    `;
    return;
  }

  container.innerHTML = remoteList.map(dev => {
    const isSelected = currentSelectedId === dev.id;
    const isPlaying = Boolean(dev.is_playing);
    const trackName = dev.current_track ? `${escapeHtml(dev.current_track.artist || '')} — ${escapeHtml(dev.current_track.title || 'Трек')}` : null;

    const nameLower = (dev.name || '').toLowerCase();
    let iconName = 'speaker';
    let iconClass = 'speaker-icon';
    if (nameLower.includes('смартфон') || nameLower.includes('телефон') || nameLower.includes('android') || nameLower.includes('pixel') || nameLower.includes('samsung') || nameLower.includes('iphone')) {
      iconName = 'smartphone';
      iconClass = 'phone-icon';
    } else if (nameLower.includes('компьютер') || nameLower.includes('пк') || nameLower.includes('desktop') || nameLower.includes('ноутбук') || nameLower.includes('браузер') || (dev.type === 'player' && !nameLower.includes('станция'))) {
      iconName = 'monitor';
      iconClass = 'monitor-icon';
    }

    const descHtml = isPlaying
      ? `<span class="device-card-desc playing">${icon('play', { size: 10 })} Играет: ${trackName}</span>`
      : `<span class="device-card-desc"><span style="color: #4ade80;">●</span> В сети</span>`;

    const actionHtml = isSelected
      ? `<span class="device-active-badge">Активно</span>`
      : `<button type="button" class="btn-secondary btn-sm btn-select-remote" data-device-id="${escapeHtml(dev.id)}">Выбрать</button>`;

    return `
      <div class="device-card ${isSelected ? 'active' : ''}" data-device-id="${escapeHtml(dev.id)}">
        <div class="device-card-left">
          <div class="device-type-icon ${iconClass}">
            ${icon(iconName, { size: 20 })}
          </div>
          <div class="device-card-info">
            <div class="device-card-name">${escapeHtml(dev.name || 'Устройство')}</div>
            ${descHtml}
          </div>
        </div>
        <div class="device-card-action">
          ${actionHtml}
        </div>
      </div>
    `;
  }).join('');
}
