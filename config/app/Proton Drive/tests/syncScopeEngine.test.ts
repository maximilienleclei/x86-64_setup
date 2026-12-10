import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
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
        await rm(path.join(home, 'produce'), { recursive: true, force: true });
        await engine.reconcileNow();
        await engine.reconcileNow();
        expect(drive.calls.trashed).toEqual([]);
        expect(engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['produce'] } });

        // Mounted again: everything goes on, nothing uploaded again
        await write('produce/repo/README.md', 'readme');
        await engine.reconcileNow();
        expect(engine.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
        expect(drive.calls.trashed).toEqual([]);
        expect(drive.calls.uploads).toEqual([]);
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
});
