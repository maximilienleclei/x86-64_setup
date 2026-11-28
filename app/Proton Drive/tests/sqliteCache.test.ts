import { Database } from 'bun:sqlite';
import { afterEach, describe, expect, test } from 'bun:test';
import { mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { SQLiteCache } from '../src/sdk/cache/sqliteCache';

const dirs: string[] = [];
afterEach(() => {
    while (dirs.length) rmSync(dirs.pop()!, { recursive: true, force: true });
});

function cacheFile(): string {
    const dir = mkdtempSync(path.join(os.tmpdir(), 'pd-sqlite-cache-'));
    dirs.push(dir);
    return path.join(dir, 'cache.sqlite');
}

async function collect(iter: AsyncGenerator<{ key: string; ok: boolean }>): Promise<string[]> {
    const keys: string[] = [];
    for await (const result of iter) {
        if (result.ok) keys.push(result.key);
    }
    return keys.sort();
}

function plan(file: string, sql: string): string {
    const db = new Database(file);
    try {
        return (db.query(`EXPLAIN QUERY PLAN ${sql}`).all() as Array<{ detail: string }>).map((row) => row.detail).join('; ');
    } finally {
        db.close();
    }
}

describe('the SDK cache on disk', () => {
    // Each write drops the entity's old tags by key, and the labels table was indexed by (label, key) only: every write
    // read the whole table, so a crawl of 100k nodes slowed down as it went (0.1 ms a write at 2k nodes, 0.5 ms at 20k)
    test("an entity's tags are found by its key through an index, not by reading every tag", async () => {
        const file = cacheFile();
        const cache = new SQLiteCache(file);
        await cache.setEntity('a', 'x', ['volume:v']);
        const detail = plan(file, "DELETE FROM entities_labels WHERE key = 'a'");
        expect(detail).toMatch(/USING (COVERING )?INDEX/);
        expect(detail).not.toMatch(/^SCAN entities_labels$/);
    });

    test('a cache file made before the index gets it when opened, and keeps what it holds', async () => {
        const file = cacheFile();
        const old = new Database(file, { create: true });
        old.run('CREATE TABLE entities (key TEXT PRIMARY KEY, value TEXT)');
        old.run('CREATE TABLE entities_labels (label TEXT, key TEXT, UNIQUE (label, key))');
        old.run("INSERT INTO entities VALUES ('a', 'x')");
        old.run("INSERT INTO entities_labels VALUES ('volume:v', 'a')");
        old.close();
        const cache = new SQLiteCache(file);
        expect(await cache.getEntity('a')).toBe('x');
        expect(await collect(cache.iterateEntitiesByTag('volume:v'))).toEqual(['a']);
        expect(plan(file, "DELETE FROM entities_labels WHERE key = 'a'")).toMatch(/USING (COVERING )?INDEX/);
    });

    test("a write replaces the entity's tags, a removal takes them away, and both survive a restart", async () => {
        const file = cacheFile();
        const cache = new SQLiteCache(file);
        await cache.setEntity('a', 'x', ['volume:v', 'parent:p']);
        await cache.setEntity('b', 'y', ['volume:v', 'parent:p']);
        await cache.setEntity('a', 'x2', ['volume:v', 'parent:q']);
        await cache.setEntity('c', 'z', ['volume:v']);
        await cache.removeEntities(['c']);
        const restarted = new SQLiteCache(file);
        expect(await restarted.getEntity('a')).toBe('x2');
        expect(await collect(restarted.iterateEntitiesByTag('parent:p'))).toEqual(['b']);
        expect(await collect(restarted.iterateEntitiesByTag('parent:q'))).toEqual(['a']);
        expect(await collect(restarted.iterateEntitiesByTag('volume:v'))).toEqual(['a', 'b']);
        await expect(restarted.getEntity('c')).rejects.toThrow(/not found/);
    });
});
