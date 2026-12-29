import fs from 'node:fs/promises';
import path from 'node:path';

import { bootId, isProcessAlive, startTicks } from '../events/lock';

// One process of this user refreshes the session at a time: a refresh token works once, and Proton refuses a second
// use of it. Two processes refreshing at once (the daemon and a command, at the start after the access token expired)
// had the second refused, and the SDK then signed out, taking the session out of the keyring for every process.
export const REFRESH_LOCK_FILE = 'session-refresh.lock';

// Longer than a refresh can take (its request gives up after 30 s): a lock older than this is left over, whoever wrote it
const STALE_AFTER_MS = 90_000;
// The wait for another process's refresh, which ends within a second or so: a short one-off wait, not a poller
const WAIT_STEP_MS = 50;

type Holder = { pid?: unknown; bootId?: unknown; startTicks?: unknown; since?: unknown };

export async function withRefreshLock<T>(dir: string, fn: () => Promise<T>): Promise<T> {
    const lockPath = path.join(dir, REFRESH_LOCK_FILE);
    await fs.mkdir(dir, { recursive: true });
    const mine = JSON.stringify({ pid: process.pid, bootId: bootId(), startTicks: startTicks(process.pid), since: Date.now() });
    for (;;) {
        try {
            await fs.writeFile(lockPath, mine, { flag: 'wx', encoding: 'utf8' }); // Fails if the file is there
            break;
        } catch (error: unknown) {
            if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
        }
        const held = await fs.readFile(lockPath, 'utf8').catch(() => null);
        if (held !== null && !heldByALiveProcess(held)) {
            // Removed only if it is still the one found left over, not one another waiter took meanwhile
            if ((await fs.readFile(lockPath, 'utf8').catch(() => null)) === held) {
                await fs.unlink(lockPath).catch(() => {});
            }
            continue;
        }
        await Bun.sleep(WAIT_STEP_MS);
    }
    try {
        return await fn();
    } finally {
        if ((await fs.readFile(lockPath, 'utf8').catch(() => null)) === mine) {
            await fs.unlink(lockPath).catch(() => {});
        }
    }
}

// Whether the process that wrote the lock still holds it: alive, the same one (same boot, started when it said), and
// not for longer than a refresh takes. A lock that can't be read is left over.
function heldByALiveProcess(raw: string): boolean {
    let holder: Holder;
    try {
        holder = JSON.parse(raw) as Holder;
    } catch {
        return false;
    }
    if (typeof holder?.pid !== 'number' || !isProcessAlive(holder.pid)) return false;
    if (typeof holder.since !== 'number' || Date.now() - holder.since > STALE_AFTER_MS) return false;
    const boot = bootId();
    if (typeof holder.bootId === 'string' && boot !== null && holder.bootId !== boot) return false;
    const ticks = startTicks(holder.pid);
    if (typeof holder.startTicks === 'number' && ticks !== null && holder.startTicks !== ticks) return false;
    return true;
}
