import { afterEach, describe, expect, spyOn, test } from 'bun:test';
import { mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { runHoldCommand } from '../src/cli/holdCommands';
import { startControlServer } from '../src/daemon/controlServer';
import { FilesMissingRefused } from '../src/sync/syncEngine';

// proton_drive files-missing [delete-in-cloud|keep-online-only]:
// shown from the daemon's status, answered over its control socket with what the status said was held

const cleanups: Array<() => void | Promise<void>> = [];
afterEach(async () => {
    while (cleanups.length) await cleanups.pop()!();
});

const missing = { root: '/home/u/ProtonDrive', names: ['Docs', 'Photos'], items: 9, message: "Proton Drive's files are missing from ~/ProtonDrive. Nothing was deleted in Proton Drive." };

async function fakeDaemon(refuse?: Error) {
    const root = mkdtempSync(path.join(os.tmpdir(), 'pd-hold-'));
    cleanups.push(() => rmSync(root, { recursive: true, force: true }));
    const calls: unknown[][] = [];
    const socketPath = path.join(root, 'd', 'control.sock');
    const server = await startControlServer({
        socketPath,
        engine: {} as never,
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

const statusOf = (fields: Record<string, unknown>) => async () => ({ filesMissing: null, ...fields });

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
