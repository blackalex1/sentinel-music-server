# Темы и скины интерфейса Sentinel Music

Эта папка позволяет создавать и переключать **любые темы оформления и альтернативные макеты экранов** без изменения JS-логики в `js/` и контрактов в `facade/`.

Базовая тема **`obsidian-glass`** (`themes/obsidian-glass/`) является эталоном и резервным слоем по умолчанию: если в вашей теме переопределён только CSS или один экран (`components/views/stream.html`, `components/auth/login.html` и т.д.), все остальные компоненты автоматически подтягиваются из `themes/obsidian-glass/`.

## Быстрый старт (3 шага)

1. **Создайте папку темы**, например `frontend/themes/my-design/`:
   - `theme.json` — паспорт темы (`id`, `name`, `badge`, `description`, `isDark`, `swatches`, `mode`: `"overlay"` или `"full"`, `replaceDefaultStyles`, `stylesheets`)
   - `css/theme.css` — ваши стили
   - *(опционально)* `components/shell/*.html`, `components/views/*.html`, `components/modals/*.html`, `components/auth/login.html` — собственные HTML-макеты
   - *(опционально)* `index.html` / `login.html` — полная замена входных страниц (для Web-режима)

2. **Проставьте фасадные ключи `data-ui="..."` в переопределённом HTML** (полный список ключей смотрите в `facade/sections/`):
   ```html
   <section id="viewPlaylists" data-ui="playlistsView.root" data-ui-kind="view" style="display: none;">
     <div data-ui="playlistsView.catalogSection">
       <button type="button" data-ui="playlistsView.createPlaylistBtn">+ Создать плейлист</button>
       <div id="playlistsGridContainer" data-ui="playlistsView.gridContainer"></div>
     </div>
     ...
   </section>
   ```
   Иконки в шаблонах можно задавать через `<i data-icon="play" data-icon-size="16"></i>` (они гидратируются автоматически) либо писать собственный `<svg>` / иконочный шрифт.

3. **Проверьте тему**:
   - На Web-сервере папка `themes/my-design/` обнаружится автоматически через `GET /api/themes`.
   - Для Desktop-клиента (Tauri) добавьте `"my-design"` в `themes/catalog.json` и синхронизируйте `desktop/frontend`.
   - Проверьте полноту разметки в консоли браузера:
     ```js
     console.table(window.uiFacade.auditDom({ excludeSections: ['auth'] }).missing);
     ```
