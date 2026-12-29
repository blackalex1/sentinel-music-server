# Папка `facade/` — единый UI-контракт фронтенда Sentinel Music

В этой папке описаны все семантические точки привязки интерфейса (`data-ui="..."`), через которые JS-логика работает с любыми темами и HTML-скинами из `themes/<theme-id>/`.

## Структура

- `index.js` — единая точка входа (`ui`, `UI_REGISTRY`, `UI_SECTIONS`, `UI_FIELDS`, `UI_PRIMITIVES`, `UI_PATTERNS`).
- `primitives.js` — стандарты кнопок (`BUTTON_VARIANTS`, `BUTTON_SIZES`), полей (`FIELD_CONTROLS`), состояний (`STATE_TONES`) и обязательные якоря расширений плагинов + список базовых CSS-токенов.
- `runtime.js` — движок фасада (`el`, `all`, `getValue`, `setValue`, `setText`, `setState`, `openModal`, `closeModal`, `on`, `delegate`, `bindActions`, `renderList`, `fillTemplate`, `auditDom`).
- `sections/` — модульные каталоги по областям интерфейса:
  - `shell/index.js` — `app`, `header`, `player`, `queue`, `lyrics`, `expandedPlayer`, `shared`.
  - `auth/index.js` — экран входа `login` (`login.html`).
  - `views/index.js` — `mainView`, `streamView`, `tracksView`, `playlistsView`, `duplicatesView`, `settingsView`.
  - `modals/index.js` — модальные окна приложения.

## Проверка полноты разметки в браузере

```js
console.log(window.uiFacade.getPrimitivesSummary());
console.table(window.uiFacade.auditDom({ excludeSections: ['auth'] }).missing);
```
