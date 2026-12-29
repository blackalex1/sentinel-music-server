/**
 * Главный модуль входа музыкального сервиса Sentinel Music.
 * Инициализирует аудио-движок, UI, Поток, караоке и горячие клавиши.
 */

import { state, updateState } from './core/state.js';
import { getAuthToken, clearAuthToken, setMediaToken, getMediaToken, isMediaTokenStale } from './config.js';
import { apiFetch, checkAuthStatus, ensureMediaToken } from './api.js';
import { initPlayer, togglePlay, nextTrack, prevTrack, seekTime, setVolume, toggleMute, toggleShuffle, toggleRepeat, restorePlaybackSession, restorePlaybackFromRemote } from './player.js';
import { initStream } from './services/stream.js';
import { initLyrics, toggleLyricsOverlay } from './lyrics.js';
import { initQueueUI, toggleQueueDrawer } from './queue.js';
import { initUI, switchView, loadLibraryTracks, loadPlaylistsData, showAuthModal, updateUserInfoUI, loadDuplicates, toggleEqualizerModal } from './ui.js';
import { toggleExpandedPlayer } from './ui/expandedPlayer.js';
import { mountLayout } from './components/layout.js';
import { initRemoteConnect } from './services/remote.js';
import { loadFrontendPlugins } from './pluginLoader.js';
import { openExternalUrl } from './ui/settings.js';
import { initThemeEngine } from './core/themes.js';
import { ui } from '../facade/index.js';

document.addEventListener('DOMContentLoaded', async () => {
  window.uiFacade = ui;

  const token = getAuthToken();
  if (!token) {
    window.location.replace('login.html');
    return;
  }

  // Регистрируем редирект на авторизацию до загрузки бандла компонентов
  window.addEventListener('auth:required', () => {
    window.location.replace('login.html');
  });

  // 0. Загружаем каталог тем и подключаем стили активной темы
  await initThemeEngine({ page: 'app' });

  // 1. Модульная сборка и монтирование HTML-компонентов активной темы
  const mounted = await mountLayout(ui.el('app.root') || document.getElementById('app'));
  if (!mounted) {
    window.location.replace('login.html');
    return;
  }

  // 2. Инициализация всех подсистем
  initPlayer();
  initStream();
  initLyrics();
  initQueueUI();
  initUI();

  // 2.1 Мгновенное восстановление сохраненной сессии воспроизведения (трек, очередь, позиция)
  restorePlaybackSession();

  // 3. Регистрация глобальных горячих клавиш
  setupGlobalHotkeys();

  // 4. Авторизация и первичная загрузка данных
  await bootstrapApp();
});

async function bootstrapApp() {
  const token = getAuthToken();

  if (token) {
    try {
      const res = await apiFetch('/api/auth/me');
      if (res.ok) {
        const user = await res.json();
        if (user.media_token) {
          setMediaToken(user.media_token);
        } else if (!getMediaToken() || isMediaTokenStale()) {
          await ensureMediaToken(true);
        }
        updateState('isAuthenticated', true);
        updateState('currentUser', user);
        updateUserInfoUI(user);

        // Гарантируем загрузку плагинов при подтверждении сессии
        await loadFrontendPlugins();
        window.dispatchEvent(new CustomEvent('plugins:loaded'));

        // Инициализация удаленного управления Sentinel Connect
        initRemoteConnect();

        // Загрузка начальной фонотеки
        await loadLibraryTracks();
        await loadPlaylistsData();
        if (user.is_admin) {
          loadDuplicates();
        } else {
          ui.hide('app.navDuplicatesBtn');
        }

        // Проверяем актуальность сессии воспроизведения с сервера (например, слушали на телефоне)
        try {
          const statusRes = await apiFetch('/api/remote/status');
          if (statusRes.ok) {
            const statusData = await statusRes.json();
            const remoteSession = statusData?.last_playback_session;
            if (remoteSession && remoteSession.current_track) {
              const serverTimestamp = remoteSession.saved_at ? (remoteSession.saved_at * 1000) : 0;
              let localTimestamp = 0;
              try {
                const rawLocal = localStorage.getItem('sentinel_playback_session');
                if (rawLocal) {
                  const parsed = JSON.parse(rawLocal);
                  localTimestamp = parsed.timestamp || 0;
                }
              } catch (_) {}

              // Если на сервере сессия новее, чем в localStorage на ПК, или на ПК вообще не было трека,
              // или если трек отличается и время сервера больше или равно локальному
              const isDiffTrack = !state.currentTrack || state.currentTrack.id !== remoteSession.current_track.id;
              if (isDiffTrack && (serverTimestamp >= localTimestamp || localTimestamp === 0)) {
                console.log('[Remote] Найдена более свежая сессия воспроизведения с другого устройства:', remoteSession.current_track.title);
                restorePlaybackFromRemote(remoteSession);
              }
            }
          }
        } catch (e) {
          console.warn('[Remote] Ошибка запроса серверной сессии:', e);
        }
        return;
      }
      if (res.status === 401 || res.status === 403) {
        clearAuthToken();
        window.location.replace('login.html');
        return;
      }
      // Временная ошибка сервера (5xx): сохраняем токен, инициализируем локальный режим/ожидание
      console.warn(`Сервер вернул статус ${res.status} при проверке сессии; токен сохранён.`);
      return;
    } catch (e) {
      console.warn('Ошибка сети при проверке сессии (сервер недоступен?), токен сохранён:', e);
      return;
    }
  }

  // Токен отсутствует — перенаправляем на страницу авторизации
  window.location.replace('login.html');
}

/**
 * Глобальные горячие клавиши управления плеером (Space, стрелки, M, L).
 */
function setupGlobalHotkeys() {
  window.addEventListener('keydown', (e) => {
    // Игнорируем горячие клавиши, если фокус в поле ввода (поиск, логин и т.д.)
    const tag = document.activeElement ? document.activeElement.tagName.toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea') return;

    switch (e.code) {
      case 'Space':
        e.preventDefault();
        togglePlay();
        break;

      case 'ArrowLeft':
        e.preventDefault();
        if (e.shiftKey) {
          prevTrack();
        } else {
          seekRelative(-5);
        }
        break;

      case 'ArrowRight':
        e.preventDefault();
        if (e.shiftKey) {
          nextTrack();
        } else {
          seekRelative(5);
        }
        break;

      case 'ArrowUp':
        e.preventDefault();
        setVolume(Math.min(1, state.volume + 0.05));
        break;

      case 'ArrowDown':
        e.preventDefault();
        setVolume(Math.max(0, state.volume - 0.05));
        break;

      case 'KeyM':
        toggleMute();
        break;

      case 'KeyL':
        // Переключение всплывающего окна текстов песен
        if (ui.el('expandedPlayer.overlay')?.classList.contains('active')) {
          toggleExpandedPlayer(false);
          toggleLyricsOverlay(true);
        } else {
          toggleLyricsOverlay();
        }
        break;

      case 'KeyQ':
        // Переключение панели Очереди воспроизведения
        if (ui.el('expandedPlayer.overlay')?.classList.contains('active')) {
          toggleExpandedPlayer(false);
          toggleQueueDrawer(true);
        } else {
          toggleQueueDrawer();
        }
        break;

      case 'KeyS':
        toggleShuffle();
        break;

      case 'KeyR':
        toggleRepeat();
        break;

      case 'KeyE':
        toggleEqualizerModal();
        break;
    }
  });
}

function seekRelative(deltaSeconds) {
  const audio = ui.el('app.audioElement');
  if (audio && audio.duration) {
    seekTime(Math.max(0, Math.min(audio.duration, audio.currentTime + deltaSeconds)));
  }
}

// Перехват внешних ссылок с target="_blank" для открытия в системном браузере
document.addEventListener('click', (e) => {
  const anchor = e.target.closest('a[target="_blank"]');
  if (!anchor || !anchor.href) return;
  try {
    const rawHref = anchor.getAttribute('href') || '';
    if (rawHref === '#' || rawHref.startsWith('javascript:')) return;

    const url = new URL(anchor.href, window.location.href);
    if (url.origin === window.location.origin || url.hostname === 'tauri.localhost' || url.protocol === 'tauri:') {
      return;
    }
    if (url.protocol === 'http:' || url.protocol === 'https:') {
      e.preventDefault();
      openExternalUrl(anchor.href);
    }
  } catch (_) {}
});
