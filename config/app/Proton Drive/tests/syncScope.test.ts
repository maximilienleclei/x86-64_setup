import { afterEach, describe, expect, test } from 'bun:test';
import os from 'node:os';

import { matchesIgnorePatterns } from '../src/sync/localWatcher';
import {
    configureSyncScope,
    frozenEntryHolding,
    isFrozenEntry,
    isPublishableEntry,
    mountPoints,
    outsideSyncScope,
    scopeFromEnv,
    unmountedFolderHolding,
    unmountedFolders,
    unsafeRootReason,
} from '../src/sync/syncScope';

afterEach(() => configureSyncScope({ only: null, frozen: [], publishable: [] }, null));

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
        configureSyncScope({ only: ['consume', 'exist', 'produce'], frozen: [], publishable: [] }, null);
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
        configureSyncScope({ only: null, frozen: LIBRARY, publishable: [] }, (relPath) => CLOUD.has(relPath));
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

    test('a published entry of a frozen folder syncs, with all it holds; its siblings stay frozen', () => {
        const content = 'consume/play/digital/content';
        const windows = `${content}/19851120 Windows`;
        const published = new Set([`${windows}/Overcooked`, `${content}/20250605 New Platform`, `${windows}/Portal/save.dat`]);
        configureSyncScope({ only: null, frozen: LIBRARY, publishable: [] }, (relPath) => CLOUD.has(relPath), (relPath) => published.has(relPath));
        expect(outsideSyncScope(`${windows}/Overcooked`)).toBe(false);
        expect(outsideSyncScope(`${windows}/Overcooked/data/level1.bin`)).toBe(false);
        expect(outsideSyncScope(`${windows}/Overcooked 2`)).toBe(true); // A sibling, even one named like it
        expect(outsideSyncScope(`${content}/20250605 New Platform`)).toBe(false);
        expect(outsideSyncScope(`${content}/20250605 New Platform/Game/g.rom`)).toBe(false);
        expect(outsideSyncScope(`${content}/20250606 Other Platform`)).toBe(true);
        // A deeper path published (never by publish itself) unfreezes nothing: not the entry it is in, nor itself
        expect(outsideSyncScope(`${windows}/Portal`)).toBe(true);
        expect(outsideSyncScope(`${windows}/Portal/save.dat`)).toBe(true);
        expect(frozenEntryHolding(`${windows}/Portal/save.dat`)).toBe(`${windows}/Portal`);
        expect(frozenEntryHolding(`${content}/20250606 Other Platform/Game`)).toBe(`${content}/20250606 Other Platform`);
        expect(frozenEntryHolding(`${windows}/Overcooked/x`)).toBeNull();
    });

    // Not the game library's case (its platform folders aren't publishable), but any scope's whose publishable folders
    // hold frozen ones: what the published entry holds stays in while it uploads, the cloud having its folder by then
    test('a frozen folder inside a published entry freezes nothing, even once the cloud has it (mid-upload)', () => {
        const platform = 'consume/play/digital/content/20250605 New Platform';
        const cloud = new Set([...CLOUD, platform]);
        configureSyncScope({ only: null, frozen: LIBRARY, publishable: [] }, (relPath) => cloud.has(relPath), (relPath) => relPath === platform);
        expect(outsideSyncScope(`${platform}/Game`)).toBe(false);
        expect(outsideSyncScope(`${platform}/Game/g.rom`)).toBe(false);
    });

    test('only a direct entry of a frozen folder is one, and of a publishable one is one to publish', () => {
        configureSyncScope({ only: null, frozen: LIBRARY, publishable: [LIBRARY[1]!] }, (relPath) => CLOUD.has(relPath));
        const content = 'consume/play/digital/content';
        expect(isFrozenEntry(`${content}/19851120 Windows/Overcooked`)).toBe(true);
        expect(isFrozenEntry(`${content}/20250605 New Platform`)).toBe(true);
        expect(isFrozenEntry(`${content}/19851120 Windows/Overcooked/oc.exe`)).toBe(false);
        expect(isFrozenEntry(content)).toBe(false);
        expect(isFrozenEntry('consume/play/digital/games.tsv')).toBe(false);
        expect(isPublishableEntry(`${content}/19851120 Windows/Overcooked`)).toBe(true);
        expect(isPublishableEntry(`${content}/20250605 New Platform`)).toBe(false); // Frozen, not publishable
        expect(isPublishableEntry(`${content}/19851120 Windows/Overcooked/oc.exe`)).toBe(false);
        configureSyncScope({ only: null, frozen: LIBRARY, publishable: [] }, (relPath) => CLOUD.has(relPath));
        expect(isPublishableEntry(`${content}/19851120 Windows/Overcooked`)).toBe(false); // None set: none
    });

    test('a frozen folder the cloud index lacks (not listed yet) freezes nothing: the cloud is not known', () => {
        configureSyncScope({ only: null, frozen: LIBRARY, publishable: [] }, () => false);
        expect(outsideSyncScope('consume/play/digital/content/19851120 Windows/Overcooked')).toBe(false);
    });

    test('without the cloud index (not the engine), nothing is frozen', () => {
        configureSyncScope({ only: null, frozen: LIBRARY, publishable: [] }, null);
        expect(outsideSyncScope('consume/play/digital/content/19851120 Windows/Overcooked')).toBe(false);
    });

    test('read from the environment, refusing a malformed value rather than syncing more than asked', () => {
        expect(scopeFromEnv({})).toEqual({ only: null, frozen: [], publishable: [], mounted: [] });
        expect(
            scopeFromEnv({ PROTONDRIVE_SYNC_ONLY: 'consume, produce', PROTONDRIVE_FROZEN: LIBRARY.join(',') }),
        ).toEqual({ only: ['consume', 'produce'], frozen: LIBRARY, publishable: [], mounted: [] });
        expect(() => scopeFromEnv({ PROTONDRIVE_SYNC_ONLY: 'consume,,produce' })).toThrow();
        expect(() => scopeFromEnv({ PROTONDRIVE_SYNC_ONLY: 'consume,' })).toThrow();
        expect(() => scopeFromEnv({ PROTONDRIVE_SYNC_ONLY: 'a/b' })).toThrow();
        expect(() => scopeFromEnv({ PROTONDRIVE_FROZEN: 'a/../b' })).toThrow();
    });

    test('the publishable folders are read from the environment, each one a frozen folder', () => {
        const frozen = LIBRARY.join(',');
        expect(scopeFromEnv({ PROTONDRIVE_FROZEN: frozen, PROTONDRIVE_PUBLISHABLE: ` ${LIBRARY[1]}` }).publishable).toEqual([LIBRARY[1]!]);
        expect(scopeFromEnv({ PROTONDRIVE_FROZEN: frozen, PROTONDRIVE_PUBLISHABLE: '' }).publishable).toEqual([]);
        expect(() => scopeFromEnv({ PROTONDRIVE_FROZEN: frozen, PROTONDRIVE_PUBLISHABLE: 'consume/play' })).toThrow('PROTONDRIVE_FROZEN');
        expect(() => scopeFromEnv({ PROTONDRIVE_PUBLISHABLE: LIBRARY[1] })).toThrow('PROTONDRIVE_FROZEN');
        expect(() => scopeFromEnv({ PROTONDRIVE_FROZEN: frozen, PROTONDRIVE_PUBLISHABLE: `${LIBRARY[1]},` })).toThrow();
    });

    test('the home folder (or a folder holding it) is refused as the sync folder without an allow list', () => {
        const home = os.homedir();
        expect(unsafeRootReason(home, { only: null, frozen: [], publishable: [] }, home)).toContain('PROTONDRIVE_SYNC_ONLY');
        expect(unsafeRootReason('/', { only: null, frozen: [], publishable: [] }, home)).toContain('PROTONDRIVE_SYNC_ONLY');
        expect(unsafeRootReason(home, { only: ['consume'], frozen: [], publishable: [] }, home)).toBeNull();
        expect(unsafeRootReason(`${home}/ProtonDrive`, { only: null, frozen: [], publishable: [] }, home)).toBeNull();
    });
});

describe('folders another disk is mounted at (PROTONDRIVE_MOUNTED)', () => {
    const MUSIC = 'consume/listen/content';

    test('read from the environment: folder paths, never patterns', () => {
        expect(scopeFromEnv({ PROTONDRIVE_MOUNTED: `${MUSIC}/,consume/x` }).mounted).toEqual([MUSIC, 'consume/x']);
        expect(scopeFromEnv({}).mounted).toEqual([]);
        expect(() => scopeFromEnv({ PROTONDRIVE_MOUNTED: 'consume/*' })).toThrow('not patterns');
        expect(() => scopeFromEnv({ PROTONDRIVE_MOUNTED: `${MUSIC},` })).toThrow('none empty');
    });

    test('mounted, the folder syncs as any other', () => {
        configureSyncScope({ only: ['consume'], frozen: [], publishable: [], mounted: [MUSIC] }, null, null, () => true);
        expect(outsideSyncScope(MUSIC)).toBe(false);
        expect(outsideSyncScope(`${MUSIC}/Artist/Album/01 - a.flac`)).toBe(false);
        expect(unmountedFolders()).toEqual([]);
    });

    test('with nothing mounted, the folder and all it holds are outside; its siblings and parents are not', () => {
        configureSyncScope({ only: ['consume'], frozen: [], publishable: [], mounted: [MUSIC] }, null, null, () => false);
        expect(outsideSyncScope(MUSIC)).toBe(true);
        expect(matchesIgnorePatterns(`${MUSIC}/Artist/Album/01 - a.flac`, [])).toBe(true);
        expect(unmountedFolderHolding(`${MUSIC}/Artist`)).toBe(MUSIC);
        expect(outsideSyncScope('consume/listen')).toBe(false);
        expect(outsideSyncScope('consume/listen/contents/x')).toBe(false); // Another name that only starts like it
        expect(outsideSyncScope('consume/watch/x.mkv')).toBe(false);
        expect(unmountedFolders()).toEqual([MUSIC]);
    });

    test('no way to look (no engine): taken for unmounted', () => {
        configureSyncScope({ only: ['consume'], frozen: [], publishable: [], mounted: [MUSIC] }, null);
        expect(outsideSyncScope(`${MUSIC}/a.flac`)).toBe(true);
    });

    test("the kernel's mount list: each mount point, its escapes undone, read again after a second", () => {
        const list = [
            '22 1 0:21 / / rw,relatime shared:1 - btrfs /dev/nvme0n1p2 rw',
            `98 22 8:17 /listen#content /home/user/consume/listen/content rw,noatime shared:40 - ext4 /dev/sda1 rw`,
            '99 22 8:18 / /home/user/mnt/My\\040Disk rw shared:41 - ext4 /dev/sdb1 rw',
            '',
        ].join('\n');
        const points = mountPoints(1_000_000, () => list);
        expect([...points].sort()).toEqual(['/', '/home/user/consume/listen/content', '/home/user/mnt/My Disk']);
        expect(mountPoints(1_000_500, () => '')).toBe(points); // Within a second: the list read already
        expect(mountPoints(1_002_000, () => '30 1 0:1 / /other rw - tmpfs t rw\n')).toEqual(new Set(['/other']));
        expect(mountPoints(1_004_000, () => { throw new Error('unreadable'); })).toEqual(new Set());
    });
});

