import { afterEach, beforeEach, expect, test } from 'bun:test';
import { watch } from 'node:fs';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// A folder made while the computer had no file watches left wasn't watched again until a restart: what changed in it
// waited for a full pass each time. Each full pass now tries it again first
let tempDir: string;
let syncDir: string;
let stateDb: SyncStateDatabase;
let engine: ProtonDriveSyncEngine;
let d: ReturnType<typeof makeMockDrive>;

beforeEach(async () => {
    tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-unwatched-'));
    syncDir = path.join(tempDir, 'sync');
    stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
    stateDb.updateSettings({ syncDir, notificationsEnabled: false });
    d = makeMockDrive();
    engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, uploadAtOnce);
    engine.availability.setPin(d.root.uid, 'pinned', false);
});

afterEach(async () => {
    await engine.stop();
    stateDb.close();
    await rm(tempDir, { recursive: true, force: true });
});

async function waitFor(predicate: () => boolean, timeoutMs = 3000): Promise<boolean> {
    for (const deadline = Date.now() + timeoutMs; Date.now() < deadline; await Bun.sleep(25)) {
        if (predicate()) return true;
    }
    return predicate();
}

test('a folder that could not be watched is watched again by the next full pass', async () => {
    await mkdir(syncDir, { recursive: true });
    await engine.reconcileNow();
    await engine.start();
    const watcher = (engine as unknown as { watcher: { watchers: Map<string, unknown> } }).watcher;
    const watched = () => watcher.watchers.has(path.join(syncDir, 'Late'));
    let left = 0;
    Object.defineProperty(watcher, 'open', {
        configurable: true,
        value: (dir: string, listener: Parameters<typeof watch>[1]) => {
            if (left <= 0) throw Object.assign(new Error(`ENOSPC: watch '${dir}'`), { code: 'ENOSPC' });
            left -= 1;
            return watch(dir, listener);
        },
    });
    await mkdir(path.join(syncDir, 'Late'));
    // Its event came, and the watch failed: said once, with what ran out
    expect(await waitFor(() => d.warnings.some((m) => m.includes('max_user_watches')))).toBe(true);
    expect(watched()).toBe(false);

    left = 100;
    await engine.reconcileNow();
    expect(watched()).toBe(true);
    await writeFile(path.join(syncDir, 'Late/new.txt'), 'new');
    expect(await waitFor(() => d.calls.uploads.includes('Late/new.txt'))).toBe(true);
});
