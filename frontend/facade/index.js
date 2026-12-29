/**
 * Единая точка входа UI-фасада Sentinel Music.
 *
 * Экспорты:
 *  - `UI_SECTIONS` / `UI_REGISTRY` / `UI_FIELDS`: реестр всех контрактов интерфейса по разделам.
 *  - `UI_PRIMITIVES` / `UI_PATTERNS`: стандарты примитивов и обязательные якоря плагинов.
 *  - `ui`: runtime-фасад, связывающий JS-логику с темами через атрибуты `data-ui`.
 */

import { createUiFacade, flattenUiRegistry, UI_ELEMENT_KINDS } from './runtime.js';
import {
  BUTTON_SIZES,
  BUTTON_VARIANTS,
  FIELD_CONTROLS,
  STATE_TONES,
  UI_PATTERNS,
  UI_PRIMITIVES
} from './primitives.js';
import { shellSection } from './sections/shell/index.js';
import { authSection } from './sections/auth/index.js';
import { viewsSection } from './sections/views/index.js';
import { modalsSection } from './sections/modals/index.js';

export const UI_SECTIONS = Object.freeze({
  shell: shellSection,
  auth: authSection,
  views: viewsSection,
  modals: modalsSection
});

export const UI_REGISTRY = Object.freeze({
  ...shellSection,
  ...authSection,
  ...viewsSection,
  ...modalsSection
});

export const UI_FIELDS = flattenUiRegistry(UI_REGISTRY);

export const ui = createUiFacade(UI_REGISTRY);

export {
  BUTTON_SIZES,
  BUTTON_VARIANTS,
  FIELD_CONTROLS,
  STATE_TONES,
  UI_ELEMENT_KINDS,
  UI_PATTERNS,
  UI_PRIMITIVES,
  createUiFacade,
  flattenUiRegistry
};
