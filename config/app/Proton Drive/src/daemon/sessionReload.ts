// A sign-in made in another process (`proton_drive auth login` runs a runtime of its own) saves the session where the
// daemon keeps it, but the running daemon still has the one it read at its start, or none. Reading it again puts the
// daemon where a restart would: signed in, its engine started afresh with the session (which checks the account
// again, #35). The same session read again changes nothing. One reload at a time: a second asked meanwhile waits for
// it and then reads again.
export function sessionReloader(deps: {
    auth: { isLoggedIn(): boolean; loadSession(): Promise<void> };
    // Which session the daemon has (its UID); undefined when none
    sessionId: () => string | undefined;
    // What the daemon does once signed in: the engine stopped and started again with the session, and so on
    startSignedIn: () => Promise<void>;
}): () => Promise<{ loggedIn: boolean }> {
    let running: Promise<{ loggedIn: boolean }> = Promise.resolve({ loggedIn: false });
    const reload = async (): Promise<{ loggedIn: boolean }> => {
        const before = deps.auth.isLoggedIn() ? deps.sessionId() : undefined;
        await deps.auth.loadSession();
        if (!deps.auth.isLoggedIn()) {
            return { loggedIn: false };
        }
        if (before === undefined || deps.sessionId() !== before) {
            await deps.startSignedIn();
        }
        return { loggedIn: true };
    };
    return () => {
        running = running.catch(() => ({ loggedIn: false })).then(reload);
        return running;
    };
}
