import { afterEach, describe, expect, test } from 'bun:test';
import { mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { StatusChanges, statusStreamResponse } from '../src/daemon/statusStream';
import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

const cleanups: Array<() => void> = [];
afterEach(() => {
    while (cleanups.length) cleanups.pop()!();
});

// A fake timer: what was scheduled, run by hand
function fakeSchedule() {
    const timers: Array<{ run: () => void; delayMs: number; cancelled: boolean }> = [];
    return {
        timers,
        live: () => timers.filter((t) => !t.cancelled),
        async runAll() {
            for (const timer of this.live()) {
                timer.cancelled = true;
                timer.run();
            }
            await new Promise((resolve) => setTimeout(resolve, 0)); // the status is built asynchronously
        },
        schedule: (run: () => void, delayMs: number) => {
            const timer = { run, delayMs, cancelled: false };
            timers.push(timer);
            return () => void (timer.cancelled = true);
        },
    };
}

describe('StatusChanges: a status sent each time it differs, never on a timer', () => {
    test('changes close together are one rebuild, and only a different status is sent', async () => {
        let status = { state: 'idle' };
        let built = 0;
        const timers = fakeSchedule();
        const changes = new StatusChanges(async () => (built++, status), { schedule: timers.schedule });
        const sent: unknown[] = [];
        changes.subscribe((s) => sent.push(s));
        changes.changed();
        changes.changed();
        expect(timers.live().length).toBe(1);
        status = { state: 'syncing' };
        await timers.runAll();
        expect(built).toBe(1);
        expect(sent).toEqual([{ state: 'syncing' }]);
        // Asked again, the same status: nothing sent
        await timers.runAll(); // (the follow-up for the cached stats)
        changes.changed();
        await timers.runAll();
        expect(sent).toEqual([{ state: 'syncing' }]);
    });

    test('a status sent is built once more a moment later, for the stats the engine caches', async () => {
        let status = { stats: 1 };
        const timers = fakeSchedule();
        const changes = new StatusChanges(async () => status, { schedule: timers.schedule, delayMs: 250, settleMs: 5000 });
        const sent: unknown[] = [];
        changes.subscribe((s) => sent.push(s));
        changes.changed();
        await timers.runAll();
        expect(timers.live().map((t) => t.delayMs)).toEqual([5000]);
        status = { stats: 2 };
        await timers.runAll();
        expect(sent).toEqual([{ stats: 1 }, { stats: 2 }]);
        await timers.runAll(); // The follow-up's follow-up: the same status, nothing sent, nothing more scheduled
        expect(timers.live()).toEqual([]);
    });

    test('nothing is built while nobody listens', async () => {
        let built = 0;
        const timers = fakeSchedule();
        const changes = new StatusChanges(async () => (built++, {}), { schedule: timers.schedule });
        changes.changed();
        await timers.runAll();
        expect(built).toBe(0);
        expect(timers.live()).toEqual([]);
    });
});

describe('GET /api/status/stream', () => {
    test('the status first, then each change, a line each; a closed reader lets go', async () => {
        let status: Record<string, unknown> = { state: 'idle' };
        const timers = fakeSchedule();
        const changes = new StatusChanges(async () => status, { schedule: timers.schedule });
        const abort = new AbortController();
        const res = await statusStreamResponse(new Request('http://localhost/api/status/stream', { signal: abort.signal }), changes);
        expect(res.headers.get('content-type')).toBe('application/x-ndjson');
        const reader = res.body!.getReader();
        const decoder = new TextDecoder();
        const line = async () => JSON.parse(decoder.decode((await reader.read()).value!).trim());
        expect(await line()).toEqual({ state: 'idle' });
        status = { state: 'syncing' };
        changes.changed();
        await timers.runAll();
        expect(await line()).toEqual({ state: 'syncing' });
        expect(changes.listening).toBe(1);
        abort.abort();
        expect(changes.listening).toBe(0);
    });
});

describe('The engine says when what its status shows may have changed', () => {
    function setup() {
        const dir = mkdtempSync(path.join(os.tmpdir(), 'pd-status-'));
        cleanups.push(() => rmSync(dir, { recursive: true, force: true }));
        const stateDb = new SyncStateDatabase(path.join(dir, 'state.sqlite'));
        cleanups.push(() => stateDb.close());
        stateDb.updateSettings({ syncDir: path.join(dir, 'ProtonDrive') });
        const drive = makeMockDrive();
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
            ...uploadAtOnce,
        });
        cleanups.push(() => void engine.stop());
        let told = 0;
        engine.onStatusChange = () => void told++;
        return { engine, stateDb, told: () => told };
    }

    test('each field and collection getStatus() reads, and the settings, tell it', () => {
        const { engine, stateDb, told } = setup();
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const inside = engine as any;
        const changes: Array<[string, () => void]> = [
            ['state', () => (inside.state = 'syncing')],
            ['currentAction', () => (inside.currentAction = 'Uploading')],
            ['lastSyncAt', () => (inside.lastSyncAt = 1)],
            ['lastError', () => (inside.lastError = 'boom')],
            ['accountMismatch', () => (inside.accountMismatch = { message: 'another account' })],
            ['filesHold', () => (inside.filesHold = { root: '/x', names: ['a'] })],
            ['pendingUploads', () => inside.pendingUploads.add('a.txt')],
            ['pendingUploads', () => inside.pendingUploads.delete('a.txt')],
            ['syncingFolders', () => inside.syncingFolders.add('Games')],
            ['syncingFolders', () => inside.syncingFolders.clear()],
            ['activeTransfers', () => inside.activeTransfers.set('dl:a', { id: 'dl:a' })],
            ['activeTransfers', () => inside.activeTransfers.delete('dl:a')],
            ['settings', () => stateDb.updateSettings({ notificationsEnabled: false })],
        ];
        for (const [what, change] of changes) {
            const before = told();
            change();
            expect([what, told()]).toEqual([what, before + 1]);
        }
    });

    test('its status reads the same through the observed fields', () => {
        const { engine } = setup();
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const inside = engine as any;
        inside.pendingUploads.add('a.txt');
        inside.lastError = 'boom';
        const status = engine.getStatus();
        expect(status.pendingUploads).toBe(1);
        expect(status.lastError).toBe('boom');
        expect(status.state).toBe('syncing');
    });
});
