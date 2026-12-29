import { UI_ELEMENT_KINDS as K } from '../../runtime.js';
import { BUTTON_SIZES as S, BUTTON_VARIANTS as B, FIELD_CONTROLS as C } from '../../primitives.js';

export const loginFacade = {
  page: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  brandSubtitle: { kind: K.TEXT, section: 'auth', component: 'components/auth/login.html' },
  tabs: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  tabButtons: { kind: K.COLLECTION, section: 'auth', component: 'components/auth/login.html', selector: '.auth-tab', variant: B.TAB },
  tabLogin: { kind: K.ACTION, section: 'auth', component: 'components/auth/login.html', event: 'click', variant: B.TAB },
  tabToken: { kind: K.ACTION, section: 'auth', component: 'components/auth/login.html', event: 'click', variant: B.TAB },
  tabRegister: { kind: K.ACTION, section: 'auth', component: 'components/auth/login.html', event: 'click', variant: B.TAB },
  infoBanner: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  infoText: { kind: K.TEXT, section: 'auth', component: 'components/auth/login.html' },
  errorBanner: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  errorText: { kind: K.TEXT, section: 'auth', component: 'components/auth/login.html' },
  form: { kind: K.FORM, section: 'auth', component: 'components/auth/login.html' },
  usernameGroup: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  usernameInput: { kind: K.FIELD, section: 'auth', component: 'components/auth/login.html', control: C.TEXT, valueType: 'string' },
  passwordGroup: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  passwordInput: { kind: K.FIELD, section: 'auth', component: 'components/auth/login.html', control: C.PASSWORD, valueType: 'string' },
  togglePasswordBtn: { kind: K.ACTION, section: 'auth', component: 'components/auth/login.html', event: 'click', variant: B.ICON },
  eyeIcon: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  tokenGroup: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  tokenInput: { kind: K.FIELD, section: 'auth', component: 'components/auth/login.html', control: C.TEXT, valueType: 'string' },
  confirmPasswordGroup: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  confirmPasswordInput: { kind: K.FIELD, section: 'auth', component: 'components/auth/login.html', control: C.PASSWORD, valueType: 'string' },
  submitBtn: { kind: K.ACTION, section: 'auth', component: 'components/auth/login.html', event: 'submit', variant: B.PRIMARY, size: S.BLOCK },
  submitBtnText: { kind: K.TEXT, section: 'auth', component: 'components/auth/login.html' },
  serverSection: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  toggleServerBtn: { kind: K.ACTION, section: 'auth', component: 'components/auth/login.html', event: 'click', variant: B.SECONDARY, size: S.SM },
  currentServerLabel: { kind: K.TEXT, section: 'auth', component: 'components/auth/login.html' },
  serverHostForm: { kind: K.CONTAINER, section: 'auth', component: 'components/auth/login.html' },
  serverHostInput: { kind: K.FIELD, section: 'auth', component: 'components/auth/login.html', control: C.URL, valueType: 'string' },
  saveHostBtn: { kind: K.ACTION, section: 'auth', component: 'components/auth/login.html', event: 'click', variant: B.PRIMARY, size: S.SM },
  themeStrip: { kind: K.LIST, section: 'auth', component: 'components/auth/login.html' },
  themeChipTemplate: { kind: K.TEMPLATE, section: 'auth', component: 'components/auth/login.html', optional: true }
};

export const authSection = Object.freeze({
  login: loginFacade
});
