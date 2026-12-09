import { afterEach, describe, expect, mock, spyOn, test } from 'bun:test';

import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { CREDENTIALS_SERVICE, LEGACY_CREDENTIALS_SERVICE, LEGACY_PASS_CREDENTIALS_PATH, PASS_CREDENTIALS_PATH } from '../src/sdk/credentials/constants';
import { PassSessionStore } from '../src/sdk/credentials/passCredentialsStore';
import { SecretsSessionStore } from '../src/sdk/credentials/secretCredentialsStore';
import { sendActionNotification } from '../src/linux/notifications';

const logger = { debug() {}, info() {}, warn() {}, error() {} } as never;
const APP_ID = 'net.leclei.ProtonDrive';
const SESSION = { session: { uid: 'u', accessToken: 'a', refreshToken: 'r' }, userKeyPassword: 'k', cachePassword: 'c' };

// A keyring in memory: service -> value
function fakeKeyring(entries: Record<string, string> = {}, failSet = false) {
    const calls: string[] = [];
    spyOn(Bun.secrets, 'get').mockImplementation((async (o: { service: string }) => (calls.push(`get ${o.service}`), entries[o.service] ?? null)) as never);
    spyOn(Bun.secrets, 'set').mockImplementation((async (o: { service: string; value: string }) => {
        calls.push(`set ${o.service}`);
        if (failSet) throw new Error('keyring locked');
        entries[o.service] = o.value;
    }) as never);
    spyOn(Bun.secrets, 'delete').mockImplementation((async (o: { service: string }) => {
        calls.push(`delete ${o.service}`);
        return delete entries[o.service];
    }) as never);
    return { entries, calls };
}

describe('the app ID', () => {
    afterEach(() => mock.restore());

    test('names the keyring entry', () => {
        expect(CREDENTIALS_SERVICE).toBe(`${APP_ID}/drive-sdk-cli`);
        expect(LEGACY_CREDENTIALS_SERVICE).toBe('io.github.kosidhar.ProtonDrive/drive-sdk-cli');
    });

    test('the store reads, writes and deletes under that service, and signing out leaves no session under either', async () => {
        const { entries, calls } = fakeKeyring();
        const store = new SecretsSessionStore(logger);
        await store.save(SESSION as never);
        expect(Object.keys(entries)).toEqual([CREDENTIALS_SERVICE]);
        expect(await store.load()).not.toBeNull();
        await store.remove();
        expect(entries).toEqual({});
        expect(calls).toEqual([
            `set ${CREDENTIALS_SERVICE}`,
            `get ${CREDENTIALS_SERVICE}`,
            `delete ${CREDENTIALS_SERVICE}`,
            `delete ${LEGACY_CREDENTIALS_SERVICE}`,
        ]);
    });

    test("a session under upstream's app ID is moved under ours, once, with no new sign-in", async () => {
        const { entries } = fakeKeyring({ [LEGACY_CREDENTIALS_SERVICE]: JSON.stringify(SESSION) });
        const store = new SecretsSessionStore(logger);
        const loaded = await store.load();
        expect(loaded?.userKeyPassword).toBe('k');
        expect(store.location()).toEqual({ storage: 'keyring' });
        expect(Object.keys(entries)).toEqual([CREDENTIALS_SERVICE]);
        expect(JSON.parse(entries[CREDENTIALS_SERVICE]!).session.uid).toBe('u');
        // Next time it is read where it now is
        expect((await new SecretsSessionStore(logger).load())?.session.uid).toBe('u');
    });

    test('ours wins over a leftover under the old ID', async () => {
        const ours = { ...SESSION, userKeyPassword: 'new' };
        const { entries } = fakeKeyring({ [CREDENTIALS_SERVICE]: JSON.stringify(ours), [LEGACY_CREDENTIALS_SERVICE]: JSON.stringify(SESSION) });
        expect((await new SecretsSessionStore(logger).load())?.userKeyPassword).toBe('new');
        expect(Object.keys(entries).sort()).toEqual([CREDENTIALS_SERVICE, LEGACY_CREDENTIALS_SERVICE].sort());
    });

    test("the old entry stays when the new one can't be written, and the session still loads", async () => {
        const { entries } = fakeKeyring({ [LEGACY_CREDENTIALS_SERVICE]: JSON.stringify(SESSION) }, true);
        expect((await new SecretsSessionStore(logger).load())?.userKeyPassword).toBe('k');
        expect(Object.keys(entries)).toEqual([LEGACY_CREDENTIALS_SERVICE]);
    });

    test('pass: a session under the old path is moved under the new one', async () => {
        const entries: Record<string, string> = { [LEGACY_PASS_CREDENTIALS_PATH]: JSON.stringify(SESSION) };
        const run = async (args: string[], stdin?: string) => {
            const [cmd, ...rest] = args;
            const entry = rest[rest.length - 1]!;
            if (cmd === 'show') {
                return entry in entries
                    ? { stdout: entries[entry]!, stderr: '', exitCode: 0 }
                    : { stdout: '', stderr: `Error: ${entry} is not in the password store.`, exitCode: 1 };
            }
            if (cmd === 'insert') entries[entry] = stdin!;
            if (cmd === 'rm') delete entries[entry];
            return { stdout: '', stderr: '', exitCode: 0 };
        };
        const store = new PassSessionStore(logger, run);
        expect((await store.load())?.userKeyPassword).toBe('k');
        expect(Object.keys(entries)).toEqual([PASS_CREDENTIALS_PATH]);
        await store.remove();
        expect(entries).toEqual({});
    });

    test('notifications with buttons carry it as the icon by default', async () => {
        const dir = mkdtempSync(path.join(os.tmpdir(), 'appid-'));
        const script = `${dir}/fake-notify`;
        writeFileSync(script, `#!/bin/sh\nprintf '%s\\n' "$@" > "${dir}/args"\n`, { mode: 0o755 });
        await sendActionNotification({ title: 't', body: 'b', actions: [{ key: 'k', label: 'L' }], command: script });
        expect(readFileSync(`${dir}/args`, 'utf8').split('\n')).toContain(`--icon=${APP_ID}`);
        rmSync(dir, { recursive: true });
    });

    test('its icon is installed under it', () => {
        const root = path.resolve(import.meta.dir, '..');
        expect(readFileSync(path.join(root, `assets/app-icon/hicolor/scalable/apps/${APP_ID}.svg`)).length).toBeGreaterThan(0);
    });
});
