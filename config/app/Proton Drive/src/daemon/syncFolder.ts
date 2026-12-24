import { lstatSync, realpathSync } from 'node:fs';
import path from 'node:path';

import type { Logger } from '@protontech/drive-sdk';

import {
    emptyFolderNeeded,
    finishRelocation,
    holdsFiles,
    type MoveSeams,
    pathsOverlap,
    pendingRelocation,
    relocateFiles,
    SYNC_DIR_MOVING,
    unsafeFolderReason,
} from '../sync/folderMove';
import { type ProtonDriveSyncEngine, resolveSyncDirInput } from '../sync/syncEngine';
import type { SyncStateDatabase } from '../sync/syncStateDb';

// Moves the sync folder when the user picks another (relocate), with the engine held meanwhile. A move that stops always
// has a way out, as an explicit action (resolveMove: move back or retry, named in the status) or the next start, which
// finishes it; a settings save never finishes or reverses one by itself.

// move-back: everything in the new folder goes back to the old one; retry: on to the new one
export type FolderMoveAction = 'move-back' | 'retry';

// A move of the sync folder that stopped, with the error and the actions available now
export interface FolderMove {
    kind: 'relocation';
    from: string;
    to: string;
    error: string | null;
    actions: FolderMoveAction[];
}

// What the status says of the sync folder's files: moving now, or a move that failed (see error), with the move that
// stopped, if any (POST /drive/move on the control socket)
export interface FolderStatus {
    reason: 'moving' | 'move-failed' | null;
    error?: string;
    move?: FolderMove;
}

const BUSY = 'Proton Drive is busy moving files';

export interface SyncFolderOptions {
    stateDb: SyncStateDatabase;
    engine: Pick<ProtonDriveSyncEngine, 'start' | 'holdForMove' | 'releaseHold' | 'relocateSyncFolder'>;
    appDir: string;
    logger: Logger;
    moveSeams?: MoveSeams; // for tests
    onStatusChange?: () => void; // What status() shows may have changed (the daemon's status stream)
}

function messageOf(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

// An action on a move that stopped that can't be taken (409: not now, or naming another move than the one waiting) or
// that failed (500); with the move waiting now, if any
export class FolderMoveRefused extends Error {
    constructor(
        message: string,
        readonly status: 409 | 500,
        readonly move: FolderMove | null,
    ) {
        super(message);
        this.name = 'FolderMoveRefused';
    }
}

export class SyncFolder {
    private observed = { moving: false, moveError: null as string | null };
    private get moving(): boolean {
        return this.observed.moving;
    }
    private set moving(value: boolean) {
        if (value !== this.observed.moving) {
            this.observed.moving = value;
            this.opts.onStatusChange?.();
        }
    }
    private get moveError(): string | null {
        return this.observed.moveError;
    }
    private set moveError(value: string | null) {
        if (value !== this.observed.moveError) {
            this.observed.moveError = value;
            this.opts.onStatusChange?.();
        }
    }
    // A move that couldn't finish and is still marked (syncDirMoving): the engine stays held until it is finished or
    // moved back
    private stuck = false;

    constructor(private readonly opts: SyncFolderOptions) {}

    status(): FolderStatus {
        if (this.moving) return { reason: 'moving' };
        const move = this.currentMove();
        const status: FolderStatus = this.moveError !== null ? { reason: 'move-failed', error: this.moveError } : { reason: null };
        return move ? { ...status, move } : status;
    }

    // Before the engine starts: finishes a move cut short (meta syncDirMoving), then runs beforeStart. The engine is held
    // throughout, and stays held if the move can't finish (start() then does nothing) until it is finished or moved back.
    async settleAtStart(beforeStart?: () => Promise<void>): Promise<void> {
        const { stateDb, engine, logger } = this.opts;
        this.moving = true;
        try {
            await engine.holdForMove();
            try {
                await finishRelocation({ stateDb, logger, seams: this.opts.moveSeams });
            } catch (error: unknown) {
                logger.error(`Could not finish moving the Proton Drive folder: ${messageOf(error)}`);
                this.moveError = messageOf(error);
                this.stuck = true;
                return;
            }
            await beforeStart?.();
        } finally {
            this.moving = false;
            if (!this.stuck) engine.releaseHold();
        }
    }

    // A new sync folder: missing or empty. The engine moves the files. A folder overlapping the app's own files, or inside
    // the old one or holding it, is refused, and so is any while a move that stopped waits for an action.
    async relocate(raw: string): Promise<string> {
        const { stateDb, engine, appDir } = this.opts;
        let newDir = resolveSyncDirInput(raw);
        const oldDir = stateDb.getSettings().syncDir;
        if (newDir === path.resolve(oldDir)) {
            return oldDir; // the folder it already is, however it is written: nothing to do, even while files move
        }
        if (this.moving) throw new Error(BUSY);
        this.refuseWhileStopped();
        // A link is stored as the folder it points to, so that it can't be repointed later
        const unsafe = unsafeFolderReason(newDir);
        if (unsafe !== null) {
            throw new Error(unsafe);
        }
        if (lstatSync(newDir, { throwIfNoEntry: false })?.isSymbolicLink()) {
            newDir = realpathSync(newDir);
            if (newDir === path.resolve(oldDir)) return oldDir;
        }
        if (pathsOverlap(newDir, appDir)) {
            throw new Error(`${newDir} overlaps ${appDir}, where Proton Drive keeps its own files; choose another folder`);
        }
        if (pathsOverlap(newDir, oldDir)) {
            throw new Error(`${newDir} and ${oldDir} are inside one another; choose a folder outside the current Proton Drive folder`);
        }
        // Then everything in it comes from the old folder: a move that stops can be moved back exactly
        if (holdsFiles(newDir)) {
            throw new Error(emptyFolderNeeded(newDir));
        }
        this.moving = true;
        try {
            return await engine.relocateSyncFolder(oldDir, newDir);
        } catch (error: unknown) {
            if (stateDb.getMeta(SYNC_DIR_MOVING) !== null) {
                // Cut short with the engine held: moving back, retrying, or the next start finishes it
                this.moveError = messageOf(error);
                this.stuck = true;
            }
            throw error;
        } finally {
            this.moving = false;
        }
    }

    // The explicit actions on a move that stopped (the ones status().move lists): 'move-back' (everything in the new
    // folder goes back to the old one) or 'retry' (on to the new one), naming the move's from and to exactly, so a stale
    // request can't start the wrong direction. Throws FolderMoveRefused.
    async resolveMove(action: FolderMoveAction, from?: string, to?: string): Promise<void> {
        if (this.moving) throw new FolderMoveRefused(BUSY, 409, null);
        const move = this.currentMove();
        if (!move) throw new FolderMoveRefused('Nothing is waiting to be moved back or retried', 409, null);
        const same = (given: string | undefined, expected: string) => given !== undefined && resolveSyncDirInput(given) === path.resolve(expected);
        if (!same(from, move.from) || !same(to, move.to)) {
            throw new FolderMoveRefused(`The folder move waiting is from ${move.from} to ${move.to}`, 409, move);
        }
        try {
            await this.resumeRelocation(move, action === 'move-back' ? move.from : move.to);
        } catch (error: unknown) {
            throw new FolderMoveRefused(messageOf(error), 500, this.currentMove());
        }
    }

    // What stopped and what can be done about it, for the status and resolveMove
    private currentMove(): FolderMove | null {
        if (this.moving || !this.stuck || this.opts.stateDb.getMeta(SYNC_DIR_MOVING) === null) return null;
        let stopped: { from: string; to: string } | null = null;
        try {
            stopped = pendingRelocation(this.opts.stateDb);
        } catch {
            return null; // an unreadable note: no action can be offered (the error says so)
        }
        return stopped ? { kind: 'relocation', ...stopped, error: this.moveError, actions: ['move-back', 'retry'] } : null;
    }

    private refuseWhileStopped(): void {
        const stopped = this.stuck ? pendingRelocation(this.opts.stateDb) : null;
        if (stopped) {
            throw new Error(
                `Moving the Proton Drive folder to ${stopped.to} stopped (${this.moveError}): Move the Proton Drive folder back, or finish moving it, first`,
            );
        }
    }

    // Moving back to the old folder (everything in the new folder goes back: it came from there) or on to the new one
    private async resumeRelocation(stopped: { from: string; to: string }, toward: string): Promise<void> {
        const { stateDb, engine, logger } = this.opts;
        const [from, to] = toward === stopped.from ? [stopped.to, stopped.from] : [stopped.from, stopped.to];
        this.moving = true;
        try {
            await relocateFiles({ stateDb, from, to, logger, seams: this.opts.moveSeams });
        } catch (error: unknown) {
            this.moveError = messageOf(error);
            throw error;
        } finally {
            this.moving = false;
        }
        this.stuck = false;
        this.moveError = null;
        engine.releaseHold();
        await engine.start({ backgroundInitialReconcile: true });
    }
}
