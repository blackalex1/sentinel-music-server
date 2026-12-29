/**
 * Контроллер страницы входа Sentinel Music, работающий через единый UI-фасад
 * и модульный загрузчик шаблона `components/auth/login.html` активной темы.
 */

import {
  getAuthToken,
  setAuthToken,
  setMediaToken,
  setCurrentUser,
  clearAuthToken,
  getServerHost,
  setServerHost,
  isTauri
} from './config.js';
import { checkAuthStatus, apiLogin, apiRegister, apiFetch } from './api.js';
import {
  initThemeEngine,
  getThemesCatalog,
  applyTheme,
  getActiveThemeId,
  loadComponentsBundle,
  LOGIN_COMPONENT_PATH
} from './core/themes.js';
import { hydrateIcons } from './core/icons.js';
import { ui } from '../facade/index.js';

let currentMode = 'login'; // 'login' | 'register' | 'token'

async function mountLoginView() {
  const activeId = await initThemeEngine({ page: 'login' });
  const bundle = await loadComponentsBundle(activeId, { paths: [LOGIN_COMPONENT_PATH], forceStatic: true });
  const html = bundle?.[LOGIN_COMPONENT_PATH];
  const page = ui.el('login.page') || document.body;
  if (!html) {
    throw new Error(`Отсутствует шаблон ${LOGIN_COMPONENT_PATH}`);
  }
  page.innerHTML = html;
  hydrateIcons(page);
  ui.applyContract(page);
  window.uiFacade = ui;
}

function renderLoginThemeStrip() {
  const strip = ui.el('login.themeStrip');
  if (!strip) return;
  const activeId = getActiveThemeId();
  const themes = getThemesCatalog();

  ui.renderList('login.themeStrip', themes, (theme, _idx, tplClone) => {
    const isActive = theme.id === activeId;
    if (tplClone) {
      const btn = tplClone.querySelector('[data-action="select-theme"]') || tplClone.firstElementChild;
      ui.fillTemplate(tplClone, {
        text: { name: theme.name },
        attrs: {
          'select-theme': {
            'data-theme-id': theme.id,
            title: theme.description || theme.name,
            'aria-pressed': isActive ? 'true' : 'false'
          },
          dot: {
            style: `background: ${(theme.swatches && theme.swatches[1]) || theme.swatches?.[0] || '#5e6ad2'}`
          }
        }
      });
      if (btn) btn.classList.toggle('active', isActive);
      return tplClone;
    }

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `login-theme-chip${isActive ? ' active' : ''}`;
    btn.dataset.action = 'select-theme';
    btn.dataset.themeId = theme.id;
    btn.title = theme.description || theme.name;

    const dot = document.createElement('span');
    dot.className = 'login-theme-dot';
    dot.style.background = (theme.swatches && theme.swatches[1]) || theme.swatches?.[0] || '#5e6ad2';

    const label = document.createElement('span');
    label.textContent = theme.name;

    btn.append(dot, label);
    return btn;
  }, { templateKey: 'login.themeChipTemplate' });
}

function setupThemeStripDelegation() {
  ui.delegate('login.themeStrip', '[data-action="select-theme"]', 'click', async (_e, target) => {
    const themeId = target.getAttribute('data-theme-id');
    if (!themeId) return;
    await applyTheme(themeId, { page: 'login' });
    renderLoginThemeStrip();
  });

  window.addEventListener('theme:changed', () => {
    renderLoginThemeStrip();
  });
}

function updateServerLabel() {
  const host = getServerHost();
  ui.setText('login.currentServerLabel', `Сервер: ${host}`);
  ui.setValue('login.serverHostInput', host);
}

function showError(msg) {
  ui.setText('login.errorText', msg);
  ui.show('login.errorBanner', { display: 'flex' });
}

function hideError() {
  ui.hide('login.errorBanner');
  ui.setText('login.errorText', '');
}

function setMode(mode) {
  currentMode = mode;
  hideError();

  const tabLogin = ui.el('login.tabLogin');
  const tabToken = ui.el('login.tabToken');
  const tabRegister = ui.el('login.tabRegister');
  const usernameInput = ui.el('login.usernameInput');
  const passwordInput = ui.el('login.passwordInput');
  const tokenInput = ui.el('login.tokenInput');
  const confirmInput = ui.el('login.confirmPasswordInput');

  if (mode === 'token') {
    if (tabToken) tabToken.classList.add('active');
    if (tabLogin) tabLogin.classList.remove('active');
    if (tabRegister) tabRegister.classList.remove('active');
    ui.hide('login.usernameGroup');
    if (usernameInput) usernameInput.required = false;
    ui.hide('login.passwordGroup');
    if (passwordInput) passwordInput.required = false;
    ui.hide('login.confirmPasswordGroup');
    if (confirmInput) confirmInput.required = false;
    ui.show('login.tokenGroup', { display: 'block' });
    if (tokenInput) tokenInput.required = true;
    ui.setText('login.submitBtnText', 'Войти по ключу');
    ui.setText('login.brandSubtitle', 'Вход по ключу доступа или данным QR-сопряжения');
    setTimeout(() => tokenInput && tokenInput.focus(), 50);
  } else if (mode === 'register') {
    if (tabRegister) tabRegister.classList.add('active');
    if (tabLogin) tabLogin.classList.remove('active');
    if (tabToken) tabToken.classList.remove('active');
    ui.show('login.usernameGroup', { display: 'block' });
    if (usernameInput) usernameInput.required = true;
    ui.show('login.passwordGroup', { display: 'block' });
    if (passwordInput) {
      passwordInput.required = true;
      passwordInput.autocomplete = 'new-password';
    }
    ui.show('login.confirmPasswordGroup', { display: 'block' });
    if (confirmInput) confirmInput.required = true;
    ui.hide('login.tokenGroup');
    if (tokenInput) tokenInput.required = false;
    ui.setText('login.submitBtnText', 'Зарегистрироваться');
    ui.setText('login.brandSubtitle', 'Создание нового профиля слушателя');
  } else {
    if (tabLogin) tabLogin.classList.add('active');
    if (tabToken) tabToken.classList.remove('active');
    if (tabRegister) tabRegister.classList.remove('active');
    ui.show('login.usernameGroup', { display: 'block' });
    if (usernameInput) usernameInput.required = true;
    ui.show('login.passwordGroup', { display: 'block' });
    if (passwordInput) {
      passwordInput.required = true;
      passwordInput.autocomplete = 'current-password';
    }
    ui.hide('login.confirmPasswordGroup');
    if (confirmInput) confirmInput.required = false;
    ui.hide('login.tokenGroup');
    if (tokenInput) tokenInput.required = false;
    ui.setText('login.submitBtnText', 'Войти в систему');
    ui.setText('login.brandSubtitle', 'Персональная фонотека и векторный Поток');
  }
}

async function executeTokenLogin(rawInput) {
  hideError();
  let token = (rawInput || '').trim();
  let serverHost = getServerHost();
  let username = 'admin';

  if (!token) {
    showError('Пожалуйста, введите ключ или строку JSON.');
    return;
  }

  if (token.startsWith('{') && token.endsWith('}')) {
    try {
      const data = JSON.parse(token);
      if (data.token) token = String(data.token).trim();
      if (data.url) {
        serverHost = String(data.url).trim().replace(/\/+$/, '');
        setServerHost(serverHost);
        updateServerLabel();
      }
      if (data.username) username = String(data.username);
    } catch (_) {
      showError('Не удалось разобрать строку JSON. Проверьте формат.');
      return;
    }
  }

  const submitBtn = ui.el('login.submitBtn');
  const submitBtnText = ui.el('login.submitBtnText');
  if (submitBtn) submitBtn.disabled = true;
  const originalText = submitBtnText ? submitBtnText.textContent : 'Войти';
  if (submitBtnText) submitBtnText.textContent = 'Проверка ключа...';

  try {
    const targetUrl = `${serverHost.replace(/\/+$/, '')}/api/auth/me`;
    const res = await fetch(targetUrl, {
      headers: { Authorization: `Bearer ${token}` }
    });

    if (res.ok) {
      const userData = await res.json().catch(() => ({ username }));
      setAuthToken(token);
      if (userData.media_token) setMediaToken(userData.media_token);
      setCurrentUser(userData.username ? userData : { username });
      window.location.replace('index.html');
    } else {
      const err = await res.json().catch(() => ({}));
      showError(err.detail || 'Ключ доступа недействителен или срок его действия истек.');
      if (submitBtn) submitBtn.disabled = false;
      if (submitBtnText) submitBtnText.textContent = originalText;
    }
  } catch (_) {
    showError(`Не удалось соединиться с сервером (${serverHost}). Убедитесь, что сервер запущен, доступен по сети и разрешает подключения (CORS).`);
    ui.show('login.serverHostForm', { display: 'flex' });
    if (submitBtn) submitBtn.disabled = false;
    if (submitBtnText) submitBtnText.textContent = originalText;
  }
}

function checkAutoTokenJson(val) {
  if (!val) return false;
  const trimmed = val.trim();
  if (trimmed.startsWith('{') && (trimmed.includes('"token"') || trimmed.includes('"url"'))) {
    try {
      const parsed = JSON.parse(trimmed);
      if (parsed.token) {
        setMode('token');
        ui.setValue('login.tokenInput', trimmed);
        executeTokenLogin(trimmed);
        return true;
      }
    } catch (_) {}
  }
  return false;
}

async function initLoginPage() {
  await mountLoginView();
  renderLoginThemeStrip();
  setupThemeStripDelegation();
  updateServerLabel();

  ui.on('login.toggleServerBtn', 'click', () => {
    const form = ui.el('login.serverHostForm');
    if (!form) return;
    const isHidden = form.style.display === 'none';
    form.style.display = isHidden ? 'flex' : 'none';
    if (isHidden) ui.el('login.serverHostInput')?.focus();
  });

  const applyServerHost = () => {
    const newHost = String(ui.getValue('login.serverHostInput') || '').trim();
    if (newHost) {
      setServerHost(newHost);
      updateServerLabel();
      ui.hide('login.serverHostForm');
      window.location.reload();
    }
  };

  ui.on('login.saveHostBtn', 'click', applyServerHost);
  ui.on('login.serverHostInput', 'keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      applyServerHost();
    }
  });

  ui.on('login.togglePasswordBtn', 'click', () => {
    const pwdInput = ui.el('login.passwordInput');
    const toggleBtn = ui.el('login.togglePasswordBtn');
    if (!pwdInput) return;
    const isPwd = pwdInput.type === 'password';
    pwdInput.type = isPwd ? 'text' : 'password';
    if (toggleBtn) toggleBtn.style.color = isPwd ? 'var(--primary)' : 'var(--text-muted)';
  });

  ui.on('login.tabLogin', 'click', () => setMode('login'));
  ui.on('login.tabToken', 'click', () => setMode('token'));
  ui.on('login.tabRegister', 'click', () => setMode('register'));

  ui.on('login.usernameInput', 'input', (e) => checkAutoTokenJson(e.target.value));
  ui.on('login.usernameInput', 'paste', (e) => {
    const pasted = (e.clipboardData || window.clipboardData)?.getData('text');
    if (pasted && checkAutoTokenJson(pasted)) e.preventDefault();
  });

  ui.on('login.tokenInput', 'input', (e) => {
    const val = e.target.value.trim();
    if (val.startsWith('{') && val.endsWith('}') && val.includes('"token"')) {
      executeTokenLogin(val);
    }
  });
  ui.on('login.tokenInput', 'paste', (e) => {
    const pasted = (e.clipboardData || window.clipboardData)?.getData('text');
    if (pasted && checkAutoTokenJson(pasted)) e.preventDefault();
  });

  ui.on('login.form', 'submit', async (e) => {
    e.preventDefault();
    hideError();

    if (currentMode === 'token') {
      await executeTokenLogin(String(ui.getValue('login.tokenInput') || '').trim());
      return;
    }

    const username = String(ui.getValue('login.usernameInput') || '').trim();
    const password = String(ui.getValue('login.passwordInput') || '').trim();

    if (!username || !password) {
      showError('Пожалуйста, заполните имя пользователя и пароль.');
      return;
    }

    if (currentMode === 'register') {
      const confirmPassword = String(ui.getValue('login.confirmPasswordInput') || '').trim();
      if (password !== confirmPassword) {
        showError('Введенные пароли не совпадают.');
        ui.el('login.confirmPasswordInput')?.focus();
        return;
      }
      if (password.length < 4) {
        showError('Пароль должен содержать не менее 4 символов.');
        ui.el('login.passwordInput')?.focus();
        return;
      }
    }

    const submitBtn = ui.el('login.submitBtn');
    const submitBtnText = ui.el('login.submitBtnText');
    if (submitBtn) submitBtn.disabled = true;
    const originalText = submitBtnText ? submitBtnText.textContent : 'Войти';
    if (submitBtnText) submitBtnText.textContent = 'Проверка...';

    try {
      const res = currentMode === 'register'
        ? await apiRegister(username, password)
        : await apiLogin(username, password);
      const data = await res.json();

      if (res.ok && data.token) {
        setAuthToken(data.token);
        if (data.media_token) setMediaToken(data.media_token);
        setCurrentUser({ username: data.username || username });
        window.location.replace('index.html');
      } else {
        showError(data.detail || 'Неверное имя пользователя или пароль.');
        if (submitBtn) submitBtn.disabled = false;
        if (submitBtnText) submitBtnText.textContent = originalText;
      }
    } catch (_) {
      const currentHost = getServerHost();
      showError(`Не удалось соединиться с сервером (${currentHost}). Убедитесь, что сервер запущен, доступен по сети и разрешает подключения (CORS).`);
      ui.show('login.serverHostForm', { display: 'flex' });
      if (submitBtn) submitBtn.disabled = false;
      if (submitBtnText) submitBtnText.textContent = originalText;
    }
  });

  // 1. Проверяем, авторизован ли пользователь уже
  const existingToken = getAuthToken();
  if (existingToken) {
    try {
      const res = await apiFetch('/api/auth/me');
      if (res.ok) {
        window.location.replace('index.html');
        return;
      }
      if (res.status === 401 || res.status === 403) {
        clearAuthToken();
      }
    } catch (_) {}
  }

  // 2. Проверяем статус инициализации сервера
  try {
    const status = await checkAuthStatus();
    if (status && !status.initialized) {
      ui.show('login.infoBanner', { display: 'flex' });
      ui.hide('login.tabs');
      setMode('register');
      ui.setText('login.submitBtnText', 'Создать администратора');
      ui.setText('login.brandSubtitle', 'Первоначальная настройка Sentinel Music');
    }
  } catch (err) {
    console.warn('Не удалось запросить статус инициализации сервера:', err);
    if (isTauri) {
      ui.show('login.serverHostForm', { display: 'flex' });
    }
  }
}

document.addEventListener('DOMContentLoaded', () => {
  initLoginPage().catch((err) => {
    console.error('[LoginApp] Критическая ошибка инициализации экрана входа:', err);
  });
});
