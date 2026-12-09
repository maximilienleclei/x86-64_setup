import { afterEach, describe, expect, test } from 'bun:test';
import { mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import type { Logger } from '@protontech/drive-sdk';

import { EncryptedSQLiteCache } from '../src/sdk/cache/encryptedCache';

const dirs: string[] = [];
afterEach(() => {
    while (dirs.length) rmSync(dirs.pop()!, { recursive: true, force: true });
});
const quiet = { debug() {}, info() {}, warn() {}, error() {} } as unknown as Logger;

describe('the encrypted cache', () => {
    // A daemon that read in a session saved by `proton_drive auth login` has that session's cache password from then on:
    // what it caches is encrypted with it, so the next start (which reads the same) can read it back
    test('uses the cache password the credentials have now, not the first one asked for', async () => {
        const dir = mkdtempSync(path.join(os.tmpdir(), 'pd-cache-'));
        dirs.push(dir);
        const file = path.join(dir, 'cache.sqlite');
        let password = Buffer.alloc(32, 1).toString('base64');
        const cache = new EncryptedSQLiteCache(file, async () => password, quiet);
        await cache.setEntity('before', 'x');
        password = Buffer.alloc(32, 2).toString('base64'); // the session read in has another
        await cache.setEntity('k', 'value');
        const restarted = new EncryptedSQLiteCache(file, async () => password, quiet);
        expect(await restarted.getEntity('k')).toBe('value');
    });
});
