import { controlSocketAccepts, controlSocketDirProblem } from './daemonProbe';

// After `proton_drive auth login` saved a session: a running daemon is told to read it (POST /auth/reload on its control
// socket), so it signs in and syncs without a restart. Not told when no daemon runs, or when it didn't answer as one
// that reads it again (an older daemon, say): the reason says why, for the CLI to say to restart it.
export async function tellDaemonSignedIn(
    socketPath: string,
): Promise<{ told: true; loggedIn: boolean } | { told: false; reason: string }> {
    const unsafe = controlSocketDirProblem(socketPath);
    if (unsafe !== null) {
        return { told: false, reason: unsafe };
    }
    if (!(await controlSocketAccepts(socketPath))) {
        return { told: false, reason: 'not-running' };
    }
    try {
        const res = await fetch('http://localhost/auth/reload', {
            unix: socketPath,
            method: 'POST',
            signal: AbortSignal.timeout(60_000),
        } as RequestInit & { unix: string });
        const body = (await res.json().catch(() => ({}))) as { loggedIn?: unknown; error?: unknown };
        if (!res.ok) {
            return { told: false, reason: typeof body.error === 'string' ? `${body.error} (HTTP ${res.status})` : `HTTP ${res.status}` };
        }
        return { told: true, loggedIn: body.loggedIn === true };
    } catch (error: unknown) {
        return { told: false, reason: error instanceof Error ? error.message : String(error) };
    }
}

// A command found no saved session: a running daemon signed in has it in memory, and is asked to save it again (POST
// /auth/save on its control socket). True once it did; false with no daemon, one signed out, or an older one.
export async function askDaemonToSaveSession(socketPath: string): Promise<boolean> {
    if (controlSocketDirProblem(socketPath) !== null || !(await controlSocketAccepts(socketPath))) {
        return false;
    }
    try {
        const res = await fetch('http://localhost/auth/save', {
            unix: socketPath,
            method: 'POST',
            signal: AbortSignal.timeout(30_000),
        } as RequestInit & { unix: string });
        const body = (await res.json().catch(() => ({}))) as { saved?: unknown };
        return res.ok && body.saved === true;
    } catch {
        return false;
    }
}

// `proton_drive auth logout`: a running daemon signs out too (POST /auth/logout), or it would sync on with the session
// in memory, and save it again for the next command (askDaemonToSaveSession). True once it did; false with no daemon.
export async function tellDaemonSignedOut(socketPath: string): Promise<boolean> {
    if (controlSocketDirProblem(socketPath) !== null || !(await controlSocketAccepts(socketPath))) {
        return false;
    }
    const res = await fetch('http://localhost/auth/logout', {
        unix: socketPath,
        method: 'POST',
        signal: AbortSignal.timeout(60_000),
    } as RequestInit & { unix: string });
    if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { error?: unknown };
        throw new Error(`The running daemon didn't sign out: ${typeof body.error === 'string' ? body.error : `HTTP ${res.status}`}`);
    }
    return true;
}

// A command signed out reads the session again once the daemon saved it (askDaemonToSaveSession): the keyring had lost
// it while the daemon kept syncing with it. True when it is signed in that way; one already signed in asks nothing.
export async function sessionFromDaemon(
    auth: { isLoggedIn(): boolean; loadSession(): Promise<void> },
    askDaemon: () => Promise<boolean>,
): Promise<boolean> {
    if (auth.isLoggedIn() || !(await askDaemon())) {
        return false;
    }
    await auth.loadSession();
    return auth.isLoggedIn();
}
