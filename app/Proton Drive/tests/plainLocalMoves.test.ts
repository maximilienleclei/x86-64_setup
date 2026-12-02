import { afterEach, beforeEach, describe, expect, spyOn, test } from 'bun:test';
import { cp, link, mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { RemoteOpsJournal } from '../src/sync/remoteOps';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// In the plain layout the user moves and renames files and folders in the sync folder itself (mv, a file manager's cut
// and paste): such a move is followed in Proton Drive as a move of the same node, with its records, never as a trash of
// the old item and an upload of a new one (which loses its history and share links, and makes every other device
// download it again).
describe('a move or rename in the plain sync folder', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;
    let engine: ProtonDriveSyncEngine | null = null;

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-moves-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: path.join(tempDir, 'ProtonDrive'), notificationsEnabled: false });
    });

    afterEach(async () => {
        await engine?.stop();
        engine = null;
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    // A drive with these files synced to this computer, and the calls of that first sync forgotten
    async function synced(files: Record<string, string>) {
        const d = makeMockDrive();
        for (const [rel, content] of Object.entries(files)) d.add(rel, content);
        engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
            ...uploadAtOnce,
        });
        engine.availability.setPin(d.root.uid, 'pinned', false);
        await engine.reconcileNow();
        const root = stateDb.getSettings().syncDir;
        for (const rel of Object.keys(files)) expect(await readFile(path.join(root, rel), 'utf8')).toBe(files[rel]!);
        const clear = () => {
            d.calls.uploads.length = 0;
            d.calls.downloads.length = 0;
            d.calls.trashed.length = 0;
            d.calls.renamed.length = 0;
            d.calls.moved.length = 0;
        };
        clear();
        const e = engine;
        const at = (rel: string) => path.join(root, rel);
        // Where a node is in the mock Proton Drive now
        const cloudPathOf = (uid: string): string | null => {
            const node = d.nodes.get(uid);
            if (!node) return null;
            if (node.parentUid === d.root.uid) return d.nameOf(node);
            const parent = cloudPathOf(node.parentUid!);
            return parent === null ? null : `${parent}/${d.nameOf(node)}`;
        };
        // What the watcher reports, each path once, all at once
        const reported = (...rels: string[]) => Promise.all(rels.map((rel) => (e as any).handleLocalFileChange(rel)));
        const settled = async () => {
            await e.replayRemoteOps();
            expect(new RemoteOpsJournal(stateDb.connection).pending()).toEqual([]);
        };
        // Nothing went up, came down or went to the trash
        const nothingTransferred = () => {
            expect(d.calls.uploads).toEqual([]);
            expect(d.calls.downloads).toEqual([]);
            expect(d.calls.trashed).toEqual([]);
        };
        return { d, engine: e, root, at, cloudPathOf, reported, settled, nothingTransferred, clear };
    }

    test('a file renamed in its folder is renamed in Proton Drive, found by a sync pass', async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Docs/other.txt': 'o' });
        const uid = s.d.uid('Docs/a.txt');
        await rename(s.at('Docs/a.txt'), s.at('Docs/b.txt'));
        await s.engine.reconcileNow();
        await s.settled();

        s.nothingTransferred();
        expect(s.d.calls.renamed).toEqual([{ uid, name: 'b.txt' }]);
        expect(s.d.calls.moved).toEqual([]);
        expect(s.cloudPathOf(uid)).toBe('Docs/b.txt');
        expect(stateDb.getItemByPath('Docs/a.txt')).toBeNull();
        expect(stateDb.getItemByPath('Docs/b.txt')?.nodeUid).toBe(uid);
        expect(stateDb.listActivity(20).map((a) => a.details)).toContain('Renamed on this computer: Docs/a.txt → Docs/b.txt');

        await s.engine.reconcileNow(); // and the pass after has nothing to do
        s.nothingTransferred();
    });

    test('a file moved to another folder is moved there, whichever of the watcher reports comes first', async () => {
        for (const order of ['both', 'gone only', 'new only'] as const) {
            const s = await synced({ 'From/a.txt': 'a', 'To/keep.txt': 'k' });
            const uid = s.d.uid('From/a.txt');
            await rename(s.at('From/a.txt'), s.at('To/a.txt'));
            if (order === 'both') await s.reported('From/a.txt', 'To/a.txt');
            if (order === 'gone only') await s.reported('From/a.txt');
            if (order === 'new only') await s.reported('To/a.txt');
            await s.settled();

            s.nothingTransferred();
            expect(s.d.calls.moved).toEqual([{ uid, parentUid: s.d.uid('To') }]);
            expect(s.cloudPathOf(uid)).toBe('To/a.txt');
            expect(stateDb.getItemByPath('From/a.txt')).toBeNull();
            expect(stateDb.getItemByPath('To/a.txt')).toMatchObject({ nodeUid: uid, parentNodeUid: s.d.uid('To') });
            await s.engine.reconcileNow();
            s.nothingTransferred();

            await s.engine.stop();
            stateDb.close();
            await rm(tempDir, { recursive: true, force: true });
            tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-moves-'));
            stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
            stateDb.updateSettings({ syncDir: path.join(tempDir, 'ProtonDrive'), notificationsEnabled: false });
        }
    });

    test('a folder moved with everything in it is one move in Proton Drive: nothing in it goes up, down or to the trash', async () => {
        const files: Record<string, string> = { 'produce/keep.txt': 'k', 'consume/other.txt': 'o' };
        for (let i = 0; i < 30; i++) files[`produce/App/sub${i % 3}/f${i}.txt`] = `content ${i}`;
        const s = await synced(files);
        const folderUid = s.d.uid('produce/App');
        const before = stateDb.getItemsUnder('produce/App');
        await rename(s.at('produce/App'), s.at('consume/App'));
        await s.engine.reconcileNow();
        await s.settled();

        s.nothingTransferred();
        expect(s.d.calls.moved).toEqual([{ uid: folderUid, parentUid: s.d.uid('consume') }]);
        expect(s.d.calls.renamed).toEqual([]);
        expect(stateDb.getItemsUnder('produce/App')).toEqual([]);
        const after = stateDb.getItemsUnder('consume/App');
        expect(after.map((r) => [r.localRelPath, r.nodeUid])).toEqual(
            before.map((r) => [r.localRelPath.replace('produce/App', 'consume/App'), r.nodeUid]),
        );
        for (const record of after) expect(s.cloudPathOf(record.nodeUid)).toBe(record.localRelPath);

        await s.engine.reconcileNow();
        s.nothingTransferred();
        expect(s.d.calls.moved).toHaveLength(1);
    });

    test('a folder moved, as the watcher reports it (the folder, where it was, and each file in it), is one move', async () => {
        const s = await synced({ 'A/x.txt': 'x', 'A/deep/y.txt': 'y', 'B/keep.txt': 'k' });
        const folderUid = s.d.uid('A');
        await rename(s.at('A'), s.at('B/A'));
        // The files in it first, then where it was, then the folder itself: each is found to be part of the folder's move
        await s.reported('B/A/x.txt', 'B/A/deep/y.txt');
        await s.reported('A', 'B/A', 'B/A/deep');
        await s.settled();

        s.nothingTransferred();
        expect(s.d.calls.moved).toEqual([{ uid: folderUid, parentUid: s.d.uid('B') }]);
        expect(stateDb.getItemByPath('B/A/deep/y.txt')?.nodeUid).toBe(s.d.uid('A/deep/y.txt'));
        expect(stateDb.getItemsUnder('A')).toEqual([]);
        await s.engine.reconcileNow();
        s.nothingTransferred();
    });

    test('an item moved into a folder just made here goes there once Proton Drive has the folder', async () => {
        for (const how of ['pass', 'watcher'] as const) {
            const s = await synced({ 'Docs/a.txt': 'a', 'Docs/Big/b.txt': 'b' });
            const fileUid = s.d.uid('Docs/a.txt');
            const folderUid = s.d.uid('Docs/Big');
            await mkdir(s.at('New/Inner'), { recursive: true });
            await rename(s.at('Docs/a.txt'), s.at('New/Inner/a.txt'));
            await rename(s.at('Docs/Big'), s.at('New/Big'));
            if (how === 'pass') {
                await s.engine.reconcileNow();
            } else {
                await s.reported('Docs/a.txt', 'Docs/Big', 'New', 'New/Inner', 'New/Inner/a.txt', 'New/Big', 'New/Big/b.txt');
            }
            await s.settled();
            await s.engine.reconcileNow();

            s.nothingTransferred();
            expect(s.cloudPathOf(fileUid)).toBe('New/Inner/a.txt');
            expect(s.cloudPathOf(folderUid)).toBe('New/Big');
            expect(stateDb.getItemByPath('New/Inner/a.txt')?.nodeUid).toBe(fileUid);
            expect(stateDb.getItemByPath('New/Big/b.txt')?.nodeUid).toBe(s.d.uid('Docs/Big/b.txt'));
            const newFolder = stateDb.getItemByPath('New');
            expect(newFolder).not.toBeNull();
            expect(s.cloudPathOf(newFolder!.nodeUid)).toBe('New');
            expect([...s.d.nodes.values()].filter((n) => s.d.nameOf(n) === 'New')).toHaveLength(1);

            await s.engine.stop();
            stateDb.close();
            await rm(tempDir, { recursive: true, force: true });
            tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-moves-'));
            stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
            stateDb.updateSettings({ syncDir: path.join(tempDir, 'ProtonDrive'), notificationsEnabled: false });
        }
    });

    test('an item moved again before Proton Drive got its first move ends up where it was moved last', async () => {
        const s = await synced({ 'A/x.txt': 'x', 'B/keep.txt': 'k', 'C/keep.txt': 'k' });
        const uid = s.d.uid('A/x.txt');
        s.d.down.add('moveNodes'); // offline: the first move waits in the journal
        await rename(s.at('A/x.txt'), s.at('B/x.txt'));
        await s.reported('A/x.txt', 'B/x.txt');
        await rename(s.at('B/x.txt'), s.at('C/y.txt'));
        await s.reported('B/x.txt', 'C/y.txt');
        expect(stateDb.getItemByPath('C/y.txt')?.nodeUid).toBe(uid);
        s.d.down.delete('moveNodes');
        await s.engine.reconcileNow();
        await s.settled();
        await s.engine.reconcileNow();

        s.nothingTransferred();
        expect(s.cloudPathOf(uid)).toBe('C/y.txt');
    });

    test('a file changed as it moved is moved, then its new content uploads as a new revision of the same node', async () => {
        const s = await synced({ 'Docs/a.txt': 'old', 'Other/keep.txt': 'k' });
        const uid = s.d.uid('Docs/a.txt');
        await rename(s.at('Docs/a.txt'), s.at('Other/a.txt'));
        await writeFile(s.at('Other/a.txt'), 'new content');
        await s.engine.reconcileNow();
        await s.settled();
        await s.engine.reconcileNow();

        expect(s.d.calls.trashed).toEqual([]);
        expect(s.d.calls.downloads).toEqual([]);
        expect(s.d.calls.moved).toEqual([{ uid, parentUid: s.d.uid('Other') }]);
        expect(s.d.calls.uploads).toEqual(['Other/a.txt']); // a revision of the moved node
        expect(s.d.nodes.get(uid)?.content).toBe('new content');
        expect(stateDb.getItemByPath('Other/a.txt')?.nodeUid).toBe(uid);
    });

    test('a move across file systems (a copy and a delete: a new item) is a delete and a new upload, as before', async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Other/keep.txt': 'k' });
        const uid = s.d.uid('Docs/a.txt');
        await cp(s.at('Docs/a.txt'), s.at('Other/a.txt'));
        await rm(s.at('Docs/a.txt'));
        await s.engine.reconcileNow();
        await s.settled();

        expect(s.d.calls.trashed).toEqual([[uid]]);
        expect(s.d.calls.uploads).toEqual(['Other/a.txt']);
        expect(s.d.calls.moved).toEqual([]);
    });

    test('a delete with nothing moved anywhere still goes to the Proton Drive trash, by the pass or the watcher', async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b', 'New/keep.txt': 'k' });
        await writeFile(s.at('New/unrelated.txt'), 'something new'); // unrecorded, but no move
        await rm(s.at('Docs/a.txt'));
        await s.engine.reconcileNow();
        expect(s.d.calls.trashed).toEqual([[s.d.uid('Docs/a.txt')]]);
        await rm(s.at('Docs/b.txt'));
        await s.reported('Docs/b.txt');
        expect(s.d.calls.trashed).toEqual([[s.d.uid('Docs/a.txt')], [s.d.uid('Docs/b.txt')]]);
        expect(s.d.calls.moved).toEqual([]);
    });

    test('a hard link to a synced file is a new file, never a move of the one still there', async () => {
        const s = await synced({ 'Docs/a.txt': 'a' });
        const uid = s.d.uid('Docs/a.txt');
        await link(s.at('Docs/a.txt'), s.at('Docs/b.txt'));
        await s.reported('Docs/b.txt');
        await s.engine.reconcileNow();
        await s.settled();

        expect(s.d.calls.moved).toEqual([]);
        expect(s.d.calls.renamed).toEqual([]);
        expect(s.d.calls.trashed).toEqual([]);
        expect(s.d.calls.uploads).toEqual(['Docs/b.txt']);
        expect(stateDb.getItemByPath('Docs/a.txt')?.nodeUid).toBe(uid);
        expect(stateDb.getItemByPath('Docs/b.txt')?.nodeUid).not.toBe(uid);
    });

    test('a move made while paused is followed once resumed', async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Other/keep.txt': 'k' });
        const uid = s.d.uid('Docs/a.txt');
        await s.engine.setPaused(true);
        await rename(s.at('Docs/a.txt'), s.at('Other/renamed.txt'));
        await s.reported('Docs/a.txt', 'Other/renamed.txt');
        await s.engine.reconcileNow();
        expect(stateDb.getItemByPath('Docs/a.txt')?.nodeUid).toBe(uid); // nothing done while paused
        s.nothingTransferred();

        await s.engine.setPaused(false);
        await s.engine.reconcileNow();
        await s.settled();
        s.nothingTransferred();
        expect(s.cloudPathOf(uid)).toBe('Other/renamed.txt');
        expect(stateDb.getItemByPath('Other/renamed.txt')?.nodeUid).toBe(uid);
    });

    test("a folder's hidden and online-only items move with it in Proton Drive, and stay as they were here", async () => {
        const s = await synced({
            'consume/qBittorrent/conf.txt': 'c',
            'consume/qBittorrent/legion/state.txt': 'other machine',
            'consume/qBittorrent/cache/big.bin': 'big',
            'produce/keep.txt': 'k',
        });
        await s.engine.setAvailability('consume/qBittorrent/legion', 'hide');
        await s.engine.setAvailability('consume/qBittorrent/cache', 'free');
        s.clear();
        const hiddenUid = s.d.uid('consume/qBittorrent/legion/state.txt');
        const freedUid = s.d.uid('consume/qBittorrent/cache/big.bin');
        await rename(s.at('consume/qBittorrent'), s.at('produce/qBittorrent'));
        await s.engine.reconcileNow();
        await s.settled();
        await s.engine.reconcileNow();

        s.nothingTransferred();
        expect(s.d.calls.moved).toEqual([{ uid: s.d.uid('consume/qBittorrent'), parentUid: s.d.uid('produce') }]);
        expect(s.cloudPathOf(hiddenUid)).toBe('produce/qBittorrent/legion/state.txt');
        expect(s.cloudPathOf(freedUid)).toBe('produce/qBittorrent/cache/big.bin');
        expect(s.engine.availability.stateOf('produce/qBittorrent/legion')).toBe('hidden');
        expect(s.engine.availability.stateOf('produce/qBittorrent/cache/big.bin')).toBe('online-only');
        expect(stateDb.getItemByPath('produce/qBittorrent/conf.txt')?.nodeUid).toBe(s.d.uid('consume/qBittorrent/conf.txt'));
    });

    test('a move into an ignored place is a delete; a move out of one is a new item', async () => {
        const s = await synced({ 'Docs/a.txt': 'a' });
        stateDb.updateSettings({ ignorePatterns: ['Ignored', 'Ignored/**'] });
        await mkdir(s.at('Ignored'));
        await writeFile(s.at('Ignored/was-ignored.txt'), 'i');
        await rename(s.at('Docs/a.txt'), s.at('Ignored/a.txt'));
        await s.engine.reconcileNow();
        expect(s.d.calls.trashed).toEqual([[s.d.uid('Docs/a.txt')]]);
        expect(s.d.calls.moved).toEqual([]);

        await rename(s.at('Ignored/was-ignored.txt'), s.at('Docs/was-ignored.txt'));
        await s.engine.reconcileNow();
        expect(s.d.calls.uploads).toEqual(['Docs/was-ignored.txt']);
    });

    test('records from before items were known by their identity get it at the next pass; until then a move is a delete and an upload', async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b', 'Other/keep.txt': 'k' });
        for (const record of stateDb.getAllItems()) stateDb.setItemIdentity(record.localRelPath, null);
        await rename(s.at('Docs/a.txt'), s.at('Other/a.txt'));
        await s.engine.reconcileNow();
        await s.settled();
        expect(s.d.calls.trashed).toEqual([[s.d.uid('Docs/a.txt')]]);
        expect(s.d.calls.uploads).toEqual(['Other/a.txt']);

        // That pass gave every record it saw the identity of its item: a move now is followed
        expect(stateDb.getAllItems().filter((r) => !r.localIdentity)).toEqual([]);
        s.clear();
        await rename(s.at('Docs/b.txt'), s.at('Other/b.txt'));
        await s.engine.reconcileNow();
        await s.settled();
        s.nothingTransferred();
        expect(s.cloudPathOf(s.d.uid('Docs/b.txt'))).toBe('Other/b.txt');
    });

    test('a file moved onto a synced one replaces it: a new revision of the replaced node, and the moved one is trashed', async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' });
        await rename(s.at('Docs/a.txt'), s.at('Docs/b.txt'));
        await s.engine.reconcileNow();
        await s.settled();

        expect(s.d.calls.trashed).toEqual([[s.d.uid('Docs/a.txt')]]);
        expect(s.d.calls.uploads).toEqual(['Docs/b.txt']);
        expect(s.d.nodes.get(s.d.uid('Docs/b.txt'))?.content).toBe('a');
        expect(s.d.calls.moved).toEqual([]);
        expect(s.d.calls.renamed).toEqual([]);
    });

    test("a file in a conflict waiting for the user isn't followed: it goes as a delete of this computer's side and a new file", async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Other/keep.txt': 'k' });
        const uid = s.d.uid('Docs/a.txt');
        stateDb.queueConflict({
            localRelPath: 'Docs/a.txt',
            nodeUid: uid,
            localSha1: null,
            remoteSha1: null,
            localMtimeMs: 0,
            remoteMtimeMs: 0,
        });
        await rename(s.at('Docs/a.txt'), s.at('Other/a.txt'));
        await s.engine.reconcileNow();
        await s.settled();

        expect(s.d.calls.moved).toEqual([]);
        expect(s.d.calls.trashed).toEqual([]); // the other device's version stays where it is (#63)
        expect(s.cloudPathOf(uid)).toBe('Docs/a.txt');
        expect(s.d.calls.uploads).toEqual(['Other/a.txt']);
    });

    test('a folder deleted after something was moved out of it: what was moved out is followed, the rest is trashed', async () => {
        const s = await synced({ 'Old/keep-me.txt': 'k', 'Old/drop-me.txt': 'd', 'Elsewhere/x.txt': 'x' });
        const keptUid = s.d.uid('Old/keep-me.txt');
        await rename(s.at('Old/keep-me.txt'), s.at('Elsewhere/keep-me.txt'));
        await rm(s.at('Old'), { recursive: true });
        await s.reported('Old');
        await s.settled();
        await s.engine.reconcileNow();
        await s.settled();

        expect(s.cloudPathOf(keptUid)).toBe('Elsewhere/keep-me.txt');
        expect(s.d.nodes.has(s.d.uid('Old/drop-me.txt'))).toBe(false); // trashed with its folder
        expect(s.d.calls.uploads).toEqual([]);
        expect(s.d.calls.downloads).toEqual([]);
    });

    test('deletions reported at once share one look for where they went; one reported after it started gets its own', async () => {
        const s = await synced({ 'A/one.txt': '1', 'A/two.txt': '2', 'A/three.txt': '3', 'B/moved.txt': 'm', 'C/keep.txt': 'k' });
        const looks = spyOn(s.engine as any, 'readUnrecordedItems');
        for (const name of ['one', 'two', 'three']) await rm(s.at(`A/${name}.txt`));
        await s.reported('A/one.txt', 'A/two.txt', 'A/three.txt');
        expect(looks).toHaveBeenCalledTimes(1);

        // Moved after that look: its report comes after the look started, so a look of its own finds where it went
        const uid = s.d.uid('B/moved.txt');
        await rename(s.at('B/moved.txt'), s.at('C/moved.txt'));
        await s.reported('B/moved.txt');
        expect(looks).toHaveBeenCalledTimes(2);
        await s.settled();

        expect(s.cloudPathOf(uid)).toBe('C/moved.txt');
        expect(s.d.calls.trashed.flat().sort()).toEqual(['A/one.txt', 'A/three.txt', 'A/two.txt'].map((rel) => s.d.uid(rel)).sort());
        expect(s.d.calls.uploads).toEqual([]);
    });
});
