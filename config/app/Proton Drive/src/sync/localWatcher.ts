import { existsSync, watch, type FSWatcher } from 'node:fs';
import { lstat, readdir, realpath } from 'node:fs/promises';
import path from 'node:path';

import { BUILTIN_IGNORE_PATTERNS } from './ignoreDefaults';
import { outsideSyncScope } from './syncScope';

export type LocalFileChangeEvent = {
    relPath: string;
    fullPath: string;
    eventType: 'change' | 'rename';
};

// An ignore pattern as a plain glob, as in .gitignore: Bun.Glob would take a leading ! as negating the whole pattern and
// parentheses as extglobs (!(x), @(a|b), +(…), *(…)), which can match nearly anything, so no check of what a pattern
// hides could hold (#147). Those characters are taken literally instead; one the user escaped already is left as written.
function plainGlob(pattern: string): string {
    let out = '';
    let escaped = false; // the character before was an unescaped backslash
    for (const [i, c] of [...pattern].entries()) {
        if (!escaped && (c === '(' || c === ')' || (c === '!' && i === 0))) {
            out += `\\${c}`;
        } else {
            out += c;
        }
        escaped = !escaped && c === '\\';
    }
    return out;
}

// Whether a path is ignored: by the user's patterns, or by the app's own built-in ones, which always apply (they are not
// settings; see BUILTIN_IGNORE_PATTERNS). Every reader of the ignore list goes through this.
export function matchesIgnorePatterns(relPath: string, patterns: readonly string[]): boolean {
    // Outside the sync scope (syncScope.ts) is ignored as a built-in pattern is: always, whatever the user's list says
    return matchesPatternList(relPath, patterns) || matchesPatternList(relPath, BUILTIN_IGNORE_PATTERNS) || outsideSyncScope(relPath);
}

// Whether a path matches the patterns given, and no others: what the settings rules judge the user's list by
export function matchesPatternList(relPath: string, patterns: readonly string[]): boolean {
    const normalized = relPath.split(path.sep).join('/');
    if (!normalized || normalized === '.') {
        return false;
    }

    const segments = normalized.split('/');
    const baseName = segments[segments.length - 1]!;
    if (baseName.startsWith('.proton-drive-tmp-')) {
        return true;
    }

    for (const pattern of patterns) {
        // A trailing slash is as in .gitignore: build/ is a folder named build, so it matches as build does
        const trimmed = pattern.trim().replace(/(?<!\\)\/+$/, '');
        if (!trimmed) {
            continue;
        }
        if (trimmed === baseName || trimmed === normalized) {
            return true;
        }
        if (segments.includes(trimmed.replace(/\/\*\*$/, ''))) {
            return true;
        }
        const glob = new Bun.Glob(plainGlob(trimmed));
        if (glob.match(normalized) || glob.match(baseName)) {
            return true;
        }
    }

    return false;
}

// Items hidden from this computer: their folders are watched all the same (hiding removed what they held, so there is
// little to watch), for a file made in one here, which the engine looks at to show the item again. Never reported as a
// change, which shouldIgnore keeps them from being.
export type HiddenItems = {
    // Whether a path is hidden, and ignored for that alone (not by an ignore pattern, nor outside the sync scope)
    isHidden: (relPath: string) => boolean;
    // A regular file there, as the watcher saw it (made, changed or moved there), or found at start
    onFileMade: (event: LocalFileChangeEvent) => void | Promise<void>;
};

// The computer's limits on watching, each for all of a user's programs together: the kernel setting that raises it
const WATCH_LIMITS: Record<string, string> = {
    EMFILE: 'fs.inotify.max_user_instances',
    ENOSPC: 'fs.inotify.max_user_watches',
};

export class LocalFolderWatcher {
    private watchers = new Map<string, FSWatcher>();
    // Folders that couldn't be watched, nor so anything in them, with the error's code: tried again by watchMissing
    private missing = new Map<string, string>();
    // The codes said in the log already, each once while a folder still can't be watched for it
    private missingSaid = new Set<string>();
    // While watchMissing tries again: a folder failing again is no new loss (see noteWatchLost)
    private retrying = false;
    // How a folder is watched: a test's stands in for running out of watches
    private open: typeof watch = watch;
    private debounceTimers = new Map<string, ReturnType<typeof setTimeout>>();
    private suppressedPaths = new Map<string, number>();
    private renamedPaths = new Set<string>();
    private reportablePaths = new Set<string>();
    private hiddenPaths = new Set<string>();
    private running = false;
    // The first folder still here that couldn't be watched, or whose watch broke, since takeWatchLost last answered:
    // its changes may go unseen until a full pass (see the engine's reconcileOnTimer). Null: none
    watchLost: string | null = null;

    constructor(
        private readonly getRootDir: () => string,
        // Paths whose changes are never reported and whose folders are not watched (ignore patterns, hidden items)
        private readonly shouldIgnore: (relPath: string) => boolean,
        private readonly onLocalChange: (event: LocalFileChangeEvent) => void | Promise<void>,
        private readonly debounceMs = 450,
        // Hidden items (see HiddenItems): watched, though shouldIgnore keeps their changes from being reported
        private readonly hidden: HiddenItems | null = null,
        private readonly logger: { warn(message: string): void } | null = null,
    ) {}

    // A folder whose watch couldn't be made or broke, while it is still here (one that went away meanwhile is no loss)
    private noteWatchLost(dirPath: string): void {
        if (this.running && !this.retrying && this.watchLost === null && existsSync(dirPath)) {
            this.watchLost = dirPath;
        }
    }

    // The folder whose changes may have gone unseen since the last answer (see watchLost), and none from now
    takeWatchLost(): string | null {
        const lost = this.watchLost;
        this.watchLost = null;
        return lost;
    }

    // Whether some folder couldn't be watched (see watchMissing)
    missesSome(): boolean {
        return this.missing.size > 0;
    }

    // Watches the folders that couldn't be before, for a full pass to call as it begins: what changed in them meanwhile
    // isn't reported, as the pass then looks at everything. One failing again asks for no pass of its own (see
    // noteWatchLost): it is tried again at the next full pass, whatever brings that one.
    async watchMissing(): Promise<void> {
        this.retrying = true;
        try {
            for (const dirPath of [...this.missing.keys()]) {
                if (!this.running) {
                    return;
                }
                this.missing.delete(dirPath);
                if (!(await this.isOwnFolder(dirPath))) {
                    continue;
                }
                const error = await this.watchDirectoryTree(dirPath);
                if (error !== null && error in WATCH_LIMITS) {
                    return; // Still none left: the others would fail too
                }
            }
        } finally {
            this.retrying = false;
            const still = new Set(this.missing.values());
            for (const code of this.missingSaid) {
                if (!still.has(code)) {
                    this.missingSaid.delete(code); // A shortage later on is another one, said again
                }
            }
        }
    }

    // Whether a folder is there, and neither a link nor reached through one: a link's folder is never watched. The root
    // may be a link
    private async isOwnFolder(dirPath: string): Promise<boolean> {
        const rootDir = this.getRootDir();
        if (dirPath === rootDir) {
            return true;
        }
        try {
            const own = path.join(await realpath(rootDir), path.relative(rootDir, dirPath));
            return (await realpath(dirPath)) === own && (await lstat(dirPath)).isDirectory();
        } catch {
            return false; // Gone: no loss
        }
    }

    // A folder that couldn't be watched, or whose watch broke: kept for watchMissing unless it is gone (the root is kept
    // even so: it may be made anew), and the reason said once. Answers the error's code
    private notWatched(dirPath: string, error: unknown): string {
        const code = (error as NodeJS.ErrnoException | undefined)?.code ?? String(error);
        const gone = code === 'ENOENT' || code === 'ENOTDIR' || !existsSync(dirPath);
        if (!gone || dirPath === this.getRootDir()) {
            this.missing.set(dirPath, code);
        }
        this.noteWatchLost(dirPath);
        if (!gone && !this.missingSaid.has(code)) {
            this.missingSaid.add(code);
            const limit = WATCH_LIMITS[code];
            this.logger?.warn(
                `Can't watch ${dirPath} for changes (${code}): they are found by the next full sync, which tries again. ` +
                    (limit ? `The programs running use up what ${limit} allows` : ''),
            );
        }
        return code;
    }

    suppressPath(relPath: string, durationMs = 3000): void {
        const normalized = relPath.split(path.sep).join('/');
        this.suppressedPaths.set(normalized, Date.now() + durationMs);
    }

    isSuppressed(relPath: string): boolean {
        const normalized = relPath.split(path.sep).join('/');
        const until = this.suppressedPaths.get(normalized);
        if (!until) {
            return false;
        }
        if (Date.now() > until) {
            this.suppressedPaths.delete(normalized);
            return false;
        }
        return true;
    }

    async start(): Promise<void> {
        if (this.running) {
            return;
        }
        this.running = true;
        await this.watchDirectoryTree(this.getRootDir());
    }

    stop(): void {
        this.running = false;
        this.missing.clear();
        this.missingSaid.clear();
        for (const timer of this.debounceTimers.values()) {
            clearTimeout(timer);
        }
        this.debounceTimers.clear();
        this.renamedPaths.clear();
        this.reportablePaths.clear();
        this.hiddenPaths.clear();
        for (const watcher of this.watchers.values()) {
            try {
                watcher.close();
            } catch {}
        }
        this.watchers.clear();
    }

    // Watches a folder (and the folders in it) that shouldIgnore kept unwatched until now: one published into the sync
    // scope (see the engine's publish), or shown again (an unhide). What it holds already is reported by whoever brought
    // it in, or here with reportExisting, as for a folder that appears (see watchDirectoryTree), even where it was
    // watched already (a hidden folder is)
    async watchFolder(relPath: string, reportExisting = false): Promise<void> {
        await this.watchDirectoryTree(path.join(this.getRootDir(), relPath), reportExisting, reportExisting);
    }

    private unwatchTree(dirPath: string): void {
        for (const [watchedPath, watcher] of this.watchers) {
            if (watchedPath === dirPath || watchedPath.startsWith(`${dirPath}${path.sep}`)) {
                try {
                    watcher.close();
                } catch {}
                this.watchers.delete(watchedPath);
            }
        }
    }

    // `reportExisting`: the folder appeared while running (an event found it), so files saved into it before its watcher
    // attached raised no event of their own; those already in it are reported now (#13). Not at start: the first sync
    // pass looks at everything then. `everywhere`: also in the folders watched already. A hidden folder's files are
    // reported (to HiddenItems) at start too: one made in it while the daemon was down is no change any pass looks at.
    // Answers why the folder itself can't be watched, if so.
    private async watchDirectoryTree(dirPath: string, reportExisting = false, everywhere = false): Promise<string | null> {
        if (!this.running) {
            return null;
        }
        const rootDir = this.getRootDir();
        const relDir = path.relative(rootDir, dirPath).split(path.sep).join('/');
        const hiddenDir = relDir !== '' && this.hidden !== null && this.hidden.isHidden(relDir);
        if (relDir && this.shouldIgnore(relDir) && !hiddenDir) {
            return null;
        }

        const newlyWatched = !this.watchers.has(dirPath);
        if (newlyWatched) {
            try {
                const watcher = this.open(dirPath, (eventType, filename) => {
                    if (!filename) {
                        return;
                    }
                    // A folder deleted reports itself to its own watcher, under its own name: joined onto its path that
                    // would be a phantom child (P/P). The parent's watcher reports the folder itself (#12). Not so for the
                    // sync folder, which has no parent watched: that report is how the engine learns at once that its
                    // files are missing (#45)
                    if (filename.toString() === path.basename(dirPath) && dirPath !== rootDir && !existsSync(dirPath)) {
                        return;
                    }
                    const fullPath = path.join(dirPath, filename.toString());
                    const relPath = path.relative(rootDir, fullPath).split(path.sep).join('/');
                    this.handleRawFsEvent(eventType, relPath, fullPath);
                });
                watcher.on('error', (error) => {
                    // Its subtree goes too, so a path without a watcher never has watched folders under it
                    if (this.watchers.get(dirPath) === watcher) {
                        this.unwatchTree(dirPath);
                        this.notWatched(dirPath, error);
                    }
                });
                this.watchers.set(dirPath, watcher);
            } catch (error: unknown) {
                return this.notWatched(dirPath, error);
            }
        }

        try {
            const entries = await readdir(dirPath, { withFileTypes: true });
            for (const entry of entries) {
                const childPath = path.join(dirPath, entry.name);
                if (entry.isDirectory()) {
                    await this.watchDirectoryTree(childPath, reportExisting, everywhere);
                } else if ((reportExisting || hiddenDir) && (newlyWatched || everywhere)) {
                    // As if its watcher had seen it made: suppression and ignore rules apply to the file's own path
                    this.handleRawFsEvent('rename', path.relative(rootDir, childPath).split(path.sep).join('/'), childPath);
                }
            }
        } catch {}
        return null;
    }

    private handleRawFsEvent(eventType: 'change' | 'rename', relPath: string, fullPath: string): void {
        if (!this.running || !relPath || relPath.startsWith('..')) {
            return;
        }
        // Suppression and ignore rules only decide whether the change is reported. Keeping the watchers right has to
        // happen for every folder, including the ones the sync engine itself creates or deletes (it suppresses those).
        const reportable = !this.isSuppressed(relPath) && !this.shouldIgnore(relPath);
        const inHidden = !reportable && !this.isSuppressed(relPath) && this.hidden !== null && this.hidden.isHidden(relPath);
        if (!reportable && !inHidden && eventType !== 'rename' && !this.watchers.has(fullPath)) {
            return;
        }
        if (reportable) {
            this.reportablePaths.add(relPath);
        }
        if (inHidden) {
            this.hiddenPaths.add(relPath);
        }
        if (eventType === 'rename') {
            this.renamedPaths.add(relPath);
        }
        const existingTimer = this.debounceTimers.get(relPath);
        if (existingTimer) {
            clearTimeout(existingTimer);
        }

        const timer = setTimeout(async () => {
            this.debounceTimers.delete(relPath);
            const renamed = this.renamedPaths.delete(relPath);
            const wasHidden = this.hiddenPaths.delete(relPath);
            // Hidden when seen and shown since (it was its own report that showed it, say): reported as any change
            const shownSince = wasHidden && !this.shouldIgnore(relPath);
            const report = (this.reportablePaths.delete(relPath) || shownSince) && !this.isSuppressed(relPath);
            const reportHidden = wasHidden && !shownSince && !this.isSuppressed(relPath) && this.hidden!.isHidden(relPath);
            if (!this.running) {
                return;
            }
            // A folder that went away, or was replaced, loses its watchers: a deleted folder's watcher just goes quiet
            // (no error event), so one recreated at the same path would otherwise never be watched again. Use lstat so
            // a symlink to a folder is never watched or traversed (#540).
            const st = await lstat(fullPath).catch(() => null);
            const isDirectory = st?.isDirectory() ?? false;
            if (this.watchers.has(fullPath) && (!isDirectory || renamed)) {
                this.unwatchTree(fullPath);
            }
            if (isDirectory) {
                // Its files are reported only if the folder itself is: one the engine made or moved is suppressed, and
                // its files, synced already, aren't each worth a look (a whole moved folder would be hashed file by file)
                await this.watchDirectoryTree(fullPath, report);
            }

            if (report) {
                try {
                    await this.onLocalChange({ relPath, fullPath, eventType });
                } catch {}
            } else if (reportHidden && st?.isFile()) {
                try {
                    await this.hidden!.onFileMade({ relPath, fullPath, eventType });
                } catch {}
            }
        }, this.debounceMs);

        this.debounceTimers.set(relPath, timer);
    }
}
