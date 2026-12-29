/**
 * Модуль элементов управления плеером и профилем пользователя (через UI-фасад).
 */

import { state, updateState } from '../core/state.js';
import {
  playTrack,
  togglePlay,
  nextTrack,
  prevTrack,
  seekPercentage,
  previewTimelinePercentage,
  setTimelineDragging,
  setVolume,
  toggleMute,
  toggleShuffle,
  toggleRepeat,
  playShuffleTracks
} from '../player.js';
import { apiLogout } from '../api.js';
import { clearAuthToken } from '../config.js';
import { showToast } from './toast.js';
import { showConfirm } from './dialogs/notifications.js';
import { getMainMoodTracks, getCurrentMainMood, getCurrentLibraryMood } from './trackList.js';
import { toggleLikeAction, toggleDislikeAction, syncTrackReactionUI } from './reactions.js';
import { toggleEqualizerModal } from './dialogs/equalizer.js';
import { openTrackVersionModal } from './trackVersions.js';
import { bindInteractiveSlider } from './slider.js';
import { ui } from '../../facade/index.js';

export function setupPlayerControls() {
  ui.on('player.playBtn', 'click', togglePlay);
  ui.on('player.nextBtn', 'click', nextTrack);
  ui.on('player.prevBtn', 'click', prevTrack);
  ui.on('player.shuffleBtn', 'click', toggleShuffle);
  ui.on('player.repeatBtn', 'click', toggleRepeat);
  ui.on('player.equalizerBtn', 'click', toggleEqualizerModal);
  ui.on('player.volumeBtn', 'click', toggleMute);

  const timelineBar = ui.el('player.timelineBar');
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

  const volumeSlider = ui.el('player.volumeSlider');
  if (volumeSlider) {
    bindInteractiveSlider(volumeSlider, {
      edgeSnap: 0.02,
      enableWheel: true,
      wheelContainer: volumeSlider.closest('.volume-container') || volumeSlider,
      getValue: () => (state.isMuted ? 0 : state.volume),
      onInput: (pct) => setVolume(pct, { commitRemote: false }),
      onCommit: (pct) => setVolume(pct, { commitRemote: true }),
      onStep: (pct) => setVolume(pct, { commitRemote: true })
    });
  }

  ui.on('player.likeBtn', 'click', () => {
    if (!state.currentTrack) return;
    toggleLikeAction(state.currentTrack.id);
  });

  ui.on('player.dislikeBtn', 'click', async () => {
    if (!state.currentTrack) return;
    await toggleDislikeAction(state.currentTrack.id);
    nextTrack();
  });

  ui.on('player.replaceBtn', 'click', () => {
    if (!state.currentTrack) {
      showToast('Сначала включите трек для замены', 'alert');
      return;
    }
    openTrackVersionModal(state.currentTrack);
  });

  ui.on('tracksView.playAllBtn', 'click', () => {
    if (state.tracks && state.tracks.length > 0) {
      playTrack(state.tracks[0], state.tracks, false);
    }
  });

  ui.on('tracksView.shuffleAllBtn', 'click', () => {
    const mood = getCurrentLibraryMood();
    playShuffleTracks(mood && mood !== 'all' ? mood : null);
  });

  ui.on('mainView.playAllBtn', 'click', () => {
    const tracks = getMainMoodTracks();
    if (tracks && tracks.length > 0) {
      playTrack(tracks[0], tracks, false);
    }
  });

  ui.on('mainView.shuffleBtn', 'click', () => {
    const mood = getCurrentMainMood();
    playShuffleTracks(mood !== 'default' && mood !== 'all' ? mood : null);
  });
}

export function updatePlayerReactionsUI(track) {
  if (!track) return;
  syncTrackReactionUI(track.id, !!track.is_liked, !!track.is_disliked);
}

export function setupUserPill() {
  ui.on('header.userBadge', 'click', async () => {
    if (state.isAuthenticated && state.currentUser) {
      const ok = await showConfirm({
        title: 'Выход из аккаунта',
        message: `Вы действительно хотите выйти из профиля «${state.currentUser.username}»?`,
        confirmText: 'Выйти',
        cancelText: 'Отмена',
        type: 'warning',
        icon: 'alert'
      });
      if (ok) {
        apiLogout().finally(() => {
          clearAuthToken();
          updateState('isAuthenticated', false);
          updateState('currentUser', null);
          window.location.replace('login.html');
        });
      }
    } else {
      window.location.replace('login.html');
    }
  });
}

export function updateUserInfoUI(user) {
  ui.setText('header.userName', user ? user.username : 'Войти');
  if (user && user.username) {
    ui.setText('header.userAvatar', user.username.charAt(0).toUpperCase());
  }
}
