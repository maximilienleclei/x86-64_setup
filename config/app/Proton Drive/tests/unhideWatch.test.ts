import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdir, mkdtemp, rename, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// A folder hidden when the daemon starts isn't watched. Once it is shown again (an unhide, or a keep that unhides it),
// what is saved into it must upload as it comes, as anywhere else, not wait for the next full pass: an album downloaded
// into it went up a track at a time until the watcher stopped hearing of it, and the tray said all was synced.
describe('a folder shown again is watched', () => {
    let tempDir: string;
    let home: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-unhide-watch-'));
        home = path.join(tempDir, 'home');
        await mkdir(home);
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: home, notificationsEnabled: false });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    const engineFor = (drive: ReturnType<typeof makeMockDrive>) => {
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
        engines.push(engine);
        return engine;
    };

    const write = async (relPath: string, content: string) => {
        await mkdir(path.dirname(path.join(home, relPath)), { recursive: true });
        await writeFile(path.join(home, relPath), content);
    };

    const until = async (done: () => boolean) => {
        for (let i = 0; i < 120 && !done(); i++) await Bun.sleep(25);
        expect(done()).toBe(true);
    };

    // Music hidden, then the daemon started again: its watcher starts with Music left out
    const hiddenAtStart = async () => {
        const drive = makeMockDrive();
        drive.add('Music/Old Album/01.flac', 'old');
        const first = engineFor(drive);
        first.availability.setPin(drive.root.uid, 'pinned', false);
        await first.start();
        await first.reconcileNow();
        expect((await first.setAvailability('Music', 'hide')).state).toBe('hidden');
        await first.stop();
        const engine = engineFor(drive);
        await engine.start();
        await engine.reconcileNow();
        return { drive, engine };
    };

    for (const action of ['unhide', 'keep'] as const) {
        test(`after ${action === 'unhide' ? 'an unhide' : 'a keep of it'}, a file saved into it uploads without a pass`, async () => {
            const { drive, engine } = await hiddenAtStart();
            // The album's folder made while Music was hidden, as a download into it does (a folder alone shows nothing)
            await mkdir(path.join(home, 'Music/New Album'), { recursive: true });
            await Bun.sleep(1000); // Long after the watcher's report of it, which found it hidden
            expect(engine.availability.hiddenBy('Music')?.hide).toBe('hidden');
            await engine.setAvailability('Music', action);
            await write('Music/New Album/01.flac', 'track 1');
            await until(() => drive.calls.uploads.includes('Music/New Album/01.flac'));
            await write('Music/New Album/02.flac', 'track 2');
            await until(() => drive.calls.uploads.includes('Music/New Album/02.flac'));
            expect(drive.calls.trashed).toEqual([]);
        });
    }
});

// A file made on this computer in a folder hidden from it shows the folder again, as ticking it in Choose files would:
// it then uploads, as anything made here does, and what the folder held in Proton Drive stays online only.
describe('a file made here in a hidden folder', () => {
    let tempDir: string;
    let home: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-hidden-made-'));
        home = path.join(tempDir, 'home');
        await mkdir(home);
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: home, notificationsEnabled: false });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    const engineFor = (drive: ReturnType<typeof makeMockDrive>) => {
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
        engines.push(engine);
        return engine;
    };

    const write = async (relPath: string, content: string) => {
        await mkdir(path.dirname(path.join(home, relPath)), { recursive: true });
        await writeFile(path.join(home, relPath), content);
    };

    const until = async (done: () => boolean) => {
        for (let i = 0; i < 120 && !done(); i++) await Bun.sleep(25);
        expect(done()).toBe(true);
    };

    // Music hidden here; `restart`: the daemon started again after, so that its watcher starts with Music hidden
    const hidden = async (restart: boolean, whileDown?: () => Promise<void>) => {
        const drive = makeMockDrive();
        drive.add('Music/Old Album/01.flac', 'old');
        const first = engineFor(drive);
        first.availability.setPin(drive.root.uid, 'pinned', false);
        await first.start();
        await first.reconcileNow();
        expect((await first.setAvailability('Music', 'hide')).state).toBe('hidden');
        if (!restart) return { drive, engine: first };
        await first.stop();
        await whileDown?.();
        const engine = engineFor(drive);
        await engine.start();
        return { drive, engine };
    };

    const shownAndUploaded = async (drive: ReturnType<typeof makeMockDrive>, engine: ProtonDriveSyncEngine, files: string[]) => {
        await until(() => files.every((f) => drive.calls.uploads.includes(f)));
        expect(engine.availability.hiddenBy('Music')).toBeNull();
        expect(engine.availability.stateOf('Music/Old Album')).toBe('online-only'); // Nothing else comes with it
        expect(drive.calls.downloads.filter((p) => p.startsWith('Music/'))).toEqual(['Music/Old Album/01.flac']); // before the hide
        expect(drive.calls.trashed).toEqual([]);
    };

    test('a file saved into it shows it, and uploads, without a pass', async () => {
        const { drive, engine } = await hidden(false);
        await write('Music/New Album/01.flac', 'track 1');
        await shownAndUploaded(drive, engine, ['Music/New Album/01.flac']);
        await write('Music/New Album/02.flac', 'track 2');
        await until(() => drive.calls.uploads.includes('Music/New Album/02.flac'));
    });

    test('so does one saved into its folder made here earlier, by a daemon started with it hidden', async () => {
        const { drive, engine } = await hidden(true);
        await engine.reconcileNow();
        await mkdir(path.join(home, 'Music/New Album'), { recursive: true });
        await Bun.sleep(1000); // A folder alone shows nothing
        expect(engine.availability.hiddenBy('Music')?.hide).toBe('hidden');
        await write('Music/New Album/01.flac', 'track 1');
        await shownAndUploaded(drive, engine, ['Music/New Album/01.flac']);
    });

    test('so does one saved there while the daemon was down, once it starts', async () => {
        const { drive, engine } = await hidden(true, () => write('Music/New Album/01.flac', 'track 1'));
        await shownAndUploaded(drive, engine, ['Music/New Album/01.flac']);
    });

    // An album moved in whole (from a download's own temporary folder, say): its folder appears with all it holds
    // already in it, which raises no event of its own
    for (const restart of [false, true]) {
        test(`a folder moved in with files in it shows it, and they upload${restart ? ', by a daemon started with it hidden' : ''}`, async () => {
            const { drive, engine } = await hidden(restart);
            if (restart) await engine.reconcileNow();
            const outside = path.join(tempDir, 'incomplete/New Album');
            await mkdir(path.join(outside, 'CD 1'), { recursive: true });
            await writeFile(path.join(outside, 'cover.jpg'), 'cover');
            await writeFile(path.join(outside, 'CD 1/01.flac'), 'track 1');
            await mkdir(path.join(home, 'Music'), { recursive: true });
            await rename(outside, path.join(home, 'Music/New Album'));
            await shownAndUploaded(drive, engine, ['Music/New Album/cover.jpg', 'Music/New Album/CD 1/01.flac']);
        });
    }

    test('so does a hidden folder moved back in whole, its files made here', async () => {
        const { drive, engine } = await hidden(true);
        await engine.reconcileNow();
        await rm(path.join(home, 'Music'), { recursive: true, force: true });
        await Bun.sleep(700);
        const outside = path.join(tempDir, 'incomplete/Music');
        await mkdir(path.join(outside, 'New Album'), { recursive: true });
        await writeFile(path.join(outside, 'New Album/01.flac'), 'track 1');
        await rename(outside, path.join(home, 'Music'));
        await shownAndUploaded(drive, engine, ['Music/New Album/01.flac']);
    });

    test('a copy a hide cut short left there, with its record, shows nothing', async () => {
        const drive = makeMockDrive();
        drive.add('Music/Old Album/01.flac', 'old');
        const engine = engineFor(drive);
        engine.availability.setPin(drive.root.uid, 'pinned', false);
        await engine.start();
        await engine.reconcileNow();
        // Hidden by a run that stopped before removing anything: the local copy and its record are still here
        engine.availability.setHide(engine.remoteIndex.getByPath('Music')!.uid, 'hidden');
        await writeFile(path.join(home, 'Music/Old Album/01.flac'), 'old'); // touched
        await Bun.sleep(1000);
        expect(engine.availability.hiddenBy('Music')?.hide).toBe('hidden');
        expect(drive.calls.uploads).toEqual([]);
    });

    test("a file the ignore patterns leave out (a browser's half download) shows nothing", async () => {
        const { drive, engine } = await hidden(false);
        await write('Music/New Album/01.flac.part', 'half');
        await Bun.sleep(1000);
        expect(engine.availability.hiddenBy('Music')?.hide).toBe('hidden');
        expect(drive.calls.uploads).toEqual([]);
    });
});
