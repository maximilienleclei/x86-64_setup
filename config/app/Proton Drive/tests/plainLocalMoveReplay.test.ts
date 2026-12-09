import { afterEach, beforeEach, describe, expect, setSystemTime, test } from 'bun:test';
import { mkdtemp, readFile, rename, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { ConnectionError } from '@protontech/drive-sdk';
import { APICodeError, APIHTTPError } from '@protontech/drive-sdk/internal/apiService/errors';

import { LOCAL_MOVE_IN_PROGRESS, ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { RemoteOpsJournal } from '../src/sync/remoteOps';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// A move or rename made in the sync folder is followed in Proton Drive through the journal of remote operations: the
// records move here at once, and the journal sends the change when Proton Drive can take it (see replayRemoteOps).
// These are about that replay: offline, after a restart, after several moves, when Proton Drive changed meanwhile or
// refuses, and a delete of a folder that holds what isn't on this computer.
describe('the replay of moves made in the sync folder', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;
    const engines: ProtonDriveSyncEngine[] = [];

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-replay-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir: path.join(tempDir, 'ProtonDrive'), notificationsEnabled: false });
    });

    afterEach(async () => {
        for (const engine of engines.splice(0)) await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    // A drive with these files, the folders in `pinned` (all by default) kept on this computer, synced, and the calls of
    // that first sync forgotten
    async function synced(files: Record<string, string>, opts: { pinned?: string[] } = {}) {
        const d = makeMockDrive();
        for (const [rel, content] of Object.entries(files)) d.add(rel, content);
        const make = () => {
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                ...uploadAtOnce,
                moveToDesktopTrash: async () => false,
            });
            engines.push(engine);
            return engine;
        };
        let engine = make();
        for (const rel of opts.pinned ?? ['']) {
            engine.availability.setPin(rel === '' ? d.root.uid : d.uid(rel), 'pinned', false);
        }
        await engine.reconcileNow();
        await engine.reconcileNow(); // records the folders made to hold what came down
        const root = stateDb.getSettings().syncDir;
        const clear = () => {
            d.calls.uploads.length = 0;
            d.calls.downloads.length = 0;
            d.calls.trashed.length = 0;
            d.calls.renamed.length = 0;
            d.calls.moved.length = 0;
        };
        clear();
        const at = (rel: string) => path.join(root, rel);
        const exists = (rel: string) => stat(at(rel)).then(() => true, () => false);
        const cloudPathOf = (uid: string): string | null => {
            const node = d.nodes.get(uid);
            if (!node) return null;
            if (node.parentUid === d.root.uid) return d.nameOf(node);
            const parent = cloudPathOf(node.parentUid!);
            return parent === null ? null : `${parent}/${d.nameOf(node)}`;
        };
        const journal = () => new RemoteOpsJournal(stateDb.connection).pending();
        const activity = () => stateDb.listActivity(200).map((a) => a.details);
        // A move on disk, then the watcher's reports of where it was and where it is now
        const moved = async (from: string, to: string) => {
            await rename(at(from), at(to));
            await Promise.all([from, to].map((rel) => (engine as any).handleLocalFileChange(rel)));
        };
        // Every record has its local item: a record without one reads as a delete, which trashes it in Proton Drive
        const everyRecordHasItsItem = async () => {
            for (const item of stateDb.getAllItems()) {
                expect({ path: item.localRelPath, exists: await exists(item.localRelPath) }).toEqual({ path: item.localRelPath, exists: true });
            }
        };
        return {
            d,
            get engine() {
                return engine;
            },
            // A start of the daemon after a crash: a new engine on the same database and drive
            restart: async () => {
                engines.splice(engines.indexOf(engine), 1);
                await engine.stop();
                engine = make();
                return engine;
            },
            root,
            at,
            exists,
            cloudPathOf,
            journal,
            activity,
            moved,
            everyRecordHasItsItem,
            clear,
        };
    }

    test('offline, a rename stays journalled, survives a restart, and reaches Proton Drive once when back online', async () => {
        // Something else at the top: with every top-level item gone, the files-missing hold is what holds
        const s = await synced({ 'Projects/a.txt': 'a', 'Projects/b.txt': 'b', 'Other/x.txt': 'x' }, { pinned: ['Projects/a.txt', 'Other'] });
        expect(await s.exists('Projects/b.txt')).toBe(false); // online-only
        s.d.down.add('renameNode');

        await s.moved('Projects', 'Work');
        await s.engine.replayRemoteOps();

        // Here and in what this computer knows of Proton Drive, it has its new name already
        expect(s.journal()).toMatchObject([{ kind: 'rename', nodeUid: s.d.uid('Projects'), toPath: 'Work' }]);
        expect(stateDb.getItemByPath('Work/a.txt')?.nodeUid).toBe(s.d.uid('Projects/a.txt'));
        expect(s.engine.remoteIndex.getByPath('Work/b.txt')?.uid).toBe(s.d.uid('Projects/b.txt'));
        expect(s.engine.availability.stateOf('Work/b.txt')).toBe('online-only');
        expect(s.d.calls.renamed).toEqual([]);
        // A pass meanwhile (listings work, the rename doesn't) moves nothing back
        await s.engine.reconcileNow();
        expect(await readFile(s.at('Work/a.txt'), 'utf8')).toBe('a');
        expect(await s.exists('Projects')).toBe(false);

        const restarted = await s.restart();
        expect(s.journal()).toHaveLength(1);
        s.d.down.clear();
        await restarted.replayRemoteOps();
        await restarted.reconcileNow();
        await restarted.replayRemoteOps();

        expect(s.d.calls.renamed).toEqual([{ uid: s.d.uid('Projects'), name: 'Work' }]);
        expect(s.cloudPathOf(s.d.uid('Projects/b.txt'))).toBe('Work/b.txt');
        expect(s.journal()).toEqual([]);
        expect(s.d.calls.uploads).toEqual([]);
        expect(s.d.calls.downloads).toEqual([]);
        expect(s.d.calls.trashed).toEqual([]);
        expect(restarted.availability.stateOf('Work/b.txt')).toBe('online-only');
        await s.everyRecordHasItsItem();
    });

    test('a move to another folder under a new name is a move of the node, then a rename', async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Other/x.txt': 'x' });
        const uid = s.d.uid('Docs/a.txt');
        await s.moved('Docs/a.txt', 'Other/b.txt');
        await s.engine.replayRemoteOps();

        expect(s.d.calls.moved).toEqual([{ uid, parentUid: s.d.uid('Other') }]);
        expect(s.d.calls.renamed).toEqual([{ uid, name: 'b.txt' }]);
        expect(s.cloudPathOf(uid)).toBe('Other/b.txt');
        expect(s.journal()).toEqual([]);
        await s.engine.reconcileNow();
        expect(s.d.calls.uploads).toEqual([]);
        expect(s.d.calls.trashed).toEqual([]);
    });

    test('moved twice before the first reached Proton Drive: one move to where it ends up', async () => {
        const s = await synced({ 'A/f.txt': 'f', 'B/keep.txt': 'b', 'C/keep.txt': 'c' });
        const uid = s.d.uid('A/f.txt');
        s.d.down.add('moveNodes');
        s.d.down.add('renameNode');
        await s.moved('A/f.txt', 'B/g.txt');
        await s.moved('B/g.txt', 'C/h.txt');
        await s.engine.replayRemoteOps();
        expect(s.cloudPathOf(uid)).toBe('A/f.txt'); // nothing reached Proton Drive yet
        expect(stateDb.getItemByPath('C/h.txt')?.nodeUid).toBe(uid);

        s.d.down.clear();
        await s.engine.replayRemoteOps();

        expect(s.cloudPathOf(uid)).toBe('C/h.txt');
        expect(s.d.calls.moved).toEqual([{ uid, parentUid: s.d.uid('C') }]);
        expect(s.d.calls.renamed).toEqual([{ uid, name: 'h.txt' }]);
        expect(s.journal()).toEqual([]);
        await s.engine.reconcileNow();
        expect(s.d.calls.uploads).toEqual([]);
        expect(s.d.calls.trashed).toEqual([]);
        await s.everyRecordHasItsItem();
    });

    test('a name taken in Proton Drive meanwhile gives the moved item a conflict name, the same here and there', async () => {
        const s = await synced({ 'Docs/a.txt': 'mine' });
        const uid = s.d.uid('Docs/a.txt');
        s.d.down.add('renameNode');
        await s.moved('Docs/a.txt', 'Docs/b.txt');
        await s.engine.replayRemoteOps();
        s.d.add('Docs/b.txt', 'theirs'); // made on the web meanwhile
        s.d.down.clear();

        await s.engine.reconcileNow();
        await s.engine.replayRemoteOps();

        const name = s.d.nameOf(s.d.nodes.get(uid)!);
        expect(name).toMatch(/^b \(conflict .+\)\.txt$/);
        expect(await readFile(s.at(`Docs/${name}`), 'utf8')).toBe('mine');
        expect(stateDb.getItemByPath(`Docs/${name}`)?.nodeUid).toBe(uid);
        expect(s.d.nodes.get(s.d.uid('Docs/b.txt'))?.content).toBe('theirs');
        expect(await readFile(s.at('Docs/b.txt'), 'utf8')).toBe('theirs');
        expect(s.activity().some((a) => a.includes(name))).toBe(true);
        expect(s.journal()).toEqual([]);
        expect(s.d.calls.trashed).toEqual([]);
        expect(s.d.calls.uploads).toEqual([]);
        await s.engine.reconcileNow();
        expect(s.d.calls.uploads).toEqual([]);
        await s.everyRecordHasItsItem();
    });

    describe('Proton Drive changed the item meanwhile', () => {
        test('trashed on the web before the rename landed: the local copy uploads again as new, nothing is lost', async () => {
            const s = await synced({ 'Docs/a.txt': 'a' });
            s.d.down.add('renameNode');
            await s.moved('Docs/a.txt', 'Docs/b.txt');
            await s.engine.replayRemoteOps();
            s.d.nodes.delete(s.d.uid('Docs/a.txt'));
            s.d.down.clear();

            await s.engine.reconcileNow();
            await s.engine.replayRemoteOps();
            await s.engine.reconcileNow();

            expect(s.journal()).toEqual([]);
            expect(s.d.calls.renamed).toEqual([]);
            expect(await readFile(s.at('Docs/b.txt'), 'utf8')).toBe('a');
            expect(s.d.calls.uploads).toEqual(['Docs/b.txt']);
            expect(stateDb.getItemByPath('Docs/b.txt')?.nodeUid).not.toBe(s.d.uid('Docs/a.txt'));
            expect(s.d.calls.trashed).toEqual([]);
            await s.everyRecordHasItsItem();
        });

        test('renamed on the web before the rename landed: the rename made here is what Proton Drive ends with', async () => {
            const s = await synced({ 'Docs/a.txt': 'a' });
            const uid = s.d.uid('Docs/a.txt');
            s.d.down.add('renameNode');
            await s.moved('Docs/a.txt', 'Docs/b.txt');
            await s.engine.replayRemoteOps();
            s.d.nodes.set(uid, { ...s.d.nodes.get(uid)!, name: { ok: true as const, value: 'web.txt' } });
            s.d.down.clear();

            await s.engine.replayRemoteOps();
            await s.engine.reconcileNow();
            await s.engine.replayRemoteOps();

            expect(s.cloudPathOf(uid)).toBe('Docs/b.txt');
            expect(stateDb.getItemByPath('Docs/b.txt')?.nodeUid).toBe(uid);
            expect(await readFile(s.at('Docs/b.txt'), 'utf8')).toBe('a');
            expect(await s.exists('Docs/web.txt')).toBe(false);
            expect(s.journal()).toEqual([]);
            expect(s.d.calls.uploads).toEqual([]);
            expect(s.d.calls.trashed).toEqual([]);
            await s.everyRecordHasItsItem();
        });

        test('moved to another folder on the web before the move landed: the move made here is what Proton Drive ends with', async () => {
            const s = await synced({ 'A/f.txt': 'f', 'B/keep.txt': 'b', 'Web/keep.txt': 'w' });
            const uid = s.d.uid('A/f.txt');
            s.d.down.add('moveNodes');
            await s.moved('A/f.txt', 'B/f.txt');
            await s.engine.replayRemoteOps();
            s.d.nodes.set(uid, { ...s.d.nodes.get(uid)!, parentUid: s.d.uid('Web') });
            s.d.down.clear();

            await s.engine.replayRemoteOps();
            await s.engine.reconcileNow();
            await s.engine.replayRemoteOps();
            await s.engine.reconcileNow();

            expect(s.d.calls.moved).toEqual([{ uid, parentUid: s.d.uid('B') }]);
            expect(s.cloudPathOf(uid)).toBe('B/f.txt');
            expect(await readFile(s.at('B/f.txt'), 'utf8')).toBe('f');
            expect(await s.exists('Web/f.txt')).toBe(false);
            expect(stateDb.getItemByPath('B/f.txt')?.nodeUid).toBe(uid);
            expect(s.journal()).toEqual([]);
            expect(s.d.calls.uploads).toEqual([]);
            expect(s.d.calls.trashed).toEqual([]);
            await s.everyRecordHasItsItem();
        });
    });

    // #39: a refusal the SDK doesn't map never stalls the journal
    describe('a move Proton Drive refuses', () => {
        const refusing = async (error: () => Error) => {
            const s = await synced({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' });
            const rename0 = (s.d.sdk as any).renameNode;
            let refusals = 0;
            (s.d.sdk as any).renameNode = async (uid: string, name: string) => {
                if (uid === s.d.uid('Docs/a.txt')) {
                    refusals += 1;
                    throw error();
                }
                return rename0(uid, name);
            };
            await s.moved('Docs/a.txt', 'Docs/a2.txt');
            await s.moved('Docs/b.txt', 'Docs/b2.txt'); // later, and independent of it
            return { ...s, refusals: () => refusals };
        };

        for (const [kind, error] of [
            ['an HTTP 4xx', () => new APIHTTPError('Unprocessable Entity', 422)],
            ['an API code of the 2xxx validation family', () => new APICodeError('Operation not allowed', 2061)],
        ] as const) {
            test(`for good (${kind}): given up on after 3 tries, the user told once, later moves go on, and the file is back under its old name`, async () => {
                const s = await refusing(error);
                for (let i = 0; i < 6; i++) await s.engine.replayRemoteOps();

                expect(s.refusals()).toBe(3);
                expect(s.d.calls.renamed).toEqual([{ uid: s.d.uid('Docs/b.txt'), name: 'b2.txt' }]);
                expect(s.journal()).toEqual([]);
                expect(s.activity().filter((a) => a.includes('Docs/a2.txt') && a.includes('given up on'))).toHaveLength(1);

                // The sync after follows what Proton Drive has: the file is back under its old name here, nothing lost
                await s.engine.reconcileNow();
                await s.engine.reconcileNow();
                expect(await readFile(s.at('Docs/a.txt'), 'utf8')).toBe('a');
                expect(await s.exists('Docs/a2.txt')).toBe(false);
                expect(stateDb.getItemByPath('Docs/a.txt')?.nodeUid).toBe(s.d.uid('Docs/a.txt'));
                expect(s.d.calls.uploads).toEqual([]);
                expect(s.d.calls.trashed).toEqual([]);
                await s.everyRecordHasItsItem();
            });
        }

        test('for now (an HTTP 5xx, or offline): it stays journalled and is tried again, keeping the order', async () => {
            const s = await refusing(() => new APIHTTPError('Bad Gateway', 502));
            for (let i = 0; i < 6; i++) await s.engine.replayRemoteOps();

            expect(s.refusals()).toBeGreaterThanOrEqual(6); // never given up on
            expect(s.journal().map((op) => (op.kind === 'trash' ? op.path : op.toPath))).toEqual(['Docs/a2.txt', 'Docs/b2.txt']);
            expect(s.d.calls.renamed).toEqual([]);
            expect(s.activity().filter((a) => a.includes('given up on'))).toEqual([]);
        });

        // An API code outside the 2xxx family may be what a 5xx outage or an expired session answers with (the SDK keeps no
        // HTTP status with it): only a day of failing gives it up
        describe('with an API code outside the 2xxx family', () => {
            afterEach(() => setSystemTime());

            test('it is still tried after many tries and over an hour, keeping the order', async () => {
                let now = Date.parse('2026-11-02T08:00:00Z');
                setSystemTime(now);
                const s = await refusing(() => new APICodeError('Service unavailable', 503));
                for (let i = 0; i < 30; i++) {
                    now += 3 * 60_000;
                    setSystemTime(now);
                    await s.engine.replayRemoteOps();
                }

                expect(s.refusals()).toBeGreaterThanOrEqual(5); // with backoff, never given up on
                expect(s.journal().map((op) => (op.kind === 'trash' ? op.path : op.toPath))).toEqual(['Docs/a2.txt', 'Docs/b2.txt']);
                expect(s.d.calls.renamed).toEqual([]);
                expect(s.activity().filter((a) => a.includes('given up on'))).toEqual([]);
            });

            test('it is retried with backoff, not on every replay', async () => {
                setSystemTime(Date.parse('2026-11-02T08:00:00Z'));
                const s = await refusing(() => new APICodeError('Service unavailable', 503));
                for (let i = 0; i < 10; i++) await s.engine.replayRemoteOps(); // all at the same moment
                expect(s.refusals()).toBeLessThanOrEqual(3);
            });

            test('it is given up on after a day of failing, the user told once, and later moves go on', async () => {
                let now = Date.parse('2026-11-02T08:00:00Z');
                setSystemTime(now);
                const s = await refusing(() => new APICodeError('Unknown', 98765));
                for (let hour = 0; hour < 23; hour++) {
                    now += 60 * 60_000;
                    setSystemTime(now);
                    await s.engine.replayRemoteOps();
                }
                expect(s.journal()).toHaveLength(2);
                for (let i = 0; i < 3; i++) {
                    now += 60 * 60_000;
                    setSystemTime(now);
                    await s.engine.replayRemoteOps();
                }

                expect(s.journal()).toEqual([]);
                expect(s.d.calls.renamed).toEqual([{ uid: s.d.uid('Docs/b.txt'), name: 'b2.txt' }]);
                expect(s.activity().filter((a) => a.includes('Docs/a2.txt') && a.includes('given up on'))).toHaveLength(1);
                expect(s.d.calls.trashed).toEqual([]);
            });

            // The day counts only unmapped-code failures in a row, never time spent offline
            const refusingWith = async () => {
                let now = Date.parse('2026-11-02T08:00:00Z');
                setSystemTime(now);
                let next: () => Error = () => new ConnectionError('Network unreachable');
                const s = await refusing(() => next());
                return {
                    ...s,
                    answer: (error: () => Error) => (next = error),
                    after: (ms: number) => {
                        now += ms;
                        setSystemTime(now);
                    },
                };
            };

            test('two days offline, then one unmapped-code blip, gives nothing up', async () => {
                const s = await refusingWith();
                for (let hour = 0; hour < 48; hour++) {
                    s.after(60 * 60_000);
                    await s.engine.replayRemoteOps();
                }
                s.answer(() => new APICodeError('Service unavailable', 503));
                s.after(60_000);
                await s.engine.replayRemoteOps();

                expect(s.journal()).toHaveLength(2);
                expect(s.activity().filter((a) => a.includes('given up on'))).toEqual([]);
            });

            test('an unmapped code after other failures starts its day afresh', async () => {
                const s = await refusingWith();
                s.answer(() => new APICodeError('Service unavailable', 503));
                for (let hour = 0; hour < 20; hour++) {
                    s.after(60 * 60_000);
                    await s.engine.replayRemoteOps();
                }
                s.answer(() => new APIHTTPError('Bad Gateway', 502)); // a failure of another kind ends the run
                s.after(60 * 60_000);
                await s.engine.replayRemoteOps();
                s.answer(() => new APICodeError('Service unavailable', 503));
                for (let hour = 0; hour < 10; hour++) {
                    s.after(60 * 60_000);
                    await s.engine.replayRemoteOps();
                }

                expect(s.journal()).toHaveLength(2);
                expect(s.activity().filter((a) => a.includes('given up on'))).toEqual([]);
            });

            test('a day with fewer than 5 unmapped-code tries gives nothing up yet; the 5th does', async () => {
                const s = await refusingWith();
                s.answer(() => new APICodeError('Unknown', 98765));
                s.after(60_000);
                await s.engine.replayRemoteOps(); // 1st
                s.after(25 * 60 * 60_000); // asleep for a day
                await s.engine.replayRemoteOps(); // 2nd
                s.after(2 * 60 * 60_000);
                await s.engine.replayRemoteOps(); // 3rd
                s.after(2 * 60 * 60_000);
                await s.engine.replayRemoteOps(); // 4th
                expect(s.journal()).toHaveLength(2);

                s.after(2 * 60 * 60_000);
                await s.engine.replayRemoteOps(); // 5th

                expect(s.journal()).toEqual([]);
                expect(s.d.calls.renamed).toEqual([{ uid: s.d.uid('Docs/b.txt'), name: 'b2.txt' }]);
                expect(s.activity().filter((a) => a.includes('Docs/a2.txt') && a.includes('given up on'))).toHaveLength(1);
            });
        });

        test('a session that expired (an HTTP 401) is never given up on quickly', async () => {
            const s = await refusing(() => new APIHTTPError('Unauthorized', 401));
            for (let i = 0; i < 12; i++) await s.engine.replayRemoteOps();

            expect(s.journal()).toHaveLength(2);
            expect(s.d.calls.renamed).toEqual([]);
            expect(s.activity().filter((a) => a.includes('given up on'))).toEqual([]);
        });
    });

    test('a folder deleted here that holds what is only in Proton Drive: only what was downloaded is taken for deleted', async () => {
        const s = await synced({ 'Mixed/here.txt': 'h', 'Mixed/cloud.txt': 'c', 'Mixed/Sub/deep.txt': 'd', 'Keep/k.txt': 'k' }, {
            pinned: ['Mixed/here.txt', 'Keep'],
        });
        expect(await s.exists('Mixed/cloud.txt')).toBe(false); // online-only
        expect(await s.exists('Mixed/Sub')).toBe(false);

        await rm(s.at('Mixed'), { recursive: true });
        await (s.engine as any).handleLocalFileChange('Mixed');
        await s.engine.replayRemoteOps();
        await s.engine.reconcileNow();
        await s.engine.replayRemoteOps();

        expect(s.d.calls.trashed.flat()).toEqual([s.d.uid('Mixed/here.txt')]);
        expect(s.d.nodes.has(s.d.uid('Mixed'))).toBe(true);
        expect(s.d.nodes.has(s.d.uid('Mixed/cloud.txt'))).toBe(true);
        expect(s.d.nodes.has(s.d.uid('Mixed/Sub/deep.txt'))).toBe(true);
        expect(s.d.calls.uploads).toEqual([]);
        expect(s.d.calls.downloads).toEqual([]);
        await s.everyRecordHasItsItem();
    });

    // The file system step of a local move the replay makes (a conflict name, say) comes after its records and journal:
    // a crash between the two leaves records at the new path with the item at the old one. The next start finishes it
    test('a crash between the records of a local move and the move on disk is finished at the next start, and nothing is trashed', async () => {
        const s = await synced({ 'Docs/a.txt': 'a', 'Other/x.txt': 'x' });
        const uid = s.d.uid('Docs/a.txt');
        s.d.down.add('renameNode');
        await s.moved('Docs/a.txt', 'Docs/b.txt');
        await rename(s.at('Docs/b.txt'), s.at('Docs/a.txt'));
        stateDb.setMeta(LOCAL_MOVE_IN_PROGRESS, JSON.stringify({ from: 'Docs/a.txt', to: 'Docs/b.txt', replace: false }));
        s.d.down.clear();

        const restarted = await s.restart();
        await restarted.reconcileNow();
        await restarted.replayRemoteOps();
        await restarted.reconcileNow();

        expect(await readFile(s.at('Docs/b.txt'), 'utf8')).toBe('a');
        expect(await s.exists('Docs/a.txt')).toBe(false);
        expect(s.d.calls.renamed).toEqual([{ uid, name: 'b.txt' }]);
        expect(s.d.calls.trashed).toEqual([]);
        expect(s.d.calls.uploads).toEqual([]);
        expect(stateDb.getMeta(LOCAL_MOVE_IN_PROGRESS)).toBeNull();
        await s.everyRecordHasItsItem();
    });
});
