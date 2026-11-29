import { describe, expect, test } from 'bun:test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { standaloneRuntimeOptions } from '../src/cli/main';
import { PersistedEventsProvider } from '../src/sdk/events';
import { EVENTS_LOCK_FILE } from '../src/sdk/events/lock';

function tempDir(): string {
    return fs.mkdtempSync(path.join(os.tmpdir(), 'events-lock-'));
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
        fs.writeFileSync(path.join(dir, EVENTS_LOCK_FILE), JSON.stringify({ pid: process.ppid }));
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
});
