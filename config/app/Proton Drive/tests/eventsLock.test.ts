import { describe, expect, test } from 'bun:test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { standaloneRuntimeOptions } from '../src/cli/main';
import { PersistedEventsProvider } from '../src/sdk/events';
import { EVENTS_LOCK_FILE, tryAcquireEventsLock } from '../src/sdk/events/lock';

function tempDir(): string {
    return fs.mkdtempSync(path.join(os.tmpdir(), 'events-lock-'));
}

function bootId(): string {
    return fs.readFileSync('/proc/sys/kernel/random/boot_id', 'utf8').trim();
}

// Clock ticks since boot when the process started: /proc/<pid>/stat's 22nd field, after the name in parentheses
function startTicks(pid: number): number {
    const stat = fs.readFileSync(`/proc/${pid}/stat`, 'utf8');
    return Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[19]);
}

function writeLock(dir: string, payload: object) {
    fs.writeFileSync(path.join(dir, EVENTS_LOCK_FILE), JSON.stringify(payload));
}

function lockPid(dir: string): number {
    return JSON.parse(fs.readFileSync(path.join(dir, EVENTS_LOCK_FILE), 'utf8')).pid;
}

function recordingLogger() {
    const warnings: string[] = [];
    return {
        warnings,
        logger: { debug() {}, info() {}, warn: (m: string) => warnings.push(m), error() {} } as never,
    };
}

describe('the events lock', () => {
    // A command run while the daemon starts took the lock, and the daemon then followed no change in Proton Drive
    // for as long as it ran: a file changed elsewhere was never downloaded.
    test('a CLI command never takes it: only the daemon follows the events', () => {
        expect(standaloneRuntimeOptions(false).enablePersistedEvents).toBe(false);
        expect(standaloneRuntimeOptions(true).enablePersistedEvents).toBe(false);
    });

    test('the daemon says when another process holds it', async () => {
        const dir = tempDir();
        // A live process that is not this one: the test runner's parent
        writeLock(dir, { pid: process.ppid, bootId: bootId(), startTicks: startTicks(process.ppid) });
        const { logger, warnings } = recordingLogger();

        const provider = await PersistedEventsProvider.open(logger, dir);

        expect(provider.canListenForEvents()).toBe(false);
        expect(warnings.some((w) => w.includes(String(process.ppid)))).toBe(true);
        await provider.dispose();
        // Its holder's lock is left alone
        expect(fs.existsSync(path.join(dir, EVENTS_LOCK_FILE))).toBe(true);
    });

    test('a free lock is taken without a warning', async () => {
        const dir = tempDir();
        const { logger, warnings } = recordingLogger();

        const provider = await PersistedEventsProvider.open(logger, dir);

        expect(provider.canListenForEvents()).toBe(true);
        expect(warnings).toEqual([]);
        await provider.dispose();
        expect(fs.existsSync(path.join(dir, EVENTS_LOCK_FILE))).toBe(false);
    });

    // A daemon that didn't stop cleanly left its lock; after a restart its process number went to another program,
    // and every daemon after it followed no change in Proton Drive, thinking that program held the lock.
    describe('a lock its holder left behind is taken', () => {
        test('from an earlier boot, its number alive again', async () => {
            const dir = tempDir();
            writeLock(dir, { pid: process.ppid, bootId: 'an-earlier-boot', startTicks: startTicks(process.ppid) });
            expect(await tryAcquireEventsLock(dir)).toBe(true);
            expect(lockPid(dir)).toBe(process.pid);
        });

        test('from this boot, its number now another process', async () => {
            const dir = tempDir();
            writeLock(dir, { pid: process.ppid, bootId: bootId(), startTicks: startTicks(process.ppid) + 1 });
            expect(await tryAcquireEventsLock(dir)).toBe(true);
        });

        test('written before the boot and start were recorded, its number now another program', async () => {
            const dir = tempDir();
            writeLock(dir, { pid: process.ppid }); // The test runner's parent: a shell, not a Proton Drive daemon
            expect(await tryAcquireEventsLock(dir)).toBe(true);
        });
    });

    test('a lock its live holder wrote stays its', async () => {
        const dir = tempDir();
        writeLock(dir, { pid: process.ppid, bootId: bootId(), startTicks: startTicks(process.ppid) });
        expect(await tryAcquireEventsLock(dir)).toBe(false);
        expect(lockPid(dir)).toBe(process.ppid);
    });

    test('the lock taken says which boot and start it is', async () => {
        const dir = tempDir();
        expect(await tryAcquireEventsLock(dir)).toBe(true);
        expect(JSON.parse(fs.readFileSync(path.join(dir, EVENTS_LOCK_FILE), 'utf8'))).toEqual({
            pid: process.pid,
            bootId: bootId(),
            startTicks: startTicks(process.pid),
        });
    });
});
