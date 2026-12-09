import { createHash } from 'node:crypto';
import {
    chmodSync,
    closeSync,
    constants,
    copyFileSync,
    existsSync,
    fsyncSync,
    lstatSync,
    lutimesSync,
    mkdirSync,
    openSync,
    type PathLike,
    readdirSync,
    readlinkSync,
    realpathSync,
    rmdirSync,
    type Stats,
    statSync,
    symlinkSync,
    unlinkSync,
    utimesSync,
} from 'node:fs';
import path from 'node:path';

import type { Logger } from '@protontech/drive-sdk';

import { joinBytes, mergeInto, type MergeOptions, nameOf, parentOf, sameBytes } from './localMerge';
import { isSafeRelPath, localPathIn } from './localPath';
import { moveWithoutReplacing } from './localMove';
import type { SyncStateDatabase } from './syncStateDb';

// Moving the sync folder's files into a new sync folder. Nothing is ever replaced, no source goes before its content is
// safely at the destination, and a move cut short by a crash at any point is finished by running it again. Records
// keep their paths: they are relative to the sync folder.

// Meta key set while the sync folder's files move to a new sync folder: { from, to }. Found set at start, the move is
// finished before anything looks at the files.
export const SYNC_DIR_MOVING = 'syncDirMoving';
// Meta key: the modes of read-only folders a move made writable, put back once it is done (a crash can't lose them)
const FOLDER_MODES = 'moveFolderModes';
// A copy in progress, beside where it goes (the sync ignores every .proton-drive-tmp-* name)
const COPY_PREFIX = '.proton-drive-tmp-move-';
// Rounds of moving what is in the source folder: an app may save into it while its files move out
const MOVE_ROUNDS = 3;
// What a disk that can't keep a mode or times answers chmod or utimes with
const ATTRIBUTE_REFUSALS = new Set(['EPERM', 'EACCES', 'ENOTSUP', 'EOPNOTSUPP', 'EINVAL']);

// After each step, for a test to stop the move there as a crash would: a top-level entry done; a read-only folder made
// writable; a folder made at the destination; a file copied beside where it goes, put there, its source removed
export type MoveStep = 'entry' | 'opened' | 'made' | 'copied' | 'placed' | 'removed';

export interface MoveSeams {
    // The move on one disk (moveWithoutReplacing); EXDEV from it takes the copy path
    moveSameDisk?: (from: Buffer, to: Buffer) => boolean;
    // Copies a file to a path that must be free
    copyFile?: (from: Buffer, to: Buffer) => void;
    // A mode or times set at the destination (chmod, utimes in seconds): best effort, as some disks can't keep them
    setMode?: (p: Buffer, mode: number) => void;
    setTimes?: (p: Buffer, atimeSec: number, mtimeSec: number) => void;
    // fsync of a folder whose entries changed, before the move is recorded as done
    fsyncDir?: (dir: Buffer) => void;
    // Whether the destination takes two names that differ only in case for one (FAT, exFAT); probed otherwise
    destinationFoldsCase?: () => boolean;
    onStep?: (step: MoveStep, path: string) => void;
}

function errnoOf(error: unknown): string | undefined {
    return (error as NodeJS.ErrnoException | null)?.code;
}

function messageOf(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

// Moves the plain sync folder's files into a new folder, never replacing anything there (see Mover), and saves it as the
// sync folder. Records stay as they are, except those whose file was already gone, which are dropped so that the file
// comes back rather than reading as deleted here. The engine must be held meanwhile. Throws when the files can't all
// move, with the move still marked (meta syncDirMoving) for finishRelocation to finish at the next start, or for a
// relocation back to undo.
export async function relocateFiles(opts: {
    stateDb: SyncStateDatabase;
    from: string;
    to: string;
    logger: Logger;
    now?: Date;
    seams?: MoveSeams;
}): Promise<void> {
    const { stateDb, from, to, logger } = opts;
    if (pathsOverlap(from, to)) {
        throw new Error(`${to} and ${from} are inside one another; choose a folder outside the current Proton Drive folder`);
    }
    // Everything in the new folder then came from the old one: a move that stops can be undone exactly, and nothing
    // unrelated is pulled into the sync folder. A move cut short (still marked) holds what it moved already.
    if (stateDb.getMeta(SYNC_DIR_MOVING) === null && holdsFiles(to)) {
        throw new Error(emptyFolderNeeded(to));
    }
    // The folder may have appeared while the move waited (the engine's hold): it is looked at again where it is used. A
    // move cut short (still marked) holds what it moved already, and a move back goes to the user's own old folder.
    const fresh = stateDb.getMeta(SYNC_DIR_MOVING) === null;
    if (makeUserFolder(to) === 'existed' && fresh) {
        const unsafe = unsafeFolderReason(to);
        if (unsafe !== null) throw new Error(unsafe);
        if (holdsFiles(to)) throw new Error(emptyFolderNeeded(to));
    }
    refuseCaseClashes(from, to, opts.seams ?? {}, logger);
    stateDb.setMeta(SYNC_DIR_MOVING, JSON.stringify({ from, to }));
    const mover = new Mover({ stateDb, logger, now: opts.now ?? new Date(), seams: opts.seams ?? {}, from, to });
    const left = existsSync(from) ? mover.moveAll() : [];
    if (left.length > 0) {
        logger.warn(`Left in ${from}, as they can't move to another disk: ${left.join(', ')}`);
    }
    // A record of a path that could lead outside the folder is left as it is, never looked up: the engine drops it (#536)
    const gone = stateDb
        .getAllItems()
        .filter((item) => isSafeRelPath(item.localRelPath) && !lstatSync(localPathIn(to, item.localRelPath), { throwIfNoEntry: false }));
    stateDb.connection.transaction(() => {
        for (const item of gone) {
            stateDb.removeItemByPath(item.localRelPath);
        }
        stateDb.updateSettings({ syncDir: to });
        stateDb.deleteMeta(SYNC_DIR_MOVING);
    })();
    logger.info(`Moved the files in ${from} into ${to}, the new Proton Drive folder`);
}

// A relocation cut short (meta syncDirMoving), or null. Throws when the note can't be read: where the files went is
// then unknown, and nothing may look at them until someone does.
export function pendingRelocation(stateDb: SyncStateDatabase): { from: string; to: string } | null {
    const raw = stateDb.getMeta(SYNC_DIR_MOVING);
    if (raw === null) {
        return null;
    }
    let intent: { from?: unknown; to?: unknown } = {};
    try {
        intent = JSON.parse(raw) as typeof intent;
    } catch {
        // Reported below
    }
    if (typeof intent.from !== 'string' || typeof intent.to !== 'string') {
        throw new Error(`Can't tell where the Proton Drive folder was moving (${raw})`);
    }
    return { from: intent.from, to: intent.to };
}

// Finishes a relocation cut short; answers whether there was one. Throws as relocateFiles does.
export async function finishRelocation(opts: { stateDb: SyncStateDatabase; logger: Logger; seams?: MoveSeams }): Promise<boolean> {
    const pending = pendingRelocation(opts.stateDb);
    if (!pending) {
        return false;
    }
    opts.logger.info(`Finishing moving the Proton Drive folder from ${pending.from} to ${pending.to}, cut short last time`);
    await relocateFiles({ stateDb: opts.stateDb, ...pending, logger: opts.logger, seams: opts.seams });
    return true;
}

// The canonical path, worked out from the parent and readlink, never by looking inside the folder itself
export function canonicalPath(p: string): string {
    let current = path.resolve(p);
    for (let hops = 0; hops < 40; hops++) {
        let joined: string;
        try {
            joined = path.join(realpathSync(path.dirname(current)), path.basename(current));
        } catch {
            return current;
        }
        try {
            current = path.resolve(path.dirname(joined), readlinkSync(joined));
        } catch {
            return joined; // not a symlink
        }
    }
    return current;
}

// Whether one path is the other or holds it, once both are canonical
export function pathsOverlap(a: string, b: string): boolean {
    const [ca, cb] = [canonicalPath(a), canonicalPath(b)];
    const inside = (child: string, parent: string) => {
        const rel = path.relative(parent, child);
        return rel === '' || (rel !== '..' && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel));
    };
    return inside(ca, cb) || inside(cb, ca);
}

// A destination that takes two names differing only in case for one (FAT, exFAT) can't hold both: the second would
// take the first's place. Such names are refused, before anything moves, naming them.
function refuseCaseClashes(from: string, to: string, seams: MoveSeams, logger: Logger): void {
    if (!existsSync(from) || !(seams.destinationFoldsCase ?? (() => foldsCase(to)))()) return;
    const clashes = caseClashes(from);
    if (clashes.length > 0) {
        const message = `${to} doesn't tell apart names that differ only in case, and ${from} holds such names: ${clashes.join('; ')}. Rename them first`;
        logger.warn(message);
        throw new Error(message);
    }
}

// Made under one case, looked for under another
function foldsCase(dir: string): boolean {
    const probe = joinBytes(Buffer.from(dir), Buffer.from(`${COPY_PREFIX}case-probe`));
    try {
        removeOwnCopy(probe);
        closeSync(openSync(probe, 'wx', 0o600));
        return lstatSync(joinBytes(Buffer.from(dir), Buffer.from(`${COPY_PREFIX}case-probe`.toUpperCase())), { throwIfNoEntry: false }) !== undefined;
    } catch {
        return false;
    } finally {
        try {
            removeOwnCopy(probe);
        } catch {
            // left for the next probe
        }
    }
}

// Names in one folder that differ only in case, anywhere in the tree (the first few)
function caseClashes(root: string): string[] {
    const found: string[] = [];
    const walk = (dir: Buffer, rel: string) => {
        const seen = new Map<string, string>();
        for (const name of readdirSync(dir, { encoding: 'buffer' })) {
            const text = name.toString();
            const relPath = rel ? `${rel}/${text}` : text;
            const folded = text.toLowerCase();
            const other = seen.get(folded);
            if (other !== undefined && found.length < 10) found.push(`${other} and ${relPath}`);
            seen.set(folded, relPath);
            const full = joinBytes(dir, name);
            if (lstatSync(full).isDirectory()) walk(full, relPath);
        }
    };
    walk(Buffer.from(root), '');
    return found;
}

// A folder a sync folder can move to: missing, or holding nothing but what a move cut short leaves (its own copies)
export function holdsFiles(dir: string): boolean {
    try {
        return readdirSync(dir, { encoding: 'buffer' }).some((name) => !name.subarray(0, COPY_PREFIX.length).equals(Buffer.from(COPY_PREFIX)));
    } catch (error: unknown) {
        if (errnoOf(error) === 'ENOENT') return false;
        throw error;
    }
}

// An existing folder a sync folder moves to must be the user's own and closed to others, as the daemon may be asked
// by a program other than the user's app: files moved into a folder another user can write are theirs to read or delete.
// Group-writable is accepted only in the user's own primary group (Ubuntu's user-private groups, where Files makes
// folders 0775); world-writable never.
export function unsafeFolderReason(
    dir: string,
    me: { uid: number; gid: number } | undefined = process.getuid && process.getgid ? { uid: process.getuid(), gid: process.getgid() } : undefined,
): string | null {
    const link = lstatSync(dir, { throwIfNoEntry: false });
    if (link?.isSymbolicLink() && me && link.uid !== me.uid) {
        return `${dir} is a link owned by another user; choose a folder that you own`;
    }
    const stat = statSync(dir, { throwIfNoEntry: false });
    if (link?.isSymbolicLink() && !stat) return `${dir} is a link to a folder that doesn't exist`;
    if (!stat || !me) return null; // a missing folder is made by the daemon, for the user alone
    if (stat.uid !== me.uid) {
        return `${dir} belongs to another user; choose a folder that you own`;
    }
    if ((stat.mode & 0o002) !== 0 || ((stat.mode & 0o020) !== 0 && stat.gid !== me.gid)) {
        return `${dir} can be changed by other users; choose a folder only you can write to, or run chmod go-w on it`;
    }
    return null;
}

// Makes a folder for the user alone (0700) and the parents it lacks with the default mode; 'existed' when it was there
export function makeUserFolder(dir: string): 'made' | 'existed' {
    mkdirSync(path.dirname(dir), { recursive: true });
    try {
        mkdirSync(dir, { mode: 0o700 });
        return 'made';
    } catch (error: unknown) {
        if (errnoOf(error) === 'EEXIST') return 'existed';
        throw error;
    }
}

export function emptyFolderNeeded(dir: string): string {
    return `Choose an empty folder, or a new one: ${dir} already holds files`;
}

// The modes of read-only folders a move made writable (rename(2) needs write access to a folder moved to another
// parent, removing entries needs it on their folder, adding entries on theirs), kept in meta until the move is done,
// first value kept, then put back. Keys: `src:<rel>` a source folder (one left behind gets it back), `made:<rel>` a
// folder the move put at the destination (it gets its source's mode), `dst:<rel>` a folder already at the destination
// (it keeps its own), `root:<path>` either root. <rel> is the path relative to the roots, in hex.
type FolderSide = 'src' | 'made' | 'dst';

class FolderModes {
    private readonly modes: Record<string, number>;

    constructor(private readonly stateDb: SyncStateDatabase) {
        try {
            this.modes = JSON.parse(stateDb.getMeta(FOLDER_MODES) ?? '{}') as Record<string, number>;
        } catch {
            this.modes = {};
        }
    }

    remember(key: string, mode: number): void {
        if (key in this.modes) return;
        this.modes[key] = mode;
        this.stateDb.setMeta(FOLDER_MODES, JSON.stringify(this.modes));
    }

    putBack(from: Buffer, to: Buffer, setMode: (p: Buffer, mode: number) => void): void {
        for (const [key, mode] of Object.entries(this.modes)) {
            const [kind, hex] = key.split(':') as [string, string];
            const bytes = Buffer.from(hex, 'hex');
            if (kind === 'dst' && `made:${hex}` in this.modes) continue; // the move made it: its source's mode wins
            const place = kind === 'root' ? bytes : joinBytes(kind === 'src' ? from : to, bytes);
            if (lstatSync(place, { throwIfNoEntry: false })?.isDirectory()) setMode(place, mode);
        }
        this.stateDb.deleteMeta(FOLDER_MODES);
    }
}

interface MoverOptions {
    stateDb: SyncStateDatabase;
    logger: Logger;
    now: Date;
    seams: MoveSeams;
    from: string;
    to: string;
}

// Moves everything in one folder into another at the same relative paths, never replacing anything: what is already at
// a path steps aside to a conflict name, and a folder there is merged into (see mergeInto). Names and link targets are
// bytes, as they are on disk. A rename on one disk; across disks, a copy of each file that is checked
// byte for byte, and made durable, before its source goes (its mode and times are kept where the disk can keep them).
// A symlink moves as a link; a fifo, socket or device only by a rename on one disk: otherwise it stays, with the folder
// holding it, and is logged. Read-only folders are made writable for the move and get their modes back at the end.
// The folders whose entries changed are synced to disk before the move counts as done.
export class Mover {
    private readonly from: Buffer;
    private readonly to: Buffer;
    private readonly merge: MergeOptions;
    private readonly modes: FolderModes;
    private readonly touched = new Map<string, Buffer>();
    private attributeFailures = 0;

    constructor(private readonly opts: MoverOptions) {
        this.from = Buffer.from(opts.from);
        this.to = Buffer.from(opts.to);
        this.modes = new FolderModes(opts.stateDb);
        this.merge = {
            now: opts.now,
            keepsName: 'incoming',
            leaveNonEmptyFolders: true,
            modesMatter: this.destinationKeepsModes(),
            move: (from, to) => this.move(from, to),
            // Both writable while entries move; the folder already there keeps its own mode
            openFolders: (from, fromStat, to, toStat) => {
                this.openFolder(from, fromStat, 'src');
                this.openFolder(to, toStat, 'dst');
            },
            changed: (dir) => this.touch(dir),
        };
    }

    // Whether a mode set at the destination sticks (not on exFAT or FAT): only then is a mode part of a duplicate match
    private destinationKeepsModes(): boolean {
        const probe = joinBytes(this.to, Buffer.from(`${COPY_PREFIX}probe`));
        try {
            removeOwnCopy(probe);
            closeSync(openSync(probe, 'wx', 0o600));
            const setMode = this.opts.seams.setMode ?? chmodSync;
            setMode(probe, 0o600);
            setMode(probe, 0o640);
            return (lstatSync(probe).mode & 0o777) === 0o640;
        } catch {
            return false;
        } finally {
            try {
                removeOwnCopy(probe);
            } catch {
                // left for the next move's probe
            }
        }
    }

    // Answers what is still in the source folder after the last round
    moveAll(): string[] {
        this.openFolder(this.from, lstatSync(this.from), 'src');
        for (let round = 0; round < MOVE_ROUNDS; round++) {
            const names = readdirSync(this.from, { encoding: 'buffer' });
            if (names.length === 0) break;
            for (const name of names) {
                this.mergeOne(joinBytes(this.from, name), joinBytes(this.to, name));
                this.opts.seams.onStep?.('entry', name.toString());
            }
        }
        const left = readdirSync(this.from, { encoding: 'buffer' }).map((name) => name.toString());
        this.modes.putBack(this.from, this.to, (p, mode) => this.setMode(p, mode));
        if (this.attributeFailures > 1) {
            this.opts.logger.warn(`${this.attributeFailures} modes or times couldn't be kept at ${this.opts.to}`);
        }
        this.syncTouched();
        return left;
    }

    private mergeOne(from: Buffer, to: Buffer): void {
        for (const renamed of mergeInto(from, to, this.merge)) {
            this.opts.logger.warn(`Something was already where ${from} goes; it was kept as ${renamed}`);
        }
    }

    // A root by its own path, anything else by its side and its path relative to the root it is in
    private keyOf(p: Buffer, side: FolderSide): string {
        for (const root of [this.from, this.to]) {
            if (p.equals(root)) return `root:${p.toString('hex')}`;
            if (p.length > root.length && p[root.length] === 0x2f && p.subarray(0, root.length).equals(root)) {
                return `${side}:${p.subarray(root.length + 1).toString('hex')}`;
            }
        }
        return `root:${p.toString('hex')}`;
    }

    // Writable for the move, its own mode remembered first
    private openFolder(folder: Buffer, st: Stats, side: FolderSide): void {
        if ((st.mode & 0o300) === 0o300) return;
        this.modes.remember(this.keyOf(folder, side), st.mode & 0o7777);
        chmodSync(folder, (st.mode & 0o7777) | 0o700);
        this.opts.seams.onStep?.('opened', folder.toString());
    }

    private touch(dir: Buffer): void {
        this.touched.set(dir.toString('hex'), dir);
    }

    // A power cut after the move is recorded as done must not bring back where things were
    private syncTouched(): void {
        const fsyncDir = this.opts.seams.fsyncDir ?? syncToDisk;
        for (const dir of [this.from, this.to, ...this.touched.values()]) {
            try {
                fsyncDir(dir);
            } catch (error: unknown) {
                if (errnoOf(error) !== 'ENOENT') throw error;
            }
        }
    }

    private setMode(p: Buffer, mode: number): void {
        this.bestEffort(() => (this.opts.seams.setMode ?? chmodSync)(p, mode), `the mode of ${p}`);
    }

    private setTimes(p: Buffer, st: Stats): void {
        this.bestEffort(() => (this.opts.seams.setTimes ?? utimesSync)(p, st.atimeMs / 1000, st.mtimeMs / 1000), `the times of ${p}`);
    }

    // Some disks (exFAT, FAT) can't keep a mode, or keep times only to 10 ms or 2 s: a refusal is never a reason to stop.
    // Anything else (an I/O error) stops the move, which the next run finishes.
    private bestEffort(set: () => void, what: string): void {
        try {
            set();
        } catch (error: unknown) {
            if (!ATTRIBUTE_REFUSALS.has(errnoOf(error) ?? '')) throw error;
            if (++this.attributeFailures === 1) this.opts.logger.warn(`Couldn't keep ${what}: ${messageOf(error)}`);
        }
    }

    // To a path that must be free; false when it is taken
    private move(from: Buffer, to: Buffer): boolean {
        let moved: boolean;
        try {
            moved = this.moveOnDisk(from, to);
        } catch (error: unknown) {
            if (errnoOf(error) !== 'EXDEV') {
                throw error;
            }
            return this.copyAcross(from, to);
        }
        if (moved) {
            this.touch(parentOf(from));
            this.touch(parentOf(to));
        }
        return moved;
    }

    // A folder moved to another parent must be writable (rename(2) updates its '..'): a read-only one is made writable
    // for the move, and gets its mode back at the end
    private moveOnDisk(from: Buffer, to: Buffer): boolean {
        const moveSameDisk = this.opts.seams.moveSameDisk ?? moveWithoutReplacing;
        try {
            return moveSameDisk(from, to);
        } catch (error: unknown) {
            const st = lstatSync(from, { throwIfNoEntry: false });
            if (errnoOf(error) !== 'EACCES' || !st?.isDirectory() || st.mode & 0o200) {
                throw error;
            }
            this.modes.remember(this.keyOf(from, 'made'), st.mode & 0o7777); // where it lands, it keeps its mode
            this.openFolder(from, st, 'src');
            return moveSameDisk(from, to);
        }
    }

    private copyAcross(from: Buffer, to: Buffer): boolean {
        const st = lstatSync(from);
        if (st.isDirectory()) {
            return this.copyFolder(from, to, st);
        }
        if (st.isSymbolicLink()) {
            try {
                symlinkSync(readlinkSync(from, { encoding: 'buffer' }) as Buffer, to);
            } catch (error: unknown) {
                if (errnoOf(error) === 'EEXIST') return false;
                throw error;
            }
            this.bestEffort(() => lutimesSync(to, st.atimeMs / 1000, st.mtimeMs / 1000), `the times of ${to}`);
            syncToDisk(parentOf(to));
            this.opts.seams.onStep?.('placed', to.toString());
            unlinkSync(from);
            this.touch(parentOf(from));
            this.opts.seams.onStep?.('removed', from.toString());
            return true;
        }
        if (!st.isFile()) {
            this.opts.logger.warn(`${from} is a ${kindOf(st)}, which moves only within one disk: it stays where it is`);
            return true; // done with it
        }
        return this.copyFile(from, to);
    }

    // Made beside where it goes with the source's mode (a read-only one writable until the end of the move), put in place
    // at once, filled entry by entry and given the source's times; the source goes once it is empty. Cut short
    // anywhere, the next run merges into it, and the modes are put back at the end of the move.
    private copyFolder(from: Buffer, to: Buffer, st: Stats): boolean {
        if ((st.mode & 0o300) !== 0o300) {
            this.modes.remember(this.keyOf(from, 'src'), st.mode & 0o7777);
            this.modes.remember(this.keyOf(from, 'made'), st.mode & 0o7777);
        }
        const made = joinBytes(parentOf(to), Buffer.from(`${COPY_PREFIX}dir-${createHash('sha1').update(nameOf(to)).digest('hex').slice(0, 16)}`));
        removeOwnFolder(made); // one a crash left before it was put in place: always empty
        mkdirSync(made, 0o700);
        this.setMode(made, (st.mode & 0o7777) | 0o700);
        if (!moveWithoutReplacing(made, to)) {
            removeOwnFolder(made);
            return false; // the name was taken meanwhile: the merge looks again
        }
        this.touch(parentOf(to));
        this.opts.seams.onStep?.('made', to.toString());
        this.openFolder(from, st, 'src');
        for (const name of readdirSync(from, { encoding: 'buffer' })) {
            this.mergeOne(joinBytes(from, name), joinBytes(to, name));
        }
        this.setTimes(to, st);
        try {
            rmdirSync(from);
            this.touch(parentOf(from));
        } catch (error: unknown) {
            if (errnoOf(error) !== 'ENOTEMPTY') throw error;
            this.opts.logger.warn(`${from} still holds something that can't move to another disk: it stays`);
        }
        return true;
    }

    // Copied beside where it goes, under a name of its own, given the source's mode and times where the disk keeps them,
    // made durable and checked byte for byte against the source (which must not have changed meanwhile); put in place
    // without replacing anything; and only then is the source removed
    private copyFile(from: Buffer, to: Buffer): boolean {
        const copy = joinBytes(
            parentOf(to),
            Buffer.from(`${COPY_PREFIX}${createHash('sha1').update(nameOf(to)).digest('hex').slice(0, 16)}`),
        );
        let st = lstatSync(from);
        for (let attempt = 1; ; attempt++) {
            removeOwnCopy(copy); // a copy cut short by a crash
            let good = false;
            try {
                (this.opts.seams.copyFile ?? copyExclusive)(from, copy);
                this.setMode(copy, st.mode & 0o7777);
                this.setTimes(copy, st);
                syncToDisk(copy);
                this.opts.seams.onStep?.('copied', from.toString());
                const now = lstatSync(from);
                good = now.size === st.size && now.mtimeMs === st.mtimeMs && lstatSync(copy).size === st.size && sameBytes(from, copy);
                if (!good) st = now;
            } catch (error: unknown) {
                removeOwnCopy(copy); // never anything but our own incomplete copy
                throw error;
            }
            if (good) break;
            removeOwnCopy(copy);
            if (attempt === 3) {
                throw new Error(`${from} keeps changing while it is copied, or its copy doesn't match it; it stays where it is`);
            }
        }
        const copied = lstatSync(copy);
        if (!moveWithoutReplacing(copy, to)) {
            removeOwnCopy(copy);
            return false; // the name was taken meanwhile: the merge looks again
        }
        syncToDisk(parentOf(to));
        this.touch(parentOf(to));
        this.opts.seams.onStep?.('placed', to.toString());
        const placed = lstatSync(to);
        if (placed.ino !== copied.ino || placed.dev !== copied.dev || placed.size !== st.size) {
            throw new Error(`The copy of ${from} at ${to} isn't what was checked; ${from} stays where it is`);
        }
        unlinkSync(from);
        this.touch(parentOf(from));
        this.opts.seams.onStep?.('removed', from.toString());
        return true;
    }
}

function copyExclusive(from: Buffer, to: Buffer): void {
    copyFileSync(from, to, constants.COPYFILE_EXCL);
}

function removeOwnFolder(folder: Buffer): void {
    try {
        rmdirSync(folder);
    } catch (error: unknown) {
        if (errnoOf(error) !== 'ENOENT') throw error;
    }
}

function removeOwnCopy(copy: Buffer): void {
    try {
        unlinkSync(copy);
    } catch (error: unknown) {
        if (errnoOf(error) !== 'ENOENT') throw error;
    }
}

// So that a power cut after the source goes can't lose what the copy holds
function syncToDisk(p: PathLike): void {
    const fd = openSync(p, 'r');
    try {
        fsyncSync(fd);
    } finally {
        closeSync(fd);
    }
}

function kindOf(st: Stats): string {
    if (st.isFIFO()) return 'fifo';
    if (st.isSocket()) return 'socket';
    return 'device';
}
