(function bootSentinelTheme() {
  var ALLOWED = {
    'obsidian-glass': true,
    'cyberpunk-dark': true,
    'minimal-blueprint': true,
    'light-clean': true
  };
  var DEFAULT_THEME = 'obsidian-glass';
  var themeId = DEFAULT_THEME;
  try {
    var saved = localStorage.getItem('sentinel_ui_theme');
    if (saved && ALLOWED[saved]) {
      themeId = saved;
    }
  } catch (_) {}
  var root = document.documentElement;
  if (root) {
    root.dataset.theme = themeId;
    root.style.colorScheme = themeId === 'light-clean' ? 'light' : 'dark';
  }
})();
