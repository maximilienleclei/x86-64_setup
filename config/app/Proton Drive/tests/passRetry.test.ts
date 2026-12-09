import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { makeMockDrive } from './helpers/mockDrive';

// A pass that Proton Drive didn't answer (a start just as a VPN takes over the network, say) is tried again within a
// minute, then less and less often, up to the pass on the timer: not only at that pass, up to half an hour later. Event
// subscriptions that failed to start are started again once a pass gets through.
describe('a sync pass that failed whole is tried again soon', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-pass-retry-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: path.join(tempDir, 'sync'), notificationsEnabled: false, reconcileIntervalSec: 1800 });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    // Proton Drive doesn't answer the start's look for the root, nor the first `failures` passes' (none with 0); retries
    // are scheduled, not run: `retry()` runs the one scheduled
    const starting = async (failures: number, subscriptionFailures = 0) => {
        const d = makeMockDrive();
        d.add('Docs/a.txt', 'a');
        let rootFailures = failures > 0 ? failures + 1 : 0;
        const getRoot = (d.sdk as any).getMyFilesRootFolder;
        (d.sdk as any).getMyFilesRootFolder = async () => {
            if (rootFailures > 0) {
                rootFailures -= 1;
                throw new Error('Request timed out: GET https://drive-api.proton.me/core/v4/users');
            }
            return getRoot();
        };
        let subscriptionsLeftToFail = subscriptionFailures;
        const subscriptionStarts = { count: 0 };
        (d.eventsManager as any).startSubscriptions = async () => {
            subscriptionStarts.count += 1;
            if (subscriptionsLeftToFail > 0) {
                subscriptionsLeftToFail -= 1;
                throw new Error('Request timed out: GET https://drive-api.proton.me/core/v4/users');
            }
        };
        const scheduled: Array<{ run: () => void; delayMs: number; cancelled: boolean }> = [];
        const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
            moveToDesktopTrash: async () => false,
            settle: { quietMs: 0 },
            passRetry: {
                schedule: (run: () => void, delayMs: number) => {
                    const entry = { run, delayMs, cancelled: false };
                    scheduled.push(entry);
                    return () => {
                        entry.cancelled = true;
                    };
                },
            },
        });
        engines.push(engine);
        engine.availability.setPin(d.root.uid, 'pinned', false);
        await engine.start();
        await Bun.sleep(10); // The subscriptions' failure is caught on its own
        const waiting = () => scheduled.filter((s) => !s.cancelled);
        const retry = async () => {
            const due = waiting();
            expect(due.length).toBe(1);
            due[0]!.cancelled = true;
            due[0]!.run();
            await Bun.sleep(10);
            while (engine.getStatus().state === 'syncing') await Bun.sleep(5);
        };
        return { ...d, engine, scheduled, waiting, retry, subscriptionStarts };
    };

    test('within a minute, then twice as long each time, up to the pass on the timer', async () => {
        const d = await starting(8);
        expect(d.engine.getStatus().state).toBe('error');
        const delays: number[] = [];
        for (let i = 0; i < 7; i++) {
            delays.push(d.waiting()[0]!.delayMs);
            await d.retry();
        }
        expect(delays).toEqual([60_000, 120_000, 240_000, 480_000, 960_000, 1_800_000, 1_800_000]);
    });

    test('the retry syncs, and once a pass gets through none is waiting, the next failure starting again at a minute', async () => {
        const d = await starting(1);
        expect(d.waiting().map((s) => s.delayMs)).toEqual([60_000]);
        await writeFile(path.join(d.engine.localRoot(), 'new.txt'), 'new');
        await d.retry();
        expect(d.engine.getStatus().state).toBe('idle');
        expect(stateDb.getItemByPath('new.txt')?.syncStatus).toBe('synced');
        expect(stateDb.getItemByPath('Docs/a.txt')?.syncStatus).toBe('synced');
        expect(d.waiting()).toEqual([]);

        (d.sdk as any).getMyFilesRootFolder = async () => {
            throw new Error('Request timed out');
        };
        (d.engine as any).rootNode = null;
        await d.engine.reconcileNow();
        expect(d.waiting().map((s) => s.delayMs)).toEqual([60_000]);
    });

    test('a stop cancels the retry waiting', async () => {
        const d = await starting(1);
        expect(d.waiting().length).toBe(1);
        await d.engine.stop();
        expect(d.waiting()).toEqual([]);
    });

    test('a pass with only some items failing waits for the timer as ever (each item has its own wait)', async () => {
        const d = await starting(0);
        expect(d.waiting()).toEqual([]);
        // Refused, this file only: not Proton Drive not answering (that ends the whole pass)
        const getFileUploader = (d.sdk as any).getFileUploader;
        (d.sdk as any).getFileUploader = async (parent: unknown, name: string, ...rest: unknown[]) => {
            if (name === 'new.txt') throw new Error('refused');
            return getFileUploader(parent, name, ...rest);
        };
        await writeFile(path.join(d.engine.localRoot(), 'Docs/new.txt'), 'new');
        await d.engine.reconcileNow();
        expect(d.engine.getStatus().state).toBe('error');
        expect(d.waiting()).toEqual([]);
    });

    test('an engine never started (the CLI\'s) schedules nothing', async () => {
        const d = makeMockDrive();
        (d.sdk as any).getMyFilesRootFolder = async () => {
            throw new Error('Request timed out');
        };
        const scheduled: number[] = [];
        const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
            moveToDesktopTrash: async () => false,
            passRetry: {
                schedule: (_run: () => void, delayMs: number) => {
                    scheduled.push(delayMs);
                    return () => {};
                },
            },
        });
        engines.push(engine);
        await engine.reconcileNow();
        expect(engine.getStatus().state).toBe('error');
        expect(scheduled).toEqual([]);
    });

    test('event subscriptions that failed at start are started again by the pass that gets through, and only then', async () => {
        const d = await starting(1, 1);
        expect(d.subscriptionStarts.count).toBe(1);
        await d.retry(); // Gets through
        expect(d.subscriptionStarts.count).toBe(2);
        await d.engine.reconcileNow();
        expect(d.subscriptionStarts.count).toBe(2); // Running now: not started again
    });

    test('subscriptions that started are never started again by a pass', async () => {
        const d = await starting(0);
        await d.engine.reconcileNow();
        await d.engine.reconcileNow();
        expect(d.subscriptionStarts.count).toBe(1);
    });
});
