import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { matchesIgnorePatterns } from '../src/sync/localWatcher';
import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { configureSyncScope } from '../src/sync/syncScope';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// `proton_drive publish <path>`: the one way an entry made here in a publishable frozen folder (a game copied onto this
// computer) goes to Proton Drive, with all it holds. Without it, such an entry stays here; an entry of a frozen folder
// that isn't publishable (a platform folder of its own) always does.
describe('publishing an entry of a frozen folder', () => {
    let tempDir: string;
    let home: string;
    let stateDb: SyncStateDatabase;
    const saved = { ...process.env };
    const engines: ProtonDriveSyncEngine[] = [];
    const WINDOWS = 'consume/content/Windows';

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-publish-'));
        home = path.join(tempDir, 'home');
        await mkdir(home);
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: home, notificationsEnabled: false });
        process.env.HOME = home;
        process.env.PROTONDRIVE_SYNC_ONLY = 'consume';
        process.env.PROTONDRIVE_FROZEN = 'consume/content,consume/content/*';
        process.env.PROTONDRIVE_PUBLISHABLE = 'consume/content/*'; // Games, not platform folders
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

    // Waits for what runs in the background (the uploads a publish starts, a watcher's report), up to a few seconds
    const until = async (done: () => boolean) => {
        for (let i = 0; i < 200 && !done(); i++) await Bun.sleep(25);
        expect(done()).toBe(true);
    };

    const library = async () => {
        const drive = makeMockDrive();
        drive.add(`${WINDOWS}/Half-Life/hl.exe`, 'from the cloud');
        await write(`${WINDOWS}/Tekken 5.iso`, 'an iso');
        await write(`${WINDOWS}/Overcooked/oc.exe`, 'installed here');
        await write(`${WINDOWS}/Overcooked/data/level1.bin`, 'level');
        await mkdir(path.join(home, WINDOWS, 'Overcooked/empty'), { recursive: true });
        await write(`${WINDOWS}/Portal/portal.exe`, 'stays here');
        await write('consume/content/New Platform/Game/g.rom', 'a new platform');
        const first = engineFor(drive);
        await first.start();
        await first.reconcileNow();
        expect(drive.calls.uploads).toEqual([]); // Frozen: nothing made here is uploaded
        // Started again, as a daemon is: its watcher starts knowing the cloud, so what stays here isn't watched
        await first.stop();
        const engine = engineFor(drive);
        await engine.start();
        await engine.reconcileNow();
        expect(drive.calls.uploads).toEqual([]);
        expect(watched(engine).some((dir) => dir.includes('Overcooked'))).toBe(false);
        return { drive, engine };
    };

    const watched = (engine: ProtonDriveSyncEngine): string[] => [...(engine as any).watcher.watchers.keys()];

    const cloudFolders = (drive: ReturnType<typeof makeMockDrive>) => {
        const pathOf = (uid: string): string => {
            const node = drive.nodes.get(uid)!;
            if (uid === drive.root.uid || !node.parentUid) return '';
            const parent = pathOf(node.parentUid);
            return parent ? `${parent}/${drive.nameOf(node)}` : drive.nameOf(node);
        };
        return [...drive.nodes.values()].filter((n) => n.type === 'folder').map((n) => pathOf(n.uid));
    };

    test('a file published uploads at once, without a sync pass; its siblings stay here', async () => {
        const { drive, engine } = await library();
        const result = await engine.publish(`${WINDOWS}/Tekken 5.iso`);
        expect(result.state).toBe('published');
        await until(() => drive.calls.uploads.includes(`${WINDOWS}/Tekken 5.iso`));
        await engine.reconcileNow();
        expect(drive.calls.uploads).toEqual([`${WINDOWS}/Tekken 5.iso`]);
        expect(drive.calls.trashed).toEqual([]);
    });

    test('a folder published uploads with all it holds, and its watcher sees what comes into it', async () => {
        const { drive, engine } = await library();
        expect((await engine.publish(`${WINDOWS}/Overcooked`)).state).toBe('published');
        await until(
            () =>
                drive.calls.uploads.includes(`${WINDOWS}/Overcooked/oc.exe`) &&
                drive.calls.uploads.includes(`${WINDOWS}/Overcooked/data/level1.bin`) &&
                cloudFolders(drive).includes(`${WINDOWS}/Overcooked/empty`),
        );
        // Watched now (it wasn't while it stayed here): a save written into it uploads without a pass
        await write(`${WINDOWS}/Overcooked/data/save.dat`, 'progress');
        await until(() => drive.calls.uploads.includes(`${WINDOWS}/Overcooked/data/save.dat`));
        await engine.reconcileNow();
        expect(drive.calls.uploads.filter((p) => p.includes('Portal') || p.includes('New Platform'))).toEqual([]);
        expect(drive.calls.trashed).toEqual([]);
    });

    test('only an entry of a publishable folder is published: a platform folder of its own, or a game in it, is not', async () => {
        const { drive, engine } = await library();
        const refusal = (relPath: string) => engine.publish(relPath).then(() => null, (e: Error) => e.message);
        expect(await refusal('consume/content/New Platform')).toBe(
            "Can't publish consume/content/New Platform: entries of consume/content aren't published here (PROTONDRIVE_PUBLISHABLE): only entries of consume/content/* are",
        );
        const inNew = await refusal('consume/content/New Platform/Game');
        expect(inNew).toContain("consume/content/New Platform stays on this computer, and isn't publishable");
        expect(inNew).not.toContain(': publish ');
        await engine.reconcileNow();
        expect(drive.calls.uploads).toEqual([]);
        expect(stateDb.getMeta('publishedEntries') ?? '[]').toBe('[]');
    });

    test('with no publishable folder set, nothing is published', async () => {
        delete process.env.PROTONDRIVE_PUBLISHABLE;
        const { drive, engine } = await library();
        const refused = await engine.publish(`${WINDOWS}/Tekken 5.iso`).then(() => null, (e: Error) => e.message);
        expect(refused).toContain('no folder allows publishing (PROTONDRIVE_PUBLISHABLE)');
        await engine.reconcileNow();
        expect(drive.calls.uploads).toEqual([]);
    });

    test('a publishable folder that is not a frozen one stops the engine at its start', async () => {
        process.env.PROTONDRIVE_PUBLISHABLE = 'consume/other/*';
        expect(() => engineFor(makeMockDrive())).toThrow('PROTONDRIVE_FROZEN');
    });

    test('published is kept: a new engine over the same state still syncs it, and a pass uploads it', async () => {
        const { drive, engine } = await library();
        await engine.setPaused(true); // Nothing uploads: only the publish is recorded
        await engine.publish(`${WINDOWS}/Portal`);
        await engine.stop();
        expect(drive.calls.uploads).toEqual([]);

        const again = engineFor(drive);
        expect(matchesIgnorePatterns(`${WINDOWS}/Portal/portal.exe`, [])).toBe(false);
        expect(matchesIgnorePatterns(`${WINDOWS}/Overcooked/oc.exe`, [])).toBe(true);
        await again.start();
        await again.setPaused(false);
        await again.reconcileNow();
        expect(drive.calls.uploads).toEqual([`${WINDOWS}/Portal/portal.exe`]);
    });

    test('refused, with why, for anything but an entry here of a frozen folder that the cloud lacks', async () => {
        const { drive, engine } = await library();
        await write('consume/notes.txt', 'mine');
        await mkdir(path.join(home, 'elsewhere'), { recursive: true });
        await symlink(path.join(home, 'consume/notes.txt'), path.join(home, WINDOWS, 'link.exe'));
        const refusal = (relPath: string) => engine.publish(relPath).then(() => null, (e: Error) => e.message);

        expect(await refusal(`${WINDOWS}/Overcooked/oc.exe`)).toContain(`publish ${WINDOWS}/Overcooked`);
        expect(await refusal(`${WINDOWS}/Half-Life/hl.exe`)).toContain('not an entry of a publishable frozen folder');
        expect(await refusal('consume/notes.txt')).toContain('not an entry of a publishable frozen folder');
        expect(await refusal('consume/content')).toContain('not an entry of a publishable frozen folder');
        expect(await refusal('elsewhere')).toContain('PROTONDRIVE_SYNC_ONLY');
        expect(await refusal(`${WINDOWS}/Missing.iso`)).toContain("isn't on this computer");
        expect(await refusal(`${WINDOWS}/link.exe`)).toContain('symbolic link');
        expect(await refusal('')).not.toBeNull();
        expect(await refusal('consume/../x')).not.toBeNull();

        // In Proton Drive already: nothing to do, and said so (not an error)
        const inCloud = await engine.publish(`${WINDOWS}/Half-Life`);
        expect(inCloud.state).toBe('in-cloud');
        expect(inCloud.message).toContain('in Proton Drive already');

        await engine.reconcileNow();
        expect(drive.calls.uploads).toEqual(['consume/notes.txt']);
        expect(drive.calls.trashed).toEqual([]);
        expect(stateDb.getMeta('publishedEntries') ?? '[]').toBe('[]');
    });

    test('status says an entry made here in a frozen folder stays here, until it is published', async () => {
        const { drive, engine } = await library();
        expect(await engine.availabilityOf(`${WINDOWS}/Portal`)).toBe('this computer only');
        expect(await engine.availabilityOf(`${WINDOWS}/Portal/portal.exe`)).toBe('this computer only');
        expect(await engine.availabilityOf(`${WINDOWS}/Half-Life`)).not.toBe('this computer only');
        await engine.publish(`${WINDOWS}/Portal`);
        expect(await engine.availabilityOf(`${WINDOWS}/Portal`)).not.toBe('this computer only');
        await until(() => drive.calls.uploads.includes(`${WINDOWS}/Portal/portal.exe`));
    });
});
