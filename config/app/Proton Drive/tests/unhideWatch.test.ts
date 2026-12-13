import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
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
            // The album's folder made while Music was hidden, with a file in it, as a download into it does
            await write('Music/New Album/cover.jpg', 'cover');
            await Bun.sleep(1000); // Long after the watcher's report of it, which found it hidden
            await engine.setAvailability('Music', action);
            // What was saved while it was hidden goes up too, without a pass
            await until(() => drive.calls.uploads.includes('Music/New Album/cover.jpg'));
            await write('Music/New Album/01.flac', 'track 1');
            await until(() => drive.calls.uploads.includes('Music/New Album/01.flac'));
            await write('Music/New Album/02.flac', 'track 2');
            await until(() => drive.calls.uploads.includes('Music/New Album/02.flac'));
            expect(drive.calls.trashed).toEqual([]);
        });
    }
});
