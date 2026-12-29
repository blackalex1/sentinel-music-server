import { UI_ELEMENT_KINDS as K } from '../../runtime.js';
import { BUTTON_SIZES as S, BUTTON_VARIANTS as B, FIELD_CONTROLS as C } from '../../primitives.js';

export const mainViewFacade = {
  root: { kind: K.VIEW, section: 'views', component: 'components/views/main.html' },
  moodAllBtn: { kind: K.ACTION, section: 'views', component: 'components/views/main.html', event: 'click', variant: B.CHIP },
  analyticsBanner: { kind: K.CONTAINER, section: 'views', component: 'components/views/main.html' },
  analyticsStatusText: { kind: K.TEXT, section: 'views', component: 'components/views/main.html' },
  startAnalyticsBtn: { kind: K.ACTION, section: 'views', component: 'components/views/main.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  analyticsMoodsText: { kind: K.TEXT, section: 'views', component: 'components/views/main.html' },
  analyticsProgressFill: { kind: K.PROGRESS, section: 'views', component: 'components/views/main.html' },
  moodCards: { kind: K.COLLECTION, section: 'views', component: 'components/views/main.html', selector: '.mood-collection-card' },
  moodPlayButtons: { kind: K.COLLECTION, section: 'views', component: 'components/views/main.html', selector: '.mood-quick-play-btn' },
  countEnergy: { kind: K.TEXT, section: 'views', component: 'components/views/main.html' },
  countChill: { kind: K.TEXT, section: 'views', component: 'components/views/main.html' },
  countHappy: { kind: K.TEXT, section: 'views', component: 'components/views/main.html' },
  countSad: { kind: K.TEXT, section: 'views', component: 'components/views/main.html' },
  tracksTitle: { kind: K.TEXT, section: 'views', component: 'components/views/main.html' },
  tracksActions: { kind: K.CONTAINER, section: 'views', component: 'components/views/main.html' },
  playAllBtn: { kind: K.ACTION, section: 'views', component: 'components/views/main.html', event: 'click', variant: B.PRIMARY },
  shuffleBtn: { kind: K.ACTION, section: 'views', component: 'components/views/main.html', event: 'click', variant: B.SECONDARY },
  tracksContainer: { kind: K.LIST, section: 'views', component: 'components/views/main.html' },
  scrollSentinel: { kind: K.CONTAINER, section: 'views', component: 'components/views/main.html' }
};

export const streamViewFacade = {
  root: { kind: K.VIEW, section: 'views', component: 'components/views/stream.html' },
  headerBadge: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  badgePulse: { kind: K.STATE, section: 'views', component: 'components/views/stream.html' },
  badgeText: { kind: K.TEXT, section: 'views', component: 'components/views/stream.html' },
  orbStage: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  orbContainer: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  orbCore: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  orbBtn: { kind: K.ACTION, section: 'views', component: 'components/views/stream.html', event: 'click' },
  orbIcon: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  heroSubtitle: { kind: K.TEXT, section: 'views', component: 'components/views/stream.html' },
  pluginWarning: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  seedWrapper: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  seedBtn: { kind: K.ACTION, section: 'views', component: 'components/views/stream.html', event: 'click' },
  seedLabel: { kind: K.TEXT, section: 'views', component: 'components/views/stream.html' },
  nowPlaying: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  npCover: { kind: K.MEDIA, section: 'views', component: 'components/views/stream.html' },
  npPlaceholder: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  npEq: { kind: K.STATE, section: 'views', component: 'components/views/stream.html' },
  npTitle: { kind: K.TEXT, section: 'views', component: 'components/views/stream.html' },
  npArtist: { kind: K.TEXT, section: 'views', component: 'components/views/stream.html' },
  npActions: { kind: K.CONTAINER, section: 'views', component: 'components/views/stream.html' },
  npLikeBtn: { kind: K.ACTION, section: 'views', component: 'components/views/stream.html', event: 'click', variant: B.ICON },
  npDislikeBtn: { kind: K.ACTION, section: 'views', component: 'components/views/stream.html', event: 'click', variant: B.ICON },
  npNextBtn: { kind: K.ACTION, section: 'views', component: 'components/views/stream.html', event: 'click', variant: B.ICON },
  moodChips: { kind: K.COLLECTION, section: 'views', component: 'components/views/stream.html', selector: '.stream-mood-chip', variant: B.CHIP },
  discoveryChips: { kind: K.COLLECTION, section: 'views', component: 'components/views/stream.html', selector: '.stream-discovery-chip', variant: B.CHIP }
};

export const tracksViewFacade = {
  root: { kind: K.VIEW, section: 'views', component: 'components/views/tracks.html' },
  title: { kind: K.TEXT, section: 'views', component: 'components/views/tracks.html' },
  playAllBtn: { kind: K.ACTION, section: 'views', component: 'components/views/tracks.html', event: 'click', variant: B.PRIMARY },
  shuffleAllBtn: { kind: K.ACTION, section: 'views', component: 'components/views/tracks.html', event: 'click', variant: B.SECONDARY },
  uploadBtn: { kind: K.ACTION, section: 'views', component: 'components/views/tracks.html', event: 'click', variant: B.SECONDARY },
  searchTabsBar: { kind: K.CONTAINER, section: 'views', component: 'components/views/tracks.html' },
  hybridTabsBar: { kind: K.CONTAINER, section: 'views', component: 'components/views/tracks.html' },
  moodBar: { kind: K.CONTAINER, section: 'views', component: 'components/views/tracks.html' },
  moodChips: { kind: K.COLLECTION, section: 'views', component: 'components/views/tracks.html', selector: '.tracks-mood-chip', variant: B.CHIP },
  moodAllChip: { kind: K.ACTION, section: 'views', component: 'components/views/tracks.html', event: 'click', variant: B.CHIP },
  moodEnergyChip: { kind: K.ACTION, section: 'views', component: 'components/views/tracks.html', event: 'click', variant: B.CHIP },
  moodChillChip: { kind: K.ACTION, section: 'views', component: 'components/views/tracks.html', event: 'click', variant: B.CHIP },
  moodHappyChip: { kind: K.ACTION, section: 'views', component: 'components/views/tracks.html', event: 'click', variant: B.CHIP },
  moodSadChip: { kind: K.ACTION, section: 'views', component: 'components/views/tracks.html', event: 'click', variant: B.CHIP },
  searchCandidatesView: { kind: K.LIST, section: 'views', component: 'components/views/tracks.html' },
  hybridPluginView: { kind: K.CONTAINER, section: 'views', component: 'components/views/tracks.html' },
  tableContainer: { kind: K.LIST, section: 'views', component: 'components/views/tracks.html' },
  scrollSentinel: { kind: K.CONTAINER, section: 'views', component: 'components/views/tracks.html' }
};

export const playlistsViewFacade = {
  root: { kind: K.VIEW, section: 'views', component: 'components/views/playlists.html' },
  catalogSection: { kind: K.SECTION, section: 'views', component: 'components/views/playlists.html' },
  createPlaylistBtn: { kind: K.ACTION, section: 'views', component: 'components/views/playlists.html', event: 'click', variant: B.PRIMARY },
  gridContainer: { kind: K.LIST, section: 'views', component: 'components/views/playlists.html' },
  detailSection: { kind: K.SECTION, section: 'views', component: 'components/views/playlists.html' },
  backBtn: { kind: K.ACTION, section: 'views', component: 'components/views/playlists.html', event: 'click', variant: B.SECONDARY },
  detailTitle: { kind: K.TEXT, section: 'views', component: 'components/views/playlists.html' },
  renameBtn: { kind: K.ACTION, section: 'views', component: 'components/views/playlists.html', event: 'click', variant: B.ICON },
  playAllBtn: { kind: K.ACTION, section: 'views', component: 'components/views/playlists.html', event: 'click', variant: B.PRIMARY },
  shuffleBtn: { kind: K.ACTION, section: 'views', component: 'components/views/playlists.html', event: 'click', variant: B.SECONDARY },
  tracksContainer: { kind: K.LIST, section: 'views', component: 'components/views/playlists.html' }
};

export const duplicatesViewFacade = {
  root: { kind: K.VIEW, section: 'views', component: 'components/views/duplicates.html' },
  refreshBtn: { kind: K.ACTION, section: 'views', component: 'components/views/duplicates.html', event: 'click', variant: B.SECONDARY },
  resolveAllBtn: { kind: K.ACTION, section: 'views', component: 'components/views/duplicates.html', event: 'click', variant: B.PRIMARY },
  statsBar: { kind: K.CONTAINER, section: 'views', component: 'components/views/duplicates.html' },
  statGroups: { kind: K.TEXT, section: 'views', component: 'components/views/duplicates.html' },
  statExtra: { kind: K.TEXT, section: 'views', component: 'components/views/duplicates.html' },
  statSize: { kind: K.TEXT, section: 'views', component: 'components/views/duplicates.html' },
  searchInput: { kind: K.FIELD, section: 'views', component: 'components/views/duplicates.html', control: C.SEARCH, valueType: 'string' },
  searchClear: { kind: K.ACTION, section: 'views', component: 'components/views/duplicates.html', event: 'click', variant: B.ICON },
  list: { kind: K.LIST, section: 'views', component: 'components/views/duplicates.html' }
};

export const settingsViewFacade = {
  root: { kind: K.VIEW, section: 'views', component: 'components/views/settings.html' },
  appearanceCard: { kind: K.SECTION, section: 'views', component: 'components/views/settings.html' },
  themeModeBadge: { kind: K.STATE, section: 'views', component: 'components/views/settings.html' },
  themeGrid: { kind: K.LIST, section: 'views', component: 'components/views/settings.html' },
  themeCardTemplate: { kind: K.TEMPLATE, section: 'views', component: 'components/views/settings.html', optional: true },
  profileForm: { kind: K.FORM, section: 'views', component: 'components/views/settings.html' },
  currentPasswordInput: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.PASSWORD, valueType: 'string' },
  newUsernameInput: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.TEXT, valueType: 'string' },
  newPasswordInput: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.PASSWORD, valueType: 'string' },
  serverHostForm: { kind: K.FORM, section: 'views', component: 'components/views/settings.html' },
  serverHostInput: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.URL, valueType: 'string' },
  openQrBtn: { kind: K.ACTION, section: 'views', component: 'components/views/settings.html', event: 'click', variant: B.SECONDARY },
  connectBadge: { kind: K.ACTION, section: 'views', component: 'components/views/settings.html', event: 'click', variant: B.ICON },
  pluginExtensions: { kind: K.CONTAINER, section: 'views', component: 'components/views/settings.html' },
  appUpdateCard: { kind: K.SECTION, section: 'views', component: 'components/views/settings.html' },
  currentVersionText: { kind: K.TEXT, section: 'views', component: 'components/views/settings.html' },
  updateStatusText: { kind: K.TEXT, section: 'views', component: 'components/views/settings.html' },
  checkUpdateBtn: { kind: K.ACTION, section: 'views', component: 'components/views/settings.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  downloadUpdateBtn: { kind: K.ACTION, section: 'views', component: 'components/views/settings.html', event: 'click', variant: B.PRIMARY, size: S.SM },
  updateNotes: { kind: K.CONTAINER, section: 'views', component: 'components/views/settings.html' },
  sslCard: { kind: K.SECTION, section: 'views', component: 'components/views/settings.html' },
  sslBanner: { kind: K.CONTAINER, section: 'views', component: 'components/views/settings.html' },
  sslDot: { kind: K.STATE, section: 'views', component: 'components/views/settings.html' },
  sslStatusText: { kind: K.TEXT, section: 'views', component: 'components/views/settings.html' },
  sslForm: { kind: K.FORM, section: 'views', component: 'components/views/settings.html' },
  sslDomainInput: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.TEXT, valueType: 'string' },
  sslEmailInput: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.EMAIL, valueType: 'string' },
  sslSelfSignedCheckbox: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.CHECKBOX, valueType: 'boolean' },
  sslSubmitBtn: { kind: K.ACTION, section: 'views', component: 'components/views/settings.html', event: 'submit', variant: B.PRIMARY },
  adminUsersCard: { kind: K.SECTION, section: 'views', component: 'components/views/settings.html' },
  toggleAddUserBtn: { kind: K.ACTION, section: 'views', component: 'components/views/settings.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  createUserForm: { kind: K.FORM, section: 'views', component: 'components/views/settings.html' },
  newUserLoginInput: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.TEXT, valueType: 'string' },
  newUserPasswordInput: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.PASSWORD, valueType: 'string' },
  newUserIsAdminCheckbox: { kind: K.FIELD, section: 'views', component: 'components/views/settings.html', control: C.CHECKBOX, valueType: 'boolean' },
  cancelAddUserBtn: { kind: K.ACTION, section: 'views', component: 'components/views/settings.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  usersList: { kind: K.LIST, section: 'views', component: 'components/views/settings.html' }
};

export const viewsSection = Object.freeze({
  mainView: mainViewFacade,
  streamView: streamViewFacade,
  tracksView: tracksViewFacade,
  playlistsView: playlistsViewFacade,
  duplicatesView: duplicatesViewFacade,
  settingsView: settingsViewFacade
});
