/**
 * Универсальный контроллер интерактивного ползунка (Pointer Drag + Wheel + Keyboard).
 */

/**
 * Привязывает плавное перетаскивание, клик по краям, колесо мыши и клавиатурное управление
 * к кастомной шкале ползунка.
 *
 * @param {HTMLElement|null} trackEl - Элемент шкалы (трек ползунка).
 * @param {Object} [options] - Конфигурация обработчиков и поведения.
 * @returns {Function} Функция отписки от всех слушателей.
 */
export function bindInteractiveSlider(trackEl, options = {}) {
  if (!trackEl) return () => {};

  const {
    onInput,
    onCommit,
    onStep,
    getValue,
    step = 0.05,
    wheelStep = 0.05,
    edgeSnap = 0,
    enableWheel = false,
    wheelContainer = null
  } = options;

  let activePointerId = null;

  function calcPct(clientX) {
    const rect = trackEl.getBoundingClientRect();
    if (!rect || rect.width <= 0) return 0;
    const raw = (clientX - rect.left) / rect.width;
    const clamped = Math.max(0, Math.min(1, raw));
    if (edgeSnap > 0) {
      if (clamped >= 1 - edgeSnap) return 1;
      if (clamped <= edgeSnap) return 0;
    }
    return clamped;
  }

  function releaseCapture(pointerId) {
    if (typeof trackEl.releasePointerCapture !== 'function') return;
    try {
      if (typeof trackEl.hasPointerCapture !== 'function' || trackEl.hasPointerCapture(pointerId)) {
        trackEl.releasePointerCapture(pointerId);
      }
    } catch (_) {}
  }

  function finishDrag(e, commit) {
    if (activePointerId === null) return;
    if (e && e.pointerId !== undefined && e.pointerId !== activePointerId) return;

    const pointerId = activePointerId;
    activePointerId = null;
    trackEl.classList.remove('is-dragging');
    releaseCapture(pointerId);

    if (commit && e && typeof e.clientX === 'number') {
      const pct = calcPct(e.clientX);
      if (onCommit) onCommit(pct);
      else if (onInput) onInput(pct);
    } else if (!commit && onCommit && typeof getValue === 'function') {
      // При потере захвата без pointerup завершаем перетаскивание текущим значением
      onCommit(Math.max(0, Math.min(1, Number(getValue()) || 0)));
    }
  }

  const onPointerDown = (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    e.preventDefault();
    activePointerId = e.pointerId;
    trackEl.classList.add('is-dragging');

    if (typeof trackEl.setPointerCapture === 'function') {
      try {
        trackEl.setPointerCapture(e.pointerId);
      } catch (_) {}
    }

    const pct = calcPct(e.clientX);
    if (onInput) onInput(pct);
  };

  const onPointerMove = (e) => {
    if (activePointerId === null || e.pointerId !== activePointerId) return;
    const pct = calcPct(e.clientX);
    if (onInput) onInput(pct);
  };

  const onPointerUp = (e) => finishDrag(e, true);
  const onPointerCancel = (e) => finishDrag(e, false);
  const onLostPointerCapture = () => finishDrag(null, false);

  const wheelTarget = wheelContainer || trackEl;
  const onWheel = (e) => {
    if (!enableWheel) return;
    e.preventDefault();
    const deltaY = Number(e.deltaY) || 0;
    const deltaX = Number(e.deltaX) || 0;
    const primary = Math.abs(deltaY) >= Math.abs(deltaX) ? deltaY : -deltaX;
    if (primary === 0) return;

    const dir = primary < 0 ? 1 : -1;
    const cur = typeof getValue === 'function' ? Number(getValue()) || 0 : 0;
    const next = Math.max(0, Math.min(1, Math.round((cur + dir * wheelStep) * 100) / 100));
    if (onStep) onStep(next);
    else if (onCommit) onCommit(next);
    else if (onInput) onInput(next);
  };

  const onKeyDown = (e) => {
    const cur = typeof getValue === 'function' ? Number(getValue()) || 0 : 0;
    const delta = e.shiftKey ? step * 2 : step;
    let next = null;

    if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
      next = Math.min(1, Math.round((cur + delta) * 100) / 100);
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
      next = Math.max(0, Math.round((cur - delta) * 100) / 100);
    } else if (e.key === 'Home') {
      next = 0;
    } else if (e.key === 'End') {
      next = 1;
    }

    if (next !== null) {
      e.preventDefault();
      e.stopPropagation();
      if (onStep) onStep(next);
      else if (onCommit) onCommit(next);
      else if (onInput) onInput(next);
    }
  };

  trackEl.addEventListener('pointerdown', onPointerDown);
  trackEl.addEventListener('pointermove', onPointerMove);
  trackEl.addEventListener('pointerup', onPointerUp);
  trackEl.addEventListener('pointercancel', onPointerCancel);
  trackEl.addEventListener('lostpointercapture', onLostPointerCapture);
  trackEl.addEventListener('keydown', onKeyDown);

  if (enableWheel && wheelTarget) {
    wheelTarget.addEventListener('wheel', onWheel, { passive: false });
  }

  return () => {
    trackEl.removeEventListener('pointerdown', onPointerDown);
    trackEl.removeEventListener('pointermove', onPointerMove);
    trackEl.removeEventListener('pointerup', onPointerUp);
    trackEl.removeEventListener('pointercancel', onPointerCancel);
    trackEl.removeEventListener('lostpointercapture', onLostPointerCapture);
    trackEl.removeEventListener('keydown', onKeyDown);
    if (enableWheel && wheelTarget) {
      wheelTarget.removeEventListener('wheel', onWheel);
    }
  };
}
