import { UI_ELEMENT_KINDS as K } from '../../runtime.js';
import { BUTTON_SIZES as S, BUTTON_VARIANTS as B, FIELD_CONTROLS as C } from '../../primitives.js';

export const authModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/authModal.html' },
  title: { kind: K.TEXT, section: 'modals', component: 'components/modals/authModal.html' },
  error: { kind: K.TEXT, section: 'modals', component: 'components/modals/authModal.html' },
  form: { kind: K.FORM, section: 'modals', component: 'components/modals/authModal.html' },
  username: { kind: K.FIELD, section: 'modals', component: 'components/modals/authModal.html', control: C.TEXT, valueType: 'string' },
  password: { kind: K.FIELD, section: 'modals', component: 'components/modals/authModal.html', control: C.PASSWORD, valueType: 'string' },
  submitBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/authModal.html', event: 'submit', variant: B.PRIMARY }
};

export const playlistModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/playlistModal.html' },
  form: { kind: K.FORM, section: 'modals', component: 'components/modals/playlistModal.html' },
  titleInput: { kind: K.FIELD, section: 'modals', component: 'components/modals/playlistModal.html', control: C.TEXT, valueType: 'string' },
  cancelBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/playlistModal.html', event: 'click', variant: B.SECONDARY }
};

export const addToPlaylistModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/addToPlaylistModal.html' },
  list: { kind: K.LIST, section: 'modals', component: 'components/modals/addToPlaylistModal.html' },
  closeBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/addToPlaylistModal.html', event: 'click', variant: B.SECONDARY }
};

export const trackVersionsModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/trackVersionsModal.html' },
  currentInfo: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/trackVersionsModal.html' },
  currentText: { kind: K.TEXT, section: 'modals', component: 'components/modals/trackVersionsModal.html' },
  filterChips: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/trackVersionsModal.html' },
  filterChipItems: { kind: K.COLLECTION, section: 'modals', component: 'components/modals/trackVersionsModal.html', selector: '.version-filter-chip', variant: B.CHIP },
  dynamicSourceChips: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/trackVersionsModal.html' },
  candidatesList: { kind: K.LIST, section: 'modals', component: 'components/modals/trackVersionsModal.html' },
  closeBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/trackVersionsModal.html', event: 'click', variant: B.SECONDARY }
};

export const deleteTrackModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/deleteTrackModal.html' },
  preview: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/deleteTrackModal.html' },
  cover: { kind: K.MEDIA, section: 'modals', component: 'components/modals/deleteTrackModal.html' },
  title: { kind: K.TEXT, section: 'modals', component: 'components/modals/deleteTrackModal.html' },
  artist: { kind: K.TEXT, section: 'modals', component: 'components/modals/deleteTrackModal.html' },
  deleteFileCheckbox: { kind: K.FIELD, section: 'modals', component: 'components/modals/deleteTrackModal.html', control: C.CHECKBOX, valueType: 'boolean' },
  cancelBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/deleteTrackModal.html', event: 'click', variant: B.SECONDARY },
  confirmBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/deleteTrackModal.html', event: 'click', variant: B.DANGER }
};

export const uploadModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  closeBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/uploadTracksModal.html', event: 'click', variant: B.ICON },
  dropZone: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  fileInput: { kind: K.FIELD, section: 'modals', component: 'components/modals/uploadTracksModal.html', control: C.FILE },
  pluginExtensions: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  selectedSection: { kind: K.SECTION, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  selectedCount: { kind: K.TEXT, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  clearFilesBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/uploadTracksModal.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  filesList: { kind: K.LIST, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  progressSection: { kind: K.SECTION, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  progressStatus: { kind: K.TEXT, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  progressPercent: { kind: K.TEXT, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  progressBar: { kind: K.PROGRESS, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  error: { kind: K.TEXT, section: 'modals', component: 'components/modals/uploadTracksModal.html' },
  cancelBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/uploadTracksModal.html', event: 'click', variant: B.SECONDARY },
  submitBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/uploadTracksModal.html', event: 'click', variant: B.PRIMARY }
};

export const qrConnectModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/qrConnectModal.html' },
  closeBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/qrConnectModal.html', event: 'click', variant: B.ICON },
  error: { kind: K.TEXT, section: 'modals', component: 'components/modals/qrConnectModal.html' },
  qrImg: { kind: K.MEDIA, section: 'modals', component: 'components/modals/qrConnectModal.html' },
  spinner: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/qrConnectModal.html' },
  serverUrlInput: { kind: K.FIELD, section: 'modals', component: 'components/modals/qrConnectModal.html', control: C.URL, valueType: 'string' },
  applyHostBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/qrConnectModal.html', event: 'click', variant: B.PRIMARY, size: S.SM },
  payloadInput: { kind: K.FIELD, section: 'modals', component: 'components/modals/qrConnectModal.html', control: C.TEXT, valueType: 'string' },
  copyPayloadBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/qrConnectModal.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  copyPayloadText: { kind: K.TEXT, section: 'modals', component: 'components/modals/qrConnectModal.html' },
  refreshBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/qrConnectModal.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  downloadBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/qrConnectModal.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  doneBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/qrConnectModal.html', event: 'click', variant: B.PRIMARY, size: S.SM }
};

export const equalizerModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/equalizerModal.html' },
  card: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/equalizerModal.html' },
  powerStatus: { kind: K.STATE, section: 'modals', component: 'components/modals/equalizerModal.html' },
  powerToggle: { kind: K.FIELD, section: 'modals', component: 'components/modals/equalizerModal.html', control: C.SWITCH, valueType: 'boolean' },
  closeBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/equalizerModal.html', event: 'click', variant: B.ICON },
  loudnessStatus: { kind: K.STATE, section: 'modals', component: 'components/modals/equalizerModal.html' },
  loudnessToggle: { kind: K.FIELD, section: 'modals', component: 'components/modals/equalizerModal.html', control: C.SWITCH, valueType: 'boolean' },
  loudnessBadge: { kind: K.STATE, section: 'modals', component: 'components/modals/equalizerModal.html' },
  currentPresetLabel: { kind: K.TEXT, section: 'modals', component: 'components/modals/equalizerModal.html' },
  presetsContainer: { kind: K.LIST, section: 'modals', component: 'components/modals/equalizerModal.html' },
  presetChipTemplate: { kind: K.TEMPLATE, section: 'modals', component: 'components/modals/equalizerModal.html', optional: true },
  bandsGrid: { kind: K.LIST, section: 'modals', component: 'components/modals/equalizerModal.html' },
  bandColTemplate: { kind: K.TEMPLATE, section: 'modals', component: 'components/modals/equalizerModal.html', optional: true },
  bassBoostVal: { kind: K.TEXT, section: 'modals', component: 'components/modals/equalizerModal.html' },
  bassBoostSlider: { kind: K.FIELD, section: 'modals', component: 'components/modals/equalizerModal.html', control: C.RANGE, valueType: 'number' },
  limiterGrid: { kind: K.LIST, section: 'modals', component: 'components/modals/equalizerModal.html' },
  limiterCardTemplate: { kind: K.TEMPLATE, section: 'modals', component: 'components/modals/equalizerModal.html', optional: true },
  resetFlatBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/equalizerModal.html', event: 'click', variant: B.SECONDARY },
  applyCloseBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/equalizerModal.html', event: 'click', variant: B.PRIMARY }
};

export const devicesModalFacade = {
  root: { kind: K.MODAL, section: 'modals', component: 'components/modals/devicesModal.html' },
  closeBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/devicesModal.html', event: 'click', variant: B.ICON },
  localCard: { kind: K.CONTAINER, section: 'modals', component: 'components/modals/devicesModal.html' },
  localName: { kind: K.TEXT, section: 'modals', component: 'components/modals/devicesModal.html' },
  localStatus: { kind: K.TEXT, section: 'modals', component: 'components/modals/devicesModal.html' },
  localActiveBadge: { kind: K.STATE, section: 'modals', component: 'components/modals/devicesModal.html' },
  selectLocalBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/devicesModal.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  refreshBtn: { kind: K.ACTION, section: 'modals', component: 'components/modals/devicesModal.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  remoteList: { kind: K.LIST, section: 'modals', component: 'components/modals/devicesModal.html' }
};

export const modalsSection = Object.freeze({
  authModal: authModalFacade,
  playlistModal: playlistModalFacade,
  addToPlaylistModal: addToPlaylistModalFacade,
  trackVersionsModal: trackVersionsModalFacade,
  deleteTrackModal: deleteTrackModalFacade,
  uploadModal: uploadModalFacade,
  qrConnectModal: qrConnectModalFacade,
  equalizerModal: equalizerModalFacade,
  devicesModal: devicesModalFacade
});
