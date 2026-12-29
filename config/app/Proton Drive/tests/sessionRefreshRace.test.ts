import { afterEach, describe, expect, test } from 'bun:test';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { ApiClient } from 'proton-drive-sdk-account';

import { Credentials } from '../src/sdk/credentials/credentials';
import type { Credentials as Snapshot, CredentialsStore } from '../src/sdk/credentials/interface';
import { REFRESH_LOCK_FILE } from '../src/sdk/credentials/refreshLock';

const cleanups: Array<() => void> = [];
afterEach(() => {
    while (cleanups.length) cleanups.pop()!();
});

const logger = { debug() {}, info() {}, warn() {}, error() {} };

// The keyring as a variable, shared by the "processes" of a test as the real one is
function memoryStore(held: Snapshot | null): CredentialsStore & { held: Snapshot | null; failLoads: boolean } {
    const store = {
        held,
        failLoads: false,
        load: async () => {
            if (store.failLoads) throw new Error('keyring locked');
            return store.held;
        },
        save: async (snapshot: Snapshot) => {
            store.held = snapshot;
        },
        remove: async () => {
            store.held = null;
        },
    };
    return store;
}

function snapshot(uid: string, accessToken: string, refreshToken: string): Snapshot {
    return { userKeyPassword: 'p', session: { uid, accessToken, refreshToken } };
}

function tempDir(): string {
    const dir = mkdtempSync(path.join(os.tmpdir(), 'pd-refresh-'));
    cleanups.push(() => rmSync(dir, { recursive: true, force: true }));
    return dir;
}

// Proton as it is for this: an access token works until refreshed, a refresh token works once (it is rotated), and a
// spent one is refused with a 422, which is what signed a machine out
function fakeProton(opts: { refuses?: boolean } = {}) {
    const state = { access: 'a1', refresh: 'r0', refreshCalls: 0, generation: 0 };
    const server = Bun.serve({
        port: 0,
        async fetch(req) {
            const url = new URL(req.url);
            if (url.pathname === '/auth/v4/refresh') {
                state.refreshCalls += 1;
                const body = (await req.json()) as { RefreshToken: string };
                await Bun.sleep(50); // Long enough for another process's request to come meanwhile
                if (opts.refuses || body.RefreshToken !== state.refresh) {
                    return Response.json({ Code: 10013, Error: 'Invalid refresh token' }, { status: 422 });
                }
                state.generation += 1;
                state.access = `a${state.generation + 1}`;
                state.refresh = `r${state.generation}`;
                return Response.json({ UID: 'u1', AccessToken: state.access, RefreshToken: state.refresh });
            }
            const auth = req.headers.get('authorization');
            return auth === `Bearer ${state.access}` ? Response.json({ ok: true }) : Response.json({}, { status: 401 });
        },
    });
    cleanups.push(() => server.stop(true));
    return { state, baseUrl: `http://127.0.0.1:${server.port}` };
}

// One process of a machine: its own copy of the session, read from the keyring at its start
async function process_(store: CredentialsStore, lockDir: string, baseUrl: string) {
    const credentials = new Credentials(store, logger as never, lockDir);
    await credentials.load();
    const api = new ApiClient({ baseUrl, appVersion: 'external-drive-test@1.0.0', credentials, logger: logger as never });
    const get = async () => (await api.authenticatedRequest(`${baseUrl}/thing`, { throwHttpErrors: false })).status;
    return { credentials, get };
}

describe('two processes refreshing the session at once', () => {
    // A machine started after its access token expired: the daemon and a command run at its start (the ready
    // service's `proton_drive ls`) were both refused, both refreshed with the same refresh token, and the one refused
    // signed out, taking the session out of the keyring for every process
    test('both stay signed in, and the session is refreshed once', async () => {
        const proton = fakeProton();
        const store = memoryStore(snapshot('u1', 'a0', 'r0'));
        const lockDir = tempDir();
        const daemon = await process_(store, lockDir, proton.baseUrl);
        const command = await process_(store, lockDir, proton.baseUrl);

        expect(await Promise.all([daemon.get(), command.get()])).toEqual([200, 200]);

        expect(proton.state.refreshCalls).toBe(1);
        expect(daemon.credentials.isLoggedIn()).toBe(true);
        expect(command.credentials.isLoggedIn()).toBe(true);
        expect(store.held?.session).toEqual({ uid: 'u1', accessToken: proton.state.access, refreshToken: proton.state.refresh });
    });

    test('a process that refreshes later takes the session another process refreshed, not its spent one', async () => {
        const proton = fakeProton();
        const store = memoryStore(snapshot('u1', 'a0', 'r0'));
        const lockDir = tempDir();
        const daemon = await process_(store, lockDir, proton.baseUrl);
        const command = await process_(store, lockDir, proton.baseUrl);

        expect(await command.get()).toBe(200); // Refreshed: r0 is spent
        expect(await daemon.get()).toBe(200); // Still holds a0 and r0 in memory

        expect(proton.state.refreshCalls).toBe(1);
        expect(daemon.credentials.isLoggedIn()).toBe(true);
        expect(store.held?.session.refreshToken).toBe(proton.state.refresh);
    });

    test('a session Proton really refuses still signs out', async () => {
        const proton = fakeProton({ refuses: true });
        const store = memoryStore(snapshot('u1', 'a0', 'r0'));
        const daemon = await process_(store, tempDir(), proton.baseUrl);

        expect(await daemon.get()).toBe(401);

        expect(daemon.credentials.isLoggedIn()).toBe(false);
        expect(store.held).toBeNull();
    });

    test('a refused refresh leaves the session of a sign-in made meanwhile in the keyring', async () => {
        const proton = fakeProton({ refuses: true });
        const store = memoryStore(snapshot('u1', 'a0', 'r0'));
        const daemon = await process_(store, tempDir(), proton.baseUrl);
        store.held = snapshot('u2', 'b0', 's0'); // `proton_drive auth login` in another process

        expect(await daemon.get()).toBe(401);

        expect(daemon.credentials.isLoggedIn()).toBe(false);
        expect(store.held?.session.uid).toBe('u2');
    });

    test('a keyring that cannot be read at the refresh leaves the session held in memory to refresh with', async () => {
        const proton = fakeProton();
        const store = memoryStore(snapshot('u1', 'a0', 'r0'));
        const daemon = await process_(store, tempDir(), proton.baseUrl);
        store.failLoads = true;

        expect(await daemon.get()).toBe(200);

        expect(daemon.credentials.isLoggedIn()).toBe(true);
        expect(proton.state.refreshCalls).toBe(1);
    });

    test('a lock left by a process gone does not hold the refresh up', async () => {
        const proton = fakeProton();
        const store = memoryStore(snapshot('u1', 'a0', 'r0'));
        const lockDir = tempDir();
        const gone = Bun.spawnSync(['true']).pid; // Ended by now
        writeFileSync(path.join(lockDir, REFRESH_LOCK_FILE), JSON.stringify({ pid: gone, since: Date.now() }));
        const daemon = await process_(store, lockDir, proton.baseUrl);

        expect(await daemon.get()).toBe(200);
        expect(daemon.credentials.isLoggedIn()).toBe(true);
    });
});
