import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { type DriveEvent, DriveEventType } from '@protontech/drive-sdk';
import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// A folder that synced, then ignored (another app syncs it now, say): its local files are that app's, never the
// client's. Its cloud copy going (deleted on the web, say) mustn't take them with it.
describe('records under a path that became ignored', () => {
    let tempDir: string;
    let syncDir: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];
    const trashedHere: string[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-ignored-records-'));
        syncDir = path.join(tempDir, 'sync');
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir, notificationsEnabled: false });
        trashedHere.length = 0;
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    const synced = async () => {
        const drive = makeMockDrive();
        drive.add('Research/a.txt', 'a');
        drive.add('Research/deep/b.txt', 'b');
        drive.add('Docs/d.txt', 'd');
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
            ...uploadAtOnce,
            moveToDesktopTrash: async (fullPath: string) => {
                trashedHere.push(fullPath);
                return true;
            },
        });
        engines.push(engine);
        engine.availability.setPin(drive.root.uid, 'pinned', false);
        await engine.reconcileNow(); // The first sync
        await engine.start(); // Then running, as the daemon's: Proton Drive's events come in
        expect(await readFile(path.join(syncDir, 'Research/deep/b.txt'), 'utf8')).toBe('b');
        expect(stateDb.getItemsUnder('Research').length).toBeGreaterThan(0);
        return { drive, engine };
    };

    // Proton Drive deletes the folder: gone from the mock's tree, and the event sent
    const deleteInCloud = async (drive: ReturnType<typeof makeMockDrive>, relPath: string) => {
        const folder = drive.uid(relPath);
        for (const uid of [...drive.nodes.keys()]) {
            if (uid === folder || uid.startsWith(`${folder}/`)) drive.nodes.delete(uid); // The mock's uids are paths
        }
        await drive.fire({
            type: DriveEventType.NodeDeleted,
            nodeUid: folder,
            parentNodeUid: drive.root.uid,
            treeEventScopeId: 'scope-main',
            eventId: `evt-${Date.now()}`,
        } as DriveEvent);
    };

    const expectUntouched = async () => {
        expect(await readFile(path.join(syncDir, 'Research/a.txt'), 'utf8')).toBe('a');
        expect(await readFile(path.join(syncDir, 'Research/deep/b.txt'), 'utf8')).toBe('b');
        expect(trashedHere).toEqual([]);
    };

    test('a pass drops them (records only), and a delete in the cloud then leaves the files alone', async () => {
        const { drive, engine } = await synced();
        stateDb.updateSettings({ ignorePatterns: ['Research', 'Research/**'] });
        await engine.reconcileNow();
        expect(stateDb.getItemsUnder('Research')).toEqual([]);
        expect(stateDb.getItemsUnder('Docs').length).toBeGreaterThan(0); // The rest keeps its records
        await expectUntouched();

        await deleteInCloud(drive, 'Research');
        await engine.reconcileNow();
        await expectUntouched();
        expect(drive.calls.trashed).toEqual([]);
    });

    test('a delete in the cloud before any pass saw the new list leaves the files alone too', async () => {
        const { drive, engine } = await synced();
        stateDb.updateSettings({ ignorePatterns: ['Research', 'Research/**'] });
        await deleteInCloud(drive, 'Research');
        await expectUntouched();
        expect(stateDb.getItemsUnder('Research')).toEqual([]);
        await engine.reconcileNow();
        await expectUntouched();
        expect(drive.calls.trashed).toEqual([]);
    });

    test('a path not ignored still goes with its cloud copy', async () => {
        const { drive, engine } = await synced();
        await deleteInCloud(drive, 'Research');
        await engine.reconcileNow();
        await expect(readFile(path.join(syncDir, 'Research/a.txt'), 'utf8')).rejects.toThrow();
    });
});
