import { existsSync, lstatSync, type Stats } from 'node:fs';
import net from 'node:net';
import path from 'node:path';

import { SYNC_DIR_MOVING } from '../sync/folderMove';
import { SyncStateDatabase } from '../sync/syncStateDb';
import { virtualStoreProblem } from '../sync/virtualStore';

// What the CLI says instead of running an engine of its own on files that are moving to a new sync folder: only the
// daemon finishes that move (with its engine held)
export const MOVING_FILES_MESSAGE =
    'Proton Drive is in the middle of moving your files. Start the Proton Drive app/daemon to finish moving files, then try again.';

// Whether something accepts a connection on the control socket within timeoutMs
export function controlSocketAccepts(socketPath: string, timeoutMs = 1000): Promise<boolean> {
    return new Promise((resolve) => {
        const socket = net.connect(socketPath);
        const done = (accepted: boolean) => {
            clearTimeout(timer);
            socket.destroy();
            resolve(accepted);
        };
        const timer = setTimeout(() => done(false), timeoutMs);
        socket.once('connect', () => done(true));
        socket.once('error', () => done(false));
    });
}

// Why the folder holding the control socket can't be trusted, or null. The daemon makes it a 0700 folder of the user's;
// in the /tmp fallback (no XDG_RUNTIME_DIR) anyone could make it first. One that is missing just means no daemon runs.
export function controlSocketDirProblem(socketPath: string, uid: number = process.getuid?.() ?? -1): string | null {
    const dir = path.dirname(socketPath);
    let st: Stats | undefined;
    try {
        st = lstatSync(dir, { throwIfNoEntry: false });
    } catch (error: unknown) {
        return `Can't check the Proton Drive control socket's folder ${dir} (${error instanceof Error ? error.message : String(error)})`;
    }
    if (!st) {
        return null;
    }
    if (!st.isDirectory() || st.uid !== uid || (st.mode & 0o077) !== 0) {
        return `The Proton Drive control socket's folder ${dir} isn't private to you (owner ${st.uid}, mode ${(st.mode & 0o7777).toString(8)}); not connecting to it`;
    }
    return null;
}

// The daemon runs when its control socket accepts a connection; failing that, when its TCP API answers (a daemon with
// no socket, which runs all the same)
export async function daemonRunning(opts: { socketPath: string; statusUrl: string; timeoutMs?: number }): Promise<boolean> {
    const timeoutMs = opts.timeoutMs ?? 1000;
    if (await controlSocketAccepts(opts.socketPath, timeoutMs)) {
        return true;
    }
    try {
        const res = await fetch(opts.statusUrl, { signal: AbortSignal.timeout(timeoutMs) });
        return res.ok;
    } catch {
        return false;
    }
}

// Why an engine of the CLI's own may not run on the files: the sync folder is moving (meta syncDirMoving: MOVING_FILES_MESSAGE),
// or the files are in the virtual drive's store (see virtualStoreProblem). Null when neither, or with no database yet.
export function filesUnavailable(dbPath: string): string | null {
    if (!existsSync(dbPath)) {
        return null;
    }
    const stateDb = new SyncStateDatabase(dbPath);
    try {
        if (stateDb.getMeta(SYNC_DIR_MOVING) !== null) {
            return MOVING_FILES_MESSAGE;
        }
        return virtualStoreProblem(stateDb, path.dirname(dbPath));
    } finally {
        stateDb.close();
    }
}

// What a standalone sync pass ended with, as the CLI reports it: the engine's reason when the pass held (the files
// missing from the folder) or failed, else null
export function syncPassError(status: { state: string; lastError: string | null }): string | null {
    return status.state === 'error' ? (status.lastError ?? 'The sync failed') : null;
}
