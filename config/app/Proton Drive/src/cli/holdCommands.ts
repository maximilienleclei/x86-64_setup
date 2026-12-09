import { defaultControlSocketPath } from '../daemon/controlServer';
import { FILES_MISSING_ACTIONS } from '../sync/syncEngine';
import { DAEMON_NOT_RUNNING_MESSAGE } from './availabilityCommands';
import { controlSocketDirProblem } from './daemonProbe';

// The hold the engine asks the user about, as the CLI shows and answers it:
// - files-missing: the sync folder, or every item in it, missing (status filesMissing; POST /sync/files-missing).
export type HoldKind = 'files-missing';

interface FilesMissing {
    root: string;
    names: string[];
    items: number;
    message: string;
}

const ACTIONS: Record<HoldKind, readonly string[]> = {
    'files-missing': FILES_MISSING_ACTIONS,
};

const NOTHING: Record<HoldKind, string> = {
    'files-missing': 'Nothing is missing from the Proton Drive folder.',
};

function usage(kind: HoldKind): string {
    return `Usage: proton_drive ${kind} [${ACTIONS[kind].join('|')}]`;
}

function showMissing(missing: FilesMissing): void {
    console.log(missing.message);
    console.log(`${missing.items} items in: ${missing.names.join(', ')}`);
    console.log('Delete them from Proton Drive too:           proton_drive files-missing delete-in-cloud');
    console.log('Keep them in Proton Drive (online only):     proton_drive files-missing keep-online-only');
}

/**
 * Shows a hold (no action) or answers it, and returns the exit code: 0 done, 1 refused or misused, 2 the daemon isn't
 * running. `status` reads the daemon's /api/status; the answer goes over its user-only control socket, naming what the
 * status said is held, so that a hold that changed meanwhile is refused rather than acted on.
 */
export async function runHoldCommand(
    kind: HoldKind,
    action: string | undefined,
    deps: { status: () => Promise<Record<string, unknown>>; socketPath?: string; json?: boolean },
): Promise<number> {
    if (action !== undefined && !ACTIONS[kind].includes(action)) {
        console.error(usage(kind));
        return 1;
    }
    let status: Record<string, unknown>;
    try {
        status = await deps.status();
    } catch {
        console.error(DAEMON_NOT_RUNNING_MESSAGE);
        return 2;
    }
    const field = status.filesMissing ?? null;
    if (action === undefined) {
        if (deps.json) {
            console.log(JSON.stringify(field, null, 2));
        } else if (field === null) {
            console.log(NOTHING[kind]);
        } else {
            showMissing(field as FilesMissing);
        }
        return 0;
    }
    if (field === null) {
        console.error(NOTHING[kind]);
        return 1;
    }
    const socketPath = deps.socketPath ?? defaultControlSocketPath();
    const unsafe = controlSocketDirProblem(socketPath);
    if (unsafe !== null) {
        console.error(unsafe);
        return 1;
    }
    const body = { action, root: (field as FilesMissing).root, names: (field as FilesMissing).names };
    let res: Response;
    try {
        res = await fetch(`http://localhost/sync/${kind}`, {
            unix: socketPath,
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        } as RequestInit & { unix: string });
    } catch {
        console.error(DAEMON_NOT_RUNNING_MESSAGE);
        return 2;
    }
    const reply = (await res.json().catch(() => ({}))) as { error?: string; items?: number };
    if (!res.ok) {
        console.error(reply.error ?? `The daemon refused (HTTP ${res.status})`);
        return 1;
    }
    const items = reply.items ?? '?';
    const done: Record<string, string> = {
        'files-missing delete-in-cloud': `The ${items} missing items go to the Proton Drive trash.`,
        'files-missing keep-online-only': `The ${items} missing items stay in Proton Drive, online only.`,
    };
    console.log(done[`${kind} ${action}`]);
    return 0;
}
