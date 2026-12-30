import { readFileSync } from 'node:fs';
import path from 'node:path';

// What of the sync folder is Proton Drive's at all, besides the ignore patterns, set once from the environment when the
// daemon starts. Like the built-in patterns it is not a setting: matchesIgnorePatterns applies it to every path, so a
// path outside the scope is ignored everywhere, both ways (never uploaded, never downloaded, never deleted).
//
// PROTONDRIVE_SYNC_ONLY: top-level names, comma-separated (as PROTONDRIVE_PEERS is). When set, only those names (and what they hold) sync: the sync
// folder may then be a home folder, everything else in it staying out of Proton Drive (dotfiles, app data, mounts).
//
// PROTONDRIVE_FROZEN: folder patterns, comma-separated ("*": any name at its level). An entry of such a folder syncs only
// if the cloud has it: one made here stays on this computer, with everything it holds (a game library whose list is
// fixed, while each computer adds games of its own). What an entry in the cloud holds syncs both ways as ever. Judged
// against the engine's index of the cloud; a frozen folder the index doesn't list (not listed yet) freezes nothing.
//
// PROTONDRIVE_PUBLISHABLE: those of the frozen folder patterns whose entries `proton_drive publish <path>` may send to
// Proton Drive all the same (an entry copied onto one computer); unset, none. A published entry
// (the engine keeps the list) syncs as any other, with everything it holds, ever after.
//
// PROTONDRIVE_MOUNTED: folder paths, comma-separated, each another disk mounted there (a library kept on a hard drive).
// While nothing is mounted there (the disk missing, its mount failed), the folder and what it holds are outside the
// scope: what is left at the bare mount point is not that disk's files, so nothing of it is uploaded, downloaded or
// deleted, in the cloud or here. Mounted again, it syncs as before.

export interface SyncScope {
    only: string[] | null;
    frozen: string[];
    publishable: string[];
    mounted?: string[];
}

let scope: SyncScope = { only: null, frozen: [], publishable: [], mounted: [] };
let cloudHas: ((relPath: string) => boolean) | null = null;
let published: ((relPath: string) => boolean) | null = null;
let isMounted: ((relPath: string) => boolean) | null = null;

export function configureSyncScope(
    next: SyncScope,
    lookup: ((relPath: string) => boolean) | null,
    isPublished: ((relPath: string) => boolean) | null = null,
    mountedHere: ((relPath: string) => boolean) | null = null,
): void {
    scope = {
        only: next.only ? [...next.only] : null,
        frozen: [...next.frozen],
        publishable: [...next.publishable],
        mounted: [...(next.mounted ?? [])],
    };
    cloudHas = lookup;
    published = isPublished;
    isMounted = mountedHere;
}

// The cloud index the frozen folders are judged by: the engine's, once it has one
export function setCloudLookup(lookup: ((relPath: string) => boolean) | null): void {
    cloudHas = lookup;
}

export function currentSyncScope(): SyncScope {
    return {
        only: scope.only ? [...scope.only] : null,
        frozen: [...scope.frozen],
        publishable: [...scope.publishable],
        mounted: [...(scope.mounted ?? [])],
    };
}

function nameList(raw: string | undefined, name: string): string[] | null {
    if (raw === undefined || raw.trim() === '') return null;
    const values = raw.split(',').map((v) => v.trim().replace(/^\/+|\/+$/g, ''));
    // An empty item is a typo (",," or a trailing comma): refused rather than read as less than was meant
    if (values.some((v) => v === '' || v === '.' || v.split('/').includes('..'))) {
        throw new Error(`${name} must be comma-separated names, none empty: ${JSON.stringify(raw)}`);
    }
    return values;
}

export function scopeFromEnv(env: Record<string, string | undefined> = process.env): SyncScope {
    const only = nameList(env.PROTONDRIVE_SYNC_ONLY, 'PROTONDRIVE_SYNC_ONLY');
    if (only?.some((name) => name.includes('/'))) {
        throw new Error('PROTONDRIVE_SYNC_ONLY names top-level folders: no "/" in them');
    }
    const frozen = nameList(env.PROTONDRIVE_FROZEN, 'PROTONDRIVE_FROZEN') ?? [];
    const publishable = nameList(env.PROTONDRIVE_PUBLISHABLE, 'PROTONDRIVE_PUBLISHABLE') ?? [];
    const notFrozen = publishable.filter((pattern) => !frozen.includes(pattern));
    if (notFrozen.length > 0) {
        throw new Error(`PROTONDRIVE_PUBLISHABLE names only folders of PROTONDRIVE_FROZEN, not ${notFrozen.join(', ')}`);
    }
    const mounted = nameList(env.PROTONDRIVE_MOUNTED, 'PROTONDRIVE_MOUNTED') ?? [];
    if (mounted.some((folder) => folder.split('/').includes('*'))) {
        throw new Error('PROTONDRIVE_MOUNTED names folders, not patterns: no "*" in them');
    }
    return { only, frozen, publishable, mounted };
}

// Why the sync folder can't be used with this scope (null: it can): a home folder, or a folder holding one, synced
// whole would upload all of it
export function unsafeRootReason(syncDir: string, current: SyncScope = scope, home = process.env.HOME ?? ''): string | null {
    if (current.only) return null;
    const root = path.resolve(syncDir);
    const rel = home ? path.relative(root, path.resolve(home)) : '..';
    if (rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel))) {
        return `${root} holds the home folder: set PROTONDRIVE_SYNC_ONLY to the folders of it to sync`;
    }
    return null;
}

function matchesLevel(names: string[], levels: string[]): boolean {
    return names.length === levels.length && levels.every((level, i) => level === '*' || level === names[i]);
}

function namesOf(relPath: string): string[] {
    return relPath.split(path.sep).join('/').split('/').filter(Boolean);
}

// Whether a path is outside what syncs (see above)
export function outsideSyncScope(relPath: string): boolean {
    return outsideSyncOnly(relPath) || unmountedFolderHolding(relPath) !== null || frozenEntryHolding(relPath) !== null;
}

// The folder of PROTONDRIVE_MOUNTED that holds a path (the path itself, or a folder it is in) and has nothing mounted
// there now, or null. Without a way to look (no engine yet), every one is taken for unmounted: nothing in it syncs.
export function unmountedFolderHolding(relPath: string): string | null {
    const names = namesOf(relPath);
    for (const folder of scope.mounted ?? []) {
        const levels = folder.split('/');
        if (names.length < levels.length || !levels.every((level, i) => level === names[i])) continue;
        if (isMounted === null || !isMounted(folder)) return folder;
    }
    return null;
}

// The folders of PROTONDRIVE_MOUNTED with nothing mounted there now
export function unmountedFolders(): string[] {
    return (scope.mounted ?? []).filter((folder) => isMounted === null || !isMounted(folder));
}

// The mount points of this computer, from the kernel's list (/proc/self/mountinfo, its fifth field, \ooo escapes
// undone), read at most once a second: every path the engine looks at asks
let mountPointsRead: { at: number; points: Set<string> } | null = null;
export function mountPoints(now = Date.now(), read = () => readFileSync('/proc/self/mountinfo', 'utf8')): Set<string> {
    if (mountPointsRead !== null && now - mountPointsRead.at < 1000 && now >= mountPointsRead.at) {
        return mountPointsRead.points;
    }
    let points = new Set<string>();
    try {
        points = new Set(
            read()
                .split('\n')
                .map((line) => line.split(' ')[4])
                .filter((field): field is string => field !== undefined && field !== '')
                .map((field) => field.replace(/\\([0-7]{3})/g, (_, octal: string) => String.fromCharCode(parseInt(octal, 8)))),
        );
    } catch {
        // Unreadable: nothing is taken for mounted, so nothing in a mounted folder syncs
    }
    mountPointsRead = { at: now, points };
    return points;
}

// The entry made here of a frozen folder that keeps a path on this computer (the path itself, or the entry it is in;
// the outermost one, if several), or null when no frozen folder does. A published entry keeps nothing here, nor does
// one inside a published entry (where frozen folders hold others: what it holds uploading while the cloud has the entry).
export function frozenEntryHolding(relPath: string): string | null {
    const names = namesOf(relPath);
    if (!cloudHas) return null;
    let holding: string | null = null;
    for (const pattern of scope.frozen) {
        const levels = pattern.split('/');
        if (names.length <= levels.length || !matchesLevel(names.slice(0, levels.length), levels)) continue;
        const folder = names.slice(0, levels.length).join('/');
        const entry = names.slice(0, levels.length + 1).join('/');
        if (!cloudHas(folder) || cloudHas(entry)) continue;
        if (published && names.slice(0, levels.length + 1).some((_, i) => published!(names.slice(0, i + 1).join('/')))) continue;
        if (holding === null || entry.length < holding.length) holding = entry;
    }
    return holding;
}

function isEntryOf(relPath: string, patterns: string[]): boolean {
    const names = namesOf(relPath);
    return patterns.some((pattern) => {
        const levels = pattern.split('/');
        return names.length === levels.length + 1 && matchesLevel(names.slice(0, levels.length), levels);
    });
}

// Whether a path is an entry of a frozen folder (in it, not deeper)
export function isFrozenEntry(relPath: string): boolean {
    return isEntryOf(relPath, scope.frozen);
}

// Whether a path is an entry of a publishable frozen folder: what `proton_drive publish` takes
export function isPublishableEntry(relPath: string): boolean {
    return isEntryOf(relPath, scope.publishable);
}

// Whether a path is outside the top-level folders that sync (PROTONDRIVE_SYNC_ONLY)
export function outsideSyncOnly(relPath: string): boolean {
    const names = namesOf(relPath);
    return names.length > 0 && scope.only !== null && !scope.only.includes(names[0]!);
}
