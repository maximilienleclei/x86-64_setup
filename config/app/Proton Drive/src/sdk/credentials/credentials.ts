import { randomBytes } from 'node:crypto';
import { withRefreshLock } from './refreshLock';
import { SessionFileRefusedError } from './sessionLocation';

import { Logger } from '@protontech/drive-sdk';

import type { SessionCredentials, SessionInfo } from 'proton-drive-sdk-account';

import type { CredentialsStore } from './interface';
import type { SessionLocation } from './sessionLocation';

export class Credentials implements SessionCredentials {
    private cachePassword?: string;
    private userKeyPassword?: string;
    private sessionInfo?: SessionInfo;
    private telemetryEnabled?: boolean;
    // Set during a refresh that found another account's session in the keyring (a sign-in made meanwhile): this
    // session refused then signs this process out, and leaves that one where it is
    private keyringHoldsAnother = false;

    private readonly sessionInfoChangedCallbacks = new Set<() => void>();

    constructor(
        private readonly store: CredentialsStore,
        private readonly logger: Logger,
        // Where the lock that keeps this user's processes from refreshing the session at once is (refreshLock.ts);
        // none: this process only
        private readonly refreshLockDir?: string,
    ) {}

    on(_: 'sessionInfoChanged', callback: () => void): void {
        this.sessionInfoChangedCallbacks.add(callback as () => void);
    }

    isLoggedIn(): boolean {
        return !!this.userKeyPassword && !!this.sessionInfo;
    }

    /** Where the session is kept; null when there is none. A store that does not say is the keyring. */
    sessionLocation(): SessionLocation | null {
        return this.store.location ? this.store.location() : { storage: 'keyring' };
    }

    isTelemetryEnabled(): boolean {
        if (!this.isLoggedIn()) {
            return false;
        }
        return this.telemetryEnabled ?? false;
    }

    getUserKeyPassword(): string | undefined {
        return this.userKeyPassword;
    }

    async getCachePassword(): Promise<string> {
        if (!this.cachePassword) {
            this.cachePassword = randomBytes(32).toString('base64');
            await this.persistCredentials();
        }
        return this.cachePassword;
    }

    get uid(): string | undefined {
        return this.sessionInfo?.uid;
    }

    get accessToken(): string | undefined {
        return this.sessionInfo?.accessToken;
    }

    get refreshToken(): string | undefined {
        return this.sessionInfo?.refreshToken;
    }

    async load(): Promise<void> {
        const raw = await this.store.load();
        if (!raw) {
            this.logger.debug(`No session loaded`);
            return;
        }
        this.cachePassword = raw.cachePassword;
        this.userKeyPassword = raw.userKeyPassword;
        this.sessionInfo = raw.session;
        this.telemetryEnabled = raw.telemetryEnabled;
        this.notifySessionInfoChanged();
    }

    async setUserKeyPassword(userKeyPassword: string): Promise<void> {
        this.userKeyPassword = userKeyPassword;
        await this.persistCredentials();
        this.notifySessionInfoChanged();
    }

    async setSessionInfo(info: SessionInfo): Promise<void> {
        this.sessionInfo = info;
        await this.persistCredentials();
        this.notifySessionInfoChanged();
    }

    async setTelemetryEnabled(enabled: boolean): Promise<void> {
        this.telemetryEnabled = enabled;
        await this.persistCredentials();
    }

    // Saves the session held in memory where it is kept, again: the keyring can lose it while this process still has
    // it (KWallet rewrote its file without it once), and every other process is then signed out. False when signed out.
    async saveAgain(): Promise<boolean> {
        if (!this.isLoggedIn()) {
            return false;
        }
        await this.persistCredentials();
        return true;
    }

    async signOut(): Promise<void> {
        this.logger.debug(`Signing out`);
        this.userKeyPassword = undefined;
        this.sessionInfo = undefined;
        this.telemetryEnabled = undefined;
        if (!this.keyringHoldsAnother) {
            await this.store.remove();
        }
        this.notifySessionInfoChanged();
    }

    // A refresh of the session (the SDK's ApiClient), with no other process of this user refreshing meanwhile, and
    // with the session as the keyring holds it now: another process may have refreshed it since this one read it,
    // which spent the refresh token this one holds. Proton refuses a spent one, and the refusal signed out
    async exclusiveRefresh<T>(refresh: () => Promise<T>): Promise<T> {
        const run = async () => {
            await this.takeSessionRefreshedElsewhere();
            try {
                return await refresh();
            } finally {
                this.keyringHoldsAnother = false;
            }
        };
        return this.refreshLockDir === undefined ? run() : withRefreshLock(this.refreshLockDir, run);
    }

    // The keyring's session, when it is this one refreshed by another process. A keyring that can't be read, or holds
    // none (lost: see saveAgain), leaves the one in memory to refresh with.
    private async takeSessionRefreshedElsewhere(): Promise<void> {
        if (!this.sessionInfo) {
            return;
        }
        let stored: Awaited<ReturnType<CredentialsStore['load']>>;
        try {
            stored = await this.store.load();
        } catch (error) {
            this.logger.warn(`Can't read the session again before refreshing it: ${error}`);
            return;
        }
        if (!stored?.session) {
            return;
        }
        if (stored.session.uid !== this.sessionInfo.uid) {
            this.keyringHoldsAnother = true;
            return;
        }
        if (
            stored.session.accessToken === this.sessionInfo.accessToken &&
            stored.session.refreshToken === this.sessionInfo.refreshToken
        ) {
            return;
        }
        this.logger.info(`The session was refreshed by another process: using it`);
        this.sessionInfo = stored.session;
        this.notifySessionInfoChanged();
    }

    private async persistCredentials(): Promise<void> {
        if (!this.userKeyPassword || !this.sessionInfo) {
            return;
        }
        try {
            await this.saveSnapshot(this.userKeyPassword, this.sessionInfo);
        } catch (error) {
            // The user chose no stored session over a file (PROTONDRIVE_NO_FILE_SESSION) and there's no keyring: the
            // session must not live on in memory either, or the app would say signed in after saying it is not (#537)
            if (error instanceof SessionFileRefusedError) {
                this.userKeyPassword = undefined;
                this.sessionInfo = undefined;
                this.notifySessionInfoChanged();
            }
            throw error;
        }
    }

    private async saveSnapshot(userKeyPassword: string, session: SessionInfo): Promise<void> {
        await this.store.save({
            cachePassword: this.cachePassword,
            userKeyPassword,
            session,
            telemetryEnabled: this.telemetryEnabled,
        });
    }

    private notifySessionInfoChanged(): void {
        this.sessionInfoChangedCallbacks.forEach((callback) => callback());
    }
}
