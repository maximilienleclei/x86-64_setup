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
