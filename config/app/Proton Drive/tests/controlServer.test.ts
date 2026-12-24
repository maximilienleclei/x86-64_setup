import { afterEach, describe, expect, spyOn, test } from 'bun:test';
import { mkdtempSync, rmSync, statSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';

import { defaultControlSocketPath, startControlServer } from '../src/daemon/controlServer';
import { ListCancelled, type ShareService } from '../src/daemon/shareService';
import { DriveOpError } from '../src/sync/driveOps';
import {
    type AvailabilityAction,
    type AvailabilityResult,
    type FilesMissingAction,
    FilesMissingRefused,
} from '../src/sync/syncEngine';

const cleanups: Array<() => void> = [];
afterEach(() => {
    while (cleanups.length) cleanups.pop()!();
});

function makeFake(rejectWith?: string) {
    // Options only when given: a call without them is exactly the one before the option existed (#296)
    const calls: Array<[string, AvailabilityAction] | [string, AvailabilityAction, { keepPinned?: boolean }]> = [];
    const driveCalls: unknown[][] = [];
    const engine = {
        calls,
        published: [] as string[],
        async publish(relPath: string) {
            this.published.push(relPath);
            if (relPath === 'Games/Overcooked/oc.exe') throw new Error(`Can't publish ${relPath}: publish Games/Overcooked`);
            return { state: 'published', message: `${relPath} is published` };
        },
        async setAvailability(relPath: string, action: AvailabilityAction, ...opts: [{ keepPinned?: boolean }?]): Promise<AvailabilityResult> {
            calls.push(opts.length === 0 ? [relPath, action] : [relPath, action, opts[0]!]);
            if (rejectWith) throw new Error(rejectWith);
            return { state: action === 'free' ? 'online-only' : 'pinned', kept: ['a.txt'], refused: null };
        },
        // The nearest indexed ancestor's state, for any path (what GET answered before it checked the path exists)
        availability: { stateOf: (relPath: string) => (relPath === 'Docs' ? ('pinned' as const) : ('online-only' as const)) },
        async availabilityOf(relPath: string) {
            if (relPath === 'typo.txt') throw new Error(`Not in Proton Drive: ${relPath}`);
            return relPath === 'Docs' ? ('pinned' as const) : ('online-only' as const);
        },
        // What is hidden from this computer, as the engine lists it (sorted by path)
        hidden: [] as Array<{ path: string; state: 'hidden' | 'hiding' }>,
        hiddenItems() {
            return this.hidden;
        },
        // A folder's children as Proton Drive has them, for Choose files (#569); each listing asked is noted
        listed: [] as string[],
        async remoteChildren(relPath: string) {
            this.listed.push(relPath);
            if (relPath === 'typo') throw new Error(`Not in Proton Drive: ${relPath}`);
            return [
                { name: 'Music', type: 'folder' as const, state: 'hidden' as const },
                { name: 'Work', type: 'folder' as const, state: 'partly' as const },
                { name: 'a.txt', type: 'file' as const, size: 3, state: 'here' as const },
            ];
        },
        // How many items are marked Always keep below the top level, and whether the top level is (#296)
        pinned: { items: 0, wholeDrive: false },
        pinnedSummary() {
            return this.pinned;
        },
        // Each call to the cut-short routes is noted
        driveCalls,
        // The files the drive's disk guard cut short (#300), and the user's choices about them
        cutShort: [
            { relPath: 'report.pdf', existing: true, size: 1200, detectedAt: 1_800_000_000_000 },
            { relPath: 'Docs/new é.bin', existing: false, size: 7, detectedAt: 1_800_000_000_500 },
        ],
        listCutShort() {
            driveCalls.push(['cut-short']);
            return this.cutShort;
        },
        async uploadCutShort(paths: string[]): Promise<void> {
            driveCalls.push(['cut-short upload', paths]);
            if (paths.includes('broken.bin')) throw new Error('database is locked');
        },
        async putBackCutShort(paths: string[]): Promise<void> {
            driveCalls.push(['cut-short restore', paths]);
            if (paths.includes('Docs/new é.bin')) throw new DriveOpError('EINVAL', 'Proton Drive has no version of Docs/new é.bin to put back');
            if (paths.includes('busy.bin')) throw new DriveOpError('EIO', 'Proton Drive is busy moving files');
        },
    };
    return engine;
}

async function start(engine = makeFake(), socketRel = 'sock-dir/control.sock') {
    const root = mkdtempSync(path.join(os.tmpdir(), 'pd-control-'));
    cleanups.push(() => rmSync(root, { recursive: true, force: true }));
    const socketPath = path.join(root, socketRel);
    const server = await startControlServer({ socketPath, engine: engine as never });
    cleanups.push(() => server.stop());
    return { root, socketPath, server, engine };
}

const call = (socketPath: string, pathAndQuery: string, init: RequestInit = {}) =>
    fetch(`http://localhost${pathAndQuery}`, { unix: socketPath, ...init } as RequestInit);

describe('control socket', () => {
    test('each request but a GET tells the status stream, once answered', async () => {
        const root = mkdtempSync(path.join(os.tmpdir(), 'pd-control-'));
        cleanups.push(() => rmSync(root, { recursive: true, force: true }));
        const socketPath = path.join(root, 'control.sock');
        let told = 0;
        const server = await startControlServer({ socketPath, engine: makeFake() as never, onChanged: () => void told++ });
        cleanups.push(() => server.stop());
        await call(socketPath, '/availability?path=Docs');
        expect(told).toBe(0);
        await call(socketPath, '/availability', { method: 'POST', body: JSON.stringify({ path: 'Docs', action: 'free' }) });
        expect(told).toBe(1);
    });

    test('POST /publish publishes the path given and answers the result; a refusal is 400 with its reason', async () => {
        const { socketPath, engine } = await start();
        let res = await call(socketPath, '/publish', { method: 'POST', body: JSON.stringify({ path: 'Games/Tekken 5.iso' }) });
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ state: 'published', message: 'Games/Tekken 5.iso is published' });
        res = await call(socketPath, '/publish', { method: 'POST', body: JSON.stringify({ path: 'Games/Overcooked/oc.exe' }) });
        expect(res.status).toBe(400);
        expect(((await res.json()) as { error: string }).error).toContain('publish Games/Overcooked');
        expect((await call(socketPath, '/publish', { method: 'POST', body: '{nope' })).status).toBe(400);
        expect((await call(socketPath, '/publish', { method: 'POST', body: JSON.stringify({ path: 3 }) })).status).toBe(400);
        expect((await call(socketPath, '/publish')).status).toBe(405);
        expect(engine.published).toEqual(['Games/Tekken 5.iso', 'Games/Overcooked/oc.exe']);
    });

    test('POST /availability forwards and returns the result', async () => {
        const { socketPath, engine } = await start();
        const res = await call(socketPath, '/availability', {
            method: 'POST',
            body: JSON.stringify({ path: 'Docs', action: 'free' }),
        });
        expect(res.status).toBe(200);
        expect(engine.calls).toEqual([['Docs', 'free']]);
        expect(await res.json()).toEqual({ state: 'online-only', kept: ['a.txt'], refused: null });
    });

    test('POST /availability forwards a keep (unhide and pin at once)', async () => {
        const { socketPath, engine } = await start();
        const res = await call(socketPath, '/availability', {
            method: 'POST',
            body: JSON.stringify({ path: 'Music', action: 'keep' }),
        });
        expect(res.status).toBe(200);
        expect(engine.calls).toEqual([['Music', 'keep']]);
    });

    test('GET /availability returns the state of a path', async () => {
        const { socketPath } = await start();
        const res = await call(socketPath, '/availability?path=Docs');
        expect(await res.json()).toEqual({ path: 'Docs', state: 'pinned' });
    });

    test('GET /availability on a path that is not in Proton Drive is 400', async () => {
        const { socketPath } = await start();
        const res = await call(socketPath, '/availability?path=typo.txt');
        expect(res.status).toBe(400);
        expect(await res.json()).toEqual({ error: 'Not in Proton Drive: typo.txt' });
    });

    test('GET /remote/size answers how big an item is in Proton Drive, and 400 for one that is not there', async () => {
        const engine = Object.assign(makeFake(), {
            async remoteSize(relPath: string) {
                if (relPath !== 'Games/Big') throw new Error(`Not in Proton Drive: ${relPath}`);
                return { size: 1234, files: 3, folders: 1 };
            },
        });
        const { socketPath } = await start(engine);
        let res = await call(socketPath, '/remote/size?path=Games/Big');
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ path: 'Games/Big', size: 1234, files: 3, folders: 1 });
        res = await call(socketPath, '/remote/size?path=typo');
        expect(res.status).toBe(400);
        expect(await res.json()).toEqual({ error: 'Not in Proton Drive: typo' });
        res = await call(socketPath, '/remote/size');
        expect(res.status).toBe(400);
    });

    test('GET /availability/hidden lists what is hidden from this computer, and nothing when nothing is', async () => {
        const { socketPath, engine } = await start();
        let res = await call(socketPath, '/availability/hidden');
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ items: [] });

        engine.hidden = [
            { path: 'Docs/Private', state: 'hiding' },
            { path: 'Music', state: 'hidden' },
        ];
        res = await call(socketPath, '/availability/hidden');
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({
            items: [
                { path: 'Docs/Private', state: 'hiding' },
                { path: 'Music', state: 'hidden' },
            ],
        });
        expect(engine.calls).toEqual([]);
    });

    test('GET /availability/hidden is GET only and changes nothing', async () => {
        const { socketPath, engine } = await start();
        for (const method of ['POST', 'PUT', 'DELETE']) {
            const res = await call(socketPath, '/availability/hidden', {
                method,
                body: JSON.stringify({ path: 'Music', action: 'unhide' }),
            });
            expect(res.status).toBe(405);
        }
        expect(engine.calls).toEqual([]);
    });

    test('GET /remote/children lists a folder as Proton Drive has it, and changes nothing', async () => {
        const { socketPath, engine } = await start();
        const res = await call(socketPath, `/remote/children?path=${encodeURIComponent('Work/é b')}`);
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({
            path: 'Work/é b',
            children: [
                { name: 'Music', type: 'folder', state: 'hidden' },
                { name: 'Work', type: 'folder', state: 'partly' },
                { name: 'a.txt', type: 'file', size: 3, state: 'here' },
            ],
        });
        expect((await call(socketPath, '/remote/children?path=')).status).toBe(200);
        expect(engine.listed).toEqual(['Work/é b', '']);
        expect(engine.calls).toEqual([]);
    });

    test('GET /remote/children on a path not in Proton Drive, or without one, is 400', async () => {
        const { socketPath } = await start();
        let res = await call(socketPath, '/remote/children?path=typo');
        expect(res.status).toBe(400);
        expect(await res.json()).toEqual({ error: 'Not in Proton Drive: typo' });
        res = await call(socketPath, '/remote/children');
        expect(res.status).toBe(400);
        expect(await res.json()).toEqual({ error: 'Missing path' });
    });

    test('GET /remote/children is GET only', async () => {
        const { socketPath, engine } = await start();
        for (const method of ['POST', 'PUT', 'DELETE']) {
            const res = await call(socketPath, '/remote/children?path=', { method });
            expect(res.status).toBe(405);
        }
        expect(engine.listed).toEqual([]);
    });

    test('socket is user-only', async () => {
        const { socketPath } = await start();
        expect(statSync(socketPath).mode & 0o777).toBe(0o600);
        expect(statSync(path.dirname(socketPath)).mode & 0o777).toBe(0o700);
    });

    test('a stale socket file is replaced', async () => {
        const root = mkdtempSync(path.join(os.tmpdir(), 'pd-control-'));
        cleanups.push(() => rmSync(root, { recursive: true, force: true }));
        const socketPath = path.join(root, 'control.sock');
        writeFileSync(socketPath, 'stale');
        const server = await startControlServer({ socketPath, engine: makeFake() as never });
        cleanups.push(() => server.stop());
        const res = await call(socketPath, '/availability?path=x');
        expect(res.status).toBe(200);
    });

    test('a stale socket left by a dead server is replaced', async () => {
        const root = mkdtempSync(path.join(os.tmpdir(), 'pd-control-'));
        cleanups.push(() => rmSync(root, { recursive: true, force: true }));
        const socketPath = path.join(root, 'control.sock');
        // Bind and exit without unlinking: a real socket file that refuses connections, as after a crash
        const made = Bun.spawnSync(['python3', '-c', 'import socket,sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])', socketPath]);
        expect(made.exitCode).toBe(0);
        expect(statSync(socketPath).isSocket()).toBe(true);
        const server = await startControlServer({ socketPath, engine: makeFake() as never });
        cleanups.push(() => server.stop());
        expect((await call(socketPath, '/availability?path=x')).status).toBe(200);
    });

    test('never replaces a socket another live server is serving', async () => {
        const first = await start(makeFake(), 'control.sock');
        await expect(startControlServer({ socketPath: first.socketPath, engine: makeFake() as never })).rejects.toThrow(
            /already running|in use/i,
        );
        const res = await call(first.socketPath, '/availability?path=Docs');
        expect(res.status).toBe(200);
    });

    test('POST /availability passes keepPinned on a free, and nothing when it is left out (#296)', async () => {
        const { socketPath, engine } = await start();
        for (const keepPinned of [true, false]) {
            const res = await call(socketPath, '/availability', {
                method: 'POST',
                body: JSON.stringify({ path: '', action: 'free', keepPinned }),
            });
            expect(res.status).toBe(200);
        }
        await call(socketPath, '/availability', { method: 'POST', body: JSON.stringify({ path: '', action: 'free' }) });
        expect(engine.calls).toEqual([
            ['', 'free', { keepPinned: true }],
            ['', 'free', { keepPinned: false }],
            ['', 'free'],
        ]);
    });

    test('keepPinned must be true or false, and goes only with a free (#296)', async () => {
        const { socketPath, engine } = await start();
        for (const body of [
            { path: '', action: 'free', keepPinned: 'yes' },
            { path: '', action: 'free', keepPinned: null },
            { path: '', action: 'free', keepPinned: 1 },
            { path: 'Docs', action: 'pin', keepPinned: true },
            { path: 'Docs', action: 'hide', keepPinned: false },
        ]) {
            const res = await call(socketPath, '/availability', { method: 'POST', body: JSON.stringify(body) });
            expect(res.status).toBe(400);
            expect(((await res.json()) as { error: string }).error).toContain('keepPinned');
        }
        expect(engine.calls).toEqual([]);
    });

    test('GET /availability/pinned answers how many items are marked Always keep, and whether the whole drive is (#296)', async () => {
        const { socketPath, engine } = await start();
        let res = await call(socketPath, '/availability/pinned');
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ items: 0, wholeDrive: false });

        engine.pinned = { items: 3, wholeDrive: true };
        res = await call(socketPath, '/availability/pinned');
        expect(await res.json()).toEqual({ items: 3, wholeDrive: true });

        // It only reads
        for (const method of ['POST', 'PUT', 'DELETE']) {
            res = await call(socketPath, '/availability/pinned', { method, body: JSON.stringify({ path: '', action: 'free' }) });
            expect(res.status).toBe(405);
        }
        expect(engine.calls).toEqual([]);
    });

    test('bad action is 400', async () => {
        const { socketPath, engine } = await start();
        const res = await call(socketPath, '/availability', {
            method: 'POST',
            body: JSON.stringify({ path: 'Docs', action: 'explode' }),
        });
        expect(res.status).toBe(400);
        expect(((await res.json()) as { error: string }).error).toContain('explode');
        expect(engine.calls).toEqual([]);
    });

    test('a setAvailability rejection is 400 with its message', async () => {
        const { socketPath } = await start(makeFake('Not in Proton Drive: nope'));
        const res = await call(socketPath, '/availability', {
            method: 'POST',
            body: JSON.stringify({ path: 'nope', action: 'pin' }),
        });
        expect(res.status).toBe(400);
        expect(await res.json()).toEqual({ error: 'Not in Proton Drive: nope' });
    });

    test('malformed body is 400 and unknown routes are 404', async () => {
        const { socketPath } = await start();
        expect((await call(socketPath, '/availability', { method: 'POST', body: '{nope' })).status).toBe(400);
        expect((await call(socketPath, '/elsewhere')).status).toBe(404);
    });
});

describe('the virtual drive\'s routes', () => {
    test('are not found, and reach nothing', async () => {
        const { socketPath, engine } = await start();
        for (const route of ['/vfs/children?path=', '/vfs/hydrate', '/vfs/rename', '/vfs/delete', '/vfs/truncate', '/vfs/writing', '/vfs/closed', '/vfs/refused', '/vfs/mount']) {
            expect([route, (await call(socketPath, route, { method: 'POST', body: '{}' })).status]).toEqual([route, 404]);
        }
        expect(engine.driveCalls).toEqual([]);
    });

    // Bun closes a connection that has been idle for 10 s by default, a pin waiting on its downloads included (and
    // server.timeout(req, 0) doesn't lift it on a Unix socket)
    test('requests are never cut short by an idle timeout', async () => {
        const serve = spyOn(Bun, 'serve');
        try {
            await start();
            expect(serve).toHaveBeenCalledTimes(1);
            expect((serve.mock.calls[0]![0] as { idleTimeout?: number }).idleTimeout).toBe(0);
        } finally {
            serve.mockRestore();
        }
    });
});

// #300: the files the drive's disk guard cut short, held from uploading until the user decides
describe('/cut-short routes', () => {
    const post = (socketPath: string, route: string, body: unknown) =>
        call(socketPath, route, { method: 'POST', body: typeof body === 'string' ? body : JSON.stringify(body) });

    test('GET /cut-short lists them', async () => {
        const { socketPath, engine } = await start();
        const res = await call(socketPath, '/cut-short');
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ items: engine.cutShort });
    });

    test('POST /cut-short/upload and /cut-short/restore pass the paths through, as they are, and answer ok', async () => {
        const { socketPath, engine } = await start();
        for (const [route, paths] of [
            ['/cut-short/upload', ['report.pdf', 'Docs/new é.bin']],
            ['/cut-short/restore', ['report.pdf']],
            ['/cut-short/upload', []],
        ] as const) {
            const res = await post(socketPath, route, { paths });
            expect(res.status).toBe(200);
            expect(await res.json()).toEqual({ ok: true });
        }
        expect(engine.driveCalls).toEqual([
            ['cut-short upload', ['report.pdf', 'Docs/new é.bin']],
            ['cut-short restore', ['report.pdf']],
            ['cut-short upload', []],
        ]);
    });

    test('a put back refused for a new file is 400 EINVAL; any other failure is 500 with its code', async () => {
        const { socketPath } = await start();
        const refused = await post(socketPath, '/cut-short/restore', { paths: ['Docs/new é.bin'] });
        expect(refused.status).toBe(400);
        expect(await refused.json()).toEqual({ error: 'Proton Drive has no version of Docs/new é.bin to put back', code: 'EINVAL' });
        const busy = await post(socketPath, '/cut-short/restore', { paths: ['busy.bin'] });
        expect(busy.status).toBe(500);
        expect(await busy.json()).toEqual({ error: 'Proton Drive is busy moving files', code: 'EIO' });
        const failed = await post(socketPath, '/cut-short/upload', { paths: ['broken.bin'] });
        expect(failed.status).toBe(500);
        expect(await failed.json()).toEqual({ error: 'database is locked', code: 'EIO' });
    });

    test('a malformed body is 400 EINVAL and reaches nothing; a wrong method is 405; an unknown route 404', async () => {
        const { socketPath, engine } = await start();
        const bad = [
            await post(socketPath, '/cut-short/upload', '{nope'),
            await post(socketPath, '/cut-short/upload', '[]'),
            await post(socketPath, '/cut-short/upload', {}),
            await post(socketPath, '/cut-short/upload', { paths: 'report.pdf' }),
            await post(socketPath, '/cut-short/upload', { paths: ['report.pdf', 7] }),
            await post(socketPath, '/cut-short/restore', { paths: null }),
            await post(socketPath, '/cut-short/restore', { path: 'report.pdf' }),
            await post(socketPath, '/cut-short/restore', { paths: [['report.pdf']] }),
        ];
        for (const res of bad) {
            expect(res.status).toBe(400);
            expect(((await res.json()) as { code: string }).code).toBe('EINVAL');
        }
        expect((await post(socketPath, '/cut-short', {})).status).toBe(405);
        expect((await call(socketPath, '/cut-short/upload')).status).toBe(405);
        expect((await call(socketPath, '/cut-short/restore')).status).toBe(405);
        expect((await call(socketPath, '/cut-short/elsewhere')).status).toBe(404);
        expect(engine.driveCalls).toEqual([]);
    });
});

describe('/share routes', () => {
    async function startWith(share?: ShareService, signedIn = true, shareLog?: (line: string) => void) {
        const root = mkdtempSync(path.join(os.tmpdir(), 'pd-control-'));
        cleanups.push(() => rmSync(root, { recursive: true, force: true }));
        const socketPath = path.join(root, 'control.sock');
        const server = await startControlServer({ socketPath, engine: makeFake() as never, share, shareSignedIn: () => signedIn, shareLog });
        cleanups.push(() => server.stop());
        return socketPath;
    }
    const service = { info: async () => ({ link: null, people: [] }) } as unknown as ShareService;

    test('/share/info answers through the control server', async () => {
        const res = await call(await startWith(service), '/share/info?path=Docs');
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ link: null, people: [] });
    });

    test("a failure is 500, and the daemon's log gets only its class", async () => {
        const lines: string[] = [];
        const failing = { info: async () => Promise.reject(new RangeError('a@b.co')) } as unknown as ShareService;
        const res = await call(await startWith(failing, true, (line) => lines.push(line)), '/share/info?path=Docs');
        expect(res.status).toBe(500);
        expect(lines).toEqual(['Sharing failed: RangeError']);
    });

    test('404 with no service wired, and 400 while signed out', async () => {
        expect((await call(await startWith(), '/share/info?path=Docs')).status).toBe(404);
        expect((await call(await startWith(service, false), '/share/info?path=Docs')).status).toBe(400);
    });

    // #257: the app gives up on a long list by closing its end of the socket; Bun then aborts the request's signal, which
    // the list is given, so the list stops asking Proton Drive for more
    test('the list hears it when the app hangs up', async () => {
        let entered!: () => void;
        const listing = new Promise<void>((resolve) => (entered = resolve));
        let given: AbortSignal | undefined;
        const waiting = {
            list: async (signal?: AbortSignal) => {
                given = signal;
                entered();
                // Waits for the abort, or gives up after a while so the server can stop
                await new Promise<void>((resolve) => {
                    signal?.addEventListener('abort', () => resolve(), { once: true });
                    setTimeout(resolve, 3000);
                });
                throw new ListCancelled();
            },
        } as unknown as ShareService;
        const socketPath = await startWith(waiting);
        // As the app asks (main.rs, control_request_at): its own socket, one request, Connection: close
        const app = net.createConnection({ path: socketPath });
        await new Promise((resolve) => app.once('connect', resolve));
        app.write('GET /share/list HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nAccept: application/json\r\n\r\n');
        await listing;
        expect(given?.aborted).toBe(false);
        const hungUpAt = performance.now();
        app.destroy();
        while (!given?.aborted && performance.now() - hungUpAt < 2000) await Bun.sleep(5);
        expect(given?.aborted).toBe(true);
    });
});

// #181: what the drive reports as its size: the account's storage, which the helper asks for now and then
describe('GET /vfs/space', () => {
    async function startWith(space?: () => Promise<{ usedSpace: number; maxSpace: number } | null>) {
        const root = mkdtempSync(path.join(os.tmpdir(), 'pd-control-'));
        cleanups.push(() => rmSync(root, { recursive: true, force: true }));
        const socketPath = path.join(root, 'control.sock');
        const server = await startControlServer({ socketPath, engine: makeFake() as never, space });
        cleanups.push(() => server.stop());
        return socketPath;
    }

    test("answers the account's storage", async () => {
        const socketPath = await startWith(async () => ({ usedSpace: 13_570_000_000, maxSpace: 510_000_000_000 }));
        const res = await call(socketPath, '/vfs/space');
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ space: { usedSpace: 13_570_000_000, maxSpace: 510_000_000_000 } });
    });

    test('null while it is not known, when it fails, or with nothing wired', async () => {
        expect(await (await call(await startWith(async () => null), '/vfs/space')).json()).toEqual({ space: null });
        const failing = await startWith(async () => {
            throw new Error('offline');
        });
        expect(await (await call(failing, '/vfs/space')).json()).toEqual({ space: null });
        expect(await (await call(await startWith(), '/vfs/space')).json()).toEqual({ space: null });
    });

    test('only GET', async () => {
        const socketPath = await startWith(async () => ({ usedSpace: 1, maxSpace: 2 }));
        expect((await call(socketPath, '/vfs/space', { method: 'POST' })).status).toBe(405);
    });
});

// S39 / #46: the user says the files missing from the folder, as they were shown (root and names), were deleted on
// purpose, so they go to the Proton Drive trash; #50: or keeps them in Proton Drive, online-only. Anything else than
// what is missing now is refused
describe('POST /sync/files-missing', () => {
    type Expected = { root: string; names: string[] };
    type Resolve = (action: FilesMissingAction, expected: Expected) => Promise<{ root: string; names: string[]; items: number }>;
    async function startWith(resolve?: Resolve) {
        const root = mkdtempSync(path.join(os.tmpdir(), 'pd-control-'));
        cleanups.push(() => rmSync(root, { recursive: true, force: true }));
        const socketPath = path.join(root, 'control.sock');
        const server = await startControlServer({ socketPath, engine: makeFake() as never, resolveFilesMissing: resolve });
        cleanups.push(() => server.stop());
        return socketPath;
    }
    const post = (socketPath: string, body: string) => call(socketPath, '/sync/files-missing', { method: 'POST', body });
    const shown = { root: '/home/u/ProtonDrive', names: ['Docs', 'Photos/p2.jpg'] };

    test('delete-in-cloud and keep-online-only each pass on what the user was shown, and answer what was done', async () => {
        const seen: Array<[FilesMissingAction, Expected]> = [];
        const socketPath = await startWith(async (action, expected) => {
            seen.push([action, expected]);
            return { root: '/home/u/ProtonDrive', names: ['Docs', 'Photos/p2.jpg'], items: 3 };
        });
        for (const action of ['delete-in-cloud', 'keep-online-only'] as const) {
            const res = await post(socketPath, JSON.stringify({ action, ...shown }));
            expect(res.status).toBe(200);
            expect(await res.json()).toEqual({ ok: true, root: '/home/u/ProtonDrive', names: ['Docs', 'Photos/p2.jpg'], items: 3 });
        }
        expect(seen).toEqual([
            ['delete-in-cloud', shown],
            ['keep-online-only', shown],
        ]);
    });

    test('with nothing missing, or something else missing than what was shown, either action is 409 with the reason', async () => {
        for (const action of ['delete-in-cloud', 'keep-online-only']) {
            for (const reason of ['Nothing is missing from /home/u/ProtonDrive', 'What is missing from /home/u/ProtonDrive has changed']) {
                const socketPath = await startWith(async () => {
                    throw new FilesMissingRefused(reason);
                });
                const res = await post(socketPath, JSON.stringify({ action, ...shown }));
                expect({ action, status: res.status }).toEqual({ action, status: 409 });
                expect(await res.json()).toEqual({ error: reason, code: 'EEXIST' });
            }
        }
    });

    test('anything but {action: "delete-in-cloud" | "keep-online-only", root, names} is 400 and does nothing; only POST', async () => {
        let calls = 0;
        const socketPath = await startWith(async () => {
            calls++;
            return { root: '/r', names: [], items: 0 };
        });
        const { root, names } = shown;
        const bodies = ['{}', '{"action":"keep"}', 'not json', '[]', JSON.stringify({ action: 'trash', root, names })];
        for (const action of ['delete-in-cloud', 'keep-online-only']) {
            bodies.push(
                JSON.stringify({ action }), // what the app sent before #46: it names nothing
                JSON.stringify({ action, names }),
                JSON.stringify({ action, root }),
                JSON.stringify({ action, root: '', names }),
                JSON.stringify({ action, root, names: [] }),
                JSON.stringify({ action, root, names: 'Docs' }),
                JSON.stringify({ action, root, names: ['Docs', 3] }),
                JSON.stringify({ action, root, names: [''] }),
            );
        }
        for (const body of bodies) {
            expect({ body, status: (await post(socketPath, body)).status }).toEqual({ body, status: 400 });
        }
        expect((await call(socketPath, '/sync/files-missing')).status).toBe(405);
        expect(calls).toBe(0);
        expect((await post(await startWith(), JSON.stringify({ action: 'keep-online-only', ...shown }))).status).toBe(404);
    });
});

describe('defaultControlSocketPath', () => {
    test('uses XDG_RUNTIME_DIR when set, else a per-uid tmp dir', () => {
        const saved = process.env.XDG_RUNTIME_DIR;
        try {
            process.env.XDG_RUNTIME_DIR = '/run/user/1234';
            expect(defaultControlSocketPath()).toBe('/run/user/1234/protondrive/control.sock');
            delete process.env.XDG_RUNTIME_DIR;
            const uid = process.getuid?.() ?? 'user';
            expect(defaultControlSocketPath()).toBe(path.join(os.tmpdir(), `protondrive-${uid}`, 'control.sock'));
        } finally {
            if (saved === undefined) delete process.env.XDG_RUNTIME_DIR;
            else process.env.XDG_RUNTIME_DIR = saved;
        }
    });
});

// #35: the user's choice when signed in to another account than the records are of
describe('POST /account/start-fresh', () => {
    async function startWith(startFresh?: () => Promise<void>) {
        const root = mkdtempSync(path.join(os.tmpdir(), 'pd-control-'));
        cleanups.push(() => rmSync(root, { recursive: true, force: true }));
        const socketPath = path.join(root, 'control.sock');
        const server = await startControlServer({ socketPath, engine: makeFake() as never, startFresh });
        cleanups.push(() => server.stop());
        return socketPath;
    }

    test('starts fresh, and says why when it can not', async () => {
        let started = 0;
        const ok = await startWith(async () => void (started += 1));
        expect((await call(ok, '/account/start-fresh', { method: 'POST', body: '{}' })).status).toBe(200);
        expect(started).toBe(1);
        expect((await call(ok, '/account/start-fresh')).status).toBe(405);
        const refused = await startWith(async () => {
            throw new Error('The files on this computer are synced with the same Proton account');
        });
        const res = await call(refused, '/account/start-fresh', { method: 'POST', body: '{}' });
        expect(res.status).toBe(409);
        expect(((await res.json()) as { error: string }).error).toContain('same Proton account');
        expect((await call(await startWith(), '/account/start-fresh', { method: 'POST', body: '{}' })).status).toBe(404);
    });
});
