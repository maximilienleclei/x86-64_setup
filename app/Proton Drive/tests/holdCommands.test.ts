import { afterEach, describe, expect, spyOn, test } from 'bun:test';
import { mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { runHoldCommand } from '../src/cli/holdCommands';
import { startControlServer } from '../src/daemon/controlServer';
import { FilesMissingRefused, HeldDeletionsRefused } from '../src/sync/syncEngine';

// proton_drive held-deletions [delete-in-cloud|restore] and proton_drive files-missing [delete-in-cloud|keep-online-only]:
// shown from the daemon's status, answered over its control socket with what the status said was held

const cleanups: Array<() => void | Promise<void>> = [];
afterEach(async () => {
    while (cleanups.length) await cleanups.pop()!();
});

const held = { items: 612, sample: ['Photos', 'Docs/a.txt'], since: Date.UTC(2026, 10, 28, 9, 30) };
const missing = { root: '/home/u/ProtonDrive', names: ['Docs', 'Photos'], items: 9, message: "Proton Drive's files are missing from ~/ProtonDrive. Nothing was deleted in Proton Drive." };

async function fakeDaemon(refuse?: Error) {
    const root = mkdtempSync(path.join(os.tmpdir(), 'pd-hold-'));
    cleanups.push(() => rmSync(root, { recursive: true, force: true }));
    const calls: unknown[][] = [];
    const socketPath = path.join(root, 'd', 'control.sock');
    const server = await startControlServer({
        socketPath,
        engine: {} as never,
        resolveHeldDeletions: async (action, expected) => {
            calls.push(['held', action, expected]);
            if (refuse) throw refuse;
            return held;
        },
        resolveFilesMissing: async (action, expected) => {
            calls.push(['missing', action, expected]);
            if (refuse) throw refuse;
            return { root: missing.root, names: missing.names, items: missing.items };
        },
    });
    cleanups.push(() => server.stop());
    return { socketPath, calls };
}

function capture() {
    const out: string[] = [];
    const err: string[] = [];
    const log = spyOn(console, 'log').mockImplementation((...a) => void out.push(a.join(' ')));
    const error = spyOn(console, 'error').mockImplementation((...a) => void err.push(a.join(' ')));
    cleanups.push(() => {
        log.mockRestore();
        error.mockRestore();
    });
    return { out: () => out.join('\n'), err: () => err.join('\n') };
}

const statusOf = (fields: Record<string, unknown>) => async () => ({ deletionsHeld: null, filesMissing: null, ...fields });

describe('proton_drive held-deletions', () => {
    test('shows what is held and how to answer, changing nothing', async () => {
        const { socketPath, calls } = await fakeDaemon();
        const io = capture();
        expect(await runHoldCommand('held-deletions', undefined, { status: statusOf({ deletionsHeld: held }), socketPath })).toBe(0);
        expect(io.out()).toContain('612 items deleted on this computer are waiting');
        expect(io.out()).toContain('Photos');
        expect(io.out()).toContain('Docs/a.txt');
        expect(io.out()).toContain('proton_drive held-deletions delete-in-cloud');
        expect(io.out()).toContain('proton_drive held-deletions restore');
        expect(calls).toEqual([]);
    });

    test('with nothing held, says so', async () => {
        const io = capture();
        expect(await runHoldCommand('held-deletions', undefined, { status: statusOf({}), socketPath: '/nonexistent.sock' })).toBe(0);
        expect(io.out()).toContain('Nothing deleted on this computer is waiting');
    });

    test('--json prints the status field', async () => {
        const io = capture();
        expect(await runHoldCommand('held-deletions', undefined, { status: statusOf({ deletionsHeld: held }), json: true })).toBe(0);
        expect(JSON.parse(io.out())).toEqual(held);
    });

    test('each answer posts the hold that was shown, and says what was done', async () => {
        for (const action of ['delete-in-cloud', 'restore']) {
            const { socketPath, calls } = await fakeDaemon();
            const io = capture();
            expect(await runHoldCommand('held-deletions', action, { status: statusOf({ deletionsHeld: held }), socketPath })).toBe(0);
            expect(calls).toEqual([['held', action, { since: held.since, items: held.items }]]);
            expect(io.out()).toContain(action === 'restore' ? 'come back from Proton Drive' : 'go to the Proton Drive trash');
        }
    });

    test('a refusal prints the daemon\'s reason and exits 1; nothing held posts nothing', async () => {
        const refused = await fakeDaemon(new HeldDeletionsRefused('What is waiting has changed'));
        let io = capture();
        expect(await runHoldCommand('held-deletions', 'restore', { status: statusOf({ deletionsHeld: held }), socketPath: refused.socketPath })).toBe(1);
        expect(io.err()).toContain('What is waiting has changed');

        const idle = await fakeDaemon();
        io = capture();
        expect(await runHoldCommand('held-deletions', 'delete-in-cloud', { status: statusOf({}), socketPath: idle.socketPath })).toBe(1);
        expect(io.err()).toContain('Nothing deleted on this computer is waiting');
        expect(idle.calls).toEqual([]);
    });

    test('an unknown answer prints the usage and exits 1, posting nothing', async () => {
        const { socketPath, calls } = await fakeDaemon();
        const io = capture();
        for (const action of ['keep-online-only', 'trash', 'RESTORE']) {
            expect(await runHoldCommand('held-deletions', action, { status: statusOf({ deletionsHeld: held }), socketPath })).toBe(1);
        }
        expect(io.err()).toContain('Usage: proton_drive held-deletions [delete-in-cloud|restore]');
        expect(calls).toEqual([]);
    });

    test('exits 2 with the not-running message when the daemon does not answer', async () => {
        const io = capture();
        const down = async () => {
            throw new Error('connection refused');
        };
        expect(await runHoldCommand('held-deletions', undefined, { status: down })).toBe(2);
        expect(io.err()).toContain("The Proton Drive daemon isn't running");
        const status = statusOf({ deletionsHeld: held });
        expect(await runHoldCommand('held-deletions', 'restore', { status, socketPath: path.join(os.tmpdir(), 'pd-none', 'c.sock') })).toBe(2);
    });
});

describe('proton_drive files-missing', () => {
    test('shows what is missing and how to answer', async () => {
        const io = capture();
        expect(await runHoldCommand('files-missing', undefined, { status: statusOf({ filesMissing: missing }), socketPath: '/nonexistent.sock' })).toBe(0);
        expect(io.out()).toContain(missing.message);
        expect(io.out()).toContain('Docs');
        expect(io.out()).toContain('proton_drive files-missing delete-in-cloud');
        expect(io.out()).toContain('proton_drive files-missing keep-online-only');
    });

    test('with nothing missing, says so', async () => {
        const io = capture();
        expect(await runHoldCommand('files-missing', undefined, { status: statusOf({}) })).toBe(0);
        expect(io.out()).toContain('Nothing is missing');
    });

    test('each answer posts the root and names that were shown', async () => {
        for (const action of ['delete-in-cloud', 'keep-online-only']) {
            const { socketPath, calls } = await fakeDaemon();
            capture();
            expect(await runHoldCommand('files-missing', action, { status: statusOf({ filesMissing: missing }), socketPath })).toBe(0);
            expect(calls).toEqual([['missing', action, { root: missing.root, names: missing.names }]]);
        }
    });

    test('a refusal prints the reason; an unknown answer prints the usage', async () => {
        const { socketPath, calls } = await fakeDaemon(new FilesMissingRefused('What is missing has changed'));
        const io = capture();
        expect(await runHoldCommand('files-missing', 'keep-online-only', { status: statusOf({ filesMissing: missing }), socketPath })).toBe(1);
        expect(io.err()).toContain('What is missing has changed');
        expect(await runHoldCommand('files-missing', 'restore', { status: statusOf({ filesMissing: missing }), socketPath })).toBe(1);
        expect(io.err()).toContain('Usage: proton_drive files-missing [delete-in-cloud|keep-online-only]');
        expect(calls).toHaveLength(1);
    });
});
