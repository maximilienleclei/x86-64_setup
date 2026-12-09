import { APP_ID, LEGACY_APP_ID } from '../../linux/appId';

// The keyring identifiers. A session found only under the legacy ones (upstream's app ID) is moved under these on load.
export const CREDENTIALS_SERVICE = `${APP_ID}/drive-sdk-cli`;
export const CREDENTIALS_NAME = 'auth-session';
export const PASS_CREDENTIALS_PATH = `${CREDENTIALS_SERVICE}/${CREDENTIALS_NAME}`;
export const LEGACY_CREDENTIALS_SERVICE = `${LEGACY_APP_ID}/drive-sdk-cli`;
export const LEGACY_PASS_CREDENTIALS_PATH = `${LEGACY_CREDENTIALS_SERVICE}/${CREDENTIALS_NAME}`;
