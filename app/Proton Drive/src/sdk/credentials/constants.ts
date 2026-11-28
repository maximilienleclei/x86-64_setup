import { APP_ID } from '../../linux/appId';

// Upstream's keyring identifiers, kept on purpose: renaming them would lose the stored session (a new sign-in).
export const CREDENTIALS_SERVICE = `${APP_ID}/drive-sdk-cli`;
export const CREDENTIALS_NAME = 'auth-session';
export const PASS_CREDENTIALS_PATH = `${CREDENTIALS_SERVICE}/${CREDENTIALS_NAME}`;
