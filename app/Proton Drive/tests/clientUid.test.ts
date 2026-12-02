import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { getOrGenerateClientUid } from '../src/sdk/clientUid';
import { DEFAULT_CLIENT_UID_PREFIX } from '../src/sdk/fileOps';

const logger = { debug() {}, info() {}, warn() {}, error() {} } as never;

describe("this machine's client UID", () => {
    let appDir: string;
    const config = () => ({ appDir, clientUidPrefix: DEFAULT_CLIENT_UID_PREFIX }) as never;
    const saved = async (clientUid: string) => writeFile(path.join(appDir, 'clientUid.json'), JSON.stringify({ clientUid }));

    beforeEach(async () => {
        appDir = await mkdtemp(path.join(tmpdir(), 'client-uid-'));
    });
    afterEach(async () => {
        await rm(appDir, { recursive: true, force: true });
    });

    test('a new machine gets one under the prefix, kept from then on', async () => {
        const uid = await getOrGenerateClientUid(config(), logger);
        expect(uid.startsWith(`${DEFAULT_CLIENT_UID_PREFIX}-`)).toBe(true);
        expect(await getOrGenerateClientUid(config(), logger)).toBe(uid);
    });

    test("a machine set up under upstream's prefix keeps its own", async () => {
        await saved('ubuntu-sync-1234');
        expect(await getOrGenerateClientUid(config(), logger)).toBe('ubuntu-sync-1234');
        expect(JSON.parse(await readFile(path.join(appDir, 'clientUid.json'), 'utf8')).clientUid).toBe('ubuntu-sync-1234');
    });

    test('one under any other prefix is replaced', async () => {
        await saved('someone-else-1234');
        expect((await getOrGenerateClientUid(config(), logger)).startsWith(`${DEFAULT_CLIENT_UID_PREFIX}-`)).toBe(true);
    });
});
