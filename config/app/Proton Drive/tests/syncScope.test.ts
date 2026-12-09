import { afterEach, describe, expect, test } from 'bun:test';
import os from 'node:os';

import { matchesIgnorePatterns } from '../src/sync/localWatcher';
import { configureSyncScope, outsideSyncScope, scopeFromEnv, unsafeRootReason } from '../src/sync/syncScope';

afterEach(() => configureSyncScope({ only: null, frozen: [] }, null));

const LIBRARY = ['consume/play/digital/content', 'consume/play/digital/content/*'];
const CLOUD = new Set([
    'consume/play/digital/content',
    'consume/play/digital/content/19851120 Windows',
    'consume/play/digital/content/19851120 Windows/Half-Life',
]);

describe('the sync scope', () => {
    test('without one, everything is in it', () => {
        expect(outsideSyncScope('.config/x')).toBe(false);
        expect(matchesIgnorePatterns('app/Steam', [])).toBe(false);
    });

    test('an allow list leaves out every other top-level name, and what is in it', () => {
        configureSyncScope({ only: ['consume', 'exist', 'produce'], frozen: [] }, null);
        for (const p of ['.config', '.config/kdeglobals', 'app/Steam/x', 'mnt', 'Downloads/a.iso', '.bash_history']) {
            expect([p, matchesIgnorePatterns(p, [])]).toEqual([p, true]);
        }
        for (const p of ['consume', 'consume/watch/x.mkv', 'exist/a', 'produce/x86-64_setup/README.md']) {
            expect([p, matchesIgnorePatterns(p, [])]).toEqual([p, false]);
        }
        // A name that only starts like an allowed one is another name
        expect(matchesIgnorePatterns('consumed/x', [])).toBe(true);
    });

    test('in a frozen folder, only the entries the cloud has sync; a new one stays local, with all it holds', () => {
        configureSyncScope({ only: null, frozen: LIBRARY }, (relPath) => CLOUD.has(relPath));
        const windows = 'consume/play/digital/content/19851120 Windows';
        expect(outsideSyncScope(`${windows}/Half-Life`)).toBe(false);
        expect(outsideSyncScope(`${windows}/Half-Life/hl.exe`)).toBe(false); // What a game in the cloud holds syncs both ways
        expect(outsideSyncScope(`${windows}/Overcooked`)).toBe(true);
        expect(outsideSyncScope(`${windows}/Overcooked/Overcooked.exe`)).toBe(true);
        expect(outsideSyncScope('consume/play/digital/content/20250605 New Platform')).toBe(true); // A new platform folder too
        expect(outsideSyncScope('consume/play/digital/content/20250605 New Platform/Game')).toBe(true);
        expect(outsideSyncScope(windows)).toBe(false);
        expect(outsideSyncScope('consume/play/digital/content')).toBe(false);
        expect(outsideSyncScope('consume/play/digital/games.tsv')).toBe(false);
    });

    test('a frozen folder the cloud index lacks (not listed yet) freezes nothing: the cloud is not known', () => {
        configureSyncScope({ only: null, frozen: LIBRARY }, () => false);
        expect(outsideSyncScope('consume/play/digital/content/19851120 Windows/Overcooked')).toBe(false);
    });

    test('without the cloud index (not the engine), nothing is frozen', () => {
        configureSyncScope({ only: null, frozen: LIBRARY }, null);
        expect(outsideSyncScope('consume/play/digital/content/19851120 Windows/Overcooked')).toBe(false);
    });

    test('read from the environment, refusing a malformed value rather than syncing more than asked', () => {
        expect(scopeFromEnv({})).toEqual({ only: null, frozen: [] });
        expect(
            scopeFromEnv({ PROTONDRIVE_SYNC_ONLY: 'consume, produce', PROTONDRIVE_FROZEN: LIBRARY.join(',') }),
        ).toEqual({ only: ['consume', 'produce'], frozen: LIBRARY });
        expect(() => scopeFromEnv({ PROTONDRIVE_SYNC_ONLY: 'consume,,produce' })).toThrow();
        expect(() => scopeFromEnv({ PROTONDRIVE_SYNC_ONLY: 'consume,' })).toThrow();
        expect(() => scopeFromEnv({ PROTONDRIVE_SYNC_ONLY: 'a/b' })).toThrow();
        expect(() => scopeFromEnv({ PROTONDRIVE_FROZEN: 'a/../b' })).toThrow();
    });

    test('the home folder (or a folder holding it) is refused as the sync folder without an allow list', () => {
        const home = os.homedir();
        expect(unsafeRootReason(home, { only: null, frozen: [] }, home)).toContain('PROTONDRIVE_SYNC_ONLY');
        expect(unsafeRootReason('/', { only: null, frozen: [] }, home)).toContain('PROTONDRIVE_SYNC_ONLY');
        expect(unsafeRootReason(home, { only: ['consume'], frozen: [] }, home)).toBeNull();
        expect(unsafeRootReason(`${home}/ProtonDrive`, { only: null, frozen: [] }, home)).toBeNull();
    });
});
