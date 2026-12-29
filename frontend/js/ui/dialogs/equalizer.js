/**
 * Sentinel Music — Контроллер графического эквалайзера и лимитеров (через UI-фасад).
 */

import { audioFx, EQ_FREQUENCIES, EQ_PRESETS, LIMITER_MODES } from '../../audioFx.js';
import { ensureAudioGraph, toggleLoudnessNormalization } from '../../player.js';
import { state as playerState } from '../../core/state.js';
import { showToast } from '../toast.js';
import { ui } from '../../../facade/index.js';

let isInitialized = false;
const eqBandTimers = new Map();
let bassBoostTimer = null;

function emitRemoteFxCommand(command, payload = {}) {
  const dev = playerState.selectedRemoteDevice;
  if (!dev || typeof window === 'undefined') return false;
  window.dispatchEvent(new CustomEvent('remote:mark-fx-interaction'));
  window.dispatchEvent(new CustomEvent('remote:send-command', {
    detail: { targetDeviceId: dev.id, command, payload }
  }));
  return true;
}

export function setEqualizerEnabledFromUI(enabled) {
  const flag = Boolean(enabled);
  audioFx.setEnabled(flag);
  emitRemoteFxCommand('SET_EQUALIZER', { enabled: flag });
}

export function setEqualizerPresetFromUI(presetName) {
  if (!presetName || EQ_PRESETS[presetName] === undefined) return;
  audioFx.setPreset(presetName);
  const bands = EQ_PRESETS[presetName];
  emitRemoteFxCommand('SET_EQUALIZER', {
    preset: presetName,
    ...(Array.isArray(bands) ? { bands } : {})
  });
}

export function setEqualizerBandFromUI(idx, val) {
  if (Number.isNaN(idx) || idx < 0 || idx >= EQ_FREQUENCIES.length) return;
  audioFx.setBandLevel(idx, val);
  if (playerState.selectedRemoteDevice && typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('remote:mark-fx-interaction'));
    const prevTimer = eqBandTimers.get(idx);
    if (prevTimer) clearTimeout(prevTimer);
    const rounded = Math.max(-12, Math.min(12, Math.round(Number(val) * 10) / 10));
    const timer = setTimeout(() => {
      eqBandTimers.delete(idx);
      emitRemoteFxCommand('SET_EQUALIZER', { band_index: idx, level_db: rounded });
    }, 60);
    eqBandTimers.set(idx, timer);
  }
}

export function setBassBoostFromUI(percent) {
  const clamped = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)));
  audioFx.setBassBoost(clamped);
  if (playerState.selectedRemoteDevice && typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('remote:mark-fx-interaction'));
    if (bassBoostTimer) clearTimeout(bassBoostTimer);
    bassBoostTimer = setTimeout(() => {
      bassBoostTimer = null;
      emitRemoteFxCommand('SET_EQUALIZER', { bass_boost: clamped });
    }, 60);
  }
}

export function resetEqualizerFromUI() {
  audioFx.resetToFlat();
  emitRemoteFxCommand('SET_EQUALIZER', { reset: true });
}

export function setLimiterModeFromUI(mode) {
  if (!mode || !LIMITER_MODES[mode]) return;
  audioFx.setLimiterMode(mode);
  emitRemoteFxCommand('SET_LIMITER', { mode });
}

const BAND_NAMES = ['Низкие (60)', 'Мидбас (230)', 'Средние (910)', 'Высокие (3.6k)', 'Воздух (14k)'];

function renderEqualizerTemplates() {
  ui.renderList('equalizerModal.presetsContainer', Object.keys(EQ_PRESETS), (name, _idx, tplClone) => {
    if (tplClone) {
      ui.fillTemplate(tplClone, {
        text: { name },
        attrs: { 'select-preset': { 'data-preset': name } }
      });
      return tplClone;
    }
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'eq-preset-chip';
    btn.dataset.action = 'select-preset';
    btn.dataset.preset = name;
    btn.textContent = name;
    return btn;
  }, { templateKey: 'equalizerModal.presetChipTemplate' });

  ui.renderList('equalizerModal.bandsGrid', EQ_FREQUENCIES, (freq, idx, tplClone) => {
    const freqLabel = freq >= 1000 ? `${freq / 1000} кГц` : `${freq} Гц`;
    const bandName = BAND_NAMES[idx] || `${freqLabel}`;
    if (tplClone) {
      ui.fillTemplate(tplClone, {
        text: { dbLabel: '0.0 dB', freqLabel, bandName },
        attrs: {
          col: { 'data-band-index': String(idx) },
          dbLabel: { id: `eqBandVal_${idx}` },
          slider: { id: `eqBandSlider_${idx}`, 'data-band-index': String(idx) }
        }
      });
      return tplClone;
    }
    const col = document.createElement('div');
    col.className = 'eq-band-col';
    col.dataset.bandIndex = String(idx);
    col.innerHTML = `
      <span class="eq-band-db" id="eqBandVal_${idx}">0.0 dB</span>
      <div class="eq-fader-track">
        <div class="eq-fader-ticks">
          <span class="eq-tick tick-plus">+12</span>
          <span class="eq-tick tick-zero">0</span>
          <span class="eq-tick tick-minus">-12</span>
        </div>
        <input type="range" class="eq-fader-slider" id="eqBandSlider_${idx}" data-band-index="${idx}" min="-12" max="12" step="0.5" value="0" orient="vertical" />
      </div>
      <span class="eq-band-freq">${freqLabel}</span>
      <span class="eq-band-name">${bandName}</span>
    `;
    return col;
  }, { templateKey: 'equalizerModal.bandColTemplate' });

  ui.renderList('equalizerModal.limiterGrid', Object.values(LIMITER_MODES), (item, _idx, tplClone) => {
    if (tplClone) {
      ui.fillTemplate(tplClone, {
        text: { name: item.name, badge: item.badge, desc: item.desc },
        attrs: { 'select-limiter': { 'data-limiter': item.id } }
      });
      const badgeEl = tplClone.querySelector('[data-slot="badge"]');
      if (badgeEl && item.id === 'soft') badgeEl.classList.add('badge-recommend');
      return tplClone;
    }
    const card = document.createElement('div');
    card.className = 'eq-limiter-card';
    card.dataset.action = 'select-limiter';
    card.dataset.limiter = item.id;
    card.innerHTML = `
      <div class="eq-limiter-card-header">
        <span class="eq-limiter-card-name">${item.name}</span>
        <span class="eq-limiter-badge ${item.id === 'soft' ? 'badge-recommend' : ''}">${item.badge}</span>
      </div>
      <div class="eq-limiter-card-desc">${item.desc}</div>
    `;
    return card;
  }, { templateKey: 'equalizerModal.limiterCardTemplate' });
}

export function openEqualizerModal() {
  if (!ui.el('equalizerModal.root')) return;
  try {
    ensureAudioGraph();
  } catch (_) {}

  syncEqualizerUI(audioFx.getState());
  ui.openModal('equalizerModal.root');
}

export function closeEqualizerModal() {
  ui.closeModal('equalizerModal.root');
}

export function toggleEqualizerModal() {
  const modal = ui.el('equalizerModal.root');
  if (!modal) return;
  if (modal.classList.contains('active')) {
    closeEqualizerModal();
  } else {
    openEqualizerModal();
  }
}

export function syncEqualizerUI(s) {
  const state = s || audioFx.getState();
  const modal = ui.el('equalizerModal.root');
  if (!modal) return;

  const isNorm = Boolean(playerState.isLoudnessNormalization);
  ui.setValue('equalizerModal.loudnessToggle', isNorm);

  const loudnessStatus = ui.el('equalizerModal.loudnessStatus');
  if (loudnessStatus) {
    loudnessStatus.textContent = isNorm ? 'Включена' : 'Выключена';
    loudnessStatus.style.color = isNorm ? 'var(--accent-cyan)' : 'var(--text-muted)';
  }

  const loudnessBadge = ui.el('equalizerModal.loudnessBadge');
  if (loudnessBadge) {
    if (!isNorm) {
      loudnessBadge.textContent = 'Режим: Оригинальный уровень громкости (без коррекции)';
      loudnessBadge.style.color = 'var(--text-muted)';
    } else if (playerState.currentTrackLoudness !== null && playerState.currentTrackLoudness !== undefined) {
      const sign = (playerState.currentTrackGain || 0) >= 0 ? '+' : '';
      loudnessBadge.textContent = `Текущий трек: ${playerState.currentTrackLoudness} LUFS (коррекция: ${sign}${playerState.currentTrackGain} дБ до -14 LUFS)`;
      loudnessBadge.style.color = 'var(--accent-cyan)';
    } else {
      loudnessBadge.textContent = 'Текущий трек: без EBU-разметки (активен защитный пик-лимитер)';
      loudnessBadge.style.color = 'var(--text-secondary)';
    }
  }

  ui.setValue('equalizerModal.powerToggle', state.isEnabled);
  const powerStatus = ui.el('equalizerModal.powerStatus');
  if (powerStatus) {
    powerStatus.textContent = state.isEnabled ? 'Включен' : 'Выключен';
    powerStatus.style.color = state.isEnabled ? 'var(--primary-hover)' : 'var(--text-muted)';
  }
  ui.toggleClass('equalizerModal.card', 'eq-disabled', !state.isEnabled);

  ui.setText('equalizerModal.currentPresetLabel', state.currentPreset);
  const presetsContainer = ui.el('equalizerModal.presetsContainer');
  if (presetsContainer) {
    presetsContainer.querySelectorAll('.eq-preset-chip').forEach((chip) => {
      chip.classList.toggle('active', chip.dataset.preset === state.currentPreset);
    });
  }

  const bandsGrid = ui.el('equalizerModal.bandsGrid');
  for (let i = 0; i < EQ_FREQUENCIES.length; i++) {
    const slider = document.getElementById(`eqBandSlider_${i}`)
      || bandsGrid?.querySelector(`input[data-band-index="${i}"]`);
    const valLabel = document.getElementById(`eqBandVal_${i}`)
      || bandsGrid?.querySelector(`[data-band-index="${i}"] .eq-band-db`);
    const val = state.bandLevels[i] !== undefined ? state.bandLevels[i] : 0;

    if (slider && Number(slider.value) !== Number(val)) {
      slider.value = val;
    }
    if (valLabel) {
      const sign = val > 0 ? '+' : '';
      valLabel.textContent = `${sign}${val.toFixed(1)} dB`;
      valLabel.className = 'eq-band-db ' + (val > 0 ? 'positive' : val < 0 ? 'negative' : 'zero');
    }
  }

  const bassSlider = ui.el('equalizerModal.bassBoostSlider');
  if (bassSlider && Number(bassSlider.value) !== state.bassBoostPercent) {
    bassSlider.value = state.bassBoostPercent;
  }
  const db = ((state.bassBoostPercent / 100.0) * 12.0).toFixed(1);
  ui.setText('equalizerModal.bassBoostVal', `${state.bassBoostPercent}% (+${db} dB)`);

  const limiterGrid = ui.el('equalizerModal.limiterGrid');
  if (limiterGrid) {
    limiterGrid.querySelectorAll('.eq-limiter-card').forEach((cardEl) => {
      cardEl.classList.toggle('active', cardEl.dataset.limiter === state.currentLimiterMode);
    });
  }

  updateEqualizerStatusButtons(state);
}

export function updateEqualizerStatusButtons(s) {
  const state = s || audioFx.getState();
  const btnMain = ui.el('player.equalizerBtn');
  const btnExp = ui.el('expandedPlayer.equalizerBtn');

  const isLoudness = Boolean(playerState.isLoudnessNormalization);
  const isActive = state.isEnabled || state.currentLimiterMode !== 'off' || isLoudness;
  const limiterCfg = LIMITER_MODES[state.currentLimiterMode] || LIMITER_MODES.soft;

  const eqDesc = state.isEnabled ? state.currentPreset : 'Выкл';
  const normDesc = isLoudness ? '-14 LUFS' : 'Выкл';
  const title = `Настройки звука: Эквалайзер [${eqDesc}], Нормализация [${normDesc}], Лимитер [${limiterCfg.name}] (E)`;

  [btnMain, btnExp].forEach((btn) => {
    if (btn) {
      btn.classList.toggle('active', isActive);
      btn.title = title;
    }
  });
}

export function setupEqualizerUI() {
  if (isInitialized) return;
  const modal = ui.el('equalizerModal.root');
  if (!modal) return;
  isInitialized = true;

  renderEqualizerTemplates();

  ui.on('equalizerModal.closeBtn', 'click', closeEqualizerModal);
  ui.on('equalizerModal.applyCloseBtn', 'click', closeEqualizerModal);

  modal.addEventListener('click', (e) => {
    if (e.target === modal) closeEqualizerModal();
  });

  ui.on('equalizerModal.loudnessToggle', 'change', () => {
    toggleLoudnessNormalization();
    syncEqualizerUI();
  });

  ui.on('equalizerModal.powerToggle', 'change', (e) => {
    setEqualizerEnabledFromUI(e.target.checked);
    showToast(e.target.checked ? 'Эквалайзер включен' : 'Эквалайзер отключен (Bypass)', 'sliders');
  });

  ui.on('equalizerModal.resetFlatBtn', 'click', () => {
    resetEqualizerFromUI();
    showToast('Эквалайзер сброшен в Flat (0 dB)', 'refresh');
  });

  ui.delegate('equalizerModal.presetsContainer', '[data-preset]', 'click', (_e, chip) => {
    const presetName = chip.dataset.preset;
    if (presetName && EQ_PRESETS[presetName] !== undefined) {
      setEqualizerPresetFromUI(presetName);
      showToast(`Пресет «${presetName}» применен`, 'sliders');
    }
  });

  ui.delegate('equalizerModal.bandsGrid', 'input[data-band-index]', 'input', (_e, slider) => {
    const idx = parseInt(slider.dataset.bandIndex, 10);
    const val = parseFloat(slider.value);
    if (!Number.isNaN(idx)) setEqualizerBandFromUI(idx, val);
  });

  ui.on('equalizerModal.bassBoostSlider', 'input', (e) => {
    setBassBoostFromUI(parseInt(e.target.value, 10));
  });

  ui.delegate('equalizerModal.limiterGrid', '[data-limiter]', 'click', (_e, cardEl) => {
    const mode = cardEl.dataset.limiter;
    if (mode && LIMITER_MODES[mode]) {
      setLimiterModeFromUI(mode);
      showToast(`Режим лимитера: ${LIMITER_MODES[mode].name}`, 'sliders');
    }
  });

  audioFx.subscribe((newState) => syncEqualizerUI(newState));
  window.addEventListener('loudness:changed', () => {
    try { syncEqualizerUI(); } catch (_) {}
  });
  syncEqualizerUI(audioFx.getState());

  window.addEventListener('remote:execute-command', (e) => {
    if (playerState.selectedRemoteDevice) return;
    const { command, payload = {} } = e.detail || {};
    if (command === 'SET_EQUALIZER') {
      if (payload.enabled !== undefined) audioFx.setEnabled(Boolean(payload.enabled));
      if (payload.preset) audioFx.setPreset(payload.preset);
      if (payload.band_index !== undefined && payload.level_db !== undefined) {
        audioFx.setBandLevel(Number(payload.band_index), Number(payload.level_db));
      }
      if (Array.isArray(payload.bands)) {
        payload.bands.forEach((lvl, idx) => audioFx.setBandLevel(idx, Number(lvl)));
      }
      if (payload.bass_boost !== undefined) audioFx.setBassBoost(Number(payload.bass_boost));
      if (payload.reset) audioFx.resetToFlat();
      try { syncEqualizerUI(); } catch (_) {}
    } else if (command === 'SET_LIMITER' && payload.mode) {
      audioFx.setLimiterMode(payload.mode);
      try { syncEqualizerUI(); } catch (_) {}
    }
  });
}
