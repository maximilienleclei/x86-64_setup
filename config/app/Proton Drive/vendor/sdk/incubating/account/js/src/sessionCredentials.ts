export type SessionInfo = {
    uid: string;
    accessToken: string;
    refreshToken?: string;
};

/**
 * Session state used by the account module. Implementations are provided by the host (e.g. CLI).
 */
export interface SessionCredentials {
    readonly uid: string | undefined;
    readonly accessToken: string | undefined;
    readonly refreshToken: string | undefined;

    on(event: 'sessionInfoChanged', callback: () => void): void;

    isLoggedIn(): boolean;
    isTelemetryEnabled(): boolean;
    getUserKeyPassword(): string | undefined;
    load(): Promise<void>;
    setUserKeyPassword(userKeyPassword: string): Promise<void>;
    setSessionInfo(info: SessionInfo): Promise<void>;
    setTelemetryEnabled(enabled: boolean): Promise<void>;
    signOut(): Promise<void>;

    /**
     * Runs a refresh with no other process of the host refreshing the same session meanwhile, after taking the session
     * as stored now: another process may have refreshed it, which spent the refresh token this one holds. Hosts that
     * run one process need not offer it.
     */
    exclusiveRefresh?<T>(refresh: () => Promise<T>): Promise<T>;
}
