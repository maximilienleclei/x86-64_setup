import { Database } from 'bun:sqlite';

import type { EntityResult, ProtonDriveCache } from '@protontech/drive-sdk';

const SQLITE_BUSY_TIMEOUT_MS = 5000;

export class SQLiteCache implements ProtonDriveCache<string> {
    private db: Database;

    constructor(cacheFile: string) {
        this.db = new Database(cacheFile, { create: true });
        this.db.run(`PRAGMA journal_mode = WAL`);
        this.db.run(`PRAGMA synchronous = NORMAL`);
        this.db.run(`PRAGMA busy_timeout = ${SQLITE_BUSY_TIMEOUT_MS}`);
        this.db.run('CREATE TABLE IF NOT EXISTS entities (key TEXT PRIMARY KEY, value TEXT)');
        this.db.run('CREATE TABLE IF NOT EXISTS entities_labels (label TEXT, key TEXT, UNIQUE (label, key))');
        // Local change (not in the official CLI): each write and removal finds the entity's tags by key, which the
        // (label, key) index can't serve, so without this one each read the whole table, and a crawl of 100k nodes
        // slowed down as it went. Made at the first open of an older cache file, once
        this.db.run('CREATE INDEX IF NOT EXISTS entities_labels_key ON entities_labels (key)');
    }

    async clear() {
        this.db.run('DELETE FROM entities');
        this.db.run('DELETE FROM entities_labels');
    }

    // The entity and its tags in one transaction: one commit instead of one per statement, and never an entity with
    // half its tags
    async setEntity(key: string, data: string, tags?: string[]) {
        this.db.transaction(() => {
            this.db.query('INSERT OR REPLACE INTO entities (key, value) VALUES ($key, $data)').run({ $key: key, $data: data });
            // Remove previous tags.
            this.db.query('DELETE FROM entities_labels WHERE key = $key').run({ $key: key });
            const insertQuery = this.db.query('INSERT OR REPLACE INTO entities_labels (label, key) VALUES ($tag, $key)');
            for (const tag of tags || []) {
                insertQuery.run({ $tag: tag, $key: key });
            }
        })();
    }

    async getEntity(key: string) {
        const query = this.db.query('SELECT value FROM entities WHERE key = $key');
        const result = query.get({ $key: key });
        if (!result) {
            throw Error(`Entity ${key} not found`);
        }
        // @ts-expect-error - SQLite returns unknown type.
        return result['value'];
    }

    async *iterateEntities(keys: string[]): AsyncGenerator<EntityResult<string>> {
        for (const key of keys) {
            try {
                const value = await this.getEntity(key);
                yield { key, ok: true, value };
            } catch (error) {
                yield { key, ok: false, error: `${error}` };
            }
        }
    }

    async *iterateEntitiesByTag(tag: string): AsyncGenerator<EntityResult<string>> {
        const query = this.db.query('SELECT key FROM entities_labels WHERE label = $tag');
        const result = query.all({ $tag: tag });
        // @ts-expect-error - SQLite returns unknown type.
        yield* this.iterateEntities(result.map((row) => row['key']));
    }

    async removeEntities(keys: string[]) {
        this.db.transaction(() => {
            const query1 = this.db.query('DELETE FROM entities WHERE key = $key');
            const query2 = this.db.query('DELETE FROM entities_labels WHERE key = $key');
            for (const key of keys) {
                query1.run({ $key: key });
                query2.run({ $key: key });
            }
        })();
    }
}
