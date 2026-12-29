import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdtemp, readFile, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { NodeType } from '@protontech/drive-sdk';

import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';
import { makeMockNode } from './helpers/mockNodes';

// A file deleted on this computer that another computer changed since this one last synced it is not taken to the
// Proton Drive trash: the change made elsewhere wins over the delete (when unsure, keep both). A single file comes back
// here, changed; in a folder deleted here, it stays in Proton Drive with what never was on this computer.
describe('a file deleted here and changed elsewhere', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-keep-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: path.join(tempDir, 'ProtonDrive'), notificationsEnabled: false });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    async function synced() {
        const d = makeMockDrive();
        d.add('A/a.txt', 'a');
        d.add('A/b.txt', 'b');
        d.add('top.txt', 'top');
        const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
            ...uploadAtOnce,
            moveToDesktopTrash: async () => false,
        });
        engines.push(engine);
        engine.availability.setPin(d.root.uid, 'pinned', false);
        await engine.reconcileNow();
        await engine.reconcileNow();
        for (const list of Object.values(d.calls)) list.length = 0;
        const root = stateDb.getSettings().syncDir;
        const at = (rel: string) => path.join(root, rel);
        const exists = (rel: string) => stat(at(rel)).then(() => true, () => false);
        // A new version of a file in Proton Drive, made on another computer
        const editRemote = (relPath: string, content: string) => {
            const old = d.nodes.get(d.uid(relPath))!;
            const node = makeMockNode({ uid: old.uid, parentUid: old.parentUid, nameStr: d.nameOf(old), type: NodeType.File, content });
            (node as any).activeRevision = { ...node.activeRevision!, uid: `${old.uid}~rev2` };
            d.nodes.set(node.uid, node);
        };
        const settle = async () => {
            const e = engine as any;
            for (let i = 0; i < 400 && (e.quickAfterPass.size > 0 || !e.idleForMove()); i++) await Bun.sleep(5);
        };
        const activity = () => stateDb.listActivity(200).map((a) => a.details);
        return { ...d, engine, at, exists, editRemote, settle, activity };
    }

    test('one a pass finds deleted comes back here, changed, and is not trashed', async () => {
        const d = await synced();
        await rm(d.at('top.txt'));
        d.editRemote('top.txt', 'edited elsewhere');
        await d.engine.reconcileNow();
        await d.settle();
        expect(d.calls.trashed).toEqual([]);
        expect(await readFile(d.at('top.txt'), 'utf8')).toBe('edited elsewhere');
        expect(stateDb.getItemByPath('top.txt')?.syncStatus).toBe('synced');
        expect(d.activity().some((a) => a.includes('changed elsewhere'))).toBe(true);
    });

    test('one in a folder a pass walks comes back here too', async () => {
        const d = await synced();
        await rm(d.at('A/a.txt'));
        d.editRemote('A/a.txt', 'edited elsewhere');
        await d.engine.reconcileNow();
        await d.settle();
        expect(d.calls.trashed).toEqual([]);
        expect(await readFile(d.at('A/a.txt'), 'utf8')).toBe('edited elsewhere');
    });

    test('one the watcher reports deleted comes back here, changed', async () => {
        const d = await synced();
        await rm(d.at('top.txt'));
        d.editRemote('top.txt', 'edited elsewhere');
        await (d.engine as any).handleLocalFileChange('top.txt');
        await d.settle();
        expect(d.calls.trashed).toEqual([]);
        expect(await readFile(d.at('top.txt'), 'utf8')).toBe('edited elsewhere');
    });

    test('one not changed elsewhere is trashed, as before', async () => {
        const d = await synced();
        await rm(d.at('top.txt'));
        await d.engine.reconcileNow();
        await d.settle();
        expect(d.calls.trashed).toEqual([[d.uid('top.txt')]]);
        expect(await d.exists('top.txt')).toBe(false);
    });

    // A file deleted here costs one look at Proton Drive before it is trashed: the look that checks it is still where it
    // was is the one that tells whether it was changed elsewhere since
    function countGetNode(d: Awaited<ReturnType<typeof synced>>, uid: string): () => number {
        const getNode = d.sdk.getNode.bind(d.sdk);
        let count = 0;
        (d.sdk as any).getNode = async (asked: string) => {
            if (asked === uid) count++;
            return getNode(asked);
        };
        return () => count;
    }

    test('one a pass finds deleted is asked for once before it is trashed', async () => {
        const d = await synced();
        await rm(d.at('top.txt'));
        const asked = countGetNode(d, d.uid('top.txt'));
        await d.engine.reconcileNow();
        await d.settle();
        expect(d.calls.trashed).toEqual([[d.uid('top.txt')]]);
        expect(asked()).toBe(1);
    });

    test('one the watcher reports deleted is asked for once before it is trashed', async () => {
        const d = await synced();
        await rm(d.at('top.txt'));
        const asked = countGetNode(d, d.uid('top.txt'));
        await (d.engine as any).handleLocalFileChange('top.txt');
        await d.settle();
        expect(d.calls.trashed).toEqual([[d.uid('top.txt')]]);
        expect(asked()).toBe(1);
    });

    test('one confirmed deleted out of the pass\'s reach is asked for once before it is trashed', async () => {
        const d = await synced();
        await rm(d.at('top.txt'));
        const asked = countGetNode(d, d.uid('top.txt'));
        const e = d.engine as any;
        await e.trashConfirmedOutOfReach({ root: e.localRoot(), names: new Set(['top.txt']) });
        expect(d.calls.trashed).toEqual([[d.uid('top.txt')]]);
        expect(asked()).toBe(1);
    });

    test('one confirmed deleted out of reach and changed elsewhere is kept', async () => {
        const d = await synced();
        await rm(d.at('top.txt'));
        d.editRemote('top.txt', 'edited elsewhere');
        const e = d.engine as any;
        await e.trashConfirmedOutOfReach({ root: e.localRoot(), names: new Set(['top.txt']) });
        await d.settle();
        expect(d.calls.trashed).toEqual([]);
        expect(await readFile(d.at('top.txt'), 'utf8')).toBe('edited elsewhere');
    });

    test('in a folder deleted here, it stays in Proton Drive, and only the rest is trashed', async () => {
        const d = await synced();
        await rm(d.at('A'), { recursive: true });
        d.editRemote('A/a.txt', 'edited elsewhere');
        await d.engine.reconcileNow();
        await d.settle();
        expect(d.calls.trashed).toEqual([[d.uid('A/b.txt')]]);
        expect(d.nodes.get(d.uid('A/a.txt'))?.trashTime).toBeFalsy();
        expect(await d.exists('A')).toBe(false); // The folder stays online only, as with what never was here
    });
});
