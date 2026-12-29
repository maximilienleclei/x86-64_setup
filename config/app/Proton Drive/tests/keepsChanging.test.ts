import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { roomyDisk } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// A big file an app rewrites faster than it uploads (a VM image, a database, a save file): each upload read what was
// being written, the SDK refused it as not what was hashed, and the next went the same way, for ever, the file never
// reaching Proton Drive. From the second upload on it is read from a copy taken at one moment, so that version lands;
// it is no failure; and it uploads less and less often while it keeps changing.
describe('a file that keeps changing as it uploads', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-changing-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: path.join(tempDir, 'sync'), notificationsEnabled: false });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    // vm.img synced; each upload of it from now on has the app write `writes` to it (one per upload, in turn) as the
    // SDK begins reading
    const synced = async (settle: Record<string, unknown> = { quietMs: 0 }) => {
        const d = makeMockDrive();
        const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
            moveToDesktopTrash: async () => false,
            settle,
            ...roomyDisk,
        });
        engines.push(engine);
        d.add('keep.txt', 'keep');
        d.add('vm.img', 'v0');
        engine.availability.setPin(d.root.uid, 'pinned', false);
        await engine.reconcileNow();
        const file = path.join(engine.localRoot(), 'vm.img');
        const writes: string[] = [];
        const uploader = (d.sdk as any).getFileRevisionUploader.bind(d.sdk);
        (d.sdk as any).getFileRevisionUploader = async (...args: unknown[]) => {
            const real = await uploader(...args);
            return {
                uploadFromStream: async (stream: ReadableStream<Uint8Array>, ...rest: unknown[]) => {
                    const next = writes.shift();
                    if (next !== undefined) {
                        await writeFile(file, next);
                    }
                    return real.uploadFromStream(stream, ...rest);
                },
            };
        };
        const cloud = () => d.nodes.get(d.uid('vm.img'))?.content;
        const times = () => (engine as any).changedAsUploaded.get('vm.img') ?? 0;
        return { ...d, engine, file, writes, cloud, times };
    };

    const noFailure = (engine: ProtonDriveSyncEngine) => {
        const status = engine.getStatus();
        expect(status.state).not.toBe('error');
        expect(status.lastError).toBeNull();
        expect(status.stats.errorItems).toBe(0);
        expect((engine as any).failingItems.size).toBe(0);
    };

    test('its second upload reads a copy, which lands; once it stops changing, its last version uploads', async () => {
        const d = await synced();
        await writeFile(d.file, 'v1');
        d.writes.push('v2', 'v3');

        // The first upload reads what the app writes meanwhile: refused, which is no failure
        await d.engine.reconcileNow();
        expect(d.cloud()).toBe('v0');
        expect(d.times()).toBe(1);
        noFailure(d.engine);
        expect(stateDb.getItemByPath('vm.img')?.syncStatus).toBe('synced');

        // A write the watcher reports doesn't make it forget
        await (d.engine as any).handleLocalFileChange('vm.img');
        // The next reads a copy taken before the app wrote v3: v2 lands, and the file changed since
        expect(d.cloud()).toBe('v2');
        expect(d.times()).toBe(2);
        noFailure(d.engine);
        expect(await readFile(d.file, 'utf8')).toBe('v3');

        // Quiet now: v3 uploads, from a copy again, and nothing is counted any more
        await d.engine.reconcileNow();
        expect(d.cloud()).toBe('v3');
        expect(d.times()).toBe(0);
        expect(stateDb.getItemByPath('vm.img')?.localSha1).toBe(new Bun.CryptoHasher('sha1').update('v3').digest('hex'));
        noFailure(d.engine);
        // No copy left anywhere
        expect((await readdir(d.engine.localRoot())).sort()).toEqual(['keep.txt', 'vm.img']);
        const copies = await readdir(path.join(tempDir, 'state.sqlite.upload-copies')).catch(() => []);
        expect(copies).toEqual([]);
    });

    test('it waits longer each time it changed as it uploaded, up to an hour', async () => {
        const d = await synced({});
        const waits = (times: number) => {
            (d.engine as any).changedAsUploaded.set('vm.img', times);
            return (d.engine as any).settleWaits('vm.img') as { quietMs: number; maxQuietMs: number; maxWaitMs: number };
        };
        const first = waits(1);
        expect(first.maxWaitMs).toBe(2 * 60_000); // Once: as any file, the next upload is a copy anyway
        expect(waits(2).maxWaitMs).toBe(4 * 60_000);
        expect(waits(3).maxWaitMs).toBe(8 * 60_000);
        expect(waits(3).quietMs).toBeGreaterThan(first.quietMs);
        expect(waits(20).maxWaitMs).toBe(60 * 60_000);
        expect(waits(20).quietMs).toBeLessThanOrEqual(5 * 60_000);
    });
});
