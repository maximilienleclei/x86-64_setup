import { afterEach, describe, expect, test } from 'bun:test';
import { mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { askDaemonToSaveSession, sessionFromDaemon, tellDaemonSignedOut } from '../src/cli/daemonSession';
import { startControlServer } from '../src/daemon/controlServer';
import { Credentials } from '../src/sdk/credentials/credentials';
import type { Credentials as Snapshot, CredentialsStore } from '../src/sdk/credentials/interface';

const cleanups: Array<() => void> = [];
afterEach(() => {
    while (cleanups.length) cleanups.pop()!();
});

const logger = { debug() {}, info() {}, warn() {}, error() {} };
const session = { uid: 'u1', accessToken: 'a', refreshToken: 'r', scopes: [] } as unknown as Snapshot['session'];

// The keyring as a variable: what it holds, and what took it away
function memoryStore(): CredentialsStore & { held: Snapshot | null } {
    const store = {
        held: null as Snapshot | null,
        load: async () => store.held,
        save: async (snapshot: Snapshot) => {
            store.held = snapshot;
        },
        remove: async () => {
            store.held = null;
        },
    };
    return store;
}

function socketPathIn(): string {
    const dir = mkdtempSync(path.join(os.tmpdir(), 'pd-resave-'));
    cleanups.push(() => rmSync(dir, { recursive: true, force: true }));
    return path.join(dir, 'control.sock');
}

// The keyring lost the session while the daemon kept it in memory (KWallet rewrote its file without it): every other
// process was signed out, the backup's upload included, until the next sign-in
describe('a session the keyring lost is saved again from the daemon', () => {
    test('the daemon saves the session it holds again', async () => {
        const store = memoryStore();
        const creds = new Credentials(store, logger as never);
        await creds.setUserKeyPassword('p');
        await creds.setSessionInfo(session);
        store.held = null; // lost from the keyring
        expect(await creds.saveAgain()).toBe(true);
        const held = (store as { held: Snapshot | null }).held; // read again: the assignment above narrowed it
        expect(held?.session).toEqual(session);
        expect(held?.userKeyPassword).toBe('p');
    });

    test('a daemon signed out saves nothing', async () => {
        const store = memoryStore();
        const creds = new Credentials(store, logger as never);
        expect(await creds.saveAgain()).toBe(false);
        expect(store.held).toBeNull();
    });

    test('the control socket, never TCP, has the daemon save it', async () => {
        const socketPath = socketPathIn();
        const calls: string[] = [];
        const server = await startControlServer({
            socketPath,
            engine: {} as Parameters<typeof startControlServer>[0]['engine'],
            saveSession: async () => {
                calls.push('save');
                return { saved: true };
            },
        });
        cleanups.push(() => server.stop());
        expect(await askDaemonToSaveSession(socketPath)).toBe(true);
        expect(calls).toEqual(['save']);
        const get = await fetch('http://localhost/auth/save', { unix: socketPath, method: 'GET' } as RequestInit);
        expect(get.status).toBe(405);
    });

    test('no daemon, or one that has no session or no such route: nothing saved', async () => {
        expect(await askDaemonToSaveSession(socketPathIn())).toBe(false);
        const socketPath = socketPathIn();
        const server = await startControlServer({
            socketPath,
            engine: {} as Parameters<typeof startControlServer>[0]['engine'],
        });
        cleanups.push(() => server.stop());
        expect(await askDaemonToSaveSession(socketPath)).toBe(false); // 404: an older daemon
    });

    test('a command signed out asks the daemon, then reads the session it saved', async () => {
        let saved = false;
        let loaded = false;
        const asked: string[] = [];
        const auth = {
            isLoggedIn: () => loaded,
            loadSession: async () => {
                loaded = saved;
            },
        };
        expect(
            await sessionFromDaemon(auth, async () => {
                asked.push('ask');
                saved = true;
                return true;
            }),
        ).toBe(true);
        expect(asked).toEqual(['ask']);
        expect(auth.isLoggedIn()).toBe(true);
    });

    test('a command signed in asks nothing; one the daemon cannot help stays signed out', async () => {
        const asked: string[] = [];
        const ask = async () => {
            asked.push('ask');
            return false;
        };
        expect(await sessionFromDaemon({ isLoggedIn: () => true, loadSession: async () => {} }, ask)).toBe(false);
        expect(asked).toEqual([]);
        const loads: string[] = [];
        const out = { isLoggedIn: () => false, loadSession: async () => void loads.push('load') };
        expect(await sessionFromDaemon(out, ask)).toBe(false);
        expect([asked, loads]).toEqual([['ask'], []]);
    });

    // Or the daemon would sync on signed in, and save the session again for the next command
    test('signing out from the command line signs the running daemon out too', async () => {
        expect(await tellDaemonSignedOut(socketPathIn())).toBe(false);
        const socketPath = socketPathIn();
        const calls: string[] = [];
        let fails = false;
        const server = await startControlServer({
            socketPath,
            engine: {} as Parameters<typeof startControlServer>[0]['engine'],
            logout: async () => {
                calls.push('logout');
                if (fails) throw new Error('keyring locked');
            },
        });
        cleanups.push(() => server.stop());
        expect(await tellDaemonSignedOut(socketPath)).toBe(true);
        expect(calls).toEqual(['logout']);
        fails = true;
        await expect(tellDaemonSignedOut(socketPath)).rejects.toThrow(/didn't sign out: keyring locked/);
    });
});
