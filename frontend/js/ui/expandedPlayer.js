/**
 * Sentinel Music — Контроллер развернутого полноэкранного плеера (через UI-фасад).
 */

import { state, onStateChange } from '../core/state.js';
import { buildCoverUrl } from '../config.js';
import {
  togglePlay,
  nextTrack,
  prevTrack,
  seekPercentage,
  previewTimelinePercentage,
  setTimelineDragging,
  isTimelineDragging,
  setVolume,
  toggleMute,
  toggleShuffle,
  toggleRepeat,
  formatTime
} from '../player.js';
import { icon } from '../core/icons.js';
import { showToast, escapeHtml } from './toast.js';
import { toggleLyricsOverlay } from '../lyrics.js';
import { toggleQueueDrawer } from '../queue.js';
import { toggleLikeAction, toggleDislikeAction } from './reactions.js';
import { toggleEqualizerModal } from './dialogs/equalizer.js';
import { openTrackVersionModal } from './trackVersions.js';
import { bindInteractiveSlider } from './slider.js';
import { ui } from '../../facade/index.js';

let isExpandedOpen = false;

export function initExpandedPlayer() {
  const miniCover = ui.el('player.trackCover');
  const overlay = ui.el('expandedPlayer.overlay');

  if (miniCover) {
    miniCover.style.cursor = 'pointer';
    miniCover.title = 'Развернуть плеер (клик)';
    miniCover.addEventListener('click', () => toggleExpandedPlayer(true));
  }

  ui.on('expandedPlayer.collapseBtn', 'click', () => toggleExpandedPlayer(false));

  if (overlay) {
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) toggleExpandedPlayer(false);
    });
  }

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && isExpandedOpen) toggleExpandedPlayer(false);
  });

  ui.on('expandedPlayer.playBtn', 'click', togglePlay);
  ui.on('expandedPlayer.nextBtn', 'click', nextTrack);
  ui.on('expandedPlayer.prevBtn', 'click', prevTrack);
  ui.on('expandedPlayer.shuffleBtn', 'click', toggleShuffle);
  ui.on('expandedPlayer.repeatBtn', 'click', toggleRepeat);

  ui.on('expandedPlayer.lyricsBtn', 'click', (e) => {
    e.stopPropagation();
    toggleExpandedPlayer(false);
    toggleLyricsOverlay(true);
  });

  ui.on('expandedPlayer.queueBtn', 'click', (e) => {
    e.stopPropagation();
    toggleExpandedPlayer(false);
    toggleQueueDrawer(true);
  });

  const handleReplaceTrack = (e) => {
    e.stopPropagation();
    if (!state.currentTrack) {
      showToast('Сначала включите трек для замены', 'alert');
      return;
    }
    openTrackVersionModal(state.currentTrack);
  };

  ui.on('expandedPlayer.replaceBtn', 'click', handleReplaceTrack);
  ui.on('expandedPlayer.replaceHeaderBtn', 'click', handleReplaceTrack);

  const timelineBar = ui.el('expandedPlayer.timelineBar');
  if (timelineBar) {
    bindInteractiveSlider(timelineBar, {
      getValue: () => {
        const dur = state.duration || (state.currentTrack ? state.currentTrack.duration : 0);
        return dur > 0 ? (state.currentTime || 0) / dur : 0;
      },
      onInput: (pct) => {
        setTimelineDragging(true);
        previewTimelinePercentage(pct);
      },
      onCommit: (pct) => {
        setTimelineDragging(false);
        seekPercentage(pct);
      }
    });
  }

  const volumeBar = ui.el('expandedPlayer.volumeBar');
  if (volumeBar) {
    bindInteractiveSlider(volumeBar, {
      edgeSnap: 0.02,
      enableWheel: true,
      wheelContainer: volumeBar.closest('.expanded-volume-row') || volumeBar,
      getValue: () => (state.isMuted ? 0 : state.volume),
      onInput: (pct) => setVolume(pct, { commitRemote: false }),
      onCommit: (pct) => setVolume(pct, { commitRemote: true }),
      onStep: (pct) => setVolume(pct, { commitRemote: true })
    });
  }

  ui.on('expandedPlayer.volumeBtn', 'click', toggleMute);
  ui.on('expandedPlayer.equalizerBtn', 'click', toggleEqualizerModal);

  ui.on('expandedPlayer.likeBtn', 'click', () => {
    if (!state.currentTrack) return;
    toggleLikeAction(state.currentTrack.id);
  });

  ui.on('expandedPlayer.dislikeBtn', 'click', async () => {
    if (!state.currentTrack) return;
    await toggleDislikeAction(state.currentTrack.id);
    nextTrack();
  });

  onStateChange('currentTrack', (track) => updateExpandedTrackInfo(track));
  onStateChange('isPlaying', (isPlaying) => updateExpandedPlayButton(isPlaying));
  onStateChange('currentTime', (curTime) => updateExpandedTimeline(curTime, state.duration));
  onStateChange('duration', (dur) => updateExpandedTimeline(state.currentTime, dur));
  onStateChange('volume', (vol) => updateExpandedVolume(vol, state.isMuted));
  onStateChange('isMuted', (isMuted) => updateExpandedVolume(state.volume, isMuted));
  onStateChange('isShuffle', (isShuffle) => ui.toggleClass('expandedPlayer.shuffleBtn', 'active', isShuffle));

  onStateChange('repeatMode', (repeatMode) => {
    const btnRepeat = ui.el('expandedPlayer.repeatBtn');
    if (btnRepeat) {
      btnRepeat.classList.toggle('active', repeatMode !== 'off');
      btnRepeat.innerHTML = repeatMode === 'one' ? icon('repeatOne', { size: 20 }) : icon('repeat', { size: 20 });
    }
  });

  if (state.currentTrack) {
    updateExpandedTrackInfo(state.currentTrack);
  }
}

export function toggleExpandedPlayer(forceOpen = null) {
  const overlay = ui.el('expandedPlayer.overlay');
  if (!overlay) return;

  isExpandedOpen = forceOpen !== null ? forceOpen : !isExpandedOpen;
  overlay.classList.toggle('active', isExpandedOpen);

  if (isExpandedOpen) {
    toggleLyricsOverlay(false);
    toggleQueueDrawer(false);

    updateExpandedVolume(state.volume, state.isMuted);
    if (state.currentTrack) {
      updateExpandedTrackInfo(state.currentTrack);
      updateExpandedPlayButton(state.isPlaying);
      updateExpandedTimeline(state.currentTime, state.duration);
    }
  }
}

function updateExpandedTrackInfo(track) {
  const coverImg = ui.el('expandedPlayer.coverImg');
  const backdropCover = ui.el('expandedPlayer.backdropCover');
  const badgesRow = ui.el('expandedPlayer.badgesRow');

  if (!track) {
    ui.setText('expandedPlayer.title', 'Трек не выбран');
    ui.setText('expandedPlayer.artist', 'Sentinel Music');
    ui.setText('expandedPlayer.album', '');
    if (coverImg) {
      coverImg.removeAttribute('src');
      coverImg.style.display = 'none';
    }
    ui.show('expandedPlayer.coverPlaceholder', { display: 'flex' });
    if (backdropCover) {
      backdropCover.removeAttribute('src');
      backdropCover.style.display = 'none';
    }
    if (badgesRow) badgesRow.innerHTML = '';
    updateExpandedReactions(null);
    updateExpandedTimeline(0, 0);
    return;
  }

  ui.setText('expandedPlayer.title', track.title || 'Трек не выбран');
  ui.setText('expandedPlayer.artist', track.artist || 'Sentinel Music');
  ui.setText('expandedPlayer.album', track.album ? `Альбом: ${track.album}` : '');

  const coverUrl = buildCoverUrl(track);

  if (coverImg) {
    if (coverUrl) {
      coverImg.src = coverUrl;
      coverImg.style.display = 'block';
      ui.hide('expandedPlayer.coverPlaceholder');
    } else {
      coverImg.style.display = 'none';
      ui.show('expandedPlayer.coverPlaceholder', { display: 'flex' });
    }
  }

  if (backdropCover) {
    if (coverUrl) {
      backdropCover.src = coverUrl;
      backdropCover.style.display = 'block';
    } else {
      backdropCover.style.display = 'none';
    }
  }

  if (badgesRow) {
    const fmt = (track.format || track.audio_format || 'mp3').toLowerCase();
    const isLossless = ['flac', 'wav', 'alac', 'aiff'].includes(fmt);
    const bitrateNum = parseInt(track.bitrate, 10);
    const badgeClass = isLossless ? 'badge-flac' : 'badge-mp3';
    const bitrateText = isLossless
      ? `${escapeHtml(fmt.toUpperCase())} • Lossless`
      : (Number.isFinite(bitrateNum) && bitrateNum > 0
        ? `${bitrateNum} kbps • ${escapeHtml(fmt.toUpperCase())}`
        : escapeHtml(fmt.toUpperCase()));
    const yearNum = parseInt(track.year, 10);
    const yearText = Number.isFinite(yearNum) && yearNum > 0 ? `<span class="hybrid-badge badge-neutral">${yearNum}</span>` : '';
    const gainVal = typeof track.gain_db === 'number' && Number.isFinite(track.gain_db) ? track.gain_db : 0;
    const loudnessText = typeof track.loudness_lufs === 'number' && Number.isFinite(track.loudness_lufs)
      ? `<span class="hybrid-badge badge-neutral" title="Громкость EBU R128: ${escapeHtml(track.loudness_lufs)} LUFS (Поправка: ${gainVal >= 0 ? '+' : ''}${escapeHtml(gainVal)} дБ)">${escapeHtml(track.loudness_lufs)} LUFS</span>`
      : '';

    badgesRow.innerHTML = `
      <span class="hybrid-badge ${badgeClass}">${bitrateText}</span>
      ${yearText}
      ${loudnessText}
    `;
  }

  updateExpandedReactions(track);
}

function updateExpandedReactions(track) {
  const btnLike = ui.el('expandedPlayer.likeBtn');
  if (btnLike) {
    const isLiked = Boolean(track && track.is_liked);
    btnLike.classList.toggle('liked', isLiked);
    btnLike.innerHTML = isLiked
      ? icon('heartFilled', { size: 22, className: 'icon-liked' })
      : icon('heart', { size: 22 });
  }
}

function updateExpandedPlayButton(isPlaying) {
  const btnPlay = ui.el('expandedPlayer.playBtn');
  if (btnPlay) {
    btnPlay.innerHTML = isPlaying ? icon('pause', { size: 26 }) : icon('play', { size: 26 });
    btnPlay.title = isPlaying ? 'Пауза (Пробел)' : 'Воспроизведение (Пробел)';
  }
}

function updateExpandedTimeline(currentTime, duration) {
  if (isTimelineDragging()) return;
  ui.setText('expandedPlayer.timeCurrent', formatTime(currentTime));
  ui.setText('expandedPlayer.timeTotal', formatTime(duration || 0));

  const fillEl = ui.el('expandedPlayer.timelineFill');
  if (fillEl) {
    const pct = duration > 0 ? Math.max(0, Math.min(100, (currentTime / duration) * 100)) : 0;
    fillEl.style.width = `${pct}%`;
  }
}

function updateExpandedVolume(vol, isMuted = state.isMuted) {
  const fillEl = ui.el('expandedPlayer.volumeFill');
  const barEl = ui.el('expandedPlayer.volumeBar');
  const btnVolIcon = ui.el('expandedPlayer.volumeBtn');
  const raw = Number(vol);
  const v = Number.isFinite(raw) ? Math.max(0, Math.min(1, raw)) : 0;
  const muted = Boolean(isMuted) || v === 0;
  const pctInt = muted ? 0 : Math.round(v * 100);
  const pctLabel = `${pctInt}%`;

  if (fillEl) fillEl.style.width = muted ? '0%' : `${v * 100}%`;
  if (barEl) {
    barEl.setAttribute('aria-valuenow', String(pctInt));
    barEl.setAttribute('aria-valuetext', muted ? 'Без звука' : pctLabel);
    barEl.dataset.volumePct = pctLabel;
  }
  const pctEl = document.getElementById('expandedVolumePercentLabel');
  if (pctEl) {
    pctEl.textContent = pctLabel;
    pctEl.classList.toggle('is-muted', muted);
  }
  if (btnVolIcon) {
    btnVolIcon.innerHTML = muted ? icon('volumeMute', { size: 18 }) : icon('volume', { size: 18 });
  }
}
