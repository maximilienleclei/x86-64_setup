import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdtemp, readFile, rename, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { type DriveEvent, DriveEventType, type NodeEntity, NodeType } from '@protontech/drive-sdk';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';
import { makeMockNode } from './helpers/mockNodes';

// A full walk of a big drive takes an hour or more. What comes meanwhile doesn't wait for all of it: between two
// folders of the walk, the changes in Proton Drive that came in are synced each on its own, and the renames and moves
// made here are sent (see yieldToChanges)
describe('changes that come while a pass walks everything', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-walk-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: path.join(tempDir, 'ProtonDrive'), notificationsEnabled: false });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    // A drive of five folders, A to E, synced. The next pass's walk stops at the listing of B until `release`, and
    // `whenC` is called as it lists C (the folder after B)
    async function synced() {
        const d = makeMockDrive();
        d.add('A/a.txt', 'a');
        d.add('B/b.txt', 'b');
        d.add('C/c.txt', 'c');
        d.add('D/d.txt', 'd');
        d.add('E/e.txt', 'e');
        const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
            ...uploadAtOnce,
            moveToDesktopTrash: async () => false,
            listingsAhead: { count: 0 }, // Each folder listed as the walk gets to it
        });
        engines.push(engine);
        engine.availability.setPin(d.root.uid, 'pinned', false);
        await engine.start();
        await engine.reconcileNow();
        for (const list of Object.values(d.calls)) list.length = 0;
        const root = stateDb.getSettings().syncDir;
        const at = (rel: string) => path.join(root, rel);
        const exists = (rel: string) => stat(at(rel)).then(() => true, () => false);

        let gated = false;
        let release!: () => void;
        let atB!: () => void;
        const reachedB = new Promise<void>((resolve) => (atB = resolve));
        let whenC: () => Promise<void> | void = () => {};
        const iterate = (d.sdk as any).iterateFolderChildren;
        (d.sdk as any).iterateFolderChildren = async function* (parent: NodeEntity | string) {
            const uid = typeof parent === 'string' ? parent : parent.uid;
            if (gated && uid === d.uid('B')) {
                gated = false;
                const gate = new Promise<void>((resolve) => (release = resolve));
                atB();
                await gate;
            }
            if (uid === d.uid('C')) {
                await whenC();
            }
            yield* iterate(parent);
        };
        // A pass, held at B's listing: A is walked, C not yet. The pass is given in an object, or awaiting this would wait
        // for it
        const passHeldAtB = async () => {
            gated = true;
            const pass = engine.reconcileNow();
            await reachedB;
            return { pass };
        };
        const event = (relPath: string, eventId: string) => {
            const node = d.nodes.get(d.uid(relPath))!;
            return d.fire({
                type: DriveEventType.NodeCreated,
                nodeUid: node.uid,
                parentNodeUid: node.parentUid!,
                isTrashed: false,
                isShared: false,
                treeEventScopeId: 'scope-main',
                eventId,
            } as DriveEvent);
        };
        // A new version of a file in Proton Drive
        const editRemote = (relPath: string, content: string) => {
            const old = d.nodes.get(d.uid(relPath))!;
            const node = makeMockNode({ uid: old.uid, parentUid: old.parentUid, nameStr: d.nameOf(old), type: NodeType.File, content });
            (node as any).activeRevision = { ...node.activeRevision!, uid: `${old.uid}~rev2` };
            d.nodes.set(node.uid, node);
        };
        const moved = async (from: string, to: string) => {
            await rename(at(from), at(to));
            await Promise.all([from, to].map((rel) => (engine as any).handleLocalFileChange(rel)));
        };
        const settle = async () => {
            const e = engine as any;
            for (let i = 0; i < 400 && (e.quickAfterPass.size > 0 || !e.idleForMove()); i++) await Bun.sleep(5);
        };
        return {
            ...d,
            engine,
            at,
            exists,
            event,
            moved,
            editRemote,
            settle,
            passHeldAtB,
            // The next pass, however it starts, held at B's listing: resolves once it is there
            holdNextPassAtB: () => {
                gated = true;
                return reachedB;
            },
            release: () => release(),
            onC: (fn: () => Promise<void> | void) => (whenC = fn),
        };
    }

    test('a file added in Proton Drive comes down before the walk gets to the next folder', async () => {
        const d = await synced();
        let downloadedBeforeC = null as boolean | null;
        d.onC(async () => {
            downloadedBeforeC ??= await d.exists('A/new.txt');
        });
        const { pass } = await d.passHeldAtB();
        d.add('A/new.txt', 'new');
        await d.event('A/new.txt', 'evt-1');
        expect(await d.exists('A/new.txt')).toBe(false); // The walk is in B: it waits for B to be over
        d.release();
        await pass;
        await d.settle();
        expect(downloadedBeforeC).toBe(true);
        expect(await readFile(d.at('A/new.txt'), 'utf8')).toBe('new');
        expect(stateDb.getItemByPath('A/new.txt')?.syncStatus).toBe('synced');
    });

    test('a rename made here reaches Proton Drive before the walk gets to the next folder', async () => {
        const d = await synced();
        let renamedBeforeC = null as number | null;
        d.onC(() => {
            renamedBeforeC ??= d.calls.renamed.length;
        });
        const { pass } = await d.passHeldAtB();
        d.calls.renamed.length = 0;
        await d.moved('A/a.txt', 'A/renamed.txt');
        expect(d.calls.renamed).toEqual([]); // Not while the walk is in a folder
        d.release();
        await pass;
        await d.settle();
        expect(renamedBeforeC).toBe(1);
        expect(d.calls.renamed).toEqual([{ uid: d.uid('A/a.txt'), name: 'renamed.txt' }]);
    });

    test('a folder renamed here before the walk got to it is walked where it is now, and nothing comes back at its old place', async () => {
        const d = await synced();
        const { pass } = await d.passHeldAtB();
        await d.moved('C', 'Renamed');
        d.release();
        await pass;
        await d.settle();
        expect(d.calls.renamed).toContainEqual({ uid: d.uid('C'), name: 'Renamed' });
        expect(await d.exists('C')).toBe(false);
        expect(await readFile(d.at('Renamed/c.txt'), 'utf8')).toBe('c');
        expect(stateDb.getItemByPath('Renamed/c.txt')?.syncStatus).toBe('synced');
        expect(d.calls.trashed).toEqual([]);
        expect(d.calls.downloads).toEqual([]);
    });

    test('a file the walk found gone from here waits for the walk to be over when it changes in Proton Drive, and then comes back', async () => {
        const d = await synced();
        await rm(d.at('A/a.txt'));
        const { pass } = await d.passHeldAtB();
        // The walk found A/a.txt gone (A is before B): what that means is decided once it has walked everything, and the
        // change in Proton Drive isn't synced between two folders. Changed elsewhere since, it isn't trashed then, but
        // downloaded again (see keptForChangeElsewhere)
        d.editRemote('A/a.txt', 'edited');
        await d.event('A/a.txt', 'evt-1');
        d.release();
        await pass;
        await d.settle();
        expect(d.calls.trashed).toEqual([]);
        expect(await readFile(d.at('A/a.txt'), 'utf8')).toBe('edited');
    });

    test('a change that needs a pass is tried once between two folders, then waits for the pass to be over, as before', async () => {
        const d = await synced();
        stateDb.updateSettings({ ignorePatterns: ['Ignored'] });
        d.add('Ignored/x.txt', 'x');
        await d.engine.reconcileNow(); // The index has the ignored folder
        const e = d.engine as any;
        const tries: boolean[] = [];
        const syncOne = e.syncOneRemoteChange.bind(e);
        e.syncOneRemoteChange = (uid: string, parentUid: string, duringWalk?: boolean) => {
            tries.push(duringWalk === true);
            return syncOne(uid, parentUid, duringWalk);
        };
        const { pass } = await d.passHeldAtB();
        d.add('Ignored/y.txt', 'y');
        await d.event('Ignored/y.txt', 'evt-1'); // In an ignored folder: a pass decides (see syncOneRemoteChange)
        d.release();
        await pass;
        // Once while the walk was in B, and once between B and C; not again between C, D and E
        expect(tries.slice(0, 2)).toEqual([false, true]);
        expect(tries.filter((t) => t).length).toBe(1);
    });

    // An event that needs a pass started it and waited for all of it, and the next events with it: Proton Drive's events
    // came in one after another, so none came while a pass ran, an hour or more on a big drive, for the walk to sync
    // between two folders. The pass is started, and the events go on coming in
    test('an event that needs a full pass starts it without holding up the events after it', async () => {
        const d = await synced();
        const atB = d.holdNextPassAtB();
        const node = d.nodes.get(d.uid('A/a.txt'))!;
        // No folder given: a pass decides (see handleRemoteDriveEventNow)
        const first = d.fire({
            type: DriveEventType.NodeUpdated,
            nodeUid: node.uid,
            parentNodeUid: undefined,
            isTrashed: false,
            isShared: false,
            treeEventScopeId: 'scope-main',
            eventId: 'evt-1',
        } as unknown as DriveEvent);
        await atB;
        const done = await Promise.race([first.then(() => 'handled'), Bun.sleep(200).then(() => 'still waiting')]);
        expect(done).toBe('handled');
        // The next one comes in while the pass is in B, and is synced between B and C
        let downloadedBeforeC = null as boolean | null;
        d.onC(async () => {
            downloadedBeforeC ??= await d.exists('A/new.txt');
        });
        d.add('A/new.txt', 'new');
        await d.event('A/new.txt', 'evt-2');
        d.release();
        await d.settle();
        expect(downloadedBeforeC).toBe(true);
        expect(await readFile(d.at('A/new.txt'), 'utf8')).toBe('new');
    });
});
