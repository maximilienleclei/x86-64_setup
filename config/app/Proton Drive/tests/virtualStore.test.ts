import { afterEach, describe, expect, test } from 'bun:test';
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { leaveVirtualStore, virtualStoreDir, virtualStoreProblem } from '../src/sync/virtualStore';

const cleanups: Array<() => void> = [];
afterEach(() => {
    while (cleanups.length) cleanups.pop()!();
});

function setup() {
    const root = realpathSync(mkdtempSync(path.join(os.tmpdir(), 'pd-virtual-store-')));
    const appDir = path.join(root, 'app');
    const syncDir = path.join(root, 'ProtonDrive');
    mkdirSync(appDir);
    mkdirSync(syncDir);
    const stateDb = new SyncStateDatabase(path.join(appDir, 'sync-state.sqlite'));
    stateDb.updateSettings({ syncDir, notificationsEnabled: false });
    cleanups.push(() => {
        stateDb.close();
        rmSync(root, { recursive: true, force: true });
    });
    const logs: string[] = [];
    const logger = {
        debug: () => {},
        info: (m: string) => logs.push(`info ${m}`),
        warn: (m: string) => logs.push(`warn ${m}`),
        error: (m: string) => logs.push(`error ${m}`),
    };
    const store = virtualStoreDir(appDir);
    const meta = () => ['driveLayout', 'layoutMoving', 'virtualDriveWanted'].map((key) => stateDb.getMeta(key));
    return { appDir, syncDir, stateDb, logs, logger, store, meta };
}

describe("a database that names the virtual drive's store", () => {
    test('the store is <appDir>/files', () => {
        expect(virtualStoreDir('/home/u/app/Proton Drive/data')).toBe('/home/u/app/Proton Drive/data/files');
    });

    test('with none of its keys, the start changes nothing and says nothing', () => {
        const s = setup();
        expect(virtualStoreProblem(s.stateDb, s.appDir)).toBeNull();
        leaveVirtualStore(s.stateDb, s.appDir, s.logger);
        expect(s.meta()).toEqual([null, null, null]);
        expect(s.logs).toEqual([]);
    });

    test('the switch alone is dropped, quietly', () => {
        const s = setup();
        s.stateDb.setMeta('virtualDriveWanted', '0');
        leaveVirtualStore(s.stateDb, s.appDir, s.logger);
        expect(s.meta()).toEqual([null, null, null]);
        expect(s.logs).toEqual([]);
    });

    for (const store of ['missing', 'empty'] as const) {
        test(`with the store ${store}, the files are in the sync folder: the start drops the keys and syncs the folder`, () => {
            const s = setup();
            if (store === 'empty') mkdirSync(s.store);
            s.stateDb.setMeta('driveLayout', 'virtual');
            s.stateDb.setMeta('layoutMoving', 'virtual');
            s.stateDb.setMeta('virtualDriveWanted', '1');
            expect(virtualStoreProblem(s.stateDb, s.appDir)).toBeNull();

            leaveVirtualStore(s.stateDb, s.appDir, s.logger);

            expect(s.meta()).toEqual([null, null, null]);
            expect(s.logs).toEqual([`info The virtual drive's store, ${s.store}, is empty: the files are in ${s.syncDir}`]);
        });
    }

    for (const marker of [['driveLayout', 'virtual'], ['layoutMoving', 'plain'], ['layoutMoving', 'virtual']] as const) {
        test(`with ${marker.join(' ')} and something in the store, the start is refused, changing nothing`, () => {
            const s = setup();
            mkdirSync(path.join(s.store, 'Docs'), { recursive: true });
            writeFileSync(path.join(s.store, 'Docs', 'report.odt'), 'report');
            s.stateDb.setMeta(marker[0], marker[1]);
            s.stateDb.setMeta('virtualDriveWanted', '1');
            const before = s.meta();

            const problem = virtualStoreProblem(s.stateDb, s.appDir);
            expect(problem).toContain(`the files are in the virtual drive's store, ${s.store}, which this version doesn't sync`);
            expect(problem).toContain(`Move everything in it into ${s.syncDir}`);
            expect(() => leaveVirtualStore(s.stateDb, s.appDir, s.logger)).toThrow(problem!);

            expect(s.meta()).toEqual(before);
            expect(readFileSync(path.join(s.store, 'Docs', 'report.odt'), 'utf8')).toBe('report');
        });
    }

    test('a store that can not be listed counts as holding something', () => {
        const s = setup();
        writeFileSync(s.store, 'not a folder');
        s.stateDb.setMeta('driveLayout', 'virtual');
        expect(() => leaveVirtualStore(s.stateDb, s.appDir, s.logger)).toThrow("the virtual drive's store");
        expect(s.stateDb.getMeta('driveLayout')).toBe('virtual');
    });

    test('once its files are moved into the sync folder, the next start goes on', () => {
        const s = setup();
        mkdirSync(s.store);
        writeFileSync(path.join(s.store, 'a.txt'), 'a');
        s.stateDb.setMeta('driveLayout', 'virtual');
        expect(() => leaveVirtualStore(s.stateDb, s.appDir, s.logger)).toThrow();
        rmSync(path.join(s.store, 'a.txt'));
        writeFileSync(path.join(s.syncDir, 'a.txt'), 'a');
        leaveVirtualStore(s.stateDb, s.appDir, s.logger);
        expect(s.meta()).toEqual([null, null, null]);
    });
});
