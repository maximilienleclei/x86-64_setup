import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { existsSync } from 'node:fs';
import { cp, mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { configureSyncScope } from '../src/sync/syncScope';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// A home folder as the sync folder: only the allowed top-level folders sync, and in the game library (frozen) only the
// games the cloud has, while each computer's own games stay on it
describe('the sync scope, in the engine', () => {
    let tempDir: string;
    let home: string;
    let stateDb: SyncStateDatabase;
    const saved = { ...process.env };
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-scope-'));
        home = path.join(tempDir, 'home');
        await mkdir(home);
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: home, notificationsEnabled: false });
        process.env.HOME = home;
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        process.env = { ...saved };
        configureSyncScope({ only: null, frozen: [], publishable: [] }, null);
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    const engineFor = (drive: ReturnType<typeof makeMockDrive>) => {
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
        engines.push(engine);
        engine.availability.setPin(drive.root.uid, 'pinned', false); // Everything kept here, as a plain folder
        return engine;
    };

    const write = async (relPath: string, content: string) => {
        await mkdir(path.dirname(path.join(home, relPath)), { recursive: true });
        await writeFile(path.join(home, relPath), content);
    };

    test('the home folder is refused without an allow list: nothing is looked at, nothing uploaded', async () => {
        const drive = makeMockDrive();
        await write('.ssh/id_ed25519', 'secret');
        const engine = engineFor(drive);
        await expect(engine.start()).rejects.toThrow('PROTONDRIVE_SYNC_ONLY');
        expect(drive.calls.uploads).toEqual([]);
    });

    test('one of the allowed folders missing (a mount that failed) is held, never trashed in the cloud', async () => {
        process.env.PROTONDRIVE_SYNC_ONLY = 'consume,produce';
        const drive = makeMockDrive();
        drive.add('consume/a.txt', 'a');
        drive.add('produce/repo/README.md', 'readme');
        const engine = engineFor(drive);
        await engine.start();
        await engine.reconcileNow();
        expect(await readFile(path.join(home, 'produce/repo/README.md'), 'utf8')).toBe('readme');

        // ~/produce is a mount of its own: if it isn't there, its files aren't deleted, they are elsewhere
        await rename(path.join(home, 'produce'), path.join(tempDir, 'produce mounted'));
        await engine.reconcileNow();
        await engine.reconcileNow();
        expect(drive.calls.trashed).toEqual([]);
        expect(engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['produce'] } });

        // Mounted again (the same folder): everything goes on, nothing uploaded again
        await rename(path.join(tempDir, 'produce mounted'), path.join(home, 'produce'));
        await engine.reconcileNow();
        expect(engine.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.calls.uploads).toEqual([]);
    });

    // ~/consume and ~/produce synced, then ~/produce replaced by another folder: the bare mount point of a mount that
    // failed, with a file of the same name as one recorded left in it (so it isn't empty)
    const syncedThenReplaced = async () => {
        process.env.PROTONDRIVE_SYNC_ONLY = 'consume,produce';
        const drive = makeMockDrive();
        drive.add('consume/a.txt', 'a');
        drive.add('produce/repo/README.md', 'readme');
        drive.add('produce/notes.txt', 'notes');
        const engine = engineFor(drive);
        await engine.start();
        await engine.reconcileNow();
        expect(await readFile(path.join(home, 'produce/repo/README.md'), 'utf8')).toBe('readme');
        const away = path.join(tempDir, 'produce mounted');
        await rename(path.join(home, 'produce'), away);
        await mkdir(path.join(home, 'produce'));
        await write('produce/notes.txt', 'left at the mount point');
        return { drive, engine, away };
    };
    const mountedAgain = async (away: string) => {
        await rm(path.join(home, 'produce'), { recursive: true, force: true });
        await rename(away, path.join(home, 'produce'));
    };

    test('an allowed folder replaced by another (a mount that failed) is held: nothing trashed, uploaded or made in it', async () => {
        const { drive, engine, away } = await syncedThenReplaced();
        await engine.reconcileNow();
        await engine.reconcileNow();
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.calls.uploads).toEqual([]);
        expect(existsSync(path.join(home, 'produce/repo'))).toBe(false);
        expect(engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['produce'] } });
        expect(engine.getStatus().lastError).toContain('another folder is in its place');

        // The right one mounted again: everything goes on as before
        await mountedAgain(away);
        await engine.reconcileNow();
        expect(engine.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.calls.uploads).toEqual([]);
    });

    test('an allowed folder emptied (nothing recorded in it is there) is held as missing too', async () => {
        const { drive, engine } = await syncedThenReplaced();
        await rm(path.join(home, 'produce/notes.txt'));
        await engine.reconcileNow();
        expect(drive.calls.trashed).toEqual([]);
        expect(engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['produce'] } });
    });

    test('replaced while the daemon was stopped, an allowed folder is held at the next start', async () => {
        const { drive, engine, away } = await syncedThenReplaced();
        await engine.stop();
        const next = engineFor(drive);
        await next.start();
        await next.reconcileNow();
        expect(drive.calls.trashed).toEqual([]);
        expect(next.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['produce'] } });
        await mountedAgain(away);
        await next.reconcileNow();
        expect(next.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
        expect(drive.calls.trashed).toEqual([]);
    });

    test('a replacement holding everything as it was recorded (a restore by copy) is the folder: a delete then goes on', async () => {
        const { drive, engine, away } = await syncedThenReplaced();
        await rm(path.join(home, 'produce'), { recursive: true });
        await cp(away, path.join(home, 'produce'), { recursive: true, preserveTimestamps: true });
        await engine.reconcileNow();
        expect(engine.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.calls.uploads).toEqual([]);

        await rm(path.join(home, 'produce/notes.txt'));
        await engine.reconcileNow();
        expect(drive.calls.trashed).toEqual([['vol~produce/notes.txt']]);
    });

    test('a folder replaced on purpose: confirming what is missing as deleted takes the new one for good', async () => {
        const { drive, engine } = await syncedThenReplaced();
        await engine.reconcileNow();
        await engine.confirmFilesMissingDeleted(engine.getStatus().filesMissing!);
        await engine.holdForMove(); // waits for the pass the confirmation started
        engine.releaseHold();
        expect(drive.calls.trashed.flat()).toEqual(['vol~produce/repo']);
        expect(drive.nodes.has('vol~consume/a.txt')).toBe(true);
        await engine.reconcileNow();
        expect(engine.getStatus()).toMatchObject({ filesMissing: null });
        expect(drive.calls.trashed).toHaveLength(1);
    });

    test('a folder replaced on purpose: keeping what is missing online-only trashes nothing, and holds no more', async () => {
        const { drive, engine } = await syncedThenReplaced();
        await engine.reconcileNow();
        await engine.keepFilesMissingOnlineOnly(engine.getStatus().filesMissing!);
        await engine.holdForMove();
        engine.releaseHold();
        await engine.reconcileNow();
        expect(engine.getStatus()).toMatchObject({ filesMissing: null });
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.nodes.has('vol~produce/repo/README.md')).toBe(true);
    });

    test('an allowed folder going away while a pass is in it trashes nothing, and is not made again', async () => {
        process.env.PROTONDRIVE_SYNC_ONLY = 'consume,produce';
        const drive = makeMockDrive();
        drive.add('consume/a.txt', 'a');
        drive.add('produce/repo/README.md', 'readme');
        drive.add('produce/notes.txt', 'notes');
        const engine = engineFor(drive);
        await engine.start();
        await engine.reconcileNow();
        drive.add('produce/repo/new.txt', 'new in the cloud'); // would be downloaded into the folder made again
        const sdk = drive.sdk as unknown as { iterateFolderChildren: (parent: { uid: string } | string) => AsyncGenerator };
        const listing = sdk.iterateFolderChildren;
        let gone = false;
        sdk.iterateFolderChildren = async function* (parent) {
            const uid = typeof parent === 'string' ? parent : parent.uid;
            if (!gone && uid === 'vol~produce/repo') {
                gone = true; // ~/produce was there as the pass began, and went as it walked it
                await rename(path.join(home, 'produce'), path.join(tempDir, 'away'));
            }
            yield* listing(parent);
        };
        await engine.reconcileNow();
        expect(gone).toBe(true);
        await engine.reconcileNow();
        expect(drive.calls.trashed).toEqual([]);
        expect(existsSync(path.join(home, 'produce'))).toBe(false);
        expect(engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['produce'] } });
    });

    test('an allowed folder replaced while a delete in it is being taken to the cloud trashes nothing', async () => {
        const { drive, engine, away } = await syncedThenReplaced();
        await mountedAgain(away);
        await engine.reconcileNow();
        await rm(path.join(home, 'produce/notes.txt')); // A real delete, but the folder goes before it is sent
        const sdk = drive.sdk as unknown as { getNode: (uid: string) => Promise<unknown> };
        const getNode = sdk.getNode;
        sdk.getNode = async (uid) => {
            if (uid === 'vol~produce/notes.txt') {
                sdk.getNode = getNode;
                await rename(path.join(home, 'produce'), path.join(tempDir, 'away again'));
                await mkdir(path.join(home, 'produce'));
            }
            return getNode(uid);
        };
        await (engine as any).handleLocalFileChange('produce/notes.txt');
        expect(drive.calls.trashed).toEqual([]);
        expect(stateDb.getItemByPath('produce/notes.txt')).not.toBeNull();
    });

    test('only the allowed folders sync; a game made here stays here, a game in the cloud syncs both ways', async () => {
        process.env.PROTONDRIVE_SYNC_ONLY = 'consume,produce';
        process.env.PROTONDRIVE_FROZEN = 'consume/content,consume/content/*';
        const drive = makeMockDrive();
        drive.add('consume/content/Windows/Half-Life/hl.exe', 'from the cloud');
        drive.add('exist/elsewhere.txt', 'not wanted here');
        await write('.ssh/id_ed25519', 'secret');
        await write('app/Steam/huge.bin', 'big');
        await write('consume/notes.txt', 'mine');
        await write('produce/repo/README.md', 'readme');
        await write('consume/content/Windows/Overcooked/oc.exe', 'installed here');
        await write('consume/content/New Platform/Game/g.rom', 'a new platform, here only');
        const engine = engineFor(drive);
        await engine.start();
        await engine.reconcileNow();

        expect([...drive.calls.uploads].sort()).toEqual(['consume/notes.txt', 'produce/repo/README.md']);
        expect(await readFile(path.join(home, 'consume/content/Windows/Half-Life/hl.exe'), 'utf8')).toBe('from the cloud');
        expect(existsSync(path.join(home, 'exist'))).toBe(false); // Not in the allow list: not downloaded either
        // What is outside stays as it is
        expect(await readFile(path.join(home, 'consume/content/Windows/Overcooked/oc.exe'), 'utf8')).toBe('installed here');
        expect(await readFile(path.join(home, '.ssh/id_ed25519'), 'utf8')).toBe('secret');

        // A file added inside a game the cloud has syncs as ever; one in the game made here doesn't
        await write('consume/content/Windows/Half-Life/save.dat', 'progress');
        await write('consume/content/Windows/Overcooked/save.dat', 'progress');
        await engine.reconcileNow();
        expect(drive.calls.uploads).toContain('consume/content/Windows/Half-Life/save.dat');
        expect(drive.calls.uploads.filter((p) => p.includes('Overcooked') || p.includes('New Platform'))).toEqual([]);
        expect(drive.calls.trashed).toEqual([]);
    });

    // A library kept on a hard drive, mounted inside a synced folder: the bare mount point left when the disk is missing
    // isn't the library
    test('a disk folder with nothing mounted (PROTONDRIVE_MOUNTED) is left out until the disk is back; the rest syncs on', async () => {
        process.env.PROTONDRIVE_SYNC_ONLY = 'consume';
        process.env.PROTONDRIVE_MOUNTED = 'consume/listen/content';
        const music = path.join(home, 'consume/listen/content');
        const mounted = new Set([music]);
        const drive = makeMockDrive();
        drive.add('consume/listen/content/Artist/Album/01 - a.flac', 'a');
        drive.add('consume/notes.txt', 'notes');
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
            ...uploadAtOnce,
            mountPoints: () => mounted,
        });
        engines.push(engine);
        engine.availability.setPin(drive.root.uid, 'pinned', false);
        await engine.start();
        await engine.reconcileNow();
        expect(await readFile(path.join(music, 'Artist/Album/01 - a.flac'), 'utf8')).toBe('a');

        // The disk gone: its mount point is left, with a stray file in it; the cloud gets a new album meanwhile
        const away = path.join(tempDir, 'disk');
        await rename(music, away);
        await mkdir(music);
        await write('consume/listen/content/stray.flac', 'not the library');
        mounted.clear();
        drive.add('consume/listen/content/Artist/Second/01 - b.flac', 'b');
        await write('consume/elsewhere.txt', 'made meanwhile');
        await engine.reconcileNow();
        await engine.reconcileNow();
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.calls.uploads).toEqual(['consume/elsewhere.txt']); // The rest syncs on; nothing of the mount point
        expect(existsSync(path.join(music, 'Artist'))).toBe(false); // Nothing downloaded into the mount point
        expect(engine.getStatus().filesMissing).toBeNull();

        // Mounted again: the new album comes, nothing goes, nothing is uploaded again
        await rm(music, { recursive: true, force: true });
        await rename(away, music);
        mounted.add(music);
        await engine.reconcileNow();
        await engine.reconcileNow();
        expect(await readFile(path.join(music, 'Artist/Second/01 - b.flac'), 'utf8')).toBe('b');
        expect(await readFile(path.join(music, 'Artist/Album/01 - a.flac'), 'utf8')).toBe('a');
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.calls.uploads).toEqual(['consume/elsewhere.txt']);
    });

    test('started with nothing mounted at a disk folder, the engine trashes nothing of it and uploads nothing from it', async () => {
        process.env.PROTONDRIVE_SYNC_ONLY = 'consume';
        process.env.PROTONDRIVE_MOUNTED = 'consume/listen/content';
        const drive = makeMockDrive();
        drive.add('consume/listen/content/Artist/Album/01 - a.flac', 'a');
        const first = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
            ...uploadAtOnce,
            mountPoints: () => new Set([path.join(home, 'consume/listen/content')]),
        });
        engines.push(first);
        first.availability.setPin(drive.root.uid, 'pinned', false);
        await first.start();
        await first.reconcileNow();
        await first.stop();

        // At the next boot the disk didn't mount: an empty mount point, with a file left in it
        await rm(path.join(home, 'consume/listen/content'), { recursive: true, force: true });
        await write('consume/listen/content/left.txt', 'at the mount point');
        const second = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
            ...uploadAtOnce,
            mountPoints: () => new Set<string>(),
        });
        engines.push(second);
        await second.start();
        await second.reconcileNow();
        await second.reconcileNow();
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.calls.uploads).toEqual([]);
    });
});
