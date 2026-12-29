import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import * as ignoreDefaults from '../src/sync/ignoreDefaults';
import { matchesIgnorePatterns } from '../src/sync/localWatcher';
import { ProtonDriveSyncEngine } from '../src/sync/syncEngine';
import { SyncStateDatabase } from '../src/sync/syncStateDb';
import { uploadAtOnce } from './helpers/engineOptions';
import { makeMockDrive } from './helpers/mockDrive';

// Beside a document that is open, an office app keeps a small file that says who has it open: it holds the user's name
// and often the computer's, and goes as the document is closed
describe.each([
    ['LibreOffice', '.~lock.report.odt#', 'report.odt'],
    ['Microsoft Office', '~$report.docx', 'report.docx'],
])("%s's lock files", (_app, lock, doc) => {
    let tempDir: string;
    let syncDir: string;
    let stateDb: SyncStateDatabase;
    let engine: ProtonDriveSyncEngine;
    let d: ReturnType<typeof makeMockDrive>;
    const at = (rel: string) => path.join(syncDir, rel);

    beforeEach(async () => {
        tempDir = await mkdtemp(path.join(tmpdir(), 'protondrive-locks-'));
        syncDir = path.join(tempDir, 'sync');
        await mkdir(path.join(syncDir, 'Docs'), { recursive: true });
        stateDb = new SyncStateDatabase(path.join(tempDir, 'state.sqlite'));
        stateDb.updateSettings({ syncDir, notificationsEnabled: false });
        d = makeMockDrive();
        engine = new ProtonDriveSyncEngine(d.sdk, d.eventsManager, { isLoggedIn: () => true }, stateDb, d.logger, uploadAtOnce);
        engine.availability.setPin(d.root.uid, 'pinned', false);
    });

    afterEach(async () => {
        await engine.stop();
        stateDb.close();
        await rm(tempDir, { recursive: true, force: true });
    });

    test('stay on this computer, and the document still syncs', async () => {
        await writeFile(at(`Docs/${doc}`), 'the document');
        await writeFile(at(`Docs/${lock}`), 'someone, on some computer');
        await engine.reconcileNow();
        expect(d.calls.uploads).toEqual([`Docs/${doc}`]);
        expect(await readFile(at(`Docs/${lock}`), 'utf8')).toBe('someone, on some computer');

        await rm(at(`Docs/${lock}`));
        await engine.reconcileNow();
        expect(d.calls.trashed).toEqual([]);
    });

    test('one that synced before the rule is left alone in Proton Drive, whatever happens to it here', async () => {
        const patterns = ignoreDefaults.BUILTIN_IGNORE_PATTERNS as string[];
        const now = [...patterns];
        d.add(`Docs/${doc}`, 'the document');
        d.add(`Docs/${lock}`, 'someone, on some computer');
        try {
            patterns.splice(0, patterns.length, ...now.filter((pattern) => !pattern.startsWith('.~lock') && !pattern.startsWith('~$')));
            await engine.reconcileNow(); // As the version before did
        } finally {
            patterns.splice(0, patterns.length, ...now);
        }
        expect(await readFile(at(`Docs/${lock}`), 'utf8')).toBe('someone, on some computer');
        await rm(at(`Docs/${lock}`));
        await engine.reconcileNow();
        await engine.reconcileNow();
        expect(d.calls.trashed).toEqual([]);
        expect(d.nodes.has(d.uid(`Docs/${lock}`))).toBe(true);
        expect(await readFile(at(`Docs/${doc}`), 'utf8')).toBe('the document');
    });
});

test('names that only look alike still sync', () => {
    for (const name of ['lock.odt', '.~lock', '.~lock.txt', '~report.docx', 'a~$b.docx', '$report.docx', 'notes #1.txt']) {
        expect([name, matchesIgnorePatterns(name, [])]).toEqual([name, false]);
    }
    for (const name of ['.~lock.report.odt#', 'Docs/~$report.docx', 'a/b/.~lock.x y.ods#']) {
        expect([name, matchesIgnorePatterns(name, [])]).toEqual([name, true]);
    }
});
