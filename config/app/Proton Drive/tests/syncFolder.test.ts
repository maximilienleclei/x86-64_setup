import { afterEach, describe, expect, test } from 'bun:test';
import {
    chmodSync,
    chownSync,
    existsSync,
    lstatSync,
    mkdirSync,
    mkdtempSync,
    readdirSync,
    readFileSync,
    readlinkSync,
    realpathSync,
    rmSync,
    statSync,
    symlinkSync,
    utimesSync,
    writeFileSync,
} from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { startControlServer } from '../src/daemon/controlServer';
import { driveSettings } from '../src/daemon/settingsRoute';
import { SyncFolder } from '../src/daemon/syncFolder';
import { makeUserFolder, type MoveSeams, SYNC_DIR_MOVING, unsafeFolderReason } from '../src/sync/folderMove';
import { moveWithoutReplacing } from '../src/sync/localMove';
import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { makeMockDrive } from './helpers/mockDrive';
import { uploadAtOnce } from './helpers/engineOptions';

const cleanups: Array<() => void | Promise<void>> = [];
afterEach(async () => {
    while (cleanups.length) await cleanups.pop()!();
});

const modeOf = (p: string) => statSync(p).mode & 0o777;

// Every entry under a folder: kind, mode, mtime, size, and content or link target
function snapshot(root: string): Record<string, string> {
    const out: Record<string, string> = {};
    const walk = (dir: string) => {
        for (const name of readdirSync(dir).sort()) {
            const full = path.join(dir, name);
            const rel = path.relative(root, full);
            const st = lstatSync(full);
            const mode = (st.mode & 0o7777).toString(8);
            if (st.isSymbolicLink()) out[rel] = `link ${readlinkSync(full)} ${st.mtimeMs}`;
            else if (st.isDirectory()) {
                out[rel] = `dir ${mode} ${st.mtimeMs}`;
                walk(full);
            } else out[rel] = `file ${mode} ${st.mtimeMs} ${st.size} ${readFileSync(full, 'base64')}`;
        }
    };
    walk(root);
    return out;
}

// Waits until nothing runs in the engine (a pass started in the background, say)
async function settled(engine: ProtonDriveSyncEngine): Promise<void> {
    await engine.holdForMove();
    engine.releaseHold();
}

// Whether the engine is held: an availability change is refused while it is
async function held(engine: ProtonDriveSyncEngine): Promise<boolean> {
    try {
        await engine.setAvailability('Docs', 'pin');
        return false;
    } catch (error: unknown) {
        return String(error).includes('Proton Drive is busy moving files');
    }
}

function setup(opts: { moveSeams?: MoveSeams } = {}) {
    const root = realpathSync(mkdtempSync(path.join(os.tmpdir(), 'pd-folder-')));
    const appDir = path.join(root, 'app');
    const syncDir = path.join(root, 'ProtonDrive');
    mkdirSync(appDir);
    mkdirSync(syncDir);
    const stateDb = new SyncStateDatabase(path.join(appDir, 'state.sqlite'));
    stateDb.updateSettings({ syncDir, notificationsEnabled: false });
    const drive = makeMockDrive();
    const logs: string[] = [];
    const logger = {
        debug: () => {},
        info: (m: string) => logs.push(`info ${m}`),
        warn: (m: string) => logs.push(`warn ${m}`),
        error: (m: string) => logs.push(`error ${m}`),
    };
    let engine!: ProtonDriveSyncEngine;
    let controller!: SyncFolder;
    // A daemon start: a new engine and controller on the same database and folders
    const start = (more: { moveSeams?: MoveSeams } = {}) => {
        engine = new ProtonDriveSyncEngine(drive.sdk, drive.eventsManager, { isLoggedIn: () => false }, stateDb, logger, {
            ...uploadAtOnce,
            moveSeams: more.moveSeams ?? opts.moveSeams,
        });
        controller = new SyncFolder({ stateDb, engine, appDir, logger, moveSeams: more.moveSeams ?? opts.moveSeams });
        const startedEngine = engine;
        cleanups.push(async () => {
            await settled(startedEngine);
            await startedEngine.stop();
        });
        return { engine, controller };
    };
    // What startSyncDaemon does with them
    const boot = async (more: { moveSeams?: MoveSeams } = {}) => {
        const started = start(more);
        await started.controller.settleAtStart();
        await started.engine.start({ backgroundInitialReconcile: false });
        return started;
    };
    cleanups.push(() => {
        stateDb.close();
        const unlock = (dir: string) => {
            try {
                chmodSync(dir, 0o700);
                for (const name of readdirSync(dir)) {
                    const full = path.join(dir, name);
                    if (lstatSync(full).isDirectory()) unlock(full);
                }
            } catch {
                // gone already
            }
        };
        unlock(root);
        rmSync(root, { recursive: true, force: true });
    });
    const put = (p: string, content: string, mtimeSec = 1_700_000_000) => {
        mkdirSync(path.dirname(p), { recursive: true });
        writeFileSync(p, content);
        utimesSync(p, mtimeSec, mtimeSec);
    };
    const fillTree = (dir: string) => {
        put(path.join(dir, 'Docs', 'report.odt'), 'report', 1_700_000_000.25);
        put(path.join(dir, 'Docs', 'Deep', 'notes.txt'), 'deep', 1_700_000_100);
        put(path.join(dir, 'run.sh'), '#!/bin/sh\n', 1_700_000_200);
        chmodSync(path.join(dir, 'run.sh'), 0o755);
        mkdirSync(path.join(dir, 'Empty'));
        symlinkSync('Docs/report.odt', path.join(dir, 'link'));
        utimesSync(path.join(dir, 'Docs'), 1_700_000_300, 1_700_000_300);
    };
    return {
        root,
        appDir,
        syncDir,
        stateDb,
        drive,
        logs,
        start,
        boot,
        put,
        fillTree,
        get engine() {
            return engine;
        },
        get controller() {
            return controller;
        },
    };
}

describe('SyncFolder: relocating the sync folder', () => {
    test('the folder it already is, however it is written, changes nothing', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const { controller } = await s.boot();
        const before = snapshot(s.syncDir);
        expect(await controller.relocate(`${s.syncDir}/`)).toBe(s.syncDir);
        expect(snapshot(s.syncDir)).toEqual(before);
        expect(controller.status()).toEqual({ reason: null });
    });

    test('a folder inside the old one or holding it, or overlapping the app dir, is refused, changing nothing', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const { controller } = await s.boot();
        const before = snapshot(s.syncDir);
        await expect(controller.relocate(path.join(s.syncDir, 'Docs', 'Inner'))).rejects.toThrow('are inside one another');
        await expect(controller.relocate(s.root)).rejects.toThrow(`overlaps ${s.appDir}`); // holds the app dir too
        await expect(controller.relocate(path.join(s.appDir, 'Drive'))).rejects.toThrow(`overlaps ${s.appDir}, where Proton Drive keeps its own files`);
        expect(snapshot(s.syncDir)).toEqual(before);
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
    });

    test('a folder that already holds files is refused and nothing changes (S30)', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const { engine, controller } = await s.boot();
        const before = snapshot(s.syncDir);
        const to = path.join(s.root, 'Documents');
        s.put(path.join(to, 'mine.txt'), "the user's own");
        chmodSync(to, 0o755); // whatever the umask: a folder others can write is refused before it is looked into

        await expect(controller.relocate(to)).rejects.toThrow(`Choose an empty folder, or a new one: ${to} already holds files`);

        expect(snapshot(s.syncDir)).toEqual(before);
        expect(readdirSync(to)).toEqual(['mine.txt']);
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
        expect(await held(engine)).toBe(false);

        // An empty one is fine
        rmSync(path.join(to, 'mine.txt'));
        expect(await controller.relocate(to)).toBe(to);
        expect(snapshot(to)).toEqual(before);
    });
});

describe('SyncFolder: a relocation cut short', () => {
    test('is finished at the next start', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir);
        const to = path.join(s.root, 'Elsewhere');
        // Cut short: one entry moved, the rest still in the old folder, the setting not yet saved
        mkdirSync(to);
        moveWithoutReplacing(path.join(s.syncDir, 'Docs'), path.join(to, 'Docs'));
        s.stateDb.setMeta(SYNC_DIR_MOVING, JSON.stringify({ from: s.syncDir, to }));

        const { controller } = await s.boot();

        expect(s.stateDb.getSettings().syncDir).toBe(to);
        expect(snapshot(to)).toEqual(before);
        expect(readdirSync(s.syncDir)).toEqual([]);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        expect(controller.status()).toEqual({ reason: null });
    });

    test('a relocation that stops part way keeps the engine held, saying why, until a start finishes it', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        let failing = true;
        const flaky: MoveSeams = {
            onStep: (step) => {
                if (step === 'entry' && failing) throw new Error('EIO: i/o error');
            },
        };
        const { engine, controller } = await s.boot({ moveSeams: flaky });
        const to = path.join(s.root, 'Elsewhere');

        await expect(controller.relocate(to)).rejects.toThrow('EIO: i/o error');
        expect(controller.status()).toMatchObject({ reason: 'move-failed', error: 'EIO: i/o error' });
        expect(await held(engine)).toBe(true);
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
        await expect(controller.relocate(path.join(s.root, 'Third'))).rejects.toThrow(/Move the Proton Drive folder back, or finish moving it/);

        failing = false;
        await engine.stop();
        const restarted = await s.boot();
        expect(s.stateDb.getSettings().syncDir).toBe(to);
        expect(readdirSync(s.syncDir)).toEqual([]);
        expect(await held(restarted.engine)).toBe(false);
    });
});

// S31: retrying or moving back a move that stopped is an explicit action, over the control socket, never implied by a
// settings save (a daemon start still finishes an interrupted move)
describe('Explicit actions for a move that stopped (S31)', () => {
    const over = (s: ReturnType<typeof setup>) => {
        const socketPath = path.join(s.root, 'control.sock');
        const json = async (r: Response) => ({ status: r.status, json: (await r.json()) as Record<string, unknown> });
        return {
            start: async () => {
                const server = await startControlServer({
                    socketPath,
                    engine: s.engine,
                    folderMove: (action, from, to) => s.controller.resolveMove(action, from, to),
                    driveSettings: (change) => driveSettings(change, { stateDb: s.stateDb, folder: s.controller, engine: s.engine }),
                });
                cleanups.push(() => server.stop());
            },
            driveSettings: (body: unknown) =>
                fetch('http://localhost/drive/settings', { unix: socketPath, method: 'POST', body: JSON.stringify(body) } as RequestInit).then(json),
            move: (body: unknown) =>
                fetch('http://localhost/drive/move', { unix: socketPath, method: 'POST', body: JSON.stringify(body) } as RequestInit).then(json),
        };
    };

    test('with nothing waiting, or a malformed action, the route refuses and changes nothing', async () => {
        const s = setup();
        await s.boot();
        const api = over(s);
        await api.start();
        expect(await api.move({ action: 'retry' })).toEqual({
            status: 409,
            json: { error: 'Nothing is waiting to be moved back or retried', move: null },
        });
        expect((await api.move({ action: 'replace' })).status).toBe(400);
        expect((await api.move({ action: 'finish' })).status).toBe(400); // a layout move's action: there is none
        expect((await api.move({ action: 'retry', from: 3 })).status).toBe(400);
    });

    // A relocation of the sync folder stops part way (an injected I/O error)
    const stoppedRelocation = async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir);
        let failing = true;
        await s.boot({
            moveSeams: {
                onStep: (step) => {
                    if (step === 'entry' && failing) throw new Error('EIO: i/o error');
                },
            },
        });
        const api = over(s);
        await api.start();
        const to = path.join(s.root, 'Elsewhere');
        const moved = await api.driveSettings({ syncDir: to });
        expect(moved.status).toBe(200);
        expect(moved.json.folderError).toBe('EIO: i/o error');
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).not.toBeNull();
        return { s, before, api, to, recover: () => (failing = false) };
    };

    test('a settings save naming the folder as it is stored changes nothing on disk, and saves the rest', async () => {
        const { s, api, to } = await stoppedRelocation();
        const old = snapshot(s.syncDir);
        const moved = snapshot(to);
        const res = await api.driveSettings({ syncDir: s.syncDir, notificationsEnabled: true, conflictStrategy: 'prompt' });
        expect(res.status).toBe(200);
        expect(res.json).toMatchObject({ ok: true, folderError: null });
        expect(snapshot(s.syncDir)).toEqual(old);
        expect(snapshot(to)).toEqual(moved);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).not.toBeNull();
        expect(s.stateDb.getSettings()).toMatchObject({ notificationsEnabled: true, conflictStrategy: 'prompt', syncDir: s.syncDir });
        expect(s.controller.status().move).toEqual({
            kind: 'relocation',
            from: s.syncDir,
            to,
            error: 'EIO: i/o error',
            actions: ['move-back', 'retry'],
        });
    });

    test('move back and retry must name the stopped relocation exactly; move back then restores the old folder', async () => {
        const { s, before, api, to, recover } = await stoppedRelocation();
        const current = { kind: 'relocation', from: s.syncDir, to, error: 'EIO: i/o error', actions: ['move-back', 'retry'] };
        for (const body of [{ action: 'move-back', from: to, to: s.syncDir }, { action: 'move-back' }, { action: 'retry', from: s.syncDir }]) {
            const res = await api.move(body);
            expect([body, res.status]).toEqual([body, 409]);
            expect(res.json.move).toEqual(current);
        }
        expect((await api.move({ action: 'finish', from: s.syncDir, to })).status).toBe(400); // not a relocation's action
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).not.toBeNull();

        recover();
        expect((await api.move({ action: 'move-back', from: `${s.syncDir}/`, to })).status).toBe(200);
        expect(snapshot(s.syncDir)).toEqual(before);
        expect(readdirSync(to)).toEqual([]);
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        expect(s.controller.status()).toEqual({ reason: null });
    });

    test('retry finishes the stopped relocation', async () => {
        const { s, before, api, to, recover } = await stoppedRelocation();
        recover();
        expect((await api.move({ action: 'retry', from: s.syncDir, to })).status).toBe(200);
        expect(s.stateDb.getSettings().syncDir).toBe(to);
        expect(snapshot(to)).toEqual(before);
        expect(readdirSync(s.syncDir)).toEqual([]);
    });

    test('a folder that is refused changes nothing', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        await s.boot();
        const api = over(s);
        await api.start();
        const busy = path.join(s.root, 'Documents');
        s.put(path.join(busy, 'mine.txt'), "the user's own");
        chmodSync(busy, 0o755);
        const res = await api.driveSettings({ syncDir: busy });
        expect(res.status).toBe(200);
        expect(res.json).toMatchObject({ ok: true, folderError: `Choose an empty folder, or a new one: ${busy} already holds files` });
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
    });
});

describe('The sync folder changes only over the control socket (#31)', () => {
    const over = (s: ReturnType<typeof setup>) => {
        const socketPath = path.join(s.root, 'control.sock');
        const deps = { stateDb: s.stateDb, folder: s.controller, engine: s.engine };
        const json = async (r: Response) => ({ status: r.status, json: (await r.json()) as Record<string, unknown> });
        return {
            start: async () => {
                const server = await startControlServer({ socketPath, engine: s.engine, driveSettings: (change) => driveSettings(change, deps) });
                cleanups.push(() => server.stop());
            },
            socket: (body: unknown, raw?: string) =>
                fetch('http://localhost/drive/settings', { unix: socketPath, method: 'POST', body: raw ?? JSON.stringify(body) } as RequestInit).then(json),
        };
    };

    test('the socket ignores an unchanged folder, however written, and saves the rest', async () => {
        const s = setup();
        await s.boot();
        const api = over(s);
        await api.start();
        const res = await api.socket({ syncDir: `${s.syncDir}/`, conflictStrategy: 'prompt' });
        expect(res.json).toMatchObject({ ok: true, folderError: null, vfs: { reason: null } });
        expect(s.stateDb.getSettings()).toMatchObject({ syncDir: s.syncDir, conflictStrategy: 'prompt' });
    });

    test('the socket saves the plain settings beside a folder it refuses, and moves nothing', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        await s.boot();
        const before = snapshot(s.syncDir);
        const api = over(s);
        await api.start();
        const busy = path.join(s.root, 'Documents');
        s.put(path.join(busy, 'mine.txt'), "the user's own");
        chmodSync(busy, 0o755);
        const res = await api.socket({ syncDir: busy, notificationsEnabled: true, ignorePatterns: ['*.bak'] });
        expect(res.json).toMatchObject({ ok: true, folderError: `Choose an empty folder, or a new one: ${busy} already holds files` });
        expect(s.stateDb.getSettings()).toMatchObject({ syncDir: s.syncDir, notificationsEnabled: true, ignorePatterns: ['*.bak'] });
        expect(snapshot(s.syncDir)).toEqual(before);
    });

    test('the socket relocates the folder', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        await s.boot();
        const before = snapshot(s.syncDir);
        const api = over(s);
        await api.start();
        const to = path.join(s.root, 'Elsewhere');
        const moved = await api.socket({ syncDir: to });
        expect(moved).toMatchObject({ status: 200, json: { ok: true, folderError: null } });
        expect(s.stateDb.getSettings().syncDir).toBe(to);
        expect(snapshot(to)).toEqual(before);
        expect(modeOf(to)).toBe(0o700); // made by the daemon for the user alone
        expect(await api.socket({ syncDir: `${to}/` })).toMatchObject({ json: { folderError: null } }); // unchanged
        // The virtual drive's switch is no setting
        expect((await api.socket({ virtualDriveWanted: true })).status).toBe(400);
    });

    test('the socket refuses a malformed request with 400 { error, code }', async () => {
        const s = setup();
        await s.boot();
        const api = over(s);
        await api.start();
        for (const body of [{ syncDir: 3 }, { virtualDriveWanted: false }, { theme: 'dark' }, { ignorePatterns: 3 }, [1]]) {
            const res = await api.socket(body);
            expect([body, res.status, res.json.code]).toEqual([body, 400, 'EINVAL']);
        }
        expect((await api.socket(null, 'not json')).status).toBe(400);
    });

    test('an existing folder others can write is refused, one made closed is taken, and S30 still holds', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        await s.boot();
        const before = snapshot(s.syncDir);
        const api = over(s);
        await api.start();
        const open = path.join(s.root, 'Open');
        mkdirSync(open);
        for (const mode of [0o777, 0o757, 0o707]) {
            chmodSync(open, mode);
            const res = await api.socket({ syncDir: open });
            expect([mode, res.json.folderError]).toEqual([mode, `${open} can be changed by other users; choose a folder only you can write to, or run chmod go-w on it`]);
        }
        expect(snapshot(s.syncDir)).toEqual(before);
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);

        chmodSync(open, 0o755);
        s.put(path.join(open, 'mine.txt'), "the user's own");
        expect((await api.socket({ syncDir: open })).json.folderError).toBe(`Choose an empty folder, or a new one: ${open} already holds files`);
        rmSync(path.join(open, 'mine.txt'));
        expect((await api.socket({ syncDir: open })).json.folderError).toBeNull();
        expect(s.stateDb.getSettings().syncDir).toBe(open);
    });

    test('a folder owned by another user is refused', () => {
        const s = setup();
        const me = { uid: (process.getuid?.() ?? 0) + 1, gid: process.getgid?.() ?? 0 };
        expect(unsafeFolderReason(s.root, me)).toBe(`${s.root} belongs to another user; choose a folder that you own`);
        expect(unsafeFolderReason(path.join(s.root, 'missing'), me)).toBeNull();
    });

    test('group-writable is fine in the user\'s own group (Files makes 0775), refused in any other; world-writable never (S33)', () => {
        const s = setup();
        const dir = path.join(s.root, 'Shared');
        mkdirSync(dir);
        const me = { uid: process.getuid?.() ?? 0, gid: process.getgid?.() ?? 0 };
        chmodSync(dir, 0o775);
        expect(statSync(dir).gid).toBe(me.gid);
        expect(unsafeFolderReason(dir, me)).toBeNull();
        expect(unsafeFolderReason(dir, { ...me, gid: me.gid + 1 })).toMatch(/can be changed by other users/);
        for (const mode of [0o777, 0o757, 0o707]) {
            chmodSync(dir, mode);
            expect([mode, unsafeFolderReason(dir, me)]).toEqual([mode, `${dir} can be changed by other users; choose a folder only you can write to, or run chmod go-w on it`]);
        }
        chmodSync(dir, 0o755);
        expect(unsafeFolderReason(dir, me)).toBeNull();
        // A group of the user's that is not the primary one, where the system has one
        const other = process.getgroups?.().find((g) => g !== me.gid);
        if (other !== undefined) {
            chmodSync(dir, 0o775);
            chownSync(dir, me.uid, other);
            expect(unsafeFolderReason(dir, me)).toMatch(/can be changed by other users/);
        }
    });

    test('a missing folder is made 0700, and the parents the daemon makes get the default mode', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        await s.boot();
        const api = over(s);
        await api.start();
        const parent = path.join(s.root, 'New parent');
        const to = path.join(parent, 'Drive');
        expect((await api.socket({ syncDir: to })).json.folderError).toBeNull();
        expect(modeOf(to)).toBe(0o700);
        const plain = path.join(s.root, 'plain');
        mkdirSync(plain);
        expect(modeOf(parent)).toBe(modeOf(plain));
    });

    test('a folder that appears during the hold, open to others or holding files, is refused and nothing moves (M1)', async () => {
        for (const how of ['open', 'files'] as const) {
            const s = setup();
            s.fillTree(s.syncDir);
            const { engine } = await s.boot();
            const before = snapshot(s.syncDir);
            const to = path.join(s.root, `Appears ${how}`);
            const hold = engine.holdForMove.bind(engine);
            engine.holdForMove = async (...args: Parameters<typeof hold>) => {
                await hold(...args);
                if (existsSync(to)) return; // once
                mkdirSync(to);
                chmodSync(to, how === 'open' ? 0o777 : 0o755);
                if (how === 'files') writeFileSync(path.join(to, 'mine.txt'), 'x');
            };
            const api = over(s);
            await api.start();
            const res = await api.socket({ syncDir: to });
            expect(String(res.json.folderError)).toMatch(how === 'open' ? /can be changed by other users/ : /already holds files/);
            expect(snapshot(s.syncDir)).toEqual(before);
            expect(readdirSync(to)).toEqual(how === 'open' ? [] : ['mine.txt']);
            expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
            expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        }
    });

    test('makeUserFolder gives the parents it makes the default mode and only the folder itself 0700 (M2)', () => {
        const s = setup();
        const to = path.join(s.root, 'a', 'b', 'Drive');
        expect(makeUserFolder(to)).toBe('made');
        expect(modeOf(to)).toBe(0o700);
        const plain = path.join(s.root, 'plain');
        mkdirSync(plain);
        expect(modeOf(path.join(s.root, 'a'))).toBe(modeOf(plain));
        expect(modeOf(path.join(s.root, 'a', 'b'))).toBe(modeOf(plain));
        expect(makeUserFolder(to)).toBe('existed');
    });

    test('a link to a safe folder is stored as the folder it points to (M3)', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        await s.boot();
        const real = path.join(s.root, 'Real');
        mkdirSync(real);
        chmodSync(real, 0o755);
        const link = path.join(s.root, 'Link');
        symlinkSync(real, link);
        const api = over(s);
        await api.start();
        expect((await api.socket({ syncDir: link })).json.folderError).toBeNull();
        expect(s.stateDb.getSettings().syncDir).toBe(real);
    });

    test('a link owned by another user is refused, and a dangling one is named (M3, M4)', () => {
        const s = setup();
        const real = path.join(s.root, 'Real');
        mkdirSync(real);
        chmodSync(real, 0o755);
        const link = path.join(s.root, 'Link');
        symlinkSync(real, link);
        const me = { uid: process.getuid?.() ?? 0, gid: process.getgid?.() ?? 0 };
        expect(unsafeFolderReason(link, me)).toBeNull();
        expect(unsafeFolderReason(link, { ...me, uid: me.uid + 1 })).toBe(`${link} is a link owned by another user; choose a folder that you own`);
        const dangling = path.join(s.root, 'Dangling');
        symlinkSync(path.join(s.root, 'nowhere'), dangling);
        expect(unsafeFolderReason(dangling, me)).toBe(`${dangling} is a link to a folder that doesn't exist`);
    });

    test('an empty syncDir on the socket is a 400 (EINVAL)', async () => {
        const s = setup();
        await s.boot();
        const api = over(s);
        await api.start();
        const res = await api.socket({ syncDir: '' });
        expect([res.status, res.json.code]).toEqual([400, 'EINVAL']);
    });
});
