/**
 * Sentinel Music UI Facade Runtime
 *
 * Резолвит элементы интерфейса строго по семантическим контрактам `data-ui`
 * (с поддержкой `selector` только для коллекций `kind: "collection"`).
 * Позволяет темам в `themes/<id>/` свободно менять CSS и HTML-разметку
 * без правки JS-контроллеров.
 */

export const UI_ELEMENT_KINDS = Object.freeze({
  OVERLAY: 'overlay',
  MODAL: 'modal',
  VIEW: 'view',
  SECTION: 'section',
  FORM: 'form',
  ACTION: 'action',
  FIELD: 'field',
  TEXT: 'text',
  STATE: 'state',
  LIST: 'list',
  COLLECTION: 'collection',
  PROGRESS: 'progress',
  CONTAINER: 'container',
  MEDIA: 'media',
  TEMPLATE: 'template'
});

function isDescriptor(node) {
  return Boolean(node && typeof node === 'object' && typeof node.kind === 'string');
}

/**
 * Разворачивает вложенное дерево реестра UI в плоский Map<dotKey, descriptor>.
 */
export function flattenUiRegistry(registry, prefix = '', out = new Map()) {
  if (!registry || typeof registry !== 'object') return out;

  for (const [k, value] of Object.entries(registry)) {
    if (!value || typeof value !== 'object') continue;
    const fullKey = prefix ? `${prefix}.${k}` : k;

    if (isDescriptor(value)) {
      const normalized = Object.freeze({
        ...value,
        key: fullKey,
        dataUi: value.dataUi || fullKey
      });
      out.set(fullKey, normalized);
    } else {
      flattenUiRegistry(value, fullKey, out);
    }
  }
  return out;
}

function buildDataUiSelector(dataUi) {
  return `[data-ui="${String(dataUi).replace(/"/g, '\\"')}"]`;
}

function queryFirst(root, selector) {
  if (!root || !selector || typeof root.querySelector !== 'function') return null;
  try {
    return root.querySelector(selector);
  } catch (_) {
    return null;
  }
}

function queryAll(root, selector) {
  if (!root || !selector || typeof root.querySelectorAll !== 'function') return [];
  try {
    return Array.from(root.querySelectorAll(selector));
  } catch (_) {
    return [];
  }
}

function resolveDescriptorElement(meta, root = document) {
  if (!meta || !root) return null;

  const byContract = queryFirst(root, buildDataUiSelector(meta.dataUi));
  if (byContract) return byContract;

  if (meta.kind === UI_ELEMENT_KINDS.COLLECTION && meta.selector) {
    return queryFirst(root, meta.selector);
  }

  return null;
}

function resolveDescriptorElements(meta, root = document) {
  if (!meta || !root) return [];

  const byContract = queryAll(root, buildDataUiSelector(meta.dataUi));
  if (byContract.length > 0) return byContract;

  if (meta.kind === UI_ELEMENT_KINDS.COLLECTION && meta.selector) {
    return queryAll(root, meta.selector);
  }

  return [];
}

function getControlElement(el) {
  if (!el) return null;
  if (el.matches && el.matches('input, select, textarea, button')) return el;
  if (typeof el.querySelector === 'function') {
    const nested = el.querySelector('input, select, textarea');
    if (nested) return nested;
  }
  return el;
}

function readControlValue(el, meta = null) {
  const ctrl = getControlElement(el);
  if (!ctrl) return null;

  if (ctrl.tagName === 'INPUT') {
    const t = (ctrl.type || '').toLowerCase();
    if (t === 'checkbox') return Boolean(ctrl.checked);
    if (t === 'number' || t === 'range') {
      if (ctrl.value === '') return meta?.valueType === 'number' ? 0 : '';
      const num = Number(ctrl.value);
      return Number.isNaN(num) ? ctrl.value : num;
    }
    if (t === 'radio') {
      const form = ctrl.form || document;
      const checked = form.querySelector(`input[name="${ctrl.name}"]:checked`);
      return checked ? checked.value : null;
    }
  }

  if (ctrl.value !== undefined) {
    if (meta?.valueType === 'number' && ctrl.value !== '') {
      const num = Number(ctrl.value);
      if (!Number.isNaN(num)) return num;
    }
    return ctrl.value;
  }

  return ctrl.textContent;
}

function writeControlValue(el, value) {
  const ctrl = getControlElement(el);
  if (!ctrl) return false;

  if (ctrl.tagName === 'INPUT' && (ctrl.type || '').toLowerCase() === 'checkbox') {
    ctrl.checked = Boolean(value);
    return true;
  }

  if (ctrl.value !== undefined) {
    ctrl.value = value ?? '';
    return true;
  }

  ctrl.textContent = value ?? '';
  return true;
}

/**
 * Создаёт экземпляр единого UI-фасада для переданного реестра контрактов.
 */
export function createUiFacade(registry) {
  const flatMap = flattenUiRegistry(registry);

  function getMeta(key) {
    return flatMap.get(key) || null;
  }

  function requireMeta(key) {
    const meta = flatMap.get(key);
    if (!meta) {
      throw new Error(`[UI Facade] Неизвестный ключ интерфейса "${key}"`);
    }
    return meta;
  }

  function el(key, root = document) {
    const meta = flatMap.get(key);
    if (!meta) return null;
    return resolveDescriptorElement(meta, root);
  }

  function all(key, root = document) {
    const meta = flatMap.get(key);
    if (!meta) return [];
    return resolveDescriptorElements(meta, root);
  }

  function exists(key, root = document) {
    return Boolean(el(key, root));
  }

  function getValue(key, root = document) {
    const meta = flatMap.get(key);
    if (!meta) return null;
    const node = resolveDescriptorElement(meta, root);
    return readControlValue(node, meta);
  }

  function setValue(key, value, root = document) {
    const meta = flatMap.get(key);
    if (!meta) return false;
    const node = resolveDescriptorElement(meta, root);
    return writeControlValue(node, value);
  }

  function setText(key, text, root = document) {
    const node = el(key, root);
    if (!node) return false;
    node.textContent = text == null ? '' : String(text);
    return true;
  }

  function setHtml(key, html, root = document) {
    const node = el(key, root);
    if (!node) return false;
    node.innerHTML = html == null ? '' : String(html);
    return true;
  }

  function setState(key, state, root = document) {
    const node = el(key, root);
    if (!node || !node.setAttribute) return false;
    if (state === null || state === undefined || state === '') {
      node.removeAttribute('data-state');
    } else {
      node.setAttribute('data-state', String(state));
    }
    return true;
  }

  function setVisible(key, visible, { display = '', important = false } = {}, root = document) {
    const node = el(key, root);
    if (!node || !node.style) return false;
    const val = visible ? display : 'none';
    if (important && typeof node.style.setProperty === 'function') {
      if (val) {
        node.style.setProperty('display', val, 'important');
      } else {
        node.style.removeProperty('display');
      }
    } else {
      node.style.display = val;
    }
    return true;
  }

  function show(key, opts = {}, root = document) {
    return setVisible(key, true, opts, root);
  }

  function hide(key, opts = {}, root = document) {
    return setVisible(key, false, opts, root);
  }

  function setDisabled(key, disabled, root = document) {
    const node = el(key, root);
    if (!node) return false;
    node.disabled = Boolean(disabled);
    return true;
  }

  function toggleClass(key, className, force, root = document) {
    const node = el(key, root);
    if (!node || !node.classList) return false;
    if (force === undefined) {
      node.classList.toggle(className);
    } else {
      node.classList.toggle(className, Boolean(force));
    }
    return true;
  }

  function openModalElement(modalEl) {
    if (!modalEl || !modalEl.classList) return false;
    modalEl.classList.add('active');
    return true;
  }

  function closeModalElement(modalEl) {
    if (!modalEl || !modalEl.classList) return false;
    modalEl.classList.remove('active');
    return true;
  }

  function openModal(key, root = document) {
    const node = el(key, root);
    return openModalElement(node);
  }

  function closeModal(key, root = document) {
    const node = el(key, root);
    return closeModalElement(node);
  }

  function on(key, eventName, handler, options, root = document) {
    const meta = flatMap.get(key);
    if (!meta || typeof handler !== 'function') return () => {};
    const targets = meta.kind === UI_ELEMENT_KINDS.COLLECTION
      ? all(key, root)
      : [el(key, root)].filter(Boolean);

    targets.forEach((t) => {
      if (typeof t.addEventListener === 'function') {
        t.addEventListener(eventName, handler, options);
      }
    });

    return () => {
      targets.forEach((t) => {
        if (typeof t.removeEventListener === 'function') {
          t.removeEventListener(eventName, handler, options);
        }
      });
    };
  }

  function delegate(containerKey, childSelector, eventName, handler, options, root = document) {
    const container = el(containerKey, root);
    if (!container || typeof handler !== 'function' || typeof container.addEventListener !== 'function') {
      return () => {};
    }

    const wrapped = (e) => {
      const target = e.target && typeof e.target.closest === 'function'
        ? e.target.closest(childSelector)
        : null;
      if (target && container.contains(target)) {
        handler(e, target);
      }
    };

    container.addEventListener(eventName, wrapped, options);
    return () => container.removeEventListener(eventName, wrapped, options);
  }

  function bindActions(actionMap, { root = document, event = 'click' } = {}) {
    const unsubs = [];
    for (const [key, handler] of Object.entries(actionMap || {})) {
      if (typeof handler === 'function') {
        unsubs.push(on(key, event, handler, undefined, root));
      }
    }
    return () => unsubs.forEach((fn) => fn());
  }

  function readGroup(prefix, root = document) {
    const p = prefix.endsWith('.') ? prefix : `${prefix}.`;
    const out = {};
    for (const [key, meta] of flatMap.entries()) {
      if (!key.startsWith(p)) continue;
      if (meta.kind !== UI_ELEMENT_KINDS.FIELD) continue;
      const fieldName = key.slice(p.length);
      if (fieldName.includes('.')) continue;
      out[fieldName] = getValue(key, root);
    }
    return out;
  }

  function fillGroup(prefix, data = {}, root = document) {
    const p = prefix.endsWith('.') ? prefix : `${prefix}.`;
    for (const [k, v] of Object.entries(data)) {
      const fullKey = `${p}${k}`;
      if (flatMap.has(fullKey)) {
        setValue(fullKey, v, root);
      }
    }
  }

  function fillTemplate(fragmentOrEl, payload = {}) {
    if (!fragmentOrEl) return fragmentOrEl;
    const { text = {}, html = {}, values = {}, states = {}, attrs = {} } = payload;

    for (const [slot, val] of Object.entries(text)) {
      const target = queryFirst(fragmentOrEl, `[data-slot="${slot}"]`);
      if (target) target.textContent = val == null ? '' : String(val);
    }
    for (const [slot, val] of Object.entries(html)) {
      const target = queryFirst(fragmentOrEl, `[data-slot="${slot}"]`);
      if (target) target.innerHTML = val == null ? '' : String(val);
    }
    for (const [slot, val] of Object.entries(values)) {
      const target = queryFirst(fragmentOrEl, `[data-slot="${slot}"], [data-action="${slot}"]`);
      if (target) writeControlValue(target, val);
    }
    for (const [slot, stateVal] of Object.entries(states)) {
      const target = queryFirst(fragmentOrEl, `[data-slot="${slot}"], [data-action="${slot}"]`);
      if (target && target.setAttribute) {
        if (stateVal == null || stateVal === '') target.removeAttribute('data-state');
        else target.setAttribute('data-state', String(stateVal));
      }
    }
    for (const [slot, attrMap] of Object.entries(attrs)) {
      const target = queryFirst(fragmentOrEl, `[data-slot="${slot}"], [data-action="${slot}"]`);
      if (target && attrMap && typeof attrMap === 'object' && target.setAttribute) {
        for (const [attrName, attrVal] of Object.entries(attrMap)) {
          if (attrVal == null) target.removeAttribute(attrName);
          else target.setAttribute(attrName, String(attrVal));
        }
      }
    }
    return fragmentOrEl;
  }

  function renderList(listKey, items, renderItem, { templateKey = null, emptyState = null, root = document } = {}) {
    const container = el(listKey, root);
    if (!container) return 0;

    const tpl = templateKey ? el(templateKey, root) : null;
    container.innerHTML = '';

    const list = Array.isArray(items) ? items : [];
    if (list.length === 0) {
      if (typeof emptyState === 'function') {
        const emptyNode = emptyState();
        if (emptyNode) container.appendChild(emptyNode);
      } else if (typeof emptyState === 'string') {
        container.innerHTML = emptyState;
      }
      return 0;
    }

    const frag = document.createDocumentFragment();
    let count = 0;
    list.forEach((item, index) => {
      const tplClone = tpl && tpl.content && typeof tpl.content.cloneNode === 'function'
        ? tpl.content.cloneNode(true)
        : null;
      const node = renderItem(item, index, tplClone);
      if (node) {
        frag.appendChild(node);
        count++;
      }
    });
    container.appendChild(frag);
    return count;
  }

  function applyContract(root = document) {
    let applied = 0;
    for (const [, meta] of flatMap.entries()) {
      const targets = resolveDescriptorElements(meta, root);
      targets.forEach((node) => {
        if (!node || !node.setAttribute) return;
        if (!node.getAttribute('data-ui')) node.setAttribute('data-ui', meta.dataUi);
        if (!node.getAttribute('data-ui-kind')) node.setAttribute('data-ui-kind', meta.kind);
        if (meta.variant && !node.getAttribute('data-ui-variant')) {
          node.setAttribute('data-ui-variant', meta.variant);
        }
        if (meta.size && !node.getAttribute('data-ui-size')) {
          node.setAttribute('data-ui-size', meta.size);
        }
        if (meta.control && !node.getAttribute('data-ui-control')) {
          node.setAttribute('data-ui-control', meta.control);
        }
        applied++;
      });
    }
    return applied;
  }

  function listKeys(section = null) {
    const out = [];
    for (const [key, meta] of flatMap.entries()) {
      if (!section || meta.section === section) out.push(key);
    }
    return out;
  }

  function listSections() {
    const set = new Set();
    for (const [, meta] of flatMap.entries()) {
      if (meta.section) set.add(meta.section);
    }
    return Array.from(set);
  }

  function getPrimitivesSummary() {
    const byKind = {};
    const byVariant = {};
    const byControl = {};
    for (const [, meta] of flatMap.entries()) {
      byKind[meta.kind] = (byKind[meta.kind] || 0) + 1;
      if (meta.variant) byVariant[meta.variant] = (byVariant[meta.variant] || 0) + 1;
      if (meta.control) byControl[meta.control] = (byControl[meta.control] || 0) + 1;
    }
    return { total: flatMap.size, byKind, byVariant, byControl };
  }

  /**
   * Аудит текущего DOM на полноту контракта UI-фасада (полезно при создании новой темы).
   */
  function auditDom({
    root = document,
    section = null,
    excludeSections = [],
    includeDynamic = false,
    includeOptional = false
  } = {}) {
    const excluded = new Set(Array.isArray(excludeSections) ? excludeSections : [excludeSections]);
    const bound = [];
    const missing = [];
    const skipped = [];

    for (const [key, meta] of flatMap.entries()) {
      if (section && meta.section !== section) continue;
      if (excluded.has(meta.section)) continue;
      if (!includeDynamic && meta.dynamic) {
        skipped.push({ key, reason: 'dynamic', kind: meta.kind });
        continue;
      }
      if (!includeOptional && meta.optional) {
        skipped.push({ key, reason: 'optional', kind: meta.kind });
        continue;
      }

      const matched = resolveDescriptorElements(meta, root);
      if (matched.length > 0) {
        bound.push({ key, kind: meta.kind, count: matched.length });
      } else {
        missing.push({
          key,
          kind: meta.kind,
          dataUi: meta.dataUi,
          selector: meta.selector || null,
          component: meta.component || null
        });
      }
    }

    return {
      total: flatMap.size,
      boundCount: bound.length,
      missingCount: missing.length,
      skippedCount: skipped.length,
      bound,
      missing,
      skipped
    };
  }

  return Object.freeze({
    registry,
    entries: flatMap,
    getMeta,
    requireMeta,
    el,
    all,
    exists,
    getValue,
    setValue,
    setText,
    setHtml,
    setState,
    setVisible,
    show,
    hide,
    setDisabled,
    toggleClass,
    openModal,
    closeModal,
    openModalElement,
    closeModalElement,
    on,
    delegate,
    bindActions,
    readGroup,
    fillGroup,
    fillTemplate,
    renderList,
    applyContract,
    listKeys,
    listSections,
    getPrimitivesSummary,
    auditDom
  });
}
