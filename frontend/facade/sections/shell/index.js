import { UI_ELEMENT_KINDS as K } from '../../runtime.js';
import { BUTTON_SIZES as S, BUTTON_VARIANTS as B, FIELD_CONTROLS as C } from '../../primitives.js';

export const appFacade = {
  root: { kind: K.CONTAINER, section: 'shell', component: 'index.html', description: 'Корневая точка монтирования оболочки приложения' },
  container: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/layout.html', selector: '.app-container' },
  sidebar: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/sidebar.html', selector: '.sidebar' },
  brandLogo: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/sidebar.html', selector: '.brand-logo' },
  navGroup: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/sidebar.html', selector: '.nav-group' },
  navItems: { kind: K.COLLECTION, section: 'shell', component: 'components/shell/sidebar.html', selector: '.nav-item', variant: B.NAV },
  navMainBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/sidebar.html', event: 'click', variant: B.NAV, size: S.MD },
  navStreamBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/sidebar.html', event: 'click', variant: B.NAV, size: S.MD },
  navTracksBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/sidebar.html', event: 'click', variant: B.NAV, size: S.MD },
  navPlaylistsBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/sidebar.html', event: 'click', variant: B.NAV, size: S.MD },
  navDuplicatesBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/sidebar.html', event: 'click', variant: B.NAV, size: S.MD },
  duplicatesCountBadge: { kind: K.STATE, section: 'shell', component: 'components/shell/sidebar.html' },
  navSettingsBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/sidebar.html', event: 'click', variant: B.NAV, size: S.MD },
  addPlaylistBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/sidebar.html', event: 'click', variant: B.ICON, size: S.SM },
  sidebarPlaylistsList: { kind: K.LIST, section: 'shell', component: 'components/shell/sidebar.html' },
  watcherStatusDot: { kind: K.STATE, section: 'shell', component: 'components/shell/sidebar.html' },
  watcherStatusLabel: { kind: K.TEXT, section: 'shell', component: 'components/shell/sidebar.html' },
  contentArea: { kind: K.CONTAINER, section: 'shell', component: 'components/views/index.html', description: 'Область монтирования экранов ядра и плагинов (#contentArea)' },
  modalsContainer: { kind: K.CONTAINER, section: 'shell', component: 'components/modals/index.html' },
  audioElement: { kind: K.MEDIA, section: 'shell', component: 'components/shell/layout.html' }
};

export const headerFacade = {
  root: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/header.html' },
  searchInput: { kind: K.FIELD, section: 'shell', component: 'components/shell/header.html', control: C.SEARCH, valueType: 'string' },
  searchClear: { kind: K.ACTION, section: 'shell', component: 'components/shell/header.html', event: 'click', variant: B.ICON, size: S.SM },
  userBadge: { kind: K.ACTION, section: 'shell', component: 'components/shell/header.html', event: 'click' },
  userAvatar: { kind: K.TEXT, section: 'shell', component: 'components/shell/header.html' },
  userName: { kind: K.TEXT, section: 'shell', component: 'components/shell/header.html' }
};

export const playerFacade = {
  bar: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/playerBar.html' },
  trackCover: { kind: K.MEDIA, section: 'shell', component: 'components/shell/playerBar.html' },
  trackTitle: { kind: K.TEXT, section: 'shell', component: 'components/shell/playerBar.html' },
  trackArtist: { kind: K.TEXT, section: 'shell', component: 'components/shell/playerBar.html' },
  devicePill: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click' },
  devicePillName: { kind: K.TEXT, section: 'shell', component: 'components/shell/playerBar.html' },
  likeBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.ICON },
  dislikeBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.ICON },
  replaceBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.ICON },
  shuffleBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.PLAYER },
  prevBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.PLAYER },
  playBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.PLAYER },
  nextBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.PLAYER },
  repeatBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.PLAYER },
  timeCurrent: { kind: K.TEXT, section: 'shell', component: 'components/shell/playerBar.html' },
  timelineBar: { kind: K.PROGRESS, section: 'shell', component: 'components/shell/playerBar.html' },
  timelineFill: { kind: K.PROGRESS, section: 'shell', component: 'components/shell/playerBar.html' },
  timeTotal: { kind: K.TEXT, section: 'shell', component: 'components/shell/playerBar.html' },
  connectBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.ICON },
  equalizerBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.ICON },
  lyricsBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.ICON },
  queueBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.ICON },
  volumeBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/playerBar.html', event: 'click', variant: B.ICON },
  volumeSlider: { kind: K.PROGRESS, section: 'shell', component: 'components/shell/playerBar.html' },
  volumeFill: { kind: K.PROGRESS, section: 'shell', component: 'components/shell/playerBar.html' }
};

export const queueFacade = {
  drawer: { kind: K.OVERLAY, section: 'shell', component: 'components/shell/queueDrawer.html' },
  clearQueueBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/queueDrawer.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  closeBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/queueDrawer.html', event: 'click', variant: B.ICON },
  tabs: { kind: K.COLLECTION, section: 'shell', component: 'components/shell/queueDrawer.html', selector: '.queue-tab', variant: B.TAB },
  upcomingCount: { kind: K.TEXT, section: 'shell', component: 'components/shell/queueDrawer.html' },
  historyCount: { kind: K.TEXT, section: 'shell', component: 'components/shell/queueDrawer.html' },
  contentScroll: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/queueDrawer.html' },
  nowPlayingSection: { kind: K.SECTION, section: 'shell', component: 'components/shell/queueDrawer.html' },
  nowPlayingCard: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/queueDrawer.html' },
  upcomingPanel: { kind: K.SECTION, section: 'shell', component: 'components/shell/queueDrawer.html' },
  upcomingList: { kind: K.LIST, section: 'shell', component: 'components/shell/queueDrawer.html' },
  historyPanel: { kind: K.SECTION, section: 'shell', component: 'components/shell/queueDrawer.html' },
  clearHistoryBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/queueDrawer.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  historyList: { kind: K.LIST, section: 'shell', component: 'components/shell/queueDrawer.html' }
};

export const lyricsFacade = {
  overlay: { kind: K.OVERLAY, section: 'shell', component: 'components/shell/lyricsOverlay.html' },
  backdropCover: { kind: K.MEDIA, section: 'shell', component: 'components/shell/lyricsOverlay.html' },
  headerCover: { kind: K.MEDIA, section: 'shell', component: 'components/shell/lyricsOverlay.html' },
  headerTitle: { kind: K.TEXT, section: 'shell', component: 'components/shell/lyricsOverlay.html' },
  headerArtist: { kind: K.TEXT, section: 'shell', component: 'components/shell/lyricsOverlay.html' },
  refreshBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/lyricsOverlay.html', event: 'click', variant: B.ICON },
  closeBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/lyricsOverlay.html', event: 'click', variant: B.ICON },
  container: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/lyricsOverlay.html' }
};

export const expandedPlayerFacade = {
  overlay: { kind: K.OVERLAY, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  backdropCover: { kind: K.MEDIA, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  collapseBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  replaceHeaderBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  lyricsBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  queueBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  coverImg: { kind: K.MEDIA, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  coverPlaceholder: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  coverGlow: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  title: { kind: K.TEXT, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  artist: { kind: K.TEXT, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  album: { kind: K.TEXT, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  likeBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  dislikeBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  replaceBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  badgesRow: { kind: K.CONTAINER, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  timelineBar: { kind: K.PROGRESS, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  timelineFill: { kind: K.PROGRESS, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  timeCurrent: { kind: K.TEXT, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  timeTotal: { kind: K.TEXT, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  shuffleBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.PLAYER },
  prevBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.PLAYER },
  playBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.PLAYER },
  nextBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.PLAYER },
  repeatBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.PLAYER },
  equalizerBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  volumeBtn: { kind: K.ACTION, section: 'shell', component: 'components/shell/expandedPlayer.html', event: 'click', variant: B.ICON },
  volumeBar: { kind: K.PROGRESS, section: 'shell', component: 'components/shell/expandedPlayer.html' },
  volumeFill: { kind: K.PROGRESS, section: 'shell', component: 'components/shell/expandedPlayer.html' }
};

export const sharedFacade = {
  toastContainer: { kind: K.CONTAINER, section: 'shell', component: 'dynamic', dynamic: true },
  dialogOverlay: { kind: K.OVERLAY, section: 'shell', component: 'dynamic', dynamic: true }
};

export const shellSection = Object.freeze({
  app: appFacade,
  header: headerFacade,
  player: playerFacade,
  queue: queueFacade,
  lyrics: lyricsFacade,
  expandedPlayer: expandedPlayerFacade,
  shared: sharedFacade
});
