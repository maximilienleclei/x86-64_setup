import { readFileSync } from 'node:fs';
import fs from 'node:fs/promises';
import path from 'node:path';

import type { Logger } from '@protontech/drive-sdk';

export const EVENTS_LOCK_FILE = 'events.lock';

// Which process holds it: its number, and which boot and when in it the process started, so that a lock its holder
// left behind (a daemon that didn't stop cleanly) never stays held by whatever process gets that number next. A
// number alone said "held" for as long as any process had it: after a restart, another program usually does, as the
// same services start in the same order, and no daemon followed the changes in Proton Drive from then on.
type EventsLockPayload = {
    pid: number;
    bootId?: string;
    startTicks?: number;
};

/**
 * Try to acquire the events lock. If another process holds the lock, return false.
 * If there is a lock file, but its holder is gone (see holderAlive), remove it and try again.
 *
 * Call `releaseEventsLock` to release the lock at the end of the process.
 */
export async function tryAcquireEventsLock(cacheDir: string): Promise<boolean> {
    const lockPath = eventsLockPath(cacheDir);
    await fs.mkdir(cacheDir, { recursive: true });

    try {
        const raw = await fs.readFile(lockPath, 'utf8');
        if (holderAlive(parseLock(raw))) {
            return false;
        }
        await fs.unlink(lockPath).catch(() => {});
    } catch (error: unknown) {
        const err = error as NodeJS.ErrnoException;
        // ENOENT = no such file or directory
        if (err.code !== 'ENOENT') {
            throw error;
        }
    }

    const payload: EventsLockPayload = { pid: process.pid };
    const boot = bootId();
    const ticks = startTicks(process.pid);
    if (boot !== null && ticks !== null) {
        payload.bootId = boot;
        payload.startTicks = ticks;
    }
    try {
        await fs.writeFile(lockPath, JSON.stringify(payload), {
            flag: 'wx', // Fail if file already exists.
            encoding: 'utf8',
        });
    } catch (error: unknown) {
        const err = error as NodeJS.ErrnoException;
        // EEXIST = file already exists
        if (err.code === 'EEXIST') {
            return false;
        }
        throw error;
    }
    return true;
}

// The process the lock names, as text for a log line ("unknown" when it can't be read)
export async function eventsLockHolder(cacheDir: string): Promise<string> {
    try {
        const parsed = JSON.parse(await fs.readFile(eventsLockPath(cacheDir), 'utf8')) as { pid?: unknown };
        return typeof parsed?.pid === 'number' ? String(parsed.pid) : 'unknown';
    } catch {
        return 'unknown';
    }
}

function parseLock(raw: string): EventsLockPayload | null {
    try {
        const parsed = JSON.parse(raw) as { pid?: unknown; bootId?: unknown; startTicks?: unknown } | null;
        if (typeof parsed?.pid !== 'number' || !Number.isInteger(parsed.pid) || parsed.pid <= 0) {
            return null;
        }
        return {
            pid: parsed.pid,
            bootId: typeof parsed.bootId === 'string' ? parsed.bootId : undefined,
            startTicks: typeof parsed.startTicks === 'number' ? parsed.startTicks : undefined,
        };
    } catch {
        return null;
    }
}

// Whether the process that wrote the lock still runs: its number alive, in the same boot, started when it said. A lock
// from before boot and start were recorded is its holder's only if that process is a Proton Drive daemon.
function holderAlive(lock: EventsLockPayload | null): boolean {
    if (lock === null || !isProcessAlive(lock.pid)) {
        return false;
    }
    const boot = bootId();
    const ticks = startTicks(lock.pid);
    if (lock.bootId !== undefined && lock.startTicks !== undefined) {
        if (boot === null || ticks === null) {
            return true; // Nothing to tell them apart by: held, as before
        }
        return lock.bootId === boot && lock.startTicks === ticks;
    }
    const argv = commandLine(lock.pid);
    return argv === null || (argv.some((a) => path.basename(a) === 'proton_drive') && argv.includes('daemon'));
}

// This boot's id (Linux): another after a restart
export function bootId(): string | null {
    try {
        return readFileSync('/proc/sys/kernel/random/boot_id', 'utf8').trim() || null;
    } catch {
        return null;
    }
}

// Clock ticks since boot when the process started (Linux): /proc/<pid>/stat's 22nd field, counted after the name in
// parentheses (which may hold spaces)
export function startTicks(pid: number): number | null {
    try {
        const stat = readFileSync(`/proc/${pid}/stat`, 'utf8');
        const ticks = Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[19]);
        return Number.isFinite(ticks) ? ticks : null;
    } catch {
        return null;
    }
}

function commandLine(pid: number): string[] | null {
    try {
        return readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\0').filter((a) => a !== '');
    } catch {
        return null;
    }
}

function eventsLockPath(cacheDir: string): string {
    return path.join(cacheDir, EVENTS_LOCK_FILE);
}

export function isProcessAlive(pid: number): boolean {
    if (!Number.isInteger(pid) || pid <= 0) {
        return false;
    }
    try {
        // 0 is a signal to check if the process is alive.
        process.kill(pid, 0);
        return true;
    } catch (e: unknown) {
        const err = e as NodeJS.ErrnoException;
        // ESRCH = no such process
        if (err.code === 'ESRCH') {
            return false;
        }
        // EPERM = operation not permitted (e.g. process is running for our perspective)
        if (err.code === 'EPERM') {
            return true;
        }
        return false;
    }
}

/**
 * Releases the events lock if the current process is the holder.
 */
export async function releaseEventsLock(logger: Logger, cacheDir: string): Promise<void> {
    const lockPath = eventsLockPath(cacheDir);
    let raw: string;
    try {
        raw = await fs.readFile(lockPath, 'utf8');
    } catch (error: unknown) {
        const err = error as NodeJS.ErrnoException;
        // ENOENT = no such file or directory
        if (err.code === 'ENOENT') {
            return;
        }
        throw error;
    }

    try {
        const parsed = JSON.parse(raw) as { pid?: number };
        if (parsed.pid === process.pid) {
            await fs.unlink(lockPath);
        }
    } catch (error: unknown) {
        // Ignore malformed lock file.
        logger.warn(`Failed to release events lock: ${error}`);
    }
}
