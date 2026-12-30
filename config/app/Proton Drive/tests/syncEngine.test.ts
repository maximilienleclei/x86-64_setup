import { afterAll, afterEach, beforeEach, describe, expect, setSystemTime, spyOn, test } from 'bun:test';
import { appendFileSync, lstatSync, utimesSync, writeFileSync } from 'node:fs';
import { chmod, cp, mkdir, mkdtemp, readdir, readFile, rename, rm, stat, symlink, utimes, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import {
    AbortError,
    ConnectionError,
    type DriveEvent,
    DriveEventType,
    type NodeEntity,
    NodeType,
    type ProtonDriveClient,
    RateLimitedError,
    ValidationError,
} from '@protontech/drive-sdk';

import * as notifications from '../src/linux/notifications';
import type { Manager as EventsManager } from '../src/sdk/events/manager';
import * as fileOpsModule from '../src/sdk/fileOps';
import * as fsPromises from 'node:fs/promises';
import * as localMoveModule from '../src/sync/localMove';
import { computeLocalFileSha1, detectMediaType, THIRD_PARTY_DISCLOSURE } from '../src/sdk/fileOps';
import { PIN_ROOT_ON_FIRST_SYNC } from '../src/sync/availabilityMigration';
import { entryFromNode } from '../src/sync/remoteIndex';
import { startControlServer } from '../src/daemon/controlServer';
import { createLocalConflictCopy, formatConflictFileName, formatNotFullyWrittenName } from '../src/sync/conflictResolver';
import { DriveOpError } from '../src/sync/driveOps';
import { matchesIgnorePatterns } from '../src/sync/localWatcher';
import {
    type AvailabilityResult,
    FILES_HOLD,
    filesMissingMessage,
    FULL_PASS_HOUR,
    lastFullPassHour,
    LOCAL_MOVE_IN_PROGRESS,
    LOCAL_RESERVE_BYTES,
    missingPlace,
    ProtonDriveSyncEngine,
    STATUS_STATS_MAX_AGE_MS,
} from '../src/sync/syncEngine';
import { SYNC_DIR_MOVING } from '../src/sync/folderMove';
import { RemoteOpsJournal } from '../src/sync/remoteOps';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { APICodeError, APIHTTPError } from '@protontech/drive-sdk/internal/apiService/errors';
import { localFiles } from './helpers/localFiles';
import { makeMockDrive } from './helpers/mockDrive';
import { makeMockNode } from './helpers/mockNodes';
import { uploadAtOnce } from './helpers/engineOptions';
import { passOver } from './helpers/passOver';

// What an engine can be given beyond its SDK, events, auth, database and logger
type EngineOptions = NonNullable<ConstructorParameters<typeof ProtonDriveSyncEngine>[5]>;

// Every engine a test starts is stopped before the test's database closes and its folder goes, so no watcher of it
// outlives them (its events would read a closed database). A test that stops its engine itself is not affected.
const startedEngines = new Set<ProtonDriveSyncEngine>();
const unwrappedStart = ProtonDriveSyncEngine.prototype.start;
ProtonDriveSyncEngine.prototype.start = function (this: ProtonDriveSyncEngine, ...args: Parameters<ProtonDriveSyncEngine['start']>) {
    startedEngines.add(this);
    return unwrappedStart.apply(this, args);
};
afterAll(() => {
    ProtonDriveSyncEngine.prototype.start = unwrappedStart;
});
async function stopStartedEngines(): Promise<void> {
    for (const engine of startedEngines) {
        await engine.stop();
    }
    startedEngines.clear();
}

describe('Proton Drive Ubuntu Sync Suite', () => {
    let tempDir: string;
    let stateDb: SyncStateDatabase;

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-test-'));
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({
            syncDir: path.join(tempDir, 'ProtonDrive'),
            notificationsEnabled: false,
        });
    });

    afterEach(async () => {
        await stopStartedEngines();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    test('includes required Proton third-party disclosure', () => {
        expect(THIRD_PARTY_DISCLOSURE).toBe('This is a third-party application not officially supported by Proton.');
    });

    test('computes SHA1 and detects media types accurately', async () => {
        const sampleFile = path.join(tempDir, 'hello.md');
        await writeFile(sampleFile, '# Hello Proton Drive Ubuntu\n');
        const sha1 = await computeLocalFileSha1(sampleFile);
        expect(sha1).toHaveLength(40);
        expect(detectMediaType(sampleFile)).toBe('text/markdown');
    });

    test('matches ignore patterns', () => {
        const patterns = ['.git', 'node_modules', '*.tmp'];

        expect(matchesIgnorePatterns('.git/config', patterns)).toBe(true);
        expect(matchesIgnorePatterns('project/node_modules/pkg/index.js', patterns)).toBe(true);
        expect(matchesIgnorePatterns('notes/draft.tmp', patterns)).toBe(true);
        expect(matchesIgnorePatterns('Documents/report.pdf', patterns)).toBe(false);
    });

    test('formats conflict filenames and creates conflict copies', async () => {
        const formatted = formatConflictFileName('budget.xlsx', new Date('2026-10-20T12:30:45Z'), 'ubuntu-laptop');
        expect(formatted).toContain('budget (conflict ');
        expect(formatted.endsWith('ubuntu-laptop).xlsx')).toBe(true);

        const origPath = path.join(tempDir, 'notes.txt');
        await writeFile(origPath, 'local version');
        const copyPath = await createLocalConflictCopy(origPath);
        expect(await readFile(copyPath, 'utf8')).toBe('local version');
    });

    // #300: what Put back keeps a cut-short file under, beside Proton Drive's version
    test('formats the name of a file not fully written as a conflict copy is named, within 255 bytes', () => {
        const when = new Date(2026, 10, 16, 9, 5, 7);
        expect(formatNotFullyWrittenName('report.pdf', when, 'my laptop!')).toBe('report (not fully written 2026-11-16 09-05-07 mylaptop).pdf');
        expect(formatNotFullyWrittenName('report.pdf', when, 'host', 2)).toBe('report (not fully written 2026-11-16 09-05-07 host)-2.pdf');
        expect(formatNotFullyWrittenName('.bashrc', when, 'host')).toBe('.bashrc (not fully written 2026-11-16 09-05-07 host)');
        expect(formatNotFullyWrittenName('Makefile', when, 'host')).toBe('Makefile (not fully written 2026-11-16 09-05-07 host)');
        // A name near the limit: its stem shortened, by whole characters, the mark and the extension kept
        for (const long of [`${'a'.repeat(250)}.txt`, `${'é'.repeat(125)}.txt`, `${'😀'.repeat(62)}.txt`]) {
            const name = formatNotFullyWrittenName(long, when, 'host', 12);
            expect(Buffer.byteLength(name)).toBeLessThanOrEqual(255);
            expect(name.endsWith(' (not fully written 2026-11-16 09-05-07 host)-12.txt')).toBe(true);
            expect(long.startsWith(name.slice(0, name.indexOf(' (not fully')))).toBe(true);
        }
        // An extension too long to keep counts as part of the stem
        const longExt = formatNotFullyWrittenName(`a.${'x'.repeat(240)}`, when, 'host');
        expect(Buffer.byteLength(longExt)).toBeLessThanOrEqual(255);
        expect(longExt.endsWith(' (not fully written 2026-11-16 09-05-07 host)')).toBe(true);
    });

    // #330: conflict copy names must also stay within Linux's 255-byte NAME_MAX
    test('trims long conflict copy names within 255 bytes while keeping the mark, extension, and clash suffix', async () => {
        const when = new Date(2026, 10, 16, 9, 5, 7);
        for (const long of [`${'a'.repeat(246)}.txt`, `${'é'.repeat(123)}.txt`, `${'😀'.repeat(61)}.txt`]) {
            const name = formatConflictFileName(long, when, 'host', 12);
            expect(Buffer.byteLength(name)).toBeLessThanOrEqual(255);
            expect(name.endsWith(' (conflict 2026-11-16 09-05-07 host)-12.txt')).toBe(true);
            expect(long.startsWith(name.slice(0, name.indexOf(' (conflict')))).toBe(true);
        }
        const longExt = formatConflictFileName(`a.${'x'.repeat(240)}`, when, 'host');
        expect(Buffer.byteLength(longExt)).toBeLessThanOrEqual(255);
        expect(longExt.endsWith(' (conflict 2026-11-16 09-05-07 host)')).toBe(true);

        const longBase = `${'a'.repeat(246)}.txt`;
        const origPath = path.join(tempDir, longBase);
        await writeFile(origPath, 'v1');
        const firstCopy = await createLocalConflictCopy(origPath);
        const secondCopy = await createLocalConflictCopy(origPath);
        expect(Buffer.byteLength(path.basename(firstCopy))).toBeLessThanOrEqual(255);
        expect(Buffer.byteLength(path.basename(secondCopy))).toBeLessThanOrEqual(255);
        expect(secondCopy).not.toBe(firstCopy);
        expect(await readFile(firstCopy, 'utf8')).toBe('v1');
        expect(await readFile(secondCopy, 'utf8')).toBe('v1');
    });

    test('performs two-way sync: downloads remote files, uploads local files, and handles remote delete events', async () => {
        const remoteNodes = new Map<string, NodeEntity & { content?: string }>();
        const rootNode = makeMockNode({
            uid: 'vol~root',
            nameStr: 'root',
            type: NodeType.Folder,
        });
        remoteNodes.set(rootNode.uid, rootNode);

        const remoteDoc = makeMockNode({
            uid: 'vol~file1',
            parentUid: rootNode.uid,
            nameStr: 'welcome.txt',
            type: NodeType.File,
            content: 'Hello from Proton Drive Cloud!',
        });
        remoteNodes.set(remoteDoc.uid, remoteDoc);

        let eventCallback: ((context: 'drive' | 'photos', event: DriveEvent) => Promise<void>) | null = null;

        const mockEventsManager = {
            addEventListener: (cb: (context: 'drive' | 'photos', event: DriveEvent) => Promise<void>) => {
                eventCallback = cb;
                return () => {
                    eventCallback = null;
                };
            },
            subscribeDriveScope: async () => {},
        } as unknown as EventsManager;

        let nextId = 2;
        const mockSdk = {
            getMyFilesRootFolder: async () => rootNode,
            getNode: async (uid: string) => {
                const found = remoteNodes.get(uid);
                if (!found) throw new ValidationError('Item not found');
                return found;
            },
            iterateFolderChildren: async function* (parent: NodeEntity | string) {
                const parentUid = typeof parent === 'string' ? parent : parent.uid;
                for (const node of remoteNodes.values()) {
                    if (node.uid !== rootNode.uid && node.parentUid === parentUid) {
                        yield node;
                    }
                }
            },
            createFolder: async (parent: NodeEntity | string, name: string) => {
                const parentUid = typeof parent === 'string' ? parent : parent.uid;
                const uid = `vol~folder${nextId++}`;
                const folder = makeMockNode({ uid, parentUid, nameStr: name, type: NodeType.Folder });
                remoteNodes.set(uid, folder);
                return folder;
            },
            getFileRevisionDownloader: async (revisionUid: string) => {
                const nodeUid = revisionUid.replace(/~rev\d+$/, '');
                const node = remoteNodes.get(nodeUid);
                const bytes = Buffer.from(node?.content ?? '');
                return {
                    downloadToStream: (writable: WritableStream, onProgress?: (b: number) => void) => {
                        const writer = writable.getWriter();
                        const promise = (async () => {
                            await writer.write(bytes);
                            onProgress?.(bytes.length);
                        })();
                        return {
                            completion: () => promise,
                        };
                    },
                };
            },
            getFileUploader: async (parent: NodeEntity | string, name: string, metadata: { expectedSha1: string }) => {
                const parentUid = typeof parent === 'string' ? parent : parent.uid;
                return {
                    uploadFromStream: async (stream: ReadableStream<Uint8Array>) => {
                        const buf = Buffer.from(await new Response(stream).arrayBuffer());
                        const uid = `vol~file${nextId++}`;
                        const created = makeMockNode({
                            uid,
                            parentUid,
                            nameStr: name,
                            type: NodeType.File,
                            sha1: metadata.expectedSha1,
                            content: buf.toString('utf8'),
                        });
                        remoteNodes.set(uid, created);
                        return {
                            completion: async () => ({ nodeUid: uid }),
                        };
                    },
                };
            },
            trashNodes: async function* (nodes: NodeEntity[]) {
                for (const n of nodes) {
                    remoteNodes.delete(n.uid);
                    yield { uid: n.uid, ok: true as const };
                }
            },
        } as unknown as ProtonDriveClient;

        const mockLogger = {
            debug: () => {},
            info: () => {},
            warn: () => {},
            error: () => {},
        };

        const syncDir = stateDb.getSettings().syncDir;
        const engine = new ProtonDriveSyncEngine(
            mockSdk,
            mockEventsManager,
            { isLoggedIn: () => true },
            stateDb,
            mockLogger, uploadAtOnce,
        );

        // Only pinned items come to this computer; pinning the root brings everything
        engine.availability.setPin(rootNode.uid, 'pinned', false);
        await engine.start();

        // 1. Verify remote `welcome.txt` was downloaded to local syncDir
        const localWelcomePath = path.join(syncDir, 'welcome.txt');
        expect(await readFile(localWelcomePath, 'utf8')).toBe('Hello from Proton Drive Cloud!');

        // 2. Create a new local file and reconcile -> verify it uploads to remote
        const localNotesPath = path.join(syncDir, 'ubuntu-notes.txt');
        await writeFile(localNotesPath, 'Created on Ubuntu Linux');
        await engine.reconcileNow();

        const uploadedNode = Array.from(remoteNodes.values()).find(
            (n) => n.name.ok && n.name.value === 'ubuntu-notes.txt',
        );
        expect(uploadedNode).toBeDefined();
        expect(uploadedNode?.content).toBe('Created on Ubuntu Linux');

        // 3. Simulate real-time remote NodeDeleted event from Proton Drive SDK
        expect(eventCallback).not.toBeNull();
        await eventCallback!('drive', {
            type: DriveEventType.NodeDeleted,
            nodeUid: remoteDoc.uid,
            parentNodeUid: rootNode.uid,
            treeEventScopeId: 'scope-main',
            eventId: 'evt-100',
        });

        const welcomeExistsAfterDelete = await stat(localWelcomePath)
            .then(() => true)
            .catch(() => false);
        expect(welcomeExistsAfterDelete).toBe(false);

        await engine.stop();
    });

    // A daemon started signed out, given a session later (read in once `proton_drive auth login` saved it): stopped
    // and started again as after a sign-in, its engine syncs as after a restart
    test('an engine started signed out syncs once started again with a session', async () => {
        const drive = makeMockDrive();
        drive.add('Cloud.txt', 'from the cloud');
        let signedIn = false;
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => signedIn }, stateDb, drive.logger, uploadAtOnce);
        await engine.start();
        expect(engine.getStatus().state).toBe('unauthenticated');
        signedIn = true;
        await engine.stop();
        await engine.start();
        expect(engine.getStatus().state).toBe('idle');
        expect(engine.getStatus().lastSyncAt).not.toBeNull();
        expect(engine.remoteIndex.getByPath('Cloud.txt')).not.toBeNull(); // Proton Drive was listed
    });

    // The status is asked for every 2 s by the tray: its counts over all the records are worked out at most every
    // STATUS_STATS_MAX_AGE_MS, so a big sync isn't slowed by them nor the status by a big sync
    test('the status counts the records at most every few seconds', () => {
        const drive = makeMockDrive();
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
        const counted = spyOn(stateDb, 'getSummaryStats');
        const start = Date.now();
        try {
            setSystemTime(new Date(start));
            expect(engine.getStatus().stats.totalFiles).toBe(0);
            stateDb.upsertItem({ localRelPath: 'a.txt', nodeUid: 'n1', parentNodeUid: null, type: 'file', localSha1: null, remoteSha1: null, localMtimeMs: 0, remoteMtimeMs: 0, size: 3, syncStatus: 'synced', lastError: null });
            setSystemTime(new Date(start + STATUS_STATS_MAX_AGE_MS - 1));
            expect(engine.getStatus().stats.totalFiles).toBe(0); // seconds stale at most
            expect(counted).toHaveBeenCalledTimes(1);
            setSystemTime(new Date(start + STATUS_STATS_MAX_AGE_MS));
            expect(engine.getStatus().stats).toMatchObject({ totalFiles: 1, totalBytes: 3 });
            expect(counted).toHaveBeenCalledTimes(2);
        } finally {
            setSystemTime();
            counted.mockRestore();
        }
    });

    // An engine stopped while its start is still under way never starts its watcher afterwards: its changes would be
    // handled by an engine that was told to stop, reading a database its owner may have closed
    test('a stop while the start is under way leaves the watcher off', async () => {
        const drive = makeMockDrive();
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
        const root = stateDb.getSettings().syncDir;
        await mkdir(root, { recursive: true });
        let release!: () => void;
        const gate = new Promise<void>((resolve) => (release = resolve));
        const realReaddir = fsPromises.readdir;
        const spy = spyOn(fsPromises, 'readdir').mockImplementation((async (p: any, o: any) => {
            if (p === root) await gate; // the start's look for staging files left behind
            return realReaddir(p, o);
        }) as any);
        try {
            const starting = engine.start();
            await engine.stop();
            release();
            await starting;
        } finally {
            spy.mockRestore();
        }
        const handled: string[] = [];
        spyOn(engine as any, 'handleLocalFileChange').mockImplementation(async (rel: any) => void handled.push(rel));
        await writeFile(path.join(root, 'after-stop.txt'), 'x');
        await new Promise((r) => setTimeout(r, 700));
        expect(handled).toEqual([]);
        expect((engine as any).watcher.running).toBe(false);
    });

    // #45: once every recorded top-level item is gone from the folder, that reads as the files missing, never as
    // deletes. A test of a genuine delete keeps another synced top-level file, so that what it deletes is a partial loss.
    const keepAnotherSyncedFile = async (add: (rel: string, content?: string) => NodeEntity) => {
        const node = add('Kept.txt', 'kept');
        const full = path.join(stateDb.getSettings().syncDir, 'Kept.txt');
        await mkdir(path.dirname(full), { recursive: true });
        await writeFile(full, 'kept');
        const st = await stat(full);
        const sha1 = await computeLocalFileSha1(full);
        stateDb.upsertItem({
            localRelPath: 'Kept.txt',
            nodeUid: node.uid,
            parentNodeUid: node.parentUid ?? null,
            type: 'file',
            localSha1: sha1,
            remoteSha1: sha1,
            localMtimeMs: st.mtimeMs,
            remoteMtimeMs: node.modificationTime.getTime(),
            size: st.size,
            syncStatus: 'synced',
            lastError: null,
        });
    };

    describe('remote index', () => {
        const setup = () => {
            const remoteNodes = new Map<string, NodeEntity & { content?: string }>();
            const rootNode = makeMockNode({ uid: 'vol~root', nameStr: 'root', type: NodeType.Folder });
            const archive = makeMockNode({ uid: 'vol~archive', parentUid: rootNode.uid, nameStr: 'Archive', type: NodeType.Folder });
            const year = makeMockNode({ uid: 'vol~year', parentUid: archive.uid, nameStr: '2025', type: NodeType.Folder });
            const tax = makeMockNode({ uid: 'vol~tax', parentUid: year.uid, nameStr: 'tax.pdf', type: NodeType.File, content: 'tax' });
            for (const n of [rootNode, archive, year, tax]) remoteNodes.set(n.uid, n);

            let eventCallback: ((context: 'drive' | 'photos', event: DriveEvent) => Promise<void>) | null = null;
            const mockEventsManager = {
                addEventListener: (cb: (context: 'drive' | 'photos', event: DriveEvent) => Promise<void>) => {
                    eventCallback = cb;
                    return () => {
                        eventCallback = null;
                    };
                },
                subscribeDriveScope: async () => {},
            } as unknown as EventsManager;
            const mockSdk = {
                getMyFilesRootFolder: async () => rootNode,
                getNode: async (uid: string) => {
                    const found = remoteNodes.get(uid);
                    if (!found) throw new ValidationError('Item not found');
                    return found;
                },
                iterateFolderChildren: async function* (parent: NodeEntity | string) {
                    const parentUid = typeof parent === 'string' ? parent : parent.uid;
                    for (const node of remoteNodes.values()) {
                        if (node.uid !== rootNode.uid && node.parentUid === parentUid) yield node;
                    }
                },
                getFileRevisionDownloader: async (revisionUid: string) => {
                    const node = remoteNodes.get(revisionUid.replace(/~rev\d+$/, ''));
                    const bytes = Buffer.from(node?.content ?? '');
                    return {
                        downloadToStream: (writable: WritableStream, onProgress?: (b: number) => void) => {
                            const writer = writable.getWriter();
                            const promise = (async () => {
                                await writer.write(bytes);
                                onProgress?.(bytes.length);
                            })();
                            return { completion: () => promise };
                        },
                    };
                },
                trashNodes: async function* (nodes: NodeEntity[]) {
                    for (const n of nodes) {
                        remoteNodes.delete(n.uid);
                        yield { uid: n.uid, ok: true as const };
                    }
                },
            } as unknown as ProtonDriveClient;
            const logger = { debug: () => {}, info: () => {}, warn: () => {}, error: () => {} };
            const engine = new ProtonDriveSyncEngine(mockSdk, mockEventsManager, { isLoggedIn: () => true }, stateDb, logger, uploadAtOnce);
            return { engine, remoteNodes, rootNode, archive, fire: (e: DriveEvent) => eventCallback!('drive', e) };
        };

        test('indexRemoteSubtree records a subtree without touching disk', async () => {
            const { engine, rootNode, archive } = setup();
            engine.remoteIndex.setRoot(rootNode.uid);
            engine.remoteIndex.replaceChildren(rootNode.uid, '', [entryFromNode(archive, '')!]);
            await (engine as any).indexRemoteSubtree(archive, 'Archive');

            expect(engine.remoteIndex.getByPath('Archive/2025/tax.pdf')).not.toBeNull();
            const archiveExists = await stat(path.join(stateDb.getSettings().syncDir, 'Archive'))
                .then(() => true)
                .catch(() => false);
            expect(archiveExists).toBe(false);
        });

        test('a remote rename moves the subtree in the index', async () => {
            const { engine, remoteNodes, archive } = setup();
            await engine.start();
            expect(engine.remoteIndex.getByPath('Archive/2025/tax.pdf')).not.toBeNull();

            remoteNodes.set(archive.uid, { ...archive, name: { ok: true, value: 'Old' } });
            await engine.reconcileNow();

            expect(engine.remoteIndex.getByPath('Old/2025/tax.pdf')).not.toBeNull();
            expect(engine.remoteIndex.getByPath('Archive')).toBeNull();
            await engine.stop();
        });

        test('a NodeDeleted event removes the subtree', async () => {
            const { engine, rootNode, archive, fire } = setup();
            await engine.start();
            expect(engine.remoteIndex.getByPath('Archive/2025/tax.pdf')).not.toBeNull();

            await fire({
                type: DriveEventType.NodeDeleted,
                nodeUid: archive.uid,
                parentNodeUid: rootNode.uid,
                treeEventScopeId: 'scope-main',
                eventId: 'evt-200',
            });

            expect(engine.remoteIndex.getByPath('Archive/2025/tax.pdf')).toBeNull();
            expect(engine.remoteIndex.getByPath('Archive')).toBeNull();
            await engine.stop();
        });

        test('orphan rows followed by a rename onto their path do not break the reconcile', async () => {
            const { engine, remoteNodes, archive } = setup();
            await engine.start();
            // Orphans: rows whose parent folder row is missing, sitting where the renamed Archive will land
            for (const [uid, parentUid, relPath, type] of [
                ['orphan-dir', 'gone', 'Moved/2025', 'folder'],
                ['orphan-file', 'orphan-dir', 'Moved/2025/x', 'file'],
            ] as const) {
                engine.remoteIndex.upsert({ uid, parentUid, relPath, name: path.posix.basename(relPath), type, size: 0, mtimeMs: 0, sha1: null });
            }

            remoteNodes.set(archive.uid, { ...archive, name: { ok: true, value: 'Moved' } });
            await engine.reconcileNow();

            expect(engine.getStatus().state).not.toBe('error');
            await engine.stop();
        });

        const addDoc = (remoteNodes: Map<string, NodeEntity>, uid: string, parentUid: string, name: string, mediaType = 'application/vnd.proton.doc') => {
            const node = makeMockNode({ uid, parentUid, nameStr: name, type: NodeType.File });
            Object.assign(node, { mediaType });
            remoteNodes.set(uid, node);
            return node;
        };

        test('a locally deleted synced folder leaves no index entries once it is trashed', async () => {
            const { engine, remoteNodes, rootNode, archive } = setup();
            // Another top-level item stays, so the delete is a partial loss, never the files missing (#45)
            const kept = makeMockNode({ uid: 'vol~kept', parentUid: rootNode.uid, nameStr: 'Kept.txt', type: NodeType.File, content: 'kept' });
            remoteNodes.set(kept.uid, kept);
            engine.availability.setPin(rootNode.uid, 'pinned', false);
            await engine.start();
            expect(await readFile(path.join(stateDb.getSettings().syncDir, 'Kept.txt'), 'utf8')).toBe('kept');

            await rm(path.join(stateDb.getSettings().syncDir, 'Archive'), { recursive: true, force: true });
            await engine.reconcileNow();

            expect(remoteNodes.has(archive.uid)).toBe(false);
            expect(engine.remoteIndex.getByPath('Archive')).toBeNull();
            expect(engine.remoteIndex.getByPath('Archive/2025/tax.pdf')).toBeNull();
            await engine.stop();
        });
    });

    describe('availability', () => {
        const setup = () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            return { ...drive, engine, files: localFiles(stateDb) };
        };
        const local = (rel: string) => path.join(stateDb.getSettings().syncDir, rel);

        test('new remote files download only under a pin', async () => {
            const { engine, add, calls, files } = setup();
            const docs = add('Docs');
            add('Other');
            engine.availability.setPin(docs.uid, 'pinned', false);
            await engine.reconcileNow();
            add('Docs/new.txt', 'new');
            add('Other/x.txt', 'x');

            await engine.reconcileNow();

            expect(await readFile(local('Docs/new.txt'), 'utf8')).toBe('new');
            expect(await files.exists('Other')).toBe(false);
            expect(calls.downloads).toEqual(['Docs/new.txt']);
            expect(engine.remoteIndex.getByPath('Other')).not.toBeNull();
            // What is inside an online-only folder reaches the index on the next crawl, not on every pass (see
            // 'online-only crawl')
            expect(engine.remoteIndex.getByPath('Other/x.txt')).toBeNull();
        });

        test('pinning a deep folder creates online-only ancestors but not siblings', async () => {
            const { engine, add, calls, files } = setup();
            add('A/B/C/f.txt', 'deep');
            add('A/sibling.txt', 'beside');
            add('A/B/cousin.txt', 'beside too');
            await engine.reconcileNow();
            expect(calls.downloads).toEqual([]);

            engine.availability.setPin('vol~A/B/C', 'pinned', false);
            await engine.reconcileNow();

            expect(await readFile(local('A/B/C/f.txt'), 'utf8')).toBe('deep');
            expect(await files.exists('A/sibling.txt')).toBe(false);
            expect(await files.exists('A/B/cousin.txt')).toBe(false);
            expect(calls.downloads).toEqual(['A/B/C/f.txt']);
            expect(engine.availability.stateOf('A')).toBe('partial'); // A/B/C/f.txt is here, the rest isn't (#183)
            expect(engine.availability.stateOf('A/B/C')).toBe('pinned');
        });

        test('hiddenItems lists what is hidden from this computer by path, sorted, a pending hide as hiding', async () => {
            const { engine, add, root } = setup();
            add('welcome.txt', 'hello');
            add('Work/Secret/s.txt', 'secret');
            add('Archive/old.txt', 'old');
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();
            expect(engine.hiddenItems()).toEqual([]);

            engine.availability.setHide('vol~Work/Secret', 'pending');
            engine.availability.setHide('vol~Archive', 'hidden');

            expect(engine.hiddenItems()).toEqual([
                { path: 'Archive', state: 'hidden' },
                { path: 'Work/Secret', state: 'hiding' },
            ]);
        });

        test('hidden items are never downloaded or uploaded, until a file made here in one shows it again', async () => {
            const { engine, add, root, calls, files } = setup();
            add('welcome.txt', 'hello');
            add('Secret/s.txt', 'remote secret');
            engine.availability.setPin(root.uid, 'pinned', false);
            engine.availability.setHide('vol~Secret', 'hidden');
            await engine.start();
            await engine.reconcileNow();
            // Its changes are never reported as changes, nor handled as ones
            const watcher = (engine as any).watcher;
            expect(watcher.shouldIgnore('Secret/s.txt')).toBe(true);
            expect(watcher.shouldIgnore('welcome.txt')).toBe(false);
            expect(calls.downloads).toEqual(['welcome.txt']);
            expect(await files.exists('Secret/s.txt')).toBe(false);

            // A file made here in it shows it again (as ticking it in Choose files would), and uploads
            await files.writeLocal('Secret/x.txt', 'local secret');
            for (let i = 0; i < 120 && !calls.uploads.includes('Secret/x.txt'); i++) await Bun.sleep(25);
            expect(engine.availability.hiddenBy('Secret')).toBeNull();
            await engine.reconcileNow();
            await engine.stop();

            expect(calls.uploads).toEqual(['Secret/x.txt']);
            expect(calls.downloads).toEqual(['welcome.txt']); // what it held in Proton Drive stays online only
            expect(await files.exists('Secret/s.txt')).toBe(false);
        });

        // Photos with a.jpg downloaded (pinned on its own) and b.jpg … z.jpg online-only
        const partlyDownloaded = async () => {
            const drive = setup();
            for (const letter of 'abcdefghijklmnopqrstuvwxyz') {
                drive.add(`Photos/${letter}.jpg`, letter);
            }
            await drive.engine.reconcileNow();
            drive.engine.availability.setPin('vol~Photos/a.jpg', 'pinned', false);
            await drive.engine.reconcileNow();
            expect(drive.calls.downloads).toEqual(['Photos/a.jpg']);
            expect(drive.files.recordCount('Photos')).toBe(2); // the folder and a.jpg
            return drive;
        };

        test('deleting a partly downloaded folder trashes only what was local', async () => {
            const { engine, add, nodes, calls, files } = await partlyDownloaded();
            await keepAnotherSyncedFile(add);

            await rm(local('Photos'), { recursive: true });
            await engine.reconcileNow();

            expect(calls.trashed).toEqual([['vol~Photos/a.jpg']]);
            expect(nodes.has('vol~Photos')).toBe(true);
            expect(nodes.has('vol~Photos/b.jpg')).toBe(true);
            expect(files.recordCount('Photos')).toBe(0);
            // Left online-only: the next pass does not bring it back or trash anything more
            await engine.reconcileNow();
            expect(await files.exists('Photos')).toBe(false);
            expect(engine.availability.stateOf('Photos')).toBe('online-only');
            expect(calls.trashed).toHaveLength(1);
        });

        test('a partly downloaded folder deleted under the watcher also trashes only what was local', async () => {
            const { engine, add, nodes, calls, files } = await partlyDownloaded();
            await keepAnotherSyncedFile(add);

            await rm(local('Photos'), { recursive: true });
            await (engine as any).handleLocalFileChange('Photos');

            expect(calls.trashed).toEqual([['vol~Photos/a.jpg']]);
            expect(nodes.has('vol~Photos')).toBe(true);
            expect(files.recordCount('Photos')).toBe(0);
        });

        test('a deleted pinned folder holding something never downloaded is left online-only, not brought back', async () => {
            const { engine, add, nodes, calls, files } = setup();
            await keepAnotherSyncedFile(add);
            const aJpg = add('Photos/a.jpg', 'a');
            add('Photos/.DS_Store', 'matches an ignore pattern, so never downloaded');
            engine.availability.setPin('vol~Photos', 'pinned', false);
            await engine.reconcileNow();
            expect(calls.downloads).toEqual(['Photos/a.jpg']);

            await rm(local('Photos'), { recursive: true });
            await engine.reconcileNow();
            await engine.reconcileNow();

            expect(calls.trashed).toEqual([[aJpg.uid]]);
            expect(nodes.has('vol~Photos/.DS_Store')).toBe(true);
            expect(await files.exists('Photos')).toBe(false);
            expect(engine.availability.stateOf('Photos')).toBe('online-only');
        });

        test('deleting a folder never trashes a hidden or hiding folder inside it', async () => {
            const { engine, add, root, nodes, calls, files } = setup();
            await keepAnotherSyncedFile(add);
            add('Work/plan.txt', 'plan');
            add('Work/Secret/s.txt', 'secret');
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();
            // Hiding, still waiting on uploads: its local copy and records are all still here
            engine.availability.setHide('vol~Work/Secret', 'pending');

            await rm(local('Work'), { recursive: true });
            await engine.reconcileNow();

            expect(calls.trashed).toEqual([['vol~Work/plan.txt']]);
            expect(nodes.has('vol~Work/Secret/s.txt')).toBe(true);
            expect(files.recordCount('Work')).toBe(0);
        });

        test('deleting a folder that was replaced in the cloud by another of the same name trashes nothing', async () => {
            const { engine, add, root, nodes, calls, files } = setup();
            await keepAnotherSyncedFile(add);
            add('Photos/a.jpg', 'old');
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();
            // Another device replaces Photos with a new folder holding a new a.jpg
            nodes.delete('vol~Photos');
            nodes.delete('vol~Photos/a.jpg');
            const newer = makeMockNode({ uid: 'vol~newer', parentUid: root.uid, nameStr: 'Photos', type: NodeType.Folder });
            const newerA = makeMockNode({ uid: 'vol~newer-a', parentUid: newer.uid, nameStr: 'a.jpg', type: NodeType.File, content: 'new' });
            nodes.set(newer.uid, newer);
            nodes.set(newerA.uid, newerA);

            await rm(local('Photos'), { recursive: true });
            await engine.reconcileNow();

            expect(calls.trashed).toEqual([]);
            expect(nodes.has(newerA.uid)).toBe(true);
            expect(files.recordCount('Photos')).toBe(0);
        });

        test('deleting a file that was replaced in the cloud by another of the same name trashes nothing when the recorded one is gone', async () => {
            const { engine, add, root, nodes, calls, files } = setup();
            await keepAnotherSyncedFile(add);
            add('Report', 'v1');
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();
            await rm(local('Report'));
            // The recorded file is still in the cloud, but a Proton Doc of the same name now sits beside it
            const doc = makeMockNode({ uid: 'vol~ReportDoc', parentUid: root.uid, nameStr: 'Report', type: NodeType.File, content: 'doc' });
            Object.assign(doc, { mediaType: 'application/vnd.proton.doc' });
            nodes.delete('vol~Report');
            nodes.set(doc.uid, doc);

            await engine.reconcileNow();

            expect(calls.trashed).toEqual([]);
            expect(nodes.has(doc.uid)).toBe(true);
            expect(files.recordCount('Report')).toBe(0);
        });

        test('deleting a file replaced by a new upload trashes the recorded file when it is still there', async () => {
            const { engine, add, root, nodes, calls, files } = setup();
            await keepAnotherSyncedFile(add);
            add('Report', 'v1');
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();
            await rm(local('Report'));
            // Listed by name: only the newer upload; the recorded node is still reachable by its uid
            const newer = makeMockNode({ uid: 'vol~newer', parentUid: root.uid, nameStr: 'Report', type: NodeType.File, content: 'v2' });
            const old = nodes.get('vol~Report')!;
            nodes.set(newer.uid, newer);
            const realGet = (engine as any).sdk.getNode;
            (engine as any).sdk.getNode = async (uid: string) => (uid === 'vol~Report' ? old : realGet(uid));
            nodes.delete('vol~Report');

            await engine.reconcileNow();

            expect(calls.trashed).toEqual([['vol~Report']]);
            expect(nodes.has(newer.uid)).toBe(true);
            expect(files.recordCount('Report')).toBe(0);
        });

        test('a deleted folder is not trashed while its cloud contents cannot all be listed', async () => {
            const { engine, add, calls, failListing, warnings, files } = await partlyDownloaded();
            await keepAnotherSyncedFile(add);
            failListing.add('vol~Photos');

            await rm(local('Photos'), { recursive: true });
            await engine.reconcileNow();

            expect(calls.trashed).toEqual([]);
            expect(files.recordCount('Photos')).toBe(2); // kept, so the next pass tries again
            expect(engine.getStatus().state).not.toBe('error');
            expect(warnings.some((w) => w.includes('Not trashing Photos yet'))).toBe(true);

            failListing.clear();
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([['vol~Photos/a.jpg']]);
        });

        test('a folder that fails to list is logged and skipped, and the rest still syncs', async () => {
            const { engine, add, calls, failListing, warnings } = setup();
            add('Docs/d.txt', 'd');
            add('Other/deep/o.txt', 'o');
            add('Other/later/l.txt', 'l');
            add('Zebra/z.txt', 'z');
            engine.availability.setPin('vol~Docs', 'pinned', false);
            engine.availability.setPin('vol~Zebra', 'pinned', false);
            failListing.add('vol~Other/deep');

            await engine.reconcileNow();

            expect(engine.getStatus().state).not.toBe('error');
            expect(calls.downloads.sort()).toEqual(['Docs/d.txt', 'Zebra/z.txt']);
            expect(engine.remoteIndex.getByPath('Other/deep')).not.toBeNull();
            expect(engine.remoteIndex.getByPath('Other/later/l.txt')).not.toBeNull();
            expect(warnings.some((w) => w.includes('Could not list Other/deep'))).toBe(true);
        });

        test('an item whose record is dropped while a deletion is being worked out is not trashed', async () => {
            const { engine, calls } = await partlyDownloaded();
            await rm(local('Photos'), { recursive: true });
            // Free up space (say) drops a.jpg's record just after the deletion has read the records
            const getItemsUnder = stateDb.getItemsUnder.bind(stateDb);
            stateDb.getItemsUnder = (rel: string) => {
                const items = getItemsUnder(rel);
                stateDb.removeItemByPath('Photos/a.jpg');
                return items;
            };

            await engine.reconcileNow();

            expect(calls.trashed).toEqual([]);
        });

        test('the remote index crawl lists nothing while paused', async () => {
            const { engine, add, nodes } = setup();
            add('Other/x.txt', 'x');
            await engine.reconcileNow();
            engine.remoteIndex.replaceChildren('vol~Other', 'Other', []); // forget what the first crawl found
            stateDb.updateSettings({ paused: true });

            expect(await (engine as any).indexRemoteSubtree(nodes.get('vol~Other'), 'Other')).toBe(false);
            expect(engine.remoteIndex.getByPath('Other/x.txt')).toBeNull();
        });

        test('what was local in a partly downloaded folder goes to the trash in one call', async () => {
            const { engine, add, calls } = await partlyDownloaded();
            await keepAnotherSyncedFile(add);
            add('Photos/2024/x.jpg', 'x');
            add('Photos/2024/y.jpg', 'y');
            engine.availability.setPin('vol~Photos/c.jpg', 'pinned', false);
            engine.availability.setPin('vol~Photos/2024', 'pinned', false);
            await engine.reconcileNow();

            await rm(local('Photos'), { recursive: true });
            await engine.reconcileNow();

            // A subfolder that was wholly local goes as one item, with what is in it
            expect(calls.trashed).toEqual([['vol~Photos/2024', 'vol~Photos/a.jpg', 'vol~Photos/c.jpg']]);
        });

        test('a deleted folder that comes back while its cloud contents are listed is not trashed', async () => {
            const { engine, add, root, sdk, calls, files } = setup();
            add('Done/a.txt', 'a');
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();
            await rm(local('Done'), { recursive: true });
            // The user restores the folder just as the engine lists it to decide what to trash
            const iterate = sdk.iterateFolderChildren.bind(sdk);
            (sdk as any).iterateFolderChildren = async function* (parent: NodeEntity) {
                if (parent.uid === 'vol~Done') await files.writeLocal('Done/a.txt', 'a');
                yield* iterate(parent);
            };

            await engine.reconcileNow();

            expect(calls.trashed).toEqual([]);
        });

        test('a deleted file whose record is dropped while its cloud node is looked up is not trashed', async () => {
            const { engine, add, root, sdk, calls } = setup();
            add('note.txt', 'n');
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();
            await rm(local('note.txt'));
            // Free up space (say) drops the record while the watcher's handler waits on the network
            const getNode = sdk.getNode.bind(sdk);
            (sdk as any).getNode = async (uid: string) => {
                stateDb.removeItemByPath('note.txt');
                return getNode(uid);
            };

            await (engine as any).handleLocalFileChange('note.txt');

            expect(calls.trashed).toEqual([]);
        });

        // Proton Docs and Sheets are never downloaded and not in the remote index, but trashing a folder takes them along
        test('a deleted folder holding a Proton Doc keeps the doc in the cloud', async () => {
            const { engine, add, root, nodes, calls } = setup();
            await keepAnotherSyncedFile(add);
            add('Done/a.txt', 'a');
            Object.assign(add('Done/plan', 'doc'), { mediaType: 'application/vnd.proton.doc' });
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();
            expect(calls.downloads).toEqual(['Done/a.txt']);

            await rm(local('Done'), { recursive: true });
            await engine.reconcileNow();

            expect(calls.trashed).toEqual([['vol~Done/a.txt']]);
            expect(nodes.has('vol~Done/plan')).toBe(true);
        });

        test('a wholly downloaded subfolder holding a Proton Sheet is not trashed as one item', async () => {
            const { engine, add, nodes, calls } = setup();
            await keepAnotherSyncedFile(add);
            add('Photos/a.jpg', 'a');
            add('Photos/b.jpg', 'b');
            add('Photos/Work/w.txt', 'w');
            Object.assign(add('Photos/Work/budget', 'sheet'), { mediaType: 'application/vnd.proton.sheet' });
            await engine.reconcileNow();
            engine.availability.setPin('vol~Photos/a.jpg', 'pinned', false);
            engine.availability.setPin('vol~Photos/Work', 'pinned', false);
            await engine.reconcileNow();

            await rm(local('Photos'), { recursive: true });
            await engine.reconcileNow();

            expect(calls.trashed).toEqual([['vol~Photos/Work/w.txt', 'vol~Photos/a.jpg']]);
            expect(nodes.has('vol~Photos/Work/budget')).toBe(true);
        });

        test('a deleted folder whose every item was local is trashed whole, as before', async () => {
            const { engine, add, root, nodes, calls } = setup();
            await keepAnotherSyncedFile(add);
            add('Done/a.txt', 'a');
            add('Done/sub/b.txt', 'b');
            engine.availability.setPin(root.uid, 'pinned', false);
            await engine.reconcileNow();

            await rm(local('Done'), { recursive: true });
            await engine.reconcileNow();

            expect(calls.trashed).toEqual([['vol~Done']]);
            expect(nodes.has('vol~Done/sub/b.txt')).toBe(false);
        });
    });

    // What the app's Choose files lists (#569): a folder's children as Proton Drive has them, read from the cloud and
    // never recorded, so below a hidden folder too
    describe('remoteChildren', () => {
        const setup = async () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            drive.add('welcome.txt', 'hello');
            drive.add('Work/Plans/a.txt', 'a');
            drive.add('Work/Secret/s.txt', 's');
            drive.add('Archive/notes.txt', 'notes');
            drive.add('Archive/2025/old.txt', 'old');
            drive.add('Archive/2025/Deep/d.txt', 'd');
            Object.assign(drive.add('Archive/plan', 'doc'), { mediaType: 'application/vnd.proton.doc' });
            const long = 'x'.repeat(300);
            drive.add(`Archive/${long}`, 'too long a name');
            engine.availability.setPin(drive.root.uid, 'pinned', false); // Everything here, as a plain folder keeps it
            // Hidden before the first sync, so nothing below Archive was ever listed for the index
            engine.availability.setHide('vol~Archive', 'hidden');
            await engine.reconcileNow();
            engine.availability.setHide('vol~Work/Secret', 'hidden');
            return { ...drive, engine };
        };
        // Every row of every table: what the engine records, all of it
        const snapshot = () => {
            const db = stateDb.connection;
            const tables = db.query("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").all() as { name: string }[];
            return Object.fromEntries(tables.map(({ name }) => [name, db.query(`SELECT * FROM "${name}"`).all()]));
        };

        test('lists a folder with each child state: hidden, partly (something hidden below), or here', async () => {
            const { engine } = await setup();
            expect(await engine.remoteChildren('')).toEqual([
                { name: 'Archive', type: 'folder', state: 'hidden' },
                { name: 'Work', type: 'folder', state: 'partly' },
                { name: 'welcome.txt', type: 'file', size: 5, state: 'here' },
            ]);
            expect(await engine.remoteChildren('Work')).toEqual([
                { name: 'Plans', type: 'folder', state: 'here' },
                { name: 'Secret', type: 'folder', state: 'hidden' },
            ]);
        });

        test('tells what is not on this computer though not hidden: online (none of it), some (a folder partly here)', async () => {
            const { engine, add } = await setup();
            add('Work/Plans/b.txt', 'b');
            add('Music/one.mp3', '1');
            add('Music/two.mp3', '2');
            await engine.reconcileNow();
            await engine.setAvailability('Work/Plans', 'free');
            await engine.setAvailability('Music/two.mp3', 'free');
            expect(await engine.remoteChildren('')).toContainEqual({ name: 'Music', type: 'folder', state: 'some' });
            expect(await engine.remoteChildren('Work')).toContainEqual({ name: 'Plans', type: 'folder', state: 'online' });
            expect(await engine.remoteChildren('Music')).toEqual([
                { name: 'one.mp3', type: 'file', size: 1, state: 'here' },
                { name: 'two.mp3', type: 'file', size: 1, state: 'online' },
            ]);
        });

        test('lists below a hidden folder, leaving out Docs and names that cannot be one here, and records nothing', async () => {
            const { engine, calls, warnings } = await setup();
            expect(engine.remoteIndex.getByPath('Archive/2025')).toBeNull();
            calls.downloads.length = 0; // The first sync's; the listings below download nothing
            const before = snapshot();
            const warned = warnings.length;

            expect(await engine.remoteChildren('Archive')).toEqual([
                { name: '2025', type: 'folder', state: 'hidden' },
                { name: 'notes.txt', type: 'file', size: 5, state: 'hidden' },
            ]);
            expect(await engine.remoteChildren('Archive/2025')).toEqual([
                { name: 'Deep', type: 'folder', state: 'hidden' },
                { name: 'old.txt', type: 'file', size: 3, state: 'hidden' },
            ]);
            expect(await engine.remoteChildren('Archive/2025/Deep')).toEqual([{ name: 'd.txt', type: 'file', size: 1, state: 'hidden' }]);
            expect(await engine.remoteChildren('Work/Plans')).toEqual([{ name: 'a.txt', type: 'file', size: 1, state: 'here' }]);

            expect(snapshot()).toEqual(before);
            expect(warnings.length).toBe(warned);
            expect(engine.remoteIndex.getByPath('Archive/2025')).toBeNull();
            expect(calls.downloads).toEqual([]);
        });

        test('a path that is not a folder in Proton Drive is an error', async () => {
            const { engine } = await setup();
            await expect(engine.remoteChildren('Nope')).rejects.toThrow('Not in Proton Drive: Nope');
            await expect(engine.remoteChildren('Archive/2025/nope')).rejects.toThrow('Not in Proton Drive: Archive/2025/nope');
            await expect(engine.remoteChildren('Archive/plan')).rejects.toThrow('Not in Proton Drive: Archive/plan');
            await expect(engine.remoteChildren('welcome.txt')).rejects.toThrow('Not a folder: welcome.txt');
            await expect(engine.remoteChildren('Archive/notes.txt')).rejects.toThrow('Not a folder: Archive/notes.txt');
        });
    });

    // Folders absent here are listed for the index only now and then (ruling R17), and after the local pass
    describe('online-only crawl', () => {
        // Stopped even when a test fails, so no watcher outlives the database
        const engines: ProtonDriveSyncEngine[] = [];
        afterEach(async () => {
            while (engines.length) await engines.pop()!.stop();
        });
        const setup = () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            engines.push(engine);
            // Every listing and download, in order, by path ('' is the root)
            const log: string[] = [];
            const pathOfUid = (uid: string) => (uid === drive.root.uid ? '' : uid.replace(/^vol~/, ''));
            const iterate = (drive.sdk as any).iterateFolderChildren;
            (drive.sdk as any).iterateFolderChildren = (parent: NodeEntity | string) => {
                log.push(`list:${pathOfUid(typeof parent === 'string' ? parent : parent.uid)}`);
                return iterate(parent);
            };
            const downloader = drive.sdk.getFileRevisionDownloader.bind(drive.sdk);
            (drive.sdk as any).getFileRevisionDownloader = async (revisionUid: string) => {
                log.push(`download:${pathOfUid(revisionUid.replace(/~rev\d+$/, ''))}`);
                return downloader(revisionUid);
            };
            const listings = () => log.filter((entry) => entry.startsWith('list:')).map((entry) => entry.slice(5));
            return { ...drive, engine, log, listings };
        };

        test('online-only folders are crawled on the first pass, not on passes 2 to 9, and again on the 10th', async () => {
            const { engine, add, log, listings } = setup();
            const docs = add('Docs');
            engine.availability.setPin(docs.uid, 'pinned', false);
            add('Other/Deep/x.txt', 'x');

            await engine.reconcileNow(); // pass 1
            expect(listings()).toEqual(expect.arrayContaining(['', 'Docs', 'Other', 'Other/Deep']));
            expect(engine.remoteIndex.getByPath('Other/Deep/x.txt')).not.toBeNull();

            add('Other/Deep/y.txt', 'y');
            for (let pass = 2; pass <= 9; pass++) {
                log.length = 0;
                await engine.reconcileNow();
                expect({ pass, listed: listings().sort() }).toEqual({ pass, listed: ['', 'Docs'] });
            }
            expect(engine.remoteIndex.getByPath('Other/Deep/y.txt')).toBeNull();

            log.length = 0;
            await engine.reconcileNow(); // pass 10
            expect(listings()).toEqual(expect.arrayContaining(['Other', 'Other/Deep']));
            expect(engine.remoteIndex.getByPath('Other/Deep/y.txt')).not.toBeNull();
        });

        test('a fast_forward event (an event id moved on with no event) is no pass at all', async () => {
            const { engine, add, log, listings, fire } = setup();
            add('Other/x.txt', 'x');
            await engine.start();
            log.length = 0;
            await fire({ type: DriveEventType.FastForward, treeEventScopeId: 'scope-main', eventId: 'evt-ff' } as DriveEvent);
            expect(listings()).toEqual([]);
        });

        for (const type of [DriveEventType.TreeRefresh] as const) {
            test(`a ${type} event forces a crawl of online-only folders`, async () => {
                const { engine, add, log, listings, fire } = setup();
                add('Other/x.txt', 'x');
                await engine.start(); // pass 1 crawls
                await engine.reconcileNow(); // pass 2 doesn't
                add('Other/new.txt', 'new');
                log.length = 0;
                await engine.reconcileNow(); // nor does pass 3
                expect(listings()).toEqual(['']);
                expect(engine.remoteIndex.getByPath('Other/new.txt')).toBeNull();

                log.length = 0;
                await fire({ type, treeEventScopeId: 'scope-main', eventId: 'evt-r17' } as DriveEvent);
                await passOver(engine);

                expect(listings()).toEqual(['', 'Other']);
                expect(engine.remoteIndex.getByPath('Other/new.txt')).not.toBeNull();
            });
        }

        test('a pinned folder is synced, and a new file in it downloaded, before online-only folders are crawled', async () => {
            const { engine, add, log } = setup();
            add('Archive/Old/x.txt', 'x'); // online-only, and listed before Docs among the root's children
            const docs = add('Docs');
            engine.availability.setPin(docs.uid, 'pinned', false);
            add('Docs/new.txt', 'new');

            await engine.reconcileNow(); // the first pass crawls

            expect(log).toEqual(['list:', 'list:Docs', 'download:Docs/new.txt', 'list:Archive', 'list:Archive/Old']);
        });

        test('a change event inside an online-only folder updates the index without waiting for the crawl', async () => {
            const { engine, add, listings, log, fire } = setup();
            add('Other/Deep/x.txt', 'x');
            await engine.start(); // pass 1 crawls
            const created = add('Other/Deep/new.txt', 'new');
            log.length = 0;

            await fire({
                type: DriveEventType.NodeCreated,
                nodeUid: created.uid,
                parentNodeUid: 'vol~Other/Deep',
                isTrashed: false,
                isShared: false,
                treeEventScopeId: 'scope-main',
                eventId: 'evt-created',
            });

            expect(engine.remoteIndex.getByPath('Other/Deep/new.txt')).not.toBeNull();
            // Nothing listed: neither a crawl nor a pass, as nothing of it is here (see syncOneRemoteChange), nor its
            // folder, which may hold thousands (see indexChangeInOnlineOnlyFolder)
            expect(listings()).toEqual([]);
        });

        // An event in a folder that isn't here is of one item: the index takes that item as Proton Drive has it now,
        // without listing the folder. A big folder uploaded elsewhere sends thousands, each of which listed all of it
        describe('a change in a folder that is not here updates the index from that item alone', () => {
            const changed = async (d: ReturnType<typeof setup>, relPath: string, type = DriveEventType.NodeUpdated) => {
                const node = d.nodes.get(d.uid(relPath)) ?? [...d.nodes.values()].find((n) => n.uid === d.uid(relPath))!;
                d.log.length = 0;
                await d.fire({
                    type,
                    nodeUid: node.uid,
                    parentNodeUid: node.parentUid!,
                    isTrashed: false,
                    isShared: false,
                    treeEventScopeId: 'scope-main',
                    eventId: `evt-${relPath}`,
                } as DriveEvent);
            };

            test('a file renamed there is found at its new name', async () => {
                const d = setup();
                d.add('Other/Deep/x.txt', 'x');
                await d.engine.start();
                await d.sdk.renameNode(d.uid('Other/Deep/x.txt'), 'y.txt');
                await changed(d, 'Other/Deep/x.txt');
                expect(d.engine.remoteIndex.getByPath('Other/Deep/x.txt')).toBeNull();
                expect(d.engine.remoteIndex.getByPath('Other/Deep/y.txt')?.uid).toBe(d.uid('Other/Deep/x.txt'));
                expect(d.listings()).toEqual([]);
            });

            test('a folder renamed there takes what is in it along', async () => {
                const d = setup();
                d.add('Other/Deep/x.txt', 'x');
                await d.engine.start();
                await d.sdk.renameNode(d.uid('Other/Deep'), 'Deeper');
                await changed(d, 'Other/Deep');
                expect(d.engine.remoteIndex.getByPath('Other/Deeper/x.txt')?.uid).toBe(d.uid('Other/Deep/x.txt'));
                expect(d.engine.remoteIndex.getByPath('Other/Deep')).toBeNull();
                expect(d.listings()).toEqual([]);
            });

            test('a new version there is the one the index has', async () => {
                const d = setup();
                d.add('Other/Deep/x.txt', 'x');
                await d.engine.start();
                const old = d.nodes.get(d.uid('Other/Deep/x.txt'))!;
                d.nodes.set(old.uid, makeMockNode({ uid: old.uid, parentUid: old.parentUid, nameStr: 'x.txt', type: NodeType.File, content: 'longer x' }));
                await changed(d, 'Other/Deep/x.txt');
                expect(d.engine.remoteIndex.getByPath('Other/Deep/x.txt')?.size).toBe('longer x'.length);
                expect(d.listings()).toEqual([]);
            });

            test('a file moved there from elsewhere is found there, and gone from where it was', async () => {
                const d = setup();
                d.add('Other/Deep/x.txt', 'x');
                d.add('Other/Else/keep.txt', 'k');
                await d.engine.start();
                for await (const _ of d.sdk.moveNodes([d.uid('Other/Deep/x.txt')], d.uid('Other/Else'))) {
                    // moved
                }
                await changed(d, 'Other/Deep/x.txt');
                expect(d.engine.remoteIndex.getByPath('Other/Deep/x.txt')).toBeNull();
                expect(d.engine.remoteIndex.getByPath('Other/Else/x.txt')?.uid).toBe(d.uid('Other/Deep/x.txt'));
            });
        });
    });

    // How big an item is in Proton Drive, hidden or not, without syncing or recording anything (see remoteSize)
    describe('the size of an item in Proton Drive', () => {
        const engines: ProtonDriveSyncEngine[] = [];
        afterEach(async () => {
            while (engines.length) await engines.pop()!.stop();
        });
        const setup = async () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            engines.push(engine);
            drive.add('Games/Big/game.bin', '0123456789');
            drive.add('Games/Big/data/a.pak', 'aaaa');
            drive.add('Games/Big/data/more/b.pak', 'bb');
            drive.add('Games/Small/s.bin', 's');
            drive.add('readme.txt', 'hello');
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.start();
            await engine.setAvailability('Games/Big', 'hide');
            return { ...drive, engine };
        };

        test('a hidden folder is added up, and stays hidden and unlisted in the index', async () => {
            const d = await setup();
            const indexed = JSON.stringify(d.engine.remoteIndex.listSubtree('Games/Big'));
            expect(await d.engine.remoteSize('Games/Big')).toEqual({ size: 16, files: 3, folders: 2 });
            expect(JSON.stringify(d.engine.remoteIndex.listSubtree('Games/Big'))).toBe(indexed); // nothing recorded
            expect(await d.engine.availabilityOf('Games/Big')).toBe('hidden');
            expect(await stat(path.join(stateDb.getSettings().syncDir, 'Games/Big')).catch(() => null)).toBeNull();
        });

        test('a path inside a hidden folder, which the index never had, is found by name', async () => {
            const d = await setup();
            expect(await d.engine.remoteSize('Games/Big/data')).toEqual({ size: 6, files: 2, folders: 1 });
            expect(await d.engine.remoteSize('Games/Big/data/more/b.pak')).toEqual({ size: 2, files: 1, folders: 0 });
        });

        test('a folder here, a file, and the whole drive', async () => {
            const d = await setup();
            expect(await d.engine.remoteSize('Games/Small')).toEqual({ size: 1, files: 1, folders: 0 });
            expect(await d.engine.remoteSize('readme.txt')).toEqual({ size: 5, files: 1, folders: 0 });
            expect(await d.engine.remoteSize('')).toEqual({ size: 22, files: 5, folders: 5 });
        });

        test('a path that is not in Proton Drive is an error', async () => {
            const d = await setup();
            await expect(d.engine.remoteSize('Games/Nope')).rejects.toThrow('Not in Proton Drive: Games/Nope');
            await expect(d.engine.remoteSize('Games/Big/nope/deeper')).rejects.toThrow('Not in Proton Drive');
            await expect(d.engine.remoteSize('readme.txt/x')).rejects.toThrow('Not in Proton Drive');
        });
    });

    // Proton's servers can answer with the state from before a change this computer just made: an earlier upload of its
    // own, or a file it just trashed. Neither is a change made elsewhere: what is here is never undone by it.
    describe("Proton Drive answering with the state from before this computer's own change", () => {
        const engines: ProtonDriveSyncEngine[] = [];
        afterEach(async () => {
            while (engines.length) await engines.pop()!.stop();
        });
        // The clock the engine tells how long ago its own changes were by (a monotonic one, which setSystemTime doesn't move)
        let ownChangesNow = 0;
        const setup = async (quickRemoteChanges: boolean) => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
                quickRemoteChanges,
                recentOwnChangesClock: () => ownChangesNow,
            });
            engines.push(engine);
            drive.add('Docs/a.txt', 'original');
            drive.add('Docs/other.txt', 'other');
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.start();
            const local = (relPath: string) => path.join(stateDb.getSettings().syncDir, relPath);
            const event = (type: DriveEventType, uid: string, eventId: string) =>
                drive
                    .fire({ type, nodeUid: uid, parentNodeUid: drive.uid('Docs'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId } as DriveEvent)
                    .then(() => passOver(engine));
            // An edit here, uploaded by a pass (as the watcher's would be)
            const editHere = async (content: string) => {
                await writeFile(local('Docs/a.txt'), content);
                await utimes(local('Docs/a.txt'), new Date(), new Date(Date.now() + 5_000));
                await engine.reconcileNow();
                expect(drive.nodes.get(drive.uid('Docs/a.txt'))?.content).toBe(content);
            };
            return { ...drive, engine, local, event, editHere };
        };

        for (const quick of [true, false]) {
            const how = quick ? 'synced on its own' : 'in a full pass';
            test(`an earlier upload of its own, answered after a later one, never comes back over it (${how})`, async () => {
                const d = await setup(quick);
                await d.editHere('first edit');
                const first = { ...d.nodes.get(d.uid('Docs/a.txt'))! };
                await d.editHere('second edit');
                d.nodes.set(first.uid, first as any); // The server still answers with the first upload
                d.calls.downloads.length = 0;
                await d.event(DriveEventType.NodeUpdated, first.uid, 'evt-stale');
                if (!quick) await d.engine.reconcileNow();
                expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('second edit');
                expect(d.calls.downloads).not.toContain('Docs/a.txt');
            });

            // A game's save written every 10 seconds: the next write comes before Proton stops answering with the upload
            // before the last. It is no conflict: the newer write uploads, and nothing older comes over it.
            test(`an earlier upload of its own, answered while the file changed here again, is no conflict (${how})`, async () => {
                const d = await setup(quick);
                await d.editHere('first edit');
                const first = { ...d.nodes.get(d.uid('Docs/a.txt'))! };
                await d.editHere('second edit');
                d.nodes.set(first.uid, first as any); // The server still answers with the first upload
                await writeFile(d.local('Docs/a.txt'), 'third edit');
                await utimes(d.local('Docs/a.txt'), new Date(), new Date(Date.now() + 10_000));
                d.calls.downloads.length = 0;
                await d.event(DriveEventType.NodeUpdated, first.uid, 'evt-stale');
                if (!quick) await d.engine.reconcileNow();
                expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('third edit');
                expect(d.calls.downloads).not.toContain('Docs/a.txt');
                expect((await readdir(d.local('Docs'))).filter((n) => n.includes('(conflict '))).toEqual([]);
                expect(d.nodes.get(first.uid)?.content).toBe('third edit');
            });

            test(`a change made elsewhere after its own uploads still comes down (${how})`, async () => {
                const d = await setup(quick);
                await d.editHere('first edit');
                await d.editHere('second edit');
                const old = d.nodes.get(d.uid('Docs/a.txt'))!;
                const node = makeMockNode({ uid: old.uid, parentUid: old.parentUid, nameStr: 'a.txt', type: NodeType.File, content: 'edited elsewhere' });
                (node as any).activeRevision = { ...node.activeRevision!, uid: `${old.uid}~rev9` };
                d.nodes.set(node.uid, node);
                await d.event(DriveEventType.NodeUpdated, node.uid, 'evt-elsewhere');
                if (!quick) await d.engine.reconcileNow();
                expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('edited elsewhere');
            });

            test(`a file it just trashed for a delete here, still listed, never comes back (${how})`, async () => {
                const d = await setup(quick);
                const node = { ...d.nodes.get(d.uid('Docs/other.txt'))! };
                await rm(d.local('Docs/other.txt'));
                await d.engine.reconcileNow();
                expect(d.calls.trashed.flat()).toContain(node.uid);
                d.nodes.set(node.uid, node as any); // The server still lists it, as before the trash
                await d.event(DriveEventType.NodeCreated, node.uid, 'evt-stale-create');
                if (!quick) await d.engine.reconcileNow();
                expect(await stat(d.local('Docs/other.txt')).catch(() => null)).toBeNull();
                expect(stateDb.getItemByPath('Docs/other.txt')).toBeNull();
            });
        }

        test('long after, the same content in Proton Drive is a change made elsewhere (a version put back)', async () => {
            const d = await setup(false);
            await d.editHere('first edit');
            const first = { ...d.nodes.get(d.uid('Docs/a.txt'))! };
            await d.editHere('second edit');
            ownChangesNow += 11 * 60_000;
            d.nodes.set(first.uid, { ...first, activeRevision: { ...first.activeRevision!, uid: `${first.uid}~rev7` } } as any);
            await d.engine.reconcileNow();
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('first edit');
        });
    });

    // A change in Proton Drive to one item is synced on its own, not by a pass over everything (see syncOneRemoteChange)
    test('a pass reads only the records of each folder it goes into, never all of them for each folder', async () => {
        // Unhiding a folder of old projects (thousands of folders, every .git's): reading every record for each
        // folder made the pass slower with every file it brought down, and the daemon too busy to answer the app
        const drive = makeMockDrive();
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
        for (let i = 0; i < 30; i++) {
            drive.add(`Projects/p${i}/src/deep/x${i}`, `${i}`);
        }
        engine.availability.setPin(drive.root.uid, 'pinned', false);
        try {
            await engine.start();
            expect(await readFile(path.join(stateDb.getSettings().syncDir, 'Projects/p29/src/deep/x29'), 'utf8')).toBe('29');
            const getAllItems = spyOn(stateDb, 'getAllItems');
            await engine.reconcileNow();
            // 91 folders: a handful of reads of every record for the whole pass, not one per folder
            expect(getAllItems.mock.calls.length).toBeLessThan(10);
            getAllItems.mockRestore();
        } finally {
            await engine.stop();
        }
    });

    describe('a change in Proton Drive syncs just that item', () => {
        const engines: ProtonDriveSyncEngine[] = [];
        afterEach(async () => {
            while (engines.length) await engines.pop()!.stop();
        });
        const setup = async (options: { quickRemoteChanges?: boolean } = {}) => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
                ...options,
            });
            engines.push(engine);
            const log: string[] = [];
            const pathOfUid = (uid: string) => (uid === drive.root.uid ? '' : uid.replace(/^vol~/, ''));
            const iterate = (drive.sdk as any).iterateFolderChildren;
            (drive.sdk as any).iterateFolderChildren = (parent: NodeEntity | string) => {
                log.push(`list:${pathOfUid(typeof parent === 'string' ? parent : parent.uid)}`);
                return iterate(parent);
            };
            const listings = () => log.filter((entry) => entry.startsWith('list:')).map((entry) => entry.slice(5));
            const local = (relPath: string) => path.join(stateDb.getSettings().syncDir, relPath);
            const event = (type: DriveEventType.NodeCreated | DriveEventType.NodeUpdated, relPath: string, eventId: string) => {
                const node = drive.nodes.get(drive.uid(relPath))!;
                return drive
                    .fire({
                        type,
                        nodeUid: node.uid,
                        parentNodeUid: node.parentUid!,
                        isTrashed: false,
                        isShared: false,
                        treeEventScopeId: 'scope-main',
                        eventId,
                    } as DriveEvent)
                    .then(() => passOver(engine));
            };
            // A new version of a file in Proton Drive
            const editRemote = (relPath: string, content: string) => {
                const old = drive.nodes.get(drive.uid(relPath))!;
                const node = makeMockNode({ uid: old.uid, parentUid: old.parentUid, nameStr: drive.nameOf(old), type: NodeType.File, content });
                (node as any).activeRevision = { ...node.activeRevision!, uid: `${old.uid}~rev2` };
                drive.nodes.set(node.uid, node);
            };
            drive.add('Docs/a.txt', 'a');
            drive.add('Other/b.txt', 'b');
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.start();
            log.length = 0;
            return { ...drive, engine, log, listings, local, event, editRemote };
        };

        test('a change that needs nothing here says why in the log, as one that needs a pass does', async () => {
            const d = await setup();
            const infos: string[] = [];
            (d.logger as any).info = (message: string) => infos.push(message);
            d.add('Docs/gone.txt', 'gone');
            const node = d.nodes.get(d.uid('Docs/gone.txt'))!;
            d.nodes.delete(node.uid); // Gone again by the time it is looked at
            await d.fire({
                type: DriveEventType.NodeCreated,
                nodeUid: node.uid,
                parentNodeUid: node.parentUid!,
                isTrashed: false,
                isShared: false,
                treeEventScopeId: 'scope-main',
                eventId: 'evt-1',
            } as DriveEvent);
            expect(infos.some((m) => m.includes('needs nothing here') && m.includes('not in its folder') && m.includes('Docs'))).toBe(true);
        });

        test('a file added in a folder here is downloaded, and only that folder is listed', async () => {
            const d = await setup();
            d.add('Docs/new.txt', 'new');
            await d.event(DriveEventType.NodeCreated, 'Docs/new.txt', 'evt-1');
            expect(await readFile(d.local('Docs/new.txt'), 'utf8')).toBe('new');
            expect(stateDb.getItemByPath('Docs/new.txt')?.syncStatus).toBe('synced');
            expect(d.engine.remoteIndex.getByPath('Docs/new.txt')).not.toBeNull();
            expect(d.listings()).toEqual(['Docs']);
        });

        test('a file added at the top of the drive is downloaded, listing just the top', async () => {
            const d = await setup();
            d.add('top.txt', 'top');
            await d.event(DriveEventType.NodeCreated, 'top.txt', 'evt-1');
            expect(await readFile(d.local('top.txt'), 'utf8')).toBe('top');
            expect(d.listings()).toEqual(['']);
        });

        test('a file edited in Proton Drive comes down, and only its folder is listed', async () => {
            const d = await setup();
            d.editRemote('Docs/a.txt', 'edited elsewhere');
            await d.event(DriveEventType.NodeUpdated, 'Docs/a.txt', 'evt-1');
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('edited elsewhere');
            expect(d.listings()).toEqual(['Docs']);
        });

        test('a folder added with files in it comes down whole', async () => {
            const d = await setup();
            d.add('Docs/New/x.txt', 'x');
            d.add('Docs/New/Deeper/y.txt', 'y');
            await d.event(DriveEventType.NodeCreated, 'Docs/New', 'evt-1');
            expect(await readFile(d.local('Docs/New/x.txt'), 'utf8')).toBe('x');
            expect(await readFile(d.local('Docs/New/Deeper/y.txt'), 'utf8')).toBe('y');
            expect(stateDb.getItemByPath('Docs/New/Deeper/y.txt')?.syncStatus).toBe('synced');
            expect(d.listings()).toEqual(['Docs', 'Docs/New', 'Docs/New/Deeper']);
        });

        test('a new item already gone from its folder (written and renamed at once) needs no pass', async () => {
            const d = await setup();
            const tmp = d.add('Docs/tmp_obj', 'x');
            d.nodes.delete(tmp.uid); // Renamed or deleted again before its event is looked at
            await d.fire({ type: DriveEventType.NodeCreated, nodeUid: tmp.uid, parentNodeUid: d.uid('Docs'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-1' } as DriveEvent);
            expect(d.listings()).toEqual(['Docs']);
        });

        test("this computer's own upload coming back needs no listing and no pass", async () => {
            const d = await setup();
            await writeFile(d.local('Docs/a.txt'), 'edited here');
            await utimes(d.local('Docs/a.txt'), new Date(), new Date(Date.now() + 5_000));
            await d.engine.reconcileNow();
            expect(d.nodes.get(d.uid('Docs/a.txt'))?.content).toBe('edited here');
            d.log.length = 0;
            await d.event(DriveEventType.NodeUpdated, 'Docs/a.txt', 'evt-own');
            expect(d.listings()).toEqual([]);
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('edited here');
        });

        test("a new item in a folder the index doesn't have needs no pass; a folder's own event brings it", async () => {
            const d = await setup();
            d.add('Docs/New/inside.txt', 'inside');
            // Its file's event first: the folder isn't known yet
            await d.fire({ type: DriveEventType.NodeCreated, nodeUid: d.uid('Docs/New/inside.txt'), parentNodeUid: d.uid('Docs/New'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-1' } as DriveEvent);
            expect(d.listings()).toEqual([]);
            await d.event(DriveEventType.NodeCreated, 'Docs/New', 'evt-2');
            expect(await readFile(d.local('Docs/New/inside.txt'), 'utf8')).toBe('inside');
            expect(d.listings()).not.toContain('');
        });

        // A move or rename made in Proton Drive (by another computer) is followed on its own, as a pass follows it: the
        // local copy moves, with its records, and nothing comes down again; no pass over everything
        const moveRemote = async (d: Awaited<ReturnType<typeof setup>>, relPath: string, to: { parent?: string; name?: string }) => {
            const node = d.nodes.get(d.uid(relPath))!;
            if (to.parent !== undefined) (node as any).parentUid = d.uid(to.parent);
            if (to.name !== undefined) (node as any).name = { ok: true, value: to.name };
            await d.fire({ type: DriveEventType.NodeUpdated, nodeUid: node.uid, parentNodeUid: node.parentUid!, isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: `evt-${relPath}` } as DriveEvent);
            await passOver(d.engine);
        };
        // What was done since the setup's own downloads
        const activity = () => {
            const all = stateDb.listActivity(500);
            const since = all.findIndex((a) => a.details.includes('Moved locally'));
            return all.slice(0, since === -1 ? 0 : since + 1).map((a) => `${a.action}: ${a.details}`);
        };

        test('a file moved to another folder in Proton Drive is followed without a full pass', async () => {
            const d = await setup();
            const uid = d.uid('Docs/a.txt');
            await moveRemote(d, 'Docs/a.txt', { parent: 'Other' });
            expect(d.listings()).toEqual(['Other']);
            expect(await readFile(d.local('Other/a.txt'), 'utf8')).toBe('a');
            expect(await stat(d.local('Docs/a.txt')).catch(() => null)).toBeNull();
            expect(stateDb.getItemByPath('Other/a.txt')?.nodeUid).toBe(uid);
            expect(stateDb.getItemByPath('Other/a.txt')?.syncStatus).toBe('synced');
            expect(stateDb.getItemByPath('Docs/a.txt')).toBeNull();
            expect(d.engine.remoteIndex.getByPath('Other/a.txt')?.uid).toBe(uid);
            expect(activity().some((a) => a.includes('Moved locally to follow a rename in Proton Drive: Docs/a.txt → Other/a.txt'))).toBe(true);
            expect(activity().some((a) => a.startsWith('download'))).toBe(false); // moved, not downloaded again
            expect(d.engine.recordCleanStop()).toBe(true);
        });

        test('a file renamed where it is in Proton Drive is followed without a full pass', async () => {
            const d = await setup();
            await moveRemote(d, 'Docs/a.txt', { name: 'renamed.txt' });
            expect(d.listings()).toEqual(['Docs']);
            expect(await readFile(d.local('Docs/renamed.txt'), 'utf8')).toBe('a');
            expect(await stat(d.local('Docs/a.txt')).catch(() => null)).toBeNull();
            expect(stateDb.getItemByPath('Docs/renamed.txt')?.syncStatus).toBe('synced');
            expect(activity().some((a) => a.startsWith('download'))).toBe(false);
        });

        test('a folder renamed in Proton Drive takes all of what is in it along, without a full pass', async () => {
            const d = await setup();
            d.add('Docs/Sub/deep/c.txt', 'c');
            await d.engine.reconcileNow();
            await writeFile(d.local('Docs/Sub/never-synced.tmp~'), 'mine'); // ignored here: it goes along all the same
            d.log.length = 0;
            await moveRemote(d, 'Docs', { name: 'Papers' });
            expect(d.listings()).toEqual(['']);
            expect(await readFile(d.local('Papers/a.txt'), 'utf8')).toBe('a');
            expect(await readFile(d.local('Papers/Sub/deep/c.txt'), 'utf8')).toBe('c');
            expect(await readFile(d.local('Papers/Sub/never-synced.tmp~'), 'utf8')).toBe('mine');
            expect(await stat(d.local('Docs')).catch(() => null)).toBeNull();
            expect(stateDb.getItemByPath('Papers/Sub/deep/c.txt')?.syncStatus).toBe('synced');
            expect(stateDb.getItemByPath('Docs/Sub/deep/c.txt')).toBeNull();
            expect(d.engine.remoteIndex.getByPath('Papers/Sub/deep/c.txt')).not.toBeNull();
            expect(d.engine.remoteIndex.getByPath('Docs/a.txt')).toBeNull();
        });

        test('a file moved and edited in Proton Drive at once comes down at its new place, without a full pass', async () => {
            const d = await setup();
            d.editRemote('Docs/a.txt', 'edited elsewhere');
            await moveRemote(d, 'Docs/a.txt', { parent: 'Other', name: 'a2.txt' });
            expect(d.listings()).toEqual(['Other']);
            expect(await readFile(d.local('Other/a2.txt'), 'utf8')).toBe('edited elsewhere');
            expect(await stat(d.local('Docs/a.txt')).catch(() => null)).toBeNull();
            expect(stateDb.getItemByPath('Other/a2.txt')?.syncStatus).toBe('synced');
        });

        test('a file moved in Proton Drive onto a path taken here is left to a full pass, and both are kept', async () => {
            const d = await setup();
            await writeFile(d.local('Other/a.txt'), 'mine, never synced');
            await moveRemote(d, 'Docs/a.txt', { parent: 'Other' });
            expect(d.listings()).toContain('');
            // Nothing of this computer's is replaced: its file stays, or is kept under a conflict name
            const names = await readdir(d.local('Other'));
            const contents = await Promise.all(names.map((n) => readFile(d.local(`Other/${n}`), 'utf8').catch(() => '')));
            expect(contents).toContain('mine, never synced');
            expect(d.nodes.get(d.uid('Other/a.txt'))?.trashTime ?? null).toBeNull(); // nor anything in Proton Drive
        });

        test('a file moved in Proton Drive whose copy here is gone is left to a full pass', async () => {
            const d = await setup();
            await rm(d.local('Docs/a.txt'));
            await moveRemote(d, 'Docs/a.txt', { parent: 'Other' });
            expect(d.listings()).toContain('');
        });

        test('a file added in a hidden folder needs no pass, and nothing comes down', async () => {
            const d = await setup();
            await d.engine.setAvailability('Other', 'hide');
            d.log.length = 0;
            d.add('Other/new.txt', 'new');
            await d.event(DriveEventType.NodeCreated, 'Other/new.txt', 'evt-1');
            expect(d.listings()).toEqual([]);
            expect(await stat(d.local('Other/new.txt')).catch(() => null)).toBeNull();
        });

        test('a file added in a folder that is not here is only indexed', async () => {
            const d = await setup();
            d.add('Away/x.txt', 'x');
            // A folder that was never here: not pinned once the root is not
            d.engine.availability.setPin(d.root.uid, 'unpinned', false);
            d.engine.availability.setPin(d.uid('Docs'), 'pinned', false);
            await d.engine.reconcileNow();
            d.log.length = 0;
            d.add('Away/y.txt', 'y');
            await d.event(DriveEventType.NodeCreated, 'Away/y.txt', 'evt-1');
            expect(d.listings()).toEqual([]); // Not even its folder (see indexChangeInOnlineOnlyFolder)
            expect(d.engine.remoteIndex.getByPath('Away/y.txt')).not.toBeNull();
            expect(await stat(d.local('Away/y.txt')).catch(() => null)).toBeNull();
        });

        test('a change arriving while a pass runs is synced on its own once the pass is over, without another pass', async () => {
            const d = await setup();
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const getRoot = (d.sdk as any).getMyFilesRootFolder;
            (d.sdk as any).getMyFilesRootFolder = async () => {
                await gate;
                return getRoot();
            };
            const pass = d.engine.reconcileNow();
            d.add('Docs/new.txt', 'new');
            const node = d.nodes.get(d.uid('Docs/new.txt'))!;
            // Fired as it comes, not waiting for the pass, which is held
            await d.fire({ type: DriveEventType.NodeCreated, nodeUid: node.uid, parentNodeUid: node.parentUid!, isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-1' } as DriveEvent);
            expect(d.listings()).toEqual([]); // nothing on its own yet
            expect(d.engine.recordCleanStop()).toBe(false); // waiting: only a pass would see it after a stop now
            release();
            await pass;
            d.log.length = 0;
            for (let i = 0; i < 200 && !(await stat(d.local('Docs/new.txt')).catch(() => null)); i++) await Bun.sleep(5);
            const e = d.engine as any;
            for (let i = 0; i < 200 && (e.quickAfterPass.size > 0 || !e.idleForMove()); i++) await Bun.sleep(5);
            expect(await readFile(d.local('Docs/new.txt'), 'utf8')).toBe('new');
            // The pass brought it down already: the change waiting for it finds it as recorded, so neither its folder nor
            // anything else is listed again (no other pass over everything)
            expect(d.listings()).toEqual([]);
            expect(d.engine.recordCleanStop()).toBe(true);
        });

        // Which item a change in Proton Drive is of, and what changed in it, aren't otherwise logged: one of them in full
        // once a minute tells what keeps sending changes (another computer, or Proton itself)
        test('a change in Proton Drive is told in full once a minute, with how many came meanwhile', async () => {
            const d = await setup();
            const infos: string[] = [];
            (d.logger as any).info = (message: string) => {
                infos.push(message);
            };
            d.add('Docs/new.txt', 'new');
            await d.event(DriveEventType.NodeCreated, 'Docs/new.txt', 'evt-1');
            await d.event(DriveEventType.NodeUpdated, 'Docs/new.txt', 'evt-2');
            for (let i = 0; i < 100 && !infos.some((m) => m.startsWith('A change in Proton Drive, in full')); i++) await Bun.sleep(5);
            const told = infos.filter((m) => m.startsWith('A change in Proton Drive, in full'));
            expect(told.length).toBe(1); // the second within the minute: only counted
            expect(told[0]).toContain('node_created');
            expect(told[0]).toContain('Docs/new.txt');
            expect(told[0]).toContain('modified');
            expect(told[0]).toContain('revision');
        });

        test('without quickRemoteChanges, a change is a full pass, as before', async () => {
            const d = await setup({ quickRemoteChanges: false });
            d.add('Docs/new.txt', 'new');
            await d.event(DriveEventType.NodeCreated, 'Docs/new.txt', 'evt-1');
            expect(d.listings()).toContain('');
            expect(await readFile(d.local('Docs/new.txt'), 'utf8')).toBe('new');
        });
    });

    describe('availability actions', () => {
        const setup = () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            return { ...drive, engine, files: localFiles(stateDb) };
        };
        const local = (rel: string) => path.join(stateDb.getSettings().syncDir, rel);
        const activity = () => stateDb.listActivity(500).map((a) => a.details);
        // Downloaded through the engine, so the records are real
        const downloaded = async (paths: Record<string, string>, pin: string) => {
            const drive = setup();
            for (const [rel, content] of Object.entries(paths)) {
                drive.add(rel, content);
            }
            drive.engine.availability.setPin(pin, 'pinned', false);
            await drive.engine.reconcileNow();
            expect(drive.calls.downloads.sort()).toEqual(Object.keys(paths).sort());
            return drive;
        };

        test('an item not listed yet (the first sync paused) is found in Proton Drive for a hide or a pin, never below a hidden folder', async () => {
            const { engine, add } = setup();
            add('produce/AArch64_setup/a.txt', 'a');
            add('produce/Other/b.txt', 'b');
            add('produce/Old/c.txt', 'c');
            stateDb.updateSettings({ paused: true });
            await engine.reconcileNow();
            expect(engine.remoteIndex.getByPath('produce/AArch64_setup')).toBeNull();

            expect((await engine.setAvailability('produce/AArch64_setup', 'hide')).state).toBe('hidden');
            expect(await engine.availabilityOf('produce/AArch64_setup')).toBe('hidden');
            const missing = await engine.setAvailability('produce/Nope', 'hide').then(() => null, (e: Error) => e.message);
            expect(missing).toBe('Not in Proton Drive: produce/Nope');

            expect((await engine.setAvailability('produce/Old', 'hide')).state).toBe('hidden');
            const below = await engine.setAvailability('produce/Old/c.txt', 'pin').then(() => null, (e: Error) => e.message);
            expect(below).toBe('Not in Proton Drive: produce/Old/c.txt');
            expect(engine.remoteIndex.getByPath('produce/Old/c.txt')).toBeNull(); // nothing listed below a hidden folder
        });

        test('an unknown path is rejected', async () => {
            const { engine } = setup();
            await engine.reconcileNow();

            const error = await engine.setAvailability('Nope', 'pin').then(
                () => null,
                (e: Error) => e.message,
            );

            expect(error).toBe('Not in Proton Drive: Nope');
            const unknown = await engine.setAvailability('', 'delete' as never).then(() => null, (e: Error) => e.message);
            expect(unknown).toBe('Unknown availability action: delete');
        });

        test('the state of a path the cloud holds, or of a new local item through its folder, and never of a missing path', async () => {
            const { engine, add, files } = setup();
            const docs = add('Docs');
            add('Docs/a.txt', 'a');
            add('Other/b.txt', 'b');
            engine.availability.setPin(docs.uid, 'pinned', false);
            await engine.reconcileNow();
            await files.writeLocal('Docs/new.txt', 'not uploaded yet'); // on disk, not in the index (ruling R3)
            const stateOf = (relPath: string) =>
                engine.availabilityOf(relPath).then(
                    (state) => state,
                    (e: Error) => e.message,
                );

            expect(await stateOf('Docs')).toBe('pinned');
            expect(await stateOf('Other/b.txt')).toBe('online-only');
            expect(await stateOf('Docs/new.txt')).toBe('pinned');
            expect(await stateOf('')).toBe('partial'); // Docs is here, Other isn't (#183)
            expect(await stateOf('typo.txt')).toBe('Not in Proton Drive: typo.txt');
            expect(await stateOf('Docs/typo.txt')).toBe('Not in Proton Drive: Docs/typo.txt');
            // The state database sits next to the sync folder: a path climbing out of it is not in Proton Drive
            expect(await stateOf('../state.sqlite')).toBe('Not in Proton Drive: ../state.sqlite');
        });

        test('hide and unhide do not apply to the whole drive, and asking for them does not stop a free of it', async () => {
            const { engine, files } = await downloaded({ 'a.txt': 'a', 'b.txt': 'b', 'c.txt': 'c' }, 'vol~root');
            const refusals: Array<Promise<string | null>> = [];
            files.onRemoval(1, () => {
                for (const action of ['hide', 'unhide'] as const) {
                    refusals.push(engine.setAvailability('', action).then(() => null, (e: Error) => e.message));
                }
            });

            await engine.setAvailability('', 'free');

            for (const refusal of await Promise.all(refusals)) {
                expect(refusal).not.toBeNull();
            }
            expect(await readdir(local(''))).toEqual([]);
            expect(['hidden', 'hiding']).not.toContain(engine.availability.stateOf(''));
            expect(engine.availability.pendingHides()).toEqual([]);
        });

        test('pin downloads a whole online-only subtree', async () => {
            const { engine, add, sdk, calls, files } = setup();
            add('Photos/a.jpg', 'a');
            add('Photos/2024/b.jpg', 'b');
            add('Photos/2024/deep/c.jpg', 'c');
            add('Other/x.txt', 'x');
            await engine.reconcileNow();
            expect(calls.downloads).toEqual([]);
            const syncingDuring: string[][] = [];
            const downloader = sdk.getFileRevisionDownloader.bind(sdk);
            (sdk as any).getFileRevisionDownloader = async (uid: string) => {
                syncingDuring.push(engine.getStatus().syncingFolders);
                return downloader(uid);
            };

            const result = await engine.setAvailability('Photos', 'pin');

            expect(result).toEqual({ state: 'pinned', kept: [], refused: null });
            expect(calls.downloads.sort()).toEqual(['Photos/2024/b.jpg', 'Photos/2024/deep/c.jpg', 'Photos/a.jpg']);
            expect(await readFile(local('Photos/2024/deep/c.jpg'), 'utf8')).toBe('c');
            expect(await files.exists('Other')).toBe(false);
            expect(engine.availability.stateOf('Photos')).toBe('pinned');
            expect(engine.availability.stateOf('Photos/2024/deep/c.jpg')).toBe('pinned');
            // Marked as syncing while it downloads, and only then
            expect(syncingDuring).toEqual([['Photos'], ['Photos'], ['Photos']]);
            expect(engine.getStatus().syncingFolders).toEqual([]);
            expect(engine.getStatus().state).toBe('idle');
        });

        test('pin clears the syncing mark when its subtree fails to sync, and the next sync finishes it', async () => {
            const { engine, add, calls, failListing, warnings } = setup();
            add('Photos/a.jpg', 'a');
            await engine.reconcileNow();
            failListing.add('vol~Photos');

            const result = await engine.setAvailability('Photos', 'pin');

            expect(result.state).toBe('pinned');
            expect(engine.getStatus().syncingFolders).toEqual([]);
            expect(engine.getStatus().state).not.toBe('syncing');
            expect(warnings.some((w) => w.includes('Photos'))).toBe(true);
            failListing.clear();
            await engine.reconcileNow();
            expect(calls.downloads).toEqual(['Photos/a.jpg']);
        });

        test('pin on a file downloads just that file', async () => {
            const { engine, add, calls } = setup();
            add('Docs/a.txt', 'a');
            add('Docs/b.txt', 'b');
            await engine.reconcileNow();

            const result = await engine.setAvailability('Docs/a.txt', 'pin');

            expect(result.state).toBe('pinned');
            expect(calls.downloads).toEqual(['Docs/a.txt']);
            expect(await readFile(local('Docs/a.txt'), 'utf8')).toBe('a');
            expect(engine.availability.stateOf('Docs')).toBe('partial'); // a.txt here, b.txt not (#183)
        });

        test('free keeps ignored and edited files and drops only unchanged copies', async () => {
            const { engine, calls, files } = await downloaded(
                { 'Code/main.ts': 'main', 'Code/app/index.ts': 'index', 'Notes/todo.txt': 'synced version' },
                'vol~root',
            );
            await files.writeLocal('Code/app/.git/HEAD', 'ref: refs/heads/main'); // ignored, so never uploaded
            await writeFile(local('Notes/todo.txt'), 'edited after the last sync');

            const result = await engine.setAvailability('', 'free');

            expect(await readFile(local('Code/app/.git/HEAD'), 'utf8')).toBe('ref: refs/heads/main');
            expect(await readFile(local('Notes/todo.txt'), 'utf8')).toBe('edited after the last sync');
            expect(await files.exists('Code/main.ts')).toBe(false);
            expect(stateDb.getItemByPath('Code/main.ts')).toBeNull();
            expect(await files.exists('Code/app/index.ts')).toBe(false);
            expect(result.kept).toEqual(expect.arrayContaining(['Code/app/.git', 'Notes/todo.txt']));
            expect(result.refused).toBeNull();
            expect(engine.availability.stateOf('Code/main.ts')).toBe('online-only');
            expect(engine.availability.stateOf('Notes/todo.txt')).toBe('downloaded');
            expect(engine.availability.isPinned('')).toBe(false);
            await files.expectNoRecordWithoutFile('Code');
            await files.expectNoRecordWithoutFile('Notes');

            // Freed, not deleted: nothing is trashed or brought back, and the kept edit uploads as an edit
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(calls.uploads).toEqual(['Notes/todo.txt']);
            expect(calls.downloads).toHaveLength(3);
            expect(await files.exists('Code/main.ts')).toBe(false);
        });

        test('free removes the .DS_Store files a Mac left, so a folder that held only them goes too', async () => {
            const { engine, calls, files } = await downloaded(
                { 'Games/Fear/www/a.png': 'a', 'Games/Fear/www/js/b.js': 'b', 'Games/Other/c.txt': 'c' },
                'vol~root',
            );
            await files.writeLocal('Games/Fear/www/.DS_Store', 'how Finder showed www'); // ignored, so never uploaded
            await files.writeLocal('Games/Fear/www/js/.DS_Store', 'how Finder showed js');
            await files.writeLocal('Games/Other/d.part', 'a download in progress'); // ignored too: it stays
            await files.writeLocal('Games/Other/.DS_Store/x', 'a folder of that name: not Finder\'s'); // stays

            const fear = await engine.setAvailability('Games/Fear', 'free');
            const other = await engine.setAvailability('Games/Other', 'free');

            expect(await files.exists('Games/Fear')).toBe(false);
            expect(fear.kept ?? []).toEqual([]);
            expect(await files.exists('Games/Other/c.txt')).toBe(false);
            expect(await readFile(local('Games/Other/d.part'), 'utf8')).toBe('a download in progress');
            expect(await readFile(local('Games/Other/.DS_Store/x'), 'utf8')).toBe('a folder of that name: not Finder\'s');
            expect(other.kept).toEqual(expect.arrayContaining(['Games/Other/d.part', 'Games/Other/.DS_Store']));
            await files.expectNoRecordWithoutFile('Games');

            // Freed, not deleted: nothing is trashed, uploaded or brought back
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(calls.uploads).toEqual([]);
            expect(await files.exists('Games/Fear')).toBe(false);
        });

        test('a free asked while a pin is being applied stops its download', async () => {
            const { engine, add, calls, files } = setup();
            add('Work/Docs/a.txt', 'a');
            await engine.reconcileNow();
            let free: Promise<AvailabilityResult> | undefined;
            const setPin = engine.availability.setPin.bind(engine.availability);
            engine.availability.setPin = (uid, pin, clearBelow) => {
                setPin(uid, pin, clearBelow);
                if (pin === 'pinned') {
                    free ??= engine.setAvailability('Work/Docs', 'free');
                }
            };

            await engine.setAvailability('Work/Docs', 'pin');
            expect((await free!).state).toBe('online-only');

            expect(calls.downloads).toEqual([]);
            expect(await files.exists('Work')).toBe(false); // not even its folders were made
        });

        test('a file edited just as free drops its record stays, keeps its record and uploads as an edit', async () => {
            const { engine, nodes, calls, files } = await downloaded({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' }, 'vol~Docs');
            // A lost record would make the edit a conflict, and no conflict is recorded
            let edited = '';
            files.onRemoval(1, (rel) => {
                edited = rel;
                appendFileSync(local(rel), ' edited at the last moment');
            });

            const result = await engine.setAvailability('Docs', 'free');

            expect(result.kept).toContain(edited);
            expect(stateDb.getItemByPath(edited)).not.toBeNull();
            await engine.reconcileNow();
            const expected = `${path.posix.basename(edited, '.txt')} edited at the last moment`;
            expect(await readFile(local(edited), 'utf8')).toBe(expected);
            expect(calls.uploads).toEqual([edited]);
            expect(nodes.get(`vol~${edited}`)?.content).toBe(expected);
            expect(stateDb.listConflicts(true)).toEqual([]);
        });

        test('free says once which items stayed on this computer', async () => {
            const { engine, files } = await downloaded({ 'Notes/a.txt': 'a', 'Notes/b.txt': 'b' }, 'vol~Notes');
            await writeFile(local('Notes/b.txt'), 'edited');
            await files.writeLocal('Notes/new.txt', 'not uploaded yet');

            const result = await engine.setAvailability('Notes', 'free');

            expect([...result.kept].sort()).toEqual(['Notes', 'Notes/b.txt', 'Notes/new.txt']);
            const told = activity().filter((d) => d.includes('stayed on this computer'));
            expect(told).toEqual([
                "2 item(s) in Notes stayed on this computer because they aren't in Proton Drive yet (e.g. Notes/b.txt)",
            ]);
            expect(engine.availability.stateOf('Notes/b.txt')).toBe('downloaded');
            expect(engine.availability.stateOf('Notes/a.txt')).toBe('online-only');
        });

        test('free with keepPinned keeps the files marked Always keep with their marks, and frees the rest (#296)', async () => {
            const { engine, calls, files } = await downloaded(
                { 'Work/a.txt': 'a', 'Work/old.txt': 'old', 'Photos/b.jpg': 'b', 'Photos/keep.jpg': 'k', 'Notes/c.txt': 'c' },
                'vol~root',
            );
            engine.availability.setPin('vol~Work', 'pinned', false);
            engine.availability.setPin('vol~Work/old.txt', 'unpinned', false); // freed by hand inside the kept folder
            engine.availability.setPin('vol~Photos/keep.jpg', 'pinned', false);
            await files.writeLocal('Notes/new.txt', 'not uploaded yet');
            await files.writeLocal('Work/draft.txt', 'not uploaded yet either');

            const result = await engine.setAvailability('', 'free', { keepPinned: true });

            // Marked Always keep: the files, their records and their marks stay
            expect(await readFile(local('Work/a.txt'), 'utf8')).toBe('a');
            expect(await readFile(local('Photos/keep.jpg'), 'utf8')).toBe('k');
            expect(stateDb.getItemByPath('Work/a.txt')).not.toBeNull();
            expect(stateDb.getItemByPath('Photos/keep.jpg')).not.toBeNull();
            expect(engine.availability.isPinned('Work')).toBe(true);
            expect(engine.availability.isPinned('Photos/keep.jpg')).toBe(true);
            expect(engine.availability.stateOf('Work/a.txt')).toBe('pinned');
            // The rest goes, the kept folder's explicitly freed file too, and the whole drive is no longer kept
            expect(await files.exists('Work/old.txt')).toBe(false);
            expect(await files.exists('Photos/b.jpg')).toBe(false);
            expect(await files.exists('Notes/c.txt')).toBe(false);
            expect(stateDb.getItemByPath('Photos/b.jpg')).toBeNull();
            expect(engine.availability.isPinned('')).toBe(false);
            expect(engine.availability.isPinned('Work/old.txt')).toBe(false);
            // Not in Proton Drive yet: it stays, and it is all the user is told about (not the kept files, nor the
            // folder holding one)
            expect(await readFile(local('Notes/new.txt'), 'utf8')).toBe('not uploaded yet');
            expect(await readFile(local('Work/draft.txt'), 'utf8')).toBe('not uploaded yet either'); // kept either way
            expect([...result.kept].sort()).toEqual(['Notes', 'Notes/new.txt']);
            expect(activity().filter((d) => d.includes('stayed on this computer'))).toEqual([
                "1 item(s) in your Proton Drive folder stayed on this computer because they aren't in Proton Drive yet (e.g. Notes/new.txt)",
            ]);
            for (const dir of ['Work', 'Photos', 'Notes']) {
                await files.expectNoRecordWithoutFile(dir);
            }

            // Freed, not deleted: nothing is trashed, and nothing comes down again
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(calls.downloads).toHaveLength(5);
            expect([...calls.uploads].sort()).toEqual(['Notes/new.txt', 'Work/draft.txt']);
            expect(await readFile(local('Work/a.txt'), 'utf8')).toBe('a');
        });

        test('free with keepPinned on a folder unmarks the folder and keeps the marks inside it (#296)', async () => {
            const { engine, files } = await downloaded({ 'Work/a.txt': 'a', 'Work/Keep/b.txt': 'b' }, 'vol~Work');
            engine.availability.setPin('vol~Work/Keep', 'pinned', false);

            const result = await engine.setAvailability('Work', 'free', { keepPinned: true });

            expect(await files.exists('Work/a.txt')).toBe(false);
            expect(await readFile(local('Work/Keep/b.txt'), 'utf8')).toBe('b');
            expect(engine.availability.isPinned('Work')).toBe(false);
            expect(engine.availability.isPinned('Work/Keep')).toBe(true);
            expect(result.kept).toEqual([]);
            await files.expectNoRecordWithoutFile('Work');
        });

        test('unpin only stops keeping: nothing here is removed, the marks below stay, and only kept places get new items', async () => {
            const { engine, add, calls, files } = await downloaded({ 'Work/a.txt': 'a', 'Notes/c.txt': 'c' }, 'vol~root');
            engine.availability.setPin('vol~Work', 'pinned', false);

            const result = await engine.setAvailability('', 'unpin');

            expect(result.kept).toEqual([]);
            expect(await readFile(local('Work/a.txt'), 'utf8')).toBe('a');
            expect(await readFile(local('Notes/c.txt'), 'utf8')).toBe('c');
            expect(engine.availability.isPinned('')).toBe(false);
            expect(engine.availability.isPinned('Work')).toBe(true);
            expect(engine.availability.isPinned('Notes')).toBe(false);
            // Made elsewhere: comes here only where kept
            add('New/x.txt', 'x');
            add('Notes/d.txt', 'd');
            add('Work/b.txt', 'b');
            calls.downloads.length = 0;
            await engine.reconcileNow();
            expect(calls.downloads).toEqual(['Work/b.txt']);
            expect(await files.exists('New')).toBe(false);
            expect(await files.exists('Notes/d.txt')).toBe(false);
            // Made here, where nothing is kept: sent to Proton Drive and left here
            await files.writeLocal('Mine.txt', 'm');
            await engine.reconcileNow();
            expect(calls.uploads).toContain('Mine.txt');
            expect(await readFile(local('Mine.txt'), 'utf8')).toBe('m');
            expect(await readFile(local('Notes/c.txt'), 'utf8')).toBe('c');
        });

        test('unpin of a folder leaves its files and the marks inside it', async () => {
            const { engine } = await downloaded({ 'Work/a.txt': 'a', 'Work/Keep/b.txt': 'b' }, 'vol~Work');
            engine.availability.setPin('vol~Work/Keep', 'pinned', false);

            await engine.setAvailability('Work', 'unpin');

            expect(await readFile(local('Work/a.txt'), 'utf8')).toBe('a');
            expect(engine.availability.isPinned('Work')).toBe(false);
            expect(engine.availability.isPinned('Work/Keep')).toBe(true);
        });

        // Without keepPinned (or with it false) a free clears every mark below it and frees what they kept, as before
        const freesTheMarkedFilesToo = async (opts?: { keepPinned?: boolean }) => {
            const { engine, files } = await downloaded({ 'Work/a.txt': 'a', 'Notes/c.txt': 'c' }, 'vol~root');
            engine.availability.setPin('vol~Work', 'pinned', false);

            const result = await engine.setAvailability('', 'free', opts);

            expect(await files.exists('Work/a.txt')).toBe(false);
            expect(await files.exists('Notes/c.txt')).toBe(false);
            expect(engine.availability.isPinned('Work')).toBe(false);
            expect(engine.availability.isPinned('')).toBe(false);
            expect(result.kept).toEqual([]);
            await files.expectNoRecordWithoutFile('Work');
        };

        test('free without keepPinned frees the files marked Always keep too, as before (#296)', async () => {
            await freesTheMarkedFilesToo();
        });

        test('free with keepPinned false frees the files marked Always keep too, as before (#296)', async () => {
            await freesTheMarkedFilesToo({ keepPinned: false });
        });

        test('pinnedSummary counts the marks below the top level, and says whether the whole drive is kept (#296)', async () => {
            const { engine, add, root } = setup();
            add('Work/a.txt', 'a');
            add('Photos/b.jpg', 'b');
            // A fresh install before its first sync: the whole drive is to be kept
            stateDb.setMeta(PIN_ROOT_ON_FIRST_SYNC, '1');
            expect(engine.pinnedSummary()).toEqual({ items: 0, wholeDrive: true });
            engine.remoteIndex.setRoot(root.uid);
            expect(engine.pinnedSummary()).toEqual({ items: 0, wholeDrive: true });
            await engine.reconcileNow(); // the first sync marks the root itself
            expect(stateDb.getMeta(PIN_ROOT_ON_FIRST_SYNC)).toBeNull();
            expect(engine.pinnedSummary()).toEqual({ items: 0, wholeDrive: true });

            await engine.setAvailability('', 'free');
            expect(engine.pinnedSummary()).toEqual({ items: 0, wholeDrive: false });
            await engine.setAvailability('Work', 'pin');
            await engine.setAvailability('Photos/b.jpg', 'pin');
            expect(engine.pinnedSummary()).toEqual({ items: 2, wholeDrive: false });
            await engine.setAvailability('Work', 'free');
            expect(engine.pinnedSummary()).toEqual({ items: 1, wholeDrive: false });
        });

        test('free during an in-flight download keeps the growing temp file and leaves no record without a file', async () => {
            const { engine, files } = await downloaded({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' }, 'vol~Docs');
            const temp = 'Docs/.proton-drive-tmp-1-2-x';
            await files.writeLocal(temp, 'partial');
            // The download writing it keeps going while space is freed, and another one finishes and records its file
            files.onRemoval(1, () => {
                appendFileSync(local(temp), ' and more');
                writeFileSync(local('Docs/c.txt'), 'c');
                stateDb.upsertItem({
                    localRelPath: 'Docs/c.txt',
                    nodeUid: 'vol~Docs/c.txt',
                    parentNodeUid: 'vol~Docs',
                    type: 'file',
                    localSha1: null,
                    remoteSha1: null,
                    localMtimeMs: Date.now(),
                    remoteMtimeMs: Date.now(),
                    size: 1,
                    syncStatus: 'synced',
                    lastError: null,
                });
            });

            const result = await engine.setAvailability('Docs', 'free');

            expect(await readFile(local(temp), 'utf8')).toBe('partial and more');
            expect(result.kept).toContain(temp);
            expect(await files.exists('Docs/a.txt')).toBe(false);
            expect(await files.exists('Docs/b.txt')).toBe(false);
            expect(stateDb.getItemByPath('Docs/c.txt')).not.toBeNull();
            await files.expectNoRecordWithoutFile('Docs');
            // The engine's own download is not something to tell the user about
            expect(activity().filter((d) => d.includes('stayed on this computer'))).toEqual([]);
        });

        test("hide is refused for never-uploaded content the Trash can't take, with the exact message", async () => {
            const { engine, files } = await downloaded({ 'Code/app/main.ts': 'main', 'Mixed/a.txt': 'a' }, 'vol~root');
            (engine as any).options.moveToDesktopTrash = async () => false;
            await files.writeLocal('Code/app/.git/HEAD', 'ref: refs/heads/main');
            await symlink(tempDir, local('Mixed/link'));

            const result = await engine.setAvailability('Code', 'hide');
            const mixed = await engine.setAvailability('Mixed', 'hide');

            expect(result.refused).toBe(
                "Can't hide Code: Code/app/.git exists only on this computer, and couldn't be moved to the Trash",
            );
            expect(mixed.refused).toBe(
                "Can't hide Mixed: Mixed/link exists only on this computer, and couldn't be moved to the Trash",
            );
            expect(['hidden', 'hiding']).not.toContain(engine.availability.stateOf('Code'));
            expect(['hidden', 'hiding']).not.toContain(engine.availability.stateOf('Mixed'));
            expect(engine.availability.pendingHides()).toEqual([]);
            expect(await readFile(local('Code/app/main.ts'), 'utf8')).toBe('main');
            expect(stateDb.getItemByPath('Code/app/main.ts')).not.toBeNull();
        });

        test('hide removes a node_modules and a .git all on its remote, and moves a .git with a commit of its own to the Trash', async () => {
            const { engine, files } = await downloaded(
                { 'Code/app/main.ts': 'main', 'Own/lib/main.ts': 'own' },
                'vol~root',
            );
            await files.writeLocal('Code/node_modules/x/index.js', 'installed');
            const git = (cwd: string, ...args: string[]) => {
                const run = Bun.spawnSync(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', ...args], { cwd });
                expect(run.exitCode).toBe(0);
            };
            const repository = async (folder: string) => {
                const remote = path.join(tempDir, `${folder.replaceAll('/', '-')}.remote.git`);
                git(tempDir, 'init', '-q', '--bare', remote);
                git(local(folder), 'init', '-q', '-b', 'main');
                git(local(folder), 'remote', 'add', 'origin', remote);
                git(local(folder), 'add', '-A');
                git(local(folder), 'commit', '-q', '-m', 'first');
                git(local(folder), 'push', '-q', 'origin', 'main');
            };
            await repository('Code/app');
            await repository('Own/lib');
            git(local('Own/lib'), 'commit', '-q', '--allow-empty', '-m', 'not pushed');

            const trashed: string[] = [];
            (engine as any).options.moveToDesktopTrash = async (fullPath: string) => {
                trashed.push(path.relative(tempDir, fullPath));
                await rename(fullPath, path.join(tempDir, `trashed-${trashed.length}`));
                return true;
            };

            const code = await engine.setAvailability('Code', 'hide');
            const own = await engine.setAvailability('Own', 'hide');

            expect(code.refused ?? null).toBeNull();
            expect(engine.availability.stateOf('Code')).toBe('hidden');
            expect(await files.exists('Code/app/.git/HEAD')).toBe(false);
            expect(await files.exists('Code/node_modules/x/index.js')).toBe(false);
            expect(await files.exists('Code/app/main.ts')).toBe(false);
            // A commit of its own: kept, in the Trash
            expect(own.refused ?? null).toBeNull();
            expect(engine.availability.stateOf('Own')).toBe('hidden');
            expect(trashed.map((p) => p.split(path.sep).slice(-3).join('/'))).toEqual(['Own/lib/.git']);
            expect(await stat(path.join(tempDir, 'trashed-1', 'HEAD')).then(() => true)).toBe(true);
            expect(await files.exists('Own/lib/main.ts')).toBe(false);
        });

        test('hide waits for uploads, then completes', async () => {
            const { engine, nodes, calls, files } = await downloaded({ 'Drafts/old.txt': 'old' }, 'vol~root');
            (engine as any).options.moveToDesktopTrash = async () => false;
            await files.writeLocal('Drafts/new.txt', 'not uploaded yet');

            const result = await engine.setAvailability('Drafts', 'hide');

            expect(result).toEqual({ state: 'hiding', kept: [], refused: null });
            expect(await files.exists('Drafts/new.txt')).toBe(true);
            expect(await files.exists('Drafts/old.txt')).toBe(true);

            // The next sync uploads it through the usual path, then finishes the hide
            await engine.reconcileNow();
            expect(calls.uploads).toEqual(['Drafts/new.txt']);
            expect(engine.availability.stateOf('Drafts')).toBe('hidden');
            expect(await files.exists('Drafts')).toBe(false);
            expect(files.recordCount('Drafts')).toBe(0);
            expect(calls.trashed).toEqual([]);
            expect(nodes.has('vol~Drafts/old.txt')).toBe(true);

            // Hidden stays hidden: nothing comes back
            await engine.reconcileNow();
            expect(await files.exists('Drafts')).toBe(false);
            expect(calls.downloads).toEqual(['Drafts/old.txt']);
        });

        test('hiding a folder already deleted here leaves no records behind and trashes nothing', async () => {
            const { engine, add, nodes, calls, files } = await downloaded({ 'Old/a.txt': 'a', 'Old/sub/b.txt': 'b' }, 'vol~Old');
            await keepAnotherSyncedFile(add);
            await rm(local('Old'), { recursive: true }); // before any sync has seen the deletion

            const result = await engine.setAvailability('Old', 'hide');

            expect(result.state).toBe('hidden');
            expect(files.recordCount('Old')).toBe(0);
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(nodes.has('vol~Old/sub/b.txt')).toBe(true);
        });

        test('a hide whose removal meets an edited file waits as hiding and finishes after the upload', async () => {
            const names = ['a', 'b', 'c'].map((n) => `Docs/${n}.txt`);
            const { engine, nodes, calls, files } = await downloaded(Object.fromEntries(names.map((n) => [n, n])), 'vol~Docs');
            // Everything but the file being removed right now gets edited
            files.onRemoval(1, (rel) => {
                for (const f of names.filter((f) => f !== rel)) {
                    writeFileSync(local(f), 'edited while hiding');
                }
            });

            const result = await engine.setAvailability('Docs', 'hide');

            expect(result.state).toBe('hiding');
            await files.expectNoRecordWithoutFile('Docs');
            await engine.reconcileNow();
            expect(calls.uploads).toHaveLength(2);
            expect(engine.availability.stateOf('Docs')).toBe('hidden');
            expect(await files.exists('Docs')).toBe(false);
            expect(calls.trashed).toEqual([]);
            expect(names.filter((n) => nodes.get(`vol~${n}`)?.content === 'edited while hiding')).toHaveLength(2);
        });

        test("pin during a free's removal stops it and brings back only what went", async () => {
            const names = ['a', 'b', 'c', 'd', 'e'].map((n) => `Docs/${n}.txt`);
            const { engine, calls, files } = await downloaded(Object.fromEntries(names.map((n) => [n, n])), 'vol~Docs');
            let pin: Promise<AvailabilityResult> | undefined;
            files.onRemoval(2, () => {
                pin = engine.setAvailability('Docs', 'pin');
            });

            await engine.setAvailability('Docs', 'free');
            expect((await pin!).state).toBe('pinned');

            expect((await readdir(local('Docs'))).sort()).toEqual(names.map((n) => path.posix.basename(n)));
            expect(calls.downloads).toHaveLength(5 + 2);
            await files.expectNoRecordWithoutFile('Docs');
            expect(calls.trashed).toEqual([]);
        });

        test('a hiding folder keeps syncing local changes, deletes included, but downloads nothing new', async () => {
            const { engine, add, nodes, calls, files } = await downloaded(
                { 'Work/a.txt': 'a', 'Work/b.txt': 'b', 'Work/c.txt': 'c', 'Work/d.txt': 'd' },
                'vol~root',
            );
            // An unresolved conflict keeps the hide waiting
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            await writeFile(local('Work/a.txt'), 'local edit');
            nodes.set(
                'vol~Work/a.txt',
                makeMockNode({ uid: 'vol~Work/a.txt', parentUid: 'vol~Work', nameStr: 'a.txt', type: NodeType.File, content: 'remote edit' }),
            );
            expect((await engine.setAvailability('Work', 'hide')).state).toBe('hiding');

            add('Work/remote-new.txt', 'from another device');
            await files.writeLocal('Work/local-new.txt', 'made here');
            await engine.reconcileNow();

            expect(calls.uploads).toEqual(['Work/local-new.txt']);
            expect(calls.downloads).not.toContain('Work/remote-new.txt');
            expect(engine.availability.stateOf('Work')).toBe('hiding');
            // The watcher still reports changes in it, and they upload
            const watcher = (engine as any).watcher;
            expect(watcher.shouldIgnore('Work/b.txt')).toBe(false);
            await writeFile(local('Work/b.txt'), 'b edited');
            await (engine as any).handleLocalFileChange('Work/b.txt');
            expect(calls.uploads).toEqual(['Work/local-new.txt', 'Work/b.txt']);
            // A local deletion goes to the cloud as it would for a visible folder, and only once, whether the watcher
            // or the sync sees it
            await rm(local('Work/c.txt'));
            await (engine as any).handleLocalFileChange('Work/c.txt');
            await rm(local('Work/d.txt'));
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([['vol~Work/c.txt'], ['vol~Work/d.txt']]);
            expect(nodes.has('vol~Work/b.txt')).toBe(true);
        });

        test('a delete in a hiding folder is trashed in the cloud at once, and a later refusal trashes nothing more', async () => {
            const { engine, nodes, calls, files } = await downloaded({ 'Drafts/old.txt': 'old', 'Drafts/gone.txt': 'g' }, 'vol~root');
            await files.writeLocal('Drafts/new.txt', 'not uploaded yet');
            expect((await engine.setAvailability('Drafts', 'hide')).state).toBe('hiding');

            await rm(local('Drafts/gone.txt'));
            await (engine as any).handleLocalFileChange('Drafts/gone.txt');

            expect(calls.trashed).toEqual([['vol~Drafts/gone.txt']]);
            expect(stateDb.getItemByPath('Drafts/gone.txt')).toBeNull();
            // The hide is then refused on its next try, and nothing else goes to the trash
            await files.writeLocal('Drafts/.git/HEAD', 'ignored, and a repository with no remote: never uploaded');
            await engine.reconcileNow();
            expect(['hidden', 'hiding']).not.toContain(engine.availability.stateOf('Drafts'));
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([['vol~Drafts/gone.txt']]);
            expect(nodes.has('vol~Drafts/old.txt')).toBe(true);
        });

        test('a hiding folder that gains never-uploaded content stops hiding and says why', async () => {
            const { engine, files } = await downloaded({ 'Drafts/old.txt': 'old' }, 'vol~root');
            (engine as any).options.moveToDesktopTrash = async () => false;
            await files.writeLocal('Drafts/new.txt', 'not uploaded yet');
            expect((await engine.setAvailability('Drafts', 'hide')).state).toBe('hiding');
            await files.writeLocal('Drafts/.git/HEAD', 'ignored, and a repository with no remote: never uploaded');

            await engine.reconcileNow();

            expect(['hidden', 'hiding']).not.toContain(engine.availability.stateOf('Drafts'));
            expect(await files.exists('Drafts/.git/HEAD')).toBe(true);
            expect(await files.exists('Drafts/old.txt')).toBe(true);
            expect(activity()).toContain(
                "Can't hide Drafts: Drafts/.git exists only on this computer, and couldn't be moved to the Trash",
            );
        });

        test("unhide during a hide's removal stops it with no record left without its file", async () => {
            const names = ['a', 'b', 'c', 'd', 'e'].map((n) => `Docs/${n}.txt`);
            const { engine, calls, files } = await downloaded(Object.fromEntries(names.map((n) => [n, n])), 'vol~Docs');
            let unhide: Promise<AvailabilityResult> | undefined;
            files.onRemoval(2, () => {
                unhide = engine.setAvailability('Docs', 'unhide');
            });

            await engine.setAvailability('Docs', 'hide');
            const shown = await unhide!;

            const left = (await readdir(local('Docs'))).sort();
            expect(left).toHaveLength(3); // two went before the unhide, then it stopped
            await files.expectNoRecordWithoutFile('Docs');
            // Three files stayed: the folder is partly here (#183)
            expect(shown.state).toBe('partial');
            expect(engine.availability.stateOf('Docs')).toBe('partial');
            // Online-only now: the next sync trashes nothing and brings nothing back
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(calls.downloads).toHaveLength(5);
            expect((await readdir(local('Docs'))).sort()).toEqual(left);
        });

        test('a hiding folder unhidden while it is being checked again is left alone', async () => {
            const { engine, calls, files } = await downloaded({ 'Music/song.mp3': 'la la' }, 'vol~Music');
            await files.writeLocal('Music/demo.mp3', 'not uploaded yet');
            expect((await engine.setAvailability('Music', 'hide')).state).toBe('hiding');
            const hides: unknown[] = [];
            const setHide = engine.availability.setHide.bind(engine.availability);
            engine.availability.setHide = (uid, hide) => {
                hides.push(hide);
                setHide(uid, hide);
            };
            // The user unhides once the upload is done and the pending hide is looking at the files again
            let unhide: Promise<AvailabilityResult> | undefined;
            const getItemByPath = stateDb.getItemByPath.bind(stateDb);
            stateDb.getItemByPath = (rel: string) => {
                if (!unhide && rel.startsWith('Music/') && calls.uploads.includes('Music/demo.mp3')) {
                    unhide = engine.setAvailability('Music', 'unhide');
                }
                return getItemByPath(rel);
            };

            await engine.reconcileNow();
            await unhide;

            expect(unhide).toBeDefined();
            expect(hides).toEqual([null]); // never set to hidden, just cleared by the unhide
            expect(await readFile(local('Music/song.mp3'), 'utf8')).toBe('la la');
            expect(await readFile(local('Music/demo.mp3'), 'utf8')).toBe('not uploaded yet');
            expect(files.recordCount('Music')).toBe(3);
            expect(engine.availability.stateOf('Music')).toBe('downloaded');
            expect(calls.trashed).toEqual([]);
        });

        test('unhide drops records whose files are gone, re-reads the cloud folder and leaves the rest as it is', async () => {
            const { engine, add, nodes, calls } = await downloaded({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' }, 'vol~root');
            // Hidden by a run that stopped before removing anything (a crash, say): local copies and records are still here
            engine.availability.setHide('vol~Docs', 'hidden');
            await rm(local('Docs/a.txt')); // deleted while hidden, so never taken to the cloud
            add('Docs/c.txt', 'c'); // arrives in the cloud while hidden; nothing lists hidden folders
            await engine.reconcileNow();
            expect(engine.remoteIndex.getByPath('Docs/c.txt')).toBeNull();

            const result = await engine.setAvailability('Docs', 'unhide');

            // b.txt is still here, a.txt went and c.txt never came: partly here (#183)
            expect(result).toEqual({ state: 'partial', kept: [], refused: null });
            expect(stateDb.getItemByPath('Docs/a.txt')).toBeNull();
            expect(stateDb.getItemByPath('Docs/b.txt')).not.toBeNull();
            expect(engine.remoteIndex.getByPath('Docs/c.txt')).not.toBeNull();
            // The deletion while hidden reaches nothing, and online-only holds even under the pinned root
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(nodes.has('vol~Docs/a.txt')).toBe(true);
            expect(calls.downloads.sort()).toEqual(['Docs/a.txt', 'Docs/b.txt']);
            expect(engine.availability.stateOf('Docs')).toBe('partial'); // nothing more downloads; b.txt stays (#183)
        });

        test('an explicit choice for the root wins over the fresh-install root pin', async () => {
            const { engine, add, root, calls } = setup();
            add('welcome.txt', 'hello');
            stateDb.setMeta(PIN_ROOT_ON_FIRST_SYNC, '1');
            engine.remoteIndex.setRoot(root.uid); // known, but the first sync has not run yet

            await engine.setAvailability('', 'free');
            await engine.reconcileNow();

            expect(stateDb.getMeta(PIN_ROOT_ON_FIRST_SYNC)).toBeNull();
            expect(calls.downloads).toEqual([]);
            expect(engine.availability.stateOf('')).not.toBe('pinned');
        });

        // A change handler for Docs/a.txt that is already past its wait for availability changes, held on the network
        // round trip its upload makes to see whether the cloud copy is identical
        const handlerHeldOnTheNetwork = async (drive: Awaited<ReturnType<typeof downloaded>>, rel: string) => {
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const getNode = drive.sdk.getNode.bind(drive.sdk);
            (drive.sdk as any).getNode = async (uid: string) => {
                if (uid === `vol~${rel}`) {
                    (drive.sdk as any).getNode = getNode;
                    entered();
                    await gate;
                }
                return getNode(uid);
            };
            const handler: Promise<void> = (drive.engine as any).handleLocalFileChange(rel);
            await inside;
            return { release, handler };
        };

        test('a change handler already under way when Free removes a file does not record it again', async () => {
            const drive = await downloaded({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' }, 'vol~Docs');
            const { engine, nodes, calls, files } = drive;
            await writeFile(local('Docs/b.txt'), 'edited, so Free keeps it and the folder');
            // Touched, not changed: Free still sees an unchanged synced copy
            await utimes(local('Docs/a.txt'), new Date(), new Date(Date.now() + 60_000));
            const { release, handler } = await handlerHeldOnTheNetwork(drive, 'Docs/a.txt');

            await engine.setAvailability('Docs', 'free');
            expect(await files.exists('Docs/a.txt')).toBe(false);
            release();
            await handler; // finishes after the removal

            await files.expectNoRecordWithoutFile('Docs');
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(nodes.has('vol~Docs/a.txt')).toBe(true);
        });

        test('a change handler finishing after Free emptied the folder leaves nothing that a later pin trashes', async () => {
            const drive = await downloaded({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' }, 'vol~Docs');
            const { engine, nodes, calls, files } = drive;
            await utimes(local('Docs/a.txt'), new Date(), new Date(Date.now() + 60_000));
            const { release, handler } = await handlerHeldOnTheNetwork(drive, 'Docs/a.txt');

            await engine.setAvailability('Docs', 'free');
            expect(await files.exists('Docs')).toBe(false);
            release();
            await handler;

            expect(stateDb.getItemByPath('Docs/a.txt')).toBeNull();
            await engine.reconcileNow();
            await engine.setAvailability('Docs', 'pin');
            expect(calls.trashed).toEqual([]);
            expect(nodes.has('vol~Docs/a.txt')).toBe(true);
            expect(await readFile(local('Docs/a.txt'), 'utf8')).toBe('a');
        });

        test('a sync that hashed a file before Free removed it does not record it afterwards', async () => {
            const { engine, nodes, calls, files } = await downloaded({ 'Docs/a.txt': 'a' }, 'vol~Docs');
            await files.writeLocal('Docs/c.part', 'ignored, so Free keeps it and the folder');
            await utimes(local('Docs/a.txt'), new Date(), new Date(Date.now() + 60_000));
            // The sync's hash of a.txt reads the file as it is now, then is held until Free has run
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const realFile = Bun.file.bind(Bun);
            const spy = spyOn(Bun, 'file').mockImplementation(((p: string, ...rest: unknown[]) => {
                const file = (realFile as any)(p, ...rest);
                if (p !== local('Docs/a.txt')) {
                    return file;
                }
                spy.mockRestore(); // only the sync's hash; Free's own look reads the file normally
                const bytes = file.arrayBuffer();
                return {
                    stream: () =>
                        new ReadableStream({
                            async start(controller) {
                                const data = new Uint8Array(await bytes);
                                entered();
                                await gate;
                                controller.enqueue(data);
                                controller.close();
                            },
                        }),
                };
            }) as any);
            const sync = engine.reconcileNow();
            await inside;

            await engine.setAvailability('Docs', 'free');
            expect(await files.exists('Docs/a.txt')).toBe(false);
            release();
            await sync;

            await files.expectNoRecordWithoutFile('Docs');
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(nodes.has('vol~Docs/a.txt')).toBe(true);
        });

        test('a record written in the instant between Free dropping it and removing the file does not stay', async () => {
            const { engine, nodes, calls, files } = await downloaded({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' }, 'vol~Docs');
            await writeFile(local('Docs/b.txt'), 'edited, so Free keeps it and the folder');
            // An upload or download of a.txt finishing right then: its record is gone, its file not yet
            const record = stateDb.getItemByPath('Docs/a.txt')!;
            const removeItemByPath = stateDb.removeItemByPath.bind(stateDb);
            let written = false;
            stateDb.removeItemByPath = (rel: string) => {
                removeItemByPath(rel);
                if (rel === 'Docs/a.txt' && !written) {
                    written = true;
                    (engine as any).recordSynced(record, 0);
                }
            };

            await engine.setAvailability('Docs', 'free');

            expect(written).toBe(true);
            expect(await files.exists('Docs/a.txt')).toBe(false);
            await files.expectNoRecordWithoutFile('Docs');
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(nodes.has('vol~Docs/a.txt')).toBe(true);
        });

        test('a record written in the instant between a hide dropping it and removing the file does not stay', async () => {
            const names = ['a', 'b', 'c'].map((n) => `Docs/${n}.txt`);
            const { engine, files } = await downloaded(Object.fromEntries(names.map((n) => [n, n])), 'vol~Docs');
            const records = new Map(names.map((n) => [n, stateDb.getItemByPath(n)!]));
            // The first file's record is written again right after it is dropped (an upload finishing then), and the
            // others are edited, so the hide stops after that file and waits as hiding
            const removeItemByPath = stateDb.removeItemByPath.bind(stateDb);
            let first = '';
            stateDb.removeItemByPath = (rel: string) => {
                removeItemByPath(rel);
                if (!first && records.has(rel)) {
                    first = rel;
                    (engine as any).recordSynced(records.get(rel), 0);
                    for (const other of names.filter((n) => n !== rel)) {
                        writeFileSync(local(other), 'edited while hiding');
                    }
                }
            };

            expect((await engine.setAvailability('Docs', 'hide')).state).toBe('hiding');

            expect(await files.exists(first)).toBe(false);
            await files.expectNoRecordWithoutFile('Docs');
        });

        // Lets the upload of `rel` send its bytes, then runs `during` (the user acting on the file) before it completes
        const duringUpload = (sdk: ProtonDriveClient, rel: string, during: () => Promise<void>) => {
            const getFileUploader = sdk.getFileUploader.bind(sdk);
            (sdk as any).getFileUploader = async (parent: NodeEntity, name: string, metadata: any) => {
                const uploader = await getFileUploader(parent, name, metadata);
                if (name !== path.posix.basename(rel)) {
                    return uploader;
                }
                return {
                    uploadFromStream: async (...args: Parameters<typeof uploader.uploadFromStream>) => {
                        const result = await uploader.uploadFromStream(...args);
                        await during();
                        return result;
                    },
                };
            };
        };
        const namesIn = (nodes: Map<string, NodeEntity>, parentUid: string) =>
            [...nodes.values()]
                .filter((n) => n.uid !== 'vol~root' && n.parentUid === parentUid)
                .map((n) => (n.name.ok ? n.name.value : ''))
                .sort();

        test('a new file deleted while it uploads is trashed in the cloud, not brought back', async () => {
            const { engine, sdk, nodes, calls, files } = await downloaded({ 'Docs/a.txt': 'a' }, 'vol~root');
            await files.writeLocal('Docs/big.bin', 'big');
            let deleted: Promise<void> | undefined;
            duringUpload(sdk, 'Docs/big.bin', async () => {
                await rm(local('Docs/big.bin'));
                deleted = (engine as any).handleLocalFileChange('Docs/big.bin'); // the watcher's delete event
            });

            await (engine as any).handleLocalFileChange('Docs/big.bin');
            await deleted;
            await engine.reconcileNow();

            expect(calls.trashed).toHaveLength(1);
            expect(namesIn(nodes, 'vol~Docs')).toEqual(['a.txt']);
            expect(await files.exists('Docs/big.bin')).toBe(false);
            expect(stateDb.getItemByPath('Docs/big.bin')).toBeNull();
        });

        test('a new file renamed while it uploads ends up once, under its new name', async () => {
            const { engine, sdk, nodes, files } = await downloaded({ 'Docs/a.txt': 'a' }, 'vol~root');
            await files.writeLocal('Docs/draft.txt', 'text');
            let handlers: Promise<void>[] = [];
            duringUpload(sdk, 'Docs/draft.txt', async () => {
                await rename(local('Docs/draft.txt'), local('Docs/final.txt'));
                handlers = ['Docs/draft.txt', 'Docs/final.txt'].map((rel) => (engine as any).handleLocalFileChange(rel));
            });

            await (engine as any).handleLocalFileChange('Docs/draft.txt');
            await Promise.all(handlers);
            await engine.reconcileNow();

            expect(namesIn(nodes, 'vol~Docs')).toEqual(['a.txt', 'final.txt']);
            expect((await readdir(local('Docs'))).sort()).toEqual(['a.txt', 'final.txt']);
        });

        test('a new folder renamed while it is created in the cloud ends up once, under its new name', async () => {
            const { engine, sdk, nodes } = await downloaded({ 'Docs/a.txt': 'a' }, 'vol~root');
            await mkdir(local('Untitled Folder'));
            const createFolder = sdk.createFolder.bind(sdk);
            let handlers: Promise<void>[] = [];
            (sdk as any).createFolder = async (parent: NodeEntity, name: string) => {
                const folder = await createFolder(parent, name);
                if (name === 'Untitled Folder') {
                    await rename(local('Untitled Folder'), local('Projects'));
                    handlers = ['Untitled Folder', 'Projects'].map((rel) => (engine as any).handleLocalFileChange(rel));
                }
                return folder;
            };

            await (engine as any).handleLocalFileChange('Untitled Folder');
            await Promise.all(handlers);
            await engine.reconcileNow();

            expect(namesIn(nodes, 'vol~root')).toEqual(['Docs', 'Projects']);
            expect((await readdir(local(''))).sort()).toEqual(['Docs', 'Projects']);
        });

        test('a new file Free keeps gets its record when its upload finishes during the removal', async () => {
            const { engine, sdk, calls, files } = await downloaded({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' }, 'vol~Docs');
            await files.writeLocal('Docs/n.txt', 'new');
            // The upload completes only once Free has started removing
            let removalStarted!: () => void;
            const removing = new Promise<void>((resolve) => (removalStarted = resolve));
            files.onRemoval(1, () => removalStarted());
            let downloading!: () => void;
            const uploaded = new Promise<void>((resolve) => (downloading = resolve));
            duringUpload(sdk, 'Docs/n.txt', async () => {
                downloading();
                await removing;
            });
            const handler = (engine as any).handleLocalFileChange('Docs/n.txt');
            await uploaded;

            const result = await engine.setAvailability('Docs', 'free');
            await handler;

            expect(result.kept).toContain('Docs/n.txt');
            expect(stateDb.getItemByPath('Docs/n.txt')).not.toBeNull();
            // So a later edit uploads as an edit, not as a conflict
            await writeFile(local('Docs/n.txt'), 'new, edited again');
            await engine.reconcileNow();
            expect((await readdir(local('Docs'))).sort()).toEqual(['n.txt']);
            expect(calls.uploads).toEqual(['Docs/n.txt', 'Docs/n.txt']);
        });

        test('a sync about to hash a file that Free then removes carries on', async () => {
            const { engine, calls, files } = await downloaded({ 'Docs/a.txt': 'a', 'Docs/z.txt': 'z' }, 'vol~Docs');
            await files.writeLocal('Docs/c.part', 'ignored, so Free keeps it and the folder');
            await utimes(local('Docs/a.txt'), new Date(), new Date(Date.now() + 60_000));
            // The sync's hash of a.txt opens the file only once Free has removed it
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const realFile = Bun.file.bind(Bun);
            const spy = spyOn(Bun, 'file').mockImplementation(((p: string, ...rest: unknown[]) => {
                if (p !== local('Docs/a.txt')) {
                    return (realFile as any)(p, ...rest);
                }
                spy.mockRestore();
                return {
                    stream: () =>
                        new ReadableStream({
                            async start(controller) {
                                entered();
                                await gate;
                                try {
                                    controller.enqueue(new Uint8Array(await (realFile as any)(p).arrayBuffer()));
                                    controller.close();
                                } catch (error) {
                                    controller.error(error);
                                }
                            },
                        }),
                };
            }) as any);
            const sync = engine.reconcileNow();
            await inside;

            await engine.setAvailability('Docs', 'free');
            release();
            await sync;

            expect(engine.getStatus().state).toBe('idle');
            expect(engine.getStatus().lastError).toBeNull();
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
        });

        test('a record check that cannot look at the path counts it as gone instead of failing', async () => {
            const { engine, files } = await downloaded({ 'Docs/sub/f.txt': 'f', 'Docs/keep.txt': 'k' }, 'vol~Docs');
            await writeFile(local('Docs/keep.txt'), 'edited, so Free keeps it and the folder');
            const record = stateDb.getItemByPath('Docs/sub/f.txt')!;
            // Work that began before the free, finishing after it
            await (engine as any).observingLocal(async (since: number) => {
                await engine.setAvailability('Docs', 'free');
                await writeFile(local('Docs/sub'), 'now a file, so looking at Docs/sub/f.txt fails with ENOTDIR');

                expect(() => (engine as any).recordSynced(record, since)).not.toThrow();
            });

            expect(stateDb.getItemByPath('Docs/sub/f.txt')).toBeNull();
            expect(await files.exists('Docs/sub')).toBe(true);
        });

        test('pinning a folder whose name ends in a space clears its syncing mark', async () => {
            const { engine, add, calls } = setup();
            add('Photos /a.jpg', 'a');
            await engine.reconcileNow();

            await engine.setAvailability('Photos ', 'pin');

            expect(calls.downloads).toEqual(['Photos /a.jpg']);
            expect(engine.getStatus().syncingFolders).toEqual([]);
            expect(engine.getStatus().state).toBe('idle');
        });

        test('an unhide asked while a pending hide waits its turn stops it', async () => {
            const { engine, files } = await downloaded({ 'Music/song.mp3': 'la la' }, 'vol~Music');
            await files.writeLocal('Music/demo.mp3', 'not uploaded yet');
            expect((await engine.setAvailability('Music', 'hide')).state).toBe('hiding');
            // Something else holds the queue when the sync finishes, and the user unhides Music meanwhile
            const p = engine as any;
            const completePendingHides = p.completePendingHides.bind(engine);
            let unhide: Promise<AvailabilityResult> | undefined;
            p.completePendingHides = async () => {
                let releaseHold!: () => void;
                const hold = new Promise<void>((resolve) => (releaseHold = resolve));
                const held = p.inAvailabilityRun(() => hold);
                const done = completePendingHides(); // waits behind the hold
                unhide = engine.setAvailability('Music', 'unhide');
                releaseHold();
                await held;
                await done;
            };

            await engine.reconcileNow();
            await unhide;

            expect(await readFile(local('Music/song.mp3'), 'utf8')).toBe('la la');
            expect(await readFile(local('Music/demo.mp3'), 'utf8')).toBe('not uploaded yet');
            expect(engine.availability.stateOf('Music')).toBe('downloaded');
        });

        test('each change says in the log how long it waited for its turn and behind what, read from Proton Drive and downloaded', async () => {
            const drive = makeMockDrive();
            const infos: string[] = [];
            const logger = { ...drive.logger, info: (message: string) => infos.push(message) };
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, logger, uploadAtOnce);
            drive.add('Docs/a.txt', 'a');
            engine.availability.setHide('vol~Docs', 'hidden');
            await engine.reconcileNow();
            let release!: () => void;
            const hold = new Promise<void>((resolve) => (release = resolve));
            const held = (engine as any).inAvailabilityRun(() => hold, 'a removal after a delete in Proton Drive');

            const unhide = engine.setAvailability('Docs', 'unhide');
            while (!infos.some((line) => line.startsWith('Unhide Docs: waits'))) {
                await new Promise((resolve) => setTimeout(resolve, 1));
            }
            release();
            await held;
            await unhide;
            await engine.setAvailability('Docs', 'pin');
            await engine.setAvailability('Nope', 'pin').catch(() => {});

            const seconds = String.raw`\d+\.\d s`;
            expect(infos).toContain('Unhide Docs: waits for its turn behind a removal after a delete in Proton Drive');
            const lineOf = (start: string) => infos.find((line) => line.startsWith(start)) ?? '';
            expect(lineOf('Unhide Docs: done')).toMatch(
                new RegExp(`^Unhide Docs: done in ${seconds} \\(waited ${seconds} for its turn behind a removal after a delete in Proton Drive; read from Proton Drive ${seconds}\\)$`),
            );
            expect(lineOf('Pin Docs: done')).toMatch(
                new RegExp(`^Pin Docs: done in ${seconds} \\(waited ${seconds} for its turn; read from Proton Drive ${seconds}; downloads ${seconds}\\)$`),
            );
            expect(lineOf('Pin Nope')).toMatch(new RegExp(`^Pin Nope: failed after ${seconds} \\(.*\\): Not in Proton Drive: Nope$`));
            expect(drive.calls.downloads).toEqual(['Docs/a.txt']);
        });

        // Listings of the folders given wait until let through, the first `skip` of each going through at once
        const gatedListings = (drive: ReturnType<typeof makeMockDrive>) => {
            const gates = new Map<string, { open: Promise<void>; let: () => void; skip: number }>();
            const asked: string[] = [];
            const iterate = drive.sdk.iterateFolderChildren;
            drive.sdk.iterateFolderChildren = async function* (parent: NodeEntity | string) {
                const uid = typeof parent === 'string' ? parent : parent.uid;
                asked.push(uid);
                const gate = gates.get(uid);
                if (gate && gate.skip-- <= 0) {
                    await gate.open;
                }
                yield* iterate(parent);
            } as typeof drive.sdk.iterateFolderChildren;
            const until = async (seen: () => boolean) => {
                for (let i = 0; i < 2000 && !seen(); i++) {
                    await new Promise((resolve) => setTimeout(resolve, 1));
                }
                expect(seen()).toBe(true);
            };
            return {
                asked,
                until,
                gate: (uid: string, skip = 0) => {
                    let open!: () => void;
                    const gate = { open: new Promise<void>((resolve) => (open = resolve)), let: () => open(), skip };
                    gates.set(uid, gate);
                    return gate;
                },
            };
        };

        test("a change asked while an unhide reads what it unhid from Proton Drive doesn't wait for that read", async () => {
            const drive = setup();
            const { engine, add } = drive;
            add('Big/f1/a.txt', 'a');
            add('Big/f2/b.txt', 'b');
            add('Other/c.txt', 'c');
            engine.availability.setHide('vol~Big', 'hidden');
            await engine.reconcileNow();
            const listings = gatedListings(drive);
            const slow = listings.gate('vol~Big/f1');

            let unhidden = false;
            const unhide = engine.setAvailability('Big', 'unhide').then((result) => {
                unhidden = true;
                return result;
            });
            await listings.until(() => listings.asked.includes('vol~Big/f1'));
            expect((await engine.setAvailability('Other', 'hide')).state).toBe('hidden');
            expect(await engine.availabilityOf('Big')).toBe('online-only'); // Unhidden already, still being read
            expect(unhidden).toBe(false);

            slow.let();
            expect((await unhide).state).toBe('online-only');
            expect(engine.remoteIndex.getByPath('Big/f1/a.txt')).not.toBeNull();
            expect(engine.remoteIndex.getByPath('Big/f2/b.txt')).not.toBeNull();
        });

        test('an unhide and a pin asked during a long sync pass are done well before it ends, and the pass syncs as ever', async () => {
            const drive = setup();
            const { engine, add, calls, files } = drive;
            for (let i = 0; i < 6; i++) {
                add(`Here/f${i}/a${i}.txt`, `a${i}`);
            }
            add('Small/s1/x.txt', 'x');
            add('Small/s2/y.txt', 'y');
            engine.availability.setPin('vol~Here', 'pinned', false);
            engine.availability.setHide('vol~Small', 'hidden');
            await engine.reconcileNow();
            add('Here/f5/new.txt', 'new');
            const listings = gatedListings(drive);
            const slow = listings.gate('vol~Here/f5'); // The pass stops there until let through

            let passDone = false;
            const pass = engine.reconcileNow().then(() => (passDone = true));
            await listings.until(() => listings.asked.includes('vol~Here/f5'));
            expect((await engine.setAvailability('Small', 'unhide')).state).toBe('online-only');
            expect((await engine.setAvailability('Small', 'pin')).state).toBe('pinned');
            expect(passDone).toBe(false);
            expect(await files.exists('Small/s1/x.txt')).toBe(true);
            expect(await files.exists('Small/s2/y.txt')).toBe(true);

            slow.let();
            await pass;
            expect(calls.downloads.filter((rel) => rel.startsWith('Small/')).sort()).toEqual(['Small/s1/x.txt', 'Small/s2/y.txt']);
            expect(await readFile(local('Here/f5/new.txt'), 'utf8')).toBe('new');
            expect(calls.downloads.filter((rel) => rel === 'Here/f5/new.txt')).toHaveLength(1);
            for (const rel of ['Small/s1/x.txt', 'Small/s2/y.txt', 'Here/f5/new.txt']) {
                expect(stateDb.getItemByPath(rel)?.syncStatus).toBe('synced');
            }
            expect(engine.availability.stateOf('Small')).toBe('pinned');
        });

        test('keep unhides and downloads a hidden folder in one turn, listing each of its folders once', async () => {
            const drive = await downloaded({ 'Docs/a.txt': 'a', 'Docs/b.txt': 'b' }, 'vol~root');
            const { engine, add, calls, nodes } = drive;
            // Hidden by a run that stopped before removing anything: local copies and records are still here
            engine.availability.setHide('vol~Docs', 'hidden');
            await rm(local('Docs/a.txt')); // deleted while hidden, so never taken to the cloud
            add('Docs/sub/c.txt', 'c'); // arrives in the cloud while hidden; nothing lists hidden folders
            await engine.reconcileNow();
            const listings = gatedListings(drive);

            const result = await engine.setAvailability('Docs', 'keep');

            expect(result).toEqual({ state: 'pinned', kept: [], refused: null });
            expect(listings.asked.filter((uid) => uid === 'vol~Docs')).toHaveLength(1);
            expect(listings.asked.filter((uid) => uid === 'vol~Docs/sub')).toHaveLength(1);
            expect(calls.trashed).toEqual([]);
            expect(nodes.has('vol~Docs/a.txt')).toBe(true);
            for (const [rel, content] of [['Docs/a.txt', 'a'], ['Docs/b.txt', 'b'], ['Docs/sub/c.txt', 'c']]) {
                expect(await readFile(local(rel), 'utf8')).toBe(content);
                expect(stateDb.getItemByPath(rel)?.syncStatus).toBe('synced');
            }
            expect(engine.remoteIndex.getByPath('Docs/sub/c.txt')).not.toBeNull();
            expect(engine.hiddenItems()).toEqual([]);
            // The next pass finds it all as it is
            await engine.reconcileNow();
            expect(calls.trashed).toEqual([]);
            expect(engine.availability.stateOf('Docs')).toBe('pinned');
        });

        test('keep of an item not hidden is a pin, and while paused it unhides, the next sync bringing it down', async () => {
            const { engine, add, calls } = setup();
            add('Docs/a.txt', 'a');
            add('Music/sub/song.mp3', 'la');
            engine.availability.setHide('vol~Music', 'hidden');
            await engine.reconcileNow();

            expect((await engine.setAvailability('Docs', 'keep')).state).toBe('pinned');
            expect(calls.downloads).toEqual(['Docs/a.txt']);

            stateDb.updateSettings({ paused: true });
            expect((await engine.setAvailability('Music', 'keep')).state).toBe('pinned');
            expect(engine.hiddenItems()).toEqual([]);
            expect(calls.downloads).toEqual(['Docs/a.txt']); // The next sync brings it down
            await engine.setPaused(false);
            await engine.reconcileNow();
            expect(calls.downloads.sort()).toEqual(['Docs/a.txt', 'Music/sub/song.mp3']);
        });

        test('changes take their turns in the order asked, even when the first is found in Proton Drive after the second', async () => {
            const drive = setup();
            const { engine, add } = drive;
            add('Docs/a.txt', 'a');
            stateDb.updateSettings({ paused: true });
            await engine.reconcileNow(); // Paused: nothing listed, so both look for Docs in Proton Drive
            stateDb.updateSettings({ paused: false });
            const listings = gatedListings(drive);
            const slow = listings.gate('vol~root'); // The hide's listing; the unhide's goes through

            const hide = engine.setAvailability('Docs', 'hide');
            await listings.until(() => listings.asked.includes('vol~root'));
            listings.gate('vol~root', 1);
            const unhide = engine.setAvailability('Docs', 'unhide');
            await listings.until(() => listings.asked.filter((uid) => uid === 'vol~root').length === 2);
            slow.let();
            await hide;
            await unhide;

            expect(await engine.availabilityOf('Docs')).toBe('online-only'); // The unhide, asked last, decides
        });
    });

    // Issue #30: moving the plain sync folder to a new place must never replace anything already there
    describe('relocating the plain sync folder', () => {
        const setup = (loggedIn = true) => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => loggedIn }, stateDb, drive.logger, uploadAtOnce);
            return { ...drive, engine, oldDir: stateDb.getSettings().syncDir, newDir: path.join(tempDir, 'Elsewhere') };
        };

        // S30: a folder that already holds files is refused, so nothing unrelated is pulled into the drive, and a move
        // that stops part way can be undone exactly
        test('a new folder that already holds files is refused before anything moves', async () => {
            const d = setup(false);
            await mkdir(d.oldDir, { recursive: true });
            await writeFile(path.join(d.oldDir, 'a.txt'), 'synced a');
            await mkdir(d.newDir, { recursive: true });
            await writeFile(path.join(d.newDir, 'a.txt'), 'the user\'s own a.txt');
            await expect(d.engine.relocateSyncFolder(d.oldDir, d.newDir)).rejects.toThrow(/Choose an empty folder, or a new one/);
            expect(await readFile(path.join(d.oldDir, 'a.txt'), 'utf8')).toBe('synced a');
            expect(await readFile(path.join(d.newDir, 'a.txt'), 'utf8')).toBe('the user\'s own a.txt');
            expect(stateDb.getSettings().syncDir).toBe(d.oldDir);
        });

        test('synced files moved to an empty folder keep their records: nothing is trashed, uploaded or downloaded again', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'synced a');
            d.add('top.txt', 'synced top');
            d.engine.availability.setPin(d.root.uid, 'pinned', false);
            await d.engine.start({ backgroundInitialReconcile: false });
            await d.engine.reconcileNow();
            await mkdir(d.newDir, { recursive: true }); // there, and empty
            const records = stateDb.getAllItems();
            const downloads = [...d.calls.downloads];

            expect(await d.engine.relocateSyncFolder(d.oldDir, d.newDir)).toBe(d.newDir);

            expect(await readFile(path.join(d.newDir, 'Docs/a.txt'), 'utf8')).toBe('synced a');
            expect(await readFile(path.join(d.newDir, 'top.txt'), 'utf8')).toBe('synced top');
            expect(await readdir(d.oldDir)).toEqual([]);
            expect(stateDb.getSettings().syncDir).toBe(d.newDir);
            // The next pass (started by the relocation) finds every synced file where its record says
            await d.engine.holdForMove(); // waits for that pass
            d.engine.releaseHold();
            expect(records.map((r) => stateDb.getItemByPath(r.localRelPath)?.nodeUid)).toEqual(records.map((r) => r.nodeUid));
            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.uploads).toEqual([]);
            expect(d.calls.downloads).toEqual(downloads);
            await d.engine.stop();
        });

        test('a new folder inside the old one, or holding it, is refused and nothing moves', async () => {
            const d = setup(false);
            await mkdir(d.oldDir, { recursive: true });
            await writeFile(path.join(d.oldDir, 'a.txt'), 'a');
            await expect(d.engine.relocateSyncFolder(d.oldDir, path.join(d.oldDir, 'Sub'))).rejects.toThrow(/inside/);
            await expect(d.engine.relocateSyncFolder(d.oldDir, tempDir)).rejects.toThrow(/inside/);
            expect(await readdir(d.oldDir)).toEqual(['a.txt']);
            expect(stateDb.getSettings().syncDir).toBe(d.oldDir);
        });
    });

    // While files move to a new sync folder, nothing in the engine may look at them: a half-moved
    // tree reads as files deleted here, which trashes them in the cloud
    describe('holding the engine for a move of the sync folder', () => {
        const setup = () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
            });
            // Cloud listings, counted, and held up while `gate` is set
            const listing = { calls: 0, gate: null as Promise<void> | null };
            const iterate = drive.sdk.iterateFolderChildren.bind(drive.sdk);
            (drive.sdk as { iterateFolderChildren: unknown }).iterateFolderChildren = async function* (
                parent: Parameters<typeof iterate>[0],
            ) {
                listing.calls += 1;
                if (listing.gate) await listing.gate;
                yield* iterate(parent);
            };
            // The engine's listener for cloud events, kept after it unsubscribes: an event already on its way still arrives
            type Listener = Parameters<EventsManager['addEventListener']>[0];
            const events = { listener: null as Listener | null };
            const addEventListener = drive.eventsManager.addEventListener.bind(drive.eventsManager);
            (drive.eventsManager as { addEventListener: unknown }).addEventListener = (cb: Listener) => {
                events.listener = cb;
                return addEventListener(cb);
            };
            const holdUpListings = () => {
                let release!: () => void;
                listing.gate = new Promise<void>((resolve) => (release = resolve));
                return () => {
                    listing.gate = null;
                    release();
                };
            };
            return { ...drive, engine, listing, events, holdUpListings, files: localFiles(stateDb) };
        };
        const busy = { message: 'Proton Drive is busy moving files' };

        test('waits for a running pass; while held, passes and starts do nothing and changes are refused', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            d.engine.availability.setPin(d.add('Docs').uid, 'pinned', false);
            await d.engine.start({ backgroundInitialReconcile: false });
            await d.engine.reconcileNow();
            const release = d.holdUpListings();
            const listed = d.listing.calls;
            const pass = d.engine.reconcileNow();
            for (let i = 0; i < 200 && d.listing.calls === listed; i++) await Bun.sleep(1); // The pass is at its listing
            let held = false;
            const hold = d.engine.holdForMove().then(() => (held = true));
            await Bun.sleep(50);
            expect(held).toBe(false);
            release();
            await pass;
            await hold;

            const callsWhenHeld = d.listing.calls;
            await d.engine.reconcileNow();
            await d.engine.start({ backgroundInitialReconcile: false });
            await d.engine.replayRemoteOps();
            expect(d.listing.calls).toBe(callsWhenHeld);
            await expect(d.engine.setAvailability('Docs', 'free')).rejects.toThrow(busy.message);
            await d.events.listener!('drive', {
                type: DriveEventType.NodeDeleted,
                nodeUid: 'vol~Docs/a.txt',
                parentNodeUid: 'vol~Docs',
                treeEventScopeId: 's',
                eventId: 'e1',
            });
            expect(await d.files.exists('Docs/a.txt')).toBe(true);
            expect(stateDb.getItemByPath('Docs/a.txt')).not.toBeNull();

            d.engine.releaseHold();
            await d.engine.start({ backgroundInitialReconcile: false });
            expect(d.listing.calls).toBeGreaterThan(callsWhenHeld);
            await d.engine.setAvailability('Docs', 'free');
            expect(await d.files.exists('Docs/a.txt')).toBe(false);
            await d.engine.stop();
        });

        // Final review I-1: an engine that was never held (the CLI's own, with the daemon stopped) finds the files half
        // moved. Nothing in it may look at them while the move marker is set: the half not yet moved reads as deleted.
        {
            const marker = 'syncDirMoving';
            test(`an engine never held does nothing while ${marker} is set, and logs it once`, async () => {
                const d = setup();
                d.add('Docs/a.txt', 'a');
                d.add('Docs/b.txt', 'b');
                d.engine.availability.setPin(d.add('Docs').uid, 'pinned', false);
                await d.engine.reconcileNow();
                expect(await d.files.exists('Docs/a.txt')).toBe(true);
                // A move to a new folder cut short: a.txt is in the new folder already, b.txt isn't yet
                const syncDir = stateDb.getSettings().syncDir;
                const newDir = path.join(tempDir, 'New');
                stateDb.setMeta(marker, JSON.stringify({ from: syncDir, to: newDir }));
                await mkdir(path.join(newDir, 'Docs'), { recursive: true });
                await rename(path.join(syncDir, 'Docs/a.txt'), path.join(newDir, 'Docs/a.txt'));
                const records = stateDb.getAllItems().length;
                const listings = d.listing.calls;

                // A fresh engine on the same database, as `proton_drive sync` or `conflicts resolve` builds one
                const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                    ...uploadAtOnce,
                });
                try {
                    const warnings = d.warnings.length;
                    await engine.reconcileNow();
                    await engine.start({ backgroundInitialReconcile: false });
                    await engine.replayRemoteOps();
                    await (engine as any).handleLocalFileChange('Docs/a.txt');
                    await d.events.listener?.('drive', {
                        type: DriveEventType.NodeDeleted,
                        nodeUid: 'vol~Docs/b.txt',
                        parentNodeUid: 'vol~Docs',
                        treeEventScopeId: 's',
                        eventId: 'e1',
                    });
                    const refusal = (p: Promise<unknown>) => p.then(() => 'done', (e: Error) => e.message);
                    const refusals = [
                        await refusal(engine.resolveConflictManually(1, 'keep-local')),
                        await refusal(engine.setAvailability('Docs', 'free')),
                    ];

                    expect(d.calls.trashed).toEqual([]);
                    expect(d.calls.uploads).toEqual([]);
                    expect(d.listing.calls).toBe(listings);
                    expect(stateDb.getAllItems()).toHaveLength(records);
                    expect(await d.files.exists('Docs/b.txt')).toBe(true);
                    expect(refusals).toEqual([busy.message, busy.message]);
                    expect(d.warnings.slice(warnings).filter((w) => /moving files/.test(w))).toHaveLength(1);

                    // Once the move is done (the daemon finishes it), the engine works again
                    stateDb.deleteMeta(marker);
                    await rename(path.join(newDir, 'Docs/a.txt'), path.join(syncDir, 'Docs/a.txt'));
                    await engine.reconcileNow();
                    expect(d.listing.calls).toBeGreaterThan(listings);
                    expect(d.calls.trashed).toEqual([]);
                } finally {
                    await engine.stop();
                }
            });
        }

        test('a hold that waits too long gives up, leaving the engine as it was', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            const release = d.holdUpListings();
            const pass = d.engine.reconcileNow();
            await expect(d.engine.holdForMove({ timeoutMs: 50 })).rejects.toThrow(/still busy/);
            release();
            await pass;
            const calls = d.listing.calls;
            await d.engine.reconcileNow();
            expect(d.listing.calls).toBeGreaterThan(calls);
        });
    });

    // #45 (S38): a sync folder deleted or moved away, or emptied, leaves records whose files are all
    // gone. That is never taken for the user deleting everything: the engine holds, says so, and goes on once the files
    // are back. A partial loss is still the user deleting those items.
    describe('a missing or emptied local root (#45)', () => {
        const missing = (root: string) => `Proton Drive's files are missing from ${root}. Nothing was deleted in Proton Drive.`;
        const exists = (p: string) => stat(p).then(() => true, () => false);
        // Engines here look at what is missing afresh every time (filesMissingCacheMs 0), unless a test says otherwise
        const setup = (opts: { cacheMs?: number } = {}) => {
            const drive = makeMockDrive();
            const localRoot = stateDb.getSettings().syncDir;
            // A new engine on the same database and drive is what a restart of the daemon gives
            const restart = () =>
                new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                    ...uploadAtOnce,
                    filesMissingCacheMs: opts.cacheMs ?? 0,
                });
            // The status's root, which a confirmation names: the sync folder
            const shown = stateDb.getSettings().syncDir;
            // Where the messages say the files are missing from, in the user's terms
            const place = shown;
            return { ...drive, engine: restart(), restart, localRoot, shown, place, files: localFiles(stateDb, () => localRoot) };
        };
        // Confirms what the status says is missing, as the app does
        const confirmShown = (d: ReturnType<typeof setup>, engine = d.engine) =>
            engine.confirmFilesMissingDeleted(engine.getStatus().filesMissing!);
        // Two top-level folders, synced and downloaded, and one online-only
        const synced = async (d: ReturnType<typeof setup>) => {
            d.add('Docs/a.txt', 'a');
            d.add('Docs/b.txt', 'b');
            d.add('Photos/p.jpg', 'p');
            d.add('Notes/n.txt', 'n');
            d.engine.availability.setPin(d.add('Docs').uid, 'pinned', false);
            d.engine.availability.setPin(d.add('Photos').uid, 'pinned', false);
            await d.engine.reconcileNow();
            expect(d.engine.availability.stateOf('Notes/n.txt')).toBe('online-only');
            expect(await d.files.exists('Docs/a.txt')).toBe(true);
            expect(await d.files.exists('Photos/p.jpg')).toBe(true);
            expect(d.engine.getStatus().state).toBe('idle');
            return stateDb.getAllItems().length;
        };
        const missingWarnings = (d: ReturnType<typeof setup>) => d.warnings.filter((w) => w.includes('missing from'));

        test('a deleted sync folder: a start trashes nothing, never makes the folder again, and the status says so', async () => {
            const d = setup();
            const records = await synced(d);
            await rm(d.localRoot, { recursive: true, force: true });

            const engine = d.restart();
            try {
                await engine.start({ backgroundInitialReconcile: false });
                await engine.reconcileNow(); // the timer's next pass
                expect(d.calls.trashed).toEqual([]);
                expect(await exists(d.localRoot)).toBe(false);
                expect(engine.getStatus()).toMatchObject({ state: 'error', lastError: missing(d.place) });
                expect(stateDb.getAllItems()).toHaveLength(records);
                expect(missingWarnings(d)).toHaveLength(1);
                expect(stateDb.listActivity(50).filter((a) => a.details === missing(d.place))).toHaveLength(1);
            } finally {
                await engine.stop();
            }
        });

        test('an emptied sync folder: passes, local deletes and cloud events trash nothing and drop no record', async () => {
            const d = setup();
            const records = await synced(d);
            await rm(path.join(d.localRoot, 'Docs'), { recursive: true });
            await rm(path.join(d.localRoot, 'Photos'), { recursive: true });

            await d.engine.reconcileNow();
            await (d.engine as any).handleLocalFileChange('Docs/a.txt');
            await (d.engine as any).handleLocalFileChange('Docs');
            await (d.engine as any).handleRemoteDriveEvent({
                type: DriveEventType.NodeUpdated,
                nodeUid: 'vol~Photos/p.jpg',
                parentNodeUid: 'vol~Photos',
                treeEventScopeId: 's',
                eventId: 'e1',
            });
            await expect(d.engine.setAvailability('Docs', 'pin')).rejects.toThrow(missing(d.place));

            expect(d.calls.trashed).toEqual([]);
            expect(stateDb.getAllItems()).toHaveLength(records);
            expect(await readdir(d.localRoot)).toEqual([]);
            expect(d.engine.getStatus()).toMatchObject({ state: 'error', lastError: missing(d.place) });
        });

        test('once the files are back, the next pass syncs as usual, and a genuine delete then reaches Proton Drive', async () => {
            const d = setup();
            await synced(d);
            const away = path.join(tempDir, 'Moved away');
            await rename(d.localRoot, away);
            await d.engine.reconcileNow();
            expect(d.engine.getStatus().state).toBe('error');

            await rename(away, d.localRoot);
            await d.engine.reconcileNow();
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', lastError: null });
            expect(d.calls.trashed).toEqual([]);

            await rm(path.join(d.localRoot, 'Docs/a.txt'));
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([['vol~Docs/a.txt']]);
        });

        test('a sync folder deleted and made again is watched afresh once the files are back', async () => {
            const d = setup();
            await synced(d);
            const backup = path.join(tempDir, 'backup');
            await cp(d.localRoot, backup, { recursive: true, preserveTimestamps: true });
            const engine = d.restart();
            try {
                await engine.start({ backgroundInitialReconcile: false });
                await rm(d.localRoot, { recursive: true, force: true });
                await engine.reconcileNow();
                expect(engine.getStatus().state).toBe('error');

                await cp(backup, d.localRoot, { recursive: true, preserveTimestamps: true });
                await engine.reconcileNow();
                expect(engine.getStatus()).toMatchObject({ state: 'idle', lastError: null });
                await writeFile(path.join(d.localRoot, 'Docs/new.txt'), 'new');
                for (let i = 0; i < 300 && !d.calls.uploads.includes('Docs/new.txt'); i++) await Bun.sleep(10);
                expect(d.calls.uploads).toEqual(['Docs/new.txt']);
                expect(d.calls.trashed).toEqual([]);
            } finally {
                await engine.stop();
            }
        });

        // S39-a, the reviewer's probe: a new file saved into the emptied folder (an app saving into the bare folder of a
        // disk not mounted, or through the drive) used to be uploaded and recorded, which ended the hold, and the next
        // pass trashed everything missing
        test(`a new file saved while the files are missing neither ends the hold nor uploads, until they are back`, async () => {
            const d = setup();
            await synced(d);
            const away = path.join(tempDir, 'away');
            await rename(d.localRoot, away);
            await mkdir(d.localRoot);
            await d.engine.reconcileNow();
            expect(d.engine.getStatus().state).toBe('error');

            await writeFile(path.join(d.localRoot, 'New.txt'), 'new');
            await (d.engine as any).handleLocalFileChange('New.txt');
            await d.engine.reconcileNow();
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.uploads).toEqual([]);
            expect(stateDb.getItemByPath('New.txt')).toBeNull();
            // The folder there is another one than the one synced (made anew, as a disk's mount point is)
            expect(d.engine.getStatus()).toMatchObject({
                state: 'error',
                lastError: `Proton Drive's files are missing from ${d.place} (another folder is in its place). Nothing was deleted in Proton Drive.`,
            });

            // The originals back (the new file stays beside them): everything goes on, the new file uploads
            for (const name of await readdir(away)) await rename(path.join(away, name), path.join(d.localRoot, name));
            await d.engine.reconcileNow();
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', lastError: null, filesMissing: null });
            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.uploads).toEqual(['New.txt']);
        });

        test('a sync folder replaced by another holding one of its items (a disk not mounted) is held, nothing trashed', async () => {
            const d = setup();
            const records = await synced(d);
            const away = path.join(tempDir, 'away');
            await rename(d.localRoot, away);
            await mkdir(path.join(d.localRoot, 'Docs'), { recursive: true });
            await writeFile(path.join(d.localRoot, 'Docs/a.txt'), 'left at the mount point');
            await d.engine.reconcileNow();
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.uploads).toEqual([]);
            expect(stateDb.getAllItems()).toHaveLength(records);
            expect(d.engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['Docs', 'Photos'] } });

            // The right one back: everything goes on
            await rm(d.localRoot, { recursive: true });
            await rename(away, d.localRoot);
            await d.engine.reconcileNow();
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
            expect(d.calls.trashed).toEqual([]);
        });

        test('the sync folder going away while a pass is in it trashes nothing, and is not made again', async () => {
            const d = setup();
            await synced(d);
            d.add('Docs/new.txt', 'new in the cloud'); // would be downloaded into the folder made again
            const sdk = d.sdk as unknown as { iterateFolderChildren: (parent: { uid: string } | string) => AsyncGenerator };
            const listing = sdk.iterateFolderChildren;
            let gone = false;
            sdk.iterateFolderChildren = async function* (parent) {
                const uid = typeof parent === 'string' ? parent : parent.uid;
                if (!gone && uid === 'vol~Docs') {
                    gone = true; // There as the pass began, and gone as it walked it
                    await rename(d.localRoot, path.join(tempDir, 'away'));
                }
                yield* listing(parent);
            };
            await d.engine.reconcileNow();
            expect(gone).toBe(true);
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(await exists(d.localRoot)).toBe(false);
            expect(d.engine.getStatus()).toMatchObject({ state: 'error', lastError: missing(d.place) });
        });

        test('a move half done is left for when the files are back, not finished at a start while they are missing', async () => {
            const d = setup();
            await synced(d);
            const intent = JSON.stringify({ from: 'Docs/a.txt', to: 'Docs/moved.txt', replace: false });
            stateDb.setMeta(LOCAL_MOVE_IN_PROGRESS, intent);
            const away = path.join(tempDir, 'away');
            await rename(d.localRoot, away);
            const engine = d.restart();
            try {
                await engine.start({ backgroundInitialReconcile: false });
                expect(stateDb.getMeta(LOCAL_MOVE_IN_PROGRESS)).toBe(intent);
                expect(engine.getStatus().state).toBe('error');
            } finally {
                await engine.stop();
            }
        });

        test('an item a disk gives an I/O error for is never taken for deleted', async () => {
            const d = setup();
            await synced(d);
            const file = path.join(d.localRoot, 'Docs/a.txt');
            const realLstat = fsPromises.lstat;
            const spy = spyOn(fsPromises, 'lstat').mockImplementation((async (p: any, o: any) => {
                if (String(p) === file) throw Object.assign(new Error(`EIO: i/o error, lstat '${file}'`), { code: 'EIO' });
                return realLstat(p, o);
            }) as any);
            try {
                await (d.engine as any).handleLocalFileChange('Docs/a.txt').catch(() => {});
                await d.engine.reconcileNow();
            } finally {
                spy.mockRestore();
            }
            expect(d.calls.trashed).toEqual([]);
            expect(stateDb.getItemByPath('Docs/a.txt')).not.toBeNull();
        });

        test('what cannot be looked at (no permission) is never taken for deleted', async () => {
            const d = setup();
            await synced(d);
            await chmod(path.join(d.localRoot, 'Docs'), 0o000);
            try {
                await (d.engine as any).handleLocalFileChange('Docs/a.txt').catch(() => {});
                await d.engine.reconcileNow();
                expect(d.calls.trashed).toEqual([]);
                expect(stateDb.getItemByPath('Docs/a.txt')).not.toBeNull();
            } finally {
                await chmod(path.join(d.localRoot, 'Docs'), 0o755);
            }
            // Readable again: a real delete still reaches the cloud
            await rm(path.join(d.localRoot, 'Docs/a.txt'));
            await (d.engine as any).handleLocalFileChange('Docs/a.txt');
            expect(d.calls.trashed).toEqual([['vol~Docs/a.txt']]);
        });

        test('the hold lasts until every original top-level item is back: one back of two still trashes nothing', async () => {
            const d = setup();
            await synced(d);
            const away = path.join(tempDir, 'away');
            await rename(d.localRoot, away);
            await d.engine.reconcileNow();
            await mkdir(d.localRoot);
            await rename(path.join(away, 'Docs'), path.join(d.localRoot, 'Docs'));

            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.engine.getStatus()).toMatchObject({
                state: 'error',
                filesMissing: { root: d.shown, names: ['Photos'], items: 2 },
            });

            await rename(path.join(away, 'Photos'), path.join(d.localRoot, 'Photos'));
            await d.engine.reconcileNow();
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
            expect(d.calls.trashed).toEqual([]);
        });

        test('the status says what is missing', async () => {
            const d = setup();
            await synced(d);
            await rm(d.localRoot, { recursive: true });
            await d.engine.reconcileNow();
            // Docs, Docs/a.txt, Docs/b.txt, Photos, Photos/p.jpg
            expect(d.engine.getStatus().filesMissing).toEqual({ root: d.shown, names: ['Docs', 'Photos'], items: 5, message: missing(d.place) });
        });

        test('confirming they were deleted on purpose trashes exactly the missing recorded items, once', async () => {
            const d = setup();
            await synced(d);
            const away = path.join(tempDir, 'away');
            await rename(d.localRoot, away);
            await mkdir(d.localRoot);
            await d.engine.reconcileNow(); // held
            await rename(path.join(away, 'Docs'), path.join(d.localRoot, 'Docs')); // Docs came back, Photos didn't
            await writeFile(path.join(d.localRoot, 'New.txt'), 'new');
            await d.engine.reconcileNow();
            expect(d.engine.getStatus().state).toBe('error');
            expect(d.calls.trashed).toEqual([]);

            expect(await confirmShown(d)).toMatchObject({ root: d.shown, names: ['Photos'], items: 2 });
            await passOver(d.engine); // the pass the confirmation started (a hold would start no new upload of it)

            expect(d.calls.trashed).toEqual([['vol~Photos']]);
            expect(d.nodes.has('vol~Docs/a.txt')).toBe(true);
            expect(d.nodes.has('vol~Notes/n.txt')).toBe(true);
            expect(d.calls.uploads).toEqual(['New.txt']);
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', lastError: null, filesMissing: null });
            expect(stateDb.listActivity(50).some((a) => a.details.includes('deleted on purpose'))).toBe(true);
        });

        test('a confirmation is used up by one pass: files that go missing later are held again', async () => {
            const d = setup();
            await synced(d);
            await rm(path.join(d.localRoot, 'Docs'), { recursive: true });
            await rm(path.join(d.localRoot, 'Photos'), { recursive: true });
            await d.engine.reconcileNow();
            await confirmShown(d);
            await d.engine.holdForMove();
            d.engine.releaseHold();
            expect(d.calls.trashed.flat().sort()).toEqual(['vol~Docs', 'vol~Photos']);

            // Synced again, then gone again
            d.engine.availability.setPin(d.add('Notes').uid, 'pinned', false);
            await d.engine.reconcileNow();
            expect(await d.files.exists('Notes/n.txt')).toBe(true);
            await rm(path.join(d.localRoot, 'Notes'), { recursive: true });
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toHaveLength(2);
            expect(d.engine.getStatus().filesMissing).toMatchObject({ names: ['Notes'] });
        });

        test('confirming with nothing missing is refused, and the last top-level item deleted here is held until confirmed', async () => {
            const d = setup();
            await expect(d.engine.confirmFilesMissingDeleted({ root: d.shown, names: [] })).rejects.toMatchObject({ status: 409 });
            d.add('Only/x.txt', 'x');
            d.engine.availability.setPin(d.add('Only').uid, 'pinned', false);
            await d.engine.reconcileNow();
            await rm(path.join(d.localRoot, 'Only'), { recursive: true });
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);

            await confirmShown(d);
            await d.engine.holdForMove();
            d.engine.releaseHold();
            expect(d.calls.trashed).toEqual([['vol~Only']]);
        });

        test('a partial loss (one top-level folder still there) is the user deleting the rest, as before', async () => {
            const d = setup();
            await synced(d);
            await rm(path.join(d.localRoot, 'Docs'), { recursive: true });

            await d.engine.reconcileNow();

            expect(d.calls.trashed.flat()).toContain('vol~Docs');
            expect(d.engine.getStatus().lastError).toBeNull();
        });

        test('a fresh install (no records) makes the sync folder at start, as before', async () => {
            const d = setup();
            expect(await exists(d.localRoot)).toBe(false);
            await d.engine.start({ backgroundInitialReconcile: false });
            try {
                expect(await exists(d.localRoot)).toBe(true);
                expect(d.engine.getStatus().lastError).toBeNull();
            } finally {
                await d.engine.stop();
            }
        });

        // #46: the hold ended once every top-level item it waited for was there again, so a restore by copy ended it as
        // soon as the last top-level folder was made, and the next pass trashed what wasn't copied yet. The first pass
        // after a hold now takes nothing missing for a delete: it holds again on whatever recorded item is still missing,
        // at any depth, until it is back or the user confirms it was deleted.
        // Docs (a.txt, b.txt) and Photos (p.jpg, p2.jpg) synced, Notes online-only; a backup of the folder, then it is gone
        const lost = async (d: ReturnType<typeof setup>) => {
            d.add('Photos/p2.jpg', 'p2');
            await synced(d);
            const backup = path.join(tempDir, 'backup');
            await cp(d.localRoot, backup, { recursive: true, preserveTimestamps: true });
            await rm(d.localRoot, { recursive: true, force: true });
            await d.engine.reconcileNow();
            expect(d.engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['Docs', 'Photos'] } });
            // Copies an item back from the backup, as a file manager or cp does (times kept)
            return async (rel: string, opts: { onlyTheFolder?: boolean } = {}) => {
                const to = path.join(d.localRoot, rel);
                await mkdir(path.dirname(to), { recursive: true });
                if (opts.onlyTheFolder) {
                    await mkdir(to);
                } else {
                    await cp(path.join(backup, rel), to, { recursive: true, preserveTimestamps: true });
                }
            };
        };
        // Some of the files missing, as the status and the messages say it: the one item, or how many
        const someMissing = (d: ReturnType<typeof setup>, names: string[], items: number) =>
            `${names.length === 1 ? `${names[0]} is` : `${items} items are`} missing from ${d.place}. Nothing was deleted in Proton Drive.`;
        const held = (d: ReturnType<typeof setup>, names: string[], items: number) => ({
            state: 'error',
            lastError: someMissing(d, names, items),
            filesMissing: { root: d.shown, names, items, message: someMissing(d, names, items) },
        });

        test(`a restore by copy that has made Photos with one of its two files trashes nothing, and holds on the other`, async () => {
            const d = setup();
            const copyBack = await lost(d);
            await copyBack('Docs');
            await copyBack('Photos', { onlyTheFolder: true });
            await copyBack('Photos/p.jpg'); // p2.jpg isn't copied yet

            await d.engine.reconcileNow(); // the timer's next pass
            await d.engine.reconcileNow();

            expect(d.calls.trashed).toEqual([]);
            expect(d.engine.getStatus()).toMatchObject(held(d, ['Photos/p2.jpg'], 1));

            // p2.jpg lands: everything goes on, with nothing uploaded again or trashed
            await copyBack('Photos/p2.jpg');
            await d.engine.reconcileNow();
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', lastError: null, filesMissing: null });
            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.uploads).toEqual([]);
            expect(d.nodes.has('vol~Photos/p2.jpg')).toBe(true);

            // A delete after that is the user's, as ever
            await rm(path.join(d.localRoot, 'Docs/a.txt'));
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([['vol~Docs/a.txt']]);
        });

        test('a full restore ends the hold, and the pass after it syncs as usual', async () => {
            const d = setup();
            const copyBack = await lost(d);
            await copyBack('Docs');
            await copyBack('Photos');
            await d.files.writeLocal('Docs/new.txt', 'new');

            await d.engine.reconcileNow();

            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', lastError: null, filesMissing: null });
            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.uploads).toEqual(['Docs/new.txt']);
            expect(stateDb.getMeta(FILES_HOLD)).toBeNull(); // looked at: the hold is over
            await rm(path.join(d.localRoot, 'Photos/p.jpg'));
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([['vol~Photos/p.jpg']]);
        });

        test('the hold, and the look at what is missing after it, survive a restart of the daemon', async () => {
            const d = setup();
            const copyBack = await lost(d);
            await copyBack('Docs'); // Photos still missing

            let engine = d.restart();
            expect(engine.getStatus()).toMatchObject(held(d, ['Photos'], 3)); // before any pass
            await engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(engine.getStatus()).toMatchObject(held(d, ['Photos'], 3));

            // Photos made, with one of its files, and the daemon restarted before the pass that would look at it
            await copyBack('Photos', { onlyTheFolder: true });
            await copyBack('Photos/p.jpg');
            expect(engine.getStatus().filesMissing).toBeNull(); // every top-level item waited for is there
            engine = d.restart();
            await engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(engine.getStatus()).toMatchObject(held(d, ['Photos/p2.jpg'], 1));

            await copyBack('Photos/p2.jpg');
            engine = d.restart();
            await engine.reconcileNow();
            expect(engine.getStatus()).toMatchObject({ state: 'idle', lastError: null, filesMissing: null });
            expect(d.calls.trashed).toEqual([]);
        });

        test('the look at what is missing runs after a pass that fails too', async () => {
            const d = setup();
            const copyBack = await lost(d);
            await copyBack('Docs');
            await copyBack('Photos', { onlyTheFolder: true });
            await copyBack('Photos/p.jpg');

            d.failNext('iterateFolderChildren'); // the network drops as the pass starts listing
            await d.engine.reconcileNow();

            // Held again by that pass itself, with no pass after it
            expect(d.engine.getStatus()).toMatchObject(held(d, ['Photos/p2.jpg'], 1));
            expect(d.calls.trashed).toEqual([]);
        });

        test('until a look has run, every pass after a hold takes nothing missing for a delete', async () => {
            const d = setup();
            const copyBack = await lost(d);
            await copyBack('Docs');
            await copyBack('Photos', { onlyTheFolder: true });
            await copyBack('Photos/p.jpg');
            // The first pass fails, and so does its look (a disk error, say): no hold, but the look is still due
            d.failNext('iterateFolderChildren');
            const look = spyOn(d.engine as any, 'missingRecordedItems').mockImplementationOnce(() => {
                throw new Error('Input/output error');
            });
            try {
                await d.engine.reconcileNow();
            } finally {
                look.mockRestore();
            }
            expect(d.engine.getStatus().filesMissing).toBeNull();
            expect(stateDb.getMeta(FILES_HOLD)).not.toBeNull();

            // The next pass walks the folder, finds p2.jpg missing, and leaves it alone, then holds on it
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.engine.getStatus()).toMatchObject(held(d, ['Photos/p2.jpg'], 1));
        });

        // I1: a local change seen after the hold ended, before a pass has looked: a copy cancelled part-way writes a file
        // and removes it again, which the watcher reports as a delete of that recorded file
        test(`a file written and removed again by a cancelled copy after the hold ends isn't taken for a delete`, async () => {
            const d = setup();
            const copyBack = await lost(d);
            await copyBack('Photos');
            await copyBack('Docs', { onlyTheFolder: true });
            await copyBack('Docs/a.txt');
            expect(d.engine.getStatus().filesMissing).toBeNull(); // every top-level item waited for is back

            await writeFile(path.join(d.localRoot, 'Docs/b.txt'), 'part of'); // the copy of b.txt, cancelled
            await rm(path.join(d.localRoot, 'Docs/b.txt'));
            await (d.engine as any).handleLocalFileChange('Docs/b.txt');

            expect(d.calls.trashed).toEqual([]);
            expect(stateDb.getItemByPath('Docs/b.txt')).not.toBeNull();
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.engine.getStatus()).toMatchObject(held(d, ['Docs/b.txt'], 1));
        });

        test('while held, the status and local changes look at what is missing at most once a second; a pass looks afresh', async () => {
            const d = setup({ cacheMs: 1000 });
            const copyBack = await lost(d);
            const looks = spyOn(stateDb, 'countItemsUnder'); // once for each item held, at each look
            const start = Date.now();
            try {
                setSystemTime(start);
                for (let i = 0; i < 5; i++) {
                    d.engine.getStatus();
                    await (d.engine as any).handleLocalFileChange(`New${i}.txt`);
                }
                expect(looks.mock.calls.length).toBeLessThanOrEqual(2); // Docs and Photos, once
                looks.mockClear();
                setSystemTime(start + 1500);
                d.engine.getStatus();
                d.engine.getStatus();
                expect(looks.mock.calls.length).toBe(2);

                // Back: the status may say so up to a second later, but the next pass looks afresh
                await copyBack('Docs');
                await copyBack('Photos');
                expect(d.engine.getStatus().filesMissing).not.toBeNull();
                await d.engine.reconcileNow();
                expect(d.engine.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
                expect(d.calls.trashed).toEqual([]);
            } finally {
                setSystemTime();
                looks.mockRestore();
            }
        });

        test('while the files move to a new folder, a saved hold is neither taken up nor said', async () => {
            const d = setup();
            await lost(d);
            const said = d.warnings.filter((w) => w === missing(d.place)).length;
            // A move cut short, which the daemon finishes before syncing
            stateDb.setMeta(SYNC_DIR_MOVING, JSON.stringify({ from: d.shown, to: path.join(tempDir, 'New') }));

            const engine = d.restart();
            expect(engine.getStatus().filesMissing).toBeNull();
            await expect(engine.confirmFilesMissingDeleted({ root: d.shown, names: ['Docs', 'Photos'] })).rejects.toMatchObject({
                status: 409,
                message: 'Proton Drive is busy moving files',
            });
            expect(d.warnings.filter((w) => w === missing(d.place))).toHaveLength(said);

            stateDb.deleteMeta(SYNC_DIR_MOVING);
            expect(engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['Docs', 'Photos'] } });
            expect(d.calls.trashed).toEqual([]);
        });

        test("the messages say what is missing, and where, in the user's terms", () => {
            expect(missingPlace('/home/u/ProtonDrive', '/home/u')).toBe('~/ProtonDrive');
            expect(missingPlace('/home/u', '/home/u/')).toBe('~');
            expect(missingPlace('/home/user/ProtonDrive', '/home/u')).toBe('/home/user/ProtonDrive');
            expect(missingPlace('/mnt/disk/ProtonDrive', '/home/u')).toBe('/mnt/disk/ProtonDrive');
            const where = '~/ProtonDrive';
            expect(filesMissingMessage(where)).toBe("Proton Drive's files are missing from ~/ProtonDrive. Nothing was deleted in Proton Drive.");
            expect(filesMissingMessage(where, { names: ['Docs', 'Photos'], items: 9, whole: true })).toBe(filesMissingMessage(where));
            expect(filesMissingMessage(where, { names: ['Photos'], items: 3, whole: false })).toBe(
                'Photos is missing from ~/ProtonDrive. Nothing was deleted in Proton Drive.',
            );
            expect(filesMissingMessage(where, { names: ['Docs/b.txt', 'Photos'], items: 4, whole: false })).toBe(
                '4 items are missing from ~/ProtonDrive. Nothing was deleted in Proton Drive.',
            );
        });

        test('confirming after a partial return trashes exactly what the dialog counted, and holds on anything else missing', async () => {
            const d = setup();
            const copyBack = await lost(d);
            await copyBack('Docs', { onlyTheFolder: true });
            await copyBack('Docs/a.txt'); // Docs/b.txt isn't back, and Photos isn't either
            await d.engine.reconcileNow();
            const shownBefore = d.engine.getStatus().filesMissing;
            expect(shownBefore).toEqual({ root: d.shown, names: ['Photos'], items: 3, message: someMissing(d, ['Photos'], 3) });

            expect(await confirmShown(d)).toEqual(shownBefore!);
            await d.engine.holdForMove(); // waits for the pass the confirmation started
            d.engine.releaseHold();

            expect(d.calls.trashed).toEqual([['vol~Photos']]); // the 3 items counted: Photos, p.jpg and p2.jpg
            expect(d.nodes.has('vol~Docs/b.txt')).toBe(true);
            expect(d.engine.getStatus()).toMatchObject(held(d, ['Docs/b.txt'], 1));

            // That one can be confirmed in turn
            await confirmShown(d);
            await d.engine.holdForMove();
            d.engine.releaseHold();
            expect(d.calls.trashed).toEqual([['vol~Photos'], ['vol~Docs/b.txt']]);
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', lastError: null, filesMissing: null });
        });

        test('a confirmation must name exactly what is missing: anything else is refused (409) and deletes nothing', async () => {
            const d = setup();
            await synced(d);
            await rm(path.join(d.localRoot, 'Docs'), { recursive: true });
            await rm(path.join(d.localRoot, 'Photos'), { recursive: true });
            await d.engine.reconcileNow();

            for (const wrong of [
                { root: d.shown, names: ['Docs'] },
                { root: d.shown, names: ['Docs', 'Photos', 'Notes'] },
                { root: path.join(tempDir, 'Elsewhere'), names: ['Docs', 'Photos'] },
            ]) {
                await expect(d.engine.confirmFilesMissingDeleted(wrong)).rejects.toMatchObject({ status: 409 });
            }
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.engine.getStatus()).toMatchObject({
                state: 'error',
                lastError: missing(d.place), // all of them
                filesMissing: { names: ['Docs', 'Photos'], items: 5 },
            });

            // The same names in another order are the same confirmation
            expect(await d.engine.confirmFilesMissingDeleted({ root: d.shown, names: ['Photos', 'Docs'] })).toMatchObject({
                names: ['Docs', 'Photos'],
            });
            await d.engine.holdForMove();
            d.engine.releaseHold();
            expect(d.calls.trashed.flat().sort()).toEqual(['vol~Docs', 'vol~Photos']);
        });

        test('being held again after the files came back says what is still missing once, and a new loss is said anew', async () => {
            const notices: string[] = [];
            const notify = spyOn(notifications, 'sendDesktopNotification').mockImplementation((n) => {
                notices.push(`${n.title}: ${n.body}`);
            });
            try {
                await heldAgainSaid(notices);
            } finally {
                notify.mockRestore();
            }
        });
        const heldAgainSaid = async (notices: string[]) => {
            const d = setup();
            // Told as everything missing: the warning, the activity entry and the notification go together
            const saidMissing = () => d.warnings.filter((w) => w === missing(d.place));
            const copyBack = await lost(d);
            expect(saidMissing()).toHaveLength(1);
            expect(notices).toEqual([`Proton Drive: files missing: ${missing(d.place)}`]);
            await copyBack('Docs');
            await copyBack('Photos', { onlyTheFolder: true });
            await d.engine.reconcileNow();
            await d.engine.reconcileNow();
            // Held again on Photos/p.jpg and p2.jpg: told once, as what is still missing, not as everything missing
            expect(saidMissing()).toHaveLength(1);
            const still = `Photos/p.jpg and Photos/p2.jpg are still missing from ${d.place} after the files came back. Nothing was deleted in Proton Drive; Proton Drive waits for them.`;
            const stillMissing = stateDb.listActivity(50).filter((a) => a.details.includes('still missing from'));
            expect(stillMissing.map((a) => a.details)).toEqual([still]);
            // And one notification for it, like the first
            expect(notices).toEqual([`Proton Drive: files missing: ${missing(d.place)}`, `Proton Drive: files still missing: ${still}`]);

            // Back, then the whole folder gone again before a pass looked: a new loss, said again
            await copyBack('Photos/p.jpg');
            await copyBack('Photos/p2.jpg');
            expect(d.engine.getStatus().filesMissing).toBeNull();
            await rename(d.localRoot, path.join(tempDir, 'away again'));
            await d.engine.reconcileNow();
            expect(saidMissing()).toHaveLength(2);
            expect(notices).toHaveLength(3);
            expect(d.calls.trashed).toEqual([]);
        };

        // Keeps what the status says is missing in Proton Drive, online-only, as the app does
        const keepShown = (d: ReturnType<typeof setup>, engine = d.engine) =>
            engine.keepFilesMissingOnlineOnly(engine.getStatus().filesMissing!);
        // The pass a choice started has run
        const settled = async (d: ReturnType<typeof setup>) => {
            await d.engine.holdForMove();
            d.engine.releaseHold();
        };

        test('kept online-only, what was kept on this device (here the whole drive) is not downloaded again', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            d.add('Photos/p.jpg', 'p');
            d.engine.availability.setPin(d.root.uid, 'pinned', false); // as a fresh install has it
            await d.engine.reconcileNow();
            expect(await d.files.exists('Photos/p.jpg')).toBe(true);
            await rm(d.localRoot, { recursive: true, force: true });
            await d.engine.reconcileNow();
            expect(d.engine.getStatus().filesMissing).toMatchObject({ names: ['Docs', 'Photos'], items: 4 });

            await keepShown(d);
            await settled(d);
            await d.engine.reconcileNow();

            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.downloads.sort()).toEqual(['Docs/a.txt', 'Photos/p.jpg']); // the first sync only
            expect(await readdir(d.localRoot)).toEqual([]);
            expect(stateDb.getAllItems()).toEqual([]);
            expect(d.engine.availability.stateOf('Docs')).toBe('online-only');
            expect(d.engine.availability.stateOf('Photos/p.jpg')).toBe('online-only');
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', lastError: null, filesMissing: null });
            // Something new in the cloud still comes down, as the whole drive is still kept
            d.add('New.txt', 'n');
            await d.engine.reconcileNow();
            expect(await d.files.exists('New.txt')).toBe(true);
        });

        test('a restore from an older backup without some files can keep those online-only', async () => {
            const d = setup();
            const copyBack = await lost(d);
            await copyBack('Docs');
            await copyBack('Photos', { onlyTheFolder: true });
            await copyBack('Photos/p.jpg'); // the backup predates p2.jpg
            await d.engine.reconcileNow();
            await d.engine.reconcileNow();
            expect(d.engine.getStatus()).toMatchObject(held(d, ['Photos/p2.jpg'], 1));

            expect(await keepShown(d)).toMatchObject({ names: ['Photos/p2.jpg'], items: 1 });
            await settled(d);
            await d.engine.reconcileNow();

            expect(d.calls.trashed).toEqual([]);
            expect(d.nodes.has('vol~Photos/p2.jpg')).toBe(true);
            expect(await d.files.exists('Photos/p2.jpg')).toBe(false); // Photos is kept on this device, p2.jpg isn't
            expect(d.calls.downloads.filter((p) => p === 'Photos/p2.jpg')).toEqual(['Photos/p2.jpg']); // the first sync only
            expect(stateDb.getItemByPath('Photos/p2.jpg')).toBeNull();
            expect(stateDb.getItemByPath('Photos/p.jpg')).not.toBeNull();
            expect(d.engine.availability.stateOf('Photos/p2.jpg')).toBe('online-only');
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', lastError: null, filesMissing: null });
            // A delete after that is the user's, as ever
            await rm(path.join(d.localRoot, 'Photos/p.jpg'));
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([['vol~Photos/p.jpg']]);
        });

        test('keeping them online-only must name exactly what is missing: anything else is refused (409) and changes nothing', async () => {
            const d = setup();
            await synced(d);
            const records = stateDb.getAllItems();
            await rm(path.join(d.localRoot, 'Docs'), { recursive: true });
            await rm(path.join(d.localRoot, 'Photos'), { recursive: true });
            await d.engine.reconcileNow();

            for (const wrong of [
                { root: d.shown, names: ['Docs'] },
                { root: d.shown, names: ['Docs', 'Photos', 'Notes'] },
                { root: path.join(tempDir, 'Elsewhere'), names: ['Docs', 'Photos'] },
            ]) {
                await expect(d.engine.keepFilesMissingOnlineOnly(wrong)).rejects.toMatchObject({ status: 409 });
            }
            expect(stateDb.getAllItems()).toEqual(records);
            expect(d.engine.availability.stateOf('Docs')).toBe('pinned');
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.engine.getStatus()).toMatchObject({ state: 'error', filesMissing: { names: ['Docs', 'Photos'], items: 5 } });

            // The same names in another order are the same choice
            expect(await d.engine.keepFilesMissingOnlineOnly({ root: d.shown, names: ['Photos', 'Docs'] })).toMatchObject({
                names: ['Docs', 'Photos'],
            });
            await settled(d);
            expect(d.calls.trashed).toEqual([]);
            expect(d.engine.getStatus()).toMatchObject({ state: 'idle', filesMissing: null });
        });

        test('keeping them online-only with nothing missing, or while the files move, is refused (409)', async () => {
            const d = setup();
            await expect(d.engine.keepFilesMissingOnlineOnly({ root: d.shown, names: ['Docs'] })).rejects.toMatchObject({ status: 409 });
            await lost(d);
            stateDb.setMeta(SYNC_DIR_MOVING, JSON.stringify({ from: d.shown, to: path.join(tempDir, 'New') }));
            const engine = d.restart();
            await expect(engine.keepFilesMissingOnlineOnly({ root: d.shown, names: ['Docs', 'Photos'] })).rejects.toMatchObject({
                status: 409,
                message: 'Proton Drive is busy moving files',
            });
            stateDb.deleteMeta(SYNC_DIR_MOVING);
            expect(stateDb.getAllItems().length).toBeGreaterThan(0);
            expect(engine.getStatus().filesMissing).toMatchObject({ names: ['Docs', 'Photos'] });
        });
    });

    // #47: a file uploaded from this computer was recorded but left out of the remote index until a later pass listed its
    // folder, so freeing it right away hid it from the drive ("Not in Proton Drive"). An upload, a new node or a new
    // revision, now goes into the index at once, as a listing would put it there.
    describe('an upload is in the remote index at once (#47)', () => {
        const setup = () => {
            const drive = makeMockDrive();
            const localRoot = stateDb.getSettings().syncDir;
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
            });
            return { ...drive, engine, localRoot, files: localFiles(stateDb, () => localRoot), local: (rel: string) => path.join(localRoot, rel) };
        };
        const sha1Of = (content: string) => new Bun.CryptoHasher('sha1').update(content).digest('hex');
        // Freed right after its upload, a file is online-only: the index has it, status says so, and a pin brings it back
        const freedRightAway = async (d: ReturnType<typeof setup>, folder: string, name: string, content: string) => {
            const rel = `${folder}/${name}`;
            const entry = d.engine.remoteIndex.getByPath(rel);
            expect(entry).toMatchObject({ type: 'file', name, size: Buffer.byteLength(content), sha1: sha1Of(content) });
            expect((await d.engine.setAvailability(folder, 'free')).state).toBe('online-only');
            expect(await d.files.exists(rel)).toBe(false);
            expect(d.engine.remoteIndex.getByPath(rel)).toMatchObject({ name, type: 'file', size: Buffer.byteLength(content), mtimeMs: entry!.mtimeMs });
            expect(await d.engine.availabilityOf(rel)).toBe('online-only');
            await d.engine.setAvailability(rel, 'pin');
            expect(await readFile(d.local(rel), 'utf8')).toBe(content);
            expect(d.calls.trashed).toEqual([]);
        };

        test(`a file the watcher uploads, freed right away, stays in the drive as online-only`, async () => {
            const d = setup();
            await d.engine.reconcileNow(); // an empty drive
            const content = 'written here, then freed';
            await d.files.writeLocal('fod2-test/a.txt', content);

            await (d.engine as any).handleLocalFileChange('fod2-test');
            await (d.engine as any).handleLocalFileChange('fod2-test/a.txt');

            expect(d.calls.uploads).toEqual(['fod2-test/a.txt']);
            await freedRightAway(d, 'fod2-test', 'a.txt', content);
        });

        test(`a file a sync pass uploads, freed right away, stays in the drive as online-only`, async () => {
            const d = setup();
            const content = 'new on this computer';
            await d.files.writeLocal('Docs/n.txt', content);

            await d.engine.reconcileNow();

            expect(d.calls.uploads).toEqual(['Docs/n.txt']);
            await freedRightAway(d, 'Docs', 'n.txt', content);
        });

        test(`the folders made on the way for a file are in the index with it`, async () => {
            const d = setup();
            await d.engine.reconcileNow();
            const content = 'deep';
            await d.files.writeLocal('A/B/c.txt', content);

            await (d.engine as any).handleLocalFileChange('A/B/c.txt'); // only the file: its folders are made for it

            expect(d.engine.remoteIndex.listChildren('').map((e) => e.name)).toEqual(['A']);
            expect(d.engine.remoteIndex.listChildren('A').map((e) => e.name)).toEqual(['B']);
            await freedRightAway(d, 'A/B', 'c.txt', content);
            expect(d.engine.remoteIndex.listChildren('A').map((e) => e.name)).toEqual(['B']);
        });

        test(`a new revision, from the watcher or a pass, updates the size, time and checksum in the index`, async () => {
            const d = setup();
            await d.engine.reconcileNow();
            await d.files.writeLocal('a.txt', 'v1');
            await (d.engine as any).handleLocalFileChange('a.txt');
            const uid = d.engine.remoteIndex.getByPath('a.txt')!.uid;
            const edit = async (content: string, at: number) => {
                await writeFile(d.local('a.txt'), content);
                await utimes(d.local('a.txt'), at, at);
                return { uid, size: Buffer.byteLength(content), sha1: sha1Of(content), mtimeMs: at * 1000 };
            };

            const second = await edit('the second version', 1_700_000_000);
            await (d.engine as any).handleLocalFileChange('a.txt');
            expect(d.engine.remoteIndex.getByPath('a.txt')).toMatchObject(second);

            const third = await edit('a third version, longer still', 1_700_000_100);
            await d.engine.reconcileNow(); // lists the root first, then uploads
            expect(d.engine.remoteIndex.getByPath('a.txt')).toMatchObject(third);
            expect(d.calls.uploads).toEqual(['a.txt', 'a.txt', 'a.txt']);
        });

        test('a new revision of a node the index dropped meanwhile (a cloud delete event) does not put it back', async () => {
            const d = setup();
            await d.engine.reconcileNow();
            await d.files.writeLocal('a.txt', 'v1');
            await (d.engine as any).handleLocalFileChange('a.txt');
            d.engine.remoteIndex.removeSubtree(d.engine.remoteIndex.getByPath('a.txt')!.uid); // as a NodeDeleted event does

            await d.files.writeLocal('a.txt', 'v2, uploaded as the delete arrives');
            await (d.engine as any).handleLocalFileChange('a.txt');

            expect(d.calls.uploads).toEqual(['a.txt', 'a.txt']);
            expect(d.engine.remoteIndex.getByPath('a.txt')).toBeNull();
        });

        test('a conflict copy is in the index once uploaded', async () => {
            const d = setup();
            d.add('Docs/doc.txt', 'base');
            await d.engine.reconcileNow();
            await d.engine.setAvailability('Docs', 'pin');
            expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('base');
            // Both sides change: the cloud on another device, the local copy here
            const node = d.nodes.get('vol~Docs/doc.txt')!;
            d.nodes.set(node.uid, makeMockNode({ uid: node.uid, parentUid: node.parentUid, nameStr: 'doc.txt', type: NodeType.File, content: 'cloud edit' }));
            await d.files.writeLocal('Docs/doc.txt', 'my edit');

            await d.engine.reconcileNow();

            const copy = stateDb.getAllItems().find((i) => i.localRelPath.startsWith('Docs/doc (conflict '));
            expect(copy).toBeDefined();
            expect(d.engine.remoteIndex.getByPath(copy!.localRelPath)).toMatchObject({
                uid: copy!.nodeUid,
                type: 'file',
                size: Buffer.byteLength('my edit'),
                sha1: sha1Of('my edit'),
            });
            await freedRightAway(d, 'Docs', path.posix.basename(copy!.localRelPath), 'my edit');
        });
    });

    // #51: a copy that stalls longer than the watcher's debounce used to upload the half-written file as a new revision.
    // A changed file now uploads only once it has stayed as it is for a while (longer each time it is seen growing).
    describe('a file still being written (#51)', () => {
        describe('in the sync folder', () => {
            // The engine's settle clock runs ahead of the real one by what advance() adds; the looks it schedules run
            // when advance() reaches them
            // quietMs: the wait (2 s by default here)
            const setup = (opts: { quietMs?: number } = {}) => {
                const drive = makeMockDrive();
                let offset = 0;
                const now = () => Date.now() + offset;
                let looks: Array<{ at: number; run: () => Promise<void> }> = [];
                const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                    settle: {
                        quietMs: opts.quietMs ?? 2000,
                        maxQuietMs: 16_000,
                        maxWaitMs: 120_000,
                        now,
                        schedule: (run, delayMs) => {
                            const look = { at: now() + delayMs, run };
                            looks.push(look);
                            return () => {
                                looks = looks.filter((l) => l !== look);
                            };
                        },
                    },
                });
                const advance = async (ms: number) => {
                    offset += ms;
                    const due = looks.filter((l) => l.at <= now());
                    looks = looks.filter((l) => !due.includes(l));
                    await Promise.all(due.map((l) => l.run()));
                };
                const files = localFiles(stateDb, () => engine.localRoot());
                const local = (rel: string) => path.join(engine.localRoot(), rel);
                const changed = (rel: string) => (engine as any).handleLocalFileChange(rel) as Promise<void>;
                return { ...drive, engine, advance, files, local, changed, pendingLooks: () => looks.length };
            };
            // Something on Proton Drive already, so that the folder never reads as missing its files (#45)
            const started = async (opts: { quietMs?: number } = {}) => {
                const d = setup(opts);
                d.add('Kept.txt', 'kept');
                d.engine.availability.setPin(d.root.uid, 'pinned', false);
                await d.engine.reconcileNow();
                d.calls.uploads.length = 0;
                return d;
            };

            test('a file that grows across several looks uploads once, when it is complete', async () => {
                const d = await started();
                await d.files.writeLocal('big.bin', 'part 1;');
                await d.changed('big.bin'); // the watcher, once the copy stalls
                expect(d.calls.uploads).toEqual([]);

                await d.advance(1000);
                appendFileSync(d.local('big.bin'), ' part 2;');
                await d.changed('big.bin');
                await d.engine.reconcileNow(); // a pass meanwhile leaves it alone too
                expect(d.calls.uploads).toEqual([]);

                await d.advance(3000); // stalled again, longer than the first wait
                appendFileSync(d.local('big.bin'), ' part 3.');
                await d.changed('big.bin');
                await d.advance(4000);
                expect(d.calls.uploads).toEqual([]); // seen growing twice: it waits longer each time

                await d.advance(8000);
                expect(d.calls.uploads).toEqual(['big.bin']);
                expect([...d.nodes.values()].find((n) => n.parentUid === d.root.uid && d.nameOf(n) === 'big.bin')?.content).toBe(
                    'part 1; part 2; part 3.',
                );
                await d.engine.reconcileNow();
                expect(d.calls.uploads).toEqual(['big.bin']);
                expect(d.pendingLooks()).toBe(0);
            });

            test('a file not in conflict that keeps changing still uploads once it has for 2 minutes', async () => {
                const d = await started();
                await d.files.writeLocal('busy.log', 'start\n');
                for (let i = 1; i <= 130 && d.calls.uploads.length === 0; i++) {
                    appendFileSync(d.local('busy.log'), `line ${i}\n`);
                    await d.changed('busy.log');
                    await d.advance(1000);
                }
                expect(d.calls.uploads).toEqual(['busy.log']);
            });

            test('a file saved in one go uploads once, a couple of seconds after the save', async () => {
                const d = await started();
                await d.files.writeLocal('note.txt', 'saved');
                await d.changed('note.txt');
                expect(d.calls.uploads).toEqual([]);

                await d.advance(2000);
                expect(d.calls.uploads).toEqual(['note.txt']);
                await d.changed('note.txt'); // a late watcher report changes nothing
                await d.engine.reconcileNow();
                expect(d.calls.uploads).toEqual(['note.txt']);
            });

            const cloudNamed = (d: ReturnType<typeof setup>, name: string) =>
                [...d.nodes.values()].filter((n) => n.parentUid === d.root.uid && d.nameOf(n) === name);
            const conflictCopies = (d: ReturnType<typeof setup>) =>
                [...d.nodes.values()].filter((n) => n.parentUid === d.root.uid && d.nameOf(n).includes(' (conflict '));

            test('a new file where Proton Drive has another of that name meets the conflict handling once it settles', async () => {
                const d = await started();
                d.add('doc.txt', 'theirs'); // since the last listing: the root is pinned, and it would come down
                await d.files.writeLocal('doc.txt', 'mine');
                await d.changed('doc.txt');
                await d.engine.reconcileNow();
                expect(conflictCopies(d)).toEqual([]);

                await d.advance(2000);
                expect(conflictCopies(d).map((n) => n.content)).toEqual(['mine']);
                expect(cloudNamed(d, 'doc.txt')[0]?.content).toBe('theirs');
                expect(d.pendingLooks()).toBe(0);
            });

            // cp -a or rsync of files whose times are ahead (a camera's SD card, say): its own mtime never says it
            // settled, and the look that settles it must not schedule another
            test('a file with an mtime in the future settles, meets the conflict handling, and is not looked at again', async () => {
                stateDb.updateSettings({ conflictStrategy: 'prompt' });
                const d = await started();
                d.add('extra.txt', 'theirs'); // since the last listing
                await d.files.writeLocal('extra.txt', 'mine');
                const tomorrow = new Date(Date.now() + 24 * 60 * 60_000);
                await utimes(d.local('extra.txt'), tomorrow, tomorrow);
                await d.changed('extra.txt');

                await d.advance(2000);
                expect(stateDb.listConflicts().map((c) => c.localRelPath)).toEqual(['extra.txt']);
                expect(d.pendingLooks()).toBe(0);
                await d.engine.reconcileNow(); // a pass after: settled already, by its ctime
                expect(d.pendingLooks()).toBe(0);
                expect(d.calls.uploads).toEqual([]);
            });

            test('a file deleted while it waits uploads nothing, and is not looked at again', async () => {
                const d = await started();
                await d.files.writeLocal('gone.txt', 'half');
                await d.changed('gone.txt');
                await rm(d.local('gone.txt'));
                await d.changed('gone.txt');
                expect(d.pendingLooks()).toBe(0);

                await d.advance(20_000);
                expect(d.calls.uploads).toEqual([]);
                expect(d.calls.trashed).toEqual([]);
            });

            test('a file renamed while it waits uploads once, under its new name', async () => {
                const d = await started();
                await d.files.writeLocal('draft.txt', 'text');
                await d.changed('draft.txt');
                await rename(d.local('draft.txt'), d.local('final.txt'));
                await d.changed('draft.txt');
                await d.changed('final.txt');

                await d.advance(2000);
                expect(d.calls.uploads).toEqual(['final.txt']);
                await d.engine.reconcileNow();
                expect(d.calls.uploads).toEqual(['final.txt']);
                expect(d.pendingLooks()).toBe(0);
            });

            test('after a restart, a file last changed longer ago than the wait uploads at the first look', async () => {
                const d = await started({ quietMs: 50 });
                await d.files.writeLocal('old.txt', 'written while the daemon was down');
                await Bun.sleep(80); // by the system clock, as file times are; the settle clock is not moved

                await d.engine.reconcileNow();
                expect(d.calls.uploads).toEqual(['old.txt']);
                expect(d.pendingLooks()).toBe(0);
            });

            test('stop() calls off the looks, and waitForRunningLooks waits for one already running', async () => {
                const d = await started();
                await d.files.writeLocal('a.txt', 'a');
                await d.changed('a.txt');
                expect(d.pendingLooks()).toBe(1);
                await d.engine.stop();
                expect(d.pendingLooks()).toBe(0);

                // A look whose upload is held: waitForRunningLooks returns only once it is done, or at its timeout
                await d.engine.start({ backgroundInitialReconcile: false });
                await d.files.writeLocal('b.txt', 'b');
                await d.changed('b.txt');
                const sdk = d.sdk as any;
                const real = sdk.getFileUploader.bind(sdk);
                let release!: () => void;
                const held = new Promise<void>((resolve) => (release = resolve));
                sdk.getFileUploader = async (...args: unknown[]) => {
                    await held;
                    return real(...args);
                };
                const looking = d.advance(2000);
                await Bun.sleep(20);
                await d.engine.stop(); // never waits for it (holdForMove does, within its timeout)
                expect(await d.engine.waitForRunningLooks(20)).toBe(false);
                let done = false;
                const waiting = d.engine.waitForRunningLooks().then(() => (done = true));
                await Bun.sleep(20);
                expect(done).toBe(false);
                release();
                await Promise.all([looking, waiting]);
                expect(done).toBe(true);
                expect(d.calls.uploads).toContain('b.txt');
            });

            test('holdForMove still gives up after its timeout while a look is uploading', async () => {
                const d = await started();
                await d.files.writeLocal('big.bin', 'big');
                await d.changed('big.bin');
                const sdk = d.sdk as any;
                const real = sdk.getFileUploader.bind(sdk);
                let release!: () => void;
                const held = new Promise<void>((resolve) => (release = resolve));
                sdk.getFileUploader = async (...args: unknown[]) => {
                    await held;
                    return real(...args);
                };
                const looking = d.advance(2000);
                await Bun.sleep(20);

                const outcome = await Promise.race([
                    d.engine.holdForMove({ timeoutMs: 200 }).then(
                        () => 'held',
                        (e: Error) => e.message,
                    ),
                    Bun.sleep(1500).then(() => 'still waiting'),
                ]);
                expect(outcome).toBe('Proton Drive is still busy syncing; try again in a moment');
                release();
                await looking;
                expect(d.calls.uploads).toEqual(['big.bin']);
            });

            test('waitForSettling (a one-off sync) waits for a file being written to upload, and says how many still wait', async () => {
                const drive = makeMockDrive();
                drive.add('Kept.txt', 'kept');
                const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                    settle: { quietMs: 100 }, // real timers
                });
                engine.availability.setPin(drive.root.uid, 'pinned', false);
                await engine.reconcileNow();
                await localFiles(stateDb, () => engine.localRoot()).writeLocal('new.txt', 'new');
                await engine.reconcileNow();
                expect(drive.calls.uploads).toEqual([]);

                expect(await engine.waitForSettling(5000)).toBe(0);
                expect(drive.calls.uploads).toEqual(['new.txt']);

                // One that keeps changing outlasts a short wait: it is counted, and stop() calls its look off
                appendFileSync(path.join(engine.localRoot(), 'new.txt'), ' more');
                await (engine as any).handleLocalFileChange('new.txt');
                expect(await engine.waitForSettling(10)).toBe(1);
                await engine.stop();
                expect(drive.calls.uploads).toEqual(['new.txt']);
            });

            test('a file that never stops changing still uploads after 2 minutes, and then at most every 2 minutes', async () => {
                const d = await started();
                await d.files.writeLocal('log.txt', 'line 0\n');
                await d.changed('log.txt');
                for (let second = 1; second <= 119; second++) {
                    await d.advance(1000);
                    appendFileSync(d.local('log.txt'), `line ${second}\n`);
                    await d.changed('log.txt');
                }
                expect(d.calls.uploads).toEqual([]);
                await d.advance(1000);
                appendFileSync(d.local('log.txt'), 'line 120\n');
                await d.changed('log.txt');
                expect(d.calls.uploads).toEqual(['log.txt']);

                for (let second = 121; second <= 230; second++) {
                    await d.advance(1000);
                    appendFileSync(d.local('log.txt'), `line ${second}\n`);
                    await d.changed('log.txt');
                }
                expect(d.calls.uploads).toEqual(['log.txt']); // not again within 2 minutes
                for (let second = 231; second <= 245; second++) {
                    await d.advance(1000);
                    appendFileSync(d.local('log.txt'), `line ${second}\n`);
                    await d.changed('log.txt');
                }
                expect(d.calls.uploads).toEqual(['log.txt', 'log.txt']);
            });

            test('an edit of a synced file waits the same way, and a file not changed since its sync never waits', async () => {
                const d = await started();
                expect(d.pendingLooks()).toBe(0); // Kept.txt, just downloaded, is as its record says
                await d.files.writeLocal('Kept.txt', 'kept, half');
                await d.engine.reconcileNow();
                expect(d.calls.uploads).toEqual([]);
                appendFileSync(d.local('Kept.txt'), ' and the rest');
                await d.changed('Kept.txt');
                expect(d.calls.uploads).toEqual([]);

                await d.advance(4000);
                expect(d.calls.uploads).toEqual(['Kept.txt']);
                expect(d.nodes.get(d.uid('Kept.txt'))?.content).toBe('kept, half and the rest');
                await d.engine.reconcileNow();
                expect(d.pendingLooks()).toBe(0);
            });
        });
    });

    // Projects is deleted or trashed in the cloud (on the web, or on another device) while this computer holds things
    // in it that exist nowhere else: they must survive, in the desktop Trash or where they are (issue #16)
    describe('cloud-side deletes', () => {
        const activity = () => stateDb.listActivity(500).map((a) => a.details);
        // Projects downloaded through the engine, so the records are real. The desktop Trash is a fake that records
        // what it is handed and, when it works, moves it into tempDir/Trash.
        const downloadedProjects = async (trashWorks = true) => {
            const drive = makeMockDrive();
            const trashDir = path.join(tempDir, 'Trash');
            const handedToTrash: string[] = [];
            const moveToDesktopTrash = async (fullPath: string) => {
                handedToTrash.push(fullPath);
                if (!trashWorks) {
                    return false;
                }
                await mkdir(trashDir, { recursive: true });
                await rename(fullPath, path.join(trashDir, path.basename(fullPath)));
                return true;
            };
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
                moveToDesktopTrash,
            });
            drive.add('Projects/readme.txt', 'readme');
            drive.add('Projects/app/index.ts', 'index');
            drive.add('Projects/notes.txt', 'synced version');
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.reconcileNow();
            expect(drive.calls.downloads.sort()).toEqual(['Projects/app/index.ts', 'Projects/notes.txt', 'Projects/readme.txt']);
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            const trashed = () => handedToTrash.map((p) => path.relative(engine.localRoot(), p)).sort();
            return { ...drive, engine, files: localFiles(stateDb, () => engine.localRoot()), local, trashDir, trashed };
        };
        type Drive = Awaited<ReturnType<typeof downloadedProjects>>;
        // An ignored .git, which is never uploaded, and an edit that hasn't uploaded yet
        const addLocalOnly = async (d: Drive) => {
            await d.files.writeLocal('Projects/app/.git/HEAD', 'ref: refs/heads/main');
            await writeFile(d.local('Projects/notes.txt'), 'edited, not uploaded yet');
        };
        const goneFromCloud = (d: Drive, relPath: string) => {
            for (const uid of [...d.nodes.keys()]) {
                if (uid === `vol~${relPath}` || uid.startsWith(`vol~${relPath}/`)) {
                    d.nodes.delete(uid);
                }
            }
        };
        const event = (d: Drive, e: DriveEvent): Promise<void> => (d.engine as any).handleRemoteDriveEvent(e);
        // The three ways the engine learns of it, each after the cloud stopped listing Projects
        const cloudDeletes: Array<[string, (d: Drive) => Promise<void>]> = [
            ['a sync pass that no longer finds it', (d) => d.engine.reconcileNow()],
            [
                'a NodeDeleted event',
                (d) =>
                    event(d, {
                        type: DriveEventType.NodeDeleted,
                        nodeUid: 'vol~Projects',
                        parentNodeUid: d.root.uid,
                        treeEventScopeId: 'scope-main',
                        eventId: 'evt-deleted',
                    }),
            ],
            [
                'a NodeUpdated event saying it was trashed',
                (d) =>
                    event(d, {
                        type: DriveEventType.NodeUpdated,
                        nodeUid: 'vol~Projects',
                        parentNodeUid: d.root.uid,
                        isTrashed: true,
                        isShared: false,
                        treeEventScopeId: 'scope-main',
                        eventId: 'evt-trashed',
                    }),
            ],
        ];

        // The SDK answers where a node is from its cache, which a change it was never told of leaves stale for good: a
        // folder gone from its folder's listing, its cached copy still saying it is there, was left alone at every pass,
        // and kept every start from catching up (a recorded item it couldn't tell about). Its folder is listed again then,
        // and the server's list of what it holds is what decides
        test('a folder gone from its listing that the cache still has there is gone, once listed again', async () => {
            const d = await downloadedProjects();
            await addLocalOnly(d);
            const cached = d.nodes.get('vol~Projects')!;
            goneFromCloud(d, 'Projects');
            const getNode = d.sdk.getNode.bind(d.sdk);
            (d.sdk as any).getNode = async (uid: string) => (uid === 'vol~Projects' ? cached : getNode(uid));

            await d.engine.reconcileNow();

            expect(d.trashed()).toEqual(['Projects/app/.git', 'Projects/notes.txt']);
            expect(await d.files.exists('Projects')).toBe(false);
            expect(d.files.recordCount('Projects')).toBe(0);
        });

        test('one the listing has again, once listed again, stays where it is', async () => {
            const d = await downloadedProjects();
            const listings: string[] = [];
            const iterate = (d.sdk as any).iterateFolderChildren.bind(d.sdk);
            let missedOnce = false;
            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                const uid = typeof parent === 'string' ? parent : parent.uid;
                listings.push(uid);
                for await (const child of iterate(parent)) {
                    if (child.uid === 'vol~Projects' && !missedOnce) {
                        missedOnce = true; // a listing that missed it
                        continue;
                    }
                    yield child;
                }
            };

            await d.engine.reconcileNow();

            expect(missedOnce).toBe(true);
            expect(d.trashed()).toEqual([]);
            expect(await d.files.exists('Projects/readme.txt')).toBe(true);
            expect(d.files.recordCount('Projects')).toBeGreaterThan(0);
        });

        for (const [how, deleteInCloud] of cloudDeletes) {
            test(`${how}: an ignored .git and an unsynced edit go to the desktop Trash, the rest is removed`, async () => {
                const d = await downloadedProjects();
                await addLocalOnly(d);
                goneFromCloud(d, 'Projects');

                await deleteInCloud(d);

                // The topmost local-only things, not the folders holding them
                expect(d.trashed()).toEqual(['Projects/app/.git', 'Projects/notes.txt']);
                expect(await readFile(path.join(d.trashDir, '.git/HEAD'), 'utf8')).toBe('ref: refs/heads/main');
                expect(await readFile(path.join(d.trashDir, 'notes.txt'), 'utf8')).toBe('edited, not uploaded yet');
                expect(await d.files.exists('Projects')).toBe(false); // emptied, so removed
                expect(d.files.recordCount('Projects')).toBe(0);
                expect(activity()).toContain(
                    'Projects was removed from Proton Drive. 2 item(s) that existed only on this computer were moved to your Trash.',
                );
                // Nothing is trashed in the cloud or uploaded again afterwards
                await d.engine.reconcileNow();
                expect(d.calls.trashed).toEqual([]);
                expect(d.calls.uploads).toEqual([]);
                expect(await d.files.exists('Projects')).toBe(false);
            });

            test(`${how}: a fully synced folder is removed and the desktop Trash is never called`, async () => {
                const d = await downloadedProjects();
                goneFromCloud(d, 'Projects');

                await deleteInCloud(d);

                expect(d.trashed()).toEqual([]);
                expect(await d.files.exists('Projects')).toBe(false);
                expect(d.files.recordCount('Projects')).toBe(0);
                expect(activity().filter((a) => a.includes('was removed from Proton Drive'))).toEqual([]);
                await d.engine.reconcileNow();
                expect(d.calls.trashed).toEqual([]);
                expect(d.calls.uploads).toEqual([]);
            });

            test(`${how}: what the desktop Trash can't take stays in place, unrecorded, and uploads again`, async () => {
                const d = await downloadedProjects(false);
                await addLocalOnly(d);
                goneFromCloud(d, 'Projects');

                await deleteInCloud(d);

                expect(d.trashed()).toEqual(['Projects/app/.git', 'Projects/notes.txt']);
                expect(await readFile(d.local('Projects/app/.git/HEAD'), 'utf8')).toBe('ref: refs/heads/main');
                expect(await readFile(d.local('Projects/notes.txt'), 'utf8')).toBe('edited, not uploaded yet');
                expect(await d.files.exists('Projects/readme.txt')).toBe(false);
                expect(await d.files.exists('Projects/app/index.ts')).toBe(false);
                expect(d.files.recordCount('Projects')).toBe(0);
                // Where the user sees it: the sync folder
                const where = path.join(stateDb.getSettings().syncDir, 'Projects');
                expect(activity()).toContain(
                    `Projects was removed from Proton Drive. 2 item(s) that existed only on this computer were kept at ${where} and will upload again.`,
                );
                // A new local item from now on: the edit uploads (the ignored .git never does), nothing is trashed
                await d.engine.reconcileNow();
                expect(d.calls.trashed).toEqual([]);
                expect(d.calls.uploads).toEqual(['Projects/notes.txt']);
                expect(await readFile(d.local('Projects/app/.git/HEAD'), 'utf8')).toBe('ref: refs/heads/main');
            });
        }

        test('a folder made here and never uploaded goes to the desktop Trash as one item', async () => {
            const d = await downloadedProjects();
            await d.files.writeLocal('Projects/drafts/a.txt', 'a');
            await d.files.writeLocal('Projects/drafts/b.txt', 'b');
            goneFromCloud(d, 'Projects');

            await event(d, {
                type: DriveEventType.NodeDeleted,
                nodeUid: 'vol~Projects',
                parentNodeUid: d.root.uid,
                treeEventScopeId: 'scope-main',
                eventId: 'evt-deleted',
            });

            expect(d.trashed()).toEqual(['Projects/drafts']);
            expect((await readdir(path.join(d.trashDir, 'drafts'))).sort()).toEqual(['a.txt', 'b.txt']);
            expect(await d.files.exists('Projects')).toBe(false);
            expect(d.files.recordCount('Projects')).toBe(0);
            expect(activity()).toContain(
                'Projects was removed from Proton Drive. 1 item(s) that existed only on this computer were moved to your Trash.',
            );
        });

        test('a single edited file deleted in the cloud goes to the desktop Trash', async () => {
            const d = await downloadedProjects();
            await writeFile(d.local('Projects/notes.txt'), 'edited, not uploaded yet');
            goneFromCloud(d, 'Projects/notes.txt');

            await event(d, {
                type: DriveEventType.NodeDeleted,
                nodeUid: 'vol~Projects/notes.txt',
                parentNodeUid: 'vol~Projects',
                treeEventScopeId: 'scope-main',
                eventId: 'evt-deleted',
            });

            expect(d.trashed()).toEqual(['Projects/notes.txt']);
            expect(await readFile(path.join(d.trashDir, 'notes.txt'), 'utf8')).toBe('edited, not uploaded yet');
            expect(stateDb.getItemByPath('Projects/notes.txt')).toBeNull();
            expect(await d.files.exists('Projects/readme.txt')).toBe(true); // the rest of the folder is untouched
            expect(stateDb.getItemByPath('Projects/readme.txt')).not.toBeNull();
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.uploads).toEqual([]);
        });

        // A new item still uploading when its folder is deleted in the cloud is moved to the desktop Trash: the upload
        // finishing afterwards must not record it, or the next sync takes the missing item for a local delete
        for (const what of ['file', 'folder'] as const) {
            test(`a new ${what} still uploading when its folder is deleted in the cloud is not recorded once it went to the desktop Trash`, async () => {
                const d = await downloadedProjects();
                const made = what === 'file' ? 'Projects/new.txt' : 'Projects/newdir';
                let release!: () => void;
                const answer = new Promise<void>((resolve) => (release = resolve));
                let started!: () => void;
                const uploading = new Promise<void>((resolve) => (started = resolve));
                // The cloud has taken the new item, but its answer is still on the way back
                const sdk = d.sdk as any;
                if (what === 'file') {
                    const getFileUploader = sdk.getFileUploader;
                    sdk.getFileUploader = async (...args: unknown[]) => {
                        const uploader = await getFileUploader(...args);
                        return {
                            uploadFromStream: async (stream: unknown) => {
                                const result = await uploader.uploadFromStream(stream);
                                started();
                                await answer;
                                return result;
                            },
                        };
                    };
                } else {
                    const createFolder = sdk.createFolder;
                    sdk.createFolder = async (parent: unknown, name: string) => {
                        const folder = await createFolder(parent, name);
                        if (name === 'newdir') {
                            started();
                            await answer;
                        }
                        return folder;
                    };
                }
                await d.files.writeLocal(what === 'file' ? made : `${made}/a.txt`, 'only here');
                const localChange: Promise<void> = (d.engine as any).handleLocalFileChange(made);
                await uploading;
                // Deleted in the cloud while the upload's answer is on its way (deleted before it starts, the folder isn't
                // made again for it: #161)
                goneFromCloud(d, 'Projects');

                await event(d, {
                    type: DriveEventType.NodeDeleted,
                    nodeUid: 'vol~Projects',
                    parentNodeUid: d.root.uid,
                    treeEventScopeId: 'scope-main',
                    eventId: 'evt-deleted',
                });
                release();
                await localChange;

                expect(d.trashed()).toEqual([made]);
                expect(stateDb.getItemByPath(made)).toBeNull();
                await d.files.expectNoRecordWithoutFile('Projects');
                await d.engine.reconcileNow();
                expect(d.calls.trashed).toEqual([]);
            });
        }

        // Interleaved, Free's putBack could bring back a record that the cloud delete then leaves without its file
        test('a cloud delete arriving while Free up space runs on the folder waits for it, then leaves no records', async () => {
            const d = await downloadedProjects();
            await addLocalOnly(d);
            let cloudDelete: Promise<void> | undefined;
            let trashedWhileFreeRan: string[] | undefined;
            const freeUpSpace = (d.engine as any).freeUpSpace.bind(d.engine);
            (d.engine as any).freeUpSpace = async (...args: unknown[]) => {
                goneFromCloud(d, 'Projects');
                cloudDelete = event(d, {
                    type: DriveEventType.NodeUpdated,
                    nodeUid: 'vol~Projects',
                    parentNodeUid: d.root.uid,
                    isTrashed: true,
                    isShared: false,
                    treeEventScopeId: 'scope-main',
                    eventId: 'evt-trashed',
                });
                await Bun.sleep(50); // time enough for the cloud delete to run, were it not waiting its turn
                trashedWhileFreeRan = d.trashed();
                return freeUpSpace(...args);
            };

            await d.engine.setAvailability('Projects', 'free');
            await cloudDelete;

            expect(trashedWhileFreeRan).toEqual([]);
            expect(d.trashed()).toEqual(['Projects/app/.git', 'Projects/notes.txt']);
            expect(await d.files.exists('Projects')).toBe(false);
            expect(d.files.recordCount('Projects')).toBe(0);
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.calls.uploads).toEqual([]);
        });
    });

    // Something synced here is renamed or moved in the cloud (on the web, or on another device): its local copy moves
    // to match, keeping what exists only on this computer, rather than being removed and downloaded again (issue #16)
    describe('cloud-side renames', () => {
        const activity = () => stateDb.listActivity(500).map((a) => a.details);
        const setup = () => {
            const drive = makeMockDrive();
            const trashDir = path.join(tempDir, 'Trash');
            const handedToTrash: string[] = [];
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
                moveToDesktopTrash: async (fullPath: string) => {
                    handedToTrash.push(fullPath);
                    await mkdir(trashDir, { recursive: true });
                    await rename(fullPath, path.join(trashDir, path.basename(fullPath)));
                    return true;
                },
            });
            // A rename or move in the cloud keeps the node's uid and changes its name or its parent
            const moveInCloud = (uid: string, change: { name?: string; parentUid?: string }) => {
                const node = drive.nodes.get(uid)!;
                drive.nodes.set(uid, {
                    ...node,
                    ...(change.name === undefined ? {} : { name: { ok: true as const, value: change.name } }),
                    ...(change.parentUid === undefined ? {} : { parentUid: change.parentUid }),
                });
            };
            const files = localFiles(stateDb, () => engine.localRoot());
            // A record whose file is gone reads as the user deleting it, which trashes the cloud copy
            const expectEveryRecordHasItsFile = async () => {
                for (const item of stateDb.getAllItems()) {
                    expect({ path: item.localRelPath, exists: await files.exists(item.localRelPath) }).toEqual({
                        path: item.localRelPath,
                        exists: true,
                    });
                }
            };
            // Nothing came down, went up, or went to either trash
            const expectNoTransfers = () => {
                expect(drive.calls.downloads).toEqual([]);
                expect(drive.calls.uploads).toEqual([]);
                expect(drive.calls.trashed).toEqual([]);
                expect(handedToTrash).toEqual([]);
            };
            return {
                ...drive,
                engine,
                files,
                moveInCloud,
                expectEveryRecordHasItsFile,
                expectNoTransfers,
                local: (rel: string) => path.join(engine.localRoot(), rel),
                trashed: () => handedToTrash.map((p) => path.relative(engine.localRoot(), p)).sort(),
                recordedUnder: (rel: string) => stateDb.getItemsUnder(rel).map((item) => item.localRelPath),
            };
        };

        // Work sorts after Projects, so the sync pass meets the old path first; Archive sorts before it, so the new one
        for (const target of ['Work', 'Archive']) {
            test(`a pinned folder renamed to ${target} in the cloud is moved here with its ignored .git, and nothing is downloaded, uploaded or trashed`, async () => {
                const d = setup();
                d.add('Projects/readme.txt', 'readme');
                d.add('Projects/app/index.ts', 'index');
                d.engine.availability.setPin(d.add('Projects').uid, 'pinned', false);
                await d.engine.reconcileNow();
                expect(d.calls.downloads.sort()).toEqual(['Projects/app/index.ts', 'Projects/readme.txt']);
                d.calls.downloads.length = 0;
                await d.files.writeLocal('Projects/app/.git/HEAD', 'ref: refs/heads/main');

                d.moveInCloud('vol~Projects', { name: target });
                await d.engine.reconcileNow();

                expect(await readFile(d.local(`${target}/app/.git/HEAD`), 'utf8')).toBe('ref: refs/heads/main');
                expect(await readFile(d.local(`${target}/readme.txt`), 'utf8')).toBe('readme');
                expect(await d.files.exists('Projects')).toBe(false);
                d.expectNoTransfers();
                expect(d.recordedUnder(target)).toEqual([target, `${target}/app`, `${target}/app/index.ts`, `${target}/readme.txt`]);
                expect(d.files.recordCount('Projects')).toBe(0);
                expect(stateDb.getItemByPath(`${target}/readme.txt`)?.nodeUid).toBe('vol~Projects/readme.txt');
                await d.expectEveryRecordHasItsFile();
                expect(d.engine.availability.stateOf(target)).toBe('pinned'); // the pin follows the node
                expect(activity()).toContain(`Moved locally to follow a rename in Proton Drive: Projects → ${target}`);
                // The next sync finds everything in place
                await d.engine.reconcileNow();
                d.expectNoTransfers();
                expect(await readFile(d.local(`${target}/app/.git/HEAD`), 'utf8')).toBe('ref: refs/heads/main');
            });
        }

        // Renamed where it is: x-notes.txt sorts after notes.txt, so the pass meets the old name first, and a-notes.txt
        // before it, so the new name first; either way the folder's listing, read before the move, is out of date
        for (const name of ['x-notes.txt', 'a-notes.txt']) {
            test(`a pinned file renamed to ${name} in the cloud is moved here with its unsynced edit, which then uploads to the same file`, async () => {
                const d = setup();
                d.add('Docs/notes.txt', 'synced version');
                d.engine.availability.setPin(d.add('Docs').uid, 'pinned', false);
                await d.engine.reconcileNow();
                d.calls.downloads.length = 0;
                await writeFile(d.local('Docs/notes.txt'), 'edited, not uploaded yet');

                d.moveInCloud('vol~Docs/notes.txt', { name });
                await d.engine.reconcileNow();

                expect(await readFile(d.local(`Docs/${name}`), 'utf8')).toBe('edited, not uploaded yet');
                expect(await d.files.exists('Docs/notes.txt')).toBe(false);
                expect(stateDb.getItemByPath(`Docs/${name}`)?.nodeUid).toBe('vol~Docs/notes.txt');
                d.expectNoTransfers();
                await d.expectEveryRecordHasItsFile();
                expect(activity()).toContain(`Moved locally to follow a rename in Proton Drive: Docs/notes.txt → Docs/${name}`);
                // The edit goes up as a new revision of the renamed file, not as a new one
                await d.engine.reconcileNow();
                expect(d.calls.uploads).toEqual([`Docs/${name}`]);
                expect(d.nodes.get('vol~Docs/notes.txt')?.content).toBe('edited, not uploaded yet');
                expect(d.calls.downloads).toEqual([]);
                expect(d.calls.trashed).toEqual([]);
            });
        }

        // Docs is synced before Other: a move into Other meets the old path first, a move into Docs the new one
        for (const [from, to] of [
            ['Docs/a.txt', 'Other/a.txt'],
            ['Other/b.txt', 'Docs/b.txt'],
        ] as const) {
            test(`a downloaded but unpinned file moved from ${from} to ${to} in the cloud stays downloaded at its new path`, async () => {
                const d = setup();
                d.add('Docs/a.txt', 'a');
                d.add('Other/b.txt', 'b');
                d.engine.availability.setPin(d.root.uid, 'pinned', false);
                await d.engine.reconcileNow();
                d.engine.availability.setPin(d.root.uid, 'unpinned', false); // still on this computer, no longer pinned
                expect(d.engine.availability.stateOf(from)).toBe('downloaded');
                d.calls.downloads.length = 0;

                d.moveInCloud(`vol~${from}`, { parentUid: `vol~${path.posix.dirname(to)}` });
                await d.engine.reconcileNow();

                expect(await readFile(d.local(to), 'utf8')).toBe(path.posix.basename(from, '.txt'));
                expect(await d.files.exists(from)).toBe(false);
                expect(d.engine.availability.stateOf(to)).toBe('downloaded');
                expect(stateDb.getItemByPath(to)?.nodeUid).toBe(`vol~${from}`);
                expect(stateDb.getItemByPath(from)).toBeNull();
                d.expectNoTransfers();
                await d.expectEveryRecordHasItsFile();
                expect(activity()).toContain(`Moved locally to follow a rename in Proton Drive: ${from} → ${to}`);
                await d.engine.reconcileNow();
                d.expectNoTransfers();
                expect(d.engine.availability.stateOf(to)).toBe('downloaded');
            });
        }

        // The folder's own copy can't go where something else already is: the old one goes as after a cloud delete
        for (const target of ['Work', 'Archive']) {
            test(`a folder renamed in the cloud to ${target}, which already exists here, goes as a cloud delete and leaves ${target} alone`, async () => {
                const d = setup();
                d.add('Projects/readme.txt', 'readme');
                d.add('Projects/app/index.ts', 'index');
                d.add('Projects/notes.txt', 'synced version');
                d.engine.availability.setPin(d.add('Projects').uid, 'pinned', false);
                await d.engine.reconcileNow();
                await d.files.writeLocal('Projects/app/.git/HEAD', 'ref: refs/heads/main');
                await writeFile(d.local('Projects/notes.txt'), 'edited, not uploaded yet');
                await d.files.writeLocal(`${target}/mine.txt`, 'made here, not uploaded yet');

                d.moveInCloud('vol~Projects', { name: target });
                await d.engine.reconcileNow();

                // What exists only on this computer goes to the desktop Trash, the unchanged copies are removed
                expect(d.trashed()).toEqual(['Projects/app/.git', 'Projects/notes.txt']);
                expect(await readFile(path.join(tempDir, 'Trash/.git/HEAD'), 'utf8')).toBe('ref: refs/heads/main');
                expect(await d.files.exists('Projects')).toBe(false);
                expect(d.files.recordCount('Projects')).toBe(0);
                // Nothing was moved onto the folder already there, and what it held is as it was
                expect(activity().filter((a) => a.startsWith('Moved locally'))).toEqual([]);
                expect(await readFile(d.local(`${target}/mine.txt`), 'utf8')).toBe('made here, not uploaded yet');
                expect(d.calls.trashed).toEqual([]);
                await d.expectEveryRecordHasItsFile();
                await d.engine.reconcileNow();
                expect(d.calls.trashed).toEqual([]);
                expect(d.calls.uploads).toEqual([`${target}/mine.txt`]); // a new local file, as before
                expect(await readFile(d.local(`${target}/mine.txt`), 'utf8')).toBe('made here, not uploaded yet');
            });
        }

        // A pass alone finds the file gone from Docs before Archive is listed again, so it asks the cloud where it went;
        // the event lists Archive first, so the remote index already knows
        for (const how of ['a sync pass', 'a NodeUpdated event'] as const) {
            test(`a downloaded file moved into an online-only folder in the cloud, found by ${how}, keeps its local copy there`, async () => {
                const d = setup();
                d.add('Docs/a.txt', 'a');
                d.add('Archive/old.txt', 'old');
                d.engine.availability.setPin(d.add('Docs').uid, 'pinned', false);
                await d.engine.reconcileNow();
                expect(await d.files.exists('Archive')).toBe(false);
                expect(d.engine.remoteIndex.getByPath('Archive/old.txt')).not.toBeNull(); // crawled on the first pass
                d.calls.downloads.length = 0;

                d.moveInCloud('vol~Docs/a.txt', { parentUid: 'vol~Archive' });
                if (how === 'a sync pass') {
                    await d.engine.reconcileNow();
                } else {
                    await (d.engine as any).handleRemoteDriveEvent({
                        type: DriveEventType.NodeUpdated,
                        nodeUid: 'vol~Docs/a.txt',
                        parentNodeUid: 'vol~Archive',
                        isTrashed: false,
                        isShared: false,
                        treeEventScopeId: 'scope-main',
                        eventId: 'evt-moved',
                    });
                    await passOver(d.engine);
                }

                expect(await readFile(d.local('Archive/a.txt'), 'utf8')).toBe('a');
                expect(await d.files.exists('Docs/a.txt')).toBe(false);
                expect(await d.files.exists('Archive/old.txt')).toBe(false); // the rest of Archive stays online-only
                expect(stateDb.getItemByPath('Archive/a.txt')?.nodeUid).toBe('vol~Docs/a.txt');
                expect(d.engine.availability.stateOf('Archive/a.txt')).toBe('downloaded');
                d.expectNoTransfers();
                await d.expectEveryRecordHasItsFile();
                expect(activity()).toContain('Moved locally to follow a rename in Proton Drive: Docs/a.txt → Archive/a.txt');
                // The folder made to hold it is recorded by the next pass, and nothing else in it comes down
                await d.engine.reconcileNow();
                expect(stateDb.getItemByPath('Archive')?.nodeUid).toBe('vol~Archive');
                expect(await d.files.exists('Archive/old.txt')).toBe(false);
                d.expectNoTransfers();
                await d.expectEveryRecordHasItsFile();
            });
        }

        // The upload of a new file in the folder finishes after the folder moved: a record at the old path would have no
        // file, and once that path is in use again it reads as the user deleting the file, which trashes the cloud copy
        test('a new file still uploading when its folder follows a cloud rename is not recorded at the old path, and renaming back trashes nothing', async () => {
            const d = setup();
            d.add('Projects/readme.txt', 'readme');
            d.engine.availability.setPin(d.add('Projects').uid, 'pinned', false);
            await d.engine.reconcileNow();
            // The cloud has taken the new file, but its answer is still on the way back
            let release!: () => void;
            const answer = new Promise<void>((resolve) => (release = resolve));
            let started!: () => void;
            const uploading = new Promise<void>((resolve) => (started = resolve));
            const sdk = d.sdk as any;
            const getFileUploader = sdk.getFileUploader;
            sdk.getFileUploader = async (...args: unknown[]) => {
                const uploader = await getFileUploader(...args);
                return {
                    uploadFromStream: async (stream: unknown) => {
                        const result = await uploader.uploadFromStream(stream);
                        started();
                        await answer;
                        return result;
                    },
                };
            };
            await d.files.writeLocal('Projects/video.mp4', 'only here so far');
            const localChange: Promise<void> = (d.engine as any).handleLocalFileChange('Projects/video.mp4');
            await uploading;

            d.moveInCloud('vol~Projects', { name: 'Work' });
            await d.engine.reconcileNow();
            expect(await readFile(d.local('Work/video.mp4'), 'utf8')).toBe('only here so far');
            release();
            await localChange;

            expect(stateDb.getItemByPath('Projects/video.mp4')).toBeNull();
            await d.expectEveryRecordHasItsFile();
            // Renamed back: the folder follows again, and nothing goes to either trash
            d.moveInCloud('vol~Projects', { name: 'Projects' });
            await d.engine.reconcileNow();
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(d.trashed()).toEqual([]);
            expect(await readFile(d.local('Projects/video.mp4'), 'utf8')).toBe('only here so far');
            expect(await readFile(d.local('Projects/readme.txt'), 'utf8')).toBe('readme');
            await d.expectEveryRecordHasItsFile();
        });

        // Only the cloud saying the item isn't there makes it gone: offline, rate limited or unreadable, it may as well
        // have moved, and removing it would lose what a later look would have followed
        test('a move whose cloud lookup fails for another reason than not found is still followed, and nothing is removed', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            d.add('Other/b.txt', 'b');
            d.engine.availability.setPin(d.root.uid, 'pinned', false);
            await d.engine.reconcileNow();
            d.calls.downloads.length = 0;
            const getNode = d.sdk.getNode.bind(d.sdk);
            (d.sdk as any).getNode = async (uid: string) => {
                if (uid === 'vol~Docs/a.txt') throw new ConnectionError('Network unreachable');
                return getNode(uid);
            };

            d.moveInCloud('vol~Docs/a.txt', { parentUid: 'vol~Other' });
            await d.engine.reconcileNow();

            // Left alone where it was, the copy is found from its new path later in the same pass
            expect(await readFile(d.local('Other/a.txt'), 'utf8')).toBe('a');
            expect(await d.files.exists('Docs/a.txt')).toBe(false);
            d.expectNoTransfers();
            await d.expectEveryRecordHasItsFile();
            expect(activity()).toContain('Moved locally to follow a rename in Proton Drive: Docs/a.txt → Other/a.txt');
        });

        test('an item gone from the cloud listing stays while the cloud cannot say where it is, and goes once it says not found', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            d.engine.availability.setPin(d.add('Docs').uid, 'pinned', false);
            await d.engine.reconcileNow();
            const getNode = d.sdk.getNode.bind(d.sdk);
            (d.sdk as any).getNode = async (uid: string) => {
                if (uid === 'vol~Docs/a.txt') throw new ConnectionError('Network unreachable');
                return getNode(uid);
            };
            d.nodes.delete('vol~Docs/a.txt');

            await d.engine.reconcileNow();
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('a');
            expect(stateDb.getItemByPath('Docs/a.txt')).not.toBeNull();

            (d.sdk as any).getNode = getNode; // says not found, as the SDK does
            await d.engine.reconcileNow();
            expect(await d.files.exists('Docs/a.txt')).toBe(false);
            expect(stateDb.getItemByPath('Docs/a.txt')).toBeNull();
            expect(d.calls.trashed).toEqual([]);
            expect(d.trashed()).toEqual([]);
        });

        // Something made at the new path in the instant before the move must survive it, and the move is refused:
        // a-notes.txt sorts before notes.txt, so the pass meets the new name first, x-notes.txt after, so the old one
        for (const name of ['a-notes.txt', 'x-notes.txt']) {
            test(`a file made at ${name} just before a cloud rename moves notes.txt there is never replaced`, async () => {
                const d = setup();
                d.add('Docs/notes.txt', 'synced version');
                d.engine.availability.setPin(d.add('Docs').uid, 'pinned', false);
                await d.engine.reconcileNow();
                // Made after every look at the new path, just as the move starts
                const engine = d.engine as any;
                const whileRemoving = engine.whileRemoving.bind(engine);
                let madeOnce = false;
                engine.whileRemoving = (removal: unknown) => {
                    if (!madeOnce) {
                        madeOnce = true;
                        writeFileSync(d.local(`Docs/${name}`), 'made here meanwhile');
                    }
                    return whileRemoving(removal);
                };

                d.moveInCloud('vol~Docs/notes.txt', { name });
                await d.engine.reconcileNow();

                expect(madeOnce).toBe(true);
                expect(await readFile(d.local(`Docs/${name}`), 'utf8')).toBe('made here meanwhile');
                expect(activity().filter((a) => a.startsWith('Moved locally'))).toEqual([]);
                expect(d.calls.trashed).toEqual([]);
                await d.expectEveryRecordHasItsFile();
                // The next pass meets it as a clash with the cloud file, and keeps it as a conflict copy
                await d.engine.reconcileNow();
                const kept: string[] = [];
                for (const entry of await readdir(d.local('Docs'))) {
                    if ((await readFile(d.local(`Docs/${entry}`), 'utf8')) === 'made here meanwhile') {
                        kept.push(entry);
                    }
                }
                expect(kept.length).toBe(1);
                expect(d.calls.trashed).toEqual([]);
            });
        }
    });

    // A recorded file on both sides: whether the cloud changed since the record, and the keep-both conflict handling
    describe('a recorded file changed on both sides', () => {
        // Docs/doc.txt downloaded through the engine (pinned), so its record is real; withoutChecksum makes its cloud node
        // one another client uploaded with no claimed SHA1
        const synced = async (withoutChecksum = false) => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
                moveToDesktopTrash: async () => false,
            });
            drive.add('Docs/doc.txt', 'old');
            const stripChecksum = (uid: string) => {
                const node = drive.nodes.get(uid)!;
                drive.nodes.set(uid, { ...node, activeRevision: { ...node.activeRevision!, claimedDigests: undefined } } as any);
            };
            if (withoutChecksum) {
                stripChecksum('vol~Docs/doc.txt');
            }
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.reconcileNow();
            expect(drive.calls.downloads).toEqual(['Docs/doc.txt']);
            drive.calls.downloads.length = 0;
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            // Another device's new revision: a later time, and a new size and content (with no claimed SHA1 if asked)
            const changeInCloud = (content: string, checksum = true) => {
                const node = drive.nodes.get('vol~Docs/doc.txt')!;
                const later = new Date(node.modificationTime.getTime() + 60_000);
                drive.nodes.set(
                    node.uid,
                    makeMockNode({ uid: node.uid, parentUid: node.parentUid, nameStr: 'doc.txt', type: NodeType.File, content, modificationTime: later }),
                );
                const changed = drive.nodes.get(node.uid)!;
                drive.nodes.set(node.uid, { ...changed, activeRevision: { ...changed.activeRevision!, claimedModificationTime: later } });
                if (!checksum) {
                    stripChecksum(node.uid);
                }
            };
            const copiesIn = async (dir: string) => (await readdir(local(dir))).filter((n) => n.startsWith('doc (conflict ')).sort();
            const cloudCopies = () =>
                [...drive.nodes.values()].filter((n) => n.parentUid === 'vol~Docs' && drive.nameOf(n).startsWith('doc (conflict '));
            return { ...drive, engine, local, changeInCloud, copiesIn, cloudCopies };
        };

        // #63: a file deleted here while its conflict waits for the user (prompt) is this computer's side going away: the
        // other device's revision stays in the cloud (#29)
        describe('deleted here while its conflict waits for the user (#63)', () => {
            const queued = async () => {
                stateDb.updateSettings({ conflictStrategy: 'prompt' });
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                await d.engine.reconcileNow();
                expect(stateDb.listConflicts().map((c) => c.localRelPath)).toEqual(['Docs/doc.txt']);
                expect(stateDb.getItemByPath('Docs/doc.txt')?.syncStatus).toBe('conflict');
                return d;
            };
            const expectTheirsKept = async (d: Awaited<ReturnType<typeof queued>>) => {
                expect(d.calls.trashed).toEqual([]);
                expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs');
                expect(stateDb.listConflicts()).toEqual([]);
                expect(stateDb.listConflicts(true).map((c) => c.resolution)).toEqual(['keep-remote']);
                await d.engine.reconcileNow();
                expect(d.calls.trashed).toEqual([]);
                // The cloud's version comes down in its place (the root is pinned)
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs');
            };

            test('reported by the watcher, it keeps the cloud file and the conflict ends as keep-remote', async () => {
                const d = await queued();
                await rm(d.local('Docs/doc.txt'));
                await (d.engine as any).handleLocalFileChange('Docs/doc.txt');
                await expectTheirsKept(d);
            });

            test('found by a pass, the same', async () => {
                const d = await queued();
                await rm(d.local('Docs/doc.txt'));
                await d.engine.reconcileNow();
                await expectTheirsKept(d);
            });

            test('with its folder deleted, the rest of the folder goes to the Proton Drive trash, never that file', async () => {
                const d = await queued();
                d.add('Docs/other.txt', 'o');
                d.add('Kept.txt', 'k'); // so that Docs gone isn't every file missing from the folder (#45)
                await d.engine.reconcileNow();
                expect(await readFile(d.local('Docs/other.txt'), 'utf8')).toBe('o');
                await rm(d.local('Docs'), { recursive: true });
                await d.engine.reconcileNow();
                expect(d.calls.trashed.flat()).toEqual(['vol~Docs/other.txt']);
                expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs');
                expect(stateDb.listConflicts()).toEqual([]);
            });
        });

        describe('in the sync folder', () => {
            // #24: with no SHA1 on either side, the record and the cloud are compared by claimed time and size
            describe('with no checksum on either side (#24)', () => {
                // As a record made from what the remote index knows of such a node (a file replaced through the
                // drive) has it: no SHA1 for the cloud side
                const withRecordWithoutChecksum = async () => {
                    const d = await synced(true);
                    const record = stateDb.getItemByPath('Docs/doc.txt')!;
                    stateDb.upsertItem({ ...record, remoteSha1: null });
                    return d;
                };

                test("another device's edit comes down", async () => {
                    const d = await withRecordWithoutChecksum();
                    d.changeInCloud('theirs!', false);

                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs!');
                    expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs!');
                    expect(d.calls.uploads).toEqual([]);
                    expect(d.calls.trashed).toEqual([]);
                });

                test('a local edit after it is a conflict, never uploaded over it', async () => {
                    const d = await withRecordWithoutChecksum();
                    d.changeInCloud('theirs!', false);
                    await writeFile(d.local('Docs/doc.txt'), 'mine');

                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs!');
                    expect(d.calls.uploads).not.toContain('Docs/doc.txt');
                    expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs!');
                    const copies = d.cloudCopies();
                    expect(copies.length).toBe(1);
                    expect(copies[0]?.content).toBe('mine');
                    expect(d.calls.trashed).toEqual([]);
                });

                test('unchanged in the cloud, nothing comes down, and a local edit uploads as a new revision', async () => {
                    const d = await withRecordWithoutChecksum();
                    await d.engine.reconcileNow();
                    expect(d.calls.downloads).toEqual([]);
                    expect(d.calls.uploads).toEqual([]);

                    await writeFile(d.local('Docs/doc.txt'), 'mine');
                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('mine');
                    expect(d.calls.uploads).toEqual(['Docs/doc.txt']);
                    expect(d.calls.downloads).toEqual([]);
                    expect(d.cloudCopies()).toEqual([]);
                });
            });

            // A record keeps what the cloud claims, never a SHA1 computed here in place of one it doesn't claim: a
            // node with none then reads as unchanged until its time or size change (#24 follow-up)
            describe('downloaded from a cloud node with no checksum', () => {
                test('the record keeps no SHA1 for the cloud side, and later passes bring nothing more down', async () => {
                    const d = await synced(true);
                    expect(stateDb.getItemByPath('Docs/doc.txt')?.remoteSha1).toBeNull();
                    expect(stateDb.getItemByPath('Docs/doc.txt')?.localSha1).toHaveLength(40);

                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(d.calls.downloads).toEqual([]);
                    expect(d.calls.uploads).toEqual([]);
                });

                test('a local edit uploads as a new revision, not a conflict', async () => {
                    const d = await synced(true);
                    await writeFile(d.local('Docs/doc.txt'), 'mine');

                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('mine');
                    expect(d.calls.uploads).toEqual(['Docs/doc.txt']);
                    expect(d.calls.downloads).toEqual([]);
                    expect(d.cloudCopies()).toEqual([]);
                });

                test("another device's edit (a new time and size, still with no checksum) comes down once", async () => {
                    const d = await synced(true);
                    d.changeInCloud('theirs!', false);

                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs!');
                    expect(d.calls.downloads).toEqual(['Docs/doc.txt']);
                    expect(d.calls.uploads).toEqual([]);
                });

                test('a new time alone in the cloud is a change too', async () => {
                    const d = await synced(true);
                    const node = d.nodes.get('vol~Docs/doc.txt')!;
                    const later = new Date(node.modificationTime.getTime() + 60_000);
                    d.nodes.set(node.uid, {
                        ...node,
                        content: 'new',
                        modificationTime: later,
                        activeRevision: { ...node.activeRevision!, claimedModificationTime: later },
                    });

                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('new');
                    expect(d.calls.downloads).toEqual(['Docs/doc.txt']);
                });

                test('with no claimed size either, later passes still bring nothing more down', async () => {
                    const d = await synced(true);
                    const node = d.nodes.get('vol~Docs/doc.txt')!;
                    d.nodes.set(node.uid, { ...node, activeRevision: { ...node.activeRevision!, claimedSize: undefined } } as any);

                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(d.calls.downloads).toEqual([]);
                    expect(d.calls.uploads).toEqual([]);
                });

                test('its unchanged local copy can still be freed', async () => {
                    const d = await synced(true);

                    const result = await d.engine.setAvailability('Docs/doc.txt', 'free');

                    expect(result.kept).toEqual([]);
                    expect(await stat(d.local('Docs/doc.txt')).then(() => true, () => false)).toBe(false);
                    expect(d.calls.trashed).toEqual([]);
                });
            });

            // The common case stays as it was: with a SHA1 on both sides, the SHA1 alone decides
            describe('with a checksum on both sides', () => {
                test('a new time in the cloud for the same content brings nothing down, and a local edit uploads', async () => {
                    const d = await synced();
                    const node = d.nodes.get('vol~Docs/doc.txt')!;
                    const later = new Date(node.modificationTime.getTime() + 60_000);
                    d.nodes.set(node.uid, {
                        ...node,
                        modificationTime: later,
                        activeRevision: { ...node.activeRevision!, claimedModificationTime: later },
                    });

                    await d.engine.reconcileNow();
                    expect(d.calls.downloads).toEqual([]);
                    expect(d.calls.uploads).toEqual([]);

                    await writeFile(d.local('Docs/doc.txt'), 'mine');
                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('mine');
                    expect(d.calls.uploads).toEqual(['Docs/doc.txt']);
                    expect(d.calls.downloads).toEqual([]);
                    expect(d.cloudCopies()).toEqual([]);
                });

                test("another device's edit comes down once", async () => {
                    const d = await synced();
                    d.changeInCloud('theirs!');

                    await d.engine.reconcileNow();
                    await d.engine.reconcileNow();

                    expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs!');
                    expect(d.calls.downloads).toEqual(['Docs/doc.txt']);
                    expect(d.calls.uploads).toEqual([]);
                });
            });

            // #67: what is written to the local file after keep-both took its copy (it was still being written) must
            // not be lost under the cloud's version
            test('keep-both never puts the cloud version over local content written after its copy (#67)', async () => {
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                // Written to again while the cloud version downloads
                const sdk = d.sdk as any;
                const real = sdk.getFileRevisionDownloader.bind(sdk);
                sdk.getFileRevisionDownloader = async (revisionUid: string) => {
                    appendFileSync(d.local('Docs/doc.txt'), ' and more');
                    sdk.getFileRevisionDownloader = real;
                    return real(revisionUid);
                };

                await d.engine.reconcileNow();
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('mine and more');
                expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs');

                // The next pass keeps both again, from what the file holds now
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs');
                const copies = await d.copiesIn('Docs');
                const contents = await Promise.all(copies.map((c) => readFile(d.local(`Docs/${c}`), 'utf8')));
                expect(contents).toContain('mine and more');
                expect(d.cloudCopies().map((n) => n.content)).toContain('mine and more');
                expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs');
            });

            test('keep-both of a file that keeps changing leaves no pile of conflict copies, one per try (#67)', async () => {
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                // Written to again during every download of the cloud version, until it stops
                const sdk = d.sdk as any;
                const real = sdk.getFileRevisionDownloader.bind(sdk);
                let writing = true;
                let line = 0;
                sdk.getFileRevisionDownloader = async (revisionUid: string) => {
                    if (writing) {
                        appendFileSync(d.local('Docs/doc.txt'), ` ${++line}`);
                    }
                    return real(revisionUid);
                };

                for (let pass = 0; pass < 5; pass++) {
                    await d.engine.reconcileNow();
                }
                expect(await d.copiesIn('Docs')).toEqual([]);
                expect(d.cloudCopies()).toEqual([]);
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('mine 1 2 3 4 5');

                writing = false;
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs');
                expect(d.cloudCopies().map((n) => n.content)).toEqual(['mine 1 2 3 4 5']);
                expect((await d.copiesIn('Docs')).length).toBe(1);
            });

            // #25: a keep-both whose download of the cloud version fails makes its conflict copy once
            test('keep-both makes one conflict copy while the cloud version fails to download, then brings it down (#25)', async () => {
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                d.down.add('getFileRevisionDownloader'); // offline for downloads, pass after pass

                for (let pass = 0; pass < 3; pass++) {
                    await d.engine.reconcileNow();
                }
                expect(await d.copiesIn('Docs')).toHaveLength(1);
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('mine');
                expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs');

                d.down.delete('getFileRevisionDownloader');
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();

                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs');
                const copies = await d.copiesIn('Docs');
                expect(copies).toHaveLength(1);
                expect(await readFile(d.local(`Docs/${copies[0]}`), 'utf8')).toBe('mine');
                expect(d.cloudCopies().map((n) => [d.nameOf(n), n.content])).toEqual([[copies[0], 'mine']]);
                expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs');
                expect(d.calls.uploads).not.toContain('Docs/doc.txt');
                expect(d.calls.trashed).toEqual([]);
                const resolved = stateDb.listConflicts(true).filter((c) => c.localRelPath === 'Docs/doc.txt');
                expect(resolved.map((c) => c.conflictCopyPath)).toEqual([`Docs/${copies[0]}`]);
            });

            test('a retry while fully offline uploads the copy it made, and makes no other (#25)', async () => {
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                d.down.add('getFileRevisionDownloader');
                d.down.add('getFileUploader');

                for (let pass = 0; pass < 3; pass++) {
                    await d.engine.reconcileNow();
                }
                expect(await d.copiesIn('Docs')).toHaveLength(1);
                expect(d.cloudCopies()).toEqual([]);

                d.down.clear();
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();

                const copies = await d.copiesIn('Docs');
                expect(copies).toHaveLength(1);
                expect(d.cloudCopies().map((n) => [d.nameOf(n), n.content])).toEqual([[copies[0], 'mine']]);
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs');
                expect(d.calls.trashed).toEqual([]);
            });

            test('a copy edited in the cloud while the download fails is left as it is, and a new copy keeps the local version (#25)', async () => {
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                d.down.add('getFileRevisionDownloader');
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                const [made] = d.cloudCopies();
                expect(made?.content).toBe('mine'); // uploaded by a pass, as a new local file
                d.nodes.set(made!.uid, makeMockNode({ uid: made!.uid, parentUid: 'vol~Docs', nameStr: d.nameOf(made!), type: NodeType.File, content: 'their edit' }));

                d.down.clear();
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();

                expect(d.calls.trashed).toEqual([]);
                expect(d.nodes.get(made!.uid)?.content).toBe('their edit');
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs');
                const cloud = d.cloudCopies().map((n) => n.content);
                expect(cloud.sort()).toEqual(['mine', 'their edit']);
            });

            test('a copy deleted in the cloud while the download fails is not taken for the copy: a new one keeps the local version (#25)', async () => {
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                d.down.add('getFileRevisionDownloader');
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                const [made] = d.cloudCopies();
                expect(made?.content).toBe('mine');
                d.nodes.delete(made!.uid); // another device deletes it

                d.down.clear();
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();

                expect(d.calls.trashed).toEqual([]);
                expect(d.nodes.has(made!.uid)).toBe(false);
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs');
                const cloud = d.cloudCopies();
                expect(cloud.map((n) => n.content)).toEqual(['mine']);
                expect(cloud[0]?.uid).not.toBe(made!.uid);
                expect(await d.copiesIn('Docs')).toEqual([d.nameOf(cloud[0]!)]);
            });

            test('a conflict resolved another way forgets its copy: a later conflict of the same content makes its own (#25)', async () => {
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                d.down.add('getFileRevisionDownloader');
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                const [made] = d.cloudCopies();
                expect(made?.content).toBe('mine'); // the keep-both's copy, uploaded by a pass, its download still to come

                // Resolved by hand, keeping the local version, instead
                stateDb.updateSettings({ conflictStrategy: 'prompt' });
                d.down.clear();
                await d.engine.reconcileNow();
                const [conflict] = stateDb.listConflicts().filter((c) => c.localRelPath === 'Docs/doc.txt');
                await d.engine.resolveConflictManually(conflict!.id, 'keep-local');
                expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('mine');
                await writeFile(d.local('Docs/doc.txt'), 'other');
                await d.engine.reconcileNow();

                // A later conflict, with the same local content as the first
                stateDb.updateSettings({ conflictStrategy: 'keep-both' });
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                d.changeInCloud('theirs again');
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();

                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs again');
                const mine = d.cloudCopies().filter((n) => n.content === 'mine');
                expect(mine).toHaveLength(2);
                const latest = stateDb.listConflicts(true).find((c) => c.resolution === 'keep-both');
                expect(latest?.conflictCopyPath).toBeDefined();
                expect(latest?.conflictCopyPath).not.toBe(`Docs/${d.nameOf(made!)}`);
                expect(d.calls.trashed).toEqual([]);
            });

            // Review of #25: the copy an earlier, finished conflict made (synced, and since edited in the cloud by
            // another device) is never taken for this conflict's copy: nothing renames it, and nothing trashes it
            test('a later keep-both never takes the synced copy of an earlier conflict for its own (#25 review)', async () => {
                const d = await synced();
                d.changeInCloud('theirs');
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                const [first] = await d.copiesIn('Docs');
                expect(first).toBeDefined();
                expect(d.cloudCopies().map((n) => d.nameOf(n))).toEqual([first!]);

                // A second conflict, left to the user, with the same local content as the first
                stateDb.updateSettings({ conflictStrategy: 'prompt' });
                await writeFile(d.local('Docs/doc.txt'), 'mine');
                d.changeInCloud('theirs again');
                await d.engine.reconcileNow();
                const [conflict] = stateDb.listConflicts().filter((c) => c.localRelPath === 'Docs/doc.txt');
                expect(conflict).toBeDefined();

                // Another device edits the first conflict's copy in the cloud
                const firstCopy = d.cloudCopies()[0]!;
                d.nodes.set(
                    firstCopy.uid,
                    makeMockNode({ uid: firstCopy.uid, parentUid: 'vol~Docs', nameStr: first!, type: NodeType.File, content: 'their edit of the copy' }),
                );

                await d.engine.resolveConflictManually(conflict!.id, 'keep-both');
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();

                expect(d.calls.trashed).toEqual([]);
                expect(d.nodes.get(firstCopy.uid)?.content).toBe('their edit of the copy');
                expect(d.nodes.get('vol~Docs/doc.txt')?.content).toBe('theirs again');
                expect(await readFile(d.local('Docs/doc.txt'), 'utf8')).toBe('theirs again');
                const cloud = d.cloudCopies().map((n) => [d.nameOf(n), n.content]);
                expect(cloud).toHaveLength(2);
                expect(cloud).toContainEqual([first!, 'their edit of the copy']);
                expect(cloud.filter(([, content]) => content === 'mine')).toHaveLength(1);
            });
        });
    });

    // #18: an item that fails is marked and retried next pass; the pass goes on with everything else
    describe('an item that fails in a sync pass (#18)', () => {
        const withFailingDownload = async (failure: () => Error) => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
                moveToDesktopTrash: async () => false,
            });
            const a = drive.add('A');
            drive.add('A/bad.txt', 'bad');
            drive.add('A/fine.txt', 'fine');
            const b = drive.add('B');
            drive.add('B/good.txt', 'good');
            drive.add('Z/Deep/x.txt', 'x'); // online-only
            engine.availability.setPin(a.uid, 'pinned', false);
            engine.availability.setPin(b.uid, 'pinned', false);
            let failing = true;
            let tries = 0;
            let currentFailure = failure;
            const real = (drive.sdk as any).getFileRevisionDownloader;
            (drive.sdk as any).getFileRevisionDownloader = async (revisionUid: string) => {
                if (failing && revisionUid.startsWith('vol~A/bad.txt')) {
                    tries += 1;
                    throw currentFailure();
                }
                return real(revisionUid);
            };
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            const exists = (rel: string) => stat(local(rel)).then(() => true, () => false);
            return {
                ...drive,
                engine,
                local,
                exists,
                heal: () => (failing = false),
                tries: () => tries,
                failWith: (next: () => Error) => (currentFailure = next),
            };
        };
        let now = Date.parse('2026-11-02T08:00:00Z');
        const later = (ms: number) => {
            now += ms;
            setSystemTime(now);
        };
        beforeEach(() => setSystemTime(now));
        afterEach(() => setSystemTime());
        const errorsFor = (rel: string) => stateDb.listActivity(500).filter((a) => a.action === 'error' && a.localRelPath === rel);

        describe('in the sync folder', () => {
            test('a download that keeps failing is marked and retried, while the pass syncs everything else', async () => {
                const d = await withFailingDownload(() => new Error('Integrity check failed'));

                await d.engine.reconcileNow();
                await d.engine.reconcileNow();

                expect(await readFile(d.local('A/fine.txt'), 'utf8')).toBe('fine');
                expect(await readFile(d.local('B/good.txt'), 'utf8')).toBe('good');
                expect(await d.exists('A/bad.txt')).toBe(false);
                expect(d.engine.remoteIndex.getByPath('Z/Deep/x.txt')).not.toBeNull(); // the crawl still ran
                const status = d.engine.getStatus();
                expect(status.state).toBe('error');
                expect(status.lastError).toContain('A/bad.txt');
                const failures = stateDb.listActivity(100).filter((a) => a.action === 'error' && a.localRelPath === 'A/bad.txt');
                expect(failures.length).toBeGreaterThan(0);
                expect(d.calls.trashed).toEqual([]);

                d.heal();
                later(2 * 60_000); // past its backoff
                await d.engine.reconcileNow();

                expect(await readFile(d.local('A/bad.txt'), 'utf8')).toBe('bad');
                expect(d.engine.getStatus().state).toBe('idle');
                expect(d.engine.getStatus().lastError).toBeNull();
                expect(d.calls.trashed).toEqual([]);
            });

            test('a request refused for that item alone (an HTTP 4xx) fails only that item', async () => {
                const d = await withFailingDownload(() => new APIHTTPError('Forbidden', 403));

                await d.engine.reconcileNow();

                expect(await readFile(d.local('B/good.txt'), 'utf8')).toBe('good');
                expect(d.engine.getStatus().lastError).toContain('A/bad.txt');
                expect(d.calls.trashed).toEqual([]);
            });

            test('an item that keeps failing is logged once, until its error changes', async () => {
                const d = await withFailingDownload(() => new Error('Integrity check failed'));
                for (let pass = 0; pass < 4; pass++) {
                    await d.engine.reconcileNow();
                    later(2 * 60 * 60_000); // past any backoff
                }
                expect(d.tries()).toBe(4);
                expect(errorsFor('A/bad.txt')).toHaveLength(1);

                d.failWith(() => new Error('Decryption failed'));
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();

                expect(errorsFor('A/bad.txt').map((a) => a.details.includes('Decryption failed'))).toEqual([true, false]);
            });

            test('an item that keeps failing backs off, 1 minute doubling up to an hour, and still shows as failing', async () => {
                const d = await withFailingDownload(() => new Error('Integrity check failed'));
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                expect(d.tries()).toBe(1);
                expect(d.engine.getStatus().lastError).toContain('A/bad.txt');
                expect(await readFile(d.local('B/good.txt'), 'utf8')).toBe('good');

                later(61_000);
                await d.engine.reconcileNow();
                expect(d.tries()).toBe(2);
                later(61_000); // its second failure waits 2 minutes
                await d.engine.reconcileNow();
                expect(d.tries()).toBe(2);
                later(60_000);
                await d.engine.reconcileNow();
                expect(d.tries()).toBe(3);

                for (let i = 0; i < 10; i++) {
                    later(61 * 60_000); // never more than an hour apart
                    await d.engine.reconcileNow();
                }
                expect(d.tries()).toBe(13);
            });

            // A pass's "Could not sync" stayed in the status, and the tray said a problem needed the user, after the
            // item had synced on its own (#2511 for a .git/index replaced while it uploaded)
            test('the error goes once what failed has synced on its own', async () => {
                const d = await withFailingDownload(() => new Error('Integrity check failed'));
                await d.engine.start();
                expect(d.engine.getStatus()).toMatchObject({ state: 'error' });
                expect(d.engine.getStatus().lastError).toContain('A/bad.txt');

                d.heal();
                later(2 * 60_000); // Past its first wait
                await d.fire({ type: DriveEventType.NodeUpdated, nodeUid: d.uid('A/bad.txt'), parentNodeUid: d.uid('A'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-1' } as DriveEvent);

                expect(await readFile(d.local('A/bad.txt'), 'utf8')).toBe('bad');
                expect(d.engine.getStatus().lastError).toBeNull();
                expect(d.engine.getStatus().state).not.toBe('error');
                await d.engine.stop();
            });

            test('the error stays while another item it names still fails', async () => {
                const d = await withFailingDownload(() => new Error('Integrity check failed'));
                d.add('A/worse.txt', 'worse');
                const real = (d.sdk as any).getFileRevisionDownloader;
                (d.sdk as any).getFileRevisionDownloader = async (revisionUid: string) => {
                    if (revisionUid.startsWith('vol~A/worse.txt')) throw new Error('Integrity check failed');
                    return real(revisionUid);
                };
                await d.engine.start();
                expect(d.engine.getStatus().lastError).toContain('2 items');

                d.heal();
                later(2 * 60_000); // Past its first wait
                await d.fire({ type: DriveEventType.NodeUpdated, nodeUid: d.uid('A/bad.txt'), parentNodeUid: d.uid('A'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-1' } as DriveEvent);

                expect(await readFile(d.local('A/bad.txt'), 'utf8')).toBe('bad');
                expect(d.engine.getStatus().lastError).toContain('2 items');
                await d.engine.stop();
            });

            test('a local change to an item backing off has it looked at again at once', async () => {
                const d = await withFailingDownload(() => new Error('Integrity check failed'));
                await d.engine.reconcileNow();
                expect(d.tries()).toBe(1);

                await (d.engine as any).handleLocalFileChange('A/bad.txt');
                await d.engine.reconcileNow();

                expect(d.tries()).toBe(2);
            });

            // Review of #18: an unmapped API code can be that one item's (an outage ends the pass through the SDK's
            // plain ServerError once its requests keep failing)
            test('an unmapped API code for one item fails only that item', async () => {
                const d = await withFailingDownload(() => new APICodeError('Unknown', 98765));

                await d.engine.reconcileNow();

                expect(await readFile(d.local('A/fine.txt'), 'utf8')).toBe('fine');
                expect(await readFile(d.local('B/good.txt'), 'utf8')).toBe('good');
                expect(d.engine.getStatus().lastError).toContain('A/bad.txt');
                expect(d.calls.trashed).toEqual([]);
            });

            test('a folder whose listing keeps failing backs off and is logged once', async () => {
                const d = await withFailingDownload(() => new Error('unused'));
                d.heal();
                let listingsOfA = 0;
                const iterate = (d.sdk as any).iterateFolderChildren;
                (d.sdk as any).iterateFolderChildren = (parent: NodeEntity | string) => {
                    if ((typeof parent === 'string' ? parent : parent.uid) === 'vol~A') {
                        listingsOfA += 1;
                    }
                    return iterate(parent);
                };
                d.failListing.add('vol~A');

                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                expect(listingsOfA).toBe(1);
                expect(await readFile(d.local('B/good.txt'), 'utf8')).toBe('good');
                expect(d.engine.getStatus().lastError).toContain('A');

                for (let pass = 0; pass < 3; pass++) {
                    later(2 * 60 * 60_000);
                    await d.engine.reconcileNow();
                }
                expect(listingsOfA).toBe(4);
                expect(errorsFor('A')).toHaveLength(1);
            });

            test('offline, the pass still stops at the first failure rather than fail every item', async () => {
                const d = await withFailingDownload(() => new ConnectionError('Network unreachable'));

                await d.engine.reconcileNow();

                expect(d.engine.getStatus().state).toBe('error');
                expect(await d.exists('B/good.txt')).toBe(false);
                expect(d.calls.downloads).not.toContain('B/good.txt');
                expect(d.calls.trashed).toEqual([]);
            });
        });
    });

    describe('state events', () => {
        // Changes go out when the test says (flush), not on a timer
        const setup = () => {
            const drive = makeMockDrive();
            let due: (() => void) | null = null;
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
                stateEventSchedule: (run) => {
                    due = run;
                    return () => {
                        due = null;
                    };
                },
            });
            const seen: unknown[] = [];
            engine.stateEvents.subscribe((change) => seen.push(change));
            const flush = () => {
                const run = due;
                due = null;
                run?.();
                const out = [...seen];
                seen.length = 0;
                return out;
            };
            return { ...drive, engine, flush };
        };

        test('Free up space on a folder sends its subtree, and a download sends the file and its folders', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            await d.engine.reconcileNow();
            d.flush();
            await d.engine.setAvailability('Docs', 'pin');
            await d.engine.reconcileNow();
            const afterPin = d.flush() as Array<{ paths: string[]; subtrees: string[] }>;
            expect(afterPin.length).toBe(1);
            expect(afterPin[0].subtrees).toContain('Docs');

            await d.engine.setAvailability('Docs', 'free');
            const afterFree = d.flush() as Array<{ paths: string[]; subtrees: string[] }>;
            expect(afterFree[0].subtrees).toEqual(['Docs']);
            expect(afterFree[0].paths).toContain('');
        });

        test('a download recorded for a file sends the file, its folder and the root', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            await d.engine.reconcileNow();
            d.flush();
            stateDb.upsertItem({
                localRelPath: 'Docs/a.txt', nodeUid: d.uid('Docs/a.txt'), parentNodeUid: d.uid('Docs'), type: 'file',
                localSha1: null, remoteSha1: null, localMtimeMs: 0, remoteMtimeMs: 0, size: 1, syncStatus: 'synced', lastError: null,
            });
            expect(d.flush()).toEqual([{ paths: ['', 'Docs', 'Docs/a.txt'], subtrees: [] }]);
        });

        test('a crawl that finds nothing new sends nothing', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            await d.engine.reconcileNow();
            d.flush();
            await d.engine.reconcileNow();
            expect(d.flush()).toEqual([]);
        });

        test('moving the sync folder or changing the ignore patterns sends a reset', () => {
            const d = setup();
            stateDb.updateSettings({ syncDir: path.join(tempDir, 'Elsewhere') });
            expect(d.flush()).toEqual(['reset']);
            stateDb.updateSettings({ ignorePatterns: ['*.bak'] });
            expect(d.flush()).toEqual(['reset']);
            stateDb.updateSettings({ ignorePatterns: ['*.bak'], notificationsEnabled: false });
            expect(d.flush()).toEqual([]);
        });

        // #408: hide and unhide emit a final state event after local removal / remote re-indexing finishes
        test('hide and unhide emit a subtree change after their disk/index work completes', async () => {
            const d = setup();
            d.add('Secret/a.txt', 'secret');
            await d.engine.reconcileNow();
            await d.engine.setAvailability('Secret', 'pin');
            await d.engine.reconcileNow();
            d.flush();

            // Intercept dropRecordsWithoutFiles so we can flush any early event emitted when the hide rule was saved
            const origDrop = (d.engine as any).dropRecordsWithoutFiles.bind(d.engine);
            let earlyFlushed: unknown[] = [];
            (d.engine as any).dropRecordsWithoutFiles = async (rel: string) => {
                earlyFlushed = d.flush();
                return origDrop(rel);
            };
            await d.engine.setAvailability('Secret', 'hide');
            expect(earlyFlushed.length).toBeGreaterThan(0);
            const afterHide = d.flush() as Array<{ paths: string[]; subtrees: string[] }>;
            expect(afterHide.length).toBe(1);
            expect(afterHide[0].subtrees).toContain('Secret');
            expect(afterHide[0].paths).toContain('');

            // Unhide: flush before indexRemoteSubtree finishes, then verify a final event still fires after indexing
            const origIndex = (d.engine as any).indexRemoteSubtree.bind(d.engine);
            let earlyUnhide: unknown[] = [];
            (d.engine as any).indexRemoteSubtree = async (...args: unknown[]) => {
                earlyUnhide = d.flush();
                return origIndex(...args);
            };
            await d.engine.setAvailability('Secret', 'unhide');
            expect(earlyUnhide.length).toBeGreaterThan(0);
            const afterUnhide = d.flush() as Array<{ paths: string[]; subtrees: string[] }>;
            expect(afterUnhide.length).toBe(1);
            expect(afterUnhide[0].subtrees).toContain('Secret');
            expect(afterUnhide[0].paths).toContain('');
        });
    });
    describe('itemStates', () => {
        const setup = () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            return { ...drive, engine, files: localFiles(stateDb) };
        };
        const record = (relPath: string, syncStatus: 'synced' | 'uploading' | 'error' = 'synced') =>
            stateDb.upsertItem({
                localRelPath: relPath, nodeUid: `vol~${relPath}`, parentNodeUid: null, type: 'file', localSha1: null,
                remoteSha1: null, localMtimeMs: 0, remoteMtimeMs: 0, size: 1, syncStatus, lastError: null,
            });

        test('a folder and its children: availability, local-only items, and nothing hidden', async () => {
            const d = setup();
            const docs = d.add('Docs');
            d.add('Docs/a.txt', 'a');
            d.add('Docs/b.txt', 'b');
            d.add('Docs/Secret/s.txt', 's');
            d.add('Other/c.txt', 'c');
            d.engine.availability.setPin(docs.uid, 'pinned', false);
            await d.engine.reconcileNow();
            await d.engine.setAvailability('Docs/b.txt', 'free');
            await d.engine.setAvailability('Docs/Secret', 'hide');
            await d.files.writeLocal('Docs/new.txt', 'not uploaded yet');
            await d.files.writeLocal('Docs/.git/HEAD', 'ref');

            const docsStates = d.engine.itemStates('Docs')!;
            // A file waiting to upload shows on itself; its folders sum up only what is recorded, the same from any view.
            // b.txt was freed inside it, so Docs isn't all kept here any more and reads by its contents (#175); a hidden
            // item inside doesn't count, it isn't shown at all
            expect(docsStates.self).toEqual({ availability: 'partial', transfer: null }); // a.txt here, b.txt not (#183)
            expect(docsStates.children).toEqual({
                'a.txt': { availability: 'pinned', transfer: null },
                'b.txt': { availability: 'online-only', transfer: null },
                'new.txt': { availability: 'downloaded', transfer: 'syncing' },
                '.git': null,
            });

            const root = d.engine.itemStates('')!;
            expect(root.self).toBeNull();
            expect(root.children.Other).toEqual({ availability: 'online-only', transfer: null });
            expect(root.children.Docs).toEqual(docsStates.self);
        });

        test('an error makes its folders show it, and a conflict wins over an error', async () => {
            const d = setup();
            d.add('A/B/x.txt', 'x');
            d.add('A/B/y.txt', 'y');
            await d.engine.reconcileNow();
            record('A/B/x.txt', 'error');
            expect(d.engine.itemStates('')!.children.A?.transfer).toBe('error');
            expect(d.engine.itemStates('A')!.children.B?.transfer).toBe('error');
            expect(d.engine.itemStates('A/B')!.children['x.txt']?.transfer).toBe('error');
            expect(d.engine.itemStates('A/B')!.children['y.txt']?.transfer).toBeNull();

            stateDb.recordConflict({
                localRelPath: 'A/B/y.txt', nodeUid: 'vol~A/B/y.txt', localSha1: null, remoteSha1: null, localMtimeMs: 0, remoteMtimeMs: 0,
            });
            expect(d.engine.itemStates('A')!.children.B?.transfer).toBe('conflict');
            expect(d.engine.itemStates('A')!.self?.transfer).toBe('conflict');
        });

        test('a file, a hidden folder or a path out of the drive answers null', async () => {
            const d = setup();
            d.add('Docs/a.txt', 'a');
            d.add('Hidden/h.txt', 'h');
            await d.engine.reconcileNow();
            await d.engine.setAvailability('Hidden', 'hide');
            expect(d.engine.itemStates('Docs/a.txt')).toBeNull();
            expect(d.engine.itemStates('Hidden')).toBeNull();
            expect(d.engine.itemStates('../x')).toBeNull();
            expect(d.engine.itemStates('Nope')).toBeNull();
        });

        test('a folder made here and not uploaded yet waits to upload, all of it', async () => {
            const d = setup();
            await d.engine.reconcileNow();
            await d.files.writeLocal('Fresh/one.txt', '1');
            await d.files.writeLocal('Fresh/node_modules/x.js', 'x');
            expect(d.engine.itemStates('Fresh')).toEqual({
                self: { availability: 'downloaded', transfer: 'syncing' },
                children: { 'one.txt': { availability: 'downloaded', transfer: 'syncing' }, node_modules: null },
            });
        });

        // #53: active uploads/downloads and pending local files roll up to every ancestor folder
        test('active uploads roll up syncing to every ancestor folder and clear once done', async () => {
            const drive = makeMockDrive();
            const flushed: Array<{ paths: string[]; subtrees: string[] } | 'reset'> = [];
            const pendingFlush: Array<() => void> = [];
            const flushEvents = () => {
                while (pendingFlush.length > 0) {
                    pendingFlush.shift()!();
                }
            };
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
                ...uploadAtOnce,
                stateEventSchedule: (run) => {
                    pendingFlush.push(run);
                    return () => {
                        const i = pendingFlush.indexOf(run);
                        if (i >= 0) pendingFlush.splice(i, 1);
                    };
                },
            });
            const files = localFiles(stateDb);
            drive.add('xyz/Other/other.jpg', 'remote');
            drive.add('xyz/frannxoxo/Photos/done.jpg', 'done');
            drive.add('xyz/frannxoxo/Videos');
            await engine.reconcileNow();
            // Make xyz/frannxoxo/Photos/done.jpg local so xyz is partial and Photos/frannxoxo are downloaded
            await engine.setAvailability('xyz/frannxoxo/Photos/done.jpg', 'pin');

            let started!: () => void;
            let release!: () => void;
            const uploadStarted = new Promise<void>((r) => (started = r));
            const allowFinish = new Promise<void>((r) => (release = r));
            const origGetUploader = drive.sdk.getFileUploader.bind(drive.sdk);
            (drive.sdk as any).getFileUploader = async (parent: NodeEntity, name: string, metadata: any) => {
                const uploader = await origGetUploader(parent, name, metadata);
                if (name !== 'uploading.jpg') return uploader;
                const origUpload = uploader.uploadFromStream.bind(uploader);
                uploader.uploadFromStream = async (...args: any[]) => {
                    started();
                    await allowFinish;
                    return (origUpload as (...a: any[]) => any)(...args);
                };
                return uploader;
            };

            const unsub = engine.stateEvents.subscribe((ev) => flushed.push(ev));
            await files.writeLocal('xyz/frannxoxo/Photos/uploading.jpg', 'new photo');
            const pass = engine.reconcileNow();
            await uploadStarted;
            flushEvents();

            // Mid-upload: file and every ancestor folder (Photos, frannxoxo, xyz) show syncing from inside and outside
            expect(engine.itemStates('xyz/frannxoxo/Photos')!.children['uploading.jpg']?.transfer).toBe('syncing');
            expect(engine.itemStates('xyz/frannxoxo/Photos')!.self?.transfer).toBe('syncing');
            expect(engine.itemStates('xyz/frannxoxo')!.children.Photos?.transfer).toBe('syncing');
            expect(engine.itemStates('xyz/frannxoxo')!.children.Videos?.transfer).toBeNull();
            expect(engine.itemStates('xyz/frannxoxo')!.self?.transfer).toBe('syncing');
            expect(engine.itemStates('xyz')!.children.frannxoxo?.transfer).toBe('syncing');
            expect(engine.itemStates('xyz')!.self?.transfer).toBe('syncing');
            expect(engine.itemStates('')!.children.xyz?.transfer).toBe('syncing');
            const touchedPaths = flushed.flatMap((e) => (e === 'reset' ? [] : e.paths));
            expect(touchedPaths).toContain('xyz');
            expect(touchedPaths).toContain('xyz/frannxoxo');
            expect(touchedPaths).toContain('xyz/frannxoxo/Photos');
            expect(touchedPaths).toContain('xyz/frannxoxo/Photos/uploading.jpg');

            flushed.length = 0;
            release();
            await pass;
            flushEvents();
            unsub();
            const finishedPaths = flushed.flatMap((e) => (e === 'reset' ? [] : e.paths));
            expect(finishedPaths).toContain('xyz');
            expect(finishedPaths).toContain('xyz/frannxoxo');
            expect(finishedPaths).toContain('xyz/frannxoxo/Photos');

            // Once uploaded: every folder clears back to its normal availability emblem
            expect(engine.itemStates('xyz/frannxoxo/Photos')!.self).toEqual({ availability: 'downloaded', transfer: null });
            expect(engine.itemStates('xyz/frannxoxo')!.children.Photos).toEqual({ availability: 'downloaded', transfer: null });
            expect(engine.itemStates('xyz/frannxoxo')!.self).toEqual({ availability: 'downloaded', transfer: null });
            expect(engine.itemStates('xyz')!.children.frannxoxo).toEqual({ availability: 'downloaded', transfer: null });
            expect(engine.itemStates('xyz')!.self).toEqual({ availability: 'partial', transfer: null });
            expect(engine.itemStates('')!.children.xyz).toEqual({ availability: 'partial', transfer: null });
        });

        // #53: files waiting to upload (while paused, or queued) show syncing on ancestor folders
        test('pending local uploads show syncing on ancestor folders while paused and clear on upload or delete', async () => {
            const d = setup();
            d.add('xyz/Other/other.jpg', 'remote');
            d.add('xyz/frannxoxo/Photos');
            d.add('xyz/frannxoxo/Videos');
            await d.engine.reconcileNow();

            // Pause sync, then paste files into Photos and Videos and an ignored file into .git
            stateDb.updateSettings({ paused: true });
            await d.files.writeLocal('xyz/frannxoxo/Photos/a.jpg', 'photo');
            await d.files.writeLocal('xyz/frannxoxo/Videos/v.mp4', 'video');
            await d.files.writeLocal('xyz/frannxoxo/Photos/.git/HEAD', 'ref');
            await (d.engine as any).handleLocalFileChange('xyz/frannxoxo/Photos/a.jpg');
            await (d.engine as any).handleLocalFileChange('xyz/frannxoxo/Videos/v.mp4');
            await (d.engine as any).handleLocalFileChange('xyz/frannxoxo/Photos/.git/HEAD');

            // Both Photos and Videos, plus frannxoxo and xyz, show syncing — same from parent and from inside
            for (const [parent, child] of [
                ['', 'xyz'],
                ['xyz', 'frannxoxo'],
                ['xyz/frannxoxo', 'Photos'],
                ['xyz/frannxoxo', 'Videos'],
            ] as const) {
                const full = parent ? `${parent}/${child}` : child;
                expect(d.engine.itemStates(parent)!.children[child]?.transfer).toBe('syncing');
                expect(d.engine.itemStates(full)!.self?.transfer).toBe('syncing');
            }

            // Deleting the pending video clears Videos immediately while Photos, frannxoxo, and xyz stay syncing
            await rm(path.join(d.engine.localRoot(), 'xyz/frannxoxo/Videos/v.mp4'));
            await (d.engine as any).handleLocalFileChange('xyz/frannxoxo/Videos/v.mp4');
            expect(d.engine.itemStates('xyz/frannxoxo')!.children.Videos?.transfer).toBeNull();
            expect(d.engine.itemStates('xyz/frannxoxo/Videos')!.self?.transfer).toBeNull();
            expect(d.engine.itemStates('xyz/frannxoxo')!.children.Photos?.transfer).toBe('syncing');
            expect(d.engine.itemStates('xyz')!.children.frannxoxo?.transfer).toBe('syncing');
            expect(d.engine.itemStates('')!.children.xyz?.transfer).toBe('syncing');

            // Resuming and syncing clears Photos, frannxoxo, and xyz (ignored .git/HEAD never keeps them syncing)
            stateDb.updateSettings({ paused: false });
            await d.engine.reconcileNow();
            expect(d.engine.itemStates('xyz/frannxoxo')!.children.Photos?.transfer).toBeNull();
            expect(d.engine.itemStates('xyz')!.children.frannxoxo?.transfer).toBeNull();
            expect(d.engine.itemStates('')!.children.xyz?.transfer).toBeNull();
        });

        // #53: newly pasted sibling subfolders (like Videos while Photos is uploading) stay syncing during a full pass
        test('newly created sibling folders stay syncing during a pass until their contents are synced', async () => {
            const d = setup();
            d.add('xyz/Other/other.jpg', 'remote');
            await d.engine.reconcileNow();

            // Write a brand-new folder tree without watcher events (as after a daemon restart)
            await d.files.writeLocal('xyz/frannxoxo/Photos/a.jpg', 'photo');
            await d.files.writeLocal('xyz/frannxoxo/Videos/v.mp4', 'video');

            let started!: () => void;
            let release!: () => void;
            const photoStarted = new Promise<void>((r) => (started = r));
            const allowFinish = new Promise<void>((r) => (release = r));
            const origGetUploader = d.sdk.getFileUploader.bind(d.sdk);
            (d.sdk as any).getFileUploader = async (parent: NodeEntity, name: string, metadata: any) => {
                const uploader = await origGetUploader(parent, name, metadata);
                if (name !== 'a.jpg') return uploader;
                const origUpload = uploader.uploadFromStream.bind(uploader);
                uploader.uploadFromStream = async (...args: any[]) => {
                    started();
                    await allowFinish;
                    return (origUpload as (...a: any[]) => any)(...args);
                };
                return uploader;
            };

            const pass = d.engine.reconcileNow();
            await photoStarted;

            // Both Photos (actively uploading) and Videos (created remotely, waiting its turn to recurse) show syncing
            expect(d.engine.itemStates('xyz/frannxoxo')!.children.Photos?.transfer).toBe('syncing');
            expect(d.engine.itemStates('xyz/frannxoxo')!.children.Videos?.transfer).toBe('syncing');
            expect(d.engine.itemStates('xyz/frannxoxo/Videos')!.self?.transfer).toBe('syncing');
            expect(d.engine.itemStates('xyz')!.children.frannxoxo?.transfer).toBe('syncing');
            expect(d.engine.itemStates('')!.children.xyz?.transfer).toBe('syncing');

            release();
            await pass;

            expect(d.engine.itemStates('xyz/frannxoxo')!.children.Photos?.transfer).toBeNull();
            expect(d.engine.itemStates('xyz/frannxoxo')!.children.Videos?.transfer).toBeNull();
            expect(d.engine.itemStates('xyz')!.children.frannxoxo?.transfer).toBeNull();
            expect(d.engine.itemStates('')!.children.xyz?.transfer).toBeNull();
        });

        test('active downloads roll up syncing to ancestor folders and clear once done', async () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            drive.add('xyz/Other/big.bin', 'remote payload');
            await engine.reconcileNow();

            let started!: () => void;
            let release!: () => void;
            const dlStarted = new Promise<void>((r) => (started = r));
            const allowFinish = new Promise<void>((r) => (release = r));
            const origGetDownloader = drive.sdk.getFileRevisionDownloader.bind(drive.sdk);
            (drive.sdk as any).getFileRevisionDownloader = async (uid: string) => {
                const dl = await origGetDownloader(uid);
                const origDownload = dl.downloadToStream.bind(dl);
                dl.downloadToStream = (...args: any[]) => {
                    const ctrl = (origDownload as (...a: any[]) => any)(...args);
                    const origCompletion = ctrl.completion;
                    return {
                        ...ctrl,
                        completion: async () => {
                            started();
                            await allowFinish;
                            return origCompletion();
                        },
                    };
                };
                return dl;
            };

            const pin = engine.setAvailability('xyz/Other/big.bin', 'pin');
            await dlStarted;
            expect(engine.itemStates('xyz/Other')!.children['big.bin']?.transfer).toBe('syncing');
            expect(engine.itemStates('xyz/Other')!.self?.transfer).toBe('syncing');
            expect(engine.itemStates('xyz')!.children.Other?.transfer).toBe('syncing');
            expect(engine.itemStates('')!.children.xyz?.transfer).toBe('syncing');

            release();
            await pin;
            expect(engine.itemStates('xyz/Other')!.self?.transfer).toBeNull();
            expect(engine.itemStates('')!.children.xyz?.transfer).toBeNull();
        });

    });
    describe('waiting prompt conflicts after the strategy changes or the sides agree (#68)', () => {
        // As an older version stored it, past the checks a save makes now
        const storeRawSetting = (key: string, value: string) =>
            (stateDb as unknown as { db: { run: (sql: string, params: string[]) => void } }).db.run(
                'INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)',
                [key, value],
            );
        // Docs/a.txt downloaded and pinned, then edited here and in the cloud while the strategy is prompt: one waits
        const queued = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 }, // edits count at once: these tests are about what happens after
            });
            d.add('Docs/a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            await writeFile(local('Docs/a.txt'), 'local edit');
            const cloudEdit = (content: string) =>
                d.nodes.set(
                    'vol~Docs/a.txt',
                    makeMockNode({ uid: 'vol~Docs/a.txt', parentUid: 'vol~Docs', nameStr: 'a.txt', type: NodeType.File, content }),
                );
            cloudEdit('remote edit');
            await engine.reconcileNow();
            expect(stateDb.listConflicts().map((c) => c.localRelPath)).toContain('Docs/a.txt');
            const waiting = () => stateDb.listConflicts().filter((c) => c.localRelPath === 'Docs/a.txt');
            const firstId = waiting()[0].id;
            return { ...d, engine, local, cloudEdit, waiting, first: () => stateDb.getConflictById(firstId)! };
        };

        test('still prompt and still different: the conflict keeps waiting, and neither side is touched', async () => {
            const d = await queued();
            await d.engine.reconcileNow();
            expect(d.waiting().length).toBe(1); // the same one, found again (#66)
            expect(d.first().resolved).toBe(0);
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('local edit');
            expect(d.nodes.get('vol~Docs/a.txt')?.content).toBe('remote edit');
            expect(d.calls.trashed).toEqual([]);
        });

        test('switched to keep-both: the next pass keeps both, and the waiting conflict is closed as keep-both', async () => {
            const d = await queued();
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            await d.engine.reconcileNow();
            expect(d.waiting()).toEqual([]);
            expect(d.first()).toMatchObject({ resolved: 1, resolution: 'keep-both' });
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('remote edit');
            const copies = (await readdir(d.local('Docs'))).filter((n) => n !== 'a.txt');
            expect(copies.length).toBe(1);
            expect(await readFile(d.local(`Docs/${copies[0]}`), 'utf8')).toBe('local edit');
            expect(d.calls.trashed).toEqual([]);
        });

        for (const retired of ['keep-local', 'keep-remote']) {
            test(`${retired} stored by an older version: the next pass keeps both, and neither side replaces the other (#91)`, async () => {
                const d = await queued();
                storeRawSetting('conflictStrategy', retired);
                expect(stateDb.getSettings().conflictStrategy).toBe('keep-both');
                await d.engine.reconcileNow();
                expect(d.waiting()).toEqual([]);
                expect(d.first()).toMatchObject({ resolved: 1, resolution: 'keep-both' });
                expect(d.nodes.get('vol~Docs/a.txt')?.content).toBe('remote edit');
                expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('remote edit');
                const copies = (await readdir(d.local('Docs'))).filter((n) => n !== 'a.txt');
                expect(copies.length).toBe(1);
                expect(await readFile(d.local(`Docs/${copies[0]}`), 'utf8')).toBe('local edit');
                expect(d.calls.trashed).toEqual([]);
            });
        }

        test('both sides come to hold the same content: the conflict is closed as in-sync, and the file is synced', async () => {
            const d = await queued();
            await writeFile(d.local('Docs/a.txt'), 'remote edit');
            await d.engine.reconcileNow();
            expect(d.waiting()).toEqual([]);
            expect(d.first()).toMatchObject({ resolved: 1, resolution: 'in-sync' });
            expect(stateDb.getItemByPath('Docs/a.txt')?.syncStatus).toBe('synced');
        });

        test('saved again while it waits: the conflict keeps waiting, never closed as if the sides agreed', async () => {
            const d = await queued();
            await writeFile(d.local('Docs/a.txt'), 'local edit 2');
            await (d.engine as any).handleLocalFileChange('Docs/a.txt'); // the watcher: since #72 it hands a waiting conflict to the pass's handling
            await d.engine.reconcileNow();
            expect(d.first().resolved).toBe(0);
            expect(d.waiting().length).toBe(1);
        });

        test('keep-both by hand whose copy fails to upload leaves the conflict waiting, to try again', async () => {
            const d = await queued();
            d.failNext('getFileUploader');
            await expect(d.engine.resolveConflictManually(d.first().id, 'keep-both')).rejects.toThrow();
            expect(d.first().resolved).toBe(0);
            expect(d.first().resolution).toBeNull();
        });

        test('reverted here: the cloud version comes down, and the next pass closes the conflict as in-sync', async () => {
            const d = await queued();
            await writeFile(d.local('Docs/a.txt'), 'original'); // back to what was synced: only the cloud changed now
            await d.engine.reconcileNow();
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('remote edit');
            await d.engine.reconcileNow();
            expect(d.waiting()).toEqual([]);
            expect(d.first()).toMatchObject({ resolved: 1, resolution: 'in-sync' });
        });

        test('switched to keep-both whose copy fails to upload: both stay, and the next pass closes the conflict', async () => {
            const d = await queued();
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            d.failNext('getFileUploader');
            await d.engine.reconcileNow();
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('remote edit');
            await d.engine.reconcileNow(); // the copy uploads as a new file; the file now matches the cloud
            expect(d.waiting()).toEqual([]);
            const copies = [...d.nodes.values()].filter((n) => n.parentUid === 'vol~Docs' && d.nameOf(n) !== 'a.txt');
            expect(copies.map((n) => n.content)).toEqual(['local edit']);
            expect(d.nodes.get('vol~Docs/a.txt')?.content).toBe('remote edit');
            expect(d.calls.trashed).toEqual([]);
        });

        test('keep-local by hand is labelled as the user chose', async () => {
            const d = await queued();
            await d.engine.resolveConflictManually(d.first().id, 'keep-local');
            expect(d.first()).toMatchObject({ resolved: 1, resolution: 'keep-local' });
            expect(d.nodes.get('vol~Docs/a.txt')?.content).toBe('local edit');
        });
    });

    describe('the status counts a local change as syncing from the moment it is seen', () => {
        // A small edit spends seconds waiting to settle and only an instant uploading: the status says syncing for all of
        // it, as the tray and the apps asking it otherwise miss the change (the state stays idle through the wait)
        test('a changed file waiting to settle makes the state syncing until it is uploaded', async () => {
            const d = makeMockDrive();
            let now = Date.now();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                settle: { quietMs: 2000, maxQuietMs: 16_000, maxWaitMs: 120_000, now: () => now, schedule: () => () => {} },
            });
            d.add('notes.txt', 'first');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            now += 20_000;
            expect(engine.getStatus()).toMatchObject({ state: 'idle', pendingUploads: 0 });

            await writeFile(path.join(engine.localRoot(), 'notes.txt'), 'second');
            await (engine as any).handleLocalFileChange('notes.txt');
            expect(d.nodes.get(d.uid('notes.txt'))?.content).toBe('first'); // still waiting to settle
            expect(engine.getStatus()).toMatchObject({ state: 'syncing', pendingUploads: 1 });

            now += 20_000;
            await engine.reconcileNow();
            expect(d.nodes.get(d.uid('notes.txt'))?.content).toBe('second');
            expect(engine.getStatus()).toMatchObject({ state: 'idle', pendingUploads: 0 });
        });
    });

    describe('keep-both of a file that keeps changing (#70)', () => {
        // Only sync passes look at the file here: the looks the settle wait schedules (the watcher's way in) never run, so
        // what is tested is a pass meeting a file still being written. The settle clock is moved by hand.
        test('keep-both waits until the file goes quiet, then downloads the cloud version once', async () => {
            const d = makeMockDrive();
            let now = Date.now();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                settle: { quietMs: 2000, maxQuietMs: 16_000, maxWaitMs: 120_000, now: () => now, schedule: () => () => {} },
            });
            d.add('Kept.txt', 'kept');
            d.add('log.txt', 'line 0\n');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            d.nodes.set(
                d.uid('log.txt'),
                makeMockNode({ uid: d.uid('log.txt'), parentUid: d.root.uid, nameStr: 'log.txt', type: NodeType.File, content: 'cloud edit' }),
            );
            const downloadsBefore = d.calls.downloads.length;

            // Written to every second for well over the 2 minutes after which a changing file is let through anyway
            for (let i = 1; i <= 150; i++) {
                appendFileSync(local('log.txt'), `line ${i}\n`);
                await engine.reconcileNow();
                expect(d.calls.downloads.length).toBe(downloadsBefore); // nothing downloaded only to be thrown away
                now += 1000;
            }
            expect(d.nodes.get(d.uid('log.txt'))?.content).toBe('cloud edit');
            expect(stateDb.listConflicts(true)).toEqual([]);

            // Quiet now: the keep-both runs once, keeping all of the log as a conflict copy
            await engine.reconcileNow(); // seen as it is
            now += 20_000;
            await engine.reconcileNow();
            expect(d.calls.downloads.length).toBe(downloadsBefore + 1);
            expect(await readFile(local('log.txt'), 'utf8')).toBe('cloud edit');
            const copies = (await readdir(engine.localRoot())).filter((n) => n.startsWith('log') && n !== 'log.txt');
            expect(copies.length).toBe(1);
            expect(await readFile(local(copies[0]), 'utf8')).toContain('line 150');
            expect(stateDb.listConflicts(true).map((c) => c.resolution)).toEqual(['keep-both']);
            expect(d.calls.trashed).toEqual([]);
        });

        test('a file let through while changing that then stops keeps both once it has been quiet, without waiting for the minute-long purge', async () => {
            const d = makeMockDrive();
            let now = Date.now();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                settle: { quietMs: 2000, maxQuietMs: 16_000, maxWaitMs: 120_000, now: () => now, schedule: () => () => {} },
            });
            d.add('Kept.txt', 'kept');
            d.add('log.txt', 'line 0\n');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            d.nodes.set(
                d.uid('log.txt'),
                makeMockNode({ uid: d.uid('log.txt'), parentUid: d.root.uid, nameStr: 'log.txt', type: NodeType.File, content: 'cloud edit' }),
            );
            const downloadsBefore = d.calls.downloads.length;
            const forced = () => (engine as any).settlingFiles.get('log.txt')?.forced === true;
            // Written to every second until a pass lets it through only because it kept changing; then it stops
            for (let i = 1; i <= 200 && !forced(); i++) {
                appendFileSync(local('log.txt'), `line ${i}\n`);
                await engine.reconcileNow();
                now += 1000;
            }
            expect(forced()).toBe(true);
            expect(d.calls.downloads.length).toBe(downloadsBefore);

            now += 20_000; // quiet for longer than its wait, well before the 60 s after which a settled entry is forgotten
            await engine.reconcileNow();
            expect(d.calls.downloads.length).toBe(downloadsBefore + 1);
            expect(stateDb.listConflicts(true).map((c) => c.resolution)).toEqual(['keep-both']);
        });
    });
    describe('the watcher never uploads over a cloud version it has not seen (#72)', () => {
        const setup = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            d.calls.uploads.length = 0;
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            // Another device's edit, which no event has told this one about yet
            const cloudEdit = (content: string) =>
                d.nodes.set(
                    d.uid('a.txt'),
                    makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content }),
                );
            const watcherSees = (rel: string) => (engine as any).handleLocalFileChange(rel) as Promise<void>;
            return { ...d, engine, local, cloudEdit, watcherSees };
        };

        test(`keep-both: both versions are kept, and the cloud's stays at the file's name`, async () => {
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            const d = await setup();
            d.cloudEdit('cloud edit');
            await writeFile(d.local('a.txt'), 'local edit');
            await d.watcherSees('a.txt');

            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('cloud edit');
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('cloud edit');
            const copies = (await readdir(d.engine.localRoot())).filter((n) => n.startsWith('a') && n !== 'a.txt');
            expect(copies.length).toBe(1);
            expect(await readFile(d.local(copies[0]), 'utf8')).toBe('local edit');
            expect(stateDb.listConflicts(true).map((c) => c.resolution)).toEqual(['keep-both']);
            expect(d.calls.trashed).toEqual([]);
        });

        // Proton answering with this computer's upload before the last (a game's save written every 10 seconds) is not
        // another device's edit: the new write uploads, with no conflict copy and nothing downloaded over it
        for (const strategy of ['keep-both', 'prompt'] as const) {
            test(`${strategy}: an earlier upload of its own, answered as it changes again, is uploaded over`, async () => {
                stateDb.updateSettings({ conflictStrategy: strategy });
                const d = await setup();
                await writeFile(d.local('a.txt'), 'first edit');
                await d.watcherSees('a.txt');
                const first = { ...d.nodes.get(d.uid('a.txt'))! };
                expect(first.content).toBe('first edit');
                await writeFile(d.local('a.txt'), 'second edit');
                await d.watcherSees('a.txt');
                expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('second edit');
                d.nodes.set(first.uid, first as any); // The server still answers with the first upload
                d.calls.downloads.length = 0;
                await writeFile(d.local('a.txt'), 'third edit');
                await d.watcherSees('a.txt');

                expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('third edit');
                expect(await readFile(d.local('a.txt'), 'utf8')).toBe('third edit');
                expect(d.calls.downloads).toEqual([]);
                expect((await readdir(d.engine.localRoot())).filter((n) => n.includes('(conflict '))).toEqual([]);
                expect(stateDb.listConflicts(true)).toEqual([]);
            });
        }

        test(`prompt: the conflict waits for the user, and neither side is touched`, async () => {
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            const d = await setup();
            d.cloudEdit('cloud edit');
            await writeFile(d.local('a.txt'), 'local edit');
            await d.watcherSees('a.txt');

            expect(d.calls.uploads).toEqual([]);
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('cloud edit');
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('local edit');
            expect(stateDb.listConflicts().map((c) => c.localRelPath)).toEqual(['a.txt']);
            // Saved again while it waits: still nothing goes up
            await writeFile(d.local('a.txt'), 'local edit 2');
            await d.watcherSees('a.txt');
            expect(d.calls.uploads).toEqual([]);
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('cloud edit');
            expect(stateDb.listConflicts().length).toBe(1);
        });

        test(`a file another device moved and edited is left to the sync pass, not uploaded over`, async () => {
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            const d = await setup();
            const folder = d.add('Elsewhere');
            d.nodes.set(
                d.uid('a.txt'),
                makeMockNode({ uid: d.uid('a.txt'), parentUid: folder.uid, nameStr: 'moved.txt', type: NodeType.File, content: 'cloud edit' }),
            );
            await writeFile(d.local('a.txt'), 'local edit');
            await d.watcherSees('a.txt');
            expect(d.calls.uploads).toEqual([]);
            expect(d.calls.downloads.filter((p) => p !== 'Kept.txt' && p !== 'a.txt')).toEqual([]);
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('cloud edit');
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('local edit');
        });

        test(`after a move the sync followed, an edit here still uploads at once`, async () => {
            const d = await setup();
            const folder = d.add('Folder');
            const node = d.nodes.get(d.uid('a.txt'))!;
            d.nodes.set(d.uid('a.txt'), { ...node, parentUid: folder.uid }); // moved by another device
            await d.engine.reconcileNow(); // followed here
            expect(await readFile(d.local('Folder/a.txt'), 'utf8')).toBe('original');
            d.calls.uploads.length = 0;

            await writeFile(d.local('Folder/a.txt'), 'local edit');
            await d.watcherSees('Folder/a.txt');
            expect(d.calls.uploads).toEqual(['Folder/a.txt']);
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('local edit');
        });

        test(`an edit inside a folder another device trashed is never uploaded into the trash`, async () => {
            const d = await setup();
            d.add('Folder/b.txt', 'b');
            await d.engine.reconcileNow();
            d.calls.uploads.length = 0;
            const folder = d.nodes.get(d.uid('Folder'))!;
            d.nodes.set(d.uid('Folder'), { ...folder, trashTime: new Date() }); // only the folder is marked trashed
            await writeFile(d.local('Folder/b.txt'), 'local edit');
            await d.watcherSees('Folder/b.txt');
            expect(d.calls.uploads).toEqual([]);
            expect(await readFile(d.local('Folder/b.txt'), 'utf8')).toBe('local edit');
        });

        test(`a file deleted in Proton Drive and made anew there is never uploaded over by the watcher`, async () => {
            const d = await setup();
            d.nodes.delete(d.uid('a.txt'));
            d.nodes.set(
                'vol~other-a',
                makeMockNode({ uid: 'vol~other-a', parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'new from another device' }),
            );
            await writeFile(d.local('a.txt'), 'local edit');
            await d.watcherSees('a.txt');
            expect(d.calls.uploads).toEqual([]);
            expect(d.nodes.get('vol~other-a')?.content).toBe('new from another device');
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('local edit');
        });

        test(`an edit here with the cloud unchanged still uploads as a new revision, at once`, async () => {
            const d = await setup();
            await writeFile(d.local('a.txt'), 'local edit');
            await d.watcherSees('a.txt');
            expect(d.calls.uploads).toEqual(['a.txt']);
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('local edit');
            expect(stateDb.listConflicts(true)).toEqual([]);
        });
    });

    describe('a manual resolution and a strategy pass never both act on one conflict (#77)', () => {
        const queued = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            await writeFile(local('a.txt'), 'local edit');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            await engine.reconcileNow();
            const [conflict] = stateDb.listConflicts();
            expect(conflict.localRelPath).toBe('a.txt');
            return { ...d, engine, local, conflict };
        };
        // Holds the next getNode of a uid until released
        const holdGetNode = (d: Awaited<ReturnType<typeof queued>>, uid: string) => {
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const getNode = d.sdk.getNode.bind(d.sdk);
            (d.sdk as any).getNode = async (u: string) => {
                if (u === uid) {
                    (d.sdk as any).getNode = getNode;
                    entered();
                    await gate;
                }
                return getNode(u);
            };
            return { release, inside };
        };

        test('a pass under keep-both leaves alone the conflict the user is keeping local by hand', async () => {
            const d = await queued();
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            const held = holdGetNode(d, d.uid('a.txt'));
            const manual = d.engine.resolveConflictManually(d.conflict.id, 'keep-local');
            await held.inside;
            await d.engine.reconcileNow(); // the pass, while the user's choice waits on the network
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('local edit');
            held.release();
            await manual;
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('local edit');
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('local edit');
            expect(stateDb.listConflicts(true).map((c) => [c.id, c.resolution])).toEqual([[d.conflict.id, 'keep-local']]);
        });

        test('a pass that read the file before the user resolved it by hand, and reaches it after, leaves it alone', async () => {
            const d = await queued();
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            d.add('0.txt', 'new from another device'); // sorts first: the pass is busy with it while the user resolves
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const download = (d.sdk as any).getFileRevisionDownloader.bind(d.sdk);
            (d.sdk as any).getFileRevisionDownloader = async (...args: unknown[]) => {
                (d.sdk as any).getFileRevisionDownloader = download;
                entered();
                await gate;
                return download(...args);
            };
            const pass = d.engine.reconcileNow();
            await inside; // the pass has read its listing and records, and waits on 0.txt
            // The user resolves it in a later millisecond than its record was written, as one always does (it is shown
            // to them only once written): the pass tells a record written since by its time (see handleFileConflict)
            const seenAt = stateDb.getItemByPath('a.txt')!.updatedAt;
            while (Date.now() <= seenAt) await Bun.sleep(1);
            await d.engine.resolveConflictManually(d.conflict.id, 'keep-local');
            // A real download serves the revision the pass saw: the cloud's version from before the user's choice
            const node = d.nodes.get(d.uid('a.txt'))!;
            (d.sdk as any).getFileRevisionDownloader = async (revision: string) => {
                if (!revision.startsWith(d.uid('a.txt'))) return download(revision);
                const kept = node.content;
                (node as any).content = 'cloud edit';
                try {
                    return await download(revision);
                } finally {
                    (node as any).content = kept;
                }
            };
            release();
            await pass;
            (d.sdk as any).getFileRevisionDownloader = download;
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('local edit');
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('local edit');
            expect(stateDb.listConflicts(true).map((c) => [c.id, c.resolution])).toEqual([[d.conflict.id, 'keep-local']]);
        });

        test('the user resolving by hand while a pass resolves the same conflict is told to try again, and nothing is relabelled', async () => {
            const d = await queued();
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            // A keep-both pass starts on it and waits on the network, in its download
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const getFileDownloader = (d.sdk as any).getFileRevisionDownloader.bind(d.sdk);
            (d.sdk as any).getFileRevisionDownloader = async (...args: unknown[]) => {
                (d.sdk as any).getFileRevisionDownloader = getFileDownloader;
                entered();
                await gate;
                return (getFileDownloader as any)(...args);
            };
            const held = { release, inside };
            const pass = d.engine.reconcileNow();
            await held.inside;
            await expect(d.engine.resolveConflictManually(d.conflict.id, 'keep-local')).rejects.toMatchObject({ status: 409 });
            held.release();
            await pass;
            expect(stateDb.listConflicts(true).map((c) => c.resolution)).toEqual(['keep-both']);
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('cloud edit');
            expect(d.calls.trashed).toEqual([]);
        });
    });

    describe("a record's parent follows a move (#80)", () => {
        const setup = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                ...{ moveToDesktopTrash: async () => false },
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'a');
            const folder = d.add('Folder');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            expect(stateDb.getItemByPath('a.txt')?.parentNodeUid).toBe(d.root.uid);
            return { ...d, engine, folder };
        };

        test(`a move in Proton Drive the sync follows`, async () => {
            const d = await setup();
            const node = d.nodes.get(d.uid('a.txt'))!;
            d.nodes.set(d.uid('a.txt'), { ...node, parentUid: d.folder.uid });
            await d.engine.reconcileNow();
            expect(stateDb.getItemByPath('Folder/a.txt')?.parentNodeUid).toBe(d.folder.uid);
        });

    });

    describe('the watcher does nothing for a recorded file that has not changed (#89)', () => {
        // A container (VeraCrypt) or cp -p / touch -r writes new content and puts the old time back: only the ctime,
        // which the system sets, says it was written. Skipped, it would never upload, and a later cloud delete would
        // remove the only copy of the edit
        test('an edit that keeps the size and puts the old mtime back still uploads', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('vault.bin', 'AAAAAAAA');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            d.calls.uploads.length = 0;
            const file = path.join(engine.localRoot(), 'vault.bin');
            const before = await stat(file);
            await Bun.sleep(20); // so the write's ctime is after the record's
            await writeFile(file, 'BBBBBBBB');
            await utimes(file, before.atime, before.mtime);
            await (engine as any).handleLocalFileChange('vault.bin');
            expect(d.calls.uploads).toEqual(['vault.bin']);
            expect(d.nodes.get(d.uid('vault.bin'))?.content).toBe('BBBBBBBB');
        });

        test(`no hash, no look-up, no upload; an edit still goes up`, async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            d.calls.uploads.length = 0;
            const getNode = spyOn(d.sdk, 'getNode');
            try {
                await (engine as any).handleLocalFileChange('a.txt'); // a spurious report: nothing changed
                expect(getNode).not.toHaveBeenCalled();
                expect(d.calls.uploads).toEqual([]);

                await writeFile(path.join(engine.localRoot(), 'a.txt'), 'edited');
                await (engine as any).handleLocalFileChange('a.txt');
                expect(d.calls.uploads).toEqual(['a.txt']);
            } finally {
                getNode.mockRestore();
            }
        });
    });

    describe('local changes are handled a few at a time (#90)', () => {
        test('one file busy uploading never takes every turn from the others', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
                localChangeConcurrency: 2,
            });
            d.add('Kept.txt', 'kept');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            await writeFile(local('big.bin'), 'v1');
            await writeFile(local('other.txt'), 'other');
            // big.bin's upload waits on the network, inside its look (which then holds its turn and its place in the queue)
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const uploadNewFile = (engine as any).uploadNewFile.bind(engine);
            (engine as any).uploadNewFile = async (rel: string, ...rest: unknown[]) => {
                if (rel === 'big.bin') await gate;
                return uploadNewFile(rel, ...rest);
            };
            const first = (engine as any).handleLocalFileChange('big.bin');
            await Bun.sleep(5);
            const again = [1, 2, 3].map(() => (engine as any).handleLocalFileChange('big.bin')); // it keeps changing
            await Bun.sleep(5);
            const other = (engine as any).handleLocalFileChange('other.txt');
            const done = await Promise.race([other.then(() => 'done'), Bun.sleep(500).then(() => 'kept waiting')]);
            expect(done).toBe('done'); // not kept waiting behind big.bin
            expect(d.calls.uploads).toEqual(['other.txt']);
            release();
            await Promise.all([first, ...again]);
            expect(d.calls.uploads).toContain('big.bin');
        });

        test('thirty new files reported at once: never more than the limit at a time, and all of them upload', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
                localChangeConcurrency: 3,
            });
            d.add('Kept.txt', 'kept');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const names = Array.from({ length: 30 }, (_, i) => `new-${i}.txt`);
            for (const name of names) await writeFile(path.join(engine.localRoot(), name), name);
            let running = 0;
            let most = 0;
            const now = (engine as any).handleLocalFileChangeNow.bind(engine);
            (engine as any).handleLocalFileChangeNow = async (rel: string) => {
                running++;
                most = Math.max(most, running);
                try {
                    await Bun.sleep(2);
                    return await now(rel);
                } finally {
                    running--;
                }
            };
            await Promise.all(names.map((name) => (engine as any).handleLocalFileChange(name)));
            expect(most).toBe(3);
            expect(d.calls.uploads.sort()).toEqual([...names].sort());
        });
    });

    describe('an edit that keeps the size and puts the old mtime back is never taken for no change (#105)', () => {
        const written = async () => {
            const d = makeMockDrive();
            const trashed: string[] = [];
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async (fullPath: string) => (trashed.push(fullPath), false),
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('vault.bin', 'AAAAAAAA');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            d.calls.uploads.length = 0;
            const file = path.join(engine.localRoot(), 'vault.bin');
            const before = await stat(file);
            await Bun.sleep(20); // the write's ctime comes after the record
            await writeFile(file, 'BBBBBBBB'); // as a VeraCrypt container, cp -p or touch -r would: same size, old time back
            await utimes(file, before.atime, before.mtime);
            return { ...d, engine, file, trashed };
        };

        test('a file whose ctime moved but not its content (chmod) is hashed once, not on every pass', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            await Bun.sleep(20);
            await chmod(path.join(engine.localRoot(), 'a.txt'), 0o600);
            await Bun.sleep(30); // a hash this close to the chmod counts it as a write after, and is made again (#109)
            const hashes = spyOn(fileOpsModule, 'computeLocalFileSha1');
            try {
                await engine.reconcileNow();
                await engine.reconcileNow();
                expect(hashes.mock.calls.filter(([p]) => String(p).endsWith('a.txt')).length).toBe(1); // the first pass only
                expect(d.calls.uploads).toEqual([]);
            } finally {
                hashes.mockRestore();
            }
        });

        test('a cloud file that claims no sha1 is hashed once too after a chmod', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            const added = d.add('legacy.txt', 'from an older client');
            const node = d.nodes.get(added.uid)!;
            d.nodes.set(added.uid, { ...node, activeRevision: { ...node.activeRevision!, claimedDigests: { sha1: undefined } } } as any);
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            await Bun.sleep(20);
            await chmod(path.join(engine.localRoot(), 'legacy.txt'), 0o600);
            await Bun.sleep(30); // a hash this close to the chmod counts it as a write after, and is made again (#109)
            const hashes = spyOn(fileOpsModule, 'computeLocalFileSha1');
            try {
                for (let i = 0; i < 3; i++) await engine.reconcileNow();
                expect(hashes.mock.calls.filter(([p]) => String(p).endsWith('legacy.txt')).length).toBe(1);
                expect(d.calls.uploads).toEqual([]);
            } finally {
                hashes.mockRestore();
            }
        });

        test('a sync pass uploads it', async () => {
            const d = await written();
            await d.engine.reconcileNow();
            expect(d.calls.uploads).toEqual(['vault.bin']);
            expect(d.nodes.get(d.uid('vault.bin'))?.content).toBe('BBBBBBBB');
        });

        test('a cloud delete before it uploaded keeps it here', async () => {
            const d = await written();
            d.nodes.delete(d.uid('vault.bin'));
            await d.engine.reconcileNow();
            expect(d.calls.uploads).toEqual([]);
            // Kept: as it was (the desktop Trash failed here) or as handed to it, never removed outright
            const kept = (await readFile(d.file, 'utf8').catch(() => null)) ?? (d.trashed.length ? 'handed to the Trash' : null);
            expect(kept === 'BBBBBBBB' || kept === 'handed to the Trash').toBe(true);
        });
    });

    describe('nothing else acts on a file while the user resolves its conflict by hand (#104)', () => {
        const queued = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            await writeFile(local('a.txt'), 'local edit');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            await engine.reconcileNow();
            const [conflict] = stateDb.listConflicts();
            return { ...d, engine, local, conflict, files: localFiles(stateDb, () => engine.localRoot()) };
        };
        // Holds the next call of an SDK method until released
        const hold = (d: Awaited<ReturnType<typeof queued>>, method: string) => {
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const real = (d.sdk as any)[method].bind(d.sdk);
            (d.sdk as any)[method] = async (...args: unknown[]) => {
                (d.sdk as any)[method] = real;
                entered();
                await gate;
                return real(...args);
            };
            return { release, inside };
        };

        test('keep-remote by hand never replaces a save made while the cloud version downloads', async () => {
            const d = await queued();
            const held = hold(d, 'getFileRevisionDownloader');
            const manual = d.engine.resolveConflictManually(d.conflict.id, 'keep-remote');
            await held.inside;
            await writeFile(d.local('a.txt'), 'saved meanwhile');
            held.release();
            await expect(manual).rejects.toMatchObject({ status: 409 });
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('saved meanwhile');
            expect(stateDb.getConflictById(d.conflict.id)?.resolved).toBe(0);
        });

        // #199 put setting the download's time, and looking at it, before placing: never between the check that the file
        // here is unchanged (beforePlacing) and the placing, where a save would be overwritten
        test('keep-remote by hand never replaces a save made as the download is readied to be placed (#199)', async () => {
            const d = await queued();
            const real = fsPromises.utimes;
            const spy = spyOn(fsPromises, 'utimes').mockImplementation(async (p: any, a: any, m: any) => {
                await writeFile(d.local('a.txt'), 'saved meanwhile');
                return real(p, a, m);
            });
            try {
                await d.engine.resolveConflictManually(d.conflict.id, 'keep-remote').catch(() => {});
            } finally {
                spy.mockRestore();
            }
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('saved meanwhile');
        });

        test('a delete here seen while the user resolves by hand ends nothing and records nothing', async () => {
            const d = await queued();
            const held = hold(d, 'getNode');
            const manual = d.engine.resolveConflictManually(d.conflict.id, 'keep-local');
            await held.inside;
            await rm(d.local('a.txt'));
            await (d.engine as any).handleLocalFileChange('a.txt');
            expect(stateDb.getItemByPath('a.txt')).not.toBeNull();
            expect(stateDb.getConflictById(d.conflict.id)?.resolved).toBe(0);
            expect(d.calls.trashed).toEqual([]);
            held.release();
            await manual.catch(() => {});
        });

        test('a move in Proton Drive is not followed here while the user resolves by hand', async () => {
            const d = await queued();
            const folder = d.add('Moved');
            const held = hold(d, 'getNode');
            const manual = d.engine.resolveConflictManually(d.conflict.id, 'keep-local');
            await held.inside;
            const node = d.nodes.get(d.uid('a.txt'))!;
            d.nodes.set(d.uid('a.txt'), { ...node, parentUid: folder.uid });
            await d.engine.reconcileNow();
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('local edit');
            expect(await d.files.exists('Moved/a.txt')).toBe(false); // not downloaded again as a new file there
            expect(stateDb.getItemByPath('a.txt')?.nodeUid).toBe(d.uid('a.txt'));
            held.release();
            await manual.catch(() => {});
        });
    });

    describe('two looks at one file never run at once (#108)', () => {
        test('looks that found the same running one take turns after it, never together', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const file = path.join(engine.localRoot(), 'a.txt');
            await writeFile(file, 'v1');
            let running = 0;
            let most = 0;
            let uploads = 0;
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const real = (engine as any).uploadLocalToRemote.bind(engine);
            (engine as any).uploadLocalToRemote = async (rel: string, ...rest: unknown[]) => {
                if (rel !== 'a.txt') return real(rel, ...rest);
                const nth = ++uploads;
                running++;
                most = Math.max(most, running);
                try {
                    const result = await real(rel, ...rest);
                    await Bun.sleep(5);
                    if (nth === 1) await gate; // the first look stays at work after its upload
                    return result;
                } finally {
                    running--;
                }
            };
            // Straight to the look, past the turns of #90: as looks resumed together after an availability change
            const look = (engine as any).handleLocalFileChangeNow.bind(engine);
            const first = look('a.txt');
            for (let i = 0; i < 100 && uploads === 0; i++) await Bun.sleep(5); // v1 is up, and the first look holds on
            await writeFile(file, 'v2 is longer'); // changed again: both later looks have something to upload
            const later = [look('a.txt'), look('a.txt')];
            await Bun.sleep(10);
            release();
            await Promise.all([first, ...later]);
            expect(most).toBe(1);
            const inCloud = [...d.nodes.values()].filter((n) => n.parentUid === d.root.uid && d.nameOf(n) === 'a.txt');
            expect(inCloud.map((n) => n.content)).toEqual(['v2 is longer']);
        });
    });

    describe('Keep Local by hand on a file another device trashed (#111)', () => {
        const trashedWhileWaiting = async (trashKeepsName: boolean, rel = 'a.txt') => {
            const d = makeMockDrive();
            // A desktop Trash that works: a file taken for deleted in the cloud would leave the sync folder
            const desktopTrashed: string[] = [];
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async (fullPath: string) => {
                    desktopTrashed.push(fullPath);
                    await rm(fullPath, { recursive: true, force: true });
                    return true;
                },
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add(rel, 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const file = path.join(engine.localRoot(), rel);
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            await writeFile(file, 'local edit');
            const node = d.nodes.get(d.uid(rel))!;
            d.nodes.set(d.uid(rel), makeMockNode({ uid: d.uid(rel), parentUid: node.parentUid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            await engine.reconcileNow();
            const [conflict] = stateDb.listConflicts();
            if (rel === 'a.txt') {
                // Another device moves it to the Proton Drive trash; whether the trash still holds its name there is the API's
                const edited = d.nodes.get(d.uid(rel))!;
                d.nodes.set(d.uid(rel), { ...edited, trashTime: new Date(), ...(trashKeepsName ? {} : { parentUid: 'vol~trash' }) });
            }
            const liveCopies = () => [...d.nodes.values()].filter((n) => n.parentUid === d.root.uid && d.nameOf(n) === 'a.txt' && !n.trashTime);
            return { ...d, engine, file, conflict, liveCopies, desktopTrashed };
        };

        test('with its name free, the local version uploads as a new file, never into the trash', async () => {
            const d = await trashedWhileWaiting(false);
            await d.engine.resolveConflictManually(d.conflict.id, 'keep-local');
            expect(d.liveCopies().map((n) => n.content)).toEqual(['local edit']);
            expect(stateDb.getItemByPath('a.txt')?.nodeUid).toBe(d.liveCopies()[0].uid);
            expect(stateDb.getConflictById(d.conflict.id)?.resolution).toBe('keep-local');
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('cloud edit'); // nothing landed in the trashed one
            await d.engine.reconcileNow();
            expect(await readFile(d.file, 'utf8')).toBe('local edit');
            expect(d.calls.trashed).toEqual([]);
        });

        test('with its name still held by the trashed file, nothing lands in the trash, and the file stays here', async () => {
            const d = await trashedWhileWaiting(true);
            await d.engine.resolveConflictManually(d.conflict.id, 'keep-local');
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('cloud edit');
            expect(stateDb.getConflictById(d.conflict.id)?.resolution).toBe('keep-local');
            expect(stateDb.getItemByPath('a.txt')).toBeNull(); // let go of the trashed node
            await d.engine.reconcileNow();
            // Never taken for deleted in the cloud: not removed, not moved to the desktop Trash
            expect(await readFile(d.file, 'utf8')).toBe('local edit');
            expect(d.desktopTrashed).toEqual([]);
            expect(d.calls.trashed).toEqual([]);
            // Once the trash lets go of the name, it uploads as a new file
            d.nodes.delete(d.uid('a.txt'));
            await d.engine.reconcileNow();
            expect(d.liveCopies().map((n) => n.content)).toEqual(['local edit']);
            expect(await readFile(d.file, 'utf8')).toBe('local edit');
        });

        test('in a folder another device trashed, nothing is put in that folder and nothing changes', async () => {
            const d = await trashedWhileWaiting(true, 'dir/a.txt');
            // Another device renames it, then trashes the folder: its old name there is free
            const node = d.nodes.get(d.uid('dir/a.txt'))!;
            d.nodes.set(d.uid('dir/a.txt'), { ...node, name: { ok: true, value: 'renamed.txt' } } as typeof node);
            const dir = d.nodes.get(d.uid('dir'))!;
            d.nodes.set(d.uid('dir'), { ...dir, trashTime: new Date() });
            const before = d.nodes.size;
            await expect(d.engine.resolveConflictManually(d.conflict.id, 'keep-local')).rejects.toMatchObject({ status: 409 });
            expect(d.nodes.size).toBe(before);
            expect(d.nodes.get(d.uid('dir/a.txt'))?.content).toBe('cloud edit');
            expect(stateDb.getConflictById(d.conflict.id)?.resolved).toBe(0);
            expect(await readFile(d.file, 'utf8')).toBe('local edit');
        });
    });

    describe('a waiting conflict on a cloud file that claims no sha1 closes too (#88)', () => {
        test('reverted here, the cloud version comes down, and the next pass closes the conflict, hashing once more at most', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            const noSha1 = (uid: string) => {
                const node = d.nodes.get(uid)!;
                d.nodes.set(uid, { ...node, activeRevision: { ...node.activeRevision!, claimedDigests: { sha1: undefined } } } as any);
            };
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            noSha1(d.uid('a.txt'));
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const file = path.join(engine.localRoot(), 'a.txt');
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            await writeFile(file, 'local edit');
            await Bun.sleep(5);
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'a cloud edit' }));
            noSha1(d.uid('a.txt'));
            await engine.reconcileNow();
            const [conflict] = stateDb.listConflicts();
            expect(conflict.localRelPath).toBe('a.txt');

            await writeFile(file, 'original'); // back to what was synced: only the cloud changed now
            await engine.reconcileNow();
            expect(await readFile(file, 'utf8')).toBe('a cloud edit');
            await engine.reconcileNow();
            expect(stateDb.getConflictById(conflict.id)).toMatchObject({ resolved: 1, resolution: 'in-sync' });
        });
    });

    describe('a drive rename or delete and a resolution by hand of the same file never overlap (#112)', () => {
        const queued = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            await writeFile(local('a.txt'), 'local edit');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            await engine.reconcileNow();
            const [conflict] = stateDb.listConflicts();
            expect(conflict.localRelPath).toBe('a.txt');
            // Holds the resolution's first look at the node until released
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const getNode = d.sdk.getNode.bind(d.sdk);
            const holdResolution = () => {
                (d.sdk as any).getNode = async (u: string) => {
                    if (u === d.uid('a.txt')) {
                        (d.sdk as any).getNode = getNode;
                        entered();
                        await gate;
                    }
                    return getNode(u);
                };
                return { release, inside };
            };
            return { ...d, engine, local, conflict, holdResolution };
        };

    });

    describe("a record's parent once its folder is in Proton Drive, and after an adopted stray node (#103)", () => {
    });

    describe('keep-both by hand when the user deletes or moves its conflict copy meanwhile (#122)', () => {
        for (const what of ['deleted', 'moved'] as const) {
            test(`a conflict copy ${what} before its upload: kept both as asked, nothing recorded for the copy`, async () => {
                const d = makeMockDrive();
                const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                    moveToDesktopTrash: async () => false,
                    settle: { quietMs: 0 },
                });
                d.add('Kept.txt', 'kept');
                d.add('a.txt', 'original');
                engine.availability.setPin(d.root.uid, 'pinned', false);
                await engine.reconcileNow();
                stateDb.updateSettings({ conflictStrategy: 'prompt' });
                const local = (rel: string) => path.join(engine.localRoot(), rel);
                await writeFile(local('a.txt'), 'local edit');
                d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
                await engine.reconcileNow();
                const [conflict] = stateDb.listConflicts();
                const upload = (engine as any).uploadConflictCopy.bind(engine);
                let copy = '';
                (engine as any).uploadConflictCopy = async (rel: string, ...rest: unknown[]) => {
                    copy = rel;
                    if (what === 'deleted') await rm(local(rel));
                    else await rename(local(rel), local('elsewhere.txt'));
                    return upload(rel, ...rest);
                };
                const resolved = await engine.resolveConflictManually(conflict.id, 'keep-both');
                expect(resolved.resolution).toBe('keep-both');
                // #127: it names no copy that isn't there
                expect(resolved.conflictCopyPath).toBeNull();
                expect(await readFile(local('a.txt'), 'utf8')).toBe('cloud edit');
                expect(stateDb.getItemByPath(copy)).toBeNull();
                if (what === 'moved') expect(await readFile(local('elsewhere.txt'), 'utf8')).toBe('local edit');
                await engine.reconcileNow();
                expect(await readFile(local('a.txt'), 'utf8')).toBe('cloud edit');
                if (what === 'moved') {
                    const uploaded = [...d.nodes.values()].filter((n) => n.parentUid === d.root.uid && d.nameOf(n) === 'elsewhere.txt');
                    expect(uploaded.map((n) => n.content)).toEqual(['local edit']);
                } else {
                    expect([...d.nodes.values()].filter((n) => d.nameOf(n).includes('(conflict'))).toEqual([]);
                }
            });
        }

        test('a conflict copy deleted as its upload starts, under the keep-both setting: settled, nothing left in the cloud', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            await writeFile(local('a.txt'), 'local edit');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            // The copy goes as the upload is asked for, before anything of it is read
            const getFileUploader = d.sdk.getFileUploader.bind(d.sdk);
            (d.sdk as any).getFileUploader = async (parent: NodeEntity, name: string, metadata: any) => {
                if (name.includes('(conflict')) await rm(path.join(engine.localRoot(), name), { force: true });
                return getFileUploader(parent, name, metadata);
            };
            await engine.reconcileNow();
            expect(await readFile(local('a.txt'), 'utf8')).toBe('cloud edit');
            expect(stateDb.listConflicts()).toEqual([]);
            // #127: no copy is named, the log says what happened, and no upload is said to have failed
            expect(stateDb.listConflicts(true).map((c) => [c.resolution, c.conflictCopyPath])).toEqual([['keep-both', null]]);
            const activity = stateDb.listActivity().map((a) => a.details ?? '');
            expect(activity.filter((t) => t.startsWith('Upload failed'))).toEqual([]);
            expect(activity.some((t) => t.includes('was moved or deleted before it uploaded'))).toBe(true);
            expect([...d.nodes.values()].filter((n) => d.nameOf(n).includes('(conflict'))).toEqual([]);
            expect(stateDb.getAllItems().filter((i) => i.localRelPath.includes('(conflict'))).toEqual([]);
        });
    });

    describe('a drive rename or delete and a resolution by the conflict setting never overlap (#121)', () => {
        const conflicted = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            await writeFile(local('a.txt'), 'local edit');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            const copies = async () => (await readdir(engine.localRoot())).filter((n) => n.includes('(conflict'));
            return { ...d, engine, local, copies };
        };

    });

    describe('keep-both again after an unfinished one, when the earlier copy goes as it uploads (#137)', () => {
        for (const what of ['deleted', 'moved'] as const) test(`a retry by hand after the earlier copy is ${what} makes a new copy from the file as it is, and no upload is said to have failed`, async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            await writeFile(local('a.txt'), 'local edit');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            await engine.reconcileNow();
            const [conflict] = stateDb.listConflicts();
            // The first keep-both by hand fails at the download: its copy stays, made but not uploaded
            const download = (d.sdk as any).getFileRevisionDownloader.bind(d.sdk);
            (d.sdk as any).getFileRevisionDownloader = async () => {
                (d.sdk as any).getFileRevisionDownloader = download;
                throw new Error('network down');
            };
            await expect(engine.resolveConflictManually(conflict.id, 'keep-both')).rejects.toThrow();
            const copies = () => readdir(engine.localRoot()).then((names) => names.filter((n) => n.includes('(conflict')));
            const [earlier] = await copies();
            expect(earlier).toBeDefined();
            // The user tries again at once; the earlier copy goes as it uploads
            const getFileUploader = d.sdk.getFileUploader.bind(d.sdk);
            (d.sdk as any).getFileUploader = async (parent: NodeEntity, name: string, metadata: any) => {
                if (name === earlier) {
                    (d.sdk as any).getFileUploader = getFileUploader;
                    if (what === 'deleted') await rm(local(name), { force: true });
                    else await rename(local(name), local('kept elsewhere.txt'));
                }
                return getFileUploader(parent, name, metadata);
            };
            const resolved = await engine.resolveConflictManually(conflict.id, 'keep-both');
            expect(resolved.resolution).toBe('keep-both');
            expect(await readFile(local('a.txt'), 'utf8')).toBe('cloud edit');
            const now = await copies();
            expect(now.length).toBe(1);
            expect(await readFile(local(now[0]), 'utf8')).toBe('local edit');
            const inCloud = [...d.nodes.values()].filter((n) => d.nameOf(n).includes('(conflict'));
            expect(inCloud.map((n) => n.content)).toEqual(['local edit']);
            expect(stateDb.listActivity().filter((a) => (a.details ?? '').startsWith('Upload failed'))).toEqual([]);
            if (what === 'moved') {
                // Kept where the user put it: a new local file, uploaded by a later pass. Two copies, nothing lost
                expect(await readFile(local('kept elsewhere.txt'), 'utf8')).toBe('local edit');
                await engine.reconcileNow();
                const elsewhere = [...d.nodes.values()].filter((n) => d.nameOf(n) === 'kept elsewhere.txt');
                expect(elsewhere.map((n) => n.content)).toEqual(['local edit']);
            }
        });
    });

    describe('other sync work holds off a file being resolved by the conflict setting, as for one resolved by hand (#140)', () => {
        const synced = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'a');
            const folder = d.add('Folder');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            // A resolution by the setting is working on a.txt
            (engine as any).strategyResolvingPaths.add('a.txt');
            return { ...d, engine, local, folder };
        };

        test('a second resolution by the setting never starts on a file one is resolving, nor ends its claim', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const file = path.join(engine.localRoot(), 'a.txt');
            await writeFile(file, 'local edit');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            stateDb.updateSettings({ conflictStrategy: 'keep-both' });
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            let downloads = 0;
            (d.sdk as any).getFileRevisionDownloader = ((orig) => async (...args: unknown[]) => {
                downloads++;
                if (downloads === 1) {
                    entered();
                    await gate;
                }
                return orig(...args);
            })((d.sdk as any).getFileRevisionDownloader.bind(d.sdk));
            const record = stateDb.getItemByPath('a.txt')!;
            const resolve = () =>
                (engine as any).handleFileConflict('a.txt', file, d.nodes.get(d.uid('a.txt')), 'local-sha1', null, 0, 0, new Map(), stateDb.getSettings(), 0, record);
            const first = resolve();
            await inside;
            await resolve(); // a watcher look reaching the same conflict
            expect(downloads).toBe(1);
            expect((engine as any).strategyResolvingPaths.has('a.txt')).toBe(true); // the first still holds its claim
            release();
            await first;
            expect(await readFile(file, 'utf8')).toBe('cloud edit');
            const copies = (await readdir(engine.localRoot())).filter((n) => n.includes('(conflict'));
            expect(copies.length).toBe(1); // one copy: the second never made its own
            expect(await readFile(path.join(engine.localRoot(), copies[0]), 'utf8')).toBe('local edit');
        });

        test('a local delete is not taken to the cloud meanwhile', async () => {
            const d = await synced();
            await rm(d.local('a.txt'));
            await (d.engine as any).trashForDeletedLocal('a.txt', d.nodes.get(d.uid('a.txt')));
            expect(d.calls.trashed).toEqual([]);
        });

        test('a cloud move is not followed meanwhile', async () => {
            const d = await synced();
            const node = d.nodes.get(d.uid('a.txt'))!;
            d.nodes.set(d.uid('a.txt'), { ...node, parentUid: d.folder.uid });
            await (d.engine as any).afterGoneFromCloudPath('a.txt');
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('a');
            expect(stateDb.getItemByPath('a.txt')?.nodeUid).toBe(d.uid('a.txt'));
        });

        test('a cloud move found from its new path is not followed meanwhile', async () => {
            const d = await synced();
            const node = d.nodes.get(d.uid('a.txt'))!;
            const moved = { ...node, parentUid: d.folder.uid };
            d.nodes.set(d.uid('a.txt'), moved);
            await (d.engine as any).reconcileSinglePath('Folder/a.txt', moved, undefined, undefined, new Map(), stateDb.getSettings(), 0);
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('a');
            expect(stateDb.getItemByPath('a.txt')?.nodeUid).toBe(d.uid('a.txt'));
        });
    });

    describe('the conflict setting never acts on a file a drive change took since the pass read it (#139)', () => {
    });

    describe('a local folder delete holds off while a file in it is being resolved (#143)', () => {
        for (const how of ['by hand', 'by the setting'] as const) {
            test(`nothing in the folder is trashed in the cloud while a file in it is resolved ${how}`, async () => {
                const d = makeMockDrive();
                const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                    moveToDesktopTrash: async () => false,
                    settle: { quietMs: 0 },
                });
                d.add('Kept.txt', 'kept');
                d.add('Folder/a.txt', 'a');
                d.add('Folder/b.txt', 'b');
                d.add('Folder/Sub/x.txt', 'x');
                d.add('Folder2/a.txt', 'other'); // named alike, outside it
                engine.availability.setPin(d.root.uid, 'pinned', false);
                await engine.reconcileNow();
                const resolving = (engine as any)[how === 'by hand' ? 'manualResolvingPaths' : 'strategyResolvingPaths'];
                resolving.add('Folder/Sub/x.txt');
                await rm(path.join(engine.localRoot(), 'Folder'), { recursive: true });
                await (engine as any).trashForDeletedLocal('Folder', d.nodes.get(d.uid('Folder')));
                await engine.reconcileNow(); // a whole pass, too, while the resolution runs
                expect(d.calls.trashed).toEqual([]);
                expect(stateDb.getItemByPath('Folder/Sub/x.txt')).not.toBeNull();
                // A file being resolved in a folder only named alike holds nothing off
                resolving.delete('Folder/Sub/x.txt');
                resolving.add('Folder2/a.txt');
                await (engine as any).trashForDeletedLocal('Folder', d.nodes.get(d.uid('Folder')));
                expect(d.calls.trashed).toEqual([[d.uid('Folder')]]);
                resolving.delete('Folder2/a.txt');
                await engine.reconcileNow();
                expect(stateDb.getAllItems().filter((i) => i.localRelPath.startsWith('Folder/'))).toEqual([]);
            });
        }
    });

    describe('a drive rename stays visible to work under way even if a step after the move fails (#145)', () => {
    });

    describe('a cloud delete of a folder holds off while a file in it is being resolved (#150)', () => {
        for (const how of ['by hand', 'by the setting'] as const) {
            for (const via of ['its event', 'a pass']) {
                test(`nothing in the folder is removed here while a file in it is resolved ${how}, found by ${via}`, async () => {
                    const d = makeMockDrive();
                    const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                        moveToDesktopTrash: async () => false,
                        settle: { quietMs: 0 },
                    });
                    d.add('Kept.txt', 'kept');
                    d.add('Folder/Sub/a.txt', 'a');
                    d.add('Folder/b.txt', 'b');
                    engine.availability.setPin(d.root.uid, 'pinned', false);
                    await engine.reconcileNow();
                    const local = (rel: string) => path.join(engine.localRoot(), rel);
                    const resolving = (engine as any)[how === 'by hand' ? 'manualResolvingPaths' : 'strategyResolvingPaths'];
                    resolving.add('Folder/Sub/a.txt');
                    // Another device trashes the folder
                    const folder = d.nodes.get(d.uid('Folder'))!;
                    d.nodes.set(d.uid('Folder'), { ...folder, trashTime: new Date(), parentUid: 'vol~trash' });
                    if (via === 'its event') await (engine as any).removeAfterCloudDelete('Folder', 'trashed');
                    else await engine.reconcileNow();
                    expect(await readFile(local('Folder/Sub/a.txt'), 'utf8')).toBe('a');
                    expect(await readFile(local('Folder/b.txt'), 'utf8')).toBe('b');
                    expect(stateDb.getItemByPath('Folder/Sub/a.txt')).not.toBeNull();
                    // Once it is resolved, the next pass takes the delete here
                    resolving.delete('Folder/Sub/a.txt');
                    await engine.reconcileNow();
                    expect(await stat(local('Folder')).catch(() => null)).toBeNull();
                    expect(stateDb.getAllItems().filter((i) => i.localRelPath.startsWith('Folder'))).toEqual([]);
                });
            }
        }

        test('through its real event, the index let go of first, nothing is removed here until the next pass after', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Folder/Sub/a.txt', 'a');
            d.add('Folder/b.txt', 'b');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            (engine as any).strategyResolvingPaths.add('Folder/Sub/a.txt');
            const folder = d.nodes.get(d.uid('Folder'))!;
            d.nodes.set(folder.uid, { ...folder, trashTime: new Date(), parentUid: 'vol~trash' });
            await (engine as any).handleRemoteDriveEventNow({
                type: DriveEventType.NodeUpdated, nodeUid: folder.uid, parentNodeUid: 'vol~trash', isTrashed: true, treeEventScopeId: 's', eventId: 'e1',
            });
            const uploads = d.calls.uploads.length;
            await engine.reconcileNow(); // a pass meanwhile: nothing uploaded, nothing removed
            expect(d.calls.uploads.length).toBe(uploads);
            expect(await readFile(local('Folder/b.txt'), 'utf8')).toBe('b');
            (engine as any).strategyResolvingPaths.delete('Folder/Sub/a.txt');
            await engine.reconcileNow();
            expect(await stat(local('Folder')).catch(() => null)).toBeNull();
        });

        test('keep-both on a file whose folder was trashed in the cloud never puts its copy in that trash', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Folder/a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            stateDb.updateSettings({ conflictStrategy: 'prompt' });
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            await writeFile(local('Folder/a.txt'), 'mine');
            const node = d.nodes.get(d.uid('Folder/a.txt'))!;
            d.nodes.set(d.uid('Folder/a.txt'), makeMockNode({ uid: d.uid('Folder/a.txt'), parentUid: node.parentUid, nameStr: 'a.txt', type: NodeType.File, content: 'theirs' }));
            await engine.reconcileNow();
            const [conflict] = stateDb.listConflicts();
            // Another device trashes the folder as the user keeps both
            const folder = d.nodes.get(d.uid('Folder'))!;
            d.nodes.set(d.uid('Folder'), { ...folder, trashTime: new Date() });
            await engine.resolveConflictManually(conflict.id, 'keep-both').catch(() => {});
            await engine.reconcileNow();
            // The user's version is still on this computer, never only in the Proton Drive trash
            const mine = [];
            for (const name of await readdir(local('Folder')).catch(() => [] as string[])) {
                if ((await readFile(local(`Folder/${name}`), 'utf8').catch(() => '')) === 'mine') mine.push(name);
            }
            expect(mine.length).toBe(1);
            const inTrashedFolder = [...d.nodes.values()].filter((n) => n.parentUid === folder.uid && n.content === 'mine');
            expect(inTrashedFolder).toEqual([]);
        });

        test('nor is a cloud move of the folder followed here meanwhile', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Folder/Sub/a.txt', 'a');
            const other = d.add('Other');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            (engine as any).strategyResolvingPaths.add('Folder/Sub/a.txt');
            const folder = d.nodes.get(d.uid('Folder'))!;
            d.nodes.set(d.uid('Folder'), { ...folder, parentUid: other.uid });
            await (engine as any).afterGoneFromCloudPath('Folder');
            expect(await readFile(local('Folder/Sub/a.txt'), 'utf8')).toBe('a');
            expect(stateDb.getItemByPath('Folder/Sub/a.txt')).not.toBeNull();
            (engine as any).strategyResolvingPaths.delete('Folder/Sub/a.txt');
            await engine.reconcileNow();
            expect(await readFile(local('Other/Folder/Sub/a.txt'), 'utf8')).toBe('a');
        });
    });

    describe('a drive delete that rolls back is never seen as having happened (#154)', () => {
    });

    describe('a stale move marker never moves a new file over another on the next start (#153)', () => {
    });

    describe('a new local file is never uploaded into a folder in the Proton Drive trash (#160)', () => {
        test('it stays on this computer, unrecorded, and the folder removal keeps it', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Folder/a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            // Another device trashes the folder; before this computer removes it, the user saves a new file in it
            const folder = d.nodes.get(d.uid('Folder'))!;
            d.nodes.set(d.uid('Folder'), { ...folder, trashTime: new Date() });
            await writeFile(local('Folder/new.txt'), 'new');
            await (engine as any).handleLocalFileChange('Folder/new.txt');
            expect([...d.nodes.values()].filter((n) => n.parentUid === folder.uid && d.nameOf(n) === 'new.txt')).toEqual([]);
            expect(stateDb.getItemByPath('Folder/new.txt')).toBeNull();
            await engine.reconcileNow();
            expect(await readFile(local('Folder/new.txt'), 'utf8')).toBe('new'); // only on this computer: kept
        });

        for (const via of ['the watcher', 'a pass']) {
            test(`nor is a new local folder made in it, seen by ${via}`, async () => {
                const d = makeMockDrive();
                const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                    moveToDesktopTrash: async () => false,
                    settle: { quietMs: 0 },
                });
                d.add('Kept.txt', 'kept');
                d.add('Folder/a.txt', 'a');
                engine.availability.setPin(d.root.uid, 'pinned', false);
                await engine.reconcileNow();
                const local = (rel: string) => path.join(engine.localRoot(), rel);
                const folder = d.nodes.get(d.uid('Folder'))!;
                d.nodes.set(d.uid('Folder'), { ...folder, trashTime: new Date() });
                await mkdir(local('Folder/Empty'));
                if (via === 'the watcher') {
                    await (engine as any).handleLocalFileChange('Folder/Empty');
                } else {
                    const st = await stat(local('Folder/Empty'));
                    const info = { isDirectory: true, size: 0, mtimeMs: st.mtimeMs, ctimeMs: st.ctimeMs };
                    await (engine as any).reconcileSinglePath('Folder/Empty', undefined, info, undefined, new Map(), stateDb.getSettings(), 0);
                }
                expect([...d.nodes.values()].filter((n) => n.parentUid === folder.uid && d.nameOf(n) === 'Empty')).toEqual([]);
                expect(stateDb.getItemByPath('Folder/Empty')).toBeNull();
                // The folder's removal here then takes the empty folder with it: it holds nothing, and nothing of it
                // was ever put in the Proton Drive trash
                await engine.reconcileNow();
                expect([...d.nodes.values()].filter((n) => d.nameOf(n) === 'Empty')).toEqual([]);
            });
        }
    });

    describe('an upload held back says whether its folder is in the trash or could not be checked (#166)', () => {
        const setup = async () => {
            const d = makeMockDrive();
            const warnings: string[] = [];
            const logger = { ...d.logger, warn: (m: string) => warnings.push(m) };
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Outer/Folder/a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            await writeFile(path.join(engine.localRoot(), 'Outer/Folder/new.txt'), 'new');
            return { ...d, engine, warnings };
        };

        test('a folder above that could not be looked at is said to be unchecked, not in the trash', async () => {
            const d = await setup();
            const getNode = d.sdk.getNode.bind(d.sdk);
            (d.sdk as any).getNode = async (uid: string) => {
                if (uid === d.uid('Outer')) throw new Error('network down');
                return getNode(uid);
            };
            await (d.engine as any).handleLocalFileChange('Outer/Folder/new.txt');
            const held = d.warnings.filter((w) => w.includes('new.txt'));
            expect(held).toEqual([expect.stringContaining("couldn't be checked")]);
            expect(held[0]).not.toContain('is in the Proton Drive trash');
        });

        test('a folder above in the trash is said to be in the trash', async () => {
            const d = await setup();
            const outer = d.nodes.get(d.uid('Outer'))!;
            d.nodes.set(d.uid('Outer'), { ...outer, trashTime: new Date() });
            await (d.engine as any).handleLocalFileChange('Outer/Folder/new.txt');
            expect(d.warnings.filter((w) => w.includes('new.txt'))).toEqual([expect.stringContaining('is in the Proton Drive trash')]);
        });
    });

    describe('a new local folder never takes a cloud file holding its name (#165)', () => {
        test('nothing is recorded for it, and deleting it here never trashes the cloud file', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('X', 'a file in the cloud'); // online-only here
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            await mkdir(local('X'));
            await (engine as any).handleLocalFileChange('X').catch(() => {});
            expect(stateDb.getItemByPath('X')).toBeNull();
            await rm(local('X'), { recursive: true });
            await (engine as any).handleLocalFileChange('X').catch(() => {});
            expect(d.calls.trashed).toEqual([]);
            expect(d.nodes.get(d.uid('X'))?.trashTime).toBeFalsy();
        });
    });

    describe('a new local file in a folder deleted for good in the cloud never brings the folder back (#161)', () => {
        test('it stays on this computer, unrecorded, and the folder removal keeps it', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Folder/a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            // Another device deletes the folder for good; before this computer removes it, the user saves a file in it
            d.nodes.delete(d.uid('Folder/a.txt'));
            d.nodes.delete(d.uid('Folder'));
            await writeFile(local('Folder/new.txt'), 'new');
            await (engine as any).handleLocalFileChange('Folder/new.txt').catch(() => {});
            expect([...d.nodes.values()].filter((n) => d.nameOf(n) === 'Folder' || d.nameOf(n) === 'new.txt')).toEqual([]);
            expect(stateDb.getItemByPath('Folder/new.txt')).toBeNull();
            await engine.reconcileNow();
            expect(await readFile(local('Folder/new.txt'), 'utf8')).toBe('new');
        });

        const synced = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Folder/a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            return { ...d, engine, local: (rel: string) => path.join(engine.localRoot(), rel) };
        };

        test('nor does a file in a new subfolder of it', async () => {
            const d = await synced();
            d.nodes.delete(d.uid('Folder/a.txt'));
            d.nodes.delete(d.uid('Folder'));
            await mkdir(d.local('Folder/Sub'));
            await writeFile(d.local('Folder/Sub/new.txt'), 'new');
            await (d.engine as any).handleLocalFileChange('Folder/Sub').catch(() => {});
            await expect((d.engine as any).handleLocalFileChange('Folder/Sub/new.txt')).rejects.toThrow(/gone from Proton Drive/);
            expect([...d.nodes.values()].filter((n) => ['Folder', 'Sub', 'new.txt'].includes(d.nameOf(n)))).toEqual([]);
        });

        test('a folder of that name made again in the cloud since takes the file, so nothing is held up for good', async () => {
            const d = await synced();
            d.nodes.delete(d.uid('Folder/a.txt'));
            d.nodes.delete(d.uid('Folder'));
            // Another folder, made since where the old one was: a node of its own
            const again = makeMockNode({ uid: 'vol~Folder-again', parentUid: d.root.uid, nameStr: 'Folder', type: NodeType.Folder });
            d.nodes.set(again.uid, again);
            await writeFile(d.local('Folder/new.txt'), 'new');
            await (d.engine as any).handleLocalFileChange('Folder/new.txt');
            const uploaded = [...d.nodes.values()].filter((n) => d.nameOf(n) === 'new.txt');
            expect(uploaded.map((n) => n.parentUid)).toEqual([again.uid]);
            expect([...d.nodes.values()].filter((n) => d.nameOf(n) === 'Folder').length).toBe(1);
        });
    });

    describe('new files download several at once in a folder, everything else one at a time', () => {
        // `concurrency` null: the engine's own limit
        const syncing = async (
            files: Record<string, string>,
            concurrency: number | null = 3,
            more: { largeDownload?: { bytes: number; concurrency: number } } = {},
        ) => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
                ...(concurrency === null ? {} : { newDownloadConcurrency: concurrency }),
                ...more,
            });
            for (const [rel, content] of Object.entries(files)) d.add(rel, content);
            engine.availability.setPin(d.root.uid, 'pinned', false); // as a fresh install's first sync
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            // Every download takes a turn of the event loop, and the most at once is counted
            const download = (d.sdk as any).getFileRevisionDownloader.bind(d.sdk);
            const seen = { inFlight: 0, most: 0, bigInFlight: 0, mostBig: 0 };
            (d.sdk as any).getFileRevisionDownloader = async (...args: unknown[]) => {
                const big = String(args[0]).includes('/big');
                seen.inFlight += 1;
                seen.most = Math.max(seen.most, seen.inFlight);
                if (big) {
                    seen.bigInFlight += 1;
                    seen.mostBig = Math.max(seen.mostBig, seen.bigInFlight);
                }
                try {
                    await Bun.sleep(5);
                    return await download(...args);
                } finally {
                    seen.inFlight -= 1;
                    if (big) seen.bigInFlight -= 1;
                }
            };
            // Every download from now on waits for `release`; `started` has the paths of those asked for, in order
            const gated = () => {
                let release!: () => void;
                const gate = new Promise<void>((resolve) => (release = resolve));
                const started: string[] = [];
                const counting = (d.sdk as any).getFileRevisionDownloader;
                (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                    started.push(revision.replace(/^vol~/, '').replace(/~rev\d+$/, ''));
                    await gate;
                    return counting(revision, ...rest);
                };
                return { started, release };
            };
            return { ...d, engine, local, seen, download, gated };
        };
        const game = Object.fromEntries(Array.from({ length: 10 }, (_, i) => [`Game/f${i}.dat`, `content ${i}`]));

        test('a folder of new files: at most the limit at once, and every one of them here, recorded', async () => {
            const d = await syncing(game);
            await d.engine.reconcileNow();
            expect(d.seen.most).toBe(3);
            for (const [rel, content] of Object.entries(game)) {
                expect(await readFile(d.local(rel), 'utf8')).toBe(content);
                expect(stateDb.getItemByPath(rel)).toBeTruthy();
            }
        });

        test('one at a time with a limit of 1', async () => {
            const d = await syncing(game, 1);
            await d.engine.reconcileNow();
            expect(d.seen.most).toBe(1);
            expect(d.calls.downloads.length).toBe(10);
        });

        test('a new file that fails stops none of the others, and leaves neither a file nor a record', async () => {
            const d = await syncing(game);
            const counting = (d.sdk as any).getFileRevisionDownloader;
            (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                if (revision.startsWith(d.uid('Game/f4.dat'))) throw new Error('network down');
                return counting(revision, ...rest);
            };
            await d.engine.reconcileNow();
            expect(await stat(d.local('Game/f4.dat')).catch(() => null)).toBeNull();
            expect(stateDb.getItemByPath('Game/f4.dat')).toBeFalsy();
            for (const i of [0, 1, 2, 3, 5, 6, 7, 8, 9]) {
                expect(await readFile(d.local(`Game/f${i}.dat`), 'utf8')).toBe(`content ${i}`);
            }
        });

        test('nothing is still downloading once the pass is over, paused in the middle or not', async () => {
            const d = await syncing(game);
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const counting = (d.sdk as any).getFileRevisionDownloader;
            (d.sdk as any).getFileRevisionDownloader = async (...args: unknown[]) => {
                await gate;
                return counting(...args);
            };
            const pass = d.engine.reconcileNow();
            await Bun.sleep(20);
            stateDb.updateSettings({ paused: true, pausedUntil: null });
            release();
            await pass;
            expect(d.seen.inFlight).toBe(0);
            stateDb.updateSettings({ paused: false, pausedUntil: null });
        });

        // The files of the folder that are here, and those recorded: every one placed has its record, and none is
        // recorded without its file
        const landed = async (d: { local: (rel: string) => string }) => {
            const here: string[] = [];
            for (const rel of Object.keys(game)) {
                if (await stat(d.local(rel)).catch(() => null)) here.push(rel);
            }
            const recorded = Object.keys(game).filter((rel) => stateDb.getItemByPath(rel));
            expect(recorded).toEqual(here);
            return here;
        };

        test('a temporary error of one (a rate limit) ends the pass once those going are done: none starts or lands after it', async () => {
            const d = await syncing(game);
            const counting = (d.sdk as any).getFileRevisionDownloader;
            let asked = 0;
            let afterPass = 0;
            let passOver = false;
            (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                asked += 1;
                if (passOver) afterPass += 1;
                if (revision.startsWith(d.uid('Game/f1.dat'))) throw new RateLimitedError('Too many requests');
                await Bun.sleep(20); // still going when f1 fails
                return counting(revision, ...rest);
            };
            await d.engine.reconcileNow().catch(() => {});
            passOver = true;
            expect(d.seen.inFlight).toBe(0);
            expect(asked).toBe(3); // f0, f1 and f2, at once: none started after the rate limit
            const atEnd = await landed(d);
            expect(atEnd).toEqual(['Game/f0.dat', 'Game/f2.dat']);
            await Bun.sleep(100);
            expect(afterPass).toBe(0);
            expect(await landed(d)).toEqual(atEnd);
        });

        test('a check of a child that throws while new files download ends the folder with its error, once none is downloading', async () => {
            const d = await syncing(game);
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const counting = (d.sdk as any).getFileRevisionDownloader;
            let asked = 0;
            let going = 0;
            (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                asked += 1;
                going += 1;
                try {
                    // f0 and f1 make room for f3 and f4: f2, f3 and f4 are still going when the check of f5 throws
                    if (![d.uid('Game/f0.dat'), d.uid('Game/f1.dat')].some((uid) => revision.startsWith(uid))) await gate;
                    // A rate limit while the pass waits for them: it doesn't take the place of the check's error
                    if (revision.startsWith(d.uid('Game/f3.dat'))) throw new RateLimitedError('Too many requests');
                    return await counting(revision, ...rest);
                } finally {
                    going -= 1;
                }
            };
            const hiddenBy = d.engine.availability.hiddenBy.bind(d.engine.availability);
            (d.engine.availability as any).hiddenBy = (relPath: string) => {
                if (relPath === 'Game/f5.dat') {
                    setTimeout(release, 100); // well after the pass would be over without waiting for them
                    throw new Error('disk I/O error'); // the database failing under the pass
                }
                return hiddenBy(relPath);
            };
            const failures: string[] = [];
            const itemFailed = (d.engine as any).itemFailed.bind(d.engine);
            (d.engine as any).itemFailed = (relPath: string, error: unknown, failed: unknown[]) => {
                failures.push(`${relPath}: ${error instanceof Error ? error.message : String(error)}`);
                return itemFailed(relPath, error, failed);
            };
            await d.engine.reconcileNow().catch(() => {});
            // The folder ends in the check's error, not the rate limit's
            expect(failures).toContain('Game: disk I/O error');
            expect(going).toBe(0);
            const atEnd = await landed(d);
            expect(atEnd).toEqual(['Game/f0.dat', 'Game/f1.dat', 'Game/f2.dat', 'Game/f4.dat']);
            const askedAtEnd = asked;
            await Bun.sleep(150);
            expect(asked).toBe(askedAtEnd);
            expect(await landed(d)).toEqual(atEnd);
        });

        // Every download waits for `release`; `asked` counts those asked for
        const gatedCount = (d: Awaited<ReturnType<typeof syncing>>) => {
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const counting = (d.sdk as any).getFileRevisionDownloader;
            const seen = { asked: 0, release: () => release() };
            (d.sdk as any).getFileRevisionDownloader = async (...args: unknown[]) => {
                seen.asked += 1;
                await gate;
                return counting(...args);
            };
            return seen;
        };

        test('paused while its new files download: those going finish, none waiting starts, none runs after the pass', async () => {
            const d = await syncing(game);
            const g = gatedCount(d);
            const pass = d.engine.reconcileNow();
            while (g.asked < 3) await Bun.sleep(1); // the limit's worth going, the rest waiting for their turn
            stateDb.updateSettings({ paused: true, pausedUntil: null });
            g.release();
            await pass;
            expect(g.asked).toBe(3); // none started once paused
            expect(d.seen.inFlight).toBe(0);
            const atEnd = await landed(d);
            expect(atEnd.length).toBe(3);
            await Bun.sleep(50);
            expect(g.asked).toBe(3);
            expect(await landed(d)).toEqual(atEnd);
            stateDb.updateSettings({ paused: false, pausedUntil: null });
        });

        test('large ones waiting for a turn of their own: none starts once paused either', async () => {
            const files = Object.fromEntries(Array.from({ length: 6 }, (_, i) => [`Game/big${i}.bin`, 'x'.repeat(100)]));
            const d = await syncing(files, 6, { largeDownload: { bytes: 50, concurrency: 2 } });
            const g = gatedCount(d);
            const pass = d.engine.reconcileNow();
            while (g.asked < 2) await Bun.sleep(1);
            stateDb.updateSettings({ paused: true, pausedUntil: null });
            g.release();
            await pass;
            await Bun.sleep(50);
            expect(g.asked).toBe(2);
            stateDb.updateSettings({ paused: false, pausedUntil: null });
        });

        test('a hold for a move while its new files download is there once those going are done, and none waiting starts', async () => {
            const d = await syncing(game);
            const g = gatedCount(d);
            const pass = d.engine.reconcileNow();
            while (g.asked < 3) await Bun.sleep(1);
            const hold = d.engine.holdForMove({ timeoutMs: 2000 });
            g.release();
            await hold;
            const held = { inFlight: d.seen.inFlight, landed: await landed(d) };
            await pass;
            await Bun.sleep(50);
            expect(held.inFlight).toBe(0);
            expect(g.asked).toBe(3); // those going finished; none started once held
            expect(held.landed.length).toBe(3);
            expect(await landed(d)).toEqual(held.landed);
            d.engine.releaseHold();
        });

        test('15 at once by default', async () => {
            const many = Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`Game/f${String(i).padStart(2, '0')}.dat`, `content ${i}`]));
            const d = await syncing(many, null);
            await d.engine.reconcileNow();
            expect(d.seen.most).toBe(15);
            expect(d.calls.downloads.length).toBe(40);
        });

        test('large files: only a few of them at once, the small ones going alongside', async () => {
            const files: Record<string, string> = Object.fromEntries([
                ...Array.from({ length: 8 }, (_, i) => [`Game/big${i}.bin`, 'x'.repeat(100)]),
                ...Array.from({ length: 8 }, (_, i) => [`Game/small${i}.txt`, `s${i}`]),
            ]);
            const d = await syncing(files, 6, { largeDownload: { bytes: 50, concurrency: 2 } });
            await d.engine.reconcileNow();
            expect(d.seen.mostBig).toBe(2);
            expect(d.seen.most).toBe(6);
            for (const [rel, content] of Object.entries(files)) {
                expect(await readFile(d.local(rel), 'utf8')).toBe(content);
            }
        });

        test('a new folder among new files holds none of them up', async () => {
            const files = { 'Game/a.dat': 'a', 'Game/b.dat': 'b', 'Game/m/inner.dat': 'i', 'Game/x.dat': 'x', 'Game/y.dat': 'y' };
            const d = await syncing(files, 10);
            const { started, release } = d.gated();
            const pass = d.engine.reconcileNow();
            await Bun.sleep(30);
            expect(started.sort()).toEqual(['Game/a.dat', 'Game/b.dat', 'Game/x.dat', 'Game/y.dat']);
            release();
            await pass;
            for (const [rel, content] of Object.entries(files)) {
                expect(await readFile(d.local(rel), 'utf8')).toBe(content);
                expect(stateDb.getItemByPath(rel)).toBeTruthy();
            }
        });

        describe('a pin of a folder with nothing of it here yet', () => {
            // A game of 12 folders, each with a file of its own name
            const game = Object.fromEntries(Array.from({ length: 12 }, (_, i) => {
                const n = String(i).padStart(2, '0');
                return [`Game/D${n}/f${n}.dat`, `content ${n}`];
            }));
            const pinning = async () => {
                const d = await syncing(game, null);
                d.engine.availability.setPin(d.root.uid, null, false);
                await d.engine.reconcileNow(); // Game is online-only
                return d;
            };

            test('its files download while the walk goes on into the next folders', async () => {
                const d = await pinning();
                const { started, release } = d.gated();
                const pin = d.engine.setAvailability('Game', 'pin');
                await Bun.sleep(50);
                expect(started.length).toBe(12);
                release();
                await pin;
                expect(d.seen.inFlight).toBe(0);
                for (const [rel, content] of Object.entries(game)) {
                    expect(await readFile(d.local(rel), 'utf8')).toBe(content);
                    expect(stateDb.getItemByPath(rel)?.syncStatus).toBe('synced');
                }
            });

            test('one with something of it here already goes folder by folder, as a sync pass does', async () => {
                const d = await pinning();
                await d.engine.setAvailability('Game/D00', 'pin');
                const { started, release } = d.gated();
                const pin = d.engine.setAvailability('Game', 'pin');
                await Bun.sleep(50);
                expect(started).toEqual(['Game/D01/f01.dat']);
                release();
                await pin;
                for (const [rel, content] of Object.entries(game)) {
                    expect(await readFile(d.local(rel), 'utf8')).toBe(content);
                }
            });

            test('a file moved on the web into a folder the walk gets to while it downloads: here once, where it is now', async () => {
                const d = await pinning();
                let release!: () => void;
                const gate = new Promise<void>((resolve) => (release = resolve));
                const counting = (d.sdk as any).getFileRevisionDownloader;
                (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                    if (revision.startsWith(d.uid('Game/D00/f00.dat'))) {
                        const node = d.nodes.get(d.uid('Game/D00/f00.dat'))!;
                        d.nodes.set(node.uid, { ...node, parentUid: d.uid('Game/D05') });
                        await gate;
                    }
                    return counting(revision, ...rest);
                };
                const pin = d.engine.setAvailability('Game', 'pin');
                await Bun.sleep(50);
                release();
                await pin;
                await d.engine.reconcileNow();
                expect(await readFile(d.local('Game/D05/f00.dat'), 'utf8')).toBe('content 00');
                expect(await stat(d.local('Game/D00/f00.dat')).catch(() => null)).toBeNull();
                expect(stateDb.getItemByNodeUid(d.uid('Game/D00/f00.dat'))?.localRelPath).toBe('Game/D05/f00.dat');
                expect(stateDb.getItemByPath('Game/D00/f00.dat')).toBeFalsy();
                expect(d.calls.downloads.filter((p) => p.endsWith('f00.dat')).length).toBe(1);
            });

            test('a folder moved on the web into one the walk gets to while its file downloads: nothing trashed, here once, where it is now', async () => {
                const d = await pinning();
                let release!: () => void;
                const gate = new Promise<void>((resolve) => (release = resolve));
                const counting = (d.sdk as any).getFileRevisionDownloader;
                (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                    if (revision.startsWith(d.uid('Game/D03/f03.dat'))) {
                        const folder = d.nodes.get(d.uid('Game/D03'))!;
                        d.nodes.set(folder.uid, { ...folder, parentUid: d.uid('Game/D07') });
                        await gate;
                    }
                    return counting(revision, ...rest);
                };
                const pin = d.engine.setAvailability('Game', 'pin');
                await Bun.sleep(50);
                release();
                await pin;
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                expect(d.calls.trashed).toEqual([]);
                expect(await readFile(d.local('Game/D07/D03/f03.dat'), 'utf8')).toBe('content 03');
                expect(await stat(d.local('Game/D03')).catch(() => null)).toBeNull();
                expect(stateDb.getItemByPath('Game/D03/f03.dat')).toBeFalsy();
                expect(stateDb.getItemByPath('Game/D07/D03/f03.dat')?.syncStatus).toBe('synced');
                expect(stateDb.getItemByNodeUid(d.uid('Game/D03/f03.dat'))?.localRelPath).toBe('Game/D07/D03/f03.dat');
                const strays = (await readdir(d.local('Game/D07/D03'))).filter((name) => name.startsWith('.proton-drive-tmp-'));
                expect(strays).toEqual([]);
            });

            test('offline in the middle: the pin ends with nothing still downloading, and the next sync finishes it', async () => {
                const d = await pinning();
                d.failNext('getFileRevisionDownloader');
                await d.engine.setAvailability('Game', 'pin');
                expect(d.seen.inFlight).toBe(0);
                await d.engine.reconcileNow();
                for (const [rel, content] of Object.entries(game)) {
                    expect(await readFile(d.local(rel), 'utf8')).toBe(content);
                    expect(stateDb.getItemByPath(rel)?.syncStatus).toBe('synced');
                }
            });

            test('paused in the middle: nothing is still downloading once the pin is over', async () => {
                const d = await pinning();
                const { release } = d.gated();
                const pin = d.engine.setAvailability('Game', 'pin');
                await Bun.sleep(30);
                stateDb.updateSettings({ paused: true, pausedUntil: null });
                release();
                await pin;
                expect(d.seen.inFlight).toBe(0);
                stateDb.updateSettings({ paused: false, pausedUntil: null });
                await d.engine.reconcileNow();
                for (const rel of Object.keys(game)) {
                    expect(stateDb.getItemByPath(rel)?.syncStatus).toBe('synced');
                }
            });
        });

    });

    describe('subfolder listings are fetched ahead, and acted on in the pass\'s own order', () => {
        // A show of 12 episodes, each its own folder with one small file, as Jellyfin's art is
        const show = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`Show/E${String(i).padStart(2, '0')}/art.jpg`, `art ${i}`]));
        const engineFor = (d: ReturnType<typeof makeMockDrive>, ahead?: number, now?: () => { wall: number; monotonic: number }) =>
            new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
                ...(ahead === undefined && now === undefined ? {} : { listingsAhead: { count: ahead, now } }),
            });
        // Each listing takes a turn of the event loop (or `delayMs`); the most at once is counted, and each folder asked for
        const countListings = (d: ReturnType<typeof makeMockDrive>, delayMs = 5) => {
            const list = (d.sdk as any).iterateFolderChildren.bind(d.sdk);
            const seen = { asked: 0, done: 0, inFlight: 0, most: 0, listed: [] as string[] };
            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                seen.asked += 1;
                seen.inFlight += 1;
                seen.most = Math.max(seen.most, seen.inFlight);
                seen.listed.push(typeof parent === 'string' ? parent : parent.uid);
                try {
                    await Bun.sleep(delayMs);
                    yield* list(parent);
                } finally {
                    seen.inFlight -= 1;
                    seen.done += 1;
                }
            };
            return seen;
        };
        const syncing = async (ahead?: number) => {
            const d = makeMockDrive();
            const engine = engineFor(d, ahead);
            for (const [rel, content] of Object.entries(show)) d.add(rel, content);
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow(); // The first pass: every folder here, and synced
            const seen = countListings(d);
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            return { ...d, engine, local, seen };
        };

        test('a pass over many small folders lists several at once, and keeps everything synced', async () => {
            const d = await syncing(4);
            d.add('Show/E05/new.jpg', 'new art');
            await d.engine.reconcileNow();
            expect(d.seen.most).toBeGreaterThan(1);
            expect(d.seen.most).toBeLessThanOrEqual(5); // 4 ahead, and the one the pass itself waits on
            expect(await readFile(d.local('Show/E05/new.jpg'), 'utf8')).toBe('new art');
            for (const [rel, content] of Object.entries(show)) expect(await readFile(d.local(rel), 'utf8')).toBe(content);
        });

        test('without fetching ahead, one listing at a time', async () => {
            const d = await syncing(0);
            await d.engine.reconcileNow();
            expect(d.seen.most).toBe(1);
        });

        test('with nothing changed in Proton Drive meanwhile, each folder is listed once a pass, fetched ahead or not', async () => {
            const d = await syncing(4);
            await d.engine.reconcileNow();
            expect(new Set(d.seen.listed).size).toBe(d.seen.listed.length);
            expect(d.seen.listed.length).toBe(14); // the root, Show and its 12 episodes
        });

        test('a folder whose listing fails ahead is listed again in its turn; failing then too, it is that folder failing', async () => {
            const d = await syncing(4);
            d.add('Show/E07/new.jpg', 'new art');
            d.add('Show/E09/new.jpg', 'other art');
            d.failListing.add(d.uid('Show/E07'));
            await d.engine.reconcileNow();
            expect(d.seen.listed.filter((uid) => uid === d.uid('Show/E07')).length).toBe(2);
            expect(await readFile(d.local('Show/E07/art.jpg'), 'utf8')).toBe('art 7'); // never taken for deleted
            expect(await stat(d.local('Show/E07/new.jpg')).catch(() => null)).toBeNull();
            expect(await readFile(d.local('Show/E09/new.jpg'), 'utf8')).toBe('other art');
        });

        test('a rate limit on a listing fetched ahead is not the pass\'s: the folder is listed again in its turn', async () => {
            const d = await syncing(4);
            d.add('Show/E07/new.jpg', 'new art');
            const list = (d.sdk as any).iterateFolderChildren;
            let limited = 0;
            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                if ((typeof parent === 'string' ? parent : parent.uid) === d.uid('Show/E07') && limited === 0) {
                    limited += 1;
                    throw new RateLimitedError('Too many requests'); // over by the time the pass gets there
                }
                yield* list(parent);
            };
            await d.engine.reconcileNow();
            expect(limited).toBe(1);
            expect(d.engine.getStatus().state).toBe('idle');
            expect(await readFile(d.local('Show/E07/new.jpg'), 'utf8')).toBe('new art');
        });

        test('while a change of the engine\'s to Proton Drive is under way, nothing is fetched ahead: it could land unseen', async () => {
            const d = await syncing(4);
            let release!: () => void;
            const underWay = d.engine.changingProtonDrive(() => new Promise<void>((resolve) => (release = resolve)));
            await d.engine.reconcileNow();
            expect(d.seen.most).toBe(1);
            expect(d.seen.listed.length).toBe(14); // each folder once, by the pass itself
            release();
            await underWay;
            d.seen.most = 0;
            await d.engine.reconcileNow();
            expect(d.seen.most).toBeGreaterThan(1); // once it is over, they are again
        });

        test('a folder ignored is not even listed ahead', async () => {
            const d = await syncing(4);
            stateDb.updateSettings({ ignorePatterns: ['Show/E03', 'Show/E03/**'] });
            await d.engine.reconcileNow();
            expect(d.seen.listed).not.toContain(d.uid('Show/E03'));
            stateDb.updateSettings({ ignorePatterns: [] });
        });

        test('only the next few subfolders are fetched ahead, never all of them', async () => {
            const d = makeMockDrive();
            const engine = engineFor(d, 4);
            for (let i = 0; i < 200; i++) d.add(`P/S${String(i).padStart(3, '0')}/f.txt`, `${i}`);
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            d.add('P/S000/new.txt', 'new');
            const seen = countListings(d, 1);
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const download = (d.sdk as any).getFileRevisionDownloader;
            (d.sdk as any).getFileRevisionDownloader = async (...args: unknown[]) => {
                entered();
                await gate; // the pass held in P/S000
                return download(...args);
            };
            const pass = engine.reconcileNow();
            await inside;
            // Every listing asked for so far has come in: the pass's own and those fetched ahead, all asked for together
            while (seen.done < 7 || seen.inFlight > 0) await Bun.sleep(1);
            const whileInFirst = { asked: seen.asked, done: seen.done };
            release();
            await pass;
            // The root, P and P/S000, which the pass lists itself, and the 4 after P/S000: not P's 200
            expect(whileInFirst).toEqual({ asked: 7, done: 7 });
            expect(seen.most).toBeLessThanOrEqual(5);
            expect(seen.asked).toBe(202); // each listed once in the end
            expect(await readFile(path.join(engine.localRoot(), 'P/S000/new.txt'), 'utf8')).toBe('new');
        });

        test('paused: no listing is fetched ahead from then on, and none is still on its way once the pass is over', async () => {
            const d = makeMockDrive();
            const engine = engineFor(d, 4);
            for (let i = 0; i < 60; i++) d.add(`F${String(i).padStart(2, '0')}/f.txt`, `${i}`);
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const seen = countListings(d, 10);
            const pass = engine.reconcileNow();
            while (seen.asked < 2) await Bun.sleep(1); // the root's listing, and the 4 after F00 or F00's own
            stateDb.updateSettings({ paused: true, pausedUntil: null });
            const askedWhenPaused = seen.asked;
            await pass;
            const atEnd = { asked: seen.asked, done: seen.done, inFlight: seen.inFlight };
            await Bun.sleep(100);
            expect(askedWhenPaused).toBeLessThanOrEqual(6); // the root, F00 and the 4 after it
            // At most the listing of F00, which the pass was going into already (as without fetching ahead): none of F05 on
            expect(seen.listed.slice(askedWhenPaused).filter((uid) => uid !== d.uid('F00'))).toEqual([]);
            expect(atEnd).toEqual({ asked: atEnd.asked, done: atEnd.asked, inFlight: 0 });
            expect({ asked: seen.asked, done: seen.done }).toEqual({ asked: atEnd.asked, done: atEnd.done }); // none after it
            stateDb.updateSettings({ paused: false, pausedUntil: null });
        });

        test('a pin\'s own sync, which drive changes can reach Proton Drive alongside, lists each folder in its turn', async () => {
            const d = makeMockDrive();
            const engine = engineFor(d, 4);
            for (const [rel, content] of Object.entries(show)) d.add(rel, content);
            engine.availability.setPin(d.root.uid, null, false);
            await engine.reconcileNow(); // Show is online-only
            const seen = countListings(d);
            await engine.setAvailability('Show', 'pin');
            expect(seen.listed.length).toBeGreaterThanOrEqual(13); // Show and its 12 episodes
            expect(seen.most).toBe(1);
            for (const [rel, content] of Object.entries(show)) {
                expect(await readFile(path.join(engine.localRoot(), rel), 'utf8')).toBe(content);
            }
        });

        // Proton Drive changed (on the web, say) while the pass is busy in A, after it fetched the listings of the folders
        // after A: `event`, its event comes in then; `later`, none has come in yet, but the pass gets to them 6 s later;
        // `slept`, the same, but the computer slept for an hour meanwhile, which the monotonic clock doesn't count.
        // Run without fetching ahead (as before #561) and with: it ends the same way. `afterPass` is how each of `watch`
        // was the moment the pass was over, before the pass the event asks for: here, recorded, in the remote index.
        const changedWhileInA = async (
            ahead: number,
            how: 'event' | 'later' | 'slept',
            files: string[],
            watch: string[],
            change: (d: ReturnType<typeof makeMockDrive>) => DriveEvent,
            before?: (d: ReturnType<typeof makeMockDrive>, local: (rel: string) => string) => Promise<void>,
        ) => {
            const d = makeMockDrive();
            const clocks = { wall: 1_700_000_000_000, monotonic: 1_000_000 };
            const engine = engineFor(d, ahead, () => ({ ...clocks }));
            for (const rel of files) d.add(rel, path.posix.basename(rel));
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            await before?.(d, local);
            d.add('A/new.txt', 'new');
            const seen = countListings(d, 0);
            let listedBeforeChange: string[] = [];
            let handled: Promise<void> = Promise.resolve();
            const download = (d.sdk as any).getFileRevisionDownloader;
            (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                if (revision.startsWith(d.uid('A/new.txt'))) {
                    listedBeforeChange = [...seen.listed];
                    const happened = change(d);
                    if (how === 'event') {
                        handled = (engine as any).handleRemoteDriveEvent(happened);
                        await handled;
                    } else if (how === 'later') {
                        clocks.wall += 6000;
                        clocks.monotonic += 6000;
                    } else {
                        clocks.wall += 3_600_000;
                    }
                }
                return download(revision, ...rest);
            };
            await engine.reconcileNow();
            const here = (rel: string) => {
                try {
                    lstatSync(local(rel));
                    return true;
                } catch {
                    return false;
                }
            };
            const afterPass = Object.fromEntries(
                watch.map((rel) => [rel, { here: here(rel), recorded: !!stateDb.getItemByPath(rel), indexed: !!engine.remoteIndex.getByPath(rel) }]),
            );
            await handled;
            while ((engine as any).reconcileRunning) await Bun.sleep(1); // a pass the event asked for
            const at = async (rel: string) => (await stat(local(rel)).catch(() => null)) !== null;
            return { d, engine, local, at, listedBeforeChange, afterPass };
        };
        const is = (here: boolean) => ({ here, recorded: here, indexed: here });
        const updated = (nodeUid: string, parentNodeUid: string, isTrashed = false) =>
            ({ type: DriveEventType.NodeUpdated, nodeUid, parentNodeUid, isTrashed, isShared: false, treeEventScopeId: 'scope-main', eventId: `evt-${nodeUid}` }) as DriveEvent;
        const moved = (d: ReturnType<typeof makeMockDrive>, rel: string, to: string) => {
            const node = d.nodes.get(d.uid(rel))!;
            d.nodes.set(node.uid, { ...node, parentUid: d.uid(to) });
            return updated(node.uid, d.uid(to));
        };
        const trashed = (d: ReturnType<typeof makeMockDrive>, rel: string) => {
            const node = d.nodes.get(d.uid(rel))!;
            d.nodes.set(node.uid, { ...node, trashTime: new Date() });
            return updated(node.uid, node.parentUid!, true);
        };

        const told = { event: 'its event in', later: 'no event yet, 6 s later', slept: 'no event yet, after an hour asleep' };
        for (const ahead of [0, 4]) {
            for (const event of ['event', 'later', 'slept'] as const) {
                const how = `${ahead ? 'fetched ahead' : 'listed in its turn'}, ${told[event]}`;

                test(`deleted here while off, moved on the web during the pass: not trashed, downloaded where it is now (${how})`, async () => {
                    const r = await changedWhileInA(ahead, event, ['A/a.txt', 'W/w.txt', 'Z/x.txt', 'Z/keep.txt'], ['W/x.txt', 'Z/x.txt'], (d) => moved(d, 'Z/x.txt', 'W'), async (_d, local) => {
                        await rm(local('Z/x.txt'));
                    });
                    if (ahead) expect(r.listedBeforeChange).toContain(r.d.uid('Z')); // an old listing still shows x
                    expect(r.afterPass).toEqual({ 'W/x.txt': is(true), 'Z/x.txt': is(false) });
                    expect(r.d.calls.trashed).toEqual([]);
                    expect(r.d.nodes.get(r.d.uid('Z/x.txt'))?.trashTime).toBeFalsy();
                    expect(await readFile(r.local('W/x.txt'), 'utf8')).toBe('x.txt');
                    expect(await r.at('Z/x.txt')).toBe(false);
                    expect(await readFile(r.local('Z/keep.txt'), 'utf8')).toBe('keep.txt');
                });

                test(`moved on the web into a folder the pass reaches first: followed there, never moved back (${how})`, async () => {
                    const r = await changedWhileInA(ahead, event, ['A/a.txt', 'B/Sub/s.txt', 'Z/x.txt'], ['B/Sub/x.txt', 'Z/x.txt'], (d) => moved(d, 'Z/x.txt', 'B/Sub'));
                    if (ahead) expect(r.listedBeforeChange).toContain(r.d.uid('Z'));
                    expect(r.afterPass).toEqual({ 'B/Sub/x.txt': is(true), 'Z/x.txt': is(false) });
                    expect(await readFile(r.local('B/Sub/x.txt'), 'utf8')).toBe('x.txt');
                    expect(await r.at('Z/x.txt')).toBe(false);
                    expect(stateDb.getItemByPath('B/Sub/x.txt')?.nodeUid).toBe(r.d.uid('Z/x.txt'));
                    expect(stateDb.getItemByPath('Z/x.txt')).toBeFalsy();
                    expect(r.engine.remoteIndex.getByUid(r.d.uid('Z/x.txt'))?.relPath).toBe('B/Sub/x.txt');
                    expect(r.d.nodes.get(r.d.uid('Z/x.txt'))?.parentUid).toBe(r.d.uid('B/Sub'));
                });

                test(`trashed on the web during the pass: not downloaded again, nor recorded (${how})`, async () => {
                    const r = await changedWhileInA(ahead, event, ['A/a.txt', 'Z/x.txt', 'Z/keep.txt'], ['Z/x.txt'], (d) => trashed(d, 'Z/x.txt'));
                    if (ahead) expect(r.listedBeforeChange).toContain(r.d.uid('Z'));
                    expect(r.afterPass).toEqual({ 'Z/x.txt': is(false) });
                    expect(await r.at('Z/x.txt')).toBe(false);
                    expect(stateDb.getItemByPath('Z/x.txt')).toBeFalsy();
                    expect(r.engine.remoteIndex.getByPath('Z/x.txt')).toBeNull();
                    expect(await readFile(r.local('Z/keep.txt'), 'utf8')).toBe('keep.txt');
                });

                test(`a folder trashed on the web during the pass is not made again here (${how})`, async () => {
                    const r = await changedWhileInA(ahead, event, ['A/a.txt', 'Z/Y/y.txt', 'Z/keep.txt'], ['Z/Y', 'Z/Y/y.txt'], (d) => trashed(d, 'Z/Y'));
                    if (ahead) expect(r.listedBeforeChange).toContain(r.d.uid('Z'));
                    expect(r.afterPass).toEqual({ 'Z/Y': is(false), 'Z/Y/y.txt': is(false) });
                    expect(await r.at('Z/Y')).toBe(false);
                    expect(stateDb.getItemByPath('Z/Y')).toBeFalsy();
                    expect(stateDb.getItemByPath('Z/Y/y.txt')).toBeFalsy();
                    expect(r.engine.remoteIndex.getByPath('Z/Y')).toBeNull();
                    expect(await readFile(r.local('Z/keep.txt'), 'utf8')).toBe('keep.txt');
                });
            }
        }

        // Changed here while the pass is busy in A, after it fetched Z's listing ahead, and sent to Proton Drive at once by
        // the watcher, with no event come in (Proton Drive's own come every 30 s at best): `change` makes it here and says
        // what the watcher reports. `afterPass` is how each of `watch` was the moment the pass was over.
        const changedHereWhileInA = async (
            ahead: number,
            change: (local: (rel: string) => string, d: ReturnType<typeof makeMockDrive>, engine: ProtonDriveSyncEngine) => Promise<string[]>,
            watch: string[],
        ) => {
            const d = makeMockDrive();
            const engine = engineFor(d, ahead);
            for (const rel of ['A/a.txt', 'Z/F/f.txt', 'Z/keep.txt']) d.add(rel, path.posix.basename(rel));
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            d.add('A/new.txt', 'new');
            d.calls.downloads.length = 0;
            const seen = countListings(d, 0);
            let listedBeforeChange: string[] = [];
            const download = (d.sdk as any).getFileRevisionDownloader;
            (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                if (revision.startsWith(d.uid('A/new.txt'))) {
                    listedBeforeChange = [...seen.listed];
                    for (const rel of await change(local, d, engine)) await (engine as any).handleLocalFileChange(rel);
                }
                return download(revision, ...rest);
            };
            await engine.reconcileNow();
            const afterPass = Object.fromEntries(
                watch.map((rel) => {
                    let here = true;
                    try {
                        lstatSync(local(rel));
                    } catch {
                        here = false;
                    }
                    return [rel, { here, recorded: !!stateDb.getItemByPath(rel) }];
                }),
            );
            return { d, engine, local, listedBeforeChange, afterPass };
        };
        for (const ahead of [0, 4]) {
            const how = ahead ? 'fetched ahead' : 'listed in its turn';

            test(`a folder deleted here while the pass is in an earlier folder is trashed, and neither made again nor recorded (${how})`, async () => {
                const r = await changedHereWhileInA(
                    ahead,
                    async (local) => {
                        await rm(local('Z/F'), { recursive: true });
                        return ['Z/F'];
                    },
                    ['Z/F', 'Z/F/f.txt'],
                );
                if (ahead) expect(r.listedBeforeChange).toContain(r.d.uid('Z')); // an old listing still shows F
                expect(r.d.calls.trashed.flat()).toContain(r.d.uid('Z/F')); // the user's delete
                expect(r.afterPass).toEqual({ 'Z/F': { here: false, recorded: false }, 'Z/F/f.txt': { here: false, recorded: false } });
                expect(r.d.calls.downloads).not.toContain('Z/F/f.txt');
                expect(await readFile(r.local('Z/keep.txt'), 'utf8')).toBe('keep.txt');
            });

            test(`a folder renamed here while the pass is in an earlier folder is at its new name only, recorded there (${how})`, async () => {
                const r = await changedHereWhileInA(
                    ahead,
                    async (local) => {
                        await rename(local('Z/F'), local('Z/G'));
                        return ['Z/F', 'Z/G'];
                    },
                    ['Z/F', 'Z/F/f.txt', 'Z/G', 'Z/G/f.txt'],
                );
                if (ahead) expect(r.listedBeforeChange).toContain(r.d.uid('Z'));
                expect(r.afterPass).toEqual({
                    'Z/F': { here: false, recorded: false },
                    'Z/F/f.txt': { here: false, recorded: false },
                    'Z/G': { here: true, recorded: true },
                    'Z/G/f.txt': { here: true, recorded: true },
                });
                expect(r.d.calls.downloads).not.toContain('Z/F/f.txt');
                expect(await readFile(r.local('Z/G/f.txt'), 'utf8')).toBe('f.txt');
            });

            test(`a change made in this process outside the engine, told through changingProtonDrive, is as one of its own (${how})`, async () => {
                // As the control socket's mkdir is; here Z/F trashed, straight through the SDK: the pass finds it gone there
                const r = await changedHereWhileInA(
                    ahead,
                    async (_local, d, engine) => {
                        await engine.changingProtonDrive(async () => {
                            for await (const _ of d.sdk.trashNodes([d.uid('Z/F')])) {
                                // trashed
                            }
                        });
                        return [];
                    },
                    ['Z/F', 'Z/F/f.txt'],
                );
                if (ahead) expect(r.listedBeforeChange).toContain(r.d.uid('Z'));
                expect(r.afterPass).toEqual({ 'Z/F': { here: false, recorded: false }, 'Z/F/f.txt': { here: false, recorded: false } });
            });
        }

        // A deeper tree, 2 ahead: the root's P, Q, R and S, each with 3 subfolders of a file. Q's and R's listings, fetched ahead
        // as the pass goes into P, are slow (held until `releaseAfterMs`), so the 2 turns are busy and those P's subfolders
        // fetch ahead wait for one when the pass gets to them, or is paused.
        const deeper = async () => {
            const d = makeMockDrive();
            const engine = engineFor(d, 2);
            for (const top of ['P', 'Q', 'R', 'S']) for (let i = 0; i < 3; i++) d.add(`${top}/x${i}/f.txt`, `${top}${i}`);
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const list = (d.sdk as any).iterateFolderChildren.bind(d.sdk);
            const seen = { asked: 0, done: 0, inFlight: 0, listed: [] as string[], onAsk: (_uid: string) => {} };
            let release!: () => void;
            const released = new Promise<void>((resolve) => (release = resolve));
            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                const uid = typeof parent === 'string' ? parent : parent.uid;
                seen.asked += 1;
                seen.inFlight += 1;
                seen.listed.push(uid);
                seen.onAsk(uid);
                try {
                    if (uid === d.uid('Q') || uid === d.uid('R')) await released;
                    yield* list(parent);
                } finally {
                    seen.inFlight -= 1;
                    seen.done += 1;
                }
            };
            return { d, engine, seen, releaseAfter: (ms: number) => setTimeout(release, ms) };
        };

        test('a listing still waiting for its turn when the pass gets to its folder is never asked for: each folder listed once', async () => {
            const { engine, seen, releaseAfter } = await deeper();
            releaseAfter(50);
            await engine.reconcileNow();
            expect(new Set(seen.listed).size).toBe(seen.listed.length);
            expect(seen.listed.length).toBe(17); // the root, its 4 and their 12
            for (const top of ['P', 'Q', 'R', 'S']) {
                for (let i = 0; i < 3; i++) expect(await readFile(path.join(engine.localRoot(), `${top}/x${i}/f.txt`), 'utf8')).toBe(`${top}${i}`);
            }
        });

        test('paused with listings waiting for their turn: none of them is asked for, and nothing goes out once the pass is over', async () => {
            const { d, engine, seen, releaseAfter } = await deeper();
            let pausedAt = -1;
            seen.onAsk = (uid) => {
                if (uid === d.uid('P/x0')) {
                    stateDb.updateSettings({ paused: true, pausedUntil: null }); // P/x1 and P/x2 wait for a turn
                    pausedAt = seen.asked;
                    releaseAfter(50);
                }
            };
            await engine.reconcileNow();
            const atEnd = { asked: seen.asked, done: seen.done, inFlight: seen.inFlight };
            await Bun.sleep(100);
            expect(pausedAt).toBeGreaterThan(0);
            expect(seen.listed.slice(pausedAt)).toEqual([]); // none asked for once paused
            expect(atEnd).toEqual({ asked: pausedAt, done: pausedAt, inFlight: 0 }); // Q's and R's in before the pass was over
            expect({ asked: seen.asked, done: seen.done }).toEqual({ asked: pausedAt, done: pausedAt });
            stateDb.updateSettings({ paused: false, pausedUntil: null });
        });

        // #592: kills removing `settings.paused` from fetchListingAhead — P/x0 stays held so P's loop has NOT cancelled
        // P/x1 or P/x2 yet when Q and R free their slots while paused
        test('paused while a queued listing gets its slot before the current folder finishes: never asked for (#592)', async () => {
            const d = makeMockDrive();
            const engine = engineFor(d, 2);
            for (const top of ['P', 'Q', 'R']) for (let i = 0; i < 3; i++) d.add(`${top}/x${i}/f.txt`, `${top}${i}`);
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();

            const list = (d.sdk as any).iterateFolderChildren.bind(d.sdk);
            const listed: string[] = [];
            let releaseQR!: () => void;
            const qrGate = new Promise<void>((resolve) => (releaseQR = resolve));
            let releaseX0!: () => void;
            const x0Gate = new Promise<void>((resolve) => (releaseX0 = resolve));
            let x0Entered!: () => void;
            const atX0 = new Promise<void>((resolve) => (x0Entered = resolve));
            let qrDone = 0;
            let bothQrDone!: () => void;
            const qrFinished = new Promise<void>((resolve) => (bothQrDone = resolve));

            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                const uid = typeof parent === 'string' ? parent : parent.uid;
                listed.push(uid);
                if (uid === d.uid('Q') || uid === d.uid('R')) {
                    try {
                        await qrGate;
                        yield* list(parent);
                    } finally {
                        if (++qrDone === 2) bothQrDone();
                    }
                    return;
                }
                if (uid === d.uid('P/x0')) {
                    x0Entered();
                    await x0Gate;
                }
                yield* list(parent);
            };

            const pass = engine.reconcileNow();
            try {
                await atX0;
                // P/x1 and P/x2 are queued in listingAheadSlots with cancelled === false because P/x0 is still held
                stateDb.updateSettings({ paused: true, pausedUntil: null });
                releaseQR();
                await qrFinished;
                // Let the queued slot callbacks for P/x1 and P/x2 run while P/x0 is still held (cancelled still false)
                await Bun.sleep(20);
                releaseX0();
                await pass;
            } finally {
                releaseQR();
                releaseX0();
                await pass.catch(() => {});
                stateDb.updateSettings({ paused: false, pausedUntil: null });
            }

            expect(listed).not.toContain(d.uid('P/x1'));
            expect(listed).not.toContain(d.uid('P/x2'));
        });

        // #592: kills removing `cloudChangesSeen += 1` from ownChanges.began — the own change begins AFTER Z was
        // listed ahead and is STILL in flight (ended() has not run yet) when the pass reaches Z
        test('an own change still running when the pass reaches a folder fetched ahead discards that listing (#592)', async () => {
            const d = makeMockDrive();
            const engine = engineFor(d, 4);
            for (const rel of ['A/a.txt', 'Z/F/f.txt', 'Z/keep.txt']) d.add(rel, path.posix.basename(rel));
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            d.add('A/new.txt', 'new');
            const seen = countListings(d, 0);

            let releaseChange!: () => void;
            const changeHeld = new Promise<void>((resolve) => (releaseChange = resolve));
            let changeStarted!: () => void;
            const atChange = new Promise<void>((resolve) => (changeStarted = resolve));
            let inFlight: Promise<void> = Promise.resolve();
            let listedZBeforeChange = 0;

            const download = (d.sdk as any).getFileRevisionDownloader;
            (d.sdk as any).getFileRevisionDownloader = async (revision: string, ...rest: unknown[]) => {
                if (revision.startsWith(d.uid('A/new.txt'))) {
                    // Wait until Z's prefetched listing has finished before starting the own change
                    while (!seen.listed.includes(d.uid('Z')) || seen.inFlight > 0) await Bun.sleep(1);
                    listedZBeforeChange = seen.listed.filter((u) => u === d.uid('Z')).length;
                    inFlight = engine.changingProtonDrive(async () => {
                        for await (const _ of d.sdk.trashNodes([d.uid('Z/F')])) {
                            // trashed on Proton Drive while the call stays open
                        }
                        changeStarted();
                        await changeHeld;
                    });
                    await atChange;
                }
                return download(revision, ...rest);
            };

            try {
                await engine.reconcileNow();
            } finally {
                releaseChange();
                await inFlight;
            }

            expect(listedZBeforeChange).toBe(1);
            // Z must have been listed a second time when the pass reached it while the own change was still in flight,
            // so Z/F is removed locally and from records rather than kept from the stale listing
            expect(seen.listed.filter((u) => u === d.uid('Z')).length).toBe(2);
            expect(await stat(local('Z/F')).catch(() => null)).toBeNull();
            expect(stateDb.getItemByPath('Z/F')).toBeFalsy();
            expect(await readFile(local('Z/keep.txt'), 'utf8')).toBe('keep.txt');
        });
    });

    describe('the crawl of online-only folders fetches listings ahead in the plain layout only', () => {
        // A library of 12 games, online-only here, each a folder with a subfolder and a file
        const library = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`Lib/G${String(i).padStart(2, '0')}/data/f.dat`, `g${i}`]));
        const crawling = (now?: () => { wall: number; monotonic: number }) => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
                listingsAhead: { count: 4, now },
            });
            for (const [rel, content] of Object.entries(library)) d.add(rel, content);
            d.add('Kept.txt', 'kept');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            engine.availability.setPin(d.uid('Lib'), 'unpinned', true); // online-only: crawled, not downloaded
            // Listings below Lib take a turn of the event loop, and the most at once is counted
            const list = (d.sdk as any).iterateFolderChildren.bind(d.sdk);
            const seen = { inFlight: 0, most: 0 };
            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                const uid = typeof parent === 'string' ? parent : parent.uid;
                const below = uid.startsWith('vol~Lib/');
                if (below) seen.most = Math.max(seen.most, ++seen.inFlight);
                try {
                    await Bun.sleep(5);
                    yield* list(parent);
                } finally {
                    if (below) seen.inFlight -= 1;
                }
            };
            return { ...d, engine, seen };
        };

        test('several listings at once, and the whole library recorded in the index', async () => {
            const d = crawling();
            await d.engine.reconcileNow(); // the first pass crawls what is online-only
            expect(d.seen.most).toBeGreaterThan(1);
            expect(d.seen.most).toBeLessThanOrEqual(5);
            for (const rel of Object.keys(library)) expect(d.engine.remoteIndex.getByPath(rel)?.uid).toBe(d.uid(rel));
            expect(await stat(path.join(d.engine.localRoot(), 'Lib/G00/data/f.dat')).catch(() => null)).toBeNull(); // still online-only
        });

        test('a listing fetched ahead that has grown old by the time the crawl gets to it is not recorded: the folder is listed again', async () => {
            const clocks = { wall: 1_700_000_000_000, monotonic: 1_000_000 };
            const d = crawling(() => ({ ...clocks }));
            const list = (d.sdk as any).iterateFolderChildren;
            const listed: string[] = [];
            let listedBeforeChange: string[] = [];
            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                const uid = typeof parent === 'string' ? parent : parent.uid;
                listed.push(uid);
                yield* list(parent);
                if (uid === d.uid('Lib/G00/data')) {
                    // The crawl is in G00, G01's listing fetched ahead: G01/data trashed on the web, and 6 s gone by
                    listedBeforeChange = [...listed];
                    const node = d.nodes.get(d.uid('Lib/G01/data'))!;
                    d.nodes.set(node.uid, { ...node, trashTime: new Date() });
                    clocks.wall += 6000;
                    clocks.monotonic += 6000;
                }
            };
            await d.engine.reconcileNow();
            expect(listedBeforeChange).toContain(d.uid('Lib/G01')); // an old listing still shows data
            expect(listed.filter((uid) => uid === d.uid('Lib/G01')).length).toBe(2);
            expect(d.engine.remoteIndex.getByPath('Lib/G01')?.uid).toBe(d.uid('Lib/G01'));
            expect(d.engine.remoteIndex.getByPath('Lib/G01/data')).toBeNull();
            expect(d.engine.remoteIndex.getByPath('Lib/G01/data/f.dat')).toBeNull();
            expect(d.engine.remoteIndex.getByPath('Lib/G02/data/f.dat')?.uid).toBe(d.uid('Lib/G02/data/f.dat'));
        });

    });

    describe('after a clean stop, a start catches up without walking everything', () => {
        // A drive synced once, then stopped; `cursor`: whether a latest event id is kept for its events
        const syncedThenStopped = async (opts: { clean?: boolean; cursor?: boolean } = {}) => {
            const d = makeMockDrive();
            (d.eventsManager as any).hasCursor = async () => opts.cursor ?? true;
            const make = () =>
                new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                    moveToDesktopTrash: async () => false,
                    settle: { quietMs: 0 },
                });
            d.add('Docs/a.txt', 'a');
            d.add('Docs/b.txt', 'b');
            const first = make();
            first.availability.setPin(d.root.uid, 'pinned', false);
            await first.start();
            await first.stop();
            const recorded = opts.clean === false ? false : first.recordCleanStop();
            // Listings and uploads from here on are counted
            const list = (d.sdk as any).iterateFolderChildren.bind(d.sdk);
            const listed: string[] = [];
            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                listed.push(typeof parent === 'string' ? parent : parent.uid);
                yield* list(parent);
            };
            d.calls.uploads.length = 0;
            const infos: string[] = [];
            (d.logger as any).info = (message: string) => infos.push(message);
            const engine = make();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            const walkedFor = () => infos.filter((m) => m.startsWith('This start walks everything: '));
            return { ...d, engine, local, listed, recorded, make, walkedFor };
        };
        const settled = async (engine: ProtonDriveSyncEngine) => {
            for (let i = 0; i < 50 && !(engine as any).idleForMove(); i++) await Bun.sleep(5);
        };

        test('nothing changed: no listing at all, and idle', async () => {
            const d = await syncedThenStopped();
            expect(d.recorded).toBe(true);
            await d.engine.start();
            expect(d.listed).toEqual([]);
            expect(d.walkedFor()).toEqual([]);
            expect(d.engine.getStatus().state).toBe('idle');
            expect(stateDb.getMeta('cleanStop')).toBeNull(); // taken: a crash now leaves none
        });

        test('a file edited and one added here while stopped upload, still without a listing', async () => {
            const d = await syncedThenStopped();
            await writeFile(d.local('Docs/a.txt'), 'a, edited while stopped');
            await writeFile(d.local('Docs/c.txt'), 'new while stopped');
            await d.engine.start();
            await settled(d.engine);
            expect(d.listed).toEqual([]);
            expect(d.calls.uploads.sort()).toEqual(['Docs/a.txt', 'Docs/c.txt']);
            expect(d.nodes.get(d.uid('Docs/a.txt'))?.content).toBe('a, edited while stopped');
        });

        test('after a crash (no clean stop recorded), everything is walked', async () => {
            const d = await syncedThenStopped({ clean: false });
            await d.engine.start();
            expect(d.listed.length).toBeGreaterThan(0);
        });

        test('a file gone while stopped is the pass\'s to handle: everything is walked', async () => {
            const d = await syncedThenStopped();
            await rm(d.local('Docs/b.txt'));
            await d.engine.start();
            expect(d.listed.length).toBeGreaterThan(0);
            expect(d.walkedFor()).toEqual(['This start walks everything: Docs/b.txt is gone here']);
        });

        // Apps make folders while the daemon is stopped (at a login, before it runs): made in Proton Drive as the watcher
        // would have, with all that is in them, rather than walking everything
        test('a folder made here while stopped, with what is in it, is made in Proton Drive without a walk', async () => {
            const d = await syncedThenStopped();
            await mkdir(d.local('New/Empty'), { recursive: true });
            await mkdir(d.local('Docs/Sub/Deeper'), { recursive: true });
            await writeFile(d.local('New/x.txt'), 'x');
            await writeFile(d.local('Docs/Sub/Deeper/y.txt'), 'y');
            const many = Array.from({ length: 12 }, (_, i) => `New/Many/f${i}.txt`); // reported together, a few at a time
            await mkdir(d.local('New/Many'));
            for (const rel of many) await writeFile(d.local(rel), rel);
            await d.engine.start();
            for (let i = 0; i < 400 && [...many, 'Docs/Sub/Deeper/y.txt'].some((rel) => stateDb.getItemByPath(rel)?.syncStatus !== 'synced'); i++) await Bun.sleep(5);
            await settled(d.engine);
            expect(d.walkedFor()).toEqual([]);
            expect(d.listed).not.toContain(d.root.uid);
            for (const rel of ['New', 'New/Empty', 'New/Many', 'Docs/Sub', 'Docs/Sub/Deeper']) {
                expect(stateDb.getItemByPath(rel)).toMatchObject({ type: 'folder', syncStatus: 'synced' });
            }
            expect(d.calls.uploads.sort()).toEqual(['Docs/Sub/Deeper/y.txt', ...many, 'New/x.txt'].sort());
            const names = [...d.nodes.values()].map((n: any) => (n.name.ok ? n.name.value : ''));
            for (const name of ['New', 'Empty', 'Many', 'Sub', 'Deeper']) {
                expect(names.filter((n) => n === name)).toHaveLength(1); // each made once, not once per report
            }
            expect(stateDb.getMeta('fastStarts')).toBe('1');
        });

        test('a folder made here while stopped that Proton Drive got meanwhile is taken as it is, not made twice', async () => {
            const d = await syncedThenStopped();
            d.add('Docs/Same/z.txt', 'z');
            await mkdir(d.local('Docs/Same'));
            await d.engine.start();
            for (let i = 0; i < 200 && stateDb.getItemByPath('Docs/Same')?.syncStatus !== 'synced'; i++) await Bun.sleep(5);
            await settled(d.engine);
            const names = [...d.nodes.values()].map((n: any) => (n.name.ok ? n.name.value : ''));
            expect(names.filter((n) => n === 'Same')).toHaveLength(1);
            expect(stateDb.getItemByPath('Docs/Same')?.nodeUid).toBe(d.uid('Docs/Same'));
        });

        test('without an event id kept for the drive, everything is walked', async () => {
            const d = await syncedThenStopped({ cursor: false });
            await d.engine.start();
            expect(d.listed.length).toBeGreaterThan(0);
            expect(d.walkedFor()).toEqual(["This start walks everything: no event id is kept for Proton Drive's changes"]);
        });

        test('events reporting changes missed walk everything, as ever', async () => {
            const d = await syncedThenStopped();
            await d.engine.start();
            expect(d.listed).toEqual([]);
            await d.fire({ type: DriveEventType.TreeRefresh, treeEventScopeId: 'scope-main', eventId: 'evt-9' } as DriveEvent);
            await passOver(d.engine);
            expect(d.listed.length).toBeGreaterThan(0);
        });

        test('a stop while a cloud change is being handled keeps it for the next start', async () => {
            const d = makeMockDrive();
            (d.eventsManager as any).hasCursor = async () => true;
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Docs/a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.start();
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const getNode = (d.sdk as any).getNode.bind(d.sdk);
            (d.sdk as any).getNode = async (uid: string) => {
                await gate;
                return getNode(uid);
            };
            d.add('Docs/new.txt', 'new');
            const handling = d.fire({ type: DriveEventType.NodeCreated, nodeUid: d.uid('Docs/new.txt'), parentNodeUid: d.uid('Docs'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-2' } as DriveEvent);
            await Bun.sleep(10);
            await engine.stop();
            expect(engine.recordCleanStop()).toBe(true); // its event id is kept already: the next start looks at it again
            expect(JSON.parse(stateDb.getMeta('quickAfterStop')!)).toEqual([[d.uid('Docs/new.txt'), d.uid('Docs')]]);
            release();
            await handling.catch(() => {});
        });

        // Proton Drive's changes come every few seconds while another computer uploads a big folder, and a shutdown often
        // found one being handled: it is kept for the next start, which looks at it again, rather than walking everything
        test('a cloud change still being handled at a shutdown is looked at again by the next start, without a walk', async () => {
            const d = await syncedThenStopped();
            await d.engine.start();
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const getNode = (d.sdk as any).getNode;
            (d.sdk as any).getNode = async (uid: string) => {
                await gate;
                return getNode.call(d.sdk, uid);
            };
            d.add('Docs/new.txt', 'new');
            const handling = d.fire({ type: DriveEventType.NodeCreated, nodeUid: d.uid('Docs/new.txt'), parentNodeUid: d.uid('Docs'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-2' } as DriveEvent);
            await Bun.sleep(10);
            await d.engine.stop({ shutdown: true });
            expect(await d.engine.waitForPass(50)).toBe(false); // not waited for long: still under way
            expect(d.engine.recordCleanStop()).toBe(true);
            expect(JSON.parse(stateDb.getMeta('quickAfterStop')!)).toEqual([[d.uid('Docs/new.txt'), d.uid('Docs')]]);

            (d.sdk as any).getNode = getNode;
            const next = d.make();
            d.listed.length = 0;
            await next.start();
            for (let i = 0; i < 200 && !(await stat(d.local('Docs/new.txt')).catch(() => null)); i++) await Bun.sleep(5);
            expect(await readFile(d.local('Docs/new.txt'), 'utf8')).toBe('new');
            expect(d.listed).not.toContain(d.root.uid);
            release();
            await handling.catch(() => {});
        });

        test('a file a change being handled at a shutdown wrote, without its record, is recorded as synced by the next start', async () => {
            const d = await syncedThenStopped();
            d.add('Docs/a.txt', 'a, edited elsewhere'); // a new revision in Proton Drive
            stateDb.setMeta('quickAfterStop', JSON.stringify([[d.uid('Docs/a.txt'), d.uid('Docs')]]));
            await writeFile(d.local('Docs/a.txt'), 'a, edited elsewhere'); // downloaded; its record never written
            await d.engine.start();
            for (let i = 0; i < 200 && stateDb.getItemByPath('Docs/a.txt')?.size !== 'a, edited elsewhere'.length; i++) await Bun.sleep(5);
            await Bun.sleep(50);
            expect(stateDb.getItemByPath('Docs/a.txt')).toMatchObject({ syncStatus: 'synced', size: 'a, edited elsewhere'.length });
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('a, edited elsewhere');
            expect(stateDb.listConflicts()).toEqual([]);
            expect(d.calls.uploads).toEqual([]);
            expect(d.listed).not.toContain(d.root.uid);
        });

        test('a delete from Proton Drive still being handled at a shutdown is no clean stop', async () => {
            const d = makeMockDrive();
            (d.eventsManager as any).hasCursor = async () => true;
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Docs/a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.start();
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const remove = (engine as any).removeAfterCloudDelete.bind(engine);
            (engine as any).removeAfterCloudDelete = async (...args: unknown[]) => {
                await gate; // half way through removing the local copy
                return remove(...args);
            };
            const handling = d.fire({ type: DriveEventType.NodeDeleted, nodeUid: d.uid('Docs/a.txt'), parentNodeUid: d.uid('Docs'), treeEventScopeId: 'scope-main', eventId: 'evt-2' } as DriveEvent);
            await Bun.sleep(20);
            await engine.stop({ shutdown: true });
            await engine.waitForPass(50);
            expect(engine.recordCleanStop()).toBe(false); // it may have removed the local copy half way: only a walk tells
            release();
            await handling.catch(() => {});
        });

        test('a pass that failed on an item records no clean stop', async () => {
            const d = makeMockDrive();
            (d.eventsManager as any).hasCursor = async () => true;
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Docs/a.txt', 'a');
            d.failListing.add(d.uid('Docs'));
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.start();
            await engine.stop();
            expect(engine.recordCleanStop()).toBe(false);
        });

        test('a clean stop more than 7 days old walks everything: Proton Drive may no longer have the events since', async () => {
            const d = await syncedThenStopped();
            stateDb.setMeta('cleanStop', String(Date.now() - 8 * 24 * 3600_000));
            await d.engine.start();
            expect(d.listed.length).toBeGreaterThan(0);
            expect(stateDb.getMeta('cleanStop')).toBeNull();
        });

        test('one 6 days old still catches up', async () => {
            const d = await syncedThenStopped();
            stateDb.setMeta('cleanStop', String(Date.now() - 6 * 24 * 3600_000));
            await d.engine.start();
            expect(d.listed).toEqual([]);
        });

        test('one whose time cannot be read walks everything', async () => {
            const d = await syncedThenStopped();
            stateDb.setMeta('cleanStop', 'garbled');
            await d.engine.start();
            expect(d.listed.length).toBeGreaterThan(0);
        });

        test('every 30th start in a row that would catch up walks everything instead, and a walk starts the count again', async () => {
            const d = await syncedThenStopped();
            expect(stateDb.getMeta('fastStarts')).toBeNull(); // the first pass got through everything
            stateDb.setMeta('fastStarts', '29');
            await d.engine.start();
            expect(d.listed).toEqual([]);
            expect(stateDb.getMeta('fastStarts')).toBe('30');
            await d.engine.stop();
            expect(d.engine.recordCleanStop()).toBe(true);
            await d.engine.start();
            expect(d.listed.length).toBeGreaterThan(0); // the 31st walks
            expect(stateDb.getMeta('fastStarts')).toBeNull();
        });

        test('a start that catches up counts one', async () => {
            const d = await syncedThenStopped();
            await d.engine.start();
            expect(stateDb.getMeta('fastStarts')).toBe('1');
        });

        test('a folder that failed loses its failed mark once it syncs, though nothing in it changed', async () => {
            const d = await syncedThenStopped();
            await d.engine.start();
            d.failListing.add(d.uid('Docs'));
            await d.engine.reconcileNow();
            expect(stateDb.getItemByPath('Docs')?.syncStatus).toBe('error');
            expect(stateDb.getSummaryStats().errorItems).toBe(1);

            d.failListing.delete(d.uid('Docs'));
            setSystemTime(Date.now() + 10 * 60_000); // Past its wait before the next try
            try {
                await d.engine.reconcileNow();
            } finally {
                setSystemTime();
            }

            expect(stateDb.getItemByPath('Docs')?.syncStatus).toBe('synced');
            expect(stateDb.getSummaryStats().errorItems).toBe(0);
        });

        test('a failed mark left from before the stop walks everything at start, and goes once the item syncs', async () => {
            const d = await syncedThenStopped();
            expect(d.recorded).toBe(true);
            stateDb.setItemStatus('Docs', 'error', 'Request timed out');

            await d.engine.start();

            expect(d.listed.length).toBeGreaterThan(0); // Not caught up from the events: they would never visit it
            expect(stateDb.getItemByPath('Docs')?.syncStatus).toBe('synced');
            expect(stateDb.getSummaryStats().errorItems).toBe(0);
        });

        test('a pass that failed on an item does not start the count again', async () => {
            const d = await syncedThenStopped();
            stateDb.setMeta('fastStarts', '5');
            d.failListing.add(d.uid('Docs'));
            await d.engine.reconcileNow();
            expect(stateDb.getMeta('fastStarts')).toBe('5');
        });

        // A start while Proton Drive doesn't answer (offline, a timeout, 429, 5xx) used to walk everything at the first
        // pass that reached it: the clean stop was taken at start. It now catches up at that pass, unless something since
        // the start could have been missed by the events
        describe('Proton Drive not answering at start', () => {
            const unreachableAtStart = async () => {
                const d = await syncedThenStopped();
                const lookUp = (d.sdk as any).getMyFilesRootFolder;
                const proton = { up: false };
                (d.sdk as any).getMyFilesRootFolder = async () => {
                    if (!proton.up) throw new Error('503 Service Unavailable');
                    return lookUp();
                };
                await d.engine.start();
                return { ...d, proton };
            };

            test('no walk at start, and the timer\'s pass once it answers catches up from the events', async () => {
                const d = await unreachableAtStart();
                expect(d.listed).toEqual([]);
                await d.engine.reconcileNow({ mayCatchUp: true }); // still down: tried again at the next
                expect(d.listed).toEqual([]);
                d.proton.up = true;
                await d.engine.reconcileNow({ mayCatchUp: true });
                expect(d.listed).toEqual([]);
                expect(d.engine.getStatus().state).toBe('idle');
                await d.engine.reconcileNow({ mayCatchUp: true }); // the catch-up is had once: the next pass walks
                expect(d.listed.length).toBeGreaterThan(0);
            });

            test('a file edited here meanwhile uploads at the catch-up', async () => {
                const d = await unreachableAtStart();
                await writeFile(d.local('Docs/a.txt'), 'a, edited while offline');
                d.proton.up = true;
                await d.engine.reconcileNow({ mayCatchUp: true });
                await settled(d.engine);
                expect(d.listed).toEqual([]);
                expect(d.nodes.get(d.uid('Docs/a.txt'))?.content).toBe('a, edited while offline');
            });

            test('a cloud change dropped meanwhile (the account not checked yet) walks everything', async () => {
                const d = await unreachableAtStart();
                d.add('Docs/new.txt', 'new');
                await d.fire({ type: DriveEventType.NodeCreated, nodeUid: d.uid('Docs/new.txt'), parentNodeUid: d.uid('Docs'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-2' } as DriveEvent);
                d.proton.up = true;
                await d.engine.reconcileNow({ mayCatchUp: true });
                expect(d.listed.length).toBeGreaterThan(0);
                expect(await readFile(d.local('Docs/new.txt'), 'utf8')).toBe('new');
            });

            test('a pass asked for by anything else than the timer walks everything', async () => {
                const d = await unreachableAtStart();
                d.proton.up = true;
                await d.engine.reconcileNow();
                expect(d.listed.length).toBeGreaterThan(0);
            });

            test('a change here that failed meanwhile walks everything', async () => {
                const d = await unreachableAtStart();
                d.proton.up = true;
                (d.engine as any).failingItems.set('Docs/a.txt', { message: 'x', failures: 1, retryAt: 0 });
                await d.engine.reconcileNow({ mayCatchUp: true });
                expect(d.listed.length).toBeGreaterThan(0);
            });

            test('a stop meanwhile, crash or not, leaves no clean stop: the next start walks everything', async () => {
                const d = await unreachableAtStart();
                expect(stateDb.getMeta('cleanStop')).toBeNull();
                await d.engine.stop();
                expect(d.engine.recordCleanStop()).toBe(false); // nothing was caught up
                d.proton.up = true;
                await d.engine.start();
                expect(d.listed.length).toBeGreaterThan(0);
            });

            test('an availability change meanwhile walks everything', async () => {
                const d = await unreachableAtStart();
                d.proton.up = true;
                await d.engine.setAvailability('Docs', 'pin').catch(() => {});
                await d.engine.reconcileNow({ mayCatchUp: true });
                expect(d.listed.length).toBeGreaterThan(0);
            });
        });

        // A stop (a shutdown, a reboot) in the middle of a pass over everything used to go on with the pass over a closed
        // database, and to leave no clean stop: the next start walked everything again, an hour or more on a big drive,
        // and a reboot during that walk did the same. A pass stops at the next folder or item instead, and when it only
        // checked what the events had kept up with (the night's, the timer's), the stop is clean
        describe('a stop in the middle of a pass over everything', () => {
            // Caught up from the events at start (nothing owed), then a pass held as it reaches Docs' listing
            const heldAtDocs = async (opts: { clean?: boolean } = {}) => {
                const d = await syncedThenStopped(opts);
                d.add('Zed/z.txt', 'z'); // after Docs in the walk: never reached once stopped
                const iterate = (d.sdk as any).iterateFolderChildren;
                let release!: () => void;
                const gate = new Promise<void>((resolve) => (release = resolve));
                let holding = false;
                let reached!: () => void;
                const atDocs = new Promise<void>((resolve) => (reached = resolve));
                (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                    if (holding && (typeof parent === 'string' ? parent : parent.uid) === d.uid('Docs')) {
                        reached();
                        await gate;
                    }
                    yield* iterate(parent);
                };
                const hold = () => {
                    holding = true;
                    return atDocs;
                };
                return { ...d, hold, release };
            };
            const nextNight = () => lastFullPassHour(Date.now()) + 24 * 3600_000 + 60_000;

            test("the night's pass is cut short at the next folder, and the stop is clean: the next start walks nothing", async () => {
                const d = await heldAtDocs();
                await d.engine.start();
                const walkedAt = stateDb.getMeta('lastFullPass');
                const reached = d.hold();
                const pass = d.engine.reconcileOnTimer(nextNight());
                await reached;
                await d.engine.stop({ shutdown: true });
                d.release();
                expect(await d.engine.waitForPass(2000)).toBe(true);
                await pass;
                expect(await stat(d.local('Zed/z.txt')).catch(() => null)).toBeNull(); // not gone on with
                expect(stateDb.getMeta('lastFullPass')).toBe(walkedAt); // not a pass that got through everything
                expect(d.engine.recordCleanStop()).toBe(true);

                const next = d.make();
                d.listed.length = 0;
                await next.start();
                expect(d.listed).toEqual([]);
                expect(next.getStatus().state).toBe('idle');
            });

            test('the walk of a start after a stop that was not clean, cut short, is no clean stop', async () => {
                const d = await heldAtDocs({ clean: false });
                const reached = d.hold();
                const starting = d.engine.start();
                await reached;
                await d.engine.stop({ shutdown: true });
                d.release();
                expect(await d.engine.waitForPass(2000)).toBe(true);
                await starting.catch(() => {});
                expect(d.engine.recordCleanStop()).toBe(false);
            });

            test('a pass asked for by anything else (a change in Proton Drive that needs one), cut short, is no clean stop', async () => {
                const d = await heldAtDocs();
                await d.engine.start();
                const reached = d.hold();
                const pass = d.engine.reconcileNow();
                await reached;
                await d.engine.stop({ shutdown: true });
                d.release();
                expect(await d.engine.waitForPass(2000)).toBe(true);
                await pass;
                expect(d.engine.recordCleanStop()).toBe(false);
            });

            test("a pass asked for by anything else while the night's runs, both cut short, is no clean stop", async () => {
                const d = await heldAtDocs();
                await d.engine.start();
                const reached = d.hold();
                const pass = d.engine.reconcileOnTimer(nextNight());
                await reached;
                const asked = d.engine.reconcileNow(); // waits for the one running
                await d.engine.stop({ shutdown: true });
                d.release();
                expect(await d.engine.waitForPass(2000)).toBe(true);
                await Promise.all([pass, asked]);
                expect(d.engine.recordCleanStop()).toBe(false);
            });

            test('a change in Proton Drive that waited for the pass is synced at the next start, without a walk', async () => {
                const d = await heldAtDocs();
                await d.engine.start();
                const reached = d.hold();
                const pass = d.engine.reconcileOnTimer(nextNight());
                await reached;
                d.add('Docs/new.txt', 'new');
                await d.fire({ type: DriveEventType.NodeCreated, nodeUid: d.uid('Docs/new.txt'), parentNodeUid: d.uid('Docs'), isTrashed: false, isShared: false, treeEventScopeId: 'scope-main', eventId: 'evt-2' } as DriveEvent);
                await d.engine.stop({ shutdown: true });
                d.release();
                expect(await d.engine.waitForPass(2000)).toBe(true);
                await pass;
                expect(d.engine.recordCleanStop()).toBe(true);

                const next = d.make();
                d.listed.length = 0;
                await next.start();
                for (let i = 0; i < 200 && !(await stat(d.local('Docs/new.txt')).catch(() => null)); i++) await Bun.sleep(5);
                expect(await readFile(d.local('Docs/new.txt'), 'utf8')).toBe('new');
                expect(d.listed).not.toContain(d.root.uid); // its folder listed, nothing walked
                expect(stateDb.getMeta('quickAfterStop')).toBeNull(); // taken: a crash now walks everything
            });

            test("the timer's checks while a pass runs ask for no other pass after it", async () => {
                const d = await heldAtDocs();
                await d.engine.start();
                const reached = d.hold();
                d.listed.length = 0;
                const pass = d.engine.reconcileOnTimer(nextNight());
                await reached;
                (d.engine as any).markPendingUpload('Docs/a.txt'); // as the walk marks what it uploads
                await d.engine.reconcileOnTimer(nextNight() + 1800_000);
                await d.engine.reconcileOnTimer(nextNight() + 3600_000);
                d.release();
                await pass;
                await Bun.sleep(50);
                expect(d.listed.filter((uid) => uid === d.root.uid).length).toBe(1);
            });

            test('a cloud change that fails while a pass runs is still owed a walk once that pass is over', async () => {
                const d = await heldAtDocs();
                await d.engine.start();
                const reached = d.hold();
                const pass = d.engine.reconcileOnTimer(nextNight());
                await reached;
                (d.engine as any).loseConsistency(); // as a cloud change that failed: its event id is kept already
                d.release();
                await pass;
                await d.engine.stop({ shutdown: true });
                expect(d.engine.recordCleanStop()).toBe(false);
            });
        });
    });

    describe('a file deleted while its folder downloads is never downloaded (#179)', () => {
        const pinning = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
                newDownloadConcurrency: 1, // one at a time: b.bin is never even asked for once deleted
            });
            d.add('Kept.txt', 'kept');
            d.add('Big/a.bin', 'a');
            d.add('Big/b.bin', 'b');
            await engine.reconcileNow(); // online-only
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            return { ...d, engine, local };
        };

        test('a pass whose listing still has a file trashed meanwhile never downloads it', async () => {
            const d = await pinning();
            d.engine.availability.setPin(d.uid('Big'), 'pinned', false);
            // Trashed by this computer, but a listing read before still names it (as after a restart)
            const node = d.nodes.get(d.uid('Big/b.bin'))!;
            d.nodes.set(node.uid, { ...node, trashTime: new Date() });
            const st = undefined;
            await (d.engine as any).observingLocal((since: number) =>
                (d.engine as any).reconcileSinglePath('Big/b.bin', node, st, undefined, new Map(), stateDb.getSettings(), since),
            );
            expect(await stat(d.local('Big/b.bin')).catch(() => null)).toBeNull();
        });
    });

    describe('signing in to a different Proton account never reuses the last one\'s records (#35)', () => {
        const synced = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Docs/a.txt', 'a');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            return { ...d, engine, local: (rel: string) => path.join(engine.localRoot(), rel) };
        };

        test('the account the records belong to is remembered, and the same account syncs on as before', async () => {
            const d = await synced();
            expect(stateDb.getMeta('accountRoot')).toBe(d.root.uid);
            await writeFile(d.local('Docs/new.txt'), 'new');
            await d.engine.reconcileNow();
            expect(d.calls.uploads).toContain('Docs/new.txt');
            expect(d.engine.getStatus().accountMismatch).toBeNull();
        });

        test('records of another account: nothing is synced, deleted, trashed or uploaded, and the status says why', async () => {
            const d = await synced();
            stateDb.setMeta('accountRoot', 'other~root'); // the records are another account's
            await writeFile(d.local('Docs/new.txt'), 'new');
            await rm(d.local('Kept.txt'));
            d.calls.uploads.length = 0;
            await d.engine.reconcileNow();
            expect(d.calls.uploads).toEqual([]);
            expect(d.calls.trashed).toEqual([]);
            expect(stateDb.getItemByPath('Docs/a.txt')).not.toBeNull();
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('a');
            const status = d.engine.getStatus();
            expect(status.accountMismatch?.message).toMatch(/different Proton account/);
            expect(status.state).toBe('error');
            await expect(d.engine.setAvailability('Docs', 'free')).rejects.toThrow(/different Proton account/);
            await expect(d.engine.resolveConflictManually(1, 'keep-both')).rejects.toThrow(/different Proton account/);
            await d.engine.replayRemoteOps();
            expect(d.calls.trashed).toEqual([]);
        });

        test('starting fresh keeps every file here and syncs them as new to this account, trashing nothing', async () => {
            const d = await synced();
            stateDb.setMeta('accountRoot', 'other~root');
            await d.engine.reconcileNow();
            d.calls.uploads.length = 0;
            await d.engine.startFreshForThisAccount();
            expect(stateDb.getMeta('accountRoot')).toBe(d.root.uid);
            expect(d.engine.getStatus().accountMismatch).toBeNull();
            await d.engine.reconcileNow();
            expect(d.calls.trashed).toEqual([]);
            expect(await readFile(d.local('Docs/a.txt'), 'utf8')).toBe('a');
            expect(await readFile(d.local('Kept.txt'), 'utf8')).toBe('kept');
            expect(stateDb.getItemByPath('Docs/a.txt')).not.toBeNull();
        });

        test('passes asked for together never run together (the account check sits inside the guard)', async () => {
            const d = await synced();
            let running = 0;
            let most = 0;
            const walk = (d.engine as any).reconcileDirectoryIncremental.bind(d.engine);
            (d.engine as any).reconcileDirectoryIncremental = async (...args: unknown[]) => {
                if (args[1] === '') {
                    running++;
                    most = Math.max(most, running);
                    try {
                        return await walk(...args);
                    } finally {
                        running--;
                    }
                }
                return walk(...args);
            };
            await Promise.all([d.engine.reconcileNow(), d.engine.reconcileNow(), d.engine.reconcileNow()]);
            for (let i = 0; i < 20 && (d.engine as any).reconcileRunning; i++) await Bun.sleep(5);
            expect(most).toBe(1);
        });

        const otherAccount = (d: Awaited<ReturnType<typeof synced>>) => {
            stateDb.setMeta('accountRoot', 'other~root');
            // Restarted, signed in to the other account: a new engine on the same records
            return new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
        };

        test('after a restart the account is checked at start, and local changes act on nothing', async () => {
            const d = await synced();
            const engine = otherAccount(d);
            await engine.start();
            expect(engine.getStatus().accountMismatch).not.toBeNull();
            await writeFile(d.local('Docs/new.txt'), 'new');
            await rm(d.local('Kept.txt'));
            d.calls.uploads.length = 0;
            await (engine as any).handleLocalFileChange('Docs/new.txt');
            await (engine as any).handleLocalFileChange('Kept.txt');
            expect(d.calls.uploads).toEqual([]);
            expect(d.calls.trashed).toEqual([]);
            expect(stateDb.getItemByPath('Kept.txt')).not.toBeNull();
            await engine.stop();
        });

        test('a local change before any check looks the account up first, and acts on nothing for another', async () => {
            const d = await synced();
            const engine = otherAccount(d);
            await writeFile(d.local('Docs/new.txt'), 'new');
            d.calls.uploads.length = 0;
            await (engine as any).handleLocalFileChange('Docs/new.txt');
            expect(d.calls.uploads).toEqual([]);
            expect(engine.getStatus().accountMismatch).not.toBeNull();
        });

        test('a pass whose root lookup fails acts on nothing, and checks the account before it does', async () => {
            const d = await synced();
            const engine = otherAccount(d);
            const root = d.sdk.getMyFilesRootFolder.bind(d.sdk);
            let first = true;
            (d.sdk as any).getMyFilesRootFolder = async () => {
                if (first) {
                    first = false;
                    throw new Error('timeout');
                }
                return root();
            };
            await writeFile(d.local('Docs/new.txt'), 'new');
            d.calls.uploads.length = 0;
            await engine.reconcileNow();
            await engine.reconcileNow();
            expect(d.calls.uploads).toEqual([]);
            expect(engine.getStatus().accountMismatch).not.toBeNull();
        });

        test('records from before the account was remembered are adopted only if they are of the account signed in to', async () => {
            const d = await synced();
            stateDb.deleteMeta('accountRoot');
            const same = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
            });
            await same.reconcileNow();
            expect(stateDb.getMeta('accountRoot')).toBe(d.root.uid);
            // Another account's, from before an upgrade: their top items name another root
            stateDb.deleteMeta('accountRoot');
            for (const item of stateDb.getAllItems().filter((i) => !i.localRelPath.includes('/'))) {
                stateDb.upsertItem({ ...item, parentNodeUid: 'other~root' });
            }
            const other = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
            });
            await other.reconcileNow();
            expect(other.getStatus().accountMismatch).not.toBeNull();
            expect(stateDb.getMeta('accountRoot')).toBeNull();
        });

        test('starting fresh is refused when there is no other account to start fresh from', async () => {
            const d = await synced();
            await expect(d.engine.startFreshForThisAccount()).rejects.toThrow(/same Proton account/);
        });

        const fresh = (d: Awaited<ReturnType<typeof synced>>) =>
            new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
        const signInAs = (d: Awaited<ReturnType<typeof synced>>, uid: string) => {
            (d.sdk as any).getMyFilesRootFolder = async () => ({ ...d.root, uid });
        };

        test('a check made between sign-out and the next sign-in never stands for the account signed in to next', async () => {
            const d = await synced();
            const engine = fresh(d);
            await engine.start();
            await engine.stop(); // signing out: still signed in to this account for a moment
            expect(await (engine as any).verifyAccount()).toBe(true); // as a drive change journalled meanwhile does, with this one's root
            signInAs(d, 'other~root'); // the next sign-in is to another account
            await engine.start();
            expect(engine.getStatus().accountMismatch).not.toBeNull();
            await engine.stop();
        });

        test('a root lookup begun before a sign-out never fills in the account after the next sign-in', async () => {
            const d = await synced();
            const engine = fresh(d);
            const lookUp = d.sdk.getMyFilesRootFolder.bind(d.sdk);
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            (d.sdk as any).getMyFilesRootFolder = async () => {
                const root = await lookUp();
                await gate;
                return root;
            };
            const held = (engine as any).verifyAccount();
            await Bun.sleep(5);
            await engine.stop();
            signInAs(d, 'other~root');
            await engine.start();
            release();
            expect(await held).toBe(false);
            expect(engine.getStatus().accountMismatch).not.toBeNull();
            expect((engine as any).accountVerified).toBe(false);
            expect((engine as any).rootNode?.uid).toBe('other~root');
            await engine.stop();
        });

        test('a mismatch found before still holds after a restart offline, and refuses what would act on the records', async () => {
            const d = await synced();
            stateDb.setMeta('accountRoot', 'other~root');
            await d.engine.reconcileNow();
            expect(d.engine.getStatus().accountMismatch).not.toBeNull();
            (d.sdk as any).getMyFilesRootFolder = async () => {
                throw new Error('offline');
            };
            const engine = fresh(d);
            await engine.start();
            expect(engine.getStatus().accountMismatch?.message).toMatch(/different Proton account/);
            await expect(engine.setAvailability('Kept.txt', 'free')).rejects.toThrow(/different Proton account/);
            expect(await readFile(d.local('Kept.txt'), 'utf8')).toBe('kept');
            expect(stateDb.getItemByPath('Kept.txt')).not.toBeNull();
            await engine.stop();
        });

        test('before the account can be checked (offline), availability and conflict choices are refused, and nothing is freed', async () => {
            const d = await synced();
            (d.sdk as any).getMyFilesRootFolder = async () => {
                throw new Error('offline');
            };
            const engine = fresh(d);
            await engine.start();
            await expect(engine.setAvailability('Kept.txt', 'free')).rejects.toThrow(/try again once online/);
            await expect(engine.resolveConflictManually(1, 'keep-local')).rejects.toThrow(/try again once online/);
            expect(await readFile(d.local('Kept.txt'), 'utf8')).toBe('kept');
            expect(stateDb.getItemByPath('Kept.txt')).not.toBeNull();
            await engine.stop();
        });

        test('once online, the same account clears a mismatch remembered from before', async () => {
            const d = await synced();
            stateDb.setMeta('accountMismatch', '1');
            const engine = fresh(d);
            await engine.start();
            expect(engine.getStatus().accountMismatch).toBeNull();
            expect(stateDb.getMeta('accountMismatch')).toBeNull();
            await engine.stop();
        });

        test('after starting fresh, local and cloud changes are watched at once, with no restart', async () => {
            const d = await synced();
            const engine = otherAccount(d);
            await engine.start();
            expect(engine.getStatus().accountMismatch).not.toBeNull();
            await engine.startFreshForThisAccount();
            expect(stateDb.getMeta('accountMismatch')).toBeNull();
            await engine.reconcileNow();
            expect((engine as any).watcher.running).toBe(true);
            expect((engine as any).unsubscribeDriveEvents).not.toBeNull();
            d.calls.uploads.length = 0;
            await writeFile(d.local('Docs/new.txt'), 'new');
            await (engine as any).handleLocalFileChange('Docs/new.txt');
            expect(d.calls.uploads).toContain('Docs/new.txt');
            await engine.stop();
        });

        test('starting fresh is refused when a mismatch remembered from before is over: the records and journal stay', async () => {
            const d = await synced();
            stateDb.setMeta('accountMismatch', '1'); // from a sign-in to another account, since signed back out of
            (d.engine as any).accountMismatch = { message: 'remembered' }; // as a start that couldn't check restores it
            // A drive delete still to be sent
            stateDb.connection.run("INSERT INTO remote_ops (kind, nodeUid, path, createdAt) VALUES ('trash', 'vol~Kept.txt', 'Kept.txt', 0)");
            const journalled = () => (stateDb.connection.query('SELECT COUNT(*) AS n FROM remote_ops').get() as { n: number }).n;
            const records = stateDb.getAllItems().length;
            await expect(d.engine.startFreshForThisAccount()).rejects.toThrow(/same Proton account/);
            expect(stateDb.getAllItems().length).toBe(records);
            expect(journalled()).toBe(1);
            expect(stateDb.getMeta('accountMismatch')).toBeNull();
            expect(d.engine.getStatus().accountMismatch).toBeNull();
        });

        test('starting fresh that waited for its turn across a sign-out changes nothing', async () => {
            const d = await synced();
            stateDb.setMeta('accountRoot', 'other~root');
            await d.engine.reconcileNow();
            const records = stateDb.getAllItems().length;
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            const held = (d.engine as any).inAvailabilityRun(() => gate); // another availability change holds the turn
            const fresh = d.engine.startFreshForThisAccount();
            await Bun.sleep(10);
            await d.engine.stop();
            release();
            await held;
            await expect(fresh).rejects.toThrow(/nothing was changed/);
            expect(stateDb.getAllItems().length).toBe(records);
            expect(stateDb.getMeta('accountRoot')).toBe('other~root');
        });

        test('a mismatch found by a local change is what the status says', async () => {
            const d = await synced();
            const engine = otherAccount(d);
            await writeFile(d.local('Docs/new.txt'), 'new');
            await (engine as any).handleLocalFileChange('Docs/new.txt');
            expect(engine.getStatus()).toMatchObject({ state: 'error', lastError: expect.stringMatching(/different Proton account/) });
        });

        test('starting fresh is refused while the files move', async () => {
            const d = await synced();
            stateDb.setMeta('accountRoot', 'other~root');
            await d.engine.reconcileNow();
            await d.engine.holdForMove();
            await expect(d.engine.startFreshForThisAccount()).rejects.toThrow(/busy moving/);
            expect(stateDb.getMeta('accountRoot')).toBe('other~root');
            d.engine.releaseHold();
        });
    });

    describe('a record says when its file was read, so a write while it synced is never missed (#109)', () => {
        const synced = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('vault.bin', 'AAAAAAAA');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            d.calls.uploads.length = 0;
            return { ...d, engine, file: path.join(engine.localRoot(), 'vault.bin') };
        };
        // As a VeraCrypt container, cp -p or touch -r would: the same size, and the old time put back
        const rewriteKeepingTime = async (file: string, content: string) => {
            const before = await stat(file);
            await writeFile(file, content);
            await utimes(file, before.atime, before.mtime);
        };

        // An upload of vault.bin held once it has read the file, written to meanwhile as a container is
        const writtenDuringUpload = async (d: Awaited<ReturnType<typeof synced>>) => {
            await Bun.sleep(20);
            await writeFile(d.file, 'BBBBBBBB');
            // Holds the upload once it has read the file, until written to again
            let release!: () => void;
            const gate = new Promise<void>((resolve) => (release = resolve));
            let entered!: () => void;
            const inside = new Promise<void>((resolve) => (entered = resolve));
            const uploader = (d.sdk as any).getFileRevisionUploader.bind(d.sdk);
            (d.sdk as any).getFileRevisionUploader = async (...args: unknown[]) => {
                (d.sdk as any).getFileRevisionUploader = uploader;
                entered();
                await gate;
                return uploader(...args);
            };
            const pass = d.engine.reconcileNow();
            await inside;
            await Bun.sleep(20);
            await rewriteKeepingTime(d.file, 'CCCCCCCC');
            await Bun.sleep(20); // the record is written well after the write
            release();
            await pass;
        };

        test('written during its upload, as it was: the next pass looks at it, and uploads what it holds now', async () => {
            const d = await synced();
            await writtenDuringUpload(d);
            d.calls.uploads.length = 0;
            await d.engine.reconcileNow();
            expect(d.calls.uploads).toEqual(['vault.bin']);
            expect(stateDb.getItemByPath('vault.bin')?.localSha1).toBe(await computeLocalFileSha1(d.file));
        });

        test('written during its upload, then deleted in the cloud: the write is never removed as an unchanged copy', async () => {
            const d = await synced();
            await writtenDuringUpload(d);
            d.nodes.delete(d.uid('vault.bin'));
            await d.engine.reconcileNow();
            // Kept: here, or in the desktop Trash (which the test's trash refuses, so here)
            expect(await readFile(d.file, 'utf8')).toBe('CCCCCCCC');
        });

        test('written the instant its download is placed: the next pass looks at it', async () => {
            const d = await synced();
            const node = d.nodes.get(d.uid('vault.bin'))!;
            d.nodes.set(d.uid('vault.bin'), { ...node, content: 'GGGGGGGG' } as any);
            (d.nodes.get(d.uid('vault.bin')) as any).activeRevision = {
                ...node.activeRevision!,
                claimedDigests: { sha1: undefined },
                claimedModificationTime: new Date(Date.now() + 60_000),
            };
            // Written straight after the download's stat of the placed file, well within a millisecond
            const download = fileOpsModule.downloadDriveNodeToLocal;
            const spy = spyOn(fileOpsModule, 'downloadDriveNodeToLocal').mockImplementation(async (options: any) => {
                const result = await download(options);
                const st = await stat(options.localPath);
                writeFileSync(options.localPath, 'HHHHHHHH');
                utimesSync(options.localPath, st.atime, st.mtime);
                return result;
            });
            try {
                await d.engine.reconcileNow();
            } finally {
                spy.mockRestore();
            }
            d.calls.uploads.length = 0;
            await d.engine.reconcileNow();
            expect(d.calls.uploads).toEqual(['vault.bin']);
        });

        test('written a moment after its download is placed: the next pass looks at it', async () => {
            const d = await synced();
            const node = d.nodes.get(d.uid('vault.bin'))!;
            d.nodes.set(d.uid('vault.bin'), { ...node, content: 'DDDDDDDD' } as any);
            (d.nodes.get(d.uid('vault.bin')) as any).activeRevision = {
                ...node.activeRevision!,
                claimedDigests: { sha1: undefined },
                claimedModificationTime: new Date(Date.now() + 60_000),
            };
            await d.engine.reconcileNow();
            expect(await readFile(d.file, 'utf8')).toBe('DDDDDDDD');
            await Bun.sleep(15); // past the clock tick of its placing: one within it is the gap placedReadAt leaves
            await rewriteKeepingTime(d.file, 'EEEEEEEE');
            d.calls.uploads.length = 0;
            await d.engine.reconcileNow();
            expect(d.calls.uploads).toEqual(['vault.bin']);
        });

        test('a record with no read time is hashed, not taken as unwritten', async () => {
            const d = await synced();
            const { updatedAt: _, ...record } = stateDb.getItemByPath('vault.bin')!;
            await Bun.sleep(20);
            await rewriteKeepingTime(d.file, 'FFFFFFFF');
            await Bun.sleep(20);
            stateDb.upsertItem({ ...record, contentReadAt: null }); // written after the write: its updatedAt is newer
            await d.engine.reconcileNow();
            expect(d.calls.uploads).toEqual(['vault.bin']);
        });

        test('an unchanged file is hashed at most once after it syncs, and not again', async () => {
            const d = await synced();
            await Bun.sleep(30);
            const hashes = spyOn(fileOpsModule, 'computeLocalFileSha1');
            try {
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                await d.engine.reconcileNow();
                expect(hashes.mock.calls.filter(([p]) => String(p).endsWith('vault.bin')).length).toBe(0); // its download's read time holds
                expect(d.calls.uploads).toEqual([]);
            } finally {
                hashes.mockRestore();
            }
        });
    });

    describe('a write as a download is placed is never recorded as the downloaded content (#199)', () => {
        test('a download: written just after it is renamed into place, the next pass uploads the write', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('a.txt', 'original');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const file = path.join(engine.localRoot(), 'a.txt');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud ed' }));
            const rename = fsPromises.rename;
            const spy = spyOn(fsPromises, 'rename').mockImplementation(async (from: any, to: any) => {
                await rename(from, to);
                if (String(to) === file) writeFileSync(file, 'mine now'); // an app writes it the moment it is there
            });
            try {
                await engine.reconcileNow();
            } finally {
                spy.mockRestore();
            }
            expect(await readFile(file, 'utf8')).toBe('mine now');
            d.calls.uploads.length = 0;
            await engine.reconcileNow();
            expect(d.calls.uploads).toEqual(['a.txt']);
            expect(d.nodes.get(d.uid('a.txt'))?.content).toBe('mine now');
        });

    });

    describe('freeing up space and hiding are logged as such, never as a removal (#94)', () => {
        test('free up space is logged as free-up, and hide as hide', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('Docs/a.txt', 'a');
            d.add('Music/m.mp3', 'm');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            await engine.setAvailability('Docs', 'free');
            await engine.setAvailability('Music', 'hide');
            const logged = stateDb.listActivity(50).map((a) => [a.action, a.localRelPath]);
            expect(logged).toContainEqual(['free-up', 'Docs']);
            expect(logged).toContainEqual(['hide', 'Music']);
            expect(logged.filter(([action]) => action === 'delete-local')).toEqual([]);
        });
    });
    // No delete here is ever held back for being one of many: each goes to the Proton Drive trash as it is seen
    test('many deletes here at once all reach the Proton Drive trash, with nothing held', async () => {
        const drive = makeMockDrive();
        const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, {
            ...uploadAtOnce,
        });
        // Something that stays at the top: with every top-level item gone, the files-missing hold is what holds
        drive.add('keep.txt', 'kept');
        const files = Array.from({ length: 1001 }, (_, i) => `Big/f${i + 1}.txt`);
        for (const rel of files) drive.add(rel, `content of ${rel}`);
        engine.availability.setPin(drive.root.uid, 'pinned', false);
        await engine.reconcileNow();
        const syncRoot = stateDb.getSettings().syncDir;
        drive.calls.trashed.length = 0;
        // Deleted together and reported at once, as the watcher reports an `rm -r`: one look for where they went serves
        // them all
        const looks = spyOn(engine as any, 'readUnrecordedItems');
        for (const rel of files) await rm(path.join(syncRoot, rel), { force: true });
        await Promise.all(files.map((rel) => (engine as any).handleLocalFileChange(rel)));
        expect(looks).toHaveBeenCalledTimes(1);
        expect(drive.calls.trashed.flat().sort()).toEqual(files.map((f) => drive.uid(f)).sort());
        for (const rel of files) expect(stateDb.getItemByPath(rel)).toBeNull();
        expect(drive.warnings.filter((w) => w.includes('waiting'))).toEqual([]);
    });

    // A synced file replaced here by a folder of the same name (git does that when a script moves into a folder named as
    // it was): the file is deleted here, so it goes to the Proton Drive trash, and the folder and what it holds upload,
    // whether Proton Drive still has the file then or not. Before, the record of the file stayed and the folder waited for
    // ever, as a local folder where a synced file is
    describe('a synced file replaced here by a folder of its name', () => {
        const setup = async () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            drive.add('setup/install', 'the old script');
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.start();
            const syncDir = stateDb.getSettings().syncDir;
            expect(await readFile(path.join(syncDir, 'setup/install'), 'utf8')).toBe('the old script');
            expect(stateDb.getItemByPath('setup/install')?.type).toBe('file');
            // What git does: the file goes, a folder of its name comes, with the script inside
            await rm(path.join(syncDir, 'setup/install'));
            await mkdir(path.join(syncDir, 'setup/install'));
            await writeFile(path.join(syncDir, 'setup/install/install'), 'the new script');
            return { ...drive, engine, syncDir };
        };
        const uploaded = (drive: ReturnType<typeof makeMockDrive>, rel: string) =>
            [...drive.nodes.values()].find((n) => drive.nameOf(n) === path.posix.basename(rel) && n.content !== undefined && n.uid !== drive.uid(rel) && n.content === 'the new script');

        test('while Proton Drive still has the file: it goes to the trash, the folder uploads', async () => {
            const drive = await setup();
            await drive.engine.reconcileNow();
            await drive.engine.reconcileNow();
            expect(drive.calls.trashed.flat()).toContain(drive.uid('setup/install'));
            expect(uploaded(drive, 'setup/install/install')).toBeDefined();
            expect(stateDb.getItemByPath('setup/install')?.type).toBe('folder');
            expect(stateDb.getItemByPath('setup/install/install')?.syncStatus).toBe('synced');
            expect(await readFile(path.join(drive.syncDir, 'setup/install/install'), 'utf8')).toBe('the new script');
        });

        test('once the file is gone from Proton Drive: its record goes, the folder uploads', async () => {
            const drive = await setup();
            drive.nodes.delete(drive.uid('setup/install')); // trashed elsewhere, its event not seen here
            await drive.engine.reconcileNow();
            await drive.engine.reconcileNow();
            expect(uploaded(drive, 'setup/install/install')).toBeDefined();
            expect(stateDb.getItemByPath('setup/install')?.type).toBe('folder');
            expect(stateDb.getItemByPath('setup/install/install')?.syncStatus).toBe('synced');
        });

        test('a file changed in Proton Drive since is never trashed: it is kept beside the folder', async () => {
            const drive = await setup();
            const node = drive.nodes.get(drive.uid('setup/install'))!;
            Object.assign(node, { content: 'changed elsewhere', activeRevision: { ...node.activeRevision!, claimedDigests: { sha1: 'f'.repeat(40) } } });
            await drive.engine.reconcileNow();
            await drive.engine.reconcileNow();
            expect(drive.calls.trashed.flat()).not.toContain(drive.uid('setup/install'));
            // Kept in Proton Drive under the conflict name, beside the folder
            const kept = drive.nodes.get(drive.uid('setup/install'))!;
            expect(drive.nameOf(kept)).toContain('install (conflict ');
            expect(kept.content).toBe('changed elsewhere');
            expect(uploaded(drive, 'setup/install/install')).toBeDefined();
        });
    });

    // What `proton_drive status --pending` shows: which local changes wait to reach Proton Drive, with what each record
    // says (its status, its last error), and what the engine is busy with meanwhile. A count alone said nothing of why
    // 98 files never uploaded
    describe('the local changes waiting to reach Proton Drive', () => {
        test('are listed by path, with what their records say', () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            stateDb.upsertItem({ localRelPath: 'b/old.txt', nodeUid: 'n1', parentNodeUid: null, type: 'file', localSha1: null, remoteSha1: null, localMtimeMs: 0, remoteMtimeMs: 0, size: 3, syncStatus: 'error', lastError: 'Item not found' });
            (engine as any).markPendingUpload('b/old.txt');
            (engine as any).markPendingUpload('a/new.txt');
            expect(engine.pendingDetails()).toEqual({
                total: 2,
                busyWith: null,
                items: [
                    { path: 'a/new.txt', status: null, lastError: null },
                    { path: 'b/old.txt', status: 'error', lastError: 'Item not found' },
                ],
            });
            expect(engine.pendingDetails(1).items.map((i) => i.path)).toEqual(['a/new.txt']);
            expect(engine.pendingDetails(1).total).toBe(2);
        });
    });

    // The other way round: Proton Drive's file replaced there by a folder of its name (another computer's git), this
    // computer still holding the file. Unchanged since it was synced, the file goes here too and the folder comes down;
    // changed here since, it is kept under the conflict name, uploaded, and the folder comes down beside it. Before,
    // the record of the file kept the folder from ever coming down, a local file being where a cloud folder is
    describe('a synced file replaced in Proton Drive by a folder of its name', () => {
        const setup = async () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            drive.add('setup/install', 'the old script');
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.start();
            const syncDir = stateDb.getSettings().syncDir;
            expect(await readFile(path.join(syncDir, 'setup/install'), 'utf8')).toBe('the old script');
            // What the other computer's sync did: the file to the trash, a folder of its name, the script inside
            drive.nodes.delete(drive.uid('setup/install'));
            drive.add('setup/install/install', 'the new script');
            return { ...drive, engine, syncDir };
        };

        test('a file unchanged here goes, and the folder comes down', async () => {
            const drive = await setup();
            await drive.engine.reconcileNow();
            await drive.engine.reconcileNow();
            expect(await readFile(path.join(drive.syncDir, 'setup/install/install'), 'utf8')).toBe('the new script');
            expect(stateDb.getItemByPath('setup/install')?.type).toBe('folder');
            expect(drive.calls.trashed.flat()).toEqual([]); // Nothing of Proton Drive's is touched
        });

        test('a file changed here is kept under the conflict name, and the folder comes down beside it', async () => {
            const drive = await setup();
            await writeFile(path.join(drive.syncDir, 'setup/install'), 'edited here');
            await drive.engine.reconcileNow();
            await drive.engine.reconcileNow();
            expect(await readFile(path.join(drive.syncDir, 'setup/install/install'), 'utf8')).toBe('the new script');
            const kept = (await readdir(path.join(drive.syncDir, 'setup'))).filter((n) => n.startsWith('install (conflict '));
            expect(kept).toHaveLength(1);
            expect(await readFile(path.join(drive.syncDir, 'setup', kept[0]!), 'utf8')).toBe('edited here');
            expect([...drive.nodes.values()].some((n) => drive.nameOf(n) === kept[0] && n.content === 'edited here')).toBe(true);
        });
    });

    // The daemon's timer comes every reconcileIntervalSec (30 min). Proton Drive's events keep everything in sync
    // between passes, so the timer walks everything only when they may not have (something failed or waits, the
    // subscriptions are down) or once a night: at the first check after FULL_PASS_HOUR o'clock. A full walk of a big
    // drive takes an hour or more, and the cloud's changes wait behind it all that time
    describe('the timer walks everything only when the events may not have kept up, or once a night', () => {
        const at = (day: number, hour: number) => new Date(2026, 11, day, hour, 30).getTime();

        test('the night is the last FULL_PASS_HOUR o\'clock', () => {
            expect(lastFullPassHour(at(9, 15))).toBe(new Date(2026, 11, 9, FULL_PASS_HOUR).getTime());
            expect(lastFullPassHour(at(9, FULL_PASS_HOUR - 1))).toBe(new Date(2026, 11, 8, FULL_PASS_HOUR).getTime());
        });

        test('after a full pass it walks nothing until the next night, a restart included', async () => {
            const drive = makeMockDrive();
            drive.add('Docs/a.txt', 'a');
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.start();
            const passedAt = Number(stateDb.getMeta('lastFullPass'));
            expect(passedAt).toBeGreaterThan(0);
            const listings = spyOn(drive.sdk, 'iterateFolderChildren');
            await engine.reconcileOnTimer(passedAt + 60_000);
            expect(listings).not.toHaveBeenCalled();
            await engine.reconcileOnTimer(lastFullPassHour(passedAt) + 24 * 3600_000 + 60_000); // The next night
            expect(listings).toHaveBeenCalled();
        });

        test('a folder whose changes could be missed (its watch lost) gets a full pass at once', async () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.start();
            (engine as any).watcher.watchLost = '/somewhere/Docs';
            const listings = spyOn(drive.sdk, 'iterateFolderChildren');
            await engine.reconcileOnTimer(Number(stateDb.getMeta('lastFullPass')) + 60_000);
            expect(listings).toHaveBeenCalled();
            expect(drive.warnings.some((w) => w.includes('/somewhere/Docs'))).toBe(true);
        });

        // A file being written or uploading is the watcher's, and at a start the records tell whether it changed: walking
        // everything for it held the cloud's changes back an hour whenever the timer came while a file was being saved
        test('something waiting to upload gets a full pass only when it still waited at the check before', async () => {
            const drive = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => true }, stateDb, drive.logger, uploadAtOnce);
            engine.availability.setPin(drive.root.uid, 'pinned', false);
            await engine.start();
            // At midday, an hour after a full pass: no night in between, whatever the time it runs at (its hour of
            // checks would otherwise take in FULL_PASS_HOUR o'clock when run in the hour before it)
            stateDb.setMeta('lastFullPass', String(at(12, 11)));
            const now = at(12, 12);
            (engine as any).markPendingUpload('a.txt');
            const listings = spyOn(drive.sdk, 'iterateFolderChildren');
            await engine.reconcileOnTimer(now);
            expect(listings).not.toHaveBeenCalled();
            (engine as any).clearPendingUpload('a.txt');
            (engine as any).markPendingUpload('b.txt');
            await engine.reconcileOnTimer(now + 1800_000);
            expect(listings).not.toHaveBeenCalled(); // another file: a.txt went
            await engine.reconcileOnTimer(now + 3600_000);
            expect(listings).toHaveBeenCalled(); // b.txt stuck since the check before
        });
    });

    // A download is placed with rename(2), which replaces whatever is at its path: a file saved there while it
    // downloaded would be lost
    describe('a download never replaces a file saved at its path as it downloads', () => {
        const pinnedRoot = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            return { ...d, engine, local: (rel: string) => path.join(engine.localRoot(), rel) };
        };
        // Just before the download is placed: the user saves a file at its path
        const savingAsPlaced = async (file: string, run: () => Promise<unknown>) => {
            const real = fsPromises.utimes;
            const spy = spyOn(fsPromises, 'utimes').mockImplementation(async (p: any, a: any, m: any) => {
                if (String(p).includes('.proton-drive-tmp-')) await writeFile(file, 'saved meanwhile');
                return real(p, a, m);
            });
            try {
                await run();
            } finally {
                spy.mockRestore();
            }
        };

        test('a new file from Proton Drive: the save stays, and the next pass keeps both', async () => {
            const d = await pinnedRoot();
            d.add('new.txt', 'from the cloud');
            await savingAsPlaced(d.local('new.txt'), () => d.engine.reconcileNow());
            expect(await readFile(d.local('new.txt'), 'utf8')).toBe('saved meanwhile');
            expect(stateDb.getItemByPath('new.txt')?.syncStatus ?? null).not.toBe('synced');
            expect((await readdir(d.engine.localRoot())).filter((n) => n.startsWith('.proton-drive-tmp-'))).toEqual([]);
            await d.engine.reconcileNow();
            const here = await Promise.all(
                (await readdir(d.engine.localRoot())).filter((n) => n.startsWith('new')).map((n) => readFile(d.local(n), 'utf8')),
            );
            expect(here).toContain('saved meanwhile');
            expect([...d.nodes.values()].map((n: any) => n.content)).toContain('from the cloud');
            expect([...d.nodes.values()].map((n: any) => n.content)).toContain('saved meanwhile');
        });

        test('a new version of a synced file: the save stays, and the next pass keeps both', async () => {
            const d = await pinnedRoot();
            d.add('a.txt', 'original');
            await d.engine.reconcileNow();
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('original');
            d.nodes.set(d.uid('a.txt'), makeMockNode({ uid: d.uid('a.txt'), parentUid: d.root.uid, nameStr: 'a.txt', type: NodeType.File, content: 'cloud edit' }));
            await savingAsPlaced(d.local('a.txt'), () => d.engine.reconcileNow());
            expect(await readFile(d.local('a.txt'), 'utf8')).toBe('saved meanwhile');
            await d.engine.reconcileNow();
            const here = await Promise.all(
                (await readdir(d.engine.localRoot())).filter((n) => n.startsWith('a')).map((n) => readFile(d.local(n), 'utf8')),
            );
            expect(here).toContain('saved meanwhile');
            const cloud = [...d.nodes.values()].map((n: any) => n.content);
            expect(cloud).toContain('saved meanwhile');
            expect(cloud).toContain('cloud edit');
        });
    });

    // A new folder from Proton Drive is made here only while it is still there, as a new file is: the listing it came
    // from may predate its trash
    describe('a folder trashed in Proton Drive after its parent was listed is never made here', () => {
        test('nothing is made or recorded, and nothing in it comes down', async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            d.add('Gone/in.txt', 'x');
            const list = d.sdk.iterateFolderChildren;
            // Listed, then trashed on the web
            (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                yield* list(parent);
                const uid = typeof parent === 'string' ? parent : parent.uid;
                if (uid === d.root.uid) d.nodes.set(d.uid('Gone'), { ...d.nodes.get(d.uid('Gone'))!, trashTime: new Date() } as any);
            };
            await engine.reconcileNow();
            expect(await stat(path.join(engine.localRoot(), 'Gone')).then(() => true, () => false)).toBe(false);
            expect(stateDb.getItemByPath('Gone')).toBeNull();
            expect(stateDb.getItemByPath('Gone/in.txt')).toBeNull();
            expect(d.calls.downloads).not.toContain('Gone/in.txt');
        });
    });

    // A listing can show an item where it no longer is (moved on the web since): the pass neither trashes it for a
    // delete here nor moves its local copy back from it
    describe('an item moved on the web since its folder was listed', () => {
        const synced = async () => {
            const d = makeMockDrive();
            const engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, {
                moveToDesktopTrash: async () => false,
                settle: { quietMs: 0 },
            });
            d.add('Kept.txt', 'kept');
            d.add('A/x.txt', 'x');
            d.add('B/y.txt', 'y');
            engine.availability.setPin(d.root.uid, 'pinned', false);
            await engine.reconcileNow();
            const local = (rel: string) => path.join(engine.localRoot(), rel);
            const here = (rel: string) => stat(local(rel)).then(() => true, () => false);
            const uid = d.uid('A/x.txt');
            const moveOnWeb = () => d.nodes.set(uid, { ...d.nodes.get(uid)!, parentUid: d.uid('B') } as any);
            // A's listing still shows it there, as it was before the move
            const staleListingOfA = () => {
                const before = { ...d.nodes.get(uid)!, parentUid: d.uid('A') };
                const list = d.sdk.iterateFolderChildren;
                (d.sdk as any).iterateFolderChildren = async function* (parent: any) {
                    const parentUid = typeof parent === 'string' ? parent : parent.uid;
                    for await (const node of list(parent)) yield node;
                    if (parentUid === d.uid('A') && d.nodes.get(uid)?.parentUid !== d.uid('A')) yield before as any;
                };
            };
            return { d, engine, local, here, uid, moveOnWeb, staleListingOfA };
        };

        test('deleted here, it is not trashed from the listing', async () => {
            const t = await synced();
            await rm(t.local('A/x.txt'));
            t.staleListingOfA();
            t.moveOnWeb();
            await t.engine.reconcileNow();
            expect(t.d.calls.trashed.flat()).toEqual([]);
            expect(t.d.nodes.get(t.uid)?.trashTime ?? null).toBeNull();
        });

        test("deleted here, it is not trashed while Proton Drive can't say where it is", async () => {
            const t = await synced();
            await rm(t.local('A/x.txt'));
            const getNode = t.d.sdk.getNode.bind(t.d.sdk);
            (t.d.sdk as any).getNode = async (uid: string) => {
                if (uid === t.uid) throw new ConnectionError('Network unreachable');
                return getNode(uid);
            };
            await t.engine.reconcileNow().catch(() => {});
            expect(t.d.calls.trashed.flat()).toEqual([]);
            expect(stateDb.getItemByPath('A/x.txt')).not.toBeNull(); // looked at again by the next pass
        });

        test('deleted here, a file still where the listing shows it is trashed, as before', async () => {
            const t = await synced();
            await rm(t.local('A/x.txt'));
            await t.engine.reconcileNow();
            expect(t.d.calls.trashed.flat()).toEqual([t.uid]);
        });

        test('deleted here and seen by the watcher, it is not trashed from where it moved to', async () => {
            const t = await synced();
            t.moveOnWeb(); // its event not in yet
            await rm(t.local('A/x.txt'));
            await (t.engine as any).handleLocalFileChange('A/x.txt');
            expect(t.d.calls.trashed.flat()).toEqual([]);
            expect(t.d.nodes.get(t.uid)?.trashTime ?? null).toBeNull();
        });

        test('deleted here and seen by the watcher, a file still where it was is trashed, as before', async () => {
            const t = await synced();
            await rm(t.local('A/x.txt'));
            await (t.engine as any).handleLocalFileChange('A/x.txt');
            expect(t.d.calls.trashed.flat()).toEqual([t.uid]);
        });

        test('its local copy, already moved to where it is now, is not moved back', async () => {
            const t = await synced();
            t.moveOnWeb();
            await t.engine.reconcileNow();
            expect([await t.here('A/x.txt'), await t.here('B/x.txt')]).toEqual([false, true]);
            const follows = () => stateDb.listActivity(500).filter((a) => a.details?.startsWith('Moved locally to follow')).length;
            const before = follows();
            t.staleListingOfA();
            await t.engine.reconcileNow();
            expect([await t.here('A/x.txt'), await t.here('B/x.txt')]).toEqual([false, true]);
            expect(stateDb.getItemByPath('B/x.txt')?.nodeUid).toBe(t.uid);
            expect(follows()).toBe(before); // never moved back to A, and on again to B
        });
    });
});
