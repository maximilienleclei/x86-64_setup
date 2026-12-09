import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { makeMockDrive } from './helpers/mockDrive';

// A folder of many small new files here (a game copied in, say): each upload costs round trips before its first byte,
// so one at a time leaves the connection idle. A pass uploads them several at once, as it downloads new files.
describe('new local files upload several at once in a folder', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-new-uploads-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: path.join(tempDir, 'sync'), notificationsEnabled: false });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    // Game is synced, with one file; `concurrency` null: the engine's own limit
    const synced = async (concurrency: number | null = 3) => {
        const d = makeMockDrive();
        d.add('Game/keep.txt', 'keep');
        const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
            moveToDesktopTrash: async () => false,
            settle: { quietMs: 0 },
            ...(concurrency === null ? {} : { newUploadConcurrency: concurrency }),
        });
        engines.push(engine);
        engine.availability.setPin(d.root.uid, 'pinned', false);
        await engine.reconcileNow();
        const local = (rel: string) => path.join(engine.localRoot(), rel);
        expect(await readFile(local('Game/keep.txt'), 'utf8')).toBe('keep');
        // Every upload, from its uploader asked for to its completion, takes a turn of the event loop; the most at once
        // is counted
        const seen = { inFlight: 0, most: 0 };
        const getFileUploader = (d.sdk as any).getFileUploader;
        (d.sdk as any).getFileUploader = async (...args: unknown[]) => {
            seen.inFlight += 1;
            seen.most = Math.max(seen.most, seen.inFlight);
            let done = false;
            const finish = () => {
                if (!done) {
                    done = true;
                    seen.inFlight -= 1;
                }
            };
            try {
                await Bun.sleep(5);
                const uploader = await getFileUploader(...args);
                return {
                    uploadFromStream: async (...streamArgs: unknown[]) => {
                        const controller = await uploader.uploadFromStream(...streamArgs);
                        return {
                            completion: async () => {
                                try {
                                    return await controller.completion();
                                } finally {
                                    finish();
                                }
                            },
                        };
                    },
                };
            } catch (error) {
                finish();
                throw error;
            }
        };
        return { ...d, engine, local, seen };
    };

    const newFiles = Object.fromEntries(Array.from({ length: 10 }, (_, i) => [`Game/f${i}.dat`, `content ${i}`]));
    const writeAll = async (d: { local: (rel: string) => string }, files: Record<string, string>) => {
        for (const [rel, content] of Object.entries(files)) await writeFile(d.local(rel), content);
    };
    const expectUploaded = (d: { nodes: Map<string, unknown>; uid: (rel: string) => string }, files: Record<string, string>) => {
        for (const rel of Object.keys(files)) {
            const record = stateDb.getItemByPath(rel);
            expect(record?.syncStatus).toBe('synced');
            expect(d.nodes.has(record!.nodeUid)).toBe(true);
        }
    };

    test('at most the limit at once, and every one of them in Proton Drive, recorded', async () => {
        const d = await synced();
        await writeAll(d, newFiles);
        await d.engine.reconcileNow();
        expect(d.seen.most).toBe(3);
        expect(d.seen.inFlight).toBe(0);
        expect(d.calls.uploads.filter((p) => p.startsWith('Game/f')).sort()).toEqual(Object.keys(newFiles).sort());
        expectUploaded(d, newFiles);
    });

    test('5 at once by default, the SDK\'s own limit', async () => {
        const many = Object.fromEntries(Array.from({ length: 20 }, (_, i) => [`Game/f${String(i).padStart(2, '0')}.dat`, `c ${i}`]));
        const d = await synced(null);
        await writeAll(d, many);
        await d.engine.reconcileNow();
        expect(d.seen.most).toBe(5);
        expectUploaded(d, many);
    });

    test('one that fails stops none of the others, and leaves no record of itself', async () => {
        const d = await synced();
        await writeAll(d, newFiles);
        const counting = (d.sdk as any).getFileUploader;
        (d.sdk as any).getFileUploader = async (parent: unknown, name: string, ...rest: unknown[]) => {
            if (name === 'f4.dat') throw new Error('refused');
            return counting(parent, name, ...rest);
        };
        await d.engine.reconcileNow();
        expect(stateDb.getItemByPath('Game/f4.dat')).toBeFalsy();
        expect(await readFile(d.local('Game/f4.dat'), 'utf8')).toBe('content 4');
        const { 'Game/f4.dat': _, ...rest } = newFiles;
        expectUploaded(d, rest);
    });

    test('a file renamed here is followed as a rename, never uploaded again', async () => {
        const d = await synced();
        await rename(d.local('Game/keep.txt'), d.local('Game/kept.txt'));
        await writeAll(d, newFiles);
        await d.engine.reconcileNow();
        expect(d.calls.uploads.filter((p) => p.includes('kept') || p.includes('keep'))).toEqual([]);
        expect(stateDb.getItemByPath('Game/kept.txt')?.nodeUid).toBe(d.uid('Game/keep.txt'));
        expect(stateDb.getItemByPath('Game/keep.txt')).toBeFalsy();
        expect(d.calls.trashed).toEqual([]);
        expectUploaded(d, newFiles);
    });

    test('paused in the middle: nothing is still uploading once the pass is over', async () => {
        const d = await synced();
        await writeAll(d, newFiles);
        let release!: () => void;
        const gate = new Promise<void>((resolve) => (release = resolve));
        const counting = (d.sdk as any).getFileUploader;
        (d.sdk as any).getFileUploader = async (...args: unknown[]) => {
            await gate;
            return counting(...args);
        };
        const pass = d.engine.reconcileNow();
        await Bun.sleep(30);
        stateDb.updateSettings({ paused: true, pausedUntil: null });
        release();
        await pass;
        expect(d.seen.inFlight).toBe(0);
        stateDb.updateSettings({ paused: false, pausedUntil: null });
        await d.engine.reconcileNow();
        expectUploaded(d, newFiles);
    });
});
