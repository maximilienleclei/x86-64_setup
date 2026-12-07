import path from 'node:path';

// What of the sync folder is Proton Drive's at all, besides the ignore patterns, set once from the environment when the
// daemon starts. Like the built-in patterns it is not a setting: matchesIgnorePatterns applies it to every path, so a
// path outside the scope is ignored everywhere, both ways (never uploaded, never downloaded, never deleted).
//
// PROTONDRIVE_SYNC_ONLY: a JSON array of top-level names. When set, only those names (and what they hold) sync: the sync
// folder may then be a home folder, everything else in it staying out of Proton Drive (dotfiles, app data, mounts).
//
// PROTONDRIVE_FROZEN: a JSON array of folder patterns ("*": any name at its level). An entry of such a folder syncs only
// if the cloud has it: one made here stays on this computer, with everything it holds (a game library whose list is
// fixed, while each computer adds games of its own). What an entry in the cloud holds syncs both ways as ever. Judged
// against the engine's index of the cloud; a frozen folder the index doesn't list (not listed yet) freezes nothing.

export interface SyncScope {
    only: string[] | null;
    frozen: string[];
}

let scope: SyncScope = { only: null, frozen: [] };
let cloudHas: ((relPath: string) => boolean) | null = null;

export function configureSyncScope(next: SyncScope, lookup: ((relPath: string) => boolean) | null): void {
    scope = { only: next.only ? [...next.only] : null, frozen: [...next.frozen] };
    cloudHas = lookup;
}

// The cloud index the frozen folders are judged by: the engine's, once it has one
export function setCloudLookup(lookup: ((relPath: string) => boolean) | null): void {
    cloudHas = lookup;
}

export function currentSyncScope(): SyncScope {
    return { only: scope.only ? [...scope.only] : null, frozen: [...scope.frozen] };
}

function stringArray(raw: string | undefined, name: string): string[] | null {
    if (raw === undefined || raw.trim() === '') return null;
    let value: unknown;
    try {
        value = JSON.parse(raw);
    } catch {
        throw new Error(`${name} must be a JSON array of strings, not ${JSON.stringify(raw)}`);
    }
    if (!Array.isArray(value) || !value.every((v) => typeof v === 'string' && v.trim() !== '')) {
        throw new Error(`${name} must be a JSON array of non-empty strings, not ${JSON.stringify(raw)}`);
    }
    return value.map((v) => v.replace(/^\/+|\/+$/g, ''));
}

export function scopeFromEnv(env: Record<string, string | undefined> = process.env): SyncScope {
    const only = stringArray(env.PROTONDRIVE_SYNC_ONLY, 'PROTONDRIVE_SYNC_ONLY');
    if (only?.some((name) => name.includes('/'))) {
        throw new Error('PROTONDRIVE_SYNC_ONLY names top-level folders: no "/" in them');
    }
    return { only, frozen: stringArray(env.PROTONDRIVE_FROZEN, 'PROTONDRIVE_FROZEN') ?? [] };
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

// Whether a path is outside what syncs (see above)
export function outsideSyncScope(relPath: string): boolean {
    const names = relPath.split(path.sep).join('/').split('/').filter(Boolean);
    if (names.length === 0) return false;
    if (scope.only && !scope.only.includes(names[0]!)) return true;
    if (!cloudHas) return false;
    for (const pattern of scope.frozen) {
        const levels = pattern.split('/');
        if (names.length <= levels.length || !matchesLevel(names.slice(0, levels.length), levels)) continue;
        const folder = names.slice(0, levels.length).join('/');
        const entry = names.slice(0, levels.length + 1).join('/');
        if (cloudHas(folder) && !cloudHas(entry)) return true;
    }
    return false;
}
