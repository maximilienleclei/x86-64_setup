import { afterEach, describe, expect, test } from 'bun:test';
import { mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { tellDaemonSignedIn } from '../src/cli/daemonSession';
import { startControlServer } from '../src/daemon/controlServer';
import { sessionReloader } from '../src/daemon/sessionReload';

// A session as the keyring holds it, and what the daemon has of it in memory
function fakeAuth(saved: { uid: string } | null) {
    const store = { saved };
    let loaded: { uid: string } | null = null;
    return {
        store,
        auth: {
            isLoggedIn: () => loaded !== null,
            loadSession: async () => {
                if (store.saved) loaded = { ...store.saved };
            },
        },
        sessionId: () => loaded?.uid,
    };
}

describe('the daemon picks up a session saved by another process', () => {
    test('a daemon signed out starts syncing once a sign-in saved a session', async () => {
        const f = fakeAuth(null);
        const started: string[] = [];
        const reload = sessionReloader({ ...f, startSignedIn: async () => void started.push(f.sessionId()!) });
        expect(await reload()).toEqual({ loggedIn: false });
        expect(started).toEqual([]);
        f.store.saved = { uid: 's1' }; // `proton_drive auth login` in another process
        expect(await reload()).toEqual({ loggedIn: true });
        expect(started).toEqual(['s1']);
    });

    test('the same session again changes nothing; a new one starts the engine again with it', async () => {
        const f = fakeAuth({ uid: 's1' });
        await f.auth.loadSession();
        const started: string[] = [];
        const reload = sessionReloader({ ...f, startSignedIn: async () => void started.push(f.sessionId()!) });
        expect(await reload()).toEqual({ loggedIn: true });
        expect(started).toEqual([]);
        f.store.saved = { uid: 's2' }; // signed in again, maybe to another account (#35): checked afresh at the start
        expect(await reload()).toEqual({ loggedIn: true });
        expect(started).toEqual(['s2']);
    });

    test('two reloads at once start the engine once', async () => {
        const f = fakeAuth({ uid: 's1' });
        let starts = 0;
        const reload = sessionReloader({
            ...f,
            startSignedIn: async () => {
                starts++;
                await new Promise((r) => setTimeout(r, 20));
            },
        });
        await Promise.all([reload(), reload()]);
        expect(starts).toBe(1);
    });
});

describe('`proton_drive auth login` tells a running daemon', () => {
    const cleanups: Array<() => void> = [];
    afterEach(() => {
        while (cleanups.length) cleanups.pop()!();
    });
    const tempSocket = () => {
        const dir = mkdtempSync(path.join(os.tmpdir(), 'pd-reload-'));
        cleanups.push(() => rmSync(dir, { recursive: true, force: true }));
        return path.join(dir, 'control.sock');
    };

    test('a daemon that reads the session in answers signed in', async () => {
        const socketPath = tempSocket();
        let reloads = 0;
        const server = await startControlServer({
            socketPath,
            engine: {} as Parameters<typeof startControlServer>[0]['engine'],
            reloadSession: async () => {
                reloads++;
                return { loggedIn: true };
            },
        });
        cleanups.push(() => server.stop());
        expect(await tellDaemonSignedIn(socketPath)).toEqual({ told: true, loggedIn: true });
        expect(reloads).toBe(1);
    });

    test('no daemon running: nothing to tell', async () => {
        expect(await tellDaemonSignedIn(tempSocket())).toEqual({ told: false, reason: 'not-running' });
    });

    test('a daemon without the route (an older one) is told to restart', async () => {
        const socketPath = tempSocket();
        const server = await startControlServer({ socketPath, engine: {} as Parameters<typeof startControlServer>[0]['engine'] });
        cleanups.push(() => server.stop());
        const result = await tellDaemonSignedIn(socketPath);
        expect(result.told).toBe(false);
        expect(result).toMatchObject({ reason: expect.stringContaining('404') });
    });
});
