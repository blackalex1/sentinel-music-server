/**
 * Модуль конфигурации и управления токенами сессий.
 */

export const isTauri = typeof window !== 'undefined' && (
  !!window.__TAURI_INTERNALS__ ||
  !!window.__TAURI__ ||
  (window.location && (window.location.origin.includes('tauri') || window.location.protocol === 'tauri:' || window.location.origin.includes('1420')))
);

/**
 * Возвращает актуальный базовый адрес API сервера без завершающего слэша.
 */
export function getApiBase() {
  const host = (!isTauri && typeof window !== 'undefined' && window.location && window.location.origin && window.location.protocol.startsWith('http'))
    ? window.location.origin
    : (localStorage.getItem('music_server_host') || 'http://localhost:8000');
  return (host || 'http://localhost:8000').trim().replace(/\/+$/, '');
}

export function getServerHost() {
  return getApiBase();
}

// Экспортируем API_BASE для совместимости, вычисляя актуальное значение
export const API_BASE = getApiBase();

export function setServerHost(host) {
  let cleaned = host.trim().replace(/\/+$/, '');
  if (!cleaned.startsWith('http://') && !cleaned.startsWith('https://')) {
    cleaned = 'http://' + cleaned;
  }
  localStorage.setItem('music_server_host', cleaned);
}

export function getAuthToken() {
  return localStorage.getItem('music_service_token') || '';
}

export function setAuthToken(token) {
  if (token) {
    localStorage.setItem('music_service_token', token);
  } else {
    localStorage.removeItem('music_service_token');
    clearMediaToken();
  }
}

export function clearAuthToken() {
  localStorage.removeItem('music_service_token');
  clearMediaToken();
}

export function getMediaToken() {
  return localStorage.getItem('music_service_media_token') || '';
}

export function setMediaToken(mediaToken) {
  if (mediaToken) {
    localStorage.setItem('music_service_media_token', mediaToken);
    localStorage.setItem('music_service_media_token_ts', String(Date.now()));
  } else {
    clearMediaToken();
  }
}

export function clearMediaToken() {
  localStorage.removeItem('music_service_media_token');
  localStorage.removeItem('music_service_media_token_ts');
}

export function isMediaTokenStale(maxAgeMs = 4 * 3600 * 1000) {
  const mt = getMediaToken();
  if (!mt) return true;
  const ts = parseInt(localStorage.getItem('music_service_media_token_ts') || '0', 10);
  return !ts || (Date.now() - ts) > maxAgeMs;
}

export function buildCoverUrl(trackOrId, size = null) {
  const base = getApiBase();
  let trackId = trackOrId;
  if (trackOrId && typeof trackOrId === 'object') {
    const extCover = trackOrId.cover_url || trackOrId.coverUrl || '';
    if (extCover && typeof extCover === 'string') {
      const cleanCover = extCover.trim();
      const apiCoverPrefix = `${base}/api/covers/`;
      if (!cleanCover.startsWith(apiCoverPrefix) && !cleanCover.startsWith('/api/covers/')) {
        if (/^https?:\/\//i.test(cleanCover) && !/["'<>\r\n\t\s]/.test(cleanCover)) {
          return cleanCover;
        }
        trackId = trackOrId.id;
      } else {
        const match = cleanCover.match(/\/api\/covers\/(\d+)/);
        if (match) {
          trackId = parseInt(match[1], 10);
        }
      }
    } else {
      trackId = trackOrId.id;
    }
  }
  const numId = typeof trackId === 'number' ? trackId : parseInt(String(trackId), 10);
  if (!Number.isFinite(numId) || numId <= 0) return '';

  const params = [];
  if (size && size > 0) params.push(`size=${size}`);
  const mt = getMediaToken();
  if (mt) params.push(`mt=${encodeURIComponent(mt)}`);
  const q = params.length > 0 ? `?${params.join('&')}` : '';
  return `${base}/api/covers/${numId}${q}`;
}

export function buildStreamUrl(trackId) {
  const base = getApiBase();
  const mt = getMediaToken();
  return `${base}/api/stream/${trackId}${mt ? `?mt=${encodeURIComponent(mt)}` : ''}`;
}

export function buildPreviewUrl(candidateId) {
  const base = getApiBase();
  const mt = getMediaToken();
  return `${base}/api/tracks/candidates/preview?candidate_id=${encodeURIComponent(candidateId)}${mt ? `&mt=${encodeURIComponent(mt)}` : ''}`;
}

export function getCurrentUser() {
  try {
    const data = localStorage.getItem('music_service_user');
    return data ? JSON.parse(data) : null;
  } catch (_) {
    return null;
  }
}

export function setCurrentUser(user) {
  if (user) {
    localStorage.setItem('music_service_user', JSON.stringify(user));
  } else {
    localStorage.removeItem('music_service_user');
  }
}
