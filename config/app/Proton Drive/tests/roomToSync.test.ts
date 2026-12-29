import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdtemp, readdir, readFile, rm, unlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { LOCAL_RESERVE_BYTES, ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { makeMockDrive } from './helpers/mockDrive';

// The sync's own downloads (files kept on this computer, newer versions of files that are here) leave
// LOCAL_RESERVE_BYTES free on the sync folder's disk: a big file added on another computer never fills a small disk.
// One that doesn't fit waits, which is no failure, and is tried again once room may have come.
describe('downloads leave room on the disk', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-room-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: path.join(tempDir, 'sync'), notificationsEnabled: false });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    // Everything in My files kept here; `free` is what the disk has, as the engine reads it. The looks the engine
    // schedules (once room may have come) wait for the test to run them
    const setup = (free: { bytes: number }) => {
        const d = makeMockDrive();
        const scheduled: Array<() => Promise<void>> = [];
        const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
            moveToDesktopTrash: async () => false,
            diskFree: async () => free.bytes,
            settle: {
                quietMs: 0,
                schedule: (run) => {
                    scheduled.push(run);
                    return () => {};
                },
            },
        });
        engines.push(engine);
        engine.availability.setPin(d.root.uid, 'pinned', false);
        const local = (rel: string) => path.join(engine.localRoot(), rel);
        // The look at whether a reported path is gone runs beside the report's handling
        const runScheduled = async () => {
            await Bun.sleep(20);
            for (const run of scheduled.splice(0)) await run();
        };
        return { ...d, engine, local, scheduled, runScheduled };
    };

    const noFailure = (engine: ProtonDriveSyncEngine) => {
        const status = engine.getStatus();
        expect(status.state).not.toBe('error');
        expect(status.lastError).toBeNull();
        expect(status.stats.errorItems).toBe(0);
    };

    test('a new file that would leave less than the reserve waits, and comes once a delete here makes room', async () => {
        const free = { bytes: LOCAL_RESERVE_BYTES + 3 };
        const d = setup(free);
        d.add('keep.txt', '');
        d.add('small.txt', 'ab');
        d.add('big.bin', 'abcd');
        await d.engine.reconcileNow();
        expect(await readFile(d.local('small.txt'), 'utf8')).toBe('ab');
        expect(d.calls.downloads.sort()).toEqual(['keep.txt', 'small.txt']);
        expect((await readdir(d.engine.localRoot())).sort()).toEqual(['keep.txt', 'small.txt']); // Nothing begun of it
        expect(stateDb.getItemByPath('big.bin')).toBeNull();
        noFailure(d.engine);
        expect(d.engine.getStatus().waitingForRoom).toEqual({ items: 1, bytes: 4 });

        // A pass again, with no more room: still waiting, still no failure
        await d.engine.reconcileNow();
        expect(d.calls.downloads.sort()).toEqual(['keep.txt', 'small.txt']);
        noFailure(d.engine);
        expect(d.engine.getStatus().waitingForRoom).toEqual({ items: 1, bytes: 4 });

        // A delete here with no room yet: nothing downloads
        await writeFile(d.local('scratch.txt'), 'x');
        await unlink(d.local('scratch.txt'));
        await (d.engine as any).handleLocalFileChange('scratch.txt');
        await d.runScheduled();
        expect(d.calls.downloads.sort()).toEqual(['keep.txt', 'small.txt']);

        // The user deletes something: room has come, and the file downloads without waiting for a pass
        free.bytes = LOCAL_RESERVE_BYTES * 2;
        await unlink(d.local('small.txt'));
        await (d.engine as any).handleLocalFileChange('small.txt');
        await d.runScheduled();
        expect(await readFile(d.local('big.bin'), 'utf8')).toBe('abcd');
        expect(stateDb.getItemByPath('big.bin')?.syncStatus).toBe('synced');
        expect(d.engine.getStatus().waitingForRoom).toBeNull();
    });

    test('a newer version from Proton Drive waits, leaving the file here and its record as they are', async () => {
        const free = { bytes: LOCAL_RESERVE_BYTES * 2 };
        const d = setup(free);
        const node = d.add('doc.txt', 'v1');
        await d.engine.reconcileNow();
        const before = stateDb.getItemByPath('doc.txt');
        expect(before?.syncStatus).toBe('synced');

        free.bytes = LOCAL_RESERVE_BYTES + 5;
        const { makeMockNode } = await import('./helpers/mockNodes');
        d.nodes.set(node.uid, makeMockNode({ uid: node.uid, parentUid: node.parentUid, nameStr: 'doc.txt', type: node.type, content: 'version 2' }));
        await d.engine.reconcileNow();
        expect(await readFile(d.local('doc.txt'), 'utf8')).toBe('v1');
        expect(stateDb.getItemByPath('doc.txt')).toEqual(before);
        noFailure(d.engine);
        expect(d.engine.getStatus().waitingForRoom).toEqual({ items: 1, bytes: 9 });

        free.bytes = LOCAL_RESERVE_BYTES * 2;
        await d.engine.reconcileNow();
        expect(await readFile(d.local('doc.txt'), 'utf8')).toBe('version 2');
        expect(d.engine.getStatus().waitingForRoom).toBeNull();
    });

    test('downloads under way count together: what fits only alone waits', async () => {
        const free = { bytes: LOCAL_RESERVE_BYTES + 6 };
        const d = setup(free);
        d.add('one.bin', 'aaaa');
        d.add('two.bin', 'bbbb');
        // Both reach the disk check before either is done
        const getDownloader = (d.sdk as any).getFileRevisionDownloader;
        (d.sdk as any).getFileRevisionDownloader = async (...args: unknown[]) => {
            await Bun.sleep(20);
            return getDownloader(...args);
        };
        await d.engine.reconcileNow();
        const here = (await readdir(d.engine.localRoot())).sort();
        expect(here.length).toBe(1);
        expect(d.engine.getStatus().waitingForRoom).toEqual({ items: 1, bytes: 4 });
        noFailure(d.engine);
    });

    test('a download the disk fills up under stops, leaves nothing, and waits', async () => {
        const free = { bytes: LOCAL_RESERVE_BYTES * 2 };
        const d = setup(free);
        d.add('huge.bin', 'abcd');
        (d.sdk as any).getFileRevisionDownloader = async (_uid: string, signal?: AbortSignal) => ({
            downloadToStream: (writable: WritableStream, onProgress?: (b: number) => void) => {
                const writer = writable.getWriter();
                const promise = (async () => {
                    await writer.write(Buffer.from('ab'));
                    free.bytes = LOCAL_RESERVE_BYTES - 1; // Something else took the room meanwhile
                    onProgress?.(64_000_000);
                    await new Promise<void>((resolve, reject) => {
                        if (signal?.aborted) reject(signal.reason);
                        signal?.addEventListener('abort', () => reject(signal.reason));
                        setTimeout(resolve, 2000);
                    });
                    await writer.write(Buffer.from('cd'));
                })();
                return { completion: () => promise };
            },
        });
        const started = Date.now();
        await d.engine.reconcileNow();
        expect(Date.now() - started).toBeLessThan(1500); // Stopped, not left to finish
        expect(await readdir(d.engine.localRoot())).toEqual([]); // Its partial file is gone
        expect(stateDb.getItemByPath('huge.bin')).toBeNull();
        noFailure(d.engine);
        expect(d.engine.getStatus().waitingForRoom).toEqual({ items: 1, bytes: 4 });
    });

    test('a clean stop hands what waits for room to the next start', async () => {
        const free = { bytes: LOCAL_RESERVE_BYTES };
        const d = setup(free);
        d.add('big.bin', 'abcd');
        await d.engine.reconcileNow();
        expect(d.engine.getStatus().waitingForRoom).toEqual({ items: 1, bytes: 4 });
        await d.engine.stop();
        expect(d.engine.recordCleanStop()).toBe(true);
        expect(JSON.parse(stateDb.getMeta('quickAfterStop')!)).toEqual([[d.uid('big.bin'), d.root.uid]]);
    });
});
