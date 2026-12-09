// The app ID: the icon name, the tray indicator id and the keyring service derive from it.
export const APP_ID = 'net.leclei.ProtonDrive';
// Upstream's, under which a machine set up before kept its session in the keyring: read once, then moved under APP_ID
// (sdk/credentials/secretCredentialsStore.ts), so no new sign-in follows the rename
export const LEGACY_APP_ID = 'io.github.kosidhar.ProtonDrive';
