(function bootSentinelTheme() {
  var THEME_KEY = 'sentinel_ui_theme';
  var META_KEY = 'sentinel_ui_theme_meta';
  var DEFAULT_THEME = 'obsidian-glass';
  var VALID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

  function isValid(id) {
    return typeof id === 'string' && VALID_RE.test(id);
  }

  try {
    var root = document.documentElement;
    var page = (root && root.dataset && root.dataset.themePage) || 'app';
    var active = null;

    if (window.location && typeof window.location.search === 'string') {
      var params = new URLSearchParams(window.location.search);
      var qTheme = params.get('theme');
      if (isValid(qTheme)) {
        active = qTheme;
        try {
          localStorage.setItem(THEME_KEY, qTheme);
        } catch (_lsErr) {}
        document.cookie = 'sentinel_ui_theme=' + encodeURIComponent(qTheme) + '; path=/; max-age=31536000; SameSite=Lax';
      }
    }

    if (!active) {
      var saved = localStorage.getItem(THEME_KEY);
      active = isValid(saved) ? saved : DEFAULT_THEME;
    }

    root.dataset.theme = active;

    var cachedMeta = null;
    try {
      var rawMeta = localStorage.getItem(META_KEY);
      if (rawMeta) {
        var parsed = JSON.parse(rawMeta);
        if (parsed && parsed.id === active) {
          cachedMeta = parsed;
        }
      }
    } catch (_metaErr) {}

    var isDark = cachedMeta && typeof cachedMeta.isDark === 'boolean'
      ? cachedMeta.isDark
      : (active !== 'light-clean');
    root.style.colorScheme = isDark ? 'dark' : 'light';

    var head = document.head || document.getElementsByTagName('head')[0];
    if (!head) return;

    if (cachedMeta && cachedMeta.replaceDefaultStyles) {
      var baseLinks = document.querySelectorAll('link[data-base-theme-stylesheet="true"]');
      for (var i = 0; i < baseLinks.length; i++) {
        baseLinks[i].disabled = true;
      }
    }

    if (active !== DEFAULT_THEME) {
      var sheets = [];
      if (cachedMeta) {
        sheets = page === 'login' && Array.isArray(cachedMeta.loginStylesheets) && cachedMeta.loginStylesheets.length
          ? cachedMeta.loginStylesheets
          : (Array.isArray(cachedMeta.stylesheets) ? cachedMeta.stylesheets : []);
      } else {
        sheets = ['themes/' + active + '/css/theme.css'];
      }

      for (var j = 0; j < sheets.length; j++) {
        var href = String(sheets[j] || '').split('?')[0];
        if (!href) continue;
        var link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = href;
        link.setAttribute('data-theme-stylesheet', 'true');
        head.appendChild(link);
      }
    }
  } catch (_e) {
    document.documentElement.dataset.theme = DEFAULT_THEME;
    document.documentElement.style.colorScheme = 'dark';
  }
})();
