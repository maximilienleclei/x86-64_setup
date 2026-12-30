import { randomUUID } from 'node:crypto';
import { constants as fsConstants, type Dirent, lstatSync, readdirSync, renameSync, type Stats, statSync } from 'node:fs';
import { copyFile, lstat, mkdir, readdir, rm, rmdir, statfs, unlink } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';

import {
    type DriveEvent,
    DriveEventType,
    IntegrityError,
    type Logger,
    type NodeEntity,
    NodeType,
    NodeWithSameNameExistsValidationError,
    type ProtonDriveClient,
    ValidationError,
} from '@protontech/drive-sdk';

import { sendDesktopNotification } from '../linux/notifications';
import type { Manager as EventsManager } from '../sdk/events/manager';
import {
    computeLocalFileSha1,
    createRemoteFolder,
    downloadDriveNodeToLocal,
    isUnsupportedRemoteNode,
    listFolderChildren,
    type UploadResult,
    uploadLocalFileToDrive,
} from '../sdk/fileOps';
import { getClaimedSize, getName, quotedName, remoteNameProblem, syncableName } from '../sdk/node';
import { cachedFor } from './cachedFor';
import { AvailabilityPolicy, type ItemAvailability } from './availability';
import { Slots } from './slots';
import { type CloudChangeWatch, watchCloudChanges } from './cloudChanges';
import { StateEvents } from './stateEvents';
import { PIN_ROOT_ON_FIRST_SYNC } from './availabilityMigration';
import { createLocalConflictCopy, formatConflictFileName, formatNotFullyWrittenName } from './conflictResolver';
import { isTransient, permanentRefusal, unmappedApiCode } from './remoteErrors';
import { type CloudVersion, cloudChangedSince, RecentOwnChanges } from './ownChanges';
import { gioTrash, type MoveToDesktopTrash } from './desktopTrash';
import { type MoveSeams, pathsOverlap, relocateFiles, SYNC_DIR_MOVING } from './folderMove';
import { DriveOpError } from './driveOps';
import { isDisposable, isFreeDisposable } from './disposable';
import { isEngineTempName, removeScannedEntries, type ScanEntry, scanLocalCopies } from './localCopies';
import { localIdentityOf, moveWithoutReplacing } from './localMove';
import { ensureNoSymlinkDir, findSymlinkInPath, isSafeRelPath, localPathIn, relPathProblem, SymlinkPathError } from './localPath';
import { LocalFolderWatcher, matchesIgnorePatterns, matchesPatternList } from './localWatcher';
import {
    configureSyncScope,
    currentSyncScope,
    frozenEntryHolding,
    isFrozenEntry,
    isPublishableEntry,
    mountPoints,
    outsideSyncOnly,
    scopeFromEnv,
    unmountedFolders,
    unsafeRootReason,
} from './syncScope';
import { ObservedMap, ObservedSet } from './observed';
import { entryFromNode, RemoteIndex, type RemoteIndexEntry } from './remoteIndex';
import { type RemoteOp, RemoteOpsJournal } from './remoteOps';
import type { ConflictRecord, CutShortFile, SyncedItemRecord, SyncSettings, SyncStateDatabase } from './syncStateDb';

export { DriveOpError, type DriveOpErrorCode } from './driveOps';

// A sync folder path as the user typed it: '~' and '~/...' are the home folder
export function resolveSyncDirInput(raw: string): string {
    const home = os.homedir();
    const expanded = raw.startsWith('~/') ? path.join(home, raw.slice(2)) : raw === '~' ? home : raw;
    return path.resolve(expanded);
}

export interface ActiveTransfer {
    id: string;
    direction: 'upload' | 'download';
    relPath: string;
    bytesTransferred: number;
    totalBytes: number;
    startedAt: number;
}

// Meta key for a local move whose records (and journalled cloud change) are in place but whose file system step may not
// have happened yet: { from, to, replace }. Set and cleared around that step; found set only after a crash, and then
// finished (see recoverLocalMove).
export const LOCAL_MOVE_IN_PROGRESS = 'localMoveInProgress';
// Meta key for the account the records are of: its My files root's uid (see recordsAreOf, #35)
export const ACCOUNT_ROOT = 'accountRoot';
// Set while the records are found to be of another account than the one signed in to, so a start that can't check
// (offline) still holds them (#35)
export const ACCOUNT_MISMATCH = 'accountMismatch';
const ACCOUNT_MISMATCH_MESSAGE =
    'You signed in to a different Proton account than the files on this computer were synced with. Nothing is synced, ' +
    'deleted or uploaded until you choose: sign back in to that account, or start fresh, keeping the files on ' +
    'this computer and syncing them to this account as new files.';
const ACCOUNT_NOT_CHECKED = "Can't check which Proton account the files on this computer are synced with: try again once online";
// How many times a journalled change may fail for a reason other than the network or the server before it is given up
// on, so that it can't hold up everything after it for ever
const MAX_UNEXPECTED_FAILURES = 10;
// How many times an operation Proton Drive refuses for good (see permanentRefusal) is tried before it is given up on:
// such a refusal doesn't change, and the journal waits behind it meanwhile (#39)
const MAX_PERMANENT_REFUSALS = 3;
// An operation refused with an API code outside the 2xxx family, which a server outage or an expired session can answer
// with too, is tried again with backoff (up to an hour between tries) and given up on only after failing that way, and
// no other, for this long and at least this many times in a row (time offline, say, never counts)
const GIVE_UP_UNMAPPED_AFTER_MS = 24 * 60 * 60_000;
const MIN_UNMAPPED_FAILURES = 5;
const MAX_REPLAY_BACKOFF_MS = 60 * 60_000;
// An item that keeps failing in sync passes is tried again after 1 minute, doubling each time, up to this (#18)
const MAX_ITEM_BACKOFF_MS = 60 * 60_000;
// A local file that changed uploads only once it has stayed as it is (size and times) this long, so that a copy that
// stalls (a slow disk, a network share, a paused cp) doesn't upload half a file (#51). One seen changing again waits
// twice as long each time, up to SETTLE_MAX_QUIET_MS.
const SETTLE_QUIET_MS = 2000;
// How many local changes are handled at once: enough to keep uploads going, few enough that a large folder copied in
// doesn't start thousands of hashes and uploads together (#90)
const LOCAL_CHANGE_CONCURRENCY = 6;
// How many new files a sync pass downloads at once in one folder: a file Proton Drive has that this computer has neither
// a copy nor a record of. Each costs a round trip or more before its first byte, so one at a time leaves the connection
// idle on folders of many small files (a game, a first sync). Everything else in a folder stays one at a time.
// Just under the SDK's own limit (16, vendor/sdk download/queue.ts), so that a download of something else never waits
// behind a folder's
const NEW_DOWNLOAD_CONCURRENCY = 15;
// Of those, how many large files at once: the SDK holds up to 10 blocks of 4 MiB of each file it downloads, so 15 large
// ones could hold over a gigabyte; one this large is bound by the bandwidth anyway, not by its round trips
const LARGE_DOWNLOAD_BYTES = 8 * 1024 * 1024;
const LARGE_DOWNLOAD_CONCURRENCY = 4;
// How many new files a sync pass uploads at once in one folder: a file here that Proton Drive has nothing of at its path,
// with no record of it nor of anything it may have been moved from. As with downloads, each costs round trips before its
// first byte, and one at a time leaves the connection idle on a folder of many small files (a game copied in). The SDK's
// own limit (MAX_CONCURRENT_FILE_UPLOADS, vendor/sdk upload/queue.ts): it also caps the bytes of large ones at once.
const NEW_UPLOAD_CONCURRENCY = 5;
// Meta key, set at a stop that left nothing half done (recordCleanStop), and taken at the next start: that start then
// catches up without walking everything (see fastStart). Never there after a crash, as each start takes it away.
const CLEAN_STOP = 'cleanStop';
// A clean stop older than this is caught up by walking everything: Proton Drive keeps a volume's events for a limited
// time, and asking for ones it no longer has only ends in a TreeRefresh and the walk anyway
const FAST_START_MAX_AGE_MS = 7 * 24 * 60 * 60_000;
// Meta key: how many starts in a row caught up from the events (fastStart) since the last sync pass that got through
// everything. At FAST_STARTS_BETWEEN_WALKS the next start walks everything instead, so a change the events never told
// of is found within that many starts at most
const FAST_STARTS = 'fastStarts';
// Meta key, set with CLEAN_STOP when changes in Proton Drive waited for a pass that the stop cut short (quickAfterPass):
// their event ids are kept already, so the next start that catches up syncs them on their own (a JSON list of [node uid,
// parent uid]). Taken at every start, as CLEAN_STOP is
const QUICK_AFTER_STOP = 'quickAfterStop';
const FAST_STARTS_BETWEEN_WALKS = 30;
// How stale the status's counts over all the records (files, folders, bytes, conflicts, errors, cut-short files) may be:
// they are counted at most this often, as the tray asks for the status every 2 s and each count reads every record
export const STATUS_STATS_MAX_AGE_MS = 5000;
// How many symbolic links skipped are said each by name, and how many links' dropped records (see noteSkippedSymlink)
const MAX_SYMLINKS_TOLD = 2048;
// How many folders a size of an item in Proton Drive lists at once (see remoteSize)
const SIZE_LISTING_CONCURRENCY = 16;
// How many listings of the subfolders a walk goes into next are fetched ahead of it, while it is busy with the one before
// them: each costs round trips, and a tree of many small folders (a show's episodes, a game) otherwise waits on one after
// another. Fetching is all that happens ahead: each listing is recorded and acted on when the walk gets to its folder, in
// the walk's own order. Few, as each is held until then, and is of use only if it is still fresh then.
const LISTINGS_AHEAD = 4;
// A listing fetched ahead is used only if it was asked for at most this long before the walk gets to its folder, and no
// change of Proton Drive has been seen since (see freshListingAhead); otherwise the folder is listed again then. So it is
// at most this much older than one asked for then, as the listing a folder's last items are synced by is when its first
// take that long. A change made elsewhere whose event has yet to come in can still be missed within it.
const LISTING_AHEAD_MAX_AGE_MS = 5_000;
const SETTLE_MAX_QUIET_MS = 16_000;
// A file that never stops changing (a log, say) uploads anyway after this long, and then at most this often
const SETTLE_MAX_WAIT_MS = 2 * 60_000;
// How long a file let through is remembered as it was then (see stillBeingWritten)
const SETTLED_KEPT_MS = 60_000;
// A file written to as it uploaded, upload after upload (a VM image, a database), uploads less and less often: from the
// second time on, each time doubles the longest wait of SETTLE_MAX_WAIT_MS, up to the first of these, and the quiet it
// needs (twice SETTLE_MAX_QUIET_MS, doubling), up to the other (see settleWaits)
const CHANGING_MAX_WAIT_MS = 60 * 60_000;
const CHANGING_MAX_QUIET_MS = 5 * 60_000;
// The largest file copied byte by byte to upload from, where no reflink can be made (see copyToUploadFrom): the copy
// takes room, and time in which the file must stay as it is
const PLAIN_COPY_MAX_BYTES = 1_000_000_000;
// How many times a copy is taken (see copyToUploadFrom) before the file is taken as changing too fast for one
const COPY_TRIES = 3;
// How long before a folder was last changed an item may have been moved out of it, for the look at where it went (see
// unrecordedByIdentity): a folder an item was moved into was changed then too, by its ctime
const LOCAL_MOVE_LOOKBACK_MS = 10 * 60_000;
// What a download keeps free on this computer's disk (see roomToDownload)
export const LOCAL_RESERVE_BYTES = 5_000_000_000;
const RESERVE_TEXT = `${LOCAL_RESERVE_BYTES / 1_000_000_000} GB`;
// While a download of the sync's own runs, the disk is looked at again each time this much more of it is here: it stops
// if something else took the room meanwhile (see downloadRemoteToLocal)
const ROOM_LOOKED_AT_EVERY_BYTES = 64_000_000;
// How long after a delete here the downloads waiting for room are looked at again (see roomMayHaveCome): a delete of
// many files is over by then
const ROOM_LOOK_DELAY_MS = 2000;
// Uid prefix of the remote index entries that stand for folders made here that Proton Drive doesn't have yet, holding
// what a pending move puts in them (see applyPendingOpsToIndex). Never a node: never resolved, moved or trashed.
const PROVISIONAL = 'provisional:';
// What currentRemotePath answers for a node Proton Drive still has, under a name (its own, or a folder's above it) that
// can't be one on this computer (#536)
const UNSYNCABLE: unique symbol = Symbol('unsyncable name');
// What everything that would touch the files answers while they move to a new sync folder
const BUSY_MOVING = 'Proton Drive is busy moving files';
// How long a start waits to check the account signed in to before going on as if offline (#35)
const START_ACCOUNT_CHECK_MS = 10_000;
// A download of the sync's own refused, or stopped, for room on this computer's disk (see roomToDownload): no failure of
// the file, which waits for room (waitingForRoom)
class NoRoomError extends Error {
    readonly code = 'ENOSPC';
    constructor() {
        super(`Not enough room on this computer's disk: Proton Drive keeps ${RESERVE_TEXT} free on it`);
        this.name = 'NoRoomError';
    }
}
// An upload refused by the SDK as not what was hashed, as the file was written to meanwhile: no failure of the file,
// which uploads once it has settled again, from a copy (see changedAsUploaded)
class ChangedWhileUploadingError extends Error {
    constructor(relPath: string, options?: ErrorOptions) {
        super(`${relPath} changed while it was uploading`, options);
        this.name = 'ChangedWhileUploadingError';
    }
}
// The bytes a file of Proton Drive's takes here. Without a claimed size, the stored size (encrypted, so never less)
// stands in
function sizeToDownload(node: NodeEntity): number {
    return node.activeRevision?.claimedSize ?? node.activeRevision?.storageSize ?? 0;
}
// A sync pass that failed whole (Proton Drive didn't answer: a start just as a VPN takes over the network, say) is tried
// again after this, then twice as long each time, up to the pass on the daemon's timer (reconcileIntervalSec): one
// failed so isn't left to that pass alone, up to half an hour later
const PASS_RETRY_FIRST_MS = 60_000;
// The hour (local time) of the daemon's nightly full pass (see reconcileOnTimer): Proton Drive's events keep everything
// in sync in between, and a full walk of a big drive takes an hour or more, during which the cloud's changes wait. A
// machine off then walks once at its first timer check after it starts again
export const FULL_PASS_HOUR = 4;
// Meta key: when a full pass last got through everything with nothing failing (Date.now()), kept across restarts so that
// a start doesn't walk everything again for it
const LAST_FULL_PASS = 'lastFullPass';
// Meta key: the entries of frozen folders published from this computer (see publish), as a JSON list of relative paths.
// Kept once uploaded too: what comes later into a published entry syncs as into any other folder, and a frozen folder
// inside one (where frozen folders hold others) freezes nothing while the entry is still uploading.
const PUBLISHED_ENTRIES = 'publishedEntries';

// The published entries as the meta PUBLISHED_ENTRIES keeps them; a value that isn't a list of names reads as none
function publishedEntries(raw: string | null): string[] {
    try {
        const parsed: unknown = JSON.parse(raw ?? '[]');
        return Array.isArray(parsed) ? parsed.filter((p): p is string => typeof p === 'string' && isSafeRelPath(p)) : [];
    } catch {
        return [];
    }
}

// A change in Proton Drive as it can be looked at again on its own after a shutdown cut its handling short: a node new or
// changed in a folder, by the node and the folder (what syncOneRemoteChange takes). Null for any other: a delete or a
// move to the trash (whose handling may have removed the local copy half way), one with no folder given, or one that
// reports changes missed
function againOnItsOwn(event: DriveEvent): [string, string] | null {
    if (
        (event.type === DriveEventType.NodeCreated || event.type === DriveEventType.NodeUpdated) &&
        !event.isTrashed &&
        event.parentNodeUid
    ) {
        return [event.nodeUid, event.parentNodeUid];
    }
    return null;
}

// The changes in Proton Drive kept at a clean stop (QUICK_AFTER_STOP): none when none was kept, null when what is kept
// can't be read (the start then walks everything)
function quickAfterStop(kept: string | null): Array<[string, string]> | null {
    if (kept === null) {
        return [];
    }
    try {
        const parsed: unknown = JSON.parse(kept);
        if (
            Array.isArray(parsed) &&
            parsed.every((entry) => Array.isArray(entry) && entry.length === 2 && entry.every((uid) => typeof uid === 'string'))
        ) {
            return parsed as Array<[string, string]>;
        }
    } catch {
        // Read as unreadable below
    }
    return null;
}

// The last FULL_PASS_HOUR o'clock (local time) at or before `now`: a full pass before it is due
export function lastFullPassHour(now: number): number {
    const at = new Date(now);
    at.setHours(FULL_PASS_HOUR, 0, 0, 0);
    if (at.getTime() > now) {
        at.setDate(at.getDate() - 1);
    }
    return at.getTime();
}
// Whether a relative path is base itself or inside it
function isSameOrUnder(relPath: string, base: string): boolean {
    return relPath === base || relPath.startsWith(`${base}/`);
}
// The status, and what everything that would make something in the folder answers, while the files are missing from it
// (see filesGone): that all of them are missing from `where` (see missingPlace), or, when only some are, the one item
// missing or how many items are
export function filesMissingMessage(
    where: string,
    missing?: { names: readonly string[]; items: number; whole: boolean; replaced?: boolean },
): string {
    const what =
        !missing || missing.whole
            ? "Proton Drive's files are"
            : missing.names.length === 1
              ? `${missing.names[0]} is`
              : `${missing.items} items are`;
    const replaced = missing?.replaced ? ' (another folder is in its place)' : '';
    return `${what} missing from ${where}${replaced}. Nothing was deleted in Proton Drive.`;
}

// Where the files are missing from, in the user's terms: the sync folder, with ~ for the home folder
export function missingPlace(syncDir: string, home: string = os.homedir()): string {
    const homeDir = home.replace(/\/+$/, '');
    if (homeDir !== '' && (syncDir === homeDir || syncDir.startsWith(`${homeDir}/`))) {
        return `~${syncDir.slice(homeDir.length)}`;
    }
    return syncDir;
}

// How long what is missing while held is taken as known by what asks often (the status, local changes, the drive): a
// sync pass and a confirmation look afresh
const FILES_MISSING_CACHE_MS = 1000;

// Meta key for the files-missing hold (see filesGone), as JSON { root, names }: set when a hold begins, and kept after it
// ends until a sync pass has looked at what is still missing (see lookAfterHold). So the hold, and that look, survive a
// restart of the daemon, and a pass that fails or is cut short leaves the look to the next one.
export const FILES_HOLD = 'filesHold';

// Meta key for which folders the records are of, as JSON { root, ids: { [key]: FolderIdentity } }: the sync folder
// (key ''), or, with an allow list (syncScope.ts), each allowed top-level folder instead (a mount of its own, while the
// home holding them may be made anew at every boot). Saved once one has records and is there, and dropped once it has
// none. Another folder in its place (a disk not mounted, its mount point left; a folder made anew) is held as missing
// (see filesGone, replacedFolders), unless it holds everything recorded in it as recorded (a restore by copy that kept
// the times). The right one back ends the hold; the user's choice about what is missing takes the new one for good.
export const FOLDER_IDS = 'folderIds';

// What the user can do about the files missing from the folder, besides waiting for them (POST /sync/files-missing):
// delete them from Proton Drive too (confirmFilesMissingDeleted), or keep them there, online-only
// (keepFilesMissingOnlineOnly)
export type FilesMissingAction = 'delete-in-cloud' | 'keep-online-only';
export const FILES_MISSING_ACTIONS: readonly string[] = ['delete-in-cloud', 'keep-online-only'] satisfies FilesMissingAction[];

// A choice about missing files (FilesMissingAction) with nothing missing, or not what the user was shown: 409
export class FilesMissingRefused extends Error {
    readonly status = 409;
    constructor(message: string) {
        super(message);
        this.name = 'FilesMissingRefused';
    }
}

// Which folder is at a path: its inode, when it was made where the file system says, and its disk; null when there is
// none, or it can't be looked at (see FOLDER_IDS)
interface FolderIdentity {
    dev: string;
    ino: string;
    born: string | null; // in ns
}

function folderIdentity(dir: string): FolderIdentity | null {
    try {
        const st = statSync(dir, { bigint: true, throwIfNoEntry: false });
        if (!st?.isDirectory()) {
            return null;
        }
        return { dev: `${st.dev}`, ino: `${st.ino}`, born: st.birthtimeNs > 0n ? `${st.birthtimeNs}` : null };
    } catch {
        return null;
    }
}

// Whether two looks found the same folder, not one made anew or another disk's. A disk's number can change when the
// computer restarts (btrfs numbers its subvolumes as it comes to them), and an inode's can be used again: when the folder
// was made settles it, where both looks know it.
function sameFolder(a: FolderIdentity, b: FolderIdentity): boolean {
    if (a.ino !== b.ino) {
        return false;
    }
    return a.born !== null && b.born !== null ? a.born === b.born : a.dev === b.dev;
}

// Whether an error of looking at a path says that nothing is there; any other (EACCES, EIO, ENOTCONN) says nothing (#714)
function saysGone(error: unknown): boolean {
    const code = (error as NodeJS.ErrnoException | null)?.code;
    return code === 'ENOENT' || code === 'ENOTDIR';
}

// Whether nothing is at a path, known so: a failure to look (EACCES, EIO) says nothing
function knownNothingAt(fullPath: string): boolean {
    try {
        return lstatSync(fullPath, { throwIfNoEntry: false }) === undefined;
    } catch (error: unknown) {
        return saysGone(error);
    }
}

// Whether a folder is there. Any failure to look counts as not there: this only ever holds back.
function isFolderAt(dir: string): boolean {
    try {
        return statSync(dir, { throwIfNoEntry: false })?.isDirectory() === true;
    } catch {
        return false;
    }
}

// Whether an entry of a folder's listing is a symbolic link, by the type the listing gives; one it gives no type for (as
// some disks do) is looked at on its own
function isSymlinkEntry(folder: string, entry: Dirent): boolean {
    const typeKnown =
        entry.isFile() ||
        entry.isDirectory() ||
        entry.isSymbolicLink() ||
        entry.isFIFO() ||
        entry.isSocket() ||
        entry.isBlockDevice() ||
        entry.isCharacterDevice();
    return typeKnown ? entry.isSymbolicLink() : lstatSync(path.join(folder, entry.name), { throwIfNoEntry: false })?.isSymbolicLink() === true;
}

// Whether an item (a path relative to a folder that is there) is in it; a link counts as there. Any failure to look
// (ENOTDIR, EACCES, …), and a path that could lead outside the folder (#536), counts as not there: this only ever holds
// back.
function itemIn(root: string, relPath: string): boolean {
    try {
        return lstatSync(localPathIn(root, relPath), { throwIfNoEntry: false }) !== undefined;
    } catch {
        return false;
    }
}

// Names for a message: "a, b and c", "a, b, c and 2 more"
function listNames(names: readonly string[], shown = 3): string {
    if (names.length <= shown) {
        return names.length <= 1 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
    }
    return `${names.slice(0, shown).join(', ')} and ${names.length - shown} more`;
}

// A hold saved in meta FILES_HOLD, or null for none (or one unreadable, which still makes the pass after it look)
function parseFilesHold(raw: string | null): { root: string; names: string[] } | null {
    try {
        const saved: unknown = JSON.parse(raw ?? 'null');
        const { root, names } = (saved ?? {}) as { root?: unknown; names?: unknown };
        if (typeof root === 'string' && Array.isArray(names) && names.every((name) => typeof name === 'string')) {
            return { root, names };
        }
    } catch {
        // Unreadable: no hold to take up
    }
    return null;
}

// A file held as cut short, held from uploading until the user decides (#300; see CutShortFile): whether
// it is an edit of an item Proton Drive has (which Put back can bring back), its size, and when it was found
export interface CutShortItem {
    relPath: string;
    existing: boolean;
    size: number;
    detectedAt: number;
}

// A conflict that can't be resolved now: 404 when there is no such conflict, 409 when it is already resolved (or being
// resolved), so that resolving never acts twice
export class ConflictRefusedError extends Error {
    constructor(
        readonly status: 404 | 409,
        message: string,
    ) {
        super(message);
        this.name = 'ConflictRefusedError';
    }
}
// How long moving the sync folder waits for what the engine is doing (an upload, a download) before giving up
const RELOCATE_HOLD_TIMEOUT_MS = 60_000;

export type EngineState = 'idle' | 'syncing' | 'paused' | 'unauthenticated' | 'error';

// keep: a pin that unhides the item first if it is hidden by its own hide (an unhide and a pin in one turn, its folders
// listed once, by the download). unpin: the item stops being kept, and that is all: what is here stays, and so do the
// marks below it, but what Proton Drive gets in it from elsewhere stays online-only (a free without the removal)
export type AvailabilityAction = 'pin' | 'free' | 'hide' | 'unhide' | 'keep' | 'unpin';
const AVAILABILITY_ACTIONS: readonly string[] = ['pin', 'free', 'hide', 'unhide', 'keep', 'unpin'] satisfies AvailabilityAction[];
// How often a sync pass also crawls the folders that are online-only here (see reconcilePasses)
const ONLINE_ONLY_CRAWL_EVERY = 10;
// The new files a walk downloads, left going while it goes on into the next folders, instead of each folder waiting for
// its own before its subfolders: only in a pin of a folder that had nothing here, neither a copy nor a record (see
// downloadPinned), where each of them only adds a file where there was none, in a tree nothing else here touches. Only
// new files and new folders go on so: anything else the walk meets (changed in Proton Drive or here while it went on)
// waits for every one of them, so it is reached as it was when all went one by one. Its first failure that ends a pass
// (offline, say: itemFailed throws it) ends the walk at its next step, as it would have at the folder's end. Whoever
// started the walk waits for every one of them (settled) before it is over.
class WalkDownloads {
    private readonly pending = new Set<Promise<void>>();
    private failure: { error: unknown } | null = null;

    add(download: Promise<void>): void {
        const tracked: Promise<void> = download
            .catch((error: unknown) => {
                this.failure ??= { error };
            })
            .finally(() => this.pending.delete(tracked));
        this.pending.add(tracked);
    }

    throwIfFailed(): void {
        if (this.failure) {
            throw this.failure.error;
        }
    }

    // Once every download is over (those added meanwhile too); its first failure is thrown then
    async settled(): Promise<void> {
        while (this.pending.size > 0) {
            await Promise.allSettled([...this.pending]);
        }
        this.throwIfFailed();
    }
}

// The listing of a subfolder a walk goes into next, fetched ahead of it (see LISTINGS_AHEAD). `children` is null if it was
// never asked for (the walk got there first, moved on, or was paused or ended) or failed: the walk lists the folder itself
// then. `askedAt` and `changesAt` are the clocks and the count of changes to Proton Drive (cloudChangesSeen) when it was
// asked for.
interface ListingAhead {
    node: NodeEntity;
    started: boolean;
    cancelled: boolean;
    askedAt: ListingAheadClocks;
    changesAt: number;
    children: Promise<NodeEntity[] | null>;
}

// A listing fetched ahead is timed by two clocks (see freshListingAhead): the wall clock, which goes on while the computer
// sleeps but can be set back or on, and the monotonic one, which can't, but stands still while it sleeps
interface ListingAheadClocks {
    wall: number;
    monotonic: number;
}

// A remote folder absent from this computer, found by a sync pass
interface OnlineOnlyFolder {
    node: NodeEntity;
    relPath: string;
}

// One child of a folder as Proton Drive has it, for the app's Choose files (#569): hidden by its own hide or one
// above; partly (a folder with something hidden below it); online (not hidden, but none of it on this computer: online
// only); some (a folder with some of it here and some online only); or here
export interface RemoteChild {
    name: string;
    type: 'file' | 'folder';
    size?: number;
    state: 'hidden' | 'partly' | 'online' | 'some' | 'here';
}

// What `proton_drive publish` did (see publish): published (it uploads now), published already (its upload is looked at
// again), or in Proton Drive already (nothing to do); with the words to say it
export interface PublishResult {
    state: 'published' | 'already-published' | 'in-cloud';
    message: string;
}

export interface AvailabilityResult {
    state: ItemAvailability;
    // What Free up space left on this computer (things not in Proton Drive yet, or the folders holding them); not what
    // a free with keepPinned leaves because it is marked Always keep
    kept: string[];
    // Why a hide was refused, or null
    refused: string | null;
}

// What getStatus() reads that the engine sets as it goes: kept behind accessors that tell the status stream
interface ObservedStatus {
    state: EngineState;
    currentAction: string | null;
    lastSyncAt: number | null;
    lastError: string | null;
    filesHold: { root: string; names: string[] } | null;
    accountMismatch: { message: string } | null;
}

export class ProtonDriveSyncEngine {
    // Called whenever what getStatus() shows may have changed (the daemon's status stream: src/daemon/statusStream.ts).
    // Each field and collection getStatus() reads tells it as it changes (the accessors below, ObservedMap/ObservedSet),
    // and so do the settings (stateDb.onSettingsChange) and the transfers' progress.
    onStatusChange: () => void = () => {};
    private readonly statusChanged = () => this.onStatusChange();
    private observed: ObservedStatus = {
        state: 'idle',
        currentAction: null,
        lastSyncAt: null,
        lastError: null,
        filesHold: null,
        accountMismatch: null,
    };
    private get state(): EngineState {
        return this.observed.state;
    }
    private set state(value: EngineState) {
        this.observe('state', value);
    }
    private get currentAction(): string | null {
        return this.observed.currentAction;
    }
    private set currentAction(value: string | null) {
        this.observe('currentAction', value);
    }
    private get lastSyncAt(): number | null {
        return this.observed.lastSyncAt;
    }
    private set lastSyncAt(value: number | null) {
        this.observe('lastSyncAt', value);
    }
    private get lastError(): string | null {
        return this.observed.lastError;
    }
    private set lastError(value: string | null) {
        this.observe('lastError', value);
    }
    // Where files went missing (see the filesHold notes below)
    private get filesHold(): { root: string; names: string[] } | null {
        return this.observed.filesHold;
    }
    private set filesHold(value: { root: string; names: string[] } | null) {
        this.observe('filesHold', value);
    }
    // Signed in to another account than the records are of (see recordsAreOf): nothing is synced until the user chooses
    private get accountMismatch(): { message: string } | null {
        return this.observed.accountMismatch;
    }
    private set accountMismatch(value: { message: string } | null) {
        this.observe('accountMismatch', value);
    }
    private observe<K extends keyof ObservedStatus>(key: K, value: ObservedStatus[K]): void {
        if (this.observed[key] !== value) {
            this.observed[key] = value;
            this.statusChanged();
        }
    }
    private rootNode: NodeEntity | null = null;
    private activeTransfers = new ObservedMap<string, ActiveTransfer>(this.statusChanged);
    // Local paths known to be waiting to upload (watcher, or sync pass scan), cleared once synced, deleted,
    // or cut short. Rolled up into folder emblems so ancestor folders show syncing while children wait to upload (#53).
    private readonly pendingUploads = new ObservedSet<string>(this.statusChanged);
    // Downloads of the sync's own that wait for room on this computer's disk (see roomToDownload), by path: what each
    // needs, its node and folder (synced on its own once room may have come: see roomMayHaveCome), and the pass that last
    // found it so (one that didn't drops it). Never a failure: nothing here changed for it
    private readonly waitingForRoom = new ObservedMap<string, { bytes: number; uid: string; parentUid: string; pass: number }>(
        this.statusChanged,
    );
    // What the downloads under way are still to put on the disk, by transfer (see roomToDownload)
    private readonly roomPromised = new Map<string, number>();
    // Calls off the look at what waits for room scheduled after a delete here (see roomMayHaveCome)
    private roomLookScheduled: (() => void) | null = null;
    private diskUnreadLogged = false;
    // Nodes whose move or rename was given up on (or refused), or whose trash was skipped because the node moved
    // elsewhere (#460), while the remote index has yet to follow Proton Drive: until the index reflects the cloud
    // again, an rmdir whose listing started while the op was pending still counts the child in its old folder (#466).
    private readonly givenUpMoves = new Set<string>();
    private watcher: LocalFolderWatcher;
    private unsubscribeDriveEvents: (() => void) | null = null;
    private reconcileRunning = false;
    private reconcileQueued = false;
    // Recorded items the sync pass under way found gone from here: decided once it has walked everything, so that one
    // moved to a folder it reaches later is followed there rather than trashed (see settleGoneDuringPass)
    private passGone: Array<{ relPath: string; remoteNode: NodeEntity }> | null = null;
    // A look at the sync folder for where recorded items went (see unrecordedByIdentity) that hasn't started yet: a look
    // asked for meanwhile joins it, as it is still taken after what asked for it was seen
    private identityScan: { since: number; started: boolean; result: Promise<Map<string, string[]>> } | null = null;
    // The last such look that started: when (as the count of local changes reported by then), from what cutoff, and what
    // it found. A deletion reported before it started is answered by it (see unrecordedByIdentity)
    private lastIdentityScan: { startedAt: number; since: number; result: Promise<Map<string, string[]>> } | null = null;
    // Local changes reported so far (see handleLocalFileChange), and the count when each path was last reported
    private localReports = 0;
    private readonly reportedAt = new Map<string, number>();
    // Changes in Proton Drive that came while a pass (or a pin's download) was running, by node: each synced on its own
    // once it is over (see syncOneRemoteChange), instead of another pass over everything
    private readonly quickAfterPass = new Map<string, string>();
    // Those of them a sync pass already let through between two folders of its walk (see yieldToChanges) that are still
    // waiting (they needed a pass, say): each is tried once a walk, unless a new event of it comes in
    private readonly triedDuringWalk = new Set<string>();
    private readonly fullPassLoggedAt = new Map<string, number>(); // By reason
    private readonly nothingLoggedAt = new Map<string, number>(); // By reason
    // Full sync passes since start(). Folders that aren't on this computer are listed for the remote index only on
    // some passes (ruling R17): the first after start, one after a TreeRefresh or FastForward event, and every
    // ONLINE_ONLY_CRAWL_EVERY-th pass. Between them, change events re-list just the folder they happen in.
    private reconcilePasses = 0;
    private onlineOnlyCrawlDue = true;
    private syncingFolders = new ObservedSet<string>(this.statusChanged);
    private localQueue = new Map<string, Promise<void>>();
    // Availability changes (setAvailability, and finishing pending hides) and removals after a cloud delete run one at a
    // time on this chain, and local change handling waits for them: a deletion seen while the records still exist would
    // read as the user deleting synced files.
    private availabilityRun: Promise<void> = Promise.resolve();
    // An availability change asked for is put on availabilityRun once this has settled, that of the change asked for
    // just before it: so they take their turns in the order asked, each once it is found in Proton Drive
    private availabilityEntry: Promise<void> = Promise.resolve();
    // What is on availabilityRun, in order, the first one taking its turn: for the log, what a change waited behind
    private readonly availabilityTurns: Array<{ what: string }> = [];
    // How many availability changes were asked for per node uid: a later one supersedes an earlier one on the same item
    // that is still waiting or running (an unhide stops a hide's removal, a pin stops a free's).
    private availabilityAsks = new Map<string, number>();
    // Local copies removed by Free up space, Hide or a cloud delete, or moved away to follow a cloud rename (see
    // recordSynced). While a removal runs, the paths it has dropped records for, and the subtrees it moved away, are in
    // runningRemovals; when it ends they become a batch numbered by localRemovals, the count of finished removals. A
    // batch is kept while some work that began before it is still running (workSince counts the running work by the
    // count it began at).
    private localRemovals = 0;
    private runningRemovals = new Set<TakenAway>();
    private removalBatches: Array<{ n: number; takenAway: TakenAway }> = [];
    private workSince = new Map<number, number>();
    private readonly index: RemoteIndex;
    private readonly policy: AvailabilityPolicy;
    // The entries of frozen folders published from here (see publish), kept as the meta PUBLISHED_ENTRIES has them
    private readonly published: Set<string>;
    // What changed, for the file manager's emblems (see StateEvents and the control socket's /fm/events)
    readonly stateEvents: StateEvents;
    // Renames and moves made here that Proton Drive has yet to get, and the replay of them:
    // one at a time (replayRun), again when asked meanwhile (replayAgain), and, when asked during a sync pass, once its
    // walk is over (replayAfterPass): between two listings of its crawl of online-only folders, or after the pass (#235)
    private readonly journal: RemoteOpsJournal;
    private replayRun: Promise<void> | null = null;
    private replayAgain = false;
    private replayAfterPass = false;
    // Local changes handled at once, and the look of each path waiting for its turn (see handleLocalFileChange)
    private readonly localChangeSlots: Slots;
    // New files a sync pass downloads at once (see NEW_DOWNLOAD_CONCURRENCY), and the large ones among them (see
    // LARGE_DOWNLOAD_BYTES): a large one takes one of each
    private readonly newDownloadSlots: Slots;
    // New files a sync pass uploads at once (see NEW_UPLOAD_CONCURRENCY)
    private readonly newUploadSlots: Slots;
    private readonly largeDownloadSlots: Slots;
    private readonly largeDownloadBytes: number;
    // The new files being downloaded, by node: the same file met at another path meanwhile (moved in Proton Drive while
    // a walk went on, see WalkDownloads) waits for it, and is then looked at as anything else is
    private readonly newDownloadsByUid = new Map<string, Promise<void>>();
    // Listings of the subfolders a walk goes into next, fetched ahead of it (see LISTINGS_AHEAD): how many, at most that
    // many on their way at once (at any depth), and the clocks their age is told by
    private readonly listingsAhead: number;
    private readonly listingAheadSlots: Slots;
    // The same for an unhide's read of what it unhid, so that it never waits for a sync pass's listings
    private readonly availabilityListingSlots: Slots;
    private readonly listingAheadNow: () => ListingAheadClocks;
    // Changes to Proton Drive seen so far: each event come in from it, and the start and the end of each change this
    // engine makes to it (see watchCloudChanges), with how many of those are under way. A listing fetched ahead is not
    // asked for while one is, nor used once one has begun or ended, or an event come in, since it was (see
    // freshListingAhead): Proton Drive's own events come in every 30 s at best, too late to tell of what this engine did.
    private cloudChangesSeen = 0;
    // When a change in Proton Drive was last told in full, and how many came since (see tellCloudChange)
    private cloudChangeToldAt = 0;
    private cloudChangesUntold = 0;
    private ownChangesRunning = 0;
    private readonly ownChanges: CloudChangeWatch = {
        began: () => {
            this.cloudChangesSeen += 1;
            this.ownChangesRunning += 1;
        },
        ended: () => {
            this.ownChangesRunning -= 1;
            this.cloudChangesSeen += 1;
        },
    };
    // What the engine reads from and changes in Proton Drive: the SDK's client, with its changes watched as above
    private readonly sdk: ProtonDriveClient;
    private readonly quickRemoteChanges: boolean;
    private readonly onCloudChanged: () => void;
    // What this computer changed in Proton Drive in the last few minutes (the versions its records moved on from, its
    // uploads, the nodes it trashed), so that an answer from before such a change isn't taken for one made elsewhere
    private readonly recentOwnChanges: RecentOwnChanges;
    private readonly localWaiting = new Map<string, Promise<void>>();
    // Stopped: changes still waiting for their turn do nothing when it comes
    private stopped = false;
    // Started (the daemon's engine), and not stopped since: only then is a failed pass tried again (see schedulePassRetry),
    // as a CLI's engine is never started and its process ends after its pass
    private running = false;
    // The retry of a pass that failed whole, waiting (see schedulePassRetry), and the wait it was given
    private passRetry: { cancel: () => void } | null = null;
    private passRetryDelayMs = 0;
    // The event subscriptions failed to start: started again after the next pass that gets through
    private subscriptionsDown = false;
    // Held while the files move to a new sync folder (see holdForMove): nothing new starts, and
    // inFlight counts what started before, which the move waits for
    private held = false;
    private inFlight = 0;
    // Everything known acted on: since a pass got through everything, or a fast start (see fastStart), nothing failed
    // (an item, a cloud change being handled). What a clean stop is recorded by (recordCleanStop)
    private consistent = false;
    // Whether consistency was lost (loseConsistency) while a pass ran: the pass may have gone past what it was lost for,
    // so it isn't consistent once over either, and the next one is owed
    private inconsistentDuringPass = false;
    // Stopped for the daemon's shutdown (see stop): a pass running stops at its next folder or item
    private shuttingDown = false;
    // The changes in Proton Drive that waited for a pass the last stop cut short (QUICK_AFTER_STOP), synced on their own
    // by a start that catches up (fastStart); a walk sees them anyway
    private resumedQuick: Array<[string, string]> = [];
    // The changes in Proton Drive being handled now, each by its node and its folder, or null for one that can't be looked
    // at again on its own (a delete, a change with no folder given): at a shutdown, those still under way are kept for the
    // next start, as quickAfterPass's are (see recordCleanStop), so that it looks at them again rather than walking
    // ('none' for FastForward, which changes nothing: nothing to look at again)
    private readonly handlingChanges = new Map<object, [string, string] | null | 'none'>();
    // What waited to upload or to be looked at here at the timer's last check (see reconcileOnTimer)
    private localWaitingAtLastCheck = new Set<string>();
    // A start after a clean stop that couldn't look up the drive's root (offline, a timeout, a 429 or 5xx), so it
    // couldn't catch up (fastStart): the next pass on the timer catches up instead of walking everything, unless
    // something since could have been missed by the events (see catchUpLater). Kept in memory only: the clean stop was
    // taken from the database at start, so a crash from then on still makes the next start walk everything
    private catchUpPending = false;
    // The move marker last found set (see holding), so that it is logged once
    private markerSeen: string | null = null;
    // The files-missing hold (see filesGone): the local root, and the recorded items missing when it began (top-level
    // items, or, held again after a hold, the topmost missing items at any depth: see lookAfterHold). Saved in meta
    // FILES_HOLD too; a hold saved by an earlier run is looked at once (filesHoldResumed).
    // (filesHold: an accessor above, for the status stream)
    private filesHoldResumed = false;
    private filesGoneSaid: string | null = null; // where the hold was last told about, so it is said once
    // Whether the account signed in to was checked to be the records' since the engine started: until then, local and
    // cloud changes and the journal wait for a pass, which checks it first (#35)
    private accountVerified = false;
    // Moved on at every stop and start: a root lookup begun before one never fills the cache, nor checks the account,
    // after it (a sign-out and a sign-in to another account may lie between)
    private accountGeneration = 0;
    private readonly summaryStats = cachedFor(STATUS_STATS_MAX_AGE_MS, () => this.stateDb.getSummaryStats());
    private filesGoneError: string | null = null; // the lastError the hold set, which ending it clears
    private missingKnown: { hold: object; at: number; missing: MissingItems } | null = null; // see stillMissing
    // Missing items the user said were deleted on purpose, for the next sync pass to take for deletes
    private missingConfirmed: { root: string; names: Set<string> } | null = null;
    // Conflicts being resolved by hand right now, so that a second request for the same one is refused
    private readonly resolvingConflicts = new Set<number>();
    // The paths of conflicts being resolved right now, by hand or by the strategy in a sync pass: never both at once,
    // or the strategy would act against the user's choice and the row would say what didn't happen (#77)
    private readonly manualResolvingPaths = new Set<string>();
    private readonly strategyResolvingPaths = new Set<string>();
    // The conflict copy a keep-both made of a file (by its path), and of what content, until that keep-both finishes or
    // the file's conflict is over some other way (resolved by hand, or the file synced): a retry after its download failed
    // goes on from it rather than make another (#25)
    // Files whose keep-both waits for them to stop changing, already said in the log (see handleFileConflict)
    private readonly keepBothDeferred = new Set<string>();
    private readonly keepBothCopies = new Map<string, { copyRelPath: string; sha1: string }>();
    // Items that keep failing in sync passes (#18), by path: the error last logged for each (logged once until it
    // changes), and how many times in a row each failed and when a pass tries it again (backoff). Both go when the item
    // syncs, or changes here.
    private readonly loggedFailures = new Map<string, string>();
    private readonly failingItems = new Map<string, { message: string; failures: number; retryAt: number }>();
    // The items the last pass couldn't sync, while the status says so (lastError is passFailureError): once all have
    // synced on their own (an event, the watcher), the message goes, so a problem gone is not shown as needing the user
    private passFailedPaths = new Set<string>();
    private passFailureError: string | null = null;
    // Local files waiting to stay as they are before they upload (see stillBeingWritten): what they were at the last look
    // (size and times), since when (by the settle clock), how long they must stay so, and the next look
    // A file let through (settled) is kept a while with what it was then, so that looking at it again doesn't wait
    private readonly settlingFiles = new Map<
        string,
        {
            seen: string;
            since: number;
            quietMs: number;
            changingSince: number;
            settled: boolean;
            // Let through only because it had changed for SETTLE_MAX_WAIT_MS, not because it went quiet: still being
            // written, as far as anyone knows (see stillChangingWhenLetThrough)
            forced?: boolean;
            cancel: () => void;
        }
    >();
    // Files written to as they uploaded, by how many uploads in a row: the SDK refused what was read, or it read a copy the
    // file has moved on from since. From the first on, the next upload reads a copy taken at one moment (see
    // copyToUploadFrom), and from the second on the waits grow (see settleWaits). Never cleared by a write the watcher
    // reports, as writing is what these files keep doing: by an upload during which the file stayed as it was, or the file
    // going (forgetSettling). In memory only
    private readonly changedAsUploaded = new Map<string, number>();
    // Looks again at settling files that are running now (stop() waits for them)
    private readonly runningLooks = new Set<Promise<void>>();
    // Hidden items being shown again because a file was made in them here (see showForFileMade), by path
    private readonly showing = new Set<string>();
    // Cancels the timer that ends a timed pause (see setPaused), while one is set
    private cancelPauseTimer: (() => void) | null = null;

    constructor(
        sdk: ProtonDriveClient,
        private readonly eventsManager: EventsManager,
        private readonly auth: { isLoggedIn(): boolean },
        private readonly stateDb: SyncStateDatabase,
        private readonly logger: Logger,
        private readonly options: {
            moveToDesktopTrash?: MoveToDesktopTrash;
            moveSeams?: MoveSeams; // for tests: moving the sync folder
            // How many local changes are handled at once (LOCAL_CHANGE_CONCURRENCY; for tests)
            localChangeConcurrency?: number;
            // How many new files a sync pass downloads at once in one folder (NEW_DOWNLOAD_CONCURRENCY; for tests)
            newDownloadConcurrency?: number;
            newUploadConcurrency?: number;
            passRetry?: { firstMs?: number; schedule?: (run: () => void, delayMs: number) => () => void }; // for tests
            // From what size a new file is large, and how many of those at once (LARGE_DOWNLOAD_BYTES; for tests)
            largeDownload?: { bytes: number; concurrency: number };
            // Listings a walk fetches ahead (see LISTINGS_AHEAD): how many (0: none), and the clocks their age is told by
            // (Date.now and the monotonic performance.now by default); for tests
            listingsAhead?: { count?: number; now?: () => ListingAheadClocks };
            // Whether a change in Proton Drive to one item is synced on its own (see syncOneRemoteChange); false: a
            // pass, as before (for tests). Proton answering with the state from before this computer's own change
            // undoes nothing either way (see recentOwnChanges)
            quickRemoteChanges?: boolean;
            // For tests: the clock the window of recentOwnChanges runs on (a monotonic one, performance.now, by default)
            recentOwnChangesClock?: () => number;
            // Called once this computer has changed something in Proton Drive (an upload or a trash): the daemon tells
            // the user's other computers to look now (see PeerPing)
            onCloudChanged?: () => void;
            // For tests: when the coalesced state changes go out (see StateEvents)
            stateEventSchedule?: (run: () => void, delayMs: number) => () => void;
            // For tests: how long what is missing while held is taken as known (FILES_MISSING_CACHE_MS; see stillMissing)
            filesMissingCacheMs?: number;
            // How long a changed file must stay as it is before it uploads (see stillBeingWritten); quietMs 0 uploads
            // at once. For tests: the clock it is timed by, and how the look once it should have settled is scheduled.
            settle?: {
                quietMs?: number;
                maxQuietMs?: number;
                maxWaitMs?: number;
                now?: () => number;
                schedule?: (run: () => Promise<void>, delayMs: number) => () => void;
            };
            // The free bytes of the disk a folder is on (statfs by default; for tests, see roomToDownload)
            diskFree?: (dir: string) => Promise<number>;
            // The computer's mount points, absolute paths (the kernel's list by default; for tests, see PROTONDRIVE_MOUNTED)
            mountPoints?: () => Set<string>;
            // For tests: the clock a timed pause is timed by, and how its end is scheduled (see setPaused)
            pauseClock?: {
                now?: () => number;
                schedule?: (run: () => Promise<void>, delayMs: number) => () => void;
            };
        } = {},
    ) {
        this.sdk = watchCloudChanges(sdk, this.ownChanges);
        this.index = new RemoteIndex(this.stateDb.connection);
        // What of the folder syncs at all (syncScope.ts), from the environment; a malformed value stops here, before anything
        this.published = new Set(publishedEntries(this.stateDb.getMeta(PUBLISHED_ENTRIES)));
        configureSyncScope(
            scopeFromEnv(),
            (relPath) => this.index.getByPath(relPath) !== null,
            (relPath) => this.published.has(relPath),
            (relPath) => (options.mountPoints ?? mountPoints)().has(path.join(this.localRoot(), relPath)),
        );
        this.policy = new AvailabilityPolicy(this.stateDb.connection, this.index);
        this.localChangeSlots = new Slots(options.localChangeConcurrency ?? LOCAL_CHANGE_CONCURRENCY);
        this.newDownloadSlots = new Slots(options.newDownloadConcurrency ?? NEW_DOWNLOAD_CONCURRENCY);
        this.newUploadSlots = new Slots(options.newUploadConcurrency ?? NEW_UPLOAD_CONCURRENCY);
        this.largeDownloadSlots = new Slots(options.largeDownload?.concurrency ?? LARGE_DOWNLOAD_CONCURRENCY);
        this.largeDownloadBytes = options.largeDownload?.bytes ?? LARGE_DOWNLOAD_BYTES;
        this.listingsAhead = options.listingsAhead?.count ?? LISTINGS_AHEAD;
        this.listingAheadSlots = new Slots(Math.max(1, this.listingsAhead));
        this.availabilityListingSlots = new Slots(Math.max(1, this.listingsAhead));
        this.listingAheadNow = options.listingsAhead?.now ?? (() => ({ wall: Date.now(), monotonic: performance.now() }));
        this.quickRemoteChanges = options.quickRemoteChanges ?? true;
        this.onCloudChanged = options.onCloudChanged ?? (() => {});
        this.recentOwnChanges = new RecentOwnChanges(options.recentOwnChangesClock);
        this.stateEvents = new StateEvents(options.stateEventSchedule ? { schedule: options.stateEventSchedule } : {});
        const changed = (relPath: string, subtree: boolean) =>
            subtree ? this.stateEvents.touchSubtree(relPath) : this.stateEvents.touch(relPath);
        this.index.onChange = changed;
        this.policy.onChange = changed;
        this.stateDb.onChange = changed;
        this.stateDb.onReset = () => this.stateEvents.reset();
        this.stateDb.onSettingsChange = this.statusChanged;
        this.journal = new RemoteOpsJournal(this.stateDb.connection);
        this.watcher = new LocalFolderWatcher(
            () => this.localRoot(),
            (relPath) =>
                matchesIgnorePatterns(relPath, this.stateDb.getSettings().ignorePatterns) ||
                this.policy.hiddenBy(relPath)?.hide === 'hidden', // a folder being hidden still uploads its changes
            async (ev) => {
                await this.handleLocalFileChange(ev.relPath);
            },
            undefined,
            {
                isHidden: (relPath) =>
                    !matchesIgnorePatterns(relPath, this.stateDb.getSettings().ignorePatterns) &&
                    this.policy.hiddenBy(relPath)?.hide === 'hidden',
                onFileMade: (ev) => this.showForFileMade(ev.relPath),
            },
            this.logger,
        );
    }

    // A file made on this computer in an item hidden from it (a download saved into a hidden folder, say) shows that item
    // again, as Choose files would: an unhide, after which the file uploads, as anything made here does (the unhide
    // looks at what was saved there meanwhile). Each hide above it is undone in turn. A file with a
    // record is no new one: a copy a hide cut short left behind, which the hide takes up again.
    private async showForFileMade(relPath: string): Promise<void> {
        for (let shown = 0; shown < 64; shown++) {
            const hidden = this.policy.hiddenBy(relPath);
            if (hidden?.hide !== 'hidden' || this.stateDb.getItemByPath(relPath) || this.showing.has(hidden.relPath)) {
                return;
            }
            const st = await lstat(this.localPath(relPath)).catch(() => null);
            if (!st?.isFile()) {
                return;
            }
            this.showing.add(hidden.relPath);
            try {
                this.logger.info(`${relPath} was made on this computer in ${hidden.relPath}, hidden from it: shown again, so it syncs`);
                await this.setAvailability(hidden.relPath, 'unhide');
            } catch (error: unknown) {
                this.logger.warn(`Could not show ${hidden.relPath} again for ${relPath}, made in it: ${error}`);
                return;
            } finally {
                this.showing.delete(hidden.relPath);
            }
            if (this.policy.hiddenBy(relPath)?.relPath === hidden.relPath) {
                return; // Not unhidden (hidden by a folder above meanwhile, say): nothing more to do here
            }
        }
    }

    // Where the engine keeps files: the sync folder
    localRoot(): string {
        return this.stateDb.getSettings().syncDir;
    }

    // The path on disk of an item of the local root. Every path made from a record's, the remote index's or Proton
    // Drive's relative path comes through here (or localPathIn, with the root taken once): one that could lead outside the
    // root, or names no item in it, throws UnsafeLocalPathError (#536). Whoever asked skips the item, and the error is
    // logged: it is never taken for the item being gone, here or in Proton Drive.
    private localPath(relPath: string): string {
        return localPathIn(this.localRoot(), relPath);
    }

    // Whether a node's name can't be one on this computer (see remoteNameProblem, #536): such a node, and everything in
    // it, is left out of what is synced, indexed, listed in the drive and downloaded. Said once per node, by its uid, in
    // the log and in the activity (the name only quoted: it is someone else's text). `folderRel` is where it was found,
    // when known.
    private skipsName(node: NodeEntity, folderRel?: string): boolean {
        const name = getName(node);
        const problem = remoteNameProblem(name);
        if (problem === null) {
            return false;
        }
        if (!this.unsafeNamesTold.has(node.uid)) {
            this.unsafeNamesTold.add(node.uid);
            const kind = node.type === NodeType.Folder ? 'folder' : 'file';
            const where = folderRel === undefined ? '' : ` in ${folderRel === '' ? 'My files' : folderRel}`;
            this.logger.warn(
                `Skipping a ${kind}${where} (${node.uid}) named ${quotedName(name)}: ${problem}, so it can't be a ${kind} on this computer. It stays in Proton Drive`,
            );
            this.stateDb.logActivity({
                action: 'error',
                localRelPath: folderRel || '/',
                details: `Not synced: a ${kind} in Proton Drive is named ${quotedName(name)}, which can't be a name on this computer (${problem}). It stays in Proton Drive; rename it there to sync it`,
            });
        }
        return true;
    }

    // Notes a symbolic link skipped inside the local root once per path, in the log and in Activity (#540), at most
    // MAX_SYMLINKS_TOLD of them, then once for all the others. What a sync before links were skipped recorded through the
    // link is no longer acted on, first (see dropRecordsAtLink, #578).
    private noteSkippedSymlink(relPath: string): void {
        const dropped = this.dropRecordsAtLink(relPath);
        if (this.skippedSymlinksTold.has(relPath)) {
            return;
        }
        if (this.skippedSymlinksTold.size >= MAX_SYMLINKS_TOLD) {
            if (!this.skippedSymlinksOverflowTold) {
                this.skippedSymlinksOverflowTold = true;
                this.logger.warn("Skipping more symbolic links: symbolic links aren't synced and stay on this computer");
                this.stateDb.logActivity({
                    action: 'error',
                    localRelPath: '/',
                    details: "Not synced: more symbolic links in the sync folder were skipped. Symbolic links aren't synced and stay on this computer",
                });
            }
            return;
        }
        this.skippedSymlinksTold.add(relPath);
        this.logger.warn(`Skipping symbolic link ${quotedName(relPath)}: symbolic links aren't synced and stay on this computer`);
        const before = dropped > 0 ? '. What was synced through it before stays in Proton Drive as it is, no longer synced from here' : '';
        this.stateDb.logActivity({
            action: 'error',
            localRelPath: relPath,
            details: `Not synced: ${quotedName(relPath)} is a symbolic link. Symbolic links aren't synced and stay on this computer${before}`,
        });
    }

    // A symbolic link inside the local root at a recorded path, or above one (#578). A sync before #540 followed links,
    // and recorded what it synced through one as for any other item. Nothing syncs through a link any more, so those
    // records only mislead: the items read as synced, and once the link is removed or replaced, as the user deleting
    // what was synced, which trashes the cloud copies. So they are dropped, the first time the link is seen, before
    // anything acts on them. Only the records go: nothing on disk is touched (the link and what it leads to included),
    // and nothing in Proton Drive. What Proton Drive has there is new to this computer from then on, as anything never
    // synced here is: online only, or downloaded where it is kept here once the link is gone; never trashed for it.
    // Said once per link (its records are gone after), in the log. Answers how many records went.
    private dropRecordsAtLink(linkRel: string): number {
        let count = 0;
        try {
            count = this.stateDb.countItemsUnder(linkRel);
            if (count === 0 || !lstatSync(this.localPath(linkRel), { throwIfNoEntry: false })?.isSymbolicLink()) {
                return 0;
            }
            this.stateDb.removeItemByPath(linkRel);
        } catch (error: unknown) {
            this.logger.warn(`Could not drop the records under symbolic link ${quotedName(linkRel)}: ${error}`);
            return 0;
        }
        if (this.linkRecordsDropsTold < MAX_SYMLINKS_TOLD) {
            this.linkRecordsDropsTold += 1;
            this.logger.warn(
                `Dropped the records of ${count} ${count === 1 ? 'item' : 'items'} at or under symbolic link ${quotedName(linkRel)}, synced through it before symbolic links were skipped: nothing on this computer or in Proton Drive was changed, and what Proton Drive has there stays as it is`,
            );
        } else if (this.linkRecordsDropsTold === MAX_SYMLINKS_TOLD) {
            this.linkRecordsDropsTold += 1;
            this.logger.warn(
                'Dropped the records under more symbolic links, synced through them before symbolic links were skipped: nothing on this computer or in Proton Drive was changed',
            );
        }
        return count;
    }

    // Each symbolic link inside the local root at a recorded path or above one, found from the records, has its records
    // dropped (see dropRecordsAtLink, #578), and is noted as skipped. At each start, before anything reads the records:
    // a link removed or replaced while the daemon was stopped is found no more, and the watcher's first report of it, or
    // the first pass, would take what was behind it for deleted. Also before the first pass of an engine that wasn't
    // started (the CLI's). Each folder on the records' paths is listed once, by the types its listing gives (no look at
    // each file: a start with many records stays quick); one that can't be listed (missing, not a folder) holds no link.
    private dropRecordsAtLinks(): void {
        this.linksLookedAt = true;
        const root = this.localRoot();
        const linksIn = new Map<string, Set<string> | null>(); // the names of the links in each folder listed
        const linkNamesIn = (folderRel: string): Set<string> | null => {
            let names = linksIn.get(folderRel);
            if (names === undefined) {
                names = null;
                try {
                    const folder = localPathIn(root, folderRel);
                    names = new Set();
                    for (const entry of readdirSync(folder, { withFileTypes: true })) {
                        if (isSymlinkEntry(folder, entry)) {
                            names.add(entry.name);
                        }
                    }
                } catch {
                    names = null; // Missing, not a folder, or can't be read: nothing below it is looked at
                }
                linksIn.set(folderRel, names);
            }
            return names;
        };
        const links = new Set<string>();
        let paths: string[];
        try {
            paths = this.stateDb.getAllItemPaths();
        } catch (error: unknown) {
            this.logger.warn(`Could not look for symbolic links at the records' paths: ${error}`);
            return;
        }
        for (const relPath of paths) {
            let folder = '';
            for (const name of relPath.split('/')) {
                const names = linkNamesIn(folder);
                if (names === null) {
                    break;
                }
                const rel = folder ? `${folder}/${name}` : name;
                if (names.has(name)) {
                    links.add(rel);
                    break;
                }
                folder = rel;
            }
        }
        for (const link of links) {
            this.noteSkippedSymlink(link);
        }
    }

    // A folder of PROTONDRIVE_MOUNTED with nothing mounted there is left out of the sync until its disk is back
    // (syncScope.ts): said once each time it goes, in the log and by a notification, at the start of a pass
    private tellUnmounted(): void {
        const now = unmountedFolders();
        for (const folder of now) {
            if (this.unmountedSaid.has(folder)) continue;
            const message = `${quotedName(folder)} is a disk's folder, and nothing is mounted there: it is left out of the sync until the disk is back. Nothing in it is uploaded, downloaded or deleted.`;
            this.logger.warn(message);
            this.stateDb.logActivity({ action: 'error', localRelPath: folder, details: message });
            sendDesktopNotification({
                title: 'Proton Drive: a disk is missing',
                body: message,
                urgency: 'critical',
                enabled: this.stateDb.getSettings().notificationsEnabled,
            });
        }
        const back = [...this.unmountedSaid].filter((folder) => !now.includes(folder));
        for (const folder of back) {
            this.logger.info(`${quotedName(folder)} is mounted again: it syncs as before`);
        }
        this.unmountedSaid = new Set(now);
        if (back.length > 0) {
            // Its disk's files were never watched nor walked: the watchers start afresh, and the next pass walks them
            this.loseConsistency();
            if (this.unsubscribeDriveEvents) {
                this.watcher.stop();
                void this.watcher.start().catch(() => {});
            }
        }
    }
    private unmountedSaid = new Set<string>();

    // The records under paths the ignore patterns now cover, as a path synced before it was ignored leaves them (a folder
    // another app syncs now, say): dropped, so nothing acts on them any more. Above all a delete in Proton Drive, which
    // would otherwise take their local copies, now that app's files, with it. Only rows go: nothing on disk is looked at
    // or touched for them, and nothing in Proton Drive. Should the path stop being ignored, it syncs afresh as one both
    // sides have (both kept where they differ). Looked at once at a start, then whenever the patterns change.
    private dropIgnoredRecords(): void {
        const patterns = this.stateDb.getSettings().ignorePatterns;
        const key = JSON.stringify(patterns);
        if (key === this.ignoredRecordsDroppedFor) {
            return;
        }
        let dropped: string[];
        try {
            // The user's patterns only: the sync scope's frozen folders turn on what the remote index holds, which a
            // listing still under way leaves short (a record there is no less synced for it)
            dropped = this.stateDb.dropItemsUnderMatching((relPath) => matchesPatternList(relPath, patterns));
        } catch (error: unknown) {
            this.logger.warn(`Could not drop the records of ignored paths: ${error}`);
            return;
        }
        this.ignoredRecordsDroppedFor = key;
        for (const relPath of dropped) {
            this.clearPendingUploadsWithin(relPath);
            this.logger.info(`Dropped the records at and under ${quotedName(relPath)}: it is ignored now, its files are left as they are`);
        }
    }

    // The first symbolic link inside the local root at relPath or above it, or null (see findSymlinkInPath)
    private symlinkIn(relPath: string): string | null {
        return findSymlinkInPath(this.localRoot(), relPath);
    }

    // Records and remote index entries whose path or name can't be one on this computer, as a sync before
    // #536 could leave them (a folder in Proton Drive named `..`, say): dropped, so nothing ever acts on them. Only rows go:
    // nothing on disk is looked at or touched for them, and nothing in Proton Drive. Whatever they stood for that is still
    // in Proton Drive under a good name is synced afresh. Run before anything reads the records at a start and each pass.
    private dropUnsafePaths(): void {
        let records: SyncedItemRecord[] = [];
        let entries: RemoteIndexEntry[] = [];
        try {
            this.stateDb.connection.transaction(() => {
                records = this.stateDb.dropUnsafeItems();
                entries = this.index.dropUnsafe();
            })();
        } catch (error: unknown) {
            this.logger.warn(`Could not drop the records of paths that can't be on this computer: ${error}`);
            return;
        }
        for (const record of records) {
            this.logger.warn(
                `Dropped the record of ${quotedName(record.localRelPath)} (${record.nodeUid}): that path can't be inside ${this.localRoot()}, so nothing is done with it`,
            );
        }
        for (const entry of entries) {
            this.logger.warn(`Dropped ${quotedName(entry.relPath)} (${entry.uid}) from what is known of Proton Drive: its name can't be one on this computer`);
        }
    }

    // The file Proton Drive has at a path, as far as this computer knows: the node of its edit baseline, or else of its
    // index entry, if it is still there. A network failure isn't an answer: it throws.
    private async cloudFileAt(relPath: string): Promise<NodeEntity | null> {
        const edit = this.stateDb.getEditBaseline(relPath);
        const entry = this.liveIndexEntry(relPath);
        const known = [
            edit && { uid: edit.nodeUid, parentUid: edit.parentUid },
            entry?.type === 'file' && !isProvisional(entry.uid) && { uid: entry.uid, parentUid: entry.parentUid },
        ];
        for (const node of known) {
            const there = node ? await this.nodeStillAt(node.uid, node.parentUid, relPath) : null;
            if (there) {
                return there;
            }
        }
        return null;
    }

    // A file node, if Proton Drive still has it at that path; null when it doesn't (gone or moved).
    private async nodeStillAt(uid: string, parentUid: string | null, relPath: string): Promise<NodeEntity | null> {
        let node: NodeEntity;
        try {
            node = await this.sdk.getNode(uid);
        } catch (error: unknown) {
            if (isTransient(error)) {
                throw error;
            }
            return null;
        }
        const there = !node.trashTime && node.type === NodeType.File && node.parentUid === parentUid;
        return there && getName(node) === path.posix.basename(relPath) ? node : null;
    }

    getStatus() {
        const filesMissing = this.filesMissing(); // first: it can end the hold
        const settings = this.stateDb.getSettings();
        const stats = this.summaryStats(); // up to STATUS_STATS_MAX_AGE_MS stale
        const loggedIn = this.auth.isLoggedIn();
        return {
            state: !loggedIn
                ? ('unauthenticated' as EngineState)
                : settings.paused
                  ? ('paused' as EngineState)
                  : this.syncingFolders.size > 0 ||
                      (this.state === 'idle' && (this.pendingUploads.size > 0 || this.activeTransfers.size > 0))
                    ? ('syncing' as EngineState)
                    : this.state,
            // Local changes seen and not yet uploaded: a file waiting to settle is syncing too, not only its upload
            pendingUploads: this.pendingUploads.size,
            currentAction: this.currentAction,
            loggedIn,
            syncDir: settings.syncDir,
            lastSyncAt: this.lastSyncAt,
            lastError: this.lastError,
            activeTransfers: Array.from(this.activeTransfers.values()),
            syncingFolders: Array.from(this.syncingFolders),
            stats,
            settings,
            filesMissing,
            accountMismatch: this.accountMismatch,
            // Files of Proton Drive's to download here that wait for room on this computer's disk, and what they need
            waitingForRoom: this.roomWaitedFor(),
        };
    }

    private roomWaitedFor(): { items: number; bytes: number } | null {
        let bytes = 0;
        for (const waiting of this.waitingForRoom.values()) {
            bytes += waiting.bytes;
        }
        return this.waitingForRoom.size === 0 ? null : { items: this.waitingForRoom.size, bytes };
    }

    async start(options: { backgroundInitialReconcile?: boolean } = {}): Promise<void> {
        this.stopped = false;
        this.shuttingDown = false;
        if (this.holding()) {
            return; // Started again once the files have moved
        }
        await this.tracked(() => this.startNow(options));
    }

    private async startNow(options: { backgroundInitialReconcile?: boolean }): Promise<void> {
        // Taken at once: a crash from here on leaves none, and the next start walks everything
        const resumedQuick = quickAfterStop(this.stateDb.getMeta(QUICK_AFTER_STOP));
        const cleanStop = resumedQuick !== null && this.recentCleanStop();
        this.stateDb.deleteMeta(CLEAN_STOP);
        this.stateDb.deleteMeta(QUICK_AFTER_STOP);
        this.resumedQuick = cleanStop ? resumedQuick! : [];
        if (!cleanStop) {
            this.logger.info('The last stop left something half done, or none was recorded: this start walks everything');
        }
        this.consistent = false;
        this.catchUpPending = false;
        this.resumeIfPauseEnded();
        // A home folder synced whole would upload all of it: refused before anything looks at the folder
        const unsafeRoot = unsafeRootReason(this.localRoot());
        if (unsafeRoot) {
            throw new Error(`Not syncing: ${unsafeRoot}`);
        }
        this.dropUnsafePaths(); // Before anything reads the records: whether the files are there, say (#536)
        this.dropIgnoredRecords(); // Before any event or pass could act on them
        this.dropRecordsAtLinks(); // Before the watcher starts, and before any pass (#578)
        const settings = this.stateDb.getSettings();
        // Made only on a fresh install (no records): a missing folder with records is the files missing (see filesGone)
        if (!this.filesGone(true)) {
            await mkdir(this.localRoot(), { recursive: true });
            this.recoverLocalMove(); // Not while the files are missing: the marker stays for when they are back
        }
        // Copies a file that kept changing was to upload from, left by a stop that cut its upload short (see copyToUploadFrom)
        const uploadCopies = this.uploadCopiesDir();
        if (uploadCopies !== null) {
            await rm(uploadCopies, { recursive: true, force: true }).catch(() => {});
        }
        this.reconcilePasses = 0;
        this.onlineOnlyCrawlDue = true;
        if (this.stopped) {
            return; // Stopped meanwhile: nothing more starts, and the database may be closed by now
        }

        if (!this.auth.isLoggedIn()) {
            this.state = 'unauthenticated';
            return;
        }

        // The account checked afresh at every start, as one may follow a sign-in to another (#35): another account's
        // records are never acted on. Not told (offline), nothing acts until it is checked (see verifyAccount), and a
        // mismatch found before still holds. The watcher and cloud events start either way: what they do waits for the
        // check (verifyAccount), and they are live once the user chooses (startFreshForThisAccount)
        this.forgetAccount();
        const generation = this.accountGeneration;
        // Bounded: the daemon waits for this start before it serves the app and the drive, and a connection that hangs
        // reads as offline (the first pass, or a change, checks once the lookup answers)
        let timer: ReturnType<typeof setTimeout> | undefined;
        const root = await Promise.race([
            this.getRootFolder().catch(() => null),
            new Promise<null>((resolve) => (timer = setTimeout(() => resolve(null), START_ACCOUNT_CHECK_MS))),
        ]).finally(() => clearTimeout(timer));
        let mismatched = false;
        if (generation !== this.accountGeneration) {
            return; // Stopped meanwhile
        } else if (root !== null) {
            mismatched = !this.recordsAreOf(root.uid);
            this.accountVerified = !mismatched;
        } else if (this.stateDb.getMeta(ACCOUNT_MISMATCH) !== null) {
            this.accountMismatch = { message: ACCOUNT_MISMATCH_MESSAGE };
            mismatched = true;
        }

        if (!this.unsubscribeDriveEvents) {
            this.unsubscribeDriveEvents = this.eventsManager.addEventListener(async (context, event) => {
                if (context === 'drive') {
                    await this.handleRemoteDriveEvent(event);
                }
            });
        }

        await this.watcher.start();
        this.running = true;
        this.startEventSubscriptions();

        if (mismatched) {
            this.state = 'error';
            this.lastError = this.accountMismatch!.message;
        } else if (!settings.paused) {
            if (cleanStop && root !== null && (await this.fastStart(root))) {
                return;
            }
            if (cleanStop && root === null) {
                this.logger.info('Proton Drive did not answer at start: the sync catches up from where it stopped once it does');
                this.catchUpPending = true;
            }
            if (options.backgroundInitialReconcile) {
                void this.reconcileNow({ mayCatchUp: true });
            } else {
                await this.reconcileNow({ mayCatchUp: true });
            }
        } else {
            this.state = 'paused';
        }
    }

    // After a clean stop (recordCleanStop), catching up as Dropbox does rather than walking everything: Proton Drive's
    // changes since the stop come from its events, resumed from where they were (each scope's latest event id, kept on
    // disk), and this computer's from a look at the records, one stat each. Only when nothing is in doubt: the account
    // checked online, nothing missing,
    // held, waiting or failed, and an event id kept for the drive. A file missing sends it to the pass (its handling is the
    // pass's), as does anything else it can't tell; edited and new files, and new folders, go as the watcher's do.
    // Events that report changes missed (TreeRefresh, FastForward) start a pass as ever, and the pass on the timer comes
    // as ever. Whether it caught up (false: the caller walks everything).
    private async fastStart(root: NodeEntity): Promise<boolean> {
        const scope = (root as { treeEventScopeId?: string }).treeEventScopeId;
        const fastStarts = Number(this.stateDb.getMeta(FAST_STARTS) ?? 0);
        if (!(fastStarts < FAST_STARTS_BETWEEN_WALKS)) {
            this.logger.info(`${FAST_STARTS_BETWEEN_WALKS} starts in a row caught up from Proton Drive's events: this one walks everything`);
            return false;
        }
        // Why the start walks everything, told in the log: a walk takes long, and nothing else says why it came
        const walk = (reason: string) => {
            this.logger.info(`This start walks everything: ${reason}`);
            return false;
        };
        if (!scope) {
            return walk("Proton Drive gave no event scope for the drive");
        } else if (this.filesGone(true)) {
            return walk('files recorded as synced are missing from the folder');
        } else if (this.journal.hasPending()) {
            return walk('a change to Proton Drive begun before the stop is still to be finished');
        } else if (this.stateDb.hasFailedItems()) {
            return walk('items failed before the stop: a walk tries them again');
        } else if (this.stateDb.getMeta(PIN_ROOT_ON_FIRST_SYNC) === '1') {
            return walk('the first sync, which keeps everything on this computer, is still to come');
        } else if (!(await this.eventsManager.hasCursor?.(scope))) {
            return walk("no event id is kept for Proton Drive's changes");
        }
        const changed = await this.changedSinceStop();
        if (typeof changed === 'string') {
            return walk(changed);
        }
        await this.eventsManager.subscribeDriveScope(scope);
        this.index.setRoot(root.uid);
        this.stateDb.setMeta(FAST_STARTS, String(fastStarts + 1));
        this.consistent = true;
        this.state = 'idle';
        this.logger.info(`Started from where it stopped: ${changed.length} file(s) changed here meanwhile`);
        if (this.resumedQuick.length > 0) {
            this.logger.info(`${this.resumedQuick.length} change(s) in Proton Drive waited for a sync at the stop: syncing them`);
            for (const [uid, parentUid] of this.resumedQuick) {
                this.quickAfterPass.set(uid, parentUid);
            }
            this.resumedQuick = [];
            void this.syncQuickAfterPass();
        }
        for (const relPath of changed) {
            // One that can't be looked at (EACCES, EIO) fails: the next pass looks again
            this.handleLocalFileChange(relPath).catch((error: unknown) => this.logger.warn(`Could not look at ${relPath}: ${error}`));
        }
        return true;
    }

    // The files changed or new here since the stop, as the watcher would have reported them, from the records and a
    // stat of each (no listing of Proton Drive), new folders among them. When something else changed (a recorded item
    // gone, one turned into the other) or can't be told, what it was, as a string: the pass deals with it.
    private async changedSinceStop(): Promise<string[] | string> {
        const ignorePatterns = this.stateDb.getSettings().ignorePatterns;
        const recorded = new Map(this.stateDb.getAllItems().map((item) => [item.localRelPath, item]));
        const changed: string[] = [];
        for (const [relPath, record] of recorded) {
            if (matchesIgnorePatterns(relPath, ignorePatterns) || this.policy.hiddenBy(relPath) !== null) {
                continue;
            }
            const st = await lstat(this.localPath(relPath)).catch(() => null);
            if (!st) {
                return `${relPath} is gone here`;
            } else if (st.isSymbolicLink()) {
                return `${relPath} is a link now`;
            } else if (st.isDirectory() !== (record.type === 'folder')) {
                return `${relPath} is a ${st.isDirectory() ? 'folder' : 'file'} now`;
            }
            if (st.isFile() && changedSinceRecord(st, record)) {
                changed.push(relPath);
            }
        }
        // What it found the pass must deal with, or null. A folder new here is reported with all that is in it, a folder
        // before what it holds, as the watcher reports one made while it runs: the folder is made in Proton Drive (or
        // the one of that name there taken) and its files uploaded, as they would have been had the daemon run
        const walk = async (dirRel: string): Promise<string | null> => {
            const entries = await readdir(this.localPath(dirRel), { withFileTypes: true }).catch(() => null);
            if (entries === null) {
                return `${dirRel || 'the synced folder'} could not be read`;
            }
            for (const entry of entries) {
                const relPath = dirRel ? `${dirRel}/${entry.name}` : entry.name;
                if (
                    isEngineTempName(entry.name) ||
                    entry.isSymbolicLink() ||
                    matchesIgnorePatterns(relPath, ignorePatterns) ||
                    this.policy.hiddenBy(relPath) !== null
                ) {
                    continue;
                }
                if (entry.isDirectory()) {
                    if (!recorded.has(relPath)) {
                        changed.push(relPath);
                    }
                    const found = await walk(relPath);
                    if (found !== null) {
                        return found;
                    }
                } else if (entry.isFile() && !recorded.has(relPath)) {
                    changed.push(relPath);
                }
            }
            return null;
        };
        return (await walk('')) ?? changed;
    }

    // A clean stop recorded (recordCleanStop) less than FAST_START_MAX_AGE_MS ago. One older, or whose time can't be
    // read, is no clean stop: the start walks everything
    private recentCleanStop(): boolean {
        const recorded = this.stateDb.getMeta(CLEAN_STOP);
        if (recorded === null) {
            return false;
        }
        const age = Date.now() - Number(recorded);
        if (!(age >= 0 && age < FAST_START_MAX_AGE_MS)) {
            this.logger.info('Stopped too long ago to catch up from Proton Drive\'s events: this start walks everything');
            return false;
        }
        return true;
    }

    // The pass on the timer after a start that couldn't catch up as Proton Drive didn't answer (catchUpPending): catches
    // up now (fastStart) when nothing since the start could have been missed by the events, as if the start had done it
    // and the engine had run since. Anything else since the start takes the catch-up away (a cloud change dropped or
    // failed, a pass asked for for another reason, an availability change, a conflict resolved, a put-back), and so does
    // anything still under way or failing here. Whether it caught up (false: the caller walks everything). Still not
    // answering: tried again at the next pass on the timer.
    private async catchUpLater(): Promise<boolean> {
        if (
            this.failingItems.size > 0 ||
            this.quickAfterPass.size > 0 ||
            this.localQueue.size > 0 ||
            this.runningLooks.size > 0 ||
            this.replayRun !== null
        ) {
            this.catchUpPending = false;
            return false;
        }
        const generation = this.accountGeneration;
        const root = await this.getRootFolder().catch(() => null);
        if (generation !== this.accountGeneration) {
            this.catchUpPending = false;
            return false;
        }
        if (root === null || !this.catchUpPending) {
            return false; // Still not answering (kept for the next pass), or taken away while it looked
        }
        this.catchUpPending = false;
        if (!this.recordsAreOf(root.uid)) {
            return false; // The pass says so
        }
        this.accountVerified = true;
        if (!(await this.fastStart(root))) {
            return false;
        }
        this.lastError = null;
        return true;
    }

    // At a shutdown, once the engine is stopped, the pass cut short (waitForPass) and the uploads under way are done
    // (waitForRunningLooks): records a clean stop when nothing is half done (no pass, change, look, download or rename to
    // send running, nothing failing, everything known acted on or kept: the changes in Proton Drive that waited for a pass,
    // whose event ids are kept already, are kept for the next start), so the next start catches up without walking
    // everything (fastStart). A pass cut short by the stop leaves nothing half done when it was only checking what the
    // events had kept up with (consistent): the night's, the timer's. Whether it did.
    //
    // A shutdown doesn't wait long (see waitForPass): what is still under way then is left as it is, and the stop is clean
    // all the same when the next start can look at it again without walking: a pass that was only checking (it goes on
    // until the database closes, and what it was in the middle of is found by fastStart's look at the files), and the
    // changes in Proton Drive being handled that can be looked at again on their own (handlingChanges), which are kept
    // with those waiting. A file their handling wrote meanwhile, without its record, holds what Proton Drive does: the
    // look again records it as synced. Anything else under way (a start, an availability change, a rename to send, a look
    // at a file here, a delete from the cloud) is no clean stop.
    recordCleanStop(): boolean {
        const handling = [...this.handlingChanges.values()];
        const clean =
            this.consistent &&
            (!this.reconcileRunning || this.shuttingDown) &&
            this.inFlight === handling.length &&
            !handling.includes(null) &&
            this.replayRun === null &&
            this.localQueue.size === 0 &&
            this.runningLooks.size === 0 &&
            this.failingItems.size === 0 &&
            !this.journal.hasPending();
        if (clean) {
            const kept = new Map(this.quickAfterPass);
            for (const waiting of this.waitingForRoom.values()) {
                if (waiting.parentUid) {
                    kept.set(waiting.uid, waiting.parentUid); // Tried again on its own at the next start
                }
            }
            for (const change of handling) {
                if (Array.isArray(change)) {
                    kept.set(change[0], change[1]);
                }
            }
            this.stateDb.connection.transaction(() => {
                if (kept.size > 0) {
                    this.stateDb.setMeta(QUICK_AFTER_STOP, JSON.stringify([...kept]));
                } else {
                    this.stateDb.deleteMeta(QUICK_AFTER_STOP);
                }
                this.stateDb.setMeta(CLEAN_STOP, String(Date.now()));
            })();
        }
        return clean;
    }

    // At a shutdown, after stop({ shutdown: true }): waits up to timeoutMs for a pass to be over (it stops at its next
    // folder or item, once the one under way is done), and for what else touches the files to be done (a change in Proton
    // Drive being handled, which come every few seconds while another computer uploads a big folder; a rename being
    // sent), so that nothing writes to the records once the database is closed, and the stop can be clean. Whether it is.
    async waitForPass(timeoutMs: number): Promise<boolean> {
        const deadline = Date.now() + timeoutMs;
        while (this.reconcileRunning || this.inFlight > 0 || this.replayRun !== null) {
            if (Date.now() >= deadline) {
                return false;
            }
            await new Promise((resolve) => setTimeout(resolve, 20));
        }
        return true;
    }

    // What the events told of may not all have been acted on (a change that failed, a pass asked for): only a pass that
    // gets through everything, started after this, makes the engine consistent again
    private loseConsistency(): void {
        this.consistent = false;
        if (this.reconcileRunning) {
            this.inconsistentDuringPass = true;
        }
    }

    // Proton Drive's events, which tell of changes made elsewhere: started at the engine's start, and after a pass that got
    // through if they failed then (see subscriptionsDown). Starting them again is harmless: each subscription is made once.
    private startEventSubscriptions(): void {
        const starting = this.eventsManager.startSubscriptions?.();
        if (!starting) {
            return;
        }
        this.subscriptionsDown = false;
        void starting.catch((err: unknown) => {
            this.subscriptionsDown = true;
            this.logger.warn(`Failed starting event subscriptions: ${err}`);
        });
    }

    // The next try of a pass that failed whole (see PASS_RETRY_FIRST_MS), unless the engine isn't running
    private schedulePassRetry(): void {
        if (!this.running || this.stopped) {
            return;
        }
        this.passRetry?.cancel();
        const first = this.options.passRetry?.firstMs ?? PASS_RETRY_FIRST_MS;
        const max = Math.max(30, this.stateDb.getSettings().reconcileIntervalSec) * 1000;
        const delayMs = Math.min(this.passRetryDelayMs === 0 ? first : this.passRetryDelayMs * 2, max);
        this.passRetryDelayMs = delayMs;
        this.logger.info(`Trying the sync again in ${Math.round(delayMs / 1000)} s`);
        const schedule =
            this.options.passRetry?.schedule ??
            ((run: () => void, ms: number) => {
                const timer = setTimeout(run, ms);
                return () => clearTimeout(timer);
            });
        this.passRetry = {
            cancel: schedule(() => {
                this.passRetry = null;
                if (this.running && !this.stopped) {
                    void this.reconcileNow({ mayCatchUp: true });
                }
            }, delayMs),
        };
    }

    // A pass (or a catch-up in its place) got through: Proton Drive answers. No retry waits, a failure from here on waits the
    // shortest again, and event subscriptions that failed are started again.
    private passGotThrough(): void {
        this.cancelPassRetry();
        if (this.subscriptionsDown && this.running) {
            this.logger.info('Starting the event subscriptions again, as Proton Drive answers now');
            this.startEventSubscriptions();
        }
    }

    // No retry waiting, and the next failure's waits start from the shortest again
    private cancelPassRetry(): void {
        this.passRetry?.cancel();
        this.passRetry = null;
        this.passRetryDelayMs = 0;
    }

    // shutdown: the daemon's, which closes the database next: a pass running stops at its next folder or item (see
    // waitForPass). Any other stop (a hold for a move) lets it go on to the end, as the hold waits for it
    async stop(opts: { shutdown?: boolean } = {}): Promise<void> {
        this.stopped = true;
        this.shuttingDown ||= opts.shutdown === true;
        this.running = false;
        this.cancelPassRetry();
        this.catchUpPending = false;
        this.forgetAccount(); // signed out, maybe to sign in to another account: looked up again (#35)
        this.watcher.stop();
        for (const settling of this.settlingFiles.values()) {
            settling.cancel(); // The pass at the next start looks at them again
        }
        this.settlingFiles.clear();
        if (this.pendingUploads.size > 0) {
            this.pendingUploads.clear();
            this.stateEvents.reset();
        }
        this.clearPauseTimer(); // Set again at the next start, from the stored time
        // A look already running isn't waited for here: holdForMove waits for it (see idleForMove), as long as it
        // allows, and a caller about to close the database waits with waitForRunningLooks
        if (this.unsubscribeDriveEvents) {
            this.unsubscribeDriveEvents();
            this.unsubscribeDriveEvents = null;
        }
        this.state = 'idle';
    }

    // Stops the engine for a move of the files to a new sync folder, and waits until nothing that touches them runs any
    // more: a sync pass, a replay, a download, an availability change, a local or cloud change being handled. Until
    // releaseHold(), nothing new starts (start() does nothing, a pass or a replay asked for doesn't run, an availability
    // change is refused with BUSY_MOVING). Waiting longer
    // than timeoutMs gives up, throwing, with the hold released (the caller starts the engine again).
    async holdForMove(opts: { timeoutMs?: number } = {}): Promise<void> {
        this.held = true;
        const deadline = Date.now() + (opts.timeoutMs ?? Number.POSITIVE_INFINITY);
        for (;;) {
            await this.stop();
            const chainSettled = await settlesWithin(this.availabilityRun, Math.max(0, Math.min(deadline - Date.now(), 200)));
            if (chainSettled && this.idleForMove()) {
                await this.stop(); // A start that finished meanwhile started the watcher
                return;
            }
            if (Date.now() >= deadline) {
                this.held = false;
                throw new Error('Proton Drive is still busy syncing; try again in a moment');
            }
            await sleep(20);
        }
    }

    releaseHold(): void {
        this.held = false;
    }

    // Held for a move (holdForMove), or the files are moving now or a move was cut short (meta syncDirMoving): an engine
    // that was never held, such as the CLI's own while the daemon is stopped, finds them half moved, and the half not
    // moved yet would read as deleted here. The daemon finishes such a move with its engine held
    // and starts it once the marker is gone. Said once per marker found.
    private holding(): boolean {
        if (this.held) {
            return true;
        }
        const marker = this.stateDb.getMeta(SYNC_DIR_MOVING) !== null ? SYNC_DIR_MOVING : null;
        if (marker !== null && marker !== this.markerSeen) {
            this.logger.warn(`Proton Drive is moving files (${marker} is set): not syncing until the Proton Drive app finishes the move`);
        }
        this.markerSeen = marker;
        return marker !== null;
    }

    // #45 / S39 / #46: records exist, but not one of their files is in the local root: the folder is missing (deleted,
    // moved away, a disk not mounted), or not one recorded top-level item is in it (an emptied store). That is never taken
    // for the user deleting everything. The engine holds: nothing that reads the folder runs (no sync pass, no local
    // change handling at all, so a file saved meanwhile waits rather than being uploaded and recorded; no cloud change
    // handling), nothing is made in it, and the status says what is missing. The hold is on the recorded top-level items
    // missing when it began (filesHold.names), so nothing new in the folder can end it. It ends when every one of them is
    // back (one whose records went meanwhile no longer counts), when the local root changes,
    // or when the user confirms they were deleted on purpose (confirmFilesMissingDeleted). A top-level folder back is not
    // all of it back (a restore by copy makes the folder first): until a pass has looked at what is missing after a hold,
    // nothing missing is taken for a delete (see heldBack), and whatever recorded item is still missing then, at any
    // depth, is held again (see lookAfterHold). A partial loss with no hold before it (some recorded top-level item still
    // there) is the user deleting those items, as ever. The hold is saved (meta FILES_HOLD), so it outlives a restart.
    // Looked at each time, afresh with `fresh` (a sync pass), else at most once a second (see stillMissing); said once.
    private filesGone(fresh = false): boolean {
        const root = this.localRoot();
        this.resumeSavedHold(root);
        if (this.filesHold !== null && this.filesHold.root !== root) {
            this.endFilesHold();
        }
        if (this.filesHold !== null) {
            const missing = this.stillMissing(fresh);
            if (missing.names.length > 0) {
                this.noteFilesGone(root, missing);
                return true;
            }
            this.endFilesHold();
            return false;
        }
        const names = this.stateDb.recordedTopLevelNames();
        // With an allow list (syncScope.ts) each top-level folder is a place of its own, a mount maybe (a home's
        // ~/consume, ~/produce): one missing, emptied or replaced by another folder is that place gone, not its files
        // deleted. Otherwise the folder is the one place: only all of it missing, or another folder in its place, is.
        const replaced = this.replacedFolders(root);
        const allowed = currentSyncScope().only;
        const there = (name: string) => this.placeThere(root, name, replaced);
        const missingNames = allowed
            ? names.filter((name) => allowed.includes(name) && !there(name))
            : replaced.includes('')
              ? names.filter((name) => !there(name))
              : names.some(there)
                ? []
                : names;
        if (names.length === 0 || (isFolderAt(root) && missingNames.length === 0)) {
            this.saveFolderIds(root);
            return false;
        }
        const confirmed = this.missingConfirmed;
        if (confirmed?.root === root && missingNames.every((name) => confirmed.names.has(name))) {
            return false; // the user said these were deleted on purpose: the pass takes them for deletes
        }
        this.filesGoneSaid = null; // A new loss: said again, even before the look after the last hold
        this.holdFiles(root, names);
        return true;
    }

    // Whether a recorded top-level item is there, as filesGone and stillMissing look at it: in the folder; in a sync
    // folder another one is in the place of (see replacedFolders), with everything recorded in it there as recorded (as
    // when it was moved back in); with an allow list, an allowed folder that is the one synced (not in `replaced`) and
    // not emptied (it has records of what is in it, and not one of those is there)
    private placeThere(root: string, name: string, replaced: string[]): boolean {
        if (!itemIn(root, name)) {
            return false;
        }
        if (replaced.includes('')) {
            return this.holdsAsRecorded(root, name);
        }
        if (currentSyncScope().only === null) {
            return true;
        }
        if (replaced.includes(name)) {
            return false;
        }
        const inIt = this.stateDb.getChildItems(name);
        return inIt.length === 0 || inIt.some((item) => itemIn(root, item.localRelPath));
    }

    // The folders whose identity is kept (see FOLDER_IDS): with an allow list, each allowed top-level folder that has
    // records; otherwise the sync folder (''), once it has some
    private trackedFolders(): string[] {
        const names = this.stateDb.recordedTopLevelNames();
        const allowed = currentSyncScope().only;
        if (allowed) {
            return names.filter((name) => allowed.includes(name));
        }
        return names.length > 0 ? [''] : [];
    }

    // Where a tracked folder is: its key is the sync folder ('') or a recorded top-level name, safe (see dropUnsafePaths)
    private folderPathOf(root: string, key: string): string {
        return key === '' ? root : path.join(root, key);
    }

    // The identities saved for the local root (none saved, or saved for another root: none)
    private savedFolderIds(root: string): Record<string, FolderIdentity> {
        try {
            const saved = JSON.parse(this.stateDb.getMeta(FOLDER_IDS) ?? 'null') as { root?: unknown; ids?: unknown } | null;
            if (saved?.root === root && typeof saved.ids === 'object' && saved.ids !== null) {
                return saved.ids as Record<string, FolderIdentity>;
            }
        } catch {
            // Unreadable: saved again from what is there
        }
        return {};
    }

    private writeFolderIds(root: string, ids: Record<string, FolderIdentity>): void {
        const raw = JSON.stringify({ root, ids });
        if (this.stateDb.getMeta(FOLDER_IDS) !== raw) {
            this.stateDb.setMeta(FOLDER_IDS, raw);
        }
    }

    // Saves the identity of each tracked folder that has none yet, and drops those of folders no longer tracked. Called
    // only when everything is there (see filesGone): what is saved is the folder synced.
    private saveFolderIds(root: string): void {
        const saved = this.savedFolderIds(root);
        const ids: Record<string, FolderIdentity> = {};
        for (const key of this.trackedFolders()) {
            const id = saved[key] ?? folderIdentity(this.folderPathOf(root, key));
            if (id !== null) {
                ids[key] = id;
            }
        }
        this.writeFolderIds(root, ids);
    }

    // The tracked folders that another folder is in the place of: there, but not the one whose identity was saved (a
    // disk not mounted and its mount point left, a folder made anew). Says nothing about what was in the one synced, so
    // what is missing from it is never taken for deleted. One that holds everything recorded in it, as recorded (a
    // restore by copy that kept the times), is taken for it: its identity is saved instead. One missing is not in the
    // list: that is the files missing, as ever. The sync folder missing forgets its identity: what is put there next is
    // a restore, of which the hold after it takes what isn't there yet (#46; see lookAfterHold), not taken for deleted.
    private replacedFolders(root: string): string[] {
        const saved = this.savedFolderIds(root);
        const replaced: string[] = [];
        let changed = false;
        for (const key of this.trackedFolders()) {
            const was = saved[key];
            const now = was === undefined ? null : folderIdentity(this.folderPathOf(root, key));
            if (was !== undefined && now === null && key === '' && knownNothingAt(root)) {
                delete saved[key];
                changed = true;
                continue;
            }
            if (was === undefined || now === null || sameFolder(was, now)) {
                continue;
            }
            if (this.holdsAsRecorded(root, key)) {
                this.logger.info(`${this.folderPathOf(root, key)} is another folder now, holding everything synced in it as it was: taken for it`);
                saved[key] = now;
                changed = true;
                continue;
            }
            replaced.push(key);
        }
        if (changed) {
            this.writeFolderIds(root, saved);
        }
        return replaced;
    }

    // Whether everything recorded at and under a tracked folder is there, each file as recorded (size and time)
    private holdsAsRecorded(root: string, key: string): boolean {
        const records = key === '' ? this.stateDb.getAllItems() : this.stateDb.getItemsUnder(key);
        for (const record of records) {
            try {
                const st = lstatSync(localPathIn(root, record.localRelPath), { throwIfNoEntry: false });
                const asRecorded =
                    record.type === 'folder' ? st?.isDirectory() === true : st?.isFile() === true && !changedSinceRecord(st, record);
                if (!asRecorded) {
                    return false;
                }
            } catch {
                return false;
            }
        }
        return true;
    }

    // The user chose what to do about what is missing (confirmFilesMissingDeleted, keepFilesMissingOnlineOnly): a
    // tracked folder that another one is in the place of, among `names` (or the sync folder itself), is that one from now on
    private adoptFolders(root: string, names: readonly string[]): void {
        const replaced = this.replacedFolders(root).filter((key) => key === '' || names.includes(key));
        if (replaced.length === 0) {
            return;
        }
        const saved = this.savedFolderIds(root);
        for (const key of replaced) {
            const now = folderIdentity(this.folderPathOf(root, key));
            if (now !== null) {
                saved[key] = now;
            }
        }
        this.writeFolderIds(root, saved);
    }

    // Whether a download or a move here may make a missing folder: never a top-level one that was synced (it may be a
    // disk not mounted, or one that has just gone, #714); the sync folder itself is never made (see ensureNoSymlinkDir)
    private readonly mayMakeFolder = (relDir: string): boolean =>
        relDir.includes('/') || this.stateDb.getItemByPath(relDir) === null;

    private holdFiles(root: string, names: string[]): void {
        this.filesHold = { root, names };
        this.stateDb.setMeta(FILES_HOLD, JSON.stringify(this.filesHold));
        this.noteFilesGone(root, this.stillMissing(true));
    }

    // A hold saved by an earlier run (the daemon restarted, or the CLI's own engine runs while the daemon is stopped) is
    // taken up again, once, if it is on the same folder (filesGone then ends it if nothing is missing any more). One on
    // another folder isn't, but the pass after it still looks at what is missing (see lookAfterHold). Callers check
    // holding() first: while the files move, the folder is half moved.
    private resumeSavedHold(root: string): void {
        if (this.filesHoldResumed) {
            return;
        }
        this.filesHoldResumed = true;
        const saved = parseFilesHold(this.stateDb.getMeta(FILES_HOLD));
        if (this.filesHold === null && saved?.root === root) {
            this.filesHold = saved;
        }
    }

    // The hold's items still missing and still recorded, how many records are at and under them, and whether every
    // recorded item is missing (not one recorded top-level item is there). What asks often (the status, local changes,
    // the drive) takes what was found less than a second ago (filesMissingCacheMs); `fresh` looks again.
    private stillMissing(fresh = false): MissingItems {
        const hold = this.filesHold;
        if (hold === null) {
            return { names: [], items: 0, whole: false, replaced: false };
        }
        const cached = this.missingKnown;
        if (!fresh && cached?.hold === hold && Date.now() - cached.at < (this.options.filesMissingCacheMs ?? FILES_MISSING_CACHE_MS)) {
            return cached.missing;
        }
        const replaced = this.replacedFolders(hold.root);
        const rootThere = isFolderAt(hold.root); // looked at once, not for every item
        const names: string[] = [];
        let items = 0;
        for (const name of hold.names) {
            const recorded = rootThere && this.placeThere(hold.root, name, replaced) ? 0 : this.stateDb.countItemsUnder(name);
            if (recorded > 0) {
                names.push(name);
                items += recorded;
            }
        }
        // All of them when not one recorded top-level item is there (those just found missing aren't looked at again)
        const known = new Set(names);
        const whole =
            !rootThere || !this.stateDb.recordedTopLevelNames().some((name) => !known.has(name) && itemIn(hold.root, name));
        const missing: MissingItems = { names, items, whole, replaced: replaced.length > 0 };
        this.missingKnown = { hold, at: Date.now(), missing };
        return missing;
    }

    // The status's root, which a confirmation names: the sync folder
    private shownRoot(): string {
        return this.stateDb.getSettings().syncDir;
    }

    // Where the messages say the files are missing from, in the user's terms (see missingPlace)
    private shownPlace(): string {
        return missingPlace(this.stateDb.getSettings().syncDir);
    }

    private noteFilesGone(root: string, missing: MissingItems): void {
        const message = filesMissingMessage(this.shownPlace(), missing);
        this.state = 'error';
        this.lastError = message;
        this.filesGoneError = message;
        this.currentAction = null;
        if (this.filesGoneSaid === root) {
            return;
        }
        this.filesGoneSaid = root;
        this.logger.warn(message);
        this.stateDb.logActivity({ action: 'error', localRelPath: '/', details: message });
        sendDesktopNotification({
            title: 'Proton Drive: files missing',
            body: message,
            urgency: 'critical',
            enabled: this.stateDb.getSettings().notificationsEnabled,
        });
    }

    // Ends the hold, but not the look at what is missing after it (meta FILES_HOLD stays until a pass has looked)
    private endFilesHold(): void {
        const hold = this.filesHold;
        this.filesHold = null;
        this.missingKnown = null;
        if (hold === null) {
            return;
        }
        if (this.lastError !== null && this.lastError === this.filesGoneError) {
            this.lastError = null;
            if (this.state === 'error') {
                this.state = 'idle';
            }
        }
        this.filesGoneError = null;
        this.logger.info(`Proton Drive's files are back in ${hold.root}, or no longer waited for`);
        // A folder that went away leaves its watchers quiet: the one back is watched afresh
        if (this.unsubscribeDriveEvents) {
            this.watcher.stop();
            void this.watcher.start().catch(() => {});
        }
    }

    // Whether a recorded item missing here is left alone rather than taken for a delete, by a sync pass or by local
    // change handling: after a hold, until a pass has looked at what is missing (meta FILES_HOLD set, see lookAfterHold),
    // all but what the user confirmed are
    private heldBack(relPath: string): boolean {
        if (this.stateDb.getMeta(FILES_HOLD) === null) {
            return false;
        }
        const confirmed = this.missingConfirmed;
        return !(confirmed?.root === this.localRoot() && [...confirmed.names].some((name) => isWithin(relPath, name)));
    }

    // At the end of every sync pass after a hold (#46) until one has looked: whatever recorded item is still missing is
    // held again (the topmost of them, at any depth), for the user to bring back or confirm as deleted, and the user is
    // told, as for the first hold; with nothing missing, the hold is over. A restore by copy that has made a folder but not
    // yet copied all of it is held again on what it has yet to copy, however many passes that takes.
    private lookAfterHold(confirmation: { root: string; names: Set<string> } | null): void {
        if (this.filesHold !== null || this.stateDb.getMeta(FILES_HOLD) === null) {
            return; // No hold to look after, or held again meanwhile
        }
        const root = this.localRoot();
        const confirmed = confirmation?.root === root ? [...confirmation.names] : [];
        // What the user confirmed as deleted isn't held again, even if its trash failed: the next pass tries again
        const names = this.missingRecordedItems().filter((rel) => !confirmed.some((name) => isWithin(rel, name)));
        if (names.length === 0) {
            this.stateDb.deleteMeta(FILES_HOLD);
            this.filesGoneSaid = null;
            return;
        }
        const details = `${listNames(names)} ${names.length === 1 ? 'is' : 'are'} still missing from ${this.shownPlace()} after the files came back. Nothing was deleted in Proton Drive; Proton Drive waits for them.`;
        this.logger.warn(details);
        this.stateDb.logActivity({ action: 'error', localRelPath: '/', details });
        sendDesktopNotification({
            title: 'Proton Drive: files still missing',
            body: details,
            urgency: 'critical',
            enabled: this.stateDb.getSettings().notificationsEnabled,
        });
        this.filesGoneSaid = root; // Told above: not as everything missing again
        this.holdFiles(root, names);
    }

    // The topmost recorded items missing from the local root, leaving out those a pass leaves alone: ignored, hidden, or
    // with a rename or move made here on its way to Proton Drive
    private missingRecordedItems(): string[] {
        const root = this.localRoot();
        const rootThere = isFolderAt(root); // looked at once, not for every record
        const ignorePatterns = this.stateDb.getSettings().ignorePatterns;
        const { uids, paths } = this.journal.guard();
        const missing = new Set<string>();
        const underMissing = (rel: string) => {
            for (let p = parentOf(rel); p !== ''; p = parentOf(p)) {
                if (missing.has(p)) {
                    return true;
                }
            }
            return false;
        };
        for (const item of this.stateDb.getAllItems()) {
            const rel = item.localRelPath; // parents come before what is in them
            if (
                underMissing(rel) ||
                (rootThere && itemIn(root, rel)) ||
                matchesIgnorePatterns(rel, ignorePatterns) ||
                this.policy.hiddenBy(rel)?.hide === 'hidden' ||
                uids.has(item.nodeUid) ||
                paths.some((p) => isWithin(rel, p))
            ) {
                continue;
            }
            missing.add(rel);
        }
        return [...missing];
    }

    // What is missing while the files are held as missing (see filesGone), for the status: the sync folder (the root a
    // confirmation names), the recorded items still missing, how many records are at and under them, and what the
    // status says about it (lastError). None while the files move to a new sync folder: the
    // folder is half moved, and is looked at once they have.
    filesMissing(fresh = false): FilesMissingStatus | null {
        if (this.holding()) {
            return null;
        }
        this.resumeSavedHold(this.localRoot());
        if (this.filesHold === null || !this.filesGone(fresh)) {
            return null;
        }
        const missing = this.stillMissing();
        return {
            root: this.shownRoot(),
            names: missing.names,
            items: missing.items,
            message: filesMissingMessage(this.shownPlace(), missing),
        };
    }

    // The user says the missing files were deleted on purpose (the GUI's "Delete them from Proton Drive too", POST
    // /sync/files-missing {action: 'delete-in-cloud', root, names}): the hold ends, and the next sync pass takes those
    // items for deletes, moving them to the Proton Drive trash: through the tree, or by their recorded nodes where the
    // pass can't reach them (see trashConfirmedOutOfReach). That pass uses the confirmation up: anything else missing
    // after it is held again. `expected` is what the user was shown (filesMissing's root and names): it must still be
    // exactly what is missing, in any order, or the confirmation is refused, as what would be deleted is no longer what
    // the user agreed to. Answers what was confirmed. Throws FilesMissingRefused (409) when nothing is held, for a
    // mismatch, or while the files move to a new sync folder; DriveOpError (EIO) while the
    // account signed in to can't be checked to be the records' (offline), or is another's (#35).
    async confirmFilesMissingDeleted(expected: { root: string; names: string[] }): Promise<FilesMissingStatus> {
        await this.refuseUntilAccountChecked(); // about the records of the account they are of (#35)
        const { root, missing } = this.shownMissing(expected, 'nothing was deleted');
        this.adoptFolders(root, missing.names); // The folder there now is the one the deletes are of
        this.missingConfirmed = { root, names: new Set(missing.names) };
        this.endFilesHold();
        const details = `The ${missing.items} item(s) missing from ${this.shownPlace()} (${listNames(missing.names)}) were deleted on purpose: they go to the Proton Drive trash`;
        this.logger.warn(details);
        this.stateDb.logActivity({ action: 'sync', localRelPath: '/', details });
        void this.reconcileNow();
        return missing;
    }

    // The user keeps the missing items in Proton Drive, online-only (the GUI's "Keep them online-only", POST
    // /sync/files-missing {action: 'keep-online-only', root, names}; #50): nothing is deleted, on this computer or in
    // Proton Drive. Their records go (records before files: there are no files), so nothing of them reads as deleted
    // later; and what of them was kept on this device stops being kept (an explicit unpin, as Free up space gives), so
    // nothing comes down again. They show as online-only, in the drive and in My files, and the hold ends. `expected` is
    // checked as for confirmFilesMissingDeleted. Answers what was kept. Throws FilesMissingRefused (409) when nothing is
    // held, for a mismatch, or while the files move to a new sync folder; DriveOpError (EIO)
    // while the account can't be checked to be the records', or is another's (#35).
    async keepFilesMissingOnlineOnly(expected: { root: string; names: string[] }): Promise<FilesMissingStatus> {
        await this.refuseUntilAccountChecked(); // about the records of the account they are of (#35)
        const { root, missing } = this.shownMissing(expected, 'nothing was changed');
        this.adoptFolders(root, missing.names); // What is there now syncs as new beside them (see FOLDER_IDS)
        this.stateDb.connection.transaction(() => {
            for (const name of missing.names) {
                if (this.policy.isPinned(name) || this.policy.hasPinnedBelow(name)) {
                    const uid = this.stateDb.getItemByPath(name)?.nodeUid ?? this.index.getByPath(name)?.uid;
                    if (uid && !isProvisional(uid)) {
                        this.policy.setPin(uid, 'unpinned', true);
                    } else {
                        // Not in the listing kept here (nor recorded itself): each recorded item under it, by its own uid
                        for (const item of this.stateDb.getItemsUnder(name)) {
                            this.policy.setPin(item.nodeUid, 'unpinned', true);
                        }
                    }
                }
                this.stateDb.removeItemByPath(name);
            }
        })();
        this.endFilesHold();
        const details = `The ${missing.items} item(s) missing from ${this.shownPlace()} (${listNames(missing.names)}) stay in Proton Drive, online-only: nothing was deleted`;
        this.logger.info(details);
        this.stateDb.logActivity({ action: 'sync', localRelPath: '/', details });
        void this.reconcileNow();
        return missing;
    }

    // What is missing now, checked against what the user was shown (`expected`, filesMissing's root and names) before
    // acting on it: the folder held, and the hold's names, in any order. Throws FilesMissingRefused (409) when nothing is
    // held, for a mismatch (saying `nothingDone`), or while the files move to a new sync folder.
    private shownMissing(expected: { root: string; names: string[] }, nothingDone: string): { root: string; missing: FilesMissingStatus } {
        if (this.holding()) {
            throw new FilesMissingRefused(BUSY_MOVING);
        }
        this.resumeSavedHold(this.localRoot());
        const hold = this.filesGone(true) ? this.filesHold : null;
        const missing = hold === null ? null : this.filesMissing();
        if (hold === null || missing === null || missing.names.length === 0) {
            throw new FilesMissingRefused(`Nothing is missing from ${this.shownPlace()}`);
        }
        const sorted = (names: readonly string[]) => JSON.stringify([...names].sort());
        if (expected.root !== missing.root || sorted(expected.names) !== sorted(missing.names)) {
            throw new FilesMissingRefused(
                `What is missing from ${this.shownPlace()} has changed (now ${listNames(missing.names)}): ${nothingDone}; look again`,
            );
        }
        return { root: hold.root, missing };
    }

    // What would make something in the local root is refused while the files are missing from it
    private refuseWhileFilesGone(): void {
        if (this.filesGone()) {
            throw new DriveOpError('EIO', this.filesGoneError ?? filesMissingMessage(this.shownPlace()));
        }
    }

    private idleForMove(): boolean {
        return (
            this.inFlight === 0 &&
            !this.reconcileRunning &&
            this.replayRun === null &&
            this.localQueue.size === 0 &&
            this.runningLooks.size === 0
        );
    }

    // Work that touches the files, counted for holdForMove
    private async tracked<T>(work: () => Promise<T>): Promise<T> {
        this.inFlight += 1;
        try {
            return await work();
        } finally {
            this.inFlight -= 1;
        }
    }

    // Pauses (until resumed, or with until, until then: the engine resumes by itself at that time) or resumes. The time
    // is stored with the settings (pausedUntil), so that a start after a restart resumes or sets the timer again
    // (resumeIfPauseEnded). Any earlier timer is cancelled.
    async setPaused(paused: boolean, until: number | null = null): Promise<void> {
        this.clearPauseTimer();
        const pausedUntil = paused ? until : null;
        this.stateDb.updateSettings({ paused, pausedUntil });
        if (paused) {
            this.state = 'paused';
            this.stateDb.logActivity({
                action: 'sync',
                localRelPath: '/',
                details: pausedUntil === null ? 'Synchronization paused by user' : `Synchronization paused until ${new Date(pausedUntil).toISOString()}`,
            });
            if (pausedUntil !== null) {
                this.schedulePauseEnd(pausedUntil);
            }
        } else {
            this.state = 'idle';
            this.stateDb.logActivity({
                action: 'sync',
                localRelPath: '/',
                details: 'Synchronization resumed by user',
            });
            await this.reconcileNow();
        }
    }

    private pauseNow(): number {
        return this.options.pauseClock?.now?.() ?? Date.now();
    }

    private clearPauseTimer(): void {
        this.cancelPauseTimer?.();
        this.cancelPauseTimer = null;
    }

    // Sets the timer that ends a pause at until (replacing any earlier one)
    private schedulePauseEnd(until: number): void {
        this.clearPauseTimer();
        const schedule =
            this.options.pauseClock?.schedule ??
            ((run: () => Promise<void>, delayMs: number) => {
                const timer = setTimeout(() => void run(), delayMs);
                timer.unref?.(); // Never what keeps a one-off run (the CLI's sync) going
                return () => clearTimeout(timer);
            });
        let cancelled = false;
        const cancel = schedule(async () => {
            if (cancelled) {
                return;
            }
            this.cancelPauseTimer = null;
            if (this.resumeIfPauseEnded()) {
                await this.reconcileNow();
            }
        }, Math.max(0, until - this.pauseNow()));
        this.cancelPauseTimer = () => {
            cancelled = true;
            cancel();
        };
    }

    // For the daemon's periodic check: a timer doesn't count time the machine spent asleep (nor a clock set forward), so a
    // timed pause whose time has come is also ended here, and syncing picks up again (true). Nothing else changes.
    async endPauseIfDue(): Promise<boolean> {
        if (!this.resumeIfPauseEnded()) {
            return false;
        }
        await this.reconcileNow();
        return true;
    }

    // A timed pause whose time has come is ended (true); one still to come gets its timer, if it has none. Only the
    // stored pause counts: a timer from a pause since changed or resumed finds nothing to end.
    private resumeIfPauseEnded(): boolean {
        const { paused, pausedUntil } = this.stateDb.getSettings();
        if (!paused || pausedUntil === null) {
            return false;
        }
        if (pausedUntil > this.pauseNow()) {
            if (this.cancelPauseTimer === null) {
                this.schedulePauseEnd(pausedUntil);
            }
            return false;
        }
        this.clearPauseTimer();
        this.stateDb.updateSettings({ paused: false, pausedUntil: null });
        if (this.state === 'paused') {
            this.state = 'idle';
        }
        this.stateDb.logActivity({
            action: 'sync',
            localRelPath: '/',
            details: 'Synchronization resumed (pause ended)',
        });
        return true;
    }

    async relocateSyncFolder(oldSyncDir: string, newSyncDirRaw: string): Promise<string> {
        const home = os.homedir();
        const resolvedNew = resolveSyncDirInput(newSyncDirRaw);
        const resolvedOld = path.resolve(oldSyncDir);

        if (resolvedNew === '/' || resolvedNew === home) {
            throw new Error('Cannot use root (/) or home (~) directory directly as the Proton Drive sync folder.');
        }

        if (resolvedNew === resolvedOld) {
            return resolvedNew;
        }

        if (pathsOverlap(resolvedNew, resolvedOld)) {
            throw new Error(`${resolvedNew} and ${resolvedOld} are inside one another; choose a folder outside the current Proton Drive folder`);
        }

        // Nothing may look at the files while they move: a half-moved folder reads as files deleted here. A move that
        // can't finish stays marked, with the engine held, for the next start to finish (see finishRelocation).
        try {
            await this.holdForMove({ timeoutMs: RELOCATE_HOLD_TIMEOUT_MS });
            this.recoverLocalMove();
            await relocateFiles({
                stateDb: this.stateDb,
                from: resolvedOld,
                to: resolvedNew,
                logger: this.logger,
                seams: this.options.moveSeams,
            });
        } catch (error: unknown) {
            if (this.stateDb.getMeta(SYNC_DIR_MOVING) === null) {
                this.releaseHold(); // Nothing moved
                await this.start({ backgroundInitialReconcile: true });
            }
            throw error;
        }
        this.releaseHold();
        this.stateDb.logActivity({
            action: 'sync',
            localRelPath: '/',
            details: `Relocated local sync folder from ${resolvedOld} to ${resolvedNew}`,
        });
        await this.start({ backgroundInitialReconcile: true });
        return resolvedNew;
    }

    // Whether a local file is exactly what Proton Drive holds, so removing its local copy loses nothing.
    private async isUnchangedSyncedCopy(
        relPath: string,
        fullPath: string,
        st: { size: number; mtimeMs: number; ctimeMs?: number },
    ): Promise<boolean> {
        const record = this.stateDb.getItemByPath(relPath);
        // What Proton Drive held when the record was made: the SHA1 it claims, or for a node that claims none, the SHA1
        // of what came down from it (a record with no SHA1 for the cloud side is only made by a download)
        const held = record?.remoteSha1 ?? record?.localSha1;
        if (!record || record.type !== 'file' || record.syncStatus !== 'synced' || !held) {
            return false;
        }
        // Size and mtime say unchanged only if nothing wrote to it since the record: the ctime, which the system sets on
        // every write, says so; an edit that keeps the size and puts the old mtime back (a container, cp -p) is hashed (#105)
        if (
            st.size === record.size &&
            Math.abs(st.mtimeMs - record.localMtimeMs) < 10 &&
            notWrittenSince(st, record) &&
            record.localSha1 === held
        ) {
            return true;
        }
        return (await computeLocalFileSha1(fullPath).catch(() => null)) === held;
    }

    markFoldersSyncing(folderNames: string[]): void {
        for (const name of folderNames) {
            const trimmed = name.trim().replace(/^\/+|\/+$/g, '');
            if (trimmed) {
                this.syncingFolders.add(trimmed);
            }
        }
        if (this.syncingFolders.size > 0 && this.auth.isLoggedIn() && !this.stateDb.getSettings().paused) {
            this.state = 'syncing';
        }
    }

    // The daemon's timer (every reconcileIntervalSec): a full pass only when Proton Drive's events may not have kept
    // everything in sync since the last one (something failed or waits here, the subscriptions are down, a catch-up is
    // due) or the last one is from before the last FULL_PASS_HOUR o'clock: once a night; otherwise nothing, the events
    // doing the work
    async reconcileOnTimer(now = Date.now()): Promise<void> {
        const lastFullPass = Number(this.stateDb.getMeta(LAST_FULL_PASS) ?? 0);
        const watchLost = this.watcher?.takeWatchLost() ?? null;
        if (watchLost !== null) {
            this.logger.warn(`Changes in ${watchLost} could have gone unseen (it couldn't be watched): walking everything now`);
        }
        if (watchLost !== null) {
            this.loseConsistency();
        }
        if (this.reconcileRunning) {
            // The pass running looks at everything; what it may miss (lost meanwhile) makes it inconsistent once over, and
            // the next check walks then. What it marks as waiting to upload, it uploads: none of it is stuck
            this.localWaitingAtLastCheck = new Set();
            return;
        }
        // What waits here is the watcher's, and a start finds it from the records: only what still waited at the check
        // before (stuck, half an hour on) is a pass's to look at
        const waiting = new Set([...this.pendingUploads, ...this.localQueue.keys()]);
        const stuck = [...waiting].find((relPath) => this.localWaitingAtLastCheck.has(relPath));
        this.localWaitingAtLastCheck = waiting;
        const reasons = [
            watchLost !== null ? 'a folder could not be watched' : null,
            !this.consistent && watchLost === null ? 'something the events told of may not have been acted on' : null,
            this.subscriptionsDown ? "Proton Drive's events are not coming" : null,
            this.catchUpPending ? 'the start could not catch up yet' : null,
            lastFullPass < lastFullPassHour(now) ? "the night's check" : null,
            this.failingItems.size > 0 ? `${this.failingItems.size} item(s) failing` : null,
            this.quickAfterPass.size > 0 ? `${this.quickAfterPass.size} change(s) in Proton Drive waiting` : null,
            stuck !== undefined ? `${stuck} still waits to sync here since the last check` : null,
        ].filter((reason) => reason !== null);
        if (reasons.length === 0) {
            return;
        }
        if (!this.catchUpPending) {
            this.logger.info(`A full sync: ${reasons.join('; ')}`);
        }
        await this.reconcileNow({ mayCatchUp: true });
    }

    // mayCatchUp: the pass of the start or of the timer, which may catch up from the events instead (see catchUpLater);
    // a pass asked for by anything else walks everything, and is owed (loseConsistency): a stop that cuts it short is no
    // clean stop. again: the pass asked for while another ran, which has already lost consistency if it was owed
    async reconcileNow(opts: { mayCatchUp?: boolean; again?: boolean } = {}): Promise<void> {
        if (!opts.mayCatchUp) {
            this.catchUpPending = false;
            if (!opts.again) {
                this.loseConsistency();
            }
        }
        if (this.holding()) {
            return; // The pass after the move, at start(), looks at everything
        }
        if (!this.auth.isLoggedIn()) {
            this.state = 'unauthenticated';
            return;
        }
        const settings = this.stateDb.getSettings();
        if (settings.paused) {
            this.state = 'paused';
            return;
        }
        if (this.reconcileRunning) {
            this.reconcileQueued = true;
            return;
        }
        this.dropUnsafePaths(); // Before the pass reads the records (#536)
        this.dropIgnoredRecords(); // The patterns may have changed since
        if (!this.linksLookedAt) {
            this.dropRecordsAtLinks(); // An engine that wasn't started (the CLI's) looks before its first pass (#578)
        }
        if (this.filesGone(true)) {
            return; // Looked at again at the next pass
        }
        this.tellUnmounted();
        // This pass takes the items the user confirmed as deleted for deletes, and uses the confirmation up (unless an
        // item it touches failed: then the next pass does)
        const confirmation = this.missingConfirmed;
        let keepConfirmation = false;

        if (this.catchUpPending && confirmation === null) {
            this.reconcileRunning = true;
            this.inconsistentDuringPass = false;
            let caughtUp = false;
            try {
                caughtUp = await this.catchUpLater();
            } finally {
                this.reconcileRunning = false;
            }
            if (caughtUp && this.inconsistentDuringPass) {
                this.consistent = false; // Lost while it caught up: the next pass on the timer walks
            }
            if (caughtUp) {
                this.passGotThrough();
                if (this.reconcileQueued) {
                    this.reconcileQueued = false;
                    void this.reconcileNow({ again: true });
                }
                return;
            }
            if (this.stopped || this.stateDb.getSettings().paused) {
                return;
            }
        }

        this.reconcileRunning = true;
        this.inconsistentDuringPass = false;
        this.state = 'syncing';
        this.currentAction = 'Starting sync...';
        this.lastError = null;
        this.passFailureError = null;
        this.passFailedPaths.clear();
        this.reconcilePasses += 1;
        // Taken now, so a crawl asked for while this pass runs is left to the next one
        const crawl = this.onlineOnlyCrawlDue || this.reconcilePasses % ONLINE_ONLY_CRAWL_EVERY === 0;
        this.onlineOnlyCrawlDue = false;

        try {
            this.recoverLocalMove();
            if (this.stateDb.recordedTopLevelNames().length === 0) {
                await mkdir(this.localRoot(), { recursive: true }); // A fresh install's; one with records is never made anew
            }
            // Folders that couldn't be watched (no watches left, say) are tried again first: the pass then looks at
            // what changed in them unseen
            if (this.watcher.missesSome()) {
                await this.watcher.watchMissing();
            }
            const generation = this.accountGeneration;
            const root = await this.getRootFolder();
            if (generation !== this.accountGeneration) {
                // Stopped or started again meanwhile, maybe signed in to another account: this root checks nothing (#35)
                this.currentAction = null;
                return;
            }
            // Signed in to another account than the records are of: nothing of them is acted on (#35). The root the pass
            // works with is the one checked; one that can't be had (offline) fails the pass, as before, and checks nothing
            if (!this.recordsAreOf(root.uid)) {
                this.state = 'error';
                this.lastError = this.accountMismatch!.message;
                this.currentAction = null;
                return;
            }
            this.accountVerified = true;
            await this.eventsManager.subscribeDriveScope(root.treeEventScopeId);
            this.index.setRoot(root.uid);
            if (this.stateDb.getMeta(PIN_ROOT_ON_FIRST_SYNC) === '1') {
                // A fresh install syncs everything, as before
                this.stateDb.connection.transaction(() => {
                    this.policy.setPin(root.uid, 'pinned', false);
                    this.stateDb.deleteMeta(PIN_ROOT_ON_FIRST_SYNC);
                })();
            }
            await this.inAvailabilityRun(async () => {
                this.dropStaleEditBaselines();
                this.dropStaleCutShort();
            }, 'the start of a sync pass');
            // Renames and moves made here reach Proton Drive before the pass looks at it
            await this.runReplay();

            // Sync folder-by-folder incrementally so files & folders appear in ~/ProtonDrive
            // and in the GUI dashboard immediately instead of waiting for a full tree scan.
            const remoteMap = new Map<string, NodeEntity>();
            const onlineOnly: OnlineOnlyFolder[] = [];
            const failed: SyncFailure[] = [];
            // Its walk fetches listings ahead: renames and moves made here, and changes in Proton Drive, wait for it to be
            // between two folders (see yieldToChanges), and any change this engine makes to Proton Drive meanwhile makes
            // those fetched before it unused
            this.passGone = [];
            await this.observingLocal((since) =>
                this.reconcileDirectoryIncremental(root, '', remoteMap, this.stateDb.getSettings(), since, onlineOnly, failed, {
                    fetchAhead: true,
                    yieldToChanges: true,
                }),
            );
            if (this.shuttingDown) {
                // Cut short by the shutdown at its next folder or item: nothing it found is acted on, and it got through nothing
                this.currentAction = null;
                return;
            }
            if (this.filesGone(true)) {
                // The folder, or one of the allowed ones, went (or another one is in its place) as the pass walked it:
                // nothing it found gone is acted on, and the hold says what is missing (#714)
                this.currentAction = null;
                return;
            }
            const gone = this.passGone;
            this.passGone = null;
            await this.settleGoneDuringPass(gone, failed);
            // The user's confirmed deletes wait for a pass that got through everything they touch
            const confirmedTouchFailed =
                confirmation !== null &&
                failed.some((f) => [...confirmation.names].some((name) => isWithin(f.relPath, name) || isWithin(name, f.relPath)));
            if (confirmation !== null && !confirmedTouchFailed) {
                await this.trashConfirmedOutOfReach(confirmation);
            } else if (confirmedTouchFailed) {
                keepConfirmation = true;
            }
            // Hides that were waiting for uploads finish once those are done
            await this.completePendingHides();
            // Last, so nothing on this computer waits behind it; renames and moves made meanwhile go between its listings
            if (crawl) {
                await this.crawlOnlineOnly(onlineOnly, true);
            }

            this.lastSyncAt = Date.now();
            for (const [relPath, waiting] of this.waitingForRoom) {
                if (waiting.pass !== this.reconcilePasses) {
                    this.waitingForRoom.delete(relPath); // This pass had nothing to download there
                }
            }
            this.passGotThrough();
            this.consistent = failed.length === 0 && !this.inconsistentDuringPass;
            if (failed.length === 0) {
                this.stateDb.setMeta(LAST_FULL_PASS, String(this.lastSyncAt));
            }
            if (failed.length === 0) {
                this.stateDb.deleteMeta(FAST_STARTS); // Walked everything: the count starts again
            }
            if (failed.length > 0) {
                // Everything else synced; these are tried again at the next pass
                const first = failed[0]!;
                this.lastError =
                    failed.length === 1
                        ? `Could not sync ${first.relPath}: ${first.message}`
                        : `Could not sync ${failed.length} items (${first.relPath}: ${first.message}, and others)`;
                this.passFailureError = this.lastError;
                this.passFailedPaths = new Set(failed.map((f) => f.relPath));
                this.currentAction = null;
                this.state = 'error';
            } else if (this.syncingFolders.size === 0) {
                this.currentAction = null;
                this.state = this.stateDb.getSettings().paused ? 'paused' : 'idle';
            }
        } catch (error: unknown) {
            if (crawl) {
                this.onlineOnlyCrawlDue = true; // The next pass crawls instead
            }
            const msg = error instanceof Error ? error.message : String(error);
            // A mismatch known is what the user needs to hear of, not that the pass couldn't reach Proton Drive (#35)
            this.lastError = this.accountMismatch?.message ?? msg;
            this.currentAction = null;
            this.state = 'error';
            this.logger.error('Reconcile failed', error);
            this.schedulePassRetry();
            this.stateDb.logActivity({
                action: 'error',
                localRelPath: '/',
                details: `Sync error: ${msg}`,
            });
        } finally {
            this.passGone = null; // What a pass cut short found gone is looked at again by the next one
            this.triedDuringWalk.clear();
            this.reconcileRunning = false;
            // Also after a pass that failed or was cut short: what is missing is looked at here, not in the pass
            try {
                this.lookAfterHold(confirmation);
            } catch (error: unknown) {
                this.logger.warn(`Could not look at what is missing after the files came back; the next pass looks again: ${error}`);
            }
            if (confirmation !== null && this.missingConfirmed === confirmation && !keepConfirmation) {
                this.missingConfirmed = null;
            }
            // Drive changes asked for during the pass that its crawl didn't send: it had none, or they came after its last
            // listing (or the pass ended before it)
            if (this.replayAfterPass && !this.stopped) {
                this.replayAfterPass = false;
                void this.runReplay();
            }
            if (this.stopped) {
                this.reconcileQueued = false; // The next start walks, or catches up, as the stop says
            } else if (this.reconcileQueued) {
                this.reconcileQueued = false;
                this.quickAfterPass.clear(); // The pass looks at everything, these too
                void this.reconcileNow({ again: true });
            } else {
                void this.syncQuickAfterPass();
            }
        }
    }

    // The changes that waited for a pass to be over, each synced on its own; one that can't be is left to a pass
    private async syncQuickAfterPass(): Promise<void> {
        if (this.quickAfterPass.size > 0 && !this.reconcileRunning && this.syncingFolders.size === 0 && !this.stopped) {
            this.logger.info(`Syncing ${this.quickAfterPass.size} change(s) in Proton Drive that waited for a sync`);
        }
        while (this.quickAfterPass.size > 0 && !this.reconcileRunning && this.syncingFolders.size === 0 && !this.stopped) {
            const [uid, parentUid] = this.quickAfterPass.entries().next().value!;
            this.quickAfterPass.delete(uid);
            const handling = {};
            this.handlingChanges.set(handling, [uid, parentUid]);
            try {
                await this.tracked(async () => {
                    const settings = this.stateDb.getSettings();
                    if (settings.paused || !this.auth.isLoggedIn()) {
                        return; // The pass after resuming looks at everything
                    }
                    const outcome = await this.syncOneRemoteChange(uid, parentUid);
                    if (outcome === 'busy') {
                        this.quickAfterPass.set(uid, parentUid);
                    } else if (outcome === 'pass') {
                        await this.reconcileNow();
                    }
                });
            } catch (error: unknown) {
                this.loseConsistency();
                this.catchUpPending = false;
                this.logger.warn(`Could not sync a change in Proton Drive after a pass; the next full sync picks it up: ${error}`);
            } finally {
                this.handlingChanges.delete(handling);
            }
        }
    }

    private async reconcileSinglePath(
        relPath: string,
        remoteNode: NodeEntity | undefined,
        localInfo: { isDirectory: boolean; size: number; mtimeMs: number; ctimeMs?: number } | undefined,
        dbRecord: SyncedItemRecord | undefined,
        remoteMap: Map<string, NodeEntity>,
        settings: SyncSettings,
        since: number,
    ): Promise<void> {
        if (this.awaitsRemoteOp(relPath, remoteNode?.uid)) {
            return; // A rename or move made here is on its way to Proton Drive: looked at once it is there
        }
        if (remoteNode && this.recentOwnChanges.trashedRecently(remoteNode.uid)) {
            // Put in the Proton Drive trash from here minutes ago, and still listed: a late answer. Never brought back,
            // nor taken for what is here now (a file or folder made again under its name); a later look decides
            this.logger.info(`Proton Drive still lists ${relPath}, which this computer put in its trash; looking again next sync`);
            return;
        }
        const localFullPath = this.localPath(relPath);
        const symlinkRel = this.symlinkIn(relPath);
        if (symlinkRel !== null) {
            // Symbolic links are never uploaded, followed, overwritten, or taken for a deleted item (#540)
            this.clearPendingUpload(relPath);
            this.noteSkippedSymlink(symlinkRel);
            return;
        }
        const hiddenBy = this.policy.hiddenBy(relPath);
        if (hiddenBy?.hide === 'hidden') {
            return; // Hidden: never downloaded, uploaded or trashed from here
        }
        // Being hidden: its local changes (edits, new files, deletes) sync as for a visible item, so the hide can
        // finish, but nothing new comes down from the cloud
        const hiding = hiddenBy !== null;
        // A file held as cut short is held until the user decides (#300): never uploaded, nor made a conflict of, so its
        // wait to settle is no matter. A change in Proton Drive to what it is an edit of puts that version back at its
        // path, the file kept beside it (see putBackNow).
        // One gone from Proton Drive goes on below: followed where its item moved (its hold with it), or else kept in the
        // desktop Trash, as anything changed here is.
        if (localInfo && !localInfo.isDirectory && this.stateDb.getCutShort(relPath) && (remoteNode || !dbRecord)) {
            this.clearPendingUpload(relPath);
            if (
                remoteNode?.type === NodeType.File &&
                this.cloudMovedOnFromHeld(relPath, remoteNode, dbRecord)
            ) {
                await this.inAvailabilityRun(() => this.putBackNow(relPath, 'changed in Proton Drive'), 'a put back');
            }
            return;
        }
        // A recorded item the user moved here from elsewhere in the sync folder moves in Proton Drive too: never uploaded
        // again, nor waited for as a file being written (a rename sets its ctime)
        if (localInfo && !remoteNode && !dbRecord) {
            const st = await lstat(localFullPath).catch(() => null);
            if (st && (await this.followLocalMoveTo(relPath, st))) {
                return;
            }
        }
        // A file still being written is left alone (not uploaded, nor downloaded over) until it stays as it is
        if (localInfo && !localInfo.isDirectory && changedSinceRecord(localInfo, dbRecord)) {
            const st = await lstat(localFullPath).catch(() => null);
            if (st?.isFile() && this.stillBeingWritten(relPath, st)) {
                return;
            }
        }

        // Case 1: Present remotely, not present locally
        if (remoteNode && !localInfo) {
            this.clearPendingUploadsWithin(relPath);
            if (dbRecord) {
                // Was previously synced, so user deleted it locally -> trash remotely. Look again first: the listing
                // can predate the record being dropped (e.g. by Free up space or Hide) or the item coming back; either
                // way the next pass, with a fresh listing, deals with it.
                const stillTracked = this.stateDb.getItemByPath(relPath) !== null;
                // One that can't be looked at (EACCES, EIO) is not known to be gone: it counts as back (#714)
                const backLocally = await lstat(localFullPath).then(
                    () => true,
                    (error: unknown) => !saysGone(error),
                );
                // Not after a hold, until a pass has looked at what is missing (#46): it may not be back yet
                if (stillTracked && !backLocally && !this.heldBack(relPath)) {
                    if (this.passGone !== null) {
                        this.passGone.push({ relPath, remoteNode }); // Decided once the pass has seen where it may have gone
                    } else if (!(await this.followLocalMoveFrom(relPath))) {
                        const now = await this.stillWhereListed(relPath, remoteNode);
                        if (now) {
                            await this.trashForDeletedLocal(relPath, now);
                        }
                    }
                }
                return;
            }
            // Renamed or moved in the cloud, with its local copy still at the old path: that copy moves here, rather
            // than a new one coming down
            const recorded = this.stateDb.getItemByNodeUid(remoteNode.uid);
            if (recorded?.localRelPath === relPath) {
                return; // Moved here earlier in this pass, after the listing was read: the next look at it syncs it
            }
            if (recorded && this.isResolving(recorded.localRelPath)) {
                return; // Moved in Proton Drive while its conflict is being resolved: the next pass follows it (#104, #140)
            }
            if (recorded && (await this.existsLocally(recorded.localRelPath))) {
                // Moved again on the web since the listing: its copy isn't moved to where it no longer is, nor downloaded
                // there; the next pass finds it where it is. When Proton Drive can't say, the listing's word is taken: a
                // wrong follow is undone by the next pass
                if ((await this.whereListedNow(remoteNode)) === false) {
                    return;
                }
                if (await this.followRemoteMove(remoteNode.uid, recorded.localRelPath, relPath)) {
                    return;
                }
            }
            if (hiding) {
                return;
            }
            // New remote item: it comes to this computer only when pinned, and a folder also to hold something pinned
            // further down (it stays online-only itself). Hidden items never get here (checked above, as isPinned can
            // be true below a hidden folder).
            if (remoteNode.type === NodeType.Folder) {
                if (!this.policy.isPinned(relPath) && !this.policy.hasPinnedBelow(relPath)) {
                    return;
                }
                // As for a file below: never one moved away through the drive since this work began, nor one in the
                // Proton Drive trash now, as the listing it came from may predate that: made and recorded here, it and
                // all it holds would come back
                if (this.driveTouched(relPath, since) || !(await this.liveNode(remoteNode.uid))) {
                    return;
                }
                this.watcher.suppressPath(relPath);
                await ensureNoSymlinkDir(this.localRoot(), relPath, this.mayMakeFolder);
                const st = await lstat(localFullPath);
                this.recordSynced({
                    localRelPath: relPath,
                    nodeUid: remoteNode.uid,
                    parentNodeUid: remoteNode.parentUid ?? null,
                    type: 'folder',
                    localSha1: null,
                    remoteSha1: null,
                    localMtimeMs: st.mtimeMs,
                    remoteMtimeMs: remoteNode.modificationTime.getTime(),
                    size: 0,
                    syncStatus: 'synced',
                    lastError: null,
                }, since);
                this.stateDb.logActivity({
                    action: 'mkdir',
                    localRelPath: relPath,
                    details: 'Created local folder from Proton Drive',
                });
            } else if (
                remoteNode.type === NodeType.File &&
                !isUnsupportedRemoteNode(remoteNode) &&
                this.policy.isPinned(relPath)
            ) {
                // Looked at again, as the listing was read a while ago: a download would replace whatever was put here
                // since (such as what stopped a move here); the next pass syncs it as something on both sides
                if (await this.existsLocally(relPath)) {
                    return;
                }
                // Never one the user moved away here since this work began, nor one in the
                // Proton Drive trash now: the listing it came from may predate its delete, and downloading it would
                // bring back what was deleted, gigabytes of it for nothing (#179)
                if (this.driveTouched(relPath, since)) {
                    return;
                }
                const live = await this.liveNode(remoteNode.uid);
                if (!live) {
                    return;
                }
                // And again once its bytes are in, before it is put in place: deleted while it downloaded, it stays gone
                const stillWanted = async () =>
                    !this.driveTouched(relPath, since) && (await this.liveNode(live.uid).catch(() => live)) !== null;
                // Placed only where nothing is: a file saved at its path meanwhile stays, and the next pass keeps both
                await this.downloadRemoteToLocal(relPath, live, localFullPath, since, stillWanted, { noReplace: true });
            }
            return;
        }

        // Case 2: Present locally, not present remotely
        if (localInfo && !remoteNode) {
            if (dbRecord) {
                // Was previously synced, so it was renamed or moved on Proton Drive, or deleted or trashed there
                await this.afterGoneFromCloudPath(relPath);
                return;
            }
            if (knownNothingAt(localFullPath)) {
                // Moved or deleted here since it was listed: nothing is made in Proton Drive for it. The next pass finds
                // it where it went
                this.clearPendingUpload(relPath);
                return;
            }
            // New local item -> upload/create on Proton Drive
            const parentNode = await this.ensureParentFolderNode(relPath, remoteMap, since);
            if (localInfo.isDirectory) {
                const held = await this.trashHold(parentNode);
                if (held) {
                    // Its folder is in the Proton Drive trash: made there, it would be recorded as synced, and the folder's
                    // removal here would take it for an unchanged copy. Left here unrecorded, which that removal keeps (#160)
                    this.logger.warn(`Not making ${relPath} in Proton Drive: ${held}`);
                    this.clearPendingUpload(relPath);
                    return;
                }
                const { node: createdFolder, created } = await createRemoteFolder(this.sdk, parentNode, path.basename(relPath));
                remoteMap.set(relPath, createdFolder);
                this.indexCreatedFolder(createdFolder, relPath);
                const item: Omit<SyncedItemRecord, 'updatedAt'> = {
                    localRelPath: relPath,
                    nodeUid: createdFolder.uid,
                    parentNodeUid: createdFolder.parentUid ?? parentNode.uid,
                    type: 'folder',
                    localSha1: null,
                    remoteSha1: null,
                    localMtimeMs: localInfo.mtimeMs,
                    remoteMtimeMs: createdFolder.modificationTime.getTime(),
                    size: 0,
                    syncStatus: 'synced',
                    lastError: null,
                };
                if (!this.recordSynced(item, since) && created) {
                    this.adoptStrayNode(relPath, item, since);
                }
                this.stateDb.logActivity({
                    action: 'mkdir',
                    localRelPath: relPath,
                    details: 'Created folder on Proton Drive',
                });
                if (this.journal.hasPending()) {
                    void this.replayRemoteOps(); // A move into it may have been waiting for it
                }
            } else {
                // A file of that name that Proton Drive got after the listing is found by the upload being refused, and
                // judged as if listed (the conflict handling, or its edit baseline), never uploaded over as a revision
                const there = await this.uploadNewFile(relPath, localFullPath, parentNode, since);
                if (there) {
                    const dbRecordNow = this.recordOf(relPath, there.uid);
                    await this.reconcileSinglePath(relPath, there, localInfo, dbRecordNow, remoteMap, settings, since);
                }
            }
            return;
        }

        // Case 3: Deleted both locally and remotely, cleanup stale DB record
        if (!localInfo && !remoteNode && dbRecord) {
            this.clearPendingUpload(relPath);
            this.stateDb.removeItemByPath(relPath);
            return;
        }

        // Case 4: Present both locally and remotely
        if (localInfo && remoteNode) {
            if (localInfo.isDirectory && remoteNode.type === NodeType.Folder) {
                this.clearPendingUpload(relPath);
                if (!dbRecord) {
                    this.recordSynced({
                        localRelPath: relPath,
                        nodeUid: remoteNode.uid,
                        parentNodeUid: remoteNode.parentUid ?? null,
                        type: 'folder',
                        localSha1: null,
                        remoteSha1: null,
                        localMtimeMs: localInfo.mtimeMs,
                        remoteMtimeMs: remoteNode.modificationTime.getTime(),
                        size: 0,
                        syncStatus: 'synced',
                        lastError: null,
                    }, since);
                }
                return;
            }

            // The other way round: Proton Drive's file replaced there by a folder of its name (another computer's git, say),
            // this computer still holding the file. Without this, the record of the file kept the folder from ever coming
            // down, a local file being where a cloud folder is
            if (
                !localInfo.isDirectory &&
                remoteNode.type === NodeType.Folder &&
                dbRecord?.type === 'file' // A file's record: never this folder's, whatever its node
            ) {
                await this.replaceLocalFileByCloudFolder(relPath, localFullPath, remoteNode, dbRecord, remoteMap, settings, since);
                return;
            }

            // A synced file replaced here by a folder of its name (git does that when a script moves into a folder named
            // as it was): the file was deleted here, and the folder is new. Without this, the record of the file kept the
            // folder from ever uploading, a local folder being where a synced file is
            if (
                localInfo.isDirectory &&
                remoteNode.type === NodeType.File &&
                dbRecord?.type === 'file' &&
                dbRecord.nodeUid === remoteNode.uid
            ) {
                await this.replaceSyncedFileByFolder(relPath, remoteNode, dbRecord, localInfo, remoteMap, settings, since);
                return;
            }

            if (!localInfo.isDirectory && remoteNode.type === NodeType.File) {
                if (isUnsupportedRemoteNode(remoteNode)) {
                    this.clearPendingUpload(relPath);
                    return;
                }
                const remoteSha1 = remoteNode.activeRevision?.claimedDigests?.sha1 ?? null;
                const remoteMtimeMs = (
                    remoteNode.activeRevision?.claimedModificationTime ?? remoteNode.modificationTime
                ).getTime();

                // What the record says the cloud held when it was made (its size is the local one, the same then)
                const remoteAtSync: CloudVersion | null = dbRecord
                    ? { sha1: dbRecord.remoteSha1, mtimeMs: dbRecord.remoteMtimeMs, size: dbRecord.size }
                    : null;
                // A node that claims no size has none to compare: against a record, its size is no change (its time and
                // SHA1 still count); an edit baseline kept it as 0, as the remote index does
                const remoteNow: CloudVersion = {
                    sha1: remoteSha1,
                    mtimeMs: remoteMtimeMs,
                    size: getClaimedSize(remoteNode) ?? remoteAtSync?.size ?? 0,
                };
                // Proton Drive answering with a version this computer replaced minutes ago (by an upload or a download) is
                // a late answer, not a change made elsewhere: nothing is downloaded over the newer one, recorded as synced
                // from it (an edit undone here, back to that version, uploads once it answers on time) or made a conflict
                // of; a later look decides. Only a file changed here since, over its own earlier upload, is uploaded
                // (below): Proton Drive then holds what this computer last sent, which what is here is newer than.
                const lateAnswer =
                    (!remoteAtSync || cloudChangedSince(remoteAtSync, remoteNow)) && this.recentOwnChanges.isLateVersion(remoteNode.uid, remoteNow);
                // A game's save written every 10 seconds: the next write comes before Proton stops answering with the
                // upload before the last. It is no conflict, whose keep-both would bring the older one back over the
                // newest write. Never for a conflict already waiting here: what the user chooses decides that one
                const overOwnUpload =
                    lateAnswer &&
                    dbRecord !== undefined &&
                    dbRecord.syncStatus !== 'conflict' &&
                    !this.stateDb.hasWaitingConflict(relPath) &&
                    this.recentOwnChanges.isLateOwnUpload(remoteNode.uid, remoteNow);
                if (lateAnswer && !overOwnUpload) {
                    this.clearPendingUpload(relPath);
                    this.logger.info(`Proton Drive still answers with an earlier version of ${relPath}; looking again next sync`);
                    return;
                }

                // Fast path: the local file's time and size match the record, and the cloud hasn't changed since it: no
                // SHA1 recomputation needed
                // A conflict still waiting here is looked at in full, so that once both sides hold the same content
                // (synced by a download, say) it is closed (#68)
                if (
                    dbRecord &&
                    remoteAtSync &&
                    dbRecord.syncStatus === 'synced' &&
                    !this.stateDb.hasWaitingConflict(relPath) &&
                    notWrittenSince(localInfo, dbRecord) &&
                    Math.abs(localInfo.mtimeMs - dbRecord.localMtimeMs) < 10 &&
                    localInfo.size === dbRecord.size &&
                    !cloudChangedSince(remoteAtSync, remoteNow)
                ) {
                    this.clearPendingUpload(relPath);
                    return;
                }

                const hashedFrom = Date.now(); // a write from here on is newer than what the hash below reads
                const localSha1 = await computeLocalFileSha1(localFullPath).catch((error: unknown) => {
                    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') {
                        this.logger.warn(`Could not read ${relPath} to compare it with Proton Drive: ${error}`);
                    }
                    return null;
                });
                if (localSha1 === null) {
                    return; // Gone (freed, say) or unreadable since it was listed: the next pass looks again
                }
                if (overOwnUpload) {
                    if (localSha1 !== dbRecord?.localSha1) {
                        const parentNode = await this.ensureParentFolderNode(relPath, remoteMap, since);
                        await this.uploadLocalToRemote(relPath, localFullPath, parentNode, since, remoteNode.uid);
                    } else {
                        this.clearPendingUpload(relPath);
                        this.logger.info(`Not downloading ${relPath}: Proton Drive still answers with this computer's previous upload of it`);
                    }
                    return;
                }
                if (remoteSha1 && localSha1 === remoteSha1) {
                    const synced = this.recordSynced({
                        localRelPath: relPath,
                        nodeUid: remoteNode.uid,
                        parentNodeUid: remoteNode.parentUid ?? null,
                        type: 'file',
                        localSha1,
                        remoteSha1,
                        localMtimeMs: localInfo.mtimeMs,
                        remoteMtimeMs,
                        size: localInfo.size,
                        syncStatus: 'synced',
                        lastError: null,
                        contentReadAt: hashedFrom, // what the hash read: a write during it is newer (#109)
                    }, since);
                    // Both sides were just compared and hold the same content: a conflict waiting for the user here is
                    // over (#68). Only here: a record written as synced elsewhere (an upload by the watcher, say) says
                    // nothing about what the other side holds
                    if (synced && !this.manualResolvingPaths.has(relPath)) {
                        this.stateDb.closeWaitingConflict(relPath, 'in-sync');
                    }
                    return;
                }

                // With no record, a file with an edit baseline is an edit of the version the baseline names: a new
                // revision of it if the cloud still has that, the conflict handling if the cloud changed since or has
                // another node there. Without a baseline it is a new file.
                const edit = dbRecord ? null : this.stateDb.getEditBaseline(relPath);
                const editOfThis = edit?.nodeUid === remoteNode.uid ? edit : null;
                const localChangedSinceSync = !dbRecord || localSha1 !== dbRecord.localSha1;
                const remoteChangedSinceSync = remoteAtSync
                    ? cloudChangedSince(remoteAtSync, remoteNow)
                    : !editOfThis || cloudChangedSince(editOfThis, remoteNow);

                if (localChangedSinceSync && !remoteChangedSinceSync) {
                    const parentNode = await this.ensureParentFolderNode(relPath, remoteMap, since);
                    await this.uploadLocalToRemote(relPath, localFullPath, parentNode, since, remoteNode.uid);
                } else if (!localChangedSinceSync && remoteChangedSinceSync) {
                    if (!hiding) {
                        // Placed only over the file as it was looked at, before it was hashed: one saved while the new
                        // version downloaded stays, and the next pass keeps both
                        await this.downloadRemoteToLocal(relPath, remoteNode, localFullPath, since, unwrittenSince(localFullPath, localInfo));
                    } else {
                        this.clearPendingUpload(relPath);
                    }
                } else if (localChangedSinceSync && remoteChangedSinceSync) {
                    this.clearPendingUpload(relPath);
                    await this.handleFileConflict(
                        relPath,
                        localFullPath,
                        remoteNode,
                        localSha1,
                        remoteSha1,
                        localInfo.mtimeMs,
                        remoteMtimeMs,
                        remoteMap,
                        settings,
                        since,
                        dbRecord,
                    );
                } else if (dbRecord && localSha1 === dbRecord.localSha1) {
                    this.clearPendingUpload(relPath);
                    if (dbRecord.syncStatus === 'synced') {
                        // Neither side changed: only the ctime moved (a chmod, a rename, a layout move). The record is current
                        // as of before the hash, so the next pass's fast path applies again instead of hashing on every pass
                        // (a cloud file with no sha1 never reaches the equal-content branch that would re-record it, #105)
                        this.stateDb.touchItem(relPath, hashedFrom);
                        // And both sides hold what the record says, the cloud's version (synced by a download, say): a
                        // conflict still waiting here is over, as the equal-content branch closes one for a cloud with a
                        // sha1 (#68, #88)
                        if (!this.manualResolvingPaths.has(relPath)) {
                            this.stateDb.closeWaitingConflict(relPath, 'in-sync');
                        }
                    }
                }
                return;
            }
            // Local file vs remote folder (or vice versa): never uploaded as is
            this.clearPendingUpload(relPath);
        }
    }

    // A synced file whose path holds a folder here now (see reconcileSinglePath). The file was deleted here: unchanged in
    // Proton Drive since it was synced, it goes to the Proton Drive trash as any file deleted here does; changed there
    // since, it is never trashed but kept under the usual conflict name, and comes back here beside the folder. Either
    // way its record goes, and the folder is made in Proton Drive, its contents uploading as new files.
    private async replaceSyncedFileByFolder(
        relPath: string,
        remoteNode: NodeEntity,
        dbRecord: SyncedItemRecord,
        localInfo: { isDirectory: boolean; size: number; mtimeMs: number; ctimeMs?: number },
        remoteMap: Map<string, NodeEntity>,
        settings: SyncSettings,
        since: number,
    ): Promise<void> {
        const remoteNow: CloudVersion = {
            sha1: remoteNode.activeRevision?.claimedDigests?.sha1 ?? null,
            mtimeMs: (remoteNode.activeRevision?.claimedModificationTime ?? remoteNode.modificationTime).getTime(),
            size: getClaimedSize(remoteNode) ?? dbRecord.size,
        };
        const atSync: CloudVersion = { sha1: dbRecord.remoteSha1, mtimeMs: dbRecord.remoteMtimeMs, size: dbRecord.size };
        if (!cloudChangedSince(atSync, remoteNow)) {
            await this.trashRemoteNodeForDeletedLocal(relPath, remoteNode);
            if (this.stateDb.getItemByPath(relPath)) {
                return; // Not trashed (offline, say): the next pass tries again
            }
        } else {
            try {
                const kept = await this.placeUnderConflictName(remoteNode.uid, remoteNode.parentUid ?? '', relPath, true);
                this.stateDb.removeItemByPath(relPath);
                this.index.removeSubtree(remoteNode.uid);
                this.stateDb.logActivity({
                    action: 'conflict',
                    localRelPath: relPath,
                    details: `A folder took the place of this file here while Proton Drive's changed: kept as ${kept}`,
                });
            } catch (error: unknown) {
                this.logger.warn(`Could not keep ${relPath} aside in Proton Drive for the folder now in its place: ${error}`);
                return;
            }
        }
        remoteMap.delete(relPath);
        await this.reconcileSinglePath(relPath, undefined, localInfo, undefined, remoteMap, settings, since);
    }

    // A synced file whose path holds a folder in Proton Drive now, its file gone from there (see reconcileSinglePath). The
    // file was deleted in Proton Drive: unchanged here since it was synced, it goes here too (Proton Drive's trash has
    // it); changed here since, it is kept under the usual conflict name, a new file to upload. Either way its record goes
    // (before the file, so that no record is ever left without its file), and the folder comes down.
    private async replaceLocalFileByCloudFolder(
        relPath: string,
        localFullPath: string,
        remoteNode: NodeEntity,
        dbRecord: SyncedItemRecord,
        remoteMap: Map<string, NodeEntity>,
        settings: SyncSettings,
        since: number,
    ): Promise<void> {
        const localSha1 = await computeLocalFileSha1(localFullPath).catch(() => null);
        if (localSha1 === null) {
            return; // Gone or unreadable since it was listed: the next pass looks again
        }
        let kept: string | null = null;
        if (localSha1 !== dbRecord.localSha1) {
            kept = path.relative(this.localRoot(), await createLocalConflictCopy(localFullPath)).split(path.sep).join('/');
        }
        this.watcher.suppressPath(relPath);
        this.stateDb.removeItemByPath(relPath);
        await unlink(localFullPath);
        this.stateDb.logActivity({
            action: kept === null ? 'delete-local' : 'conflict',
            localRelPath: relPath,
            details:
                kept === null
                    ? 'Removed local file: a folder of its name took its place in Proton Drive'
                    : `A folder of its name took its place in Proton Drive while it changed here: kept as ${kept}`,
        });
        if (kept !== null) {
            this.markPendingUpload(kept);
        }
        await this.reconcileSinglePath(relPath, remoteNode, undefined, undefined, remoteMap, settings, since);
    }

    private async handleFileConflict(
        relPath: string,
        localFullPath: string,
        remoteNode: NodeEntity,
        localSha1: string,
        remoteSha1: string | null,
        localMtimeMs: number,
        remoteMtimeMs: number,
        remoteMap: Map<string, NodeEntity>,
        settings: SyncSettings,
        since: number,
        // The record this conflict was found against: one written since (a resolution by hand, say) means the pass's view
        // of the file is out of date, and acting on it would undo what was done meanwhile (#77)
        recordSeen?: SyncedItemRecord,
    ): Promise<void> {
        const strategy = settings.conflictStrategy;
        if ((this.stateDb.getItemByPath(relPath)?.updatedAt ?? null) !== (recordSeen?.updatedAt ?? null)) {
            return; // The next pass decides, from what the file and its record are then
        }
        if (this.isResolving(relPath)) {
            // Being resolved right now: by the user by hand, whose choice is what happens to it (#77), or by the setting
            // in another look (a pass and a watcher look can reach one conflict at once), which holds the claim (#140)
            return;
        }
        if (this.driveTouched(relPath, since)) {
            // Renamed or moved here since this work read it: what was read is no longer what is at this path, even with
            // no record to say so. The next pass decides, from what is there then (#139)
            return;
        }
        if (strategy === 'keep-both' && this.stillChangingWhenLetThrough(relPath)) {
            // Still being written: the cloud version would be downloaded only to be thrown away once the file changes
            // again (#67 keeps the newer local writes), every time it is let through. Nothing is touched; a pass once
            // it has gone quiet keeps both (#70). Said once in the log, so that a file that never stops is explained
            if (!this.keepBothDeferred.has(relPath)) {
                this.keepBothDeferred.add(relPath);
                this.logger.info(`Keeping both versions of ${relPath} once it stops changing: it is still being written`);
            }
            return;
        }
        this.keepBothDeferred.delete(relPath);
        const notify = () =>
            sendDesktopNotification({
                title: 'Proton Drive Sync Conflict',
                body: `Conflict detected on ${relPath} (strategy: ${strategy})`,
                urgency: 'normal',
                enabled: settings.notificationsEnabled,
            });

        if (strategy === 'prompt') {
            this.stateDb.setItemStatus(relPath, 'conflict', 'Both local and remote files were modified');
            // One already waiting there (each pass finds it again) is refreshed, and the user is told only once (#66)
            const { queued } = this.stateDb.queueConflict({
                localRelPath: relPath,
                nodeUid: remoteNode.uid,
                localSha1,
                remoteSha1,
                localMtimeMs,
                remoteMtimeMs,
            });
            if (queued) {
                notify();
                this.stateDb.logActivity({
                    action: 'conflict',
                    localRelPath: relPath,
                    details: 'Conflict queued for manual resolution',
                });
            }
            return;
        }
        notify();

        // Claimed until it is done: a manual resolution of it meanwhile is refused (#77)
        this.strategyResolvingPaths.add(relPath);
        try {
            // keep-both: the only strategy that settles a conflict on its own, and it never replaces either side (#91)
            const kept = await this.keepBoth(relPath, localFullPath, localSha1, remoteNode, remoteMap, since);
            if (kept === null) {
                return; // Changed meanwhile: the next pass keeps both again, and a conflict waiting there keeps waiting
            }
            const conflictCopyRelPath = kept.copyPath;

            this.stateDb.settleConflict({
                localRelPath: relPath,
                nodeUid: remoteNode.uid,
                localSha1,
                remoteSha1,
                localMtimeMs,
                remoteMtimeMs,
                resolution: 'keep-both',
                conflictCopyPath: conflictCopyRelPath,
            });
            this.stateDb.logActivity({
                action: 'conflict',
                localRelPath: relPath,
                // A copy moved or deleted before it uploaded is in the log already, from uploadConflictCopy
                details:
                    conflictCopyRelPath === null
                        ? 'Resolved conflict with keep-both'
                        : `Resolved conflict with keep-both: saved ${conflictCopyRelPath}`,
            });
        } finally {
            this.strategyResolvingPaths.delete(relPath);
        }
    }

    // Keeps both versions of a file in conflict: its local content as a conflict copy, uploaded as a new file, and the
    // cloud's version in its place. Returns where the copy ends up. One conflict makes one copy (#25): a retry after the
    // download failed goes on from the copy the earlier try made (see earlierKeepBothCopy), and nothing else is ever
    // taken for it. A copy nothing tracks yet is uploaded as made; refused (its name taken in Proton Drive), it stays as
    // it is and a new copy is made, so no file anything tracks is ever renamed.
    // copyPath is null when the user moved or deleted the copy before it uploaded (#122, #127): both were kept as asked,
    // but no copy is where it was made.
    // Returns null, with the local file left as it is, when it changed after its copy was taken (still being written,
    // say: #67): what was written since would be lost under the cloud's version. The next pass keeps both again, from
    // what it holds then; the copy made here stays, a new local file to that pass.
    private async keepBoth(
        relPath: string,
        localFullPath: string,
        localSha1: string,
        remoteNode: NodeEntity,
        remoteMap: Map<string, NodeEntity>,
        since: number,
    ): Promise<{ copyPath: string | null } | null> {
        const symlinkRel = this.symlinkIn(relPath);
        if (symlinkRel !== null) {
            this.noteSkippedSymlink(symlinkRel);
            return null;
        }
        // Room for the cloud's version and a copy of the local file, before either is made: a conflict that waits for room
        // changes nothing here
        const bothSize = sizeToDownload(remoteNode) + ((await lstat(localFullPath).catch(() => null))?.size ?? 0);
        if (!this.leavesReserve(await this.diskFreeIfRead(), bothSize)) {
            this.noteWaitingForRoom(relPath, remoteNode, bothSize);
            throw new NoRoomError();
        }
        // The local file as it was when copied: checked again just before the cloud's version replaces it
        const snapshot = async (sha1: string) => {
            const st = await lstat(localFullPath).catch(() => null);
            return st?.isFile() ? { size: st.size, mtimeMs: st.mtimeMs, sha1 } : null;
        };
        const unchangedSince = (copied: { size: number; mtimeMs: number; sha1: string } | null) => async () => {
            const asCopied = async () => {
                const st = await lstat(localFullPath).catch(() => null);
                return Boolean(copied && st?.isFile() && st.size === copied.size && st.mtimeMs === copied.mtimeMs);
            };
            if (!(await asCopied())) {
                return false;
            }
            const sha1 = await computeLocalFileSha1(localFullPath).catch(() => null);
            // Looked at again after reading it all: a write while it was being read is a change too
            return sha1 === copied!.sha1 && (await asCopied());
        };
        const changedMeanwhile = async (madeAs?: string, copySha1?: string) => {
            if (madeAs !== undefined && copySha1 !== undefined) {
                await this.dropUntrackedCopy(madeAs, copySha1);
                this.keepBothCopies.delete(relPath);
            }
            this.logger.info(`Keeping both versions of ${relPath} next time: it changed after its conflict copy was made`);
            return null;
        };
        const earlier = await this.earlierKeepBothCopy(relPath, localSha1);
        let copyRelPath: string | null = null;
        if (earlier?.inCloud) {
            copyRelPath = earlier.relPath;
        } else if (earlier) {
            const parentNode = await this.ensureParentFolderNode(earlier.relPath, remoteMap, since);
            const fullPath = this.localPath(earlier.relPath);
            // Moved or deleted by the user as it uploads: no earlier copy then, and a new one is made below (#137)
            const gone = async () =>
                lstat(fullPath).then(
                    () => false,
                    (error: NodeJS.ErrnoException) => error.code === 'ENOENT',
                );
            if (await this.trashHold(parentNode)) {
                // In a folder in the Proton Drive trash: the copy stays here unrecorded, as uploadConflictCopy leaves one
                // (#160), and the folder's removal here keeps it
                copyRelPath = earlier.relPath;
            } else {
                const result = await this.uploadLocalToRemote(earlier.relPath, fullPath, parentNode, since, undefined, 'skip', gone).catch(
                    async (error: unknown) => {
                        if ((error as NodeJS.ErrnoException).code === 'ENOENT' && (await gone())) {
                            this.keepBothCopies.delete(relPath);
                            return null;
                        }
                        throw error;
                    },
                );
                copyRelPath = result === null || result.status === 'skipped' ? null : earlier.relPath;
            }
        }
        if (copyRelPath !== null) {
            // The earlier copy holds localSha1: the local file must still be that
            const copied = await snapshot(localSha1);
            if (!(await this.downloadRemoteToLocal(relPath, remoteNode, localFullPath, since, unchangedSince(copied)))) {
                return changedMeanwhile(); // Uploaded already: that copy stays
            }
            this.keepBothCopies.delete(relPath);
            return { copyPath: copyRelPath };
        }
        const copyWhen = new Date();
        const copyHost = os.hostname();
        const madeAs = path.relative(this.localRoot(), await createLocalConflictCopy(localFullPath, copyWhen, copyHost)).split(path.sep).join('/');
        // What the copy holds, which may be newer than localSha1 (read before): the local file must still be that
        const copySha1 = await computeLocalFileSha1(this.localPath(madeAs));
        const copied = await snapshot(copySha1);
        this.keepBothCopies.set(relPath, { copyRelPath: madeAs, sha1: copySha1 });
        if (!(await this.downloadRemoteToLocal(relPath, remoteNode, localFullPath, since, unchangedSince(copied)))) {
            // The copy goes: the local file holds what it does, or newer. One copy per try would otherwise pile up (and
            // upload) for as long as the file keeps changing.
            return changedMeanwhile(madeAs, copySha1);
        }
        // Past the download no retry comes (the file now holds the cloud's version): a copy whose upload fails here is
        // a new local file to the next pass
        this.keepBothCopies.delete(relPath);
        return { copyPath: await this.uploadConflictCopy(madeAs, path.posix.basename(relPath), copyWhen, copyHost, remoteMap, since) };
    }

    // Removes a conflict copy just made, while nothing tracks it (no record, no index entry) and it still holds what it
    // was made with; otherwise it stays, as a file of its own
    private async dropUntrackedCopy(copyRelPath: string, sha1: string): Promise<void> {
        const fullPath = this.localPath(copyRelPath);
        if (this.stateDb.getItemByPath(copyRelPath) || this.index.getByPath(copyRelPath)) {
            return;
        }
        if ((await computeLocalFileSha1(fullPath).catch(() => null)) !== sha1) {
            return;
        }
        this.watcher.suppressPath(copyRelPath);
        await unlink(fullPath).catch(() => {});
    }

    // The copy an earlier, unfinished keep-both of this file made of this same content, if it can still be it: as made
    // (a file nothing tracks: no record and no index entry), or uploaded since, when Proton Drive holds that copy there
    // with that content now (inCloud: nothing more to upload). A copy of an earlier conflict, finished, is never in
    // keepBothCopies; one changed, moved or edited in the cloud since is no longer it.
    private async earlierKeepBothCopy(relPath: string, localSha1: string): Promise<{ relPath: string; inCloud: boolean } | null> {
        const earlier = this.keepBothCopies.get(relPath);
        if (!earlier || earlier.sha1 !== localSha1) {
            return null;
        }
        const copyRelPath = earlier.copyRelPath;
        const fullPath = this.localPath(copyRelPath);
        const st = lstatSync(fullPath, { throwIfNoEntry: false });
        if (!st?.isFile() || (await computeLocalFileSha1(fullPath).catch(() => null)) !== localSha1) {
            return null;
        }
        const record = this.stateDb.getItemByPath(copyRelPath);
        if (!record && !this.index.getByPath(copyRelPath)) {
            return { relPath: copyRelPath, inCloud: false };
        }
        if (record?.type !== 'file' || record.syncStatus !== 'synced' || record.localSha1 !== localSha1) {
            return null;
        }
        const there = await this.nodeStillAt(record.nodeUid, record.parentNodeUid, copyRelPath);
        return there?.activeRevision?.claimedDigests?.sha1 === localSha1 ? { relPath: copyRelPath, inCloud: true } : null;
    }

    // Uploads a conflict copy just made here as a new file, never over a cloud file that already has its name: refused,
    // the copy takes the next conflict name free here and tries again (a few times). Returns the path it ends up at.
    private async uploadConflictCopy(
        copyRelPath: string,
        originalBaseName: string,
        when: Date,
        host: string,
        remoteMap: Map<string, NodeEntity>,
        since: number,
    ): Promise<string | null> {
        const root = this.localRoot();
        const parentDir = parentOf(copyRelPath);
        let relPath = copyRelPath;
        let n = 0;
        while (n < 100 && joinRel(parentDir, formatConflictFileName(originalBaseName, when, host, n)) !== copyRelPath) {
            n += 1;
        }
        if (n === 100) {
            n = 0;
        }
        for (let attempt = 0; attempt < 10; attempt++) {
            const parentNode = await this.ensureParentFolderNode(relPath, remoteMap, since);
            const fullPath = localPathIn(root, relPath);
            // Only a copy that isn't there: one that can't be looked at (EACCES, EIO) is still the user's edit, uploaded
            const gone = async () =>
                lstat(fullPath).then(
                    () => false,
                    (error: NodeJS.ErrnoException) => error.code === 'ENOENT',
                );
            // The user deleted or moved the copy meanwhile (through Files, say): theirs to do, and both were kept as asked.
            // A copy moved is a new local file wherever it went, which a later look uploads (#122)
            const leftByTheUser = () => {
                this.logger.info(`The conflict copy ${relPath} was moved or deleted before it uploaded; left as the user left it`);
                this.stateDb.logActivity({
                    action: 'conflict',
                    localRelPath: relPath,
                    details: `The conflict copy ${relPath} was moved or deleted before it uploaded; left as it is`,
                });
                return null;
            };
            if (await gone()) {
                return leftByTheUser();
            }
            const held = await this.trashHold(parentNode);
            if (held) {
                // Its folder is in the Proton Drive trash (trashed elsewhere meanwhile), or that couldn't be checked: put
                // there, the copy would be recorded as synced, and the folder's removal here would take the only copy of
                // the user's version as an unchanged one. Left here unrecorded instead: a file only on this computer,
                // which that removal keeps (#150)
                this.logger.warn(`The conflict copy ${relPath} stays on this computer: ${held}`);
                return relPath;
            }
            const result = await this.uploadLocalToRemote(relPath, fullPath, parentNode, since, undefined, 'skip', gone).catch(
                async (error: unknown) => {
                    if ((error as NodeJS.ErrnoException).code === 'ENOENT' && (await gone())) {
                        return 'gone' as const;
                    }
                    throw error;
                },
            );
            if (result === 'gone') {
                return leftByTheUser();
            }
            if (result.status !== 'skipped') {
                return relPath;
            }
            let next: string;
            do {
                n += 1;
                next = joinRel(parentDir, formatConflictFileName(originalBaseName, when, host, n));
            } while (await this.existsLocally(next));
            this.watcher.suppressPath(relPath);
            this.watcher.suppressPath(next);
            if (moveWithoutReplacing(localPathIn(root, relPath), localPathIn(root, next))) {
                relPath = next;
            }
        }
        throw new Error(`No free name in Proton Drive for ${copyRelPath}`);
    }

    async resolveConflictManually(
        conflictId: number,
        choice: 'keep-both' | 'keep-local' | 'keep-remote',
    ): Promise<ConflictRecord> {
        this.catchUpPending = false; // What it does is left to a walk, not to a catch-up from the events
        if (this.holding()) {
            throw new Error(BUSY_MOVING);
        }
        this.refuseWhileFilesGone();
        await this.refuseUntilAccountChecked();
        if (this.holding()) {
            throw new Error(BUSY_MOVING); // again: a move of the files may have begun while it looked
        }
        return this.tracked(() => this.resolveConflictNow(conflictId, choice));
    }

    private async resolveConflictNow(
        conflictId: number,
        choice: 'keep-both' | 'keep-local' | 'keep-remote',
    ): Promise<ConflictRecord> {
        const conflict = this.stateDb.getConflictById(conflictId);
        if (!conflict) {
            throw new ConflictRefusedError(404, `Conflict #${conflictId} not found`);
        }
        if (conflict.resolved) {
            throw new ConflictRefusedError(409, `Conflict #${conflictId} is already resolved`);
        }
        if (this.resolvingConflicts.has(conflictId)) {
            throw new ConflictRefusedError(409, `Conflict #${conflictId} is being resolved`);
        }
        if (this.strategyResolvingPaths.has(conflict.localRelPath)) {
            throw new ConflictRefusedError(
                409,
                `Proton Drive is resolving ${conflict.localRelPath} by your conflict setting right now; try again in a moment`,
            );
        }
        if (choice !== 'keep-remote') {
            this.refuseUploadOfHeld(conflict.localRelPath);
        }
        this.resolvingConflicts.add(conflictId);
        this.manualResolvingPaths.add(conflict.localRelPath);
        try {
            await this.resolveUnresolvedConflict(conflict, choice);
        } catch (error: unknown) {
            if (error instanceof NoRoomError) {
                this.forgetWaitingForRoom(conflict.localRelPath); // Said to the user now, not left waiting
                throw new ConflictRefusedError(409, `${error.message}. Free up some space, then try again`);
            }
            throw error;
        } finally {
            this.resolvingConflicts.delete(conflictId);
            this.manualResolvingPaths.delete(conflict.localRelPath);
        }
        return this.stateDb.getConflictById(conflictId)!;
    }

    private async resolveUnresolvedConflict(
        conflict: ConflictRecord,
        choice: 'keep-both' | 'keep-local' | 'keep-remote',
    ): Promise<void> {
        const conflictId = conflict.id;
        const symlinkRel = this.symlinkIn(conflict.localRelPath);
        if (symlinkRel !== null) {
            this.noteSkippedSymlink(symlinkRel);
            throw new ConflictRefusedError(409, `${conflict.localRelPath} crosses symbolic link ${symlinkRel}, which isn't synced`);
        }
        const localFullPath = this.localPath(conflict.localRelPath);
        const remoteMap = new Map<string, NodeEntity>();

        await this.observingLocal(async (since) => {
            const remoteNode = await this.sdk.getNode(conflict.nodeUid);
            if (choice === 'keep-local') {
                const parentNode = await this.ensureParentFolderNode(conflict.localRelPath, remoteMap, since);
                const root = await this.getRootFolder().catch(() => null);
                if (!root || (parentNode.uid !== root.uid && (parentNode.trashTime || (await this.inTrashedFolder(parentNode))))) {
                    // The folder it goes in is in the Proton Drive trash (or that couldn't be checked): a file put
                    // there would be trash too, and the next pass would remove it here as deleted in the cloud (#111)
                    throw new ConflictRefusedError(
                        409,
                        `The folder holding ${conflict.localRelPath} is in the Proton Drive trash, or Proton Drive couldn't check: nothing was changed. Restore the folder there, or try again later`,
                    );
                }
                // Again, just before the upload: cut short, or opened to be replaced, while Proton Drive was asked
                this.refuseUploadOfHeld(conflict.localRelPath);
                if (remoteNode.trashTime || (await this.inTrashedFolder(remoteNode))) {
                    // In the Proton Drive trash: a revision would land there, and the next pass would take the file for
                    // deleted in the cloud and remove it here (#111). Kept as a new file at its place instead; a file
                    // made there meanwhile isn't overwritten
                    const result = await this.uploadLocalToRemote(conflict.localRelPath, localFullPath, parentNode, since, undefined, 'skip');
                    if (result.status !== 'uploaded') {
                        // Not uploaded (the trash still holds its name, say), or matched to a node that may be the
                        // trashed one: the file is let go of the trashed node, so the next pass takes it for a new file
                        // on this computer and keeps it, rather than for one deleted in the cloud
                        this.stateDb.removeItemByPath(conflict.localRelPath);
                        this.logger.warn(
                            `Keep Local: ${conflict.localRelPath} is in the Proton Drive trash; it stays on this computer and uploads as a new file once its name is free`,
                        );
                    }
                } else {
                    await this.uploadLocalToRemote(conflict.localRelPath, localFullPath, parentNode, since, remoteNode.uid);
                }
                this.stateDb.markConflictResolved(conflictId, 'keep-local');
            } else if (choice === 'keep-remote') {
                // The local file as the user chose to replace it: a save made while the cloud's version downloads is
                // newer than what they chose about, so it is never replaced (#104), as keep-both never does (#67)
                const chosenOver = await lstat(localFullPath).catch(() => null);
                const chosenSha1 = chosenOver?.isFile() ? await computeLocalFileSha1(localFullPath).catch(() => null) : null;
                const asChosen = async () => {
                    const st = await lstat(localFullPath).catch(() => null);
                    if (!chosenOver || !st?.isFile() || st.size !== chosenOver.size || st.mtimeMs !== chosenOver.mtimeMs) {
                        return !chosenOver && !st; // gone then and now: nothing to keep
                    }
                    return (await computeLocalFileSha1(localFullPath).catch(() => null)) === chosenSha1;
                };
                if (!(await this.downloadRemoteToLocal(conflict.localRelPath, remoteNode, localFullPath, since, asChosen))) {
                    throw new ConflictRefusedError(
                        409,
                        `${conflict.localRelPath} changed (saved, moved or deleted) while Proton Drive's version downloaded, so it was left as it is; try again`,
                    );
                }
                this.stateDb.markConflictResolved(conflictId, 'keep-remote');
                // What it held, as the user chose to replace it, is gone: so is a hold of it as cut short (#300)
                this.stateDb.dropCutShort(conflict.localRelPath);
            } else {
                const localSha1 = await computeLocalFileSha1(localFullPath);
                this.refuseUploadOfHeld(conflict.localRelPath); // Again, as it was read: its copy uploads
                const kept = await this.keepBoth(conflict.localRelPath, localFullPath, localSha1, remoteNode, remoteMap, since);
                if (kept === null) {
                    throw new ConflictRefusedError(409, `${conflict.localRelPath} changed while both were being kept; try again`);
                }
                // A null copy path leaves the row's as it is (COALESCE), which a waiting row never has set
                this.stateDb.markConflictResolved(conflictId, 'keep-both', kept.copyPath);
            }
            // Resolved, whichever way: a keep-both of it left unfinished before is over too (see keepBoth)
            this.keepBothCopies.delete(conflict.localRelPath);
        });
    }

    // With beforePlacing, the download replaces the local file only if it answers true just before (see keepBoth).
    // Answers whether the local file is now the cloud's version (or one the cloud's can't be).
    private async downloadRemoteToLocal(
        relPath: string,
        remoteNode: NodeEntity,
        localFullPath: string,
        since: number,
        beforePlacing?: () => Promise<boolean>,
        // A new file: placed only where nothing is
        opts: { noReplace?: boolean } = {},
    ): Promise<boolean> {
        const root = this.localRoot();
        const symlinkRel = findSymlinkInPath(root, relPath);
        if (symlinkRel !== null) {
            this.noteSkippedSymlink(symlinkRel);
            return false;
        }
        const transferId = `dl:${relPath}`;
        const size = sizeToDownload(remoteNode);
        // Stops it if the disk falls below the reserve as it runs (see ROOM_LOOKED_AT_EVERY_BYTES)
        const outOfRoom = new AbortController();
        let lookedAt = 0;
        this.watcher.suppressPath(relPath, 10000);
        this.activeTransfers.set(transferId, {
            id: transferId,
            direction: 'download',
            relPath,
            bytesTransferred: 0,
            totalBytes: remoteNode.activeRevision?.claimedSize ?? 0,
            startedAt: Date.now(),
        });
        this.stateEvents.touch(relPath);

        try {
            // Before anything is placed or hashed here: a write from then on is newer than what the record says (#109)
            const readFrom = Date.now();
            const result = await downloadDriveNodeToLocal({
                sdk: this.sdk,
                logger: this.logger,
                remoteNode,
                localPath: localFullPath,
                rootDir: root,
                mayMake: this.mayMakeFolder,
                onProgress: (downloadedBytes, totalBytes) => {
                    const current = this.activeTransfers.get(transferId);
                    if (current) {
                        current.bytesTransferred = downloadedBytes;
                        current.totalBytes = totalBytes;
                        this.statusChanged();
                    }
                    if (!this.roomPromised.has(transferId)) {
                        return; // Over already
                    }
                    this.roomPromised.set(transferId, Math.max(0, size - downloadedBytes)); // The rest is on the disk
                    if (downloadedBytes - lookedAt >= ROOM_LOOKED_AT_EVERY_BYTES) {
                        lookedAt = downloadedBytes;
                        this.diskFreeIfRead().then(
                            (free) => free !== null && free < LOCAL_RESERVE_BYTES && outOfRoom.abort(new NoRoomError()),
                            () => {},
                        );
                    }
                },
                beforeDownload: () => this.roomToDownload(transferId, size),
                signal: outOfRoom.signal,
                beforePlacing,
                noReplace: opts.noReplace,
            });
            this.forgetWaitingForRoom(relPath);
            if (result.status === 'skipped-changed') {
                return false;
            }

            if (result.status === 'downloaded' || result.status === 'skipped-identical') {
                const remoteMtimeMs = (
                    remoteNode.activeRevision?.claimedModificationTime ?? remoteNode.modificationTime
                ).getTime();
                this.recordSynced({
                    localRelPath: relPath,
                    nodeUid: remoteNode.uid,
                    parentNodeUid: remoteNode.parentUid ?? null,
                    type: 'file',
                    localSha1: result.sha1 ?? null,
                    // What the cloud claims, null when it claims none: never the SHA1 computed here in its place
                    remoteSha1: remoteNode.activeRevision?.claimedDigests?.sha1 ?? null,
                    localMtimeMs: result.mtimeMs,
                    remoteMtimeMs,
                    size: result.size,
                    syncStatus: 'synced',
                    lastError: null,
                    // A download written as it was placed has no ctime: not what was downloaded, so looked at again (#199)
                    contentReadAt:
                        result.status !== 'downloaded' ? readFrom : result.ctimeMs === undefined ? null : placedReadAt(result.ctimeMs, readFrom),
                }, since);

                if (result.status === 'downloaded') {
                    this.stateDb.logActivity({
                        action: 'download',
                        localRelPath: relPath,
                        details: `Downloaded from Proton Drive (${formatBytes(result.size)})`,
                        bytesTransferred: result.size,
                    });
                }
            }
            return true;
        } catch (error: unknown) {
            if (error instanceof SymlinkPathError) {
                this.noteSkippedSymlink(error.symlinkRelPath);
                return false;
            }
            if (error instanceof NoRoomError) {
                this.noteWaitingForRoom(relPath, remoteNode, size);
                throw error; // No failure of the file: its caller leaves it as it is (see itemFailed)
            }
            const msg = error instanceof Error ? error.message : String(error);
            this.stateDb.setItemStatus(relPath, 'error', msg);
            this.logFailureOnce(relPath, msg, `Download failed: ${msg}`);
            throw error;
        } finally {
            this.roomPromised.delete(transferId);
            this.activeTransfers.delete(transferId);
            this.stateEvents.touch(relPath);
            this.watcher.suppressPath(relPath, 2500);
        }
    }

    // Refuses a download of the sync's own (NoRoomError) that would leave less than LOCAL_RESERVE_BYTES free on the sync
    // folder's disk, with what the downloads under way are still to write counted: a big file added on another computer
    // never fills a small disk. Counted among those under way once let through: nothing runs between the reading and the
    // count, so two at once never both squeeze into the room of one. A disk that can't be read refuses nothing.
    private async roomToDownload(transferId: string, size: number): Promise<void> {
        if (!this.leavesReserve(size === 0 ? null : await this.diskFreeIfRead(), size)) {
            throw new NoRoomError();
        }
        this.roomPromised.set(transferId, size);
    }

    // Whether the disk, with `free` bytes free by a reading just made (null: unread), keeps the reserve once `size` more
    // and what the downloads under way are still to write are on it
    private leavesReserve(free: number | null, size: number): boolean {
        let underWay = 0;
        for (const bytes of this.roomPromised.values()) {
            underWay += bytes;
        }
        return free === null || free - (size + underWay) >= LOCAL_RESERVE_BYTES;
    }

    // The free bytes of the sync folder's disk now, or null (logged once until a reading works again) if they can't be read
    private async diskFreeIfRead(dir = this.localRoot()): Promise<number | null> {
        try {
            const free = this.options.diskFree
                ? await this.options.diskFree(dir)
                : await statfs(dir).then((fs) => Number(fs.bavail) * Number(fs.bsize));
            this.diskUnreadLogged = false;
            return free;
        } catch (error: unknown) {
            if (!this.diskUnreadLogged) {
                this.diskUnreadLogged = true;
                this.logger.warn(`Couldn't read the free space of this computer's disk: ${messageOf(error)}`);
            }
            return null;
        }
    }

    // A download refused or stopped for room (see roomToDownload): it waits, counted in the status; said in the log and
    // the activity once as a shortage begins
    private noteWaitingForRoom(relPath: string, remoteNode: NodeEntity, bytes: number): void {
        const before = this.waitingForRoom.get(relPath);
        if (this.waitingForRoom.size === 0) {
            this.stateDb.logActivity({
                action: 'sync',
                localRelPath: relPath,
                details: `Waiting for room on this computer's disk: Proton Drive keeps ${RESERVE_TEXT} free on it`,
            });
        }
        this.waitingForRoom.set(relPath, { bytes, uid: remoteNode.uid, parentUid: remoteNode.parentUid ?? '', pass: this.reconcilePasses });
        if (!before) {
            this.logger.info(`${relPath} waits for room to download: Proton Drive keeps ${RESERVE_TEXT} free on this computer's disk (${bytes} bytes asked)`);
            this.stateEvents.touch(relPath);
        }
    }

    private forgetWaitingForRoom(relPath: string): void {
        if (this.waitingForRoom.delete(relPath)) {
            this.stateEvents.touch(relPath);
        }
    }

    // Something was deleted here, so room may have come: the downloads waiting for it are looked at again shortly, once
    // (a delete of many files is one look). Those that fit now are synced on their own, as a change in Proton Drive is;
    // the rest wait on. Nothing looks on a timer: the next pass, a change of theirs in Proton Drive, or another delete
    // here tries again.
    private roomMayHaveCome(): void {
        if (this.waitingForRoom.size === 0 || this.roomLookScheduled !== null) {
            return;
        }
        this.roomLookScheduled = this.scheduleSettling(async () => {
            this.roomLookScheduled = null;
            const free = await this.diskFreeIfRead();
            if (free === null || this.stopped) {
                return;
            }
            let room = free - LOCAL_RESERVE_BYTES;
            for (const bytes of this.roomPromised.values()) {
                room -= bytes;
            }
            let fits = 0;
            for (const waiting of this.waitingForRoom.values()) {
                if (waiting.parentUid && waiting.bytes <= room) {
                    room -= waiting.bytes;
                    this.quickAfterPass.set(waiting.uid, waiting.parentUid);
                    fits += 1;
                }
            }
            if (fits > 0) {
                await this.syncQuickAfterPass(); // Left to the pass once it is over, if one is running
            }
        }, ROOM_LOOK_DELAY_MS);
    }

    private async uploadLocalToRemote(
        relPath: string,
        localFullPath: string,
        parentNode: NodeEntity,
        since: number,
        existingNodeUid?: string,
        collisionMode: 'new-revision' | 'skip' = 'new-revision',
        // Says whether a file that failed to upload is gone by the user's doing (by default, whether it is gone from
        // here): the caller reports that, not a failure
        leftByTheUser?: () => Promise<boolean>,
    ): Promise<UploadResult> {
        // Every look that would upload a file leaves one held as cut short alone (#300); this is for one held while that
        // look waited on Proton Drive, after it checked
        if (this.stateDb.getCutShort(relPath)) {
            throw new Error(`Not uploading ${relPath}: it wasn't fully written, and waits for you to choose what to do with it`);
        }
        const symlinkRel = this.symlinkIn(relPath);
        if (symlinkRel !== null) {
            this.noteSkippedSymlink(symlinkRel);
            throw new SymlinkPathError(this.localRoot(), relPath, symlinkRel);
        }
        const transferId = `ul:${relPath}`;
        // Before the upload reads the file: a write from then on (as it uploads, which can take minutes) is newer than
        // what the record says it holds, so the next look hashes the file (#109)
        const readFrom = Date.now();
        const st = await lstat(localFullPath);
        if (!st.isFile()) {
            throw new Error(`Not a regular file: ${relPath}`);
        }
        const timesChanged = this.changedAsUploaded.get(relPath) ?? 0;
        this.activeTransfers.set(transferId, {
            id: transferId,
            direction: 'upload',
            relPath,
            bytesTransferred: 0,
            totalBytes: st.size,
            startedAt: Date.now(),
        });
        this.stateEvents.touch(relPath);

        let copy: { path: string; st: Stats } | null = null;
        try {
            // Written to as it uploaded last time: this one reads a copy taken at one moment, so that version lands
            copy = timesChanged > 0 ? await this.copyToUploadFrom(relPath, localFullPath, st.size) : null;
            const result = await uploadLocalFileToDrive({
                sdk: this.sdk,
                logger: this.logger,
                parentNode,
                localPath: localFullPath,
                rootDir: this.localRoot(),
                remoteName: path.basename(relPath),
                existingNodeUid,
                collisionMode,
                readFrom: copy ?? undefined,
                onProgress: (uploadedBytes, totalBytes) => {
                    const current = this.activeTransfers.get(transferId);
                    if (current) {
                        current.bytesTransferred = uploadedBytes;
                        current.totalBytes = totalBytes;
                        this.statusChanged();
                    }
                },
            });

            if (result.nodeUid && (result.status === 'uploaded' || result.status === 'updated-revision')) {
                this.indexUploaded(result.nodeUid, parentNode.uid, result.remoteName, result);
            }
            if (result.nodeUid && result.status === 'updated-revision' && result.replaced) {
                // What Proton Drive had just before this revision: answering with it for a while is a late answer, whatever
                // the record said (a conflict kept as here replaces another device's version, say)
                this.recentOwnChanges.noteRecorded(result.nodeUid, result.replaced, { sha1: result.sha1, mtimeMs: Date.now(), size: result.size });
            }
            if (
                result.nodeUid &&
                result.status === 'skipped-identical' &&
                this.recentOwnChanges.isLateVersion(result.nodeUid, { sha1: result.sha1, mtimeMs: result.mtimeMs, size: result.size })
            ) {
                // Proton Drive said it already holds this content, but that is a version this computer replaced minutes
                // ago: a late answer. Not recorded as synced (an edit undone here would never upload); a later look decides
                return result;
            }
            // A name taken by another file (with 'skip') is left to the caller
            if (result.nodeUid && result.status !== 'skipped') {
                const item: Omit<SyncedItemRecord, 'updatedAt'> = {
                    localRelPath: relPath,
                    nodeUid: result.nodeUid,
                    parentNodeUid: parentNode.uid,
                    type: 'file',
                    localSha1: result.sha1,
                    remoteSha1: result.sha1,
                    localMtimeMs: result.mtimeMs,
                    remoteMtimeMs: Date.now(),
                    size: result.size,
                    syncStatus: 'synced',
                    lastError: null,
                    contentReadAt: readFrom,
                };
                if (!this.recordSynced(item, since) && result.status === 'uploaded') {
                    this.adoptStrayNode(relPath, item, since); // A new node, for a file renamed or deleted meanwhile
                }
            }

            if (result.status === 'uploaded' || result.status === 'updated-revision') {
                this.stateDb.logActivity({
                    action: 'upload',
                    localRelPath: relPath,
                    details: `${result.status === 'updated-revision' ? 'Updated revision' : 'Uploaded'} to Proton Drive (${formatBytes(result.size)})`,
                    bytesTransferred: result.size,
                });
            }
            // What it read is in Proton Drive now; written to since it was copied, it is still a file that keeps changing
            const now = copy ? await lstat(localFullPath).catch(() => null) : null;
            if (copy && now && seenAs(now) !== seenAs(copy.st)) {
                this.noteChangedAsUploaded(relPath, timesChanged + 1);
            } else {
                this.changedAsUploaded.delete(relPath);
            }
            return result;
        } catch (error: unknown) {
            if (saysGone(error) && (leftByTheUser ? await leftByTheUser() : knownNothingAt(localFullPath))) {
                throw error;
            }
            // Refused as not what was hashed, as the file was written to meanwhile: it uploads once settled, from a copy
            if (error instanceof IntegrityError && copy === null) {
                const now = await lstat(localFullPath).catch(() => null);
                if (now?.isFile() && seenAs(now) !== seenAs(st)) {
                    this.noteChangedAsUploaded(relPath, timesChanged + 1);
                    throw new ChangedWhileUploadingError(relPath, { cause: error });
                }
            }
            const msg = error instanceof Error ? error.message : String(error);
            this.stateDb.setItemStatus(relPath, 'error', msg);
            this.stateDb.logActivity({
                action: 'error',
                localRelPath: relPath,
                details: `Upload failed: ${msg}`,
            });
            throw error;
        } finally {
            if (copy) {
                await unlink(copy.path).catch(() => {});
            }
            this.roomPromised.delete(`copy:${relPath}`);
            this.activeTransfers.delete(transferId);
            this.stateEvents.touch(relPath);
        }
    }

    // A file was written to as it uploaded, now `times` uploads in a row (see changedAsUploaded): it waits to upload
    // again, and says so in the log, and once in the activity
    private noteChangedAsUploaded(relPath: string, times: number): void {
        this.changedAsUploaded.set(relPath, times);
        this.markPendingUpload(relPath);
        this.logger.info(
            times === 1
                ? `${relPath} changed while it was uploading: it uploads again once it has settled, from a copy`
                : `${relPath} changed while it was uploading, ${times} times in a row: it uploads less often until it stops`,
        );
        if (times === 2) {
            const details = 'It keeps changing while it uploads: it uploads less often until it stops changing';
            this.stateDb.logActivity({ action: 'sync', localRelPath: relPath, details });
        }
    }

    // Where the copies a file that keeps changing uploads from are made (see copyToUploadFrom): beside the state database,
    // one folder for each, emptied at every start. Null for a database with no file of its own
    private uploadCopiesDir(): string | null {
        const file = this.stateDb.connection.filename;
        return path.isAbsolute(file) ? `${file}.upload-copies` : null;
    }

    // A copy of a file that changed as it uploaded, taken at one moment, for its next upload to read (see
    // changedAsUploaded), with what the file was then; null where none can be made (the file is read itself then, as
    // before). A reflink where the disk can make one (btrfs: no time, no room until the file is written again), a plain
    // copy otherwise, for a file up to PLAIN_COPY_MAX_BYTES. Either way the reserve is kept on the copy's disk, with the
    // whole size counted, until the upload ends. Taken again if the file changed as it was copied.
    private async copyToUploadFrom(relPath: string, localFullPath: string, size: number): Promise<{ path: string; st: Stats } | null> {
        const dir = this.uploadCopiesDir();
        if (dir === null) {
            return null;
        }
        const copyPath = path.join(dir, randomUUID());
        try {
            await mkdir(dir, { recursive: true, mode: 0o700 });
            if (!this.leavesReserve(await this.diskFreeIfRead(dir), size)) {
                this.logger.info(`Not copying ${relPath} to upload it from the copy: not enough room on the disk`);
                return null;
            }
            this.roomPromised.set(`copy:${relPath}`, size);
            for (let attempt = 1; attempt <= COPY_TRIES; attempt++) {
                const before = await lstat(localFullPath);
                try {
                    await copyFile(localFullPath, copyPath, fsConstants.COPYFILE_FICLONE_FORCE);
                } catch {
                    if (size > PLAIN_COPY_MAX_BYTES) {
                        await unlink(copyPath).catch(() => {});
                        return null;
                    }
                    await copyFile(localFullPath, copyPath);
                }
                const after = await lstat(localFullPath);
                if (before.isFile() && seenAs(after) === seenAs(before) && after.ino === before.ino) {
                    return { path: copyPath, st: before };
                }
            }
            await unlink(copyPath).catch(() => {});
            this.logger.info(`Not uploading ${relPath} from a copy: it changed each time it was copied`);
            return null;
        } catch (error: unknown) {
            await unlink(copyPath).catch(() => {});
            this.logger.warn(`Couldn't copy ${relPath} to upload it from the copy: ${messageOf(error)}`);
            return null;
        }
    }

    // Uploads a local file with no record as a new file, never over a cloud file of that name (#21, #23): returns the
    // file whose name the upload was refused for, for the caller to judge as a pass would, or null once uploaded. One
    // trashed or gone by the time it is read holds that name no more: the upload is tried once again.
    private async uploadNewFile(
        relPath: string,
        localFullPath: string,
        parentNode: NodeEntity,
        since: number,
    ): Promise<NodeEntity | null> {
        const held = await this.trashHold(parentNode);
        if (held) {
            // Its folder is in the Proton Drive trash (trashed elsewhere, not yet removed here), or that couldn't be told:
            // put there, the file would be recorded as synced and the folder's removal here would take it for an
            // unchanged copy, leaving it only in the trash. Left here unrecorded: a file only on this computer, which
            // that removal keeps (#160)
            this.logger.warn(`Not uploading ${relPath}: ${held}`);
            this.clearPendingUpload(relPath);
            return null;
        }
        for (let attempt = 1; ; attempt++) {
            const result = await this.uploadLocalToRemote(relPath, localFullPath, parentNode, since, undefined, 'skip');
            if (result.status !== 'skipped' || !result.nodeUid) {
                return null;
            }
            const there = await this.liveNode(result.nodeUid);
            if (there) {
                return there;
            }
            if (attempt === 2) {
                this.logger.warn(`Not uploading ${relPath} yet: Proton Drive refuses its name for an item that is gone`);
                return null;
            }
        }
    }

    // A node as Proton Drive has it now; null when it is gone or in its trash. A network failure isn't an answer: it
    // throws.
    // Whether a node from a listing is still where the listing showed it: in that folder, by that name, and not in the
    // trash. A listing can be older than a move on the web. Null when Proton Drive can't be asked: the caller decides
    private async whereListedNow(listed: NodeEntity): Promise<boolean | null> {
        const now = await this.nodeWhereListed(listed);
        return now === null ? null : now !== false;
    }

    // The same, with the node as Proton Drive has it now when it is still there (false when it isn't)
    private async nodeWhereListed(listed: NodeEntity): Promise<NodeEntity | false | null> {
        const now = await this.liveNode(listed.uid).then(
            (node) => ({ node }),
            () => null,
        );
        if (now === null) {
            return null;
        }
        return now.node !== null && now.node.parentUid === listed.parentUid && getName(now.node) === getName(listed)
            ? now.node
            : false;
    }

    // Before an item deleted here is trashed from what a listing showed: only while it is still there. Moved on the web
    // since, the delete here was of where it no longer is, and the next pass finds it where it is; when Proton Drive
    // can't say, nothing is trashed this time. Answers the node as Proton Drive has it now, for trashForDeletedLocal,
    // when it is still there; null when not
    private async stillWhereListed(relPath: string, listed: NodeEntity): Promise<NodeEntity | null> {
        const where = await this.nodeWhereListed(listed);
        if (!where) {
            this.logger.info(
                `Not trashing ${relPath} yet: ${where === false ? 'it moved in Proton Drive since it was listed' : 'Proton Drive could not say where it is'}`,
            );
        }
        return where || null;
    }

    // The same for a node just asked for, against its record: moved or renamed on the web before its event came in, the
    // delete here was of where it no longer is, and the event or the next pass brings it where it is. A record that
    // doesn't know its folder is taken at its word, as before
    private stillWhereRecorded(relPath: string, now: NodeEntity, record: SyncedItemRecord): boolean {
        const there =
            (record.parentNodeUid === null || now.parentUid === record.parentNodeUid) && getName(now) === path.posix.basename(relPath);
        if (!there) {
            this.logger.info(`Not trashing ${relPath} yet: it moved in Proton Drive since it was synced`);
        }
        return there;
    }

    private async liveNode(uid: string): Promise<NodeEntity | null> {
        try {
            const node = await this.sdk.getNode(uid);
            return node.trashTime ? null : node;
        } catch (error: unknown) {
            if (error instanceof ValidationError) {
                return null;
            }
            throw error;
        }
    }

    // The record at a path, if it stands for that node
    private recordOf(relPath: string, nodeUid: string): SyncedItemRecord | undefined {
        const record = this.stateDb.getItemByPath(relPath);
        return record?.nodeUid === nodeUid ? record : undefined;
    }

    // #50: what the user confirmed as deleted (confirmFilesMissingDeleted) that this pass couldn't reach through the tree.
    // A record whose folders above have none sits under a folder the
    // pass doesn't go into (online-only here), so it was never looked at, and the hold came back for ever. Each such
    // item, still recorded and still missing, goes as the pass would have taken it (see trashForDeletedLocal), by its
    // recorded node; one gone from Proton Drive already just loses its records. Nothing outside what was confirmed. An
    // item goes only from where its record says it is, its whole path in Proton Drive now (see livePathOf): one moved
    // or renamed in the cloud meanwhile, or under a folder that was, isn't where the user deleted it, so it stays in
    // Proton Drive where it went, and only its records go, as when the pass finds an item moved away (so nothing holds on
    // it again). An item back here meanwhile keeps its records: the next pass syncs it as it finds it.
    private async trashConfirmedOutOfReach(confirmation: { root: string; names: Set<string> }): Promise<void> {
        if (confirmation.root !== this.localRoot()) {
            return;
        }
        const ignorePatterns = this.stateDb.getSettings().ignorePatterns;
        const rootUid = (await this.getRootFolder()).uid;
        const folders = new Map<string, NodeEntity | null>(); // the folders above them, each looked up once
        const left: SyncedItemRecord[] = [];
        for (const name of confirmation.names) {
            for (const record of this.stateDb.getItemsUnder(name)) {
                const rel = record.localRelPath; // parents come before what is in them
                if (
                    left.some((item) => isWithin(rel, item.localRelPath)) || // goes with its folder
                    matchesIgnorePatterns(rel, ignorePatterns) ||
                    this.policy.hiddenBy(rel)?.hide === 'hidden' ||
                    !(await this.knownGone(rel))
                ) {
                    continue;
                }
                left.push(record);
            }
        }
        for (const record of left) {
            const rel = record.localRelPath;
            if (this.stateDb.getItemByPath(rel)?.nodeUid !== record.nodeUid) {
                continue; // Changed meanwhile
            }
            const node = await this.liveNode(record.nodeUid);
            const livePath = node === null ? null : await this.livePathOf(node, rootUid, folders);
            if (!(await this.knownGone(rel))) {
                continue; // Back meanwhile (or can't be looked at): it keeps its records, and the next pass syncs it
            }
            if (node === null) {
                this.stateDb.removeItemByPath(rel); // Gone from Proton Drive already, or in its trash
            } else if (livePath !== rel) {
                this.stateDb.removeItemByPath(rel);
                this.logger.warn(`Not trashing ${rel}: it moved in Proton Drive meanwhile, so it stays there`);
                this.stateDb.logActivity({
                    action: 'sync',
                    localRelPath: rel,
                    details: 'Not moved to the Proton Drive trash: it moved in Proton Drive meanwhile, so it stays there',
                });
            } else {
                await this.trashForDeletedLocal(rel, node);
            }
        }
    }

    // A node's path in My files now, from the root down, looking up each folder above it in Proton Drive (`folders`
    // keeps what was looked up, for the next item). Null when a folder above it is gone or in the trash, or the chain
    // doesn't reach the root. A name that can't be read stands as the node's uid, so it matches no path here. Null too
    // when it or a folder above it has a name that can't be one on this computer (#536): it is at no path here.
    private async livePathOf(node: NodeEntity, rootUid: string, folders: Map<string, NodeEntity | null>): Promise<string | null> {
        const names = [syncableName(node)];
        let parentUid = node.parentUid;
        for (let depth = 0; depth < 512 && parentUid; depth++) {
            if (parentUid === rootUid) {
                return names.some((name) => name === null) ? null : names.reverse().join('/');
            }
            let parent = folders.get(parentUid);
            if (parent === undefined) {
                parent = await this.liveNode(parentUid);
                folders.set(parentUid, parent);
            }
            if (parent === null) {
                return null;
            }
            names.push(syncableName(parent));
            parentUid = parent.parentUid;
        }
        return null;
    }

    private noteTrashedHere(uid: string): void {
        this.onCloudChanged();
        this.recentOwnChanges.noteTrashed(uid);
    }

    // A trash Proton Drive refused for a node that is in its trash already, or gone: done, not a failure (#179)
    private async alreadyTrashed(uid: string, error: unknown): Promise<boolean> {
        return error instanceof ValidationError && (await this.liveNode(uid).catch(() => undefined)) === null;
    }

    private async trashRemoteNodeForDeletedLocal(relPath: string, remoteNode: NodeEntity): Promise<void> {
        if (this.deletesUncertain(relPath)) {
            return;
        }
        try {
            for await (const res of this.sdk.trashNodes([remoteNode])) {
                if (!res.ok && !(await this.alreadyTrashed(remoteNode.uid, res.error))) {
                    throw res.error;
                }
            }
            this.noteTrashedHere(remoteNode.uid);
            this.stateDb.removeItemByPath(relPath);
            this.stateDb.logActivity({
                action: 'trash-remote',
                localRelPath: relPath,
                details: 'Moved remote item to Proton Drive Trash after local deletion',
            });
            this.index.removeSubtree(remoteNode.uid);
        } catch (error: unknown) {
            this.logger.warn(`Failed to trash remote node for ${relPath}: ${error}`);
        }
    }

    // Why nothing is to be put in a folder, or null when it may (the root always may): it is in the Proton Drive trash
    // (itself or by a folder above it), or whether it is couldn't be told (offline, say), which holds it all the same
    // until a later look (#166)
    private async trashHold(folder: NodeEntity): Promise<string | null> {
        const unchecked = "its folder couldn't be checked in Proton Drive just now; it is tried again later";
        const trashed = 'its folder is in the Proton Drive trash';
        const root = await this.getRootFolder().catch(() => null);
        if (!root) return unchecked;
        if (folder.uid === root.uid) return null;
        if (folder.trashTime) return trashed;
        const seen = new Set<string>();
        for (let uid = folder.parentUid; uid && uid !== root.uid; ) {
            if (seen.has(uid)) return unchecked;
            seen.add(uid);
            const above = await this.sdk.getNode(uid).catch(() => null);
            if (!above) return unchecked;
            if (above.trashTime) return trashed;
            uid = above.parentUid;
        }
        return null;
    }

    // Whether a conflict at the path is being resolved right now, by hand or by the conflict setting
    private isResolving(relPath: string): boolean {
        return this.manualResolvingPaths.has(relPath) || this.strategyResolvingPaths.has(relPath);
    }

    // The same, at the path or anywhere under it
    private isResolvingWithin(relPath: string): boolean {
        return [...this.manualResolvingPaths, ...this.strategyResolvingPaths].some((r) => isWithin(r, relPath));
    }

    // The user deleted a synced item locally, so its cloud copy goes to the Proton Drive trash. A folder can also hold
    // things that never were on this computer: online-only, ignored or hidden items, Proton Docs and Sheets, or a node
    // that replaced the one synced here. Those stay in the cloud: only the items that had local copies are trashed, and
    // the folder is left online-only.
    // Whether a file's revision in Proton Drive (sha1) is another than the one this computer last synced (recorded): a
    // change made elsewhere. One this computer uploaded itself and has since replaced is not (Proton Drive answering late,
    // see recentOwnChanges), nor one either checksum of which isn't known
    private changedElsewhere(uid: string, recorded: string | null, sha1: string | null): boolean {
        return (
            recorded !== null &&
            sha1 !== null &&
            sha1 !== recorded &&
            !this.recentOwnChanges.isLateOwnUpload(uid, { sha1, mtimeMs: 0, size: 0 }) // Told by its SHA1 alone, known here
        );
    }

    // A file deleted here that was changed elsewhere since this computer last synced it is not trashed: the change wins
    // over the delete (when unsure, keep both). Its record goes, and it is synced as a new file in Proton Drive, which
    // downloads it again (between two folders of a pass's walk, or once it is over, see quickAfterPass). Whether it was
    // kept so, or looked at again and found no longer to be trashed (its record gone or changed, or the file back).
    // `now` is the node as Proton Drive has it now, just asked for (see trashForDeletedLocal), not as a listing had it.
    private async keptForChangeElsewhere(relPath: string, now: NodeEntity): Promise<boolean> {
        const record = this.stateDb.getItemByPath(relPath);
        if (record?.nodeUid !== now.uid || !(await this.knownGone(relPath))) {
            return true; // Changed meanwhile, or not known to be gone: the next look decides
        }
        if (now.trashTime || !this.changedElsewhere(now.uid, record.remoteSha1, now.activeRevision?.claimedDigests?.sha1 ?? null)) {
            return false;
        }
        this.stateDb.removeItemByPath(relPath);
        this.logger.info(`Not trashing ${relPath}, deleted here: it was changed elsewhere since, so it comes back`);
        this.stateDb.logActivity({
            action: 'sync',
            localRelPath: relPath,
            details: 'Deleted on this computer, but changed elsewhere since: not moved to the Proton Drive trash, and downloaded again',
        });
        if (now.parentUid) {
            this.quickAfterPass.set(now.uid, now.parentUid);
            void this.syncQuickAfterPass();
        }
        return true;
    }

    // `remoteNode` is the item as Proton Drive has it now, just asked for by the caller (stillWhereListed, or a getNode
    // of its record's node): for a file, that one answer is also what tells whether it was changed elsewhere since, so a
    // delete here costs one request for the node, not two
    private async trashForDeletedLocal(relPath: string, remoteNode: NodeEntity): Promise<void> {
        const symlinkRel = this.symlinkIn(relPath);
        if (symlinkRel !== null) {
            // Nothing at or under a link is synced, so nothing there is ever taken for deleted: its records go (#578)
            this.noteSkippedSymlink(symlinkRel);
            return;
        }
        if (this.isResolvingWithin(relPath)) {
            // A conflict of it, or of something in it, is being resolved (by hand or by the setting, #140, #143): that
            // decides, and the next look after it sees the delete
            this.logger.info(`Not acting on ${relPath} gone here yet: its conflict is being resolved`);
            return;
        }
        // A rename or move made here pending in it makes the remote index show it as it will be, not as
        // the cloud has it: nothing is trashed from that picture; the next look, once those have run, decides
        const { uids, paths } = this.journal.guard();
        if (uids.has(remoteNode.uid) || paths.some((p) => isWithin(p, relPath))) {
            this.logger.warn(`Not trashing ${relPath} yet: renames or moves made here in it are on their way`);
            return;
        }
        if (remoteNode.type !== NodeType.Folder) {
            // Only the node the record points at may be trashed: the listing is by name, so what it shows can be a
            // replacement (a Proton Doc, or a new upload) that never was on this computer
            const recordedUid = this.stateDb.getItemByPath(relPath)?.nodeUid;
            const recorded =
                recordedUid && recordedUid !== remoteNode.uid
                    ? await this.sdk.getNode(recordedUid).catch(() => null)
                    : null;
            // Checked last, as callers may have waited on the network since: the record is still there and the file
            // still missing
            const record = this.stateDb.getItemByPath(relPath);
            if (!record || !(await this.knownGone(relPath)) || this.deletesUncertain(relPath)) {
                return;
            }
            if (this.inQueuedConflict(relPath, record)) {
                // This computer's side of a conflict waiting for the user is what went (#63): the cloud has another
                // device's revision, never seen here, which stays (#29)
                this.stateDb.removeItemByPath(relPath);
                this.endConflictsAsKeepRemote([relPath]);
                this.stateDb.logActivity({
                    action: 'delete-local',
                    localRelPath: relPath,
                    details: "Deleted on this computer while in conflict; the other device's version stays in Proton Drive",
                });
                return;
            }
            const target =
                record.nodeUid === remoteNode.uid
                    ? remoteNode
                    : recorded && !recorded.trashTime && recorded.uid === record.nodeUid
                      ? recorded
                      : null;
            if (target) {
                if (!(await this.keptForChangeElsewhere(relPath, target))) {
                    await this.trashRemoteNodeForDeletedLocal(relPath, target);
                }
            } else if (record.nodeUid === recordedUid) {
                // The recorded node is gone or already trashed: the replacement shows up as a new item next pass
                this.stateDb.removeItemByPath(relPath);
            }
            return;
        }
        // Decide from what the cloud holds right now; without the whole picture, trash nothing this time
        const holdsDocs = new Set<string>(); // folders holding Proton Docs or Sheets, which the index leaves out
        if (!(await this.indexRemoteSubtree(remoteNode, relPath, { unsupportedIn: holdsDocs }))) {
            this.logger.warn(`Not trashing ${relPath} yet: could not list everything in it`);
            return;
        }
        const entries = this.index.listSubtree(relPath);
        const recordsUnder = this.stateDb.getItemsUnder(relPath);
        // Files in a conflict waiting for the user are kept, as never on this computer: the cloud has another device's
        // revision of them (#63)
        const conflictPaths = new Set(this.stateDb.listConflicts().map((conflict) => conflict.localRelPath));
        const inConflict = recordsUnder
            .filter((item) => this.inQueuedConflict(item.localRelPath, item, conflictPaths))
            .map((item) => item.localRelPath);
        const syncedUid = new Map(
            recordsUnder.filter((item) => !inConflict.includes(item.localRelPath)).map((item) => [item.localRelPath, item.nodeUid]),
        );
        const recordedSha1 = new Map(recordsUnder.map((item) => [item.localRelPath, item.remoteSha1]));
        const hidden = this.policy.hiddenWithin(relPath);
        // Everything that never was on this computer, with every folder above it up to the deleted one
        const holdsCloudOnly = new Set<string>();
        const markWithAncestors = (from: string) => {
            let p = from;
            while (!holdsCloudOnly.has(p)) {
                holdsCloudOnly.add(p);
                const slash = p.lastIndexOf('/');
                if (p === relPath || slash === -1) {
                    break;
                }
                p = p.slice(0, slash);
            }
        };
        for (const entry of entries) {
            if (
                syncedUid.get(entry.relPath) !== entry.uid ||
                hidden.some((h) => isWithin(entry.relPath, h)) ||
                // Changed elsewhere since this computer last synced it: that version never was here either
                (entry.type === 'file' && this.changedElsewhere(entry.uid, recordedSha1.get(entry.relPath) ?? null, entry.sha1))
            ) {
                markWithAncestors(entry.relPath);
            }
        }
        for (const folder of holdsDocs) {
            markWithAncestors(folder);
        }
        if (!holdsCloudOnly.has(relPath)) {
            // Look again, as listing took a while: only while the record is still there and the folder still missing
            if (this.stateDb.getItemByPath(relPath)?.nodeUid === remoteNode.uid && (await this.knownGone(relPath))) {
                await this.trashRemoteNodeForDeletedLocal(relPath, remoteNode);
            }
            return;
        }

        // The topmost items that had local copies, along with everything in them (parents come before children)
        const trashRoots: RemoteIndexEntry[] = [];
        const rootPaths = new Set<string>();
        const underARoot = (p: string) => {
            for (let slash = p.lastIndexOf('/'); slash > 0; slash = p.lastIndexOf('/', slash - 1)) {
                if (rootPaths.has(p.slice(0, slash))) {
                    return true;
                }
            }
            return false;
        };
        for (const entry of entries) {
            if (!holdsCloudOnly.has(entry.relPath) && !underARoot(entry.relPath)) {
                trashRoots.push(entry);
                rootPaths.add(entry.relPath);
            }
        }
        const resolved: Array<{ relPath: string; node: NodeEntity }> = [];
        for (const entry of trashRoots) {
            const node = await this.sdk.getNode(entry.uid).catch(() => null);
            if (node) {
                resolved.push({ relPath: entry.relPath, node });
            }
        }
        // As for any trash, and checked last: only while the record is still there and the local item still missing
        const toTrash: Array<{ relPath: string; node: NodeEntity }> = [];
        for (const item of resolved) {
            if (
                this.stateDb.getItemByPath(item.relPath)?.nodeUid === item.node.uid &&
                (await this.knownGone(item.relPath))
            ) {
                toTrash.push(item);
            }
        }
        if (toTrash.length > 0) {
            await this.trashRemoteNodesForDeletedLocal(toTrash);
        }
        if (!(await this.knownGone(relPath)) || this.deletesUncertain(relPath)) {
            return; // Back meanwhile, or not known to be gone after all: the next pass syncs what is there
        }
        // Online-only from now on: no records, so nothing below reads as deleted later, and not pinned, so it isn't
        // downloaded again
        this.stateDb.removeItemByPath(relPath);
        this.endConflictsAsKeepRemote(inConflict);
        if (this.policy.isPinned(relPath) || this.policy.hasPinnedBelow(relPath)) {
            this.policy.setPin(remoteNode.uid, 'unpinned', true);
        }
        this.stateDb.logActivity({
            action: 'sync',
            localRelPath: relPath,
            details:
                'Deleted on this computer, so only what was downloaded went to Proton Drive Trash; the folder stays in Proton Drive, online only, with the items that were never on this computer or were changed elsewhere since',
        });
    }

    // Several locally deleted items in one trash call; each one that went loses its records and its index entries.
    private async trashRemoteNodesForDeletedLocal(items: Array<{ relPath: string; node: NodeEntity }>): Promise<void> {
        if (this.deletesUncertain(items.map((item) => item.relPath).join(', '))) {
            return;
        }
        const byUid = new Map(items.map((item) => [item.node.uid, item]));
        try {
            for await (const res of this.sdk.trashNodes(items.map((item) => item.node))) {
                const item = byUid.get(res.uid);
                if (!item) {
                    continue;
                }
                if (!res.ok && !(await this.alreadyTrashed(res.uid, res.error))) {
                    this.logger.warn(`Failed to trash remote node for ${item.relPath}: ${res.error}`);
                    continue;
                }
                this.noteTrashedHere(res.uid);
                this.stateDb.removeItemByPath(item.relPath);
                this.stateDb.logActivity({
                    action: 'trash-remote',
                    localRelPath: item.relPath,
                    details: 'Moved remote item to Proton Drive Trash after local deletion',
                });
                this.index.removeSubtree(res.uid);
            }
        } catch (error: unknown) {
            this.logger.warn(`Failed to trash remote nodes for ${items.map((item) => item.relPath).join(', ')}: ${error}`);
        }
    }

    // Writes a sync record for work that began when `since` removals of local copies had finished (see observingLocal).
    // Work that looked at a file before Free up space, Hide or a cloud delete removed it, or before a cloud rename moved
    // its folder away (an upload, a download, a hash), can finish after that, and a record left without its file reads
    // as the user deleting it, which trashes the cloud copy. So the record is not written for a path:
    // - that a running removal has taken away (dropped its record, or moved away the subtree it is in): its file is
    //   about to go, or has gone;
    // - that a removal finished since the work began took away, if it is still gone.
    // Anything else is written as usual, a missing file included: that is the user deleting or renaming it while it
    // synced, which the next look at it takes to the cloud. Checked and written with nothing able to run in between.
    // Says whether it wrote the record.
    private recordSynced(item: Omit<SyncedItemRecord, 'updatedAt'>, since: number): boolean {
        const relPath = item.localRelPath;
        for (const takenAway of this.runningRemovals) {
            if (isTakenAway(takenAway, relPath)) {
                return false;
            }
        }
        if (
            this.removalBatches.some((batch) => batch.n > since && isTakenAway(batch.takenAway, relPath)) &&
            !this.localItemExists(relPath)
        ) {
            return false;
        }
        if (item.type === 'file') {
            // The version its record (else the drive's edit baseline) held is replaced: Proton Drive answering with it for
            // a while is a late answer (see recentOwnChanges)
            const atPath = this.stateDb.getItemByPath(relPath);
            const before = atPath?.nodeUid === item.nodeUid ? atPath : this.stateDb.getItemByNodeUid(item.nodeUid);
            const edit = before ? null : this.stateDb.getEditBaseline(relPath);
            const was: CloudVersion | null =
                before?.type === 'file'
                    ? { sha1: before.remoteSha1, mtimeMs: before.remoteMtimeMs, size: before.size }
                    : edit?.nodeUid === item.nodeUid
                      ? edit
                      : null;
            if (was) {
                this.recentOwnChanges.noteRecorded(item.nodeUid, was, { sha1: item.remoteSha1, mtimeMs: item.remoteMtimeMs, size: item.size });
            }
        }
        this.stateDb.upsertItem({ ...item, localIdentity: item.localIdentity ?? this.localIdentityAt(relPath, item.type) });
        if (item.type === 'folder' && !isProvisional(item.nodeUid)) {
            this.stateDb.setParentOfChildren(relPath, item.nodeUid);
        }
        // Synced: whatever conflict it was in is over, and a keep-both of it left unfinished with it (see keepBoth)
        this.keepBothCopies.delete(relPath);
        this.clearPendingUpload(relPath);
        this.forgetFailure(relPath);
        return true;
    }

    // Whether a rename or move made here since `since` took the item at this path away, or put another there
    // (renamed onto it, or into a folder above it)
    private driveTouched(relPath: string, since: number): boolean {
        const changes = [
            ...this.removalBatches.filter((batch) => batch.n > since).map((batch) => batch.takenAway),
            ...this.runningRemovals,
        ];
        return changes.some(
            ({ drive }) => drive !== undefined && (isWithin(relPath, drive.from) || (drive.to !== null && isWithin(relPath, drive.to))),
        );
    }

    // Where a rename or move made here took an item that work begun when `since` removals had finished was
    // about: its path now (following renames in order), null when deleted (or replaced by the user), undefined when no
    // rename or move made here took it (Free up space, Hide or a cloud delete may have).
    private driveDestination(relPath: string, since: number): string | null | undefined {
        const changes = [
            ...this.removalBatches.filter((batch) => batch.n > since).map((batch) => batch.takenAway),
            ...this.runningRemovals,
        ];
        let current = relPath;
        let moved = false;
        for (const { drive } of changes) {
            if (!drive || !isWithin(current, drive.from)) {
                continue;
            }
            if (drive.to === null) {
                return null;
            }
            current = drive.to + current.slice(drive.from.length);
            moved = true;
        }
        return moved ? current : undefined;
    }

    // A node that work begun before a rename or move made here just made in Proton Drive, for an item that
    // is no longer at its path (its record was refused): left alone, it would come back as a stray copy. It follows the
    // item, recorded at its new path with a journalled rename or move; or goes to the trash with it when the item was
    // deleted or replaced by the user (or, for a file, when its new place already holds another copy). A node taken
    // away by anything else (Free up space, Hide, a cloud delete) is left as before.
    private adoptStrayNode(relPath: string, item: Omit<SyncedItemRecord, 'updatedAt'>, since: number): void {
        const now = this.driveDestination(relPath, since);
        if (now === undefined || (now !== null && matchesIgnorePatterns(now, this.stateDb.getSettings().ignorePatterns))) {
            return;
        }
        const follows = now !== null && !this.stateDb.getItemByPath(now) && this.localItemExists(now);
        if (!follows && now !== null && item.type === 'folder') {
            this.logger.warn(`A folder made in Proton Drive for ${relPath} was left there: ${now} already has its own`);
            return;
        }
        try {
            this.stateDb.connection.transaction(() => {
                if (follows) {
                    // Its record's cloud parent is where the move puts it, as renameItemPath does (#103)
                    this.stateDb.upsertItem({ ...item, localRelPath: now, parentNodeUid: this.cloudParentOf(now) ?? item.parentNodeUid });
                    this.journal.enqueue({
                        kind: parentOf(relPath) === parentOf(now) ? 'rename' : 'move',
                        nodeUid: item.nodeUid,
                        toPath: now,
                        fromPath: relPath,
                    });
                } else {
                    this.journal.enqueue({ kind: 'trash', nodeUid: item.nodeUid, path: relPath });
                }
                this.applyPendingOpsToIndex();
            })();
        } catch (error: unknown) {
            this.logger.warn(`Could not follow up ${relPath} in Proton Drive after it was renamed or deleted: ${error}`);
            return;
        }
        this.clearPendingUpload(follows ? now : relPath);
        void this.replayRemoteOps();
    }

    // A folder of this computer that Proton Drive now has (made for it, or found there under its name): recorded, so it
    // is known as synced (a rename of it then renames it there too), and put in the remote index. One made now for a
    // folder that a rename or move made here took away meanwhile is followed up (see adoptStrayNode).
    private recordFolderMadeFor(relPath: string, folder: NodeEntity, created: boolean, since: number): void {
        this.indexCreatedFolder(folder, relPath);
        if (this.stateDb.getItemByPath(relPath)) {
            return;
        }
        const local = lstatSync(this.localPath(relPath), { throwIfNoEntry: false });
        const item: Omit<SyncedItemRecord, 'updatedAt'> = {
            localRelPath: relPath,
            nodeUid: folder.uid,
            parentNodeUid: folder.parentUid ?? null,
            type: 'folder',
            localSha1: null,
            remoteSha1: null,
            localMtimeMs: local?.mtimeMs ?? 0,
            remoteMtimeMs: folder.modificationTime.getTime(),
            size: 0,
            syncStatus: 'synced',
            lastError: null,
        };
        if ((!local?.isDirectory() || !this.recordSynced(item, since)) && created) {
            this.adoptStrayNode(relPath, item, since);
        }
    }

    // Any failure to look (ENOTDIR, EACCES, …) counts as gone: this only ever decides against writing a record. A path
    // that could lead outside the local root throws (#536).
    private localItemExists(relPath: string): boolean {
        const fullPath = this.localPath(relPath);
        try {
            return lstatSync(fullPath, { throwIfNoEntry: false }) !== undefined;
        } catch {
            return false;
        }
    }

    // Runs work that looks at local files and may record them, giving it the count of finished removals to pass to
    // recordSynced.
    private async observingLocal<T>(work: (since: number) => Promise<T>): Promise<T> {
        const since = this.localRemovals;
        this.workSince.set(since, (this.workSince.get(since) ?? 0) + 1);
        try {
            return await work(since);
        } finally {
            const left = (this.workSince.get(since) ?? 1) - 1;
            if (left > 0) {
                this.workSince.set(since, left);
            } else {
                this.workSince.delete(since);
            }
            this.pruneRemovalBatches();
        }
    }

    // A batch matters only to work that began before it ended
    private pruneRemovalBatches(): void {
        const oldest = this.workSince.size > 0 ? Math.min(...this.workSince.keys()) : Number.POSITIVE_INFINITY;
        if (this.removalBatches.length > 0) {
            this.removalBatches = this.removalBatches.filter((batch) => batch.n > oldest);
        }
    }

    // Runs a removal of local copies. Its `drop` drops a record just before the file goes, noting the path for
    // recordSynced and keeping the record so that one whose file stayed after all can be put back with `putBack`.
    // `dropSubtree` notes a whole subtree whose local copy moved away, dropping any record left in it (none put back).
    private async whileRemoving<T>(
        removal: (records: {
            drop(relPath: string): void;
            dropSubtree(relPath: string): void;
            noteSubtree(relPath: string): void;
            putBack(stayed: string[]): Promise<void>;
        }) => Promise<T>,
        drive?: DriveChange,
    ): Promise<T> {
        const takenAway: TakenAway = { paths: new Set(), subtrees: new Set(), drive };
        this.runningRemovals.add(takenAway);
        try {
            return await removal(this.recordDropper(takenAway));
        } finally {
            this.runningRemovals.delete(takenAway);
            this.localRemovals += 1;
            if (takenAway.paths.size > 0 || takenAway.subtrees.size > 0) {
                this.removalBatches.push({ n: this.localRemovals, takenAway });
            }
            this.pruneRemovalBatches();
        }
    }

    private existsLocally(relPath: string): Promise<boolean> {
        return lstat(this.localPath(relPath)).then(
            () => true,
            () => false,
        );
    }

    // Whether an item is known to be gone from here: what can't be looked at (no permission, an I/O error of a disk or
    // a network share dropping out) is not (#714)
    private knownGone(relPath: string): Promise<boolean> {
        return lstat(this.localPath(relPath)).then(() => false, saysGone);
    }

    // Whether an item missing here can't be told from the folder it was in having gone, or another one being in its
    // place, since the pass or the change began (a disk unmounted, the folder moved away): the files-missing hold is
    // looked at afresh (see filesGone). Asked last, right before anything goes to the Proton Drive trash for having been
    // deleted here, and before what a delete drops (#714).
    private deletesUncertain(what: string): boolean {
        if (!this.filesGone(true)) {
            return false;
        }
        this.logger.warn(`Not trashing ${what}: the folder it was in is missing, or another folder is in its place`);
        return true;
    }

    private async handleLocalFileChange(relPath: string): Promise<void> {
        const reported = ++this.localReports;
        this.reportedAt.set(relPath, reported);
        if (this.waitingForRoom.size > 0) {
            void this.knownGone(relPath).then(
                (gone) => gone && this.roomMayHaveCome(),
                () => {},
            );
        }
        try {
            await this.handleLocalFileChangeReported(relPath);
        } catch (error: unknown) {
            // One that waits for room is noted as waiting (see roomToDownload); one written to as it uploaded uploads
            // once it has settled again (see changedAsUploaded)
            if (!(error instanceof NoRoomError) && !(error instanceof ChangedWhileUploadingError)) {
                throw error;
            }
        } finally {
            if (this.reportedAt.get(relPath) === reported) {
                this.reportedAt.delete(relPath);
            }
        }
    }

    private async handleLocalFileChangeReported(relPath: string): Promise<void> {
        this.noteLocalChangePending(relPath);
        this.stateEvents.touch(relPath); // a new file shows as waiting to upload; a removed one goes
        this.failingItems.delete(relPath); // Changed here: the next pass looks at it again at once
        // A report for a path whose look hasn't started yet joins it: it will see the file as it is when it runs
        const waiting = this.localWaiting.get(relPath);
        if (waiting) {
            return waiting;
        }
        const look = (async () => {
            // One already running for the path is waited for before a turn is taken, not while holding one: a file busy
            // uploading would otherwise hold every turn and keep all other changes waiting (#90)
            await this.localQueue.get(relPath)?.catch(() => {});
            // A few at a time: a large folder copied in reports thousands of files within milliseconds, and each hashes
            // and uploads (#90). The stop, hold and sign-in checks come once its turn has come: they may have changed
            await this.localChangeSlots.run(async () => {
                if (this.localWaiting.get(relPath) === look) {
                    this.localWaiting.delete(relPath); // Started: a report from now on is for a later look
                }
                if (this.stopped || this.holding() || !this.auth.isLoggedIn() || !(await this.verifyAccount())) {
                    return; // Not unless the account is checked to be the records' (#35): the pass after catches up
                }
                if (this.filesGone()) {
                    return; // Not a change to sync: the files are missing from the folder (see filesGone); the pass after catches up
                }
                await this.tracked(() => this.handleLocalFileChangeNow(relPath));
            });
        })();
        this.localWaiting.set(relPath, look);
        try {
            await look;
        } finally {
            if (this.localWaiting.get(relPath) === look) {
                this.localWaiting.delete(relPath);
            }
        }
    }

    private async handleLocalFileChangeNow(relPath: string): Promise<void> {
        const settings = this.stateDb.getSettings();
        if (settings.paused) {
            return;
        }
        if (
            matchesIgnorePatterns(relPath, settings.ignorePatterns) ||
            this.policy.hiddenBy(relPath)?.hide === 'hidden'
        ) {
            this.clearPendingUpload(relPath);
            return;
        }

        await this.availabilityRun;
        // Looked at again: a hide may have finished meanwhile. One still waiting syncs local changes as usual.
        if (this.policy.hiddenBy(relPath)?.hide === 'hidden') {
            this.clearPendingUpload(relPath);
            return;
        }
        // A rename or move made here that Proton Drive hasn't got yet is about it: left to the sync after
        // that, as an upload now could land on the old item, which still has this name there
        if (this.awaitsRemoteOp(relPath)) {
            return;
        }
        // Every look already running for the path first, one after another: looks that found the same one running would
        // otherwise all go on together once it ends (#108). Nothing awaits between the last check and taking the place
        let waited = false;
        for (let running = this.localQueue.get(relPath); running; running = this.localQueue.get(relPath)) {
            waited = true;
            await running.catch(() => {});
        }
        // Waited out earlier looks, possibly many: what was checked above may have changed meanwhile
        if (
            waited &&
            (this.stopped || this.holding() || this.policy.hiddenBy(relPath)?.hide === 'hidden' || this.awaitsRemoteOp(relPath))
        ) {
            if (this.policy.hiddenBy(relPath)?.hide === 'hidden') {
                this.clearPendingUpload(relPath);
            }
            return;
        }

        const task = this.observingLocal(async (since) => {
            const fullPath = this.localPath(relPath);
            const symlinkRel = this.symlinkIn(relPath);
            if (symlinkRel !== null) {
                this.forgetSettling(relPath);
                this.clearPendingUpload(relPath);
                this.noteSkippedSymlink(symlinkRel);
                return;
            }
            // One that can't be looked at isn't gone: the error is logged, and the next pass looks again (#714)
            const st = await lstat(fullPath).catch((error: unknown) => {
                if (saysGone(error)) return null;
                throw error;
            });
            const dbRecord = this.stateDb.getItemByPath(relPath);
            if (st && !dbRecord && (await this.followLocalMoveTo(relPath, st))) {
                return; // A recorded item moved here: its node moved with it, nothing to upload
            }

            if (!st?.isFile()) {
                this.forgetSettling(relPath);
            } else if (this.stateDb.getCutShort(relPath)) {
                // Held as cut short (#300): held until the user decides, with no wait to settle, as it
                // isn't uploaded either way; a sync pass sees a change in Proton Drive
                this.clearPendingUpload(relPath);
                return;
            } else if (
                dbRecord?.type === 'file' &&
                dbRecord.syncStatus === 'synced' &&
                !changedSinceRecord(st, dbRecord) &&
                notWrittenSince(st, dbRecord)
            ) {
                // As it was recorded, and not written since (a spurious report, an app opening it read-write): nothing here
                // to upload, so no hash and no look at Proton Drive; a sync pass compares it with the cloud (#89). The ctime
                // is the system's, set by every write, so an edit that keeps the size and puts the old mtime back (a
                // container, cp -p, touch -r) still goes on to be hashed and uploaded
                this.clearPendingUpload(relPath);
                return;
            } else if (changedSinceRecord(st, dbRecord) && this.stillBeingWritten(relPath, st)) {
                return; // Looked at again once it has stayed as it is
            }

            if (!st) {
                this.clearPendingUploadsWithin(relPath);
                // Not a delete of this item: every file is missing from the folder; or the files came back after a hold
                // and no pass has looked at what is still missing yet (a copy cancelled part-way removes what it wrote)
                if (this.filesGone() || this.heldBack(relPath)) {
                    return;
                }
                if (dbRecord && (await this.followLocalMoveFrom(relPath, undefined, this.reportedAt.get(relPath)))) {
                    return; // Moved elsewhere in the sync folder, not deleted: its node moved with it
                }
                // Local item was deleted: an edit baseline there stands for nothing any more, nor a hold of what was cut
                // short (#300)
                this.stateDb.dropEditBaselines(relPath);
                this.stateDb.dropCutShort(relPath);
                if (dbRecord) {
                    try {
                        const remoteNode = await this.sdk.getNode(dbRecord.nodeUid);
                        if (this.stillWhereRecorded(relPath, remoteNode, dbRecord)) {
                            await this.trashForDeletedLocal(relPath, remoteNode);
                        }
                    } catch {
                        this.stateDb.removeItemByPath(relPath);
                    }
                }
                return;
            }

            const remoteMap = new Map<string, NodeEntity>();
            const parentNode = await this.ensureParentFolderNode(relPath, remoteMap, since);

            if (st.isDirectory()) {
                const held = await this.trashHold(parentNode);
                if (held) {
                    // Its folder is in the Proton Drive trash: made there, it would be recorded as synced, and the folder's
                    // removal here would take it for an unchanged copy. Left here unrecorded, which that removal keeps (#160)
                    this.logger.warn(`Not making ${relPath} in Proton Drive: ${held}`);
                    this.clearPendingUpload(relPath);
                    return;
                }
                const { node: folder, created } = await createRemoteFolder(this.sdk, parentNode, path.basename(relPath));
                this.indexCreatedFolder(folder, relPath);
                const item: Omit<SyncedItemRecord, 'updatedAt'> = {
                    localRelPath: relPath,
                    nodeUid: folder.uid,
                    parentNodeUid: parentNode.uid,
                    type: 'folder',
                    localSha1: null,
                    remoteSha1: null,
                    localMtimeMs: st.mtimeMs,
                    remoteMtimeMs: folder.modificationTime.getTime(),
                    size: 0,
                    syncStatus: 'synced',
                    lastError: null,
                };
                if (!this.recordSynced(item, since) && created) {
                    this.adoptStrayNode(relPath, item, since);
                }
                if (this.journal.hasPending()) {
                    void this.replayRemoteOps(); // A move into it may have been waiting for it
                }
            } else if (st.isFile() && dbRecord) {
                // The cloud may have moved on since the record: another device's edit that no event has brought yet, or
                // one an event brought while this file was being written (#51 left it alone then). That is a conflict,
                // decided as a sync pass decides it, never an upload over the newer version (#72); so is a conflict
                // already waiting here. Whatever can't be told from here (the node can't be looked at, is in the trash,
                // or is no longer where this file is) is left to the sync pass, never uploaded over: a node gone from
                // Proton Drive would make the upload land on whatever now has that name.
                const node = await this.sdk.getNode(dbRecord.nodeUid).catch(() => null);
                if (!(await lstat(fullPath).catch(() => null))?.isFile()) {
                    this.clearPendingUpload(relPath);
                    return; // Gone while Proton Drive was asked (freed, deleted): the next look at it decides
                }
                if (!node || node.trashTime || node.type !== NodeType.File || (await this.inTrashedFolder(node))) {
                    return;
                }
                // Moved in Proton Drive: the sync pass follows the move (#16), then compares. Where the file is now in
                // the cloud is told by the folder it is in here, not by the record's parent, which a move leaves as it was
                if (getName(node) !== path.posix.basename(relPath) || node.parentUid !== parentNode.uid) {
                    return;
                }
                // Read again: a sync pass may have recorded an upload of this file while Proton Drive was asked
                const record = this.stateDb.getItemByPath(relPath);
                if (!record || record.nodeUid !== node.uid) {
                    return; // Its record went, or names another node, meanwhile: a pass decided about it; the next look sees
                }
                const cloudMovedOn =
                    record.syncStatus === 'conflict' ||
                    cloudChangedSince(
                        { sha1: record.remoteSha1, mtimeMs: record.remoteMtimeMs, size: record.size },
                        {
                            sha1: node.activeRevision?.claimedDigests?.sha1 ?? null,
                            mtimeMs: (node.activeRevision?.claimedModificationTime ?? node.modificationTime).getTime(),
                            size: getClaimedSize(node) ?? record.size,
                        },
                    );
                if (cloudMovedOn) {
                    const localInfo = { isDirectory: false, size: st.size, mtimeMs: st.mtimeMs, ctimeMs: st.ctimeMs };
                    await this.reconcileSinglePath(relPath, node, localInfo, record, remoteMap, this.stateDb.getSettings(), since);
                } else {
                    await this.uploadLocalToRemote(relPath, fullPath, parentNode, since, record.nodeUid);
                }
            } else if (st.isFile()) {
                // No record: where Proton Drive has a file of that name, it is decided as a sync pass decides it (an
                // edit of what the drive showed, with a baseline; the conflict handling otherwise), never by uploading
                // over it. Such a file found only by its upload being refused goes the same way.
                const localInfo = { isDirectory: false, size: st.size, mtimeMs: st.mtimeMs, ctimeMs: st.ctimeMs };
                const there =
                    (await this.cloudFileAt(relPath)) ?? (await this.uploadNewFile(relPath, fullPath, parentNode, since));
                if (there) {
                    const now = this.stateDb.getSettings();
                    const dbRecordNow = this.recordOf(relPath, there.uid); // Recorded meanwhile, by a pass
                    await this.reconcileSinglePath(relPath, there, localInfo, dbRecordNow, remoteMap, now, since);
                }
            } else {
                // Neither a regular file nor a directory (e.g. symlink): never uploaded
                this.clearPendingUpload(relPath);
            }
        });

        this.localQueue.set(relPath, task);
        try {
            await task;
        } finally {
            if (this.localQueue.get(relPath) === task) {
                this.localQueue.delete(relPath); // Only its own place, should another look ever have taken it
            }
        }
    }

    // Whether a local file that changed is still being written, by what it was at earlier looks (#51): its size and
    // times must stay the same for a while (SETTLE_QUIET_MS, longer each time it is seen changing again) before it
    // uploads. Until then it is left alone, and looked at again (as the watcher reports a change) once it should have
    // settled. A file whose ctime (set by the system as it changes, unlike an mtime, which cp -a or rsync can put
    // anywhere) is older than that has settled already: such files (edited while the daemon was down, say) upload at the
    // first look, without a wait each. A file that keeps changing is let through anyway once it has for
    // SETTLE_MAX_WAIT_MS, and then at most that often: it uploads as it is (a change during the upload uploads again),
    // and its path is never kept from syncing for long. A file let through stays so while it is as it was then, so the
    // look after the one that settled it (as handling it goes on) never waits again.
    private stillBeingWritten(relPath: string, st: Stats): boolean {
        const { quietMs: baseQuietMs, maxQuietMs, maxWaitMs } = this.settleWaits(relPath);
        const now = this.settleNow();
        const seen = seenAs(st);
        if (baseQuietMs <= 0) {
            return false;
        }
        for (const [rel, entry] of this.settlingFiles) {
            if (entry.settled && now - entry.since > SETTLED_KEPT_MS) {
                this.settlingFiles.delete(rel); // Long settled: its ctime says so by now
            }
        }
        const earlier = this.settlingFiles.get(relPath);
        if (earlier?.settled && earlier.seen === seen) {
            if (earlier.forced && (now - earlier.since >= earlier.quietMs || Date.now() - st.ctimeMs >= earlier.quietMs)) {
                earlier.forced = false; // Let through while it changed, and quiet since: settled after all
            }
            return false;
        }
        earlier?.cancel();
        // A file let through that changes again starts over
        const ongoing = earlier && !earlier.settled ? earlier : null;
        const same = ongoing?.seen === seen;
        const quietMs = !ongoing
            ? baseQuietMs
            : same
              ? ongoing.quietMs
              : Math.min(ongoing.quietMs * 2, maxQuietMs);
        const since = ongoing && same ? ongoing.since : now;
        const changingSince = ongoing?.changingSince ?? now;
        // ctime is by the system clock: so is Date.now(), whatever clock the looks are timed by
        const quiet = now - since >= quietMs || Date.now() - st.ctimeMs >= quietMs;
        if (quiet || now - changingSince >= maxWaitMs) {
            this.settlingFiles.set(relPath, { seen, since: now, quietMs, changingSince: now, settled: true, forced: !quiet, cancel: () => {} });
            return false;
        }
        const lookAt = Math.min(since + quietMs, changingSince + maxWaitMs);
        const cancel = this.scheduleLook(relPath, lookAt - now);
        this.settlingFiles.set(relPath, { seen, since, quietMs, changingSince, settled: false, cancel });
        return true;
    }

    // How long a changed file must stay as it is before it uploads, at first and at most, and how long it can keep changing
    // before it uploads anyway (see stillBeingWritten): longer for one written to as it uploaded, upload after upload
    // (see changedAsUploaded). Once is no reason to wait longer: the next upload reads a copy
    private settleWaits(relPath: string): { quietMs: number; maxQuietMs: number; maxWaitMs: number } {
        const settle = this.options.settle ?? {};
        const quietMs = settle.quietMs ?? SETTLE_QUIET_MS;
        const maxQuietMs = settle.maxQuietMs ?? SETTLE_MAX_QUIET_MS;
        const maxWaitMs = settle.maxWaitMs ?? SETTLE_MAX_WAIT_MS;
        const doublings = (this.changedAsUploaded.get(relPath) ?? 0) - 1;
        if (doublings < 1 || quietMs <= 0) {
            return { quietMs, maxQuietMs, maxWaitMs };
        }
        const longerQuietMs = Math.min(maxQuietMs * 2 ** doublings, CHANGING_MAX_QUIET_MS);
        return {
            quietMs: longerQuietMs,
            maxQuietMs: longerQuietMs,
            maxWaitMs: Math.min(maxWaitMs * 2 ** doublings, CHANGING_MAX_WAIT_MS),
        };
    }

    // The clock the waits of files still being written are timed by (see stillBeingWritten; tests move it on)
    private settleNow(): number {
        return (this.options.settle?.now ?? Date.now)();
    }

    // Looks at a local file again after delayMs by the settle clock (see stillBeingWritten); answers what calls it off
    private scheduleLook(relPath: string, delayMs: number): () => void {
        return this.scheduleSettling(() => this.lookAgain(relPath), delayMs);
    }

    // Runs a look at a settling file after delayMs by the settle clock; answers what calls it off
    private scheduleSettling(run: () => Promise<void>, delayMs: number): () => void {
        const schedule =
            this.options.settle?.schedule ??
            ((run: () => Promise<void>, delayMs: number) => {
                const timer = setTimeout(() => void run(), delayMs);
                timer.unref?.(); // Never what keeps a one-off run (the CLI's sync) going
                return () => clearTimeout(timer);
            });
        return schedule(run, delayMs);
    }

    // Looks at a local file again, once written, counted among the running looks (which waitForRunningLooks and
    // holdForMove wait for). The promise never rejects.
    private lookAgain(relPath: string): Promise<void> {
        const look = this.handleLocalFileChange(relPath).catch((error: unknown) => {
            this.logger.warn(`Could not look at ${relPath} again once written: ${error}`);
        });
        this.runningLooks.add(look);
        return look.finally(() => {
            this.runningLooks.delete(look);
        });
    }

    // For a one-off sync (the CLI's): waits, up to timeoutMs, for the files still being written to settle and be looked
    // at again. Answers how many are still waiting. A look already running when the time is up (an upload, say) is
    // waited for without limit, as a sync pass's upload is.
    async waitForSettling(timeoutMs: number): Promise<number> {
        const deadline = Date.now() + timeoutMs;
        const waiting = () => [...this.settlingFiles.values()].filter((entry) => !entry.settled).length;
        while ((waiting() > 0 || this.runningLooks.size > 0) && Date.now() < deadline) {
            await Bun.sleep(Math.min(100, deadline - Date.now()));
        }
        await Promise.all(this.runningLooks);
        return waiting();
    }

    // Waits for the looks at settling files that are running now (after stop(), before the database is closed), up to
    // timeoutMs if given. Answers whether none is still running.
    async waitForRunningLooks(timeoutMs?: number): Promise<boolean> {
        const running = Promise.all(this.runningLooks);
        if (timeoutMs === undefined) {
            await running;
            return true;
        }
        return settlesWithin(running, timeoutMs);
    }

    // Whether a node sits in a folder that is in the Proton Drive trash (trashing a folder marks only the folder), up to
    // the root of My files. When that can't be told, it counts as in one: the caller leaves the item to the sync pass.
    private async inTrashedFolder(node: NodeEntity): Promise<boolean> {
        const root = await this.getRootFolder().catch(() => null);
        if (!root) {
            return true;
        }
        const seen = new Set<string>();
        for (let uid = node.parentUid; uid && uid !== root.uid; ) {
            if (seen.has(uid)) {
                return true;
            }
            seen.add(uid);
            const folder = await this.sdk.getNode(uid).catch(() => null);
            if (!folder || folder.trashTime) {
                return true;
            }
            uid = folder.parentUid;
        }
        return false;
    }

    // Whether a file was let through only because it kept changing for SETTLE_MAX_WAIT_MS, and hasn't gone quiet since:
    // it uploads as it is, but anything that would replace it (keep-both downloading the cloud version) waits (#70)
    private stillChangingWhenLetThrough(relPath: string): boolean {
        const entry = this.settlingFiles.get(relPath);
        return entry?.settled === true && entry.forced === true;
    }

    private forgetSettling(relPath: string): void {
        this.settlingFiles.get(relPath)?.cancel();
        this.settlingFiles.delete(relPath);
        this.changedAsUploaded.delete(relPath); // Gone, moved, or no file any more
    }

    // A change to Proton Drive made in this process outside the engine, straight through the SDK (a folder made from the
    // control socket): seen as one of its own, from its start until it is over (see cloudChangesSeen)
    async changingProtonDrive<T>(change: () => Promise<T>): Promise<T> {
        this.ownChanges.began();
        try {
            return await change();
        } finally {
            this.ownChanges.ended();
        }
    }

    private async handleRemoteDriveEvent(event: DriveEvent): Promise<void> {
        // Counted as soon as it comes in, whatever is done with it: Proton Drive changed, so no listing fetched before it
        // is used (see freshListingAhead)
        this.cloudChangesSeen += 1;
        this.tellCloudChange(event);
        // Not acted on here, and its event id is kept already: only a walk sees it now, never a catch-up from the events
        // (catchUpPending). One acted on is what a catch-up would do
        if (this.holding()) {
            this.catchUpPending = false;
            return; // The pass after the move, at start(), catches up
        }
        if (!(await this.verifyAccount())) {
            this.catchUpPending = false;
            return; // The account not checked to be the records' (#35): the pass, which checks it, catches up
        }
        if (this.filesGone()) {
            this.catchUpPending = false;
            return; // The pass once the files are back catches up
        }
        const handling = {};
        this.handlingChanges.set(handling, event.type === DriveEventType.FastForward ? 'none' : againOnItsOwn(event));
        try {
            await this.tracked(() => this.handleRemoteDriveEventNow(event));
        } catch (error: unknown) {
            this.loseConsistency(); // Its event id is kept already: only a pass picks this change up now
            this.catchUpPending = false;
            throw error;
        } finally {
            this.handlingChanges.delete(handling);
        }
    }

    private async handleRemoteDriveEventNow(event: DriveEvent): Promise<void> {
        const settings = this.stateDb.getSettings();
        if (settings.paused || !this.auth.isLoggedIn()) {
            return;
        }

        if (event.type === DriveEventType.FastForward) {
            // Proton Drive moved its event id on with no event to give (the SDK sends this so that a quiet volume's id
            // doesn't fall behind; changes it couldn't send come as TreeRefresh): nothing changed that a pass would see.
            // Its id is kept already. (At start, the pass that start runs looks at everything anyway.)
            return;
        }
        if (event.type === DriveEventType.TreeRefresh || event.type === DriveEventType.SharedWithMeUpdated) {
            if (event.type === DriveEventType.TreeRefresh) {
                this.onlineOnlyCrawlDue = true; // Changes may have been missed anywhere, online-only folders included
            }
            this.fullPassFor(`Proton Drive sent ${event.type}`);
            this.passForEvent();
            return;
        }

        if (event.type === DriveEventType.NodeDeleted) {
            this.forgetHeldNodes(event.nodeUid);
            this.givenUpMoves.delete(event.nodeUid);
            this.index.removeSubtree(event.nodeUid);
            const tracked = this.stateDb.getItemByNodeUid(event.nodeUid);
            // One with a rename or move made here on its way is left to its replay, which keeps its local copy
            if (tracked && !this.awaitsRemoteOp(tracked.localRelPath, event.nodeUid)) {
                await this.removeAfterCloudDelete(tracked.localRelPath, 'deleted');
            }
            return;
        }

        if (event.type === DriveEventType.NodeCreated || event.type === DriveEventType.NodeUpdated) {
            if (event.isTrashed) {
                this.forgetHeldNodes(event.nodeUid);
                this.givenUpMoves.delete(event.nodeUid);
                this.index.removeSubtree(event.nodeUid);
                    const tracked = this.stateDb.getItemByNodeUid(event.nodeUid);
                if (tracked && !this.awaitsRemoteOp(tracked.localRelPath, event.nodeUid)) {
                    await this.removeAfterCloudDelete(tracked.localRelPath, 'trashed');
                }
                return;
            }

            if (event.parentNodeUid) {
                await this.indexChangeInOnlineOnlyFolder(event.parentNodeUid, event.nodeUid);
                const outcome = await this.syncOneRemoteChange(event.nodeUid, event.parentNodeUid);
                if (outcome === 'done') {
                    return;
                }
                if (outcome === 'busy') {
                    if (this.quickAfterPass.size === 0) {
                        this.logger.info('Changes in Proton Drive wait for the sync going on, then sync on their own');
                    }
                    this.quickAfterPass.set(event.nodeUid, event.parentNodeUid);
                    this.triedDuringWalk.delete(event.nodeUid); // Changed again: tried again between two folders
                    return;
                }
            }
            if (!event.parentNodeUid) {
                this.fullPassFor('no folder given for it');
            }
            this.passForEvent();
        }
    }

    // A pass an event needs, started and not waited for. Proton Drive's events come in one after another, each once the
    // one before it is handled: an event that waited for its pass, an hour or more on a big drive, held up all those after
    // it, which the walk would otherwise sync between two of its folders (see yieldToChanges), and this computer fell that
    // far behind. The pass is under way as soon as this returns (reconcileRunning), so the next events find it running.
    // Its own failure is the pass's (logged, and tried again, see schedulePassRetry), as it was the event's
    private passForEvent(): void {
        void this.reconcileNow().catch((error: unknown) => {
            this.loseConsistency();
            this.logger.warn(`A full sync for a change in Proton Drive failed; the next one picks it up: ${error}`);
        });
    }

    // A node is gone from Proton Drive (deleted, or moved to its trash), with everything in it: a file cut short (#300) held
    // as an edit of one of them that no record tracks (a copy over an online-only file has only an edit baseline) is held
    // on as a new file, as Proton Drive has no version of it left to put back. One a record tracks is seen to by the
    // removal that follows (see holdsAfterRemoval). Before the remote index forgets the node, which says what was in it.
    private forgetHeldNodes(nodeUid: string): void {
        const entry = this.index.getByUid(nodeUid);
        const gone = new Set([nodeUid, ...(entry ? this.index.listSubtree(entry.relPath).map((e) => e.uid) : [])]);
        for (const hold of this.stateDb.listCutShort()) {
            if (
                hold.nodeUid !== null &&
                gone.has(hold.nodeUid) &&
                this.stateDb.getItemByPath(hold.relPath)?.nodeUid !== hold.nodeUid
            ) {
                this.stateDb.holdCutShort({ ...hold, nodeUid: null });
            }
        }
    }

    // The cloud copy of a synced item is gone: deleted, or moved to the Proton Drive trash. Its local copy goes too, but
    // only where that loses nothing: unchanged synced copies are removed as Free up space removes them, each record just
    // before its file. Anything that exists only on this computer (ignored, not a regular file, new or edited) is moved
    // to the desktop Trash, and the user is told; what can't be moved there stays where it is and uploads again as a new
    // item. No record under the path is left either way: a record without its file reads as the user deleting it, which
    // would trash something in the cloud.
    // It takes its turn on availabilityRun, so it never interleaves with Free up space or Hide (whose putBack could bring
    // back a record that this then leaves without its file), and local change handling waits for it.
    private async removeAfterCloudDelete(relPath: string, reason: 'deleted' | 'trashed'): Promise<void> {
        if (relPath === '') {
            return; // Never the whole sync folder
        }
        if (matchesPatternList(relPath, this.stateDb.getSettings().ignorePatterns)) {
            // Ignored since it synced, and no pass has dropped its records yet: its local copy isn't the client's to take
            this.dropIgnoredRecords();
            return;
        }
        await this.inAvailabilityRun(async () => {
            if (this.isResolvingWithin(relPath)) {
                // A conflict of it, or of something in it, is being resolved: removing it now would pull the files and
                // records out from under that. The next pass finds it gone and removes it then (#150)
                this.logger.info(`Not removing ${relPath} here yet: a conflict in it is being resolved`);
                return;
            }
            if (this.stateDb.getItemByPath(relPath)) {
                await this.removeLocalCopyAfterCloudDelete(relPath, reason);
            }
            // Otherwise dealt with meanwhile (by another removal, say): whatever is left syncs as usual
        }, 'a removal after a delete in Proton Drive');
    }

    private async removeLocalCopyAfterCloudDelete(relPath: string, reason: 'deleted' | 'trashed'): Promise<void> {
        const settings = this.stateDb.getSettings();
        const root = this.localRoot();
        this.watcher.suppressPath(relPath);
        const scan = await scanLocalCopies({
            syncDir: root,
            relPath,
            ignorePatterns: settings.ignorePatterns,
            stopAtFirst: false,
            isUnchangedSyncedCopy: (rel, fullPath, st) => this.isUnchangedSyncedCopy(rel, fullPath, st),
        });
        const { moved, stayed } = await this.whileRemoving(async (records) => {
            const { kept } = await removeScannedEntries({
                syncDir: root,
                entries: scan.entries,
                keep: new Set(scan.localOnly.map((item) => item.relPath)),
                mode: 'keep-changed',
                dropRecord: records.drop,
                shouldContinue: () => true, // Stopping halfway would leave synced copies behind, unrecorded, to upload
            });
            // The cloud copy is gone, so nothing under the path stays recorded, kept things included: dropped before
            // any of them is moved or removed. Every scanned path is dropped too, recorded or not, so recordSynced
            // won't record any of them while this runs, nor afterwards once it is gone: a new item still uploading
            // would otherwise be recorded after going to the desktop Trash, and taken for a local delete.
            for (const item of this.stateDb.getItemsUnder(relPath)) {
                records.drop(item.localRelPath);
            }
            for (const entry of scan.entries) {
                records.drop(entry.relPath);
            }
            return this.clearKeptAfterCloudDelete(root, relPath, scan.entries, kept);
        }).finally(() => {
            this.clearMissingPendingUploadsWithin(relPath);
            this.holdsAfterRemoval(relPath);
        });
        const told: string[] = [];
        if (moved > 0) {
            told.push(`${moved} item(s) that existed only on this computer were moved to your Trash.`);
        }
        if (stayed > 0) {
            told.push(this.keptHere(stayed, relPath));
        }
        if (told.length === 0) {
            this.stateDb.logActivity({
                action: 'delete-local',
                localRelPath: relPath,
                details:
                    reason === 'trashed'
                        ? 'Removed local item after it was moved to the Proton Drive Trash'
                        : 'Removed local item after it was deleted on Proton Drive',
            });
            return;
        }
        const notice = `${relPath} was removed from Proton Drive. ${told.join(' ')}`;
        this.stateDb.logActivity({ action: 'delete-local', localRelPath: relPath, details: notice });
        sendDesktopNotification({
            title: 'Proton Drive: items only on this computer were kept',
            body: notice,
            urgency: 'normal',
            enabled: settings.notificationsEnabled,
        });
    }

    // After a removal of what is at and under relPath (a cloud delete, a drive delete or Move to Trash), with its records
    // and its item in Proton Drive gone: the holds of files cut short (#300) that went with the rest go too, and those of
    // files that stayed here (the desktop Trash refused them, or the removal failed part-way) are held on, as new files,
    // as nothing in Proton Drive is left for them to be an edit of. Run whether the removal finished or not.
    private holdsAfterRemoval(relPath: string): void {
        this.stateDb.dropStaleCutShort((rel) => !isWithin(rel, relPath) || this.localFileExists(rel));
        for (const hold of this.stateDb.listCutShort()) {
            if (isWithin(hold.relPath, relPath) && hold.nodeUid !== null) {
                this.stateDb.holdCutShort({ ...hold, nodeUid: null });
            }
        }
    }

    // What the user is told of the items a removal kept at relPath (the desktop Trash refused them), where they see them:
    // they upload again, as new items, except files cut short (#300), which
    // stay held here until the user chooses on Home (see holdsAfterRemoval)
    private keptHere(stayed: number, relPath: string): string {
        const where = localPathIn(this.stateDb.getSettings().syncDir, relPath);
        const held = this.stateDb.listCutShort().filter((hold) => isWithin(hold.relPath, relPath)).length;
        return held === 0
            ? `${stayed} item(s) that existed only on this computer were kept at ${where} and will upload again.`
            : `${stayed} item(s) that existed only on this computer were kept at ${where}. The ${held} file(s) there that ` +
                  "weren't fully written stay on this computer until you choose what to do with them on Home; anything " +
                  'else kept will upload again.';
    }

    // Clears what a removal after a cloud delete left in relPath (see removeAfterCloudDelete), with its records already
    // dropped, and says how many things went to the desktop Trash and how many stayed.
    // - Our own downloads still being written are deleted: what they were fetching is no longer in the cloud.
    // - The topmost kept things go to the desktop Trash: one with nothing kept inside it, or a folder kept along with
    //   everything in it, but not a folder that also held removed things and stayed only for what it still holds.
    // - Folders left empty are removed, one at a time, never recursively.
    private async clearKeptAfterCloudDelete(
        root: string,
        relPath: string,
        entries: ScanEntry[],
        kept: string[],
    ): Promise<{ moved: number; stayed: number }> {
        const scannedAsFile = new Set(entries.filter((e) => e.signature.startsWith('file:')).map((e) => e.relPath));
        const isOurDownload = (rel: string) => scannedAsFile.has(rel) && isEngineTempName(path.posix.basename(rel));
        for (const rel of kept.filter(isOurDownload)) {
            await unlink(localPathIn(root, rel)).catch(() => {});
        }
        const stillKept = new Set(kept.filter((rel) => !isOurDownload(rel)));
        // The folders above `rel`, up to and including relPath (everything scanned is relPath or inside it)
        const foldersAbove = function* (rel: string) {
            for (let p = rel; p.length > relPath.length; ) {
                p = p.slice(0, p.lastIndexOf('/'));
                yield p;
            }
        };
        const holdsRemoved = new Set<string>();
        const holdsKept = new Set<string>();
        for (const entry of entries) {
            for (const folder of foldersAbove(entry.relPath)) {
                (stillKept.has(entry.relPath) ? holdsKept : holdsRemoved).add(folder);
            }
        }
        const candidates = new Set([...stillKept].filter((rel) => !holdsKept.has(rel) || !holdsRemoved.has(rel)));
        const topmost = [...candidates].filter((rel) => !Array.from(foldersAbove(rel)).some((p) => candidates.has(p)));
        let moved = 0;
        let stayed = 0;
        for (const rel of topmost.sort()) {
            const fullPath = localPathIn(root, rel);
            const st = await lstat(fullPath).catch(() => null);
            if (!st || (st.isDirectory() && (await readdir(fullPath).catch(() => null))?.length === 0)) {
                continue; // Gone meanwhile, or an empty folder: nothing in it to keep
            }
            let wasMoved = false;
            try {
                wasMoved = await this.moveToDesktopTrash(fullPath);
            } catch {
                // Counts as not moved
            }
            if (wasMoved) {
                moved += 1;
            } else {
                stayed += 1;
            }
        }
        // Folders left empty, deepest first (kept lists what is in a folder before the folder)
        for (const rel of kept) {
            const fullPath = localPathIn(root, rel);
            if ((await lstat(fullPath).catch(() => null))?.isDirectory()) {
                await rmdir(fullPath).catch(() => {}); // Fails, as it should, while anything is still in it
            }
        }
        return { moved, stayed };
    }

    private get moveToDesktopTrash(): MoveToDesktopTrash {
        return this.options.moveToDesktopTrash ?? gioTrash;
    }

    // A synced item the cloud no longer lists at its path. Renamed or moved there, its local copy follows; deleted or
    // trashed (a listing can't tell which), or moved where its local copy can't follow (something is already there,
    // say), it goes as after a cloud delete.
    private async afterGoneFromCloudPath(relPath: string): Promise<void> {
        // Looked at again: earlier in this pass it may have been moved away already, found from its new path
        const record = this.stateDb.getItemByPath(relPath);
        if (!record) {
            return;
        }
        if (this.isResolvingWithin(relPath)) {
            // A conflict of it, or of something in it, is being resolved: the next pass decides where it went, or that it
            // went (#104, #140, #150)
            return;
        }
        const now = await this.currentRemotePath(record.nodeUid, relPath);
        if (now === undefined || now === relPath) {
            // The cloud couldn't be asked (offline, say), or still has it here after all (a listing that missed it):
            // left as it is for the next pass, as removing it could lose what that one would follow
            return;
        }
        if (now === UNSYNCABLE) {
            await this.keepAfterUnsyncableName(relPath, record.nodeUid);
            return;
        }
        if (now !== null && (await this.followRemoteMove(record.nodeUid, relPath, now))) {
            return;
        }
        await this.removeAfterCloudDelete(relPath, 'deleted');
    }

    // A synced item that Proton Drive now has under a name that can't be one on this computer, or in a folder that has one
    // (#536): renamed or moved there by someone the folder is shared with, say. Its local copy can't follow it, and it is
    // never removed for it: it stays where it is, and its records go (records before files, and no file goes), so it is
    // no longer that node's, and syncs from where it is as a new item. Both are kept; nothing here or in Proton Drive is
    // moved, deleted or trashed. In its turn on availabilityRun, like the removals, and only while its record is still
    // that node's.
    private async keepAfterUnsyncableName(relPath: string, nodeUid: string): Promise<void> {
        const kept = await this.inAvailabilityRun(async () => {
            if (this.stateDb.getItemByPath(relPath)?.nodeUid !== nodeUid) {
                return false; // Changed meanwhile: the next look decides
            }
            await this.whileRemoving(async (records) => {
                records.dropSubtree(relPath);
            });
            return true;
        }, "a name that can't be one here");
        if (!kept) {
            return;
        }
        this.logger.warn(
            `${relPath} (${nodeUid}) was renamed or moved in Proton Drive to a name that can't be one on this computer: it stays here, and uploads again as a new item`,
        );
        this.stateDb.logActivity({
            action: 'sync',
            localRelPath: relPath,
            details: "Renamed or moved in Proton Drive to a name that can't be used on this computer: kept here, and uploads again as a new item. Nothing was deleted",
        });
    }

    // Where a node is in My files now, for one the listing of `notAt`'s folder no longer shows there: from the remote
    // index, or else from the cloud, as the index drops a node whose old folder was listed before its new one. Null when
    // it is gone (the cloud says it isn't there, or that it is trashed), or its folder is one the index doesn't hold;
    // undefined when the cloud couldn't say (offline, rate limited, unreadable). UNSYNCABLE when its name, or the name of
    // a folder above it that the index doesn't hold, can't be one on this computer (#536): it is still in Proton Drive,
    // at no path here.
    private async currentRemotePath(uid: string, notAt: string): Promise<string | null | undefined | typeof UNSYNCABLE> {
        const indexed = this.index.getByUid(uid);
        if (indexed && indexed.relPath !== notAt) {
            return relPathProblem(indexed.relPath) === null ? indexed.relPath : UNSYNCABLE;
        }
        let node: NodeEntity;
        try {
            node = await this.sdk.getNode(uid);
        } catch (error: unknown) {
            // The SDK says ValidationError when the API has no such node; failing to load one is another error
            if (error instanceof ValidationError) {
                return null;
            }
            this.logger.warn(`Could not ask Proton Drive where ${notAt} went; looking again next sync: ${error}`);
            return undefined;
        }
        if (node.trashTime) {
            return null;
        }
        const name = syncableName(node);
        if (name === null) {
            this.skipsName(node);
            return UNSYNCABLE;
        }
        const parent = node.parentUid ? this.index.getByUid(node.parentUid) : null;
        if (!parent) {
            return node.parentUid ? this.underUnsyncableName(node.parentUid) : null;
        }
        if (parent.type !== 'folder') {
            return null;
        }
        const now = childRel(parent.relPath, name);
        if (now !== notAt) {
            return now;
        }
        // Still where it was, by the SDK's answer: from its cache, which a change it was never told of (a delete, a move)
        // leaves stale for good. Its folder is listed again, and the server's list of what it holds decides: not in it, it
        // is gone from there (where it is now, if anywhere, can't be told). In it, the listing before missed it, and the
        // next pass looks again
        let listed: NodeEntity[];
        try {
            listed = await listFolderChildren(this.sdk, node.parentUid!);
        } catch (error: unknown) {
            this.logger.warn(`Could not list the folder of ${notAt} again to see where it went; looking again next sync: ${error}`);
            return undefined;
        }
        if (listed.some((child) => child.uid === uid)) {
            return now;
        }
        this.logger.info(`${notAt} is gone from its folder in Proton Drive, though the SDK's cached copy of it says it is there`);
        return null;
    }

    // For a node in a folder the index doesn't hold: UNSYNCABLE when that folder, or one above it up to the first the
    // index holds, has a name that can't be one on this computer (#536); otherwise null, as for any folder the index
    // doesn't hold (gone from where this computer can follow); undefined when the cloud couldn't say.
    private async underUnsyncableName(folderUid: string): Promise<null | undefined | typeof UNSYNCABLE> {
        const seen = new Set<string>();
        for (let uid: string | undefined = folderUid; uid && !this.index.getByUid(uid); ) {
            if (seen.has(uid) || seen.size >= 512) {
                return null;
            }
            seen.add(uid);
            let folder: NodeEntity;
            try {
                folder = await this.sdk.getNode(uid);
            } catch (error: unknown) {
                return error instanceof ValidationError ? null : undefined;
            }
            if (folder.trashTime) {
                return null;
            }
            if (syncableName(folder) === null) {
                this.skipsName(folder);
                return UNSYNCABLE;
            }
            uid = folder.parentUid;
        }
        return null;
    }

    // A synced item renamed or moved in the cloud: its local copy moves to match, with everything in it (ignored and
    // unsynced things included), and its records with it, so nothing is downloaded again or lost. Its pin and hide flags
    // follow the node by themselves. Returns false, having moved nothing, when its local copy isn't at fromRel, something
    // is already at toRel (on disk or in the records), or toRel is no place for a local copy: hidden, ignored, or in a
    // folder the remote index doesn't hold. A folder above toRel that isn't on this computer (an online-only one) is
    // created to hold it; the next pass records it.
    // It takes its turn on availabilityRun, like the removals, so it never interleaves with one on the same items, and
    // local change handling waits for it.
    // A path that could lead outside the local root (#536) throws UnsafeLocalPathError, moving nothing: false would have
    // the caller take the item for gone.
    private async followRemoteMove(nodeUid: string, fromRel: string, toRel: string): Promise<boolean> {
        this.localPath(fromRel);
        this.localPath(toRel);
        if (fromRel === '' || toRel === '' || toRel === fromRel || toRel.startsWith(`${fromRel}/`)) {
            return false;
        }
        return this.inAvailabilityRun(async () => {
            if (
                this.stateDb.getItemByPath(fromRel)?.nodeUid !== nodeUid ||
                this.stateDb.hasItemsUnder(toRel) ||
                matchesIgnorePatterns(toRel, this.stateDb.getSettings().ignorePatterns) ||
                this.policy.hiddenBy(toRel)?.hide === 'hidden' ||
                !(await this.existsLocally(fromRel)) ||
                (await this.existsLocally(toRel))
            ) {
                return false;
            }
            const root = this.localRoot();
            const parentRel = path.posix.dirname(toRel);
            if (parentRel !== '.' && !(await this.existsLocally(parentRel))) {
                if (this.index.getByPath(parentRel)?.type !== 'folder') {
                    return false;
                }
                for (let slash = toRel.indexOf('/'); slash !== -1; slash = toRel.indexOf('/', slash + 1)) {
                    this.watcher.suppressPath(toRel.slice(0, slash));
                }
                try {
                    await ensureNoSymlinkDir(root, parentRel, this.mayMakeFolder);
                } catch (error: unknown) {
                    this.logger.warn(`Could not make ${parentRel} to move ${fromRel} into: ${error}`);
                    return false;
                }
            }
            const symlinkRel = findSymlinkInPath(root, fromRel) ?? findSymlinkInPath(root, toRel);
            if (symlinkRel !== null) {
                this.noteSkippedSymlink(symlinkRel); // A record at or under a link goes (#578): nothing follows it
                return false;
            }
            const fromPath = localPathIn(root, fromRel);
            const toPath = localPathIn(root, toRel);
            this.watcher.suppressPath(fromRel);
            this.watcher.suppressPath(toRel);
            const moved = await this.whileRemoving(async (records) => {
                // The item and its records move together, with nothing able to run in between: neither path is ever
                // seen with a record but no file, which reads as the user deleting it. Something that appeared at toRel
                // since the look above is never replaced.
                try {
                    if (!moveWithoutReplacing(fromPath, toPath)) {
                        return false;
                    }
                } catch (error: unknown) {
                    this.logger.warn(`Could not move ${fromRel} to ${toRel} to follow Proton Drive: ${error}`);
                    return false;
                }
                // A hold of a file cut short in it goes with it (#300): left behind, the file would upload from there
                this.stateDb.moveCutShort(fromRel, toRel);
                try {
                    this.stateDb.renameItemPath(fromRel, toRel, this.cloudParentOf(toRel));
                } catch (error: unknown) {
                    this.logger.warn(`Could not move the records of ${fromRel} to ${toRel}, so it goes back: ${error}`);
                    let back = false;
                    try {
                        back = moveWithoutReplacing(toPath, fromPath);
                    } catch {
                        // Counts as not back
                    }
                    if (back) {
                        this.stateDb.moveCutShort(toRel, fromRel);
                    } else {
                        // Stuck at toRel: its records can't stay at fromRel without it, so it syncs from there as new
                        records.dropSubtree(fromRel);
                        this.movePendingUploads(fromRel, toRel);
                    }
                    return false;
                }
                // Work still under way anywhere in the old subtree (a new file still uploading, say) must not record its
                // old path once done: that record would have no file
                records.dropSubtree(fromRel);
                return true;
            });
            if (moved) {
                this.movePendingUploads(fromRel, toRel);
                this.stateDb.logActivity({
                    action: 'sync',
                    localRelPath: toRel,
                    details: `Moved locally to follow a rename in Proton Drive: ${fromRel} → ${toRel}`,
                });
            }
            return moved;
        }, 'a move made in Proton Drive');
    }

    // A change in Proton Drive to one item (new, or changed where it already was) is synced on its own, as a pass would
    // sync it when it reached its folder, instead of a pass over everything: a pass over a big drive takes minutes, so
    // a file added on another computer would take as long to come. Its folder is listed afresh (who is in it comes from
    // the server, and the node from the SDK's cache that the event has just brought up to date), recorded as a pass
    // records it, and that one item goes through reconcileSinglePath. A change in a folder that isn't here and isn't to
    // be (online-only, or hidden) needs nothing more than the index, which indexChangeInOnlineOnlyFolder has seen to.
    // 'busy': a pass or a pin's download is running, so it waits for that to be over (quickAfterPass). Anything else is
    // left to a pass, as before ('pass'): a move or rename (the item recorded elsewhere, or another item recorded at its
    // path), an item waiting on a rename or move made here, or failing, or anything going wrong here.
    private async cloudAsRecorded(uid: string, record: SyncedItemRecord): Promise<boolean> {
        try {
            const node = await this.sdk.getNode(uid);
            if (node.trashTime || (node.parentUid ?? null) !== record.parentNodeUid) {
                return false;
            }
            if (syncableName(node) !== path.posix.basename(record.localRelPath)) {
                return false;
            }
            if (record.type === 'folder') {
                return node.type === NodeType.Folder;
            }
            const sha1 = node.activeRevision?.claimedDigests?.sha1 ?? null;
            return node.type === NodeType.File && sha1 !== null && sha1 === record.remoteSha1;
        } catch {
            return false; // Looked at as any other change
        }
    }

    // Why a change in Proton Drive goes through a full pass, logged (each reason once a minute at most: a burst doesn't flood)
    private fullPassFor(reason: string): 'pass' {
        if (Date.now() - (this.fullPassLoggedAt.get(reason) ?? 0) > 60_000) {
            this.fullPassLoggedAt.set(reason, Date.now());
            this.logger.info(`A full sync for a change in Proton Drive: ${reason}`);
        }
        return 'pass';
    }

    // Why a change in Proton Drive needs nothing here, logged as fullPassFor's reasons are (each reason once every 10 s
    // at most), with its folder: if one ever wrongly needs nothing, the log says which and why
    // One change in Proton Drive a minute told in full, with how many came since the last one told: which item (its path
    // as the index has it), what kind of change, and what Proton Drive has of it now (when it was modified, its revision
    // and when that was made, its size and checksum). What sends a stream of changes (another computer, or Proton
    // itself) is told by that. Never fails the change, and never waits for it
    private tellCloudChange(event: DriveEvent): void {
        this.cloudChangesUntold += 1;
        if (!('nodeUid' in event) || Date.now() - this.cloudChangeToldAt < 60_000) {
            return;
        }
        this.cloudChangeToldAt = Date.now();
        const since = this.cloudChangesUntold - 1;
        this.cloudChangesUntold = 0;
        const where = (uid: string | undefined) => {
            try {
                return uid === undefined ? '?' : (this.index.getByUid(uid)?.relPath ?? uid);
            } catch {
                return uid; // The index unreadable (the database closed at a shutdown, say)
            }
        };
        const flags = 'isTrashed' in event ? `${event.isTrashed ? ', trashed' : ''}${event.isShared ? ', shared' : ''}` : '';
        const told = `${event.type}${flags} of ${where(event.nodeUid)} (in ${where(event.parentNodeUid)})`;
        const iso = (date: Date | undefined) => (date ? date.toISOString() : '?');
        void (async () => {
            let now = 'gone from Proton Drive';
            if (event.type !== DriveEventType.NodeDeleted) {
                try {
                    const node = await this.sdk.getNode(event.nodeUid);
                    const revision = node.activeRevision;
                    now =
                        `"${getName(node)}", modified ${iso(node.modificationTime)}` +
                        (revision
                            ? `, revision ${revision.uid} made ${iso(revision.creationTime)}, ${revision.claimedSize ?? '?'} bytes, sha1 ${revision.claimedDigests?.sha1 ?? '?'}`
                            : ', no revision');
                } catch (error: unknown) {
                    now = `not read: ${error}`;
                }
            }
            this.logger.info(`A change in Proton Drive, in full: ${told}: ${now}; ${since} other change(s) in the minute before`);
        })();
    }

    private nothingFor(reason: string, folder: string | null = null): 'done' {
        if (Date.now() - (this.nothingLoggedAt.get(reason) ?? 0) > 10_000) {
            this.nothingLoggedAt.set(reason, Date.now());
            this.logger.info(`A change in Proton Drive needs nothing here: ${reason}${folder === null ? '' : ` (in "${folder}")`}`);
        }
        return 'done';
    }

    // duringWalk: let through by a sync pass between two folders of its walk (see yieldToChanges), which it is not busy for
    private async syncOneRemoteChange(uid: string, parentUid: string, duringWalk = false): Promise<'done' | 'busy' | 'pass'> {
        if (!this.quickRemoteChanges) {
            return 'pass';
        }
        if ((this.reconcileRunning && !duringWalk) || this.syncingFolders.size > 0) {
            return 'busy';
        }
        // Proton Drive holds it as the record says: in the folder recorded, by the name recorded, with the content
        // recorded (this computer's own upload coming back, most often). A pass would find nothing to do with it from
        // the cloud's side (what changed here is the watcher's)
        const asRecorded = this.stateDb.getItemByNodeUid(uid);
        if (asRecorded?.syncStatus === 'synced' && (await this.cloudAsRecorded(uid, asRecorded))) {
            return 'done';
        }
        const parent = this.index.getByUid(parentUid);
        if (!parent || parent.type !== 'folder') {
            // A folder the index doesn't have: gone again (git makes and removes folders at once), or new itself, and
            // then the event of that folder brings it with what is in it. Neither needs a pass, unless this computer
            // has a copy of the item (moved there)
            return this.stateDb.getItemByNodeUid(uid) === null ? this.nothingFor("in a folder the index doesn't have") : this.fullPassFor("moved into a folder the index doesn't have");
        }
        const parentRel = parent.relPath;
        const settings = this.stateDb.getSettings();
        const recorded = this.stateDb.getItemByNodeUid(uid);
        const hiddenBy = parentRel === '' ? null : this.policy.hiddenBy(parentRel);
        const parentHere = parentRel === '' || (await this.existsLocally(parentRel));
        if (parentRel !== '' && matchesIgnorePatterns(parentRel, settings.ignorePatterns)) {
            return this.fullPassFor('its folder is ignored');
        }
        if (hiddenBy !== null || !parentHere) {
            // Nothing of it comes here: done, unless it was here before (moved in from a folder that is) or is to come
            return recorded === null && (hiddenBy?.hide === 'hidden' || (!parentHere && !this.policy.isPinned(parentRel))) ? this.nothingFor('in a folder not here or hidden', parentRel) : this.fullPassFor('was here, in a folder not here or hidden');
        }
        if (parentRel !== '' && this.stateDb.getItemByPath(parentRel)?.nodeUid !== parentUid) {
            return this.fullPassFor('the folder here isn\'t the one recorded'); // The folder here isn't (yet) the one recorded at its path
        }

        let relPath: string | null = null;
        try {
            const parentNode = await this.sdk.getNode(parentUid);
            const children = await listFolderChildren(this.sdk, parentNode);
            if ((this.reconcileRunning && !duringWalk) || this.syncingFolders.size > 0) {
                return 'busy';
            }
            if (!this.recordListing(parentNode, parentRel, children)) {
                return this.fullPassFor('its folder\'s listing couldn\'t be recorded');
            }
            const node = children.find((child) => child.uid === uid);
            if (!node) {
                // Gone again, or moved on (a file written and renamed at once, as git does): its next event says where.
                // One this computer has a copy of goes through a pass, as before
                return recorded === null ? this.nothingFor('not in its folder any more', parentRel) : this.fullPassFor('not in its folder any more');
            }
            if (this.skipsName(node, parentRel)) {
                return recorded === null ? this.nothingFor('a name it never syncs', parentRel) : this.fullPassFor('a name it never syncs, recorded'); // Never synced, as in a pass
            }
            const name = getName(node);
            const itemRel = parentRel ? `${parentRel}/${name}` : name;
            let atPath = this.stateDb.getItemByPath(itemRel);
            const backingOff = this.failingItems.get(itemRel);
            // Renamed or moved in Proton Drive (by another computer, most often): followed below as a pass follows it,
            // when nothing here is under way at either path
            const movedFrom = recorded && recorded.localRelPath !== itemRel ? recorded.localRelPath : null;
            if (atPath && atPath.nodeUid !== uid) {
                return this.fullPassFor('another item is recorded at its path');
            }
            if (this.awaitsRemoteOp(itemRel, uid) || this.isResolvingWithin(itemRel)) {
                return this.fullPassFor('a rename or move made here or a conflict is on its way');
            }
            if (backingOff && Date.now() < backingOff.retryAt) {
                return this.fullPassFor('it keeps failing');
            }
            if (matchesIgnorePatterns(itemRel, settings.ignorePatterns) || this.policy.hiddenBy(itemRel)?.hide === 'hidden') {
                return recorded === null ? this.nothingFor('ignored or hidden here', parentRel) : this.fullPassFor('skipped here, but recorded'); // Skipped, as in a pass
            }
            if (movedFrom !== null) {
                if (
                    this.awaitsRemoteOp(movedFrom, uid) ||
                    this.isResolvingWithin(movedFrom) ||
                    [...this.failingItems.keys()].some((failing) => isWithin(failing, movedFrom)) ||
                    this.stateDb.getItemsUnder(movedFrom).some((item) => item.syncStatus !== 'synced')
                ) {
                    return this.fullPassFor('moved or renamed, with something under way at its old path');
                }
            }
            // The exact path, so a pass started meanwhile skips it (as it does a pin's download), and the finally clears it
            this.syncingFolders.add(itemRel);
            relPath = itemRel;
            this.state = 'syncing';
            this.currentAction = `Syncing ${itemRel}`;
            if (movedFrom !== null) {
                // Its local copy moves with its records, and everything in it: nothing comes down again. One that can't
                // (its copy isn't there, something here is at the new path, ...) is left to a pass, which keeps both
                this.syncingFolders.add(movedFrom);
                try {
                    if (!(await this.followRemoteMove(uid, movedFrom, itemRel))) {
                        return this.fullPassFor('moved or renamed, and its copy here could not follow');
                    }
                } finally {
                    this.syncingFolders.delete(movedFrom);
                }
                atPath = this.stateDb.getItemByPath(itemRel);
                if (atPath?.nodeUid !== uid) {
                    return this.fullPassFor('moved or renamed, and its records did not follow');
                }
            }
            const localFullPath = this.localPath(itemRel);
            // A symbolic link here is neither: reconcileSinglePath skips it (#540)
            const st = await lstat(localFullPath).catch(() => null);
            const localInfo =
                st && (st.isDirectory() || st.isFile())
                    ? { isDirectory: st.isDirectory(), size: st.isDirectory() ? 0 : st.size, mtimeMs: st.mtimeMs, ctimeMs: st.ctimeMs }
                    : undefined;
            const remoteMap = new Map<string, NodeEntity>([[itemRel, node]]);
            const onlineOnly: OnlineOnlyFolder[] = [];
            const failed: SyncFailure[] = [];
            await this.observingLocal(async (since) => {
                await this.reconcileSinglePath(itemRel, node, localInfo, atPath ?? undefined, remoteMap, settings, since);
                // A folder new here: all of what is in it, as a pass goes into a folder it has just made
                const isLocalFolder = await lstat(localFullPath).then(
                    (s) => s.isDirectory(),
                    () => false,
                );
                if (node.type === NodeType.Folder && !atPath && isLocalFolder) {
                    await this.reconcileDirectoryIncremental(node, itemRel, remoteMap, settings, since, onlineOnly, failed);
                }
            });
            if (failed.length > 0) {
                this.loseConsistency();
                    return this.fullPassFor('it failed'); // A pass tries again what failed, and reports it
            }
            this.forgetFailure(itemRel);
            this.lastSyncAt = Date.now();
            return 'done';
        } catch (error: unknown) {
            if (error instanceof NoRoomError) {
                return 'done'; // Waits for room (see roomToDownload): a pass would find no more room
            }
            if (error instanceof ChangedWhileUploadingError) {
                return 'done'; // Uploads once it has settled again, as the watcher reports its writes (see changedAsUploaded)
            }
            this.logger.warn(`Could not sync a change in Proton Drive on its own; a full sync picks it up: ${error}`);
                return this.fullPassFor('an error');
        } finally {
            if (relPath !== null) {
                this.syncingFolders.delete(relPath);
                if (!this.reconcileRunning && this.syncingFolders.size === 0) {
                    this.currentAction = null;
                    this.state = this.stateDb.getSettings().paused ? 'paused' : 'idle';
                }
            }
        }
    }

    // The sync pass lists only the folders on this computer, and the crawl of the others runs only now and then, so a
    // change inside a folder that isn't here goes into the index at once: an item added in the cloud can then be pinned
    // at once. Only that item is looked at, as Proton Drive has it now (the SDK's cache, which the event has just brought
    // up to date), and recorded where it is, what was in it going along when it moved or was renamed: its folder is not
    // listed. A folder uploaded elsewhere sends an event for each of its thousands of files, and listing all of it for
    // each one took longer than the events took to come: this computer fell days behind Proton Drive's events, and
    // so behind the edits made elsewhere, which only they bring. Hidden folders are never looked at.
    private async indexChangeInOnlineOnlyFolder(parentUid: string, nodeUid: string): Promise<void> {
        const parent = this.index.getByUid(parentUid);
        if (
            !parent ||
            parent.relPath === '' ||
            parent.type !== 'folder' ||
            this.policy.hiddenBy(parent.relPath)?.hide === 'hidden' ||
            (await this.existsLocally(parent.relPath))
        ) {
            return;
        }
        try {
            const node = await this.sdk.getNode(nodeUid);
            if (node.trashTime) {
                this.indexWrite(() => this.index.removeSubtree(node.uid));
                return;
            }
            // Moved on since, to another folder: it is recorded there if the index has that folder, else it is only
            // taken out of this one (its next event, or the next crawl, says where it is)
            const at = node.parentUid === parentUid ? parent : node.parentUid ? this.index.getByUid(node.parentUid) : null;
            const entry = at?.type === 'folder' && !this.skipsName(node, at.relPath) ? entryFromNode(node, at.relPath) : null;
            this.indexWrite(() => {
                if (entry === null) {
                    this.index.removeSubtree(node.uid); // A Doc, a name never synced, or a folder not indexed
                } else {
                    this.index.upsert(entry);
                }
            });
            this.givenUpMoves.delete(node.uid);
        } catch (error: unknown) {
            this.logger.warn(`Could not record a change in ${parent.relPath} in the remote index: ${error}`);
        }
    }

    // Records the subtrees of folders found online-only during a pass, one after another. In the sync pass's own crawl
    // (ofPass), renames and moves asked for during the pass reach Proton Drive between two listings (see indexRemoteSubtree).
    private async crawlOnlineOnly(folders: OnlineOnlyFolder[], ofPass = false): Promise<void> {
        for (const folder of folders) {
            if (this.stateDb.getSettings().paused) {
                return;
            }
            this.currentAction = `Listing /my-files/${folder.relPath}`;
            await this.indexRemoteSubtree(folder.node, folder.relPath, { replayFirst: ofPass });
        }
    }

    // Drive changes asked for while a sync pass runs (replayAfterPass) are sent from its crawl of online-only folders,
    // before the next listing, rather than once the whole crawl is over (#235), and the changes in Proton Drive that came
    // meanwhile are synced (see yieldToChanges). Nothing of the pass is under way then: its walk is over, and no listing
    // is on its way.
    private async replayAskedDuringPass(): Promise<void> {
        await this.yieldToChanges();
    }

    // Between two folders of a sync pass's walk, or two listings of its crawl of online-only folders: the renames and
    // moves made here meanwhile are sent to Proton Drive (replayAfterPass), and the changes in Proton Drive that came
    // meanwhile (quickAfterPass) are synced each on its own, as they would be once the pass is over. A full walk of a big
    // drive takes an hour or more, which they would otherwise wait for. Nothing of the walk is under way then: the new
    // files it is still downloading or uploading are waited for first, no folder's items are being looked at (each
    // folder's are, all of them, before its subfolders are gone into), and a listing fetched ahead of it is unused once
    // anything has changed in Proton Drive (see freshListingAhead). A change that can't be synced on its own, and one of
    // an item the walk found gone from here (decided once it has walked everything, see passGone), waits for the pass to
    // be over, as before. Whether anything was done, so that the walk looks again at where the folder it goes into is.
    private async yieldToChanges(downloads?: WalkDownloads): Promise<boolean> {
        const waiting = () =>
            [...this.quickAfterPass].filter(([uid]) => !this.triedDuringWalk.has(uid) && !this.foundGoneByPass(uid));
        if (this.stopped || this.shuttingDown || (!this.replayAfterPass && waiting().length === 0)) {
            return false;
        }
        await downloads?.settled();
        if (this.replayAfterPass) {
            this.replayAfterPass = false;
            await this.runReplay();
        }
        const changes = waiting();
        if (changes.length > 0) {
            this.logger.info(`Syncing ${changes.length} change(s) in Proton Drive that came while a sync pass walks everything`);
        }
        for (const [uid, parentUid] of changes) {
            const settings = this.stateDb.getSettings();
            if (this.stopped || this.shuttingDown || settings.paused || !this.auth.isLoggedIn()) {
                break; // Left waiting, as when the pass is over
            }
            if (this.quickAfterPass.get(uid) !== parentUid || this.triedDuringWalk.has(uid) || this.foundGoneByPass(uid)) {
                continue; // Changed meanwhile: as it is now, in its turn
            }
            this.quickAfterPass.delete(uid);
            const handling = {};
            this.handlingChanges.set(handling, [uid, parentUid]);
            try {
                const outcome = await this.tracked(() => this.syncOneRemoteChange(uid, parentUid, true));
                if (outcome !== 'done' && !this.quickAfterPass.has(uid)) {
                    this.quickAfterPass.set(uid, parentUid); // Looked at again once the pass is over, as before
                    this.triedDuringWalk.add(uid);
                }
            } catch (error: unknown) {
                this.loseConsistency();
                this.catchUpPending = false;
                this.logger.warn(`Could not sync a change in Proton Drive during a pass; the next full sync picks it up: ${error}`);
            } finally {
                this.handlingChanges.delete(handling);
            }
        }
        return true;
    }

    // Whether a change in Proton Drive is of an item the sync pass under way found gone from here, or in a folder it found
    // so: what that means is decided once it has walked everything (see settleGoneDuringPass)
    private foundGoneByPass(uid: string): boolean {
        if (this.passGone === null || this.passGone.length === 0) {
            return false;
        }
        const relPath = this.stateDb.getItemByNodeUid(uid)?.localRelPath;
        return this.passGone.some((gone) => gone.remoteNode.uid === uid || (relPath !== undefined && isWithin(relPath, gone.relPath)));
    }

    // Where a folder a walk is about to go into is now, after changes went between two of its folders (see
    // yieldToChanges): where its record has it, if it is a folder here. null if it has none, or nothing is there: it is
    // then not walked, and the next pass walks everything
    private async walkedFolderNow(uid: string): Promise<string | null> {
        const record = this.stateDb.getItemByNodeUid(uid);
        const here =
            record?.type === 'folder' &&
            (await lstat(this.localPath(record.localRelPath)).then(
                (st) => st.isDirectory(),
                () => false,
            ));
        if (!here) {
            this.loseConsistency();
            return null;
        }
        return record.localRelPath;
    }

    // The files held as cut short, held from uploading until the user decides (#300), in the order they
    // were found
    listCutShort(): CutShortItem[] {
        return this.stateDb
            .listCutShort()
            .map(({ relPath, nodeUid, size, detectedAt }) => ({ relPath, existing: nodeUid !== null, size, detectedAt }));
    }

    // Upload this version (#300): each file held as cut short is let go of and looked at as any change, which uploads it
    // as it is once it has settled: a new revision of its item, or a new file (a change in Proton Drive since is a
    // conflict, as ever, never uploaded over). Answers once each is let go of, not waiting for the uploads. A path that
    // isn't held is skipped.
    async uploadCutShort(paths: string[]): Promise<void> {
        for (const relPath of paths) {
            const rel = drivePathOrNull(relPath);
            if (rel === null || !this.stateDb.getCutShort(rel)) {
                continue;
            }
            this.stateDb.dropCutShort(rel);
            void this.lookAgain(rel);
        }
    }

    // Put back the Proton Drive version (#300) of each file held as cut short (see putBackNow), one after another.
    // Refused before anything is done: with EINVAL, a file Proton Drive has no version of (a new file, or one an earlier
    // put back kept), which only uploading can let go of; with EIO, while the files move or the account isn't checked. A
    // path that isn't held is skipped.
    async putBackCutShort(paths: string[]): Promise<void> {
        this.catchUpPending = false; // What it does is left to a walk, not to a catch-up from the events
        this.refuseWhileHeld();
        this.refuseWhileFilesGone();
        const held: string[] = [];
        for (const relPath of paths) {
            const rel = drivePathOrNull(relPath);
            const hold = rel === null ? null : this.stateDb.getCutShort(rel);
            if (rel === null || hold === null) {
                continue;
            }
            if (hold.nodeUid === null) {
                throw new DriveOpError('EINVAL', `Proton Drive has no version of ${rel} to put back: it can only be uploaded`);
            }
            held.push(rel);
        }
        await this.tracked(async () => {
            for (const rel of held) {
                await this.inAvailabilityRun(async () => {
                    this.refuseWhileHeld(); // again: a move of the files may have begun while it waited
                    await this.putBackNow(rel, 'asked');
                }, 'a put back');
            }
        });
    }

    // Puts back Proton Drive's version of a file held as cut short (#300), in its turn on availabilityRun: the file is
    // kept beside its path, held there as a new file, under the name a conflict copy would have with "not fully written"
    // in place of "conflict" (formatNotFullyWrittenName, with -<n> while that is taken), and its path is left online-only:
    // listed as Proton Drive has it, downloaded when opened. Nothing is downloaded now (the disk is nearly full) or
    // uploaded, and nothing in Proton Drive is touched. The path's record and edit baseline go, so the file gone from it
    // never reads as a delete; a conflict waiting there is over, both versions kept. Records before files: the record
    // goes, and the copy's hold is written, before the file moves, and the path's own hold goes once it has; a file that
    // can't be moved keeps its record and its hold. Answers where the file went, or null when it was no longer held, or
    // gone.
    private async putBackNow(rel: string, why: 'asked' | 'changed in Proton Drive'): Promise<string | null> {
        const hold = this.stateDb.getCutShort(rel);
        const root = this.localRoot();
        if (findSymlinkInPath(root, rel) !== null) {
            return null; // Nothing is put back through a link (#540)
        }
        const fullPath = localPathIn(root, rel);
        if (!hold || !lstatSync(fullPath, { throwIfNoEntry: false })?.isFile()) {
            return null;
        }
        const when = new Date();
        const copyRel = await this.whileRemoving(async (records) => {
            for (let n = 0; n <= 10; n++) {
                const candidate = joinRel(parentOf(rel), formatNotFullyWrittenName(path.posix.basename(rel), when, undefined, n));
                if (
                    this.localItemExists(candidate) ||
                    this.index.getByPath(candidate) !== null ||
                    this.stateDb.getItemByPath(candidate) ||
                    this.stateDb.getCutShort(candidate) !== null
                ) {
                    continue;
                }
                this.watcher.suppressPath(rel);
                this.watcher.suppressPath(candidate);
                this.stateDb.connection.transaction(() => {
                    records.drop(rel);
                    this.stateDb.holdCutShort({ ...hold, relPath: candidate, nodeUid: null });
                })();
                let moved = false;
                let failure: unknown = null;
                try {
                    moved = moveWithoutReplacing(fullPath, localPathIn(root, candidate));
                } catch (error: unknown) {
                    failure = error;
                }
                if (!moved) {
                    this.stateDb.dropCutShort(candidate);
                    if (failure === null) {
                        continue; // Taken since the look: the next name
                    }
                    await records.putBack([rel]);
                    throw failure;
                }
                this.stateDb.connection.transaction(() => {
                    this.stateDb.dropEditBaselines(rel);
                    this.stateDb.dropCutShort(rel);
                    for (const conflict of this.unresolvedConflictsAt(rel)) {
                        this.stateDb.markConflictResolved(conflict.id, 'keep-both', candidate);
                    }
                })();
                return candidate;
            }
            await records.putBack([rel]);
            return null;
        });
        if (copyRel === null) {
            throw new Error(`No free name beside ${rel} to keep it under: nothing was changed`);
        }
        this.forgetSettling(rel);
        this.keepBothCopies.delete(rel);
        this.stateDb.logActivity({
            action: 'sync',
            localRelPath: rel,
            details:
                why === 'asked'
                    ? `Put back the Proton Drive version; the file that wasn't fully written is kept as ${copyRel}`
                    : `Changed in Proton Drive while it waited: that version is back, and the file that wasn't fully written is kept as ${copyRel}`,
        });
        return copyRel;
    }

    // Whether Proton Drive changed a file held as cut short (#300) since what the file is an edit of (its record, or its
    // edit baseline), or has another node at its path: then its version is put back (see putBackNow), rather than the two
    // made a conflict. A new file (neither) is an edit of nothing: never.
    private cloudMovedOnFromHeld(relPath: string, remoteNode: NodeEntity, dbRecord: SyncedItemRecord | undefined): boolean {
        const now = (sizeIfUnclaimed: number): CloudVersion => ({
            sha1: remoteNode.activeRevision?.claimedDigests?.sha1 ?? null,
            mtimeMs: (remoteNode.activeRevision?.claimedModificationTime ?? remoteNode.modificationTime).getTime(),
            size: getClaimedSize(remoteNode) ?? sizeIfUnclaimed,
        });
        if (dbRecord) {
            return (
                dbRecord.nodeUid !== remoteNode.uid ||
                (cloudChangedSince({ sha1: dbRecord.remoteSha1, mtimeMs: dbRecord.remoteMtimeMs, size: dbRecord.size }, now(dbRecord.size)) &&
                    !this.recentOwnChanges.isLateVersion(remoteNode.uid, now(dbRecord.size))) // A late answer is no move on
            );
        }
        const edit = this.stateDb.getEditBaseline(relPath);
        return edit !== null && (edit.nodeUid !== remoteNode.uid || cloudChangedSince(edit, now(0)));
    }

    // Keep Local and Keep Both upload what is here (#300): refused, before anything is done, for a file held as cut short
    // (which waits for the user's own choice about it: Upload this version, or Put back)
    private refuseUploadOfHeld(relPath: string): void {
        if (this.stateDb.getCutShort(relPath)) {
            throw new ConflictRefusedError(
                409,
                `${relPath} wasn't fully written (your computer's disk was nearly full): choose Upload this version or Put back first`,
            );
        }
    }

    // Drive changes and availability changes made while the files move would touch a half-moved tree
    private refuseWhileHeld(): void {
        if (this.holding()) {
            throw new DriveOpError('EIO', BUSY_MOVING);
        }
        this.refuseForAnotherAccount();
    }

    // Whether the records are of the account signed in to (its My files root): remembered on the first pass, and checked
    // at every pass after. Records of another (signed out of, and another signed in to) are never acted on: their nodes
    // aren't in this account, which would read as cloud deletes of the files here, or upload them under the old
    // structure (#35). The user chooses (startFreshForThisAccount, or signing back in to that account)
    private recordsAreOf(rootUid: string): boolean {
        const recorded = this.stateDb.getMeta(ACCOUNT_ROOT);
        if (recorded === null) {
            // Records from before this was remembered: this account's only if what they say is at the top is in its root
            const top = this.stateDb.getAllItems().filter((item) => !item.localRelPath.includes('/') && item.parentNodeUid !== null);
            if (top.length === 0 || top.some((item) => item.parentNodeUid === rootUid)) {
                this.stateDb.setMeta(ACCOUNT_ROOT, rootUid);
                this.accountMatches();
                return true;
            }
        } else if (recorded === rootUid) {
            this.accountMatches();
            return true;
        }
        if (!this.accountMismatch) {
            this.logger.warn('Signed in to a different Proton account than this computer synced with: not syncing until the user chooses');
        }
        this.accountMismatch = { message: ACCOUNT_MISMATCH_MESSAGE };
        this.stateDb.setMeta(ACCOUNT_MISMATCH, '1');
        this.state = 'error'; // however it was found (a pass, a change, the journal): the status says so
        this.lastError = ACCOUNT_MISMATCH_MESSAGE;
        return false;
    }

    private accountMatches(): void {
        if (this.accountMismatch && this.lastError === this.accountMismatch.message) {
            this.lastError = null;
        }
        this.accountMismatch = null;
        if (this.stateDb.getMeta(ACCOUNT_MISMATCH) !== null) {
            this.stateDb.deleteMeta(ACCOUNT_MISMATCH);
        }
    }

    // What is known of the account signed in to is dropped (its root, whether it was checked, a mismatch found), and a
    // lookup still running is kept from filling it in (see accountGeneration)
    private forgetAccount(): void {
        this.accountGeneration += 1;
        this.rootNode = null;
        this.accountVerified = false;
        if (this.accountMismatch) {
            if (this.lastError === this.accountMismatch.message) this.lastError = null; // said again, if it still holds
            this.accountMismatch = null;
        }
    }

    // Whether the account signed in to is checked to be the records': at once when it was since the engine started, or
    // by looking up its root now; false when that can't be told (offline), so nothing acts on unchecked records (#35)
    private async verifyAccount(): Promise<boolean> {
        if (this.accountMismatch) return false;
        if (this.accountVerified) return true;
        const generation = this.accountGeneration;
        const root = await this.getRootFolder().catch(() => null);
        if (root === null || generation !== this.accountGeneration || !this.recordsAreOf(root.uid)) return false;
        this.accountVerified = true;
        return true;
    }

    private refuseForAnotherAccount(): void {
        if (this.accountMismatch) {
            throw new DriveOpError('EIO', this.accountMismatch.message);
        }
    }

    // For what changes the records or the files they are of at once (availability, the files-missing choices, a
    // resolution by hand): refused until the account is checked to be the records', looking it up now if need be (#35)
    private async refuseUntilAccountChecked(): Promise<void> {
        if (!(await this.verifyAccount())) {
            throw new DriveOpError('EIO', this.accountMismatch?.message ?? ACCOUNT_NOT_CHECKED);
        }
    }

    // Start fresh with the account signed in to: the records, index, availability, journal, conflicts and edit baselines
    // of the other account go, and the files on this computer stay, to be synced to this account as new files (a fresh
    // install's first sync). Nothing is deleted or trashed, here or in either account (#35)
    async startFreshForThisAccount(): Promise<void> {
        if (this.holding()) {
            throw new Error(BUSY_MOVING);
        }
        if (!this.accountMismatch) {
            throw new Error('The files on this computer are synced with the same Proton account: there is nothing to start fresh from');
        }
        const generation = this.accountGeneration;
        const root = await this.getRootFolder();
        const changedMeanwhile = () => generation !== this.accountGeneration || !this.accountMismatch || this.holding();
        if (changedMeanwhile()) {
            throw new Error('Signed out, or the files began to move, meanwhile: nothing was changed');
        }
        // Checked against the account signed in to now, never only by what is remembered: a mismatch kept from before
        // (see ACCOUNT_MISMATCH) may be over, signed back in to the records' account, and starting fresh then would
        // drop their records and the renames and moves still to be sent
        if (this.recordsAreOf(root.uid)) {
            this.accountVerified = true;
            throw new Error('The files on this computer are synced with the same Proton account: there is nothing to start fresh from');
        }
        await this.inAvailabilityRun(async () => {
            if (changedMeanwhile()) {
                throw new Error('Signed out, or the files began to move, meanwhile: nothing was changed');
            }
            this.stateDb.connection.transaction(() => {
                for (const table of ['synced_items', 'conflicts', 'drive_edit_baselines', 'remote_nodes', 'remote_ops', 'availability']) {
                    this.stateDb.connection.run(`DELETE FROM ${table}`);
                }
                // Files cut short (#300) stay held, as new files: the nodes they were edits of are the other account's,
                // and what is here is still only part of them
                this.stateDb.connection.run('UPDATE cut_short_files SET nodeUid = NULL');
                this.stateDb.setMeta(PIN_ROOT_ON_FIRST_SYNC, '1'); // syncs everything, as a fresh install does
                this.stateDb.setMeta(ACCOUNT_ROOT, root.uid);
                this.stateDb.deleteMeta(ACCOUNT_MISMATCH);
            })();
            this.keepBothCopies.clear(); // the index, journal and policy are read from their tables: nothing else to drop
            this.pendingUploads.clear();
            this.givenUpMoves.clear();
        }, 'a fresh start');
        this.accountMismatch = null;
        this.accountVerified = true;
        this.lastError = null;
        this.state = 'idle';
        this.stateDb.logActivity({
            action: 'auth',
            localRelPath: '/',
            details: 'Started fresh with this Proton account: the files on this computer sync to it as new files',
        });
    }

    // A hold of a file cut short (#300) whose file has gone (deleted outside the drive, say, or moved there) holds nothing
    // any more: a file put there later is another. Not one missing after a hold of the files, until a pass has looked at
    // what is missing (see heldBack): it may yet come back. Takes its turn on availabilityRun, as Put back does.
    private dropStaleCutShort(): void {
        this.stateDb.dropStaleCutShort((rel) => this.heldBack(rel) || this.localFileExists(rel));
    }

    // Whether a path of the local root is a file. Any failure to look counts as not, as does a path that could lead
    // outside the local root (#536)
    private localFileExists(relPath: string): boolean {
        try {
            return lstatSync(this.localPath(relPath), { throwIfNoEntry: false })?.isFile() === true;
        } catch {
            return false;
        }
    }

    // A baseline whose file has gone (deleted outside the drive, say) stands for nothing any more: a file put there later
    // is a new one. Takes its turn on availabilityRun, so it never races truncateItem.
    private dropStaleEditBaselines(): void {
        for (const baseline of this.stateDb.listEditBaselines()) {
            if (!isSafeRelPath(baseline.relPath) || !this.localItemExists(baseline.relPath)) {
                this.stateDb.dropEditBaselines(baseline.relPath);
            }
        }
    }

    // Nodes skipped for a name that can't be one on this computer, already said (see skipsName)
    private readonly unsafeNamesTold = new Set<string>();
    // Symbolic links skipped, already said, and whether those past MAX_SYMLINKS_TOLD were (see noteSkippedSymlink)
    private readonly skippedSymlinksTold = new Set<string>();
    private skippedSymlinksOverflowTold = false;
    // How many links' records were dropped and said in the log (see dropRecordsAtLink)
    private linkRecordsDropsTold = 0;
    // Whether the records' paths were looked at for links since this engine was made (see dropRecordsAtLinks)
    private linksLookedAt = false;
    // The ignore patterns (as JSON) whose paths' records were last dropped (see dropIgnoredRecords)
    private ignoredRecordsDroppedFor: string | null = null;

    // What the file manager shows on a folder and each of its children, in a fixed number of queries (see
    // AvailabilityPolicy.childStates): the availability, and a transfer under way, an error or a conflict at the item or
    // anywhere below it, as recorded. A child that is a local item matching an ignore pattern gets null (no emblem); one not in Proton
    // Drive yet is waiting to upload (syncing). Hidden items are left out, as the drive leaves them out. A symbolic link
    // gets null too, whatever Proton Drive has at its name: it isn't synced (#540, #586). Null when the path isn't a
    // folder of the drive, or is a link or under one, or while the files are moving.
    itemStates(relPath: string): FolderStates | null {
        let rel: string;
        try {
            rel = normalizeDrivePath(relPath);
        } catch {
            return null;
        }
        if (this.holding()) {
            return null;
        }
        const ignorePatterns = this.stateDb.getSettings().ignorePatterns;
        if (rel !== '' && (matchesIgnorePatterns(rel, ignorePatterns) || this.policy.hiddenBy(rel) !== null)) {
            return null;
        }
        try {
            if (this.symlinkIn(rel) !== null) {
                return null;
            }
        } catch {
            return null;
        }
        const local = this.localChildren(rel);
        const localNames = local?.names ?? null;
        const links = local?.links ?? new Set<string>();
        const folder = this.liveIndexEntry(rel);
        if (!folder || folder.type !== 'folder') {
            // A folder made here and not uploaded yet: everything in it waits to upload, but what was cut short (#300)
            if (localNames === null || folder) {
                return null;
            }
            const held = this.transfersBelow(rel);
            const children: Record<string, ItemState | null> = {};
            let below: Transfer = 'syncing';
            for (const name of localNames) {
                children[name] = this.localOnlyState(childRel(rel, name), ignorePatterns, held.get(name));
                below = worseTransfer(below, children[name]?.transfer ?? null);
            }
            return { self: { availability: 'downloaded', transfer: below }, children };
        }

        const availability = this.policy.childStates(rel);
        const transfers = this.transfersBelow(rel);
        const latest = new Map(this.latestOpPerNode().map((op) => [op.nodeUid, op]));
        const children: Record<string, ItemState | null> = {};
        for (const child of this.index.listChildren(rel)) {
            const state = availability.get(child.name);
            if (
                remoteNameProblem(child.name) !== null ||
                takesAway(latest.get(child.uid), child) ||
                matchesIgnorePatterns(child.relPath, ignorePatterns) ||
                state === undefined ||
                state === 'hidden' ||
                state === 'hiding'
            ) {
                continue;
            }
            // A link here at its name isn't that item, however Proton Drive's is kept: no state (#586)
            children[child.name] = links.has(child.name) ? null : { availability: state, transfer: transfers.get(child.name) ?? null };
        }
        for (const name of localNames ?? []) {
            if (!(name in children) && !availability.has(name)) {
                // Local-only item waiting to upload (syncing), or worse if cut short (#300); pending uploads seen by
                // the watcher or a sync pass also roll up to ancestor folders via transfersBelow (#53)
                children[name] = this.localOnlyState(childRel(rel, name), ignorePatterns, transfers.get(name));
            }
        }
        let below: Transfer = this.pendingUploads.has(rel) || this.hasActiveTransferAt(rel) ? 'syncing' : null;
        for (const transfer of transfers.values()) {
            below = worseTransfer(below, transfer);
        }
        const selfState = this.policy.stateOf(rel);
        const self =
            rel === '' || selfState === 'hidden' || selfState === 'hiding' ? null : { availability: selfState, transfer: below };
        return { self, children };
    }

    // The local changes waiting to reach Proton Drive (the first `limit` by path), each with what its record says, and
    // what the engine is busy with meanwhile: what `proton_drive status --pending` shows, so that a change that never
    // uploads says which it is and why
    pendingDetails(limit = 200): {
        total: number;
        busyWith: string | null;
        items: Array<{ path: string; status: string | null; lastError: string | null }>;
    } {
        const items = [...this.pendingUploads]
            .sort()
            .slice(0, limit)
            .map((relPath) => {
                const record = this.stateDb.getItemByPath(relPath);
                return { path: relPath, status: record?.syncStatus ?? null, lastError: record?.lastError ?? null };
            });
        return { total: this.pendingUploads.size, busyWith: this.currentAction, items };
    }

    private markPendingUpload(relPath: string): void {
        if (!relPath || this.pendingUploads.has(relPath)) {
            return;
        }
        this.pendingUploads.add(relPath);
        this.stateEvents.touch(relPath);
    }

    private clearPendingUpload(relPath: string): void {
        if (this.pendingUploads.delete(relPath)) {
            this.stateEvents.touch(relPath);
        }
    }

    private clearPendingUploadsWithin(relPath: string): void {
        let cleared = false;
        for (const p of [...this.pendingUploads]) {
            if (relPath === '' || isWithin(p, relPath)) {
                this.pendingUploads.delete(p);
                cleared = true;
            }
        }
        if (cleared) {
            this.stateEvents.touchSubtree(relPath);
        }
    }

    private clearMissingPendingUploadsWithin(relPath: string): void {
        let cleared = false;
        for (const p of [...this.pendingUploads]) {
            if ((relPath === '' || isWithin(p, relPath)) && (!isSafeRelPath(p) || !this.localItemExists(p))) {
                this.pendingUploads.delete(p);
                cleared = true;
            }
        }
        if (cleared) {
            this.stateEvents.touchSubtree(relPath);
        }
    }

    private movePendingUploads(fromRel: string, toRel: string): void {
        const moved: string[] = [];
        let changed = false;
        for (const rel of [...this.pendingUploads]) {
            if (isSameOrUnder(rel, toRel)) {
                this.pendingUploads.delete(rel);
                changed = true;
            } else if (isSameOrUnder(rel, fromRel)) {
                this.pendingUploads.delete(rel);
                moved.push(toRel + rel.slice(fromRel.length));
                changed = true;
            }
        }
        for (const rel of moved) {
            this.pendingUploads.add(rel);
        }
        if (changed) {
            this.stateEvents.touchSubtree(fromRel);
            this.stateEvents.touchSubtree(toRel);
        }
    }

    private hasActiveTransferAt(relPath: string): boolean {
        if (!relPath) {
            return false;
        }
        for (const transfer of this.activeTransfers.values()) {
            if (transfer.relPath === relPath) {
                return true;
            }
        }
        return false;
    }

    // Notes a local path reported by the watcher as pending upload (or clears it if deleted, ignored, hidden, cut short,
    // or already synced unchanged) before it waits for a localChangeSlots turn (#53).
    private noteLocalChangePending(relPath: string): void {
        const settings = this.stateDb.getSettings();
        if (
            !relPath ||
            matchesIgnorePatterns(relPath, settings.ignorePatterns) ||
            this.policy.hiddenBy(relPath)?.hide === 'hidden'
        ) {
            this.clearPendingUpload(relPath);
            return;
        }
        let st: Stats | undefined;
        try {
            if (this.symlinkIn(relPath) !== null) {
                this.clearPendingUpload(relPath); // Never uploaded (#540)
                return;
            }
            st = lstatSync(this.localPath(relPath), { throwIfNoEntry: false });
        } catch {
            this.clearPendingUploadsWithin(relPath);
            return;
        }
        if (!st) {
            this.clearPendingUploadsWithin(relPath);
            return;
        }
        if (st.isDirectory()) {
            if (!this.liveIndexEntry(relPath)) {
                this.markPendingUpload(relPath);
            }
            return;
        }
        if (!st.isFile() || this.stateDb.getCutShort(relPath)) {
            this.clearPendingUpload(relPath);
            return;
        }
        const dbRecord = this.stateDb.getItemByPath(relPath);
        const unchanged =
            dbRecord?.type === 'file' &&
            dbRecord.syncStatus === 'synced' &&
            !changedSinceRecord(st, dbRecord) &&
            notWrittenSince(st, dbRecord);
        if (unchanged) {
            this.clearPendingUpload(relPath);
        } else {
            this.markPendingUpload(relPath);
        }
    }

    // The same, with which of them are symbolic links
    private localChildren(rel: string): { names: string[]; links: Set<string> } | null {
        try {
            if (this.symlinkIn(rel) !== null) {
                return null;
            }
            const folder = this.localPath(rel);
            const names: string[] = [];
            const links = new Set<string>();
            for (const entry of readdirSync(folder, { withFileTypes: true })) {
                if (isEngineTempName(entry.name)) {
                    continue;
                }
                names.push(entry.name);
                if (isSymlinkEntry(folder, entry)) {
                    links.add(entry.name);
                }
            }
            return { names, links };
        } catch {
            return null;
        }
    }

    // An item here only, as it waits to upload (syncing), or worse as recorded at or below it (below: see transfersBelow).
    // A symbolic link isn't synced and gets no state (#540).
    private localOnlyState(rel: string, ignorePatterns: string[], below: Transfer = null): ItemState | null {
        if (matchesIgnorePatterns(rel, ignorePatterns)) {
            return null;
        }
        try {
            if (this.symlinkIn(rel) !== null) {
                return null;
            }
        } catch {
            return null;
        }
        return { availability: 'downloaded', transfer: worseTransfer('syncing', below) };
    }

    // The worst transfer at or below each child of a folder, by the child's name: uploads and downloads under way,
    // pending local uploads (#53), errors and files held as cut short (#300), and unresolved conflicts
    private transfersBelow(folderRel: string): Map<string, Transfer> {
        const prefix = folderRel === '' ? '' : `${folderRel}/`;
        const below = (column: string) => (folderRel === '' ? `${column} != ''` : `(${column} >= $lo AND ${column} < $hi)`);
        const params = { $prefix: prefix, ...(folderRel === '' ? {} : { $lo: prefix, $hi: `${folderRel}0` }) };
        const firstSegment = (column: string) =>
            `CASE WHEN instr(substr(${column}, length($prefix) + 1), '/') > 0
                  THEN substr(substr(${column}, length($prefix) + 1), 1, instr(substr(${column}, length($prefix) + 1), '/') - 1)
                  ELSE substr(${column}, length($prefix) + 1) END`;
        const rows = this.stateDb.connection
            .query(
                `SELECT ${firstSegment('localRelPath')} AS name,
                        CASE WHEN syncStatus = 'error' THEN 'error' ELSE 'syncing' END AS transfer
                   FROM synced_items
                  WHERE syncStatus IN ('uploading', 'downloading', 'error') AND ${below('localRelPath')}
                 UNION ALL
                 SELECT ${firstSegment('localRelPath')} AS name, 'conflict' AS transfer
                   FROM conflicts WHERE resolved = 0 AND ${below('localRelPath')}
                 UNION ALL
                 SELECT ${firstSegment('relPath')} AS name, 'error' AS transfer
                   FROM cut_short_files WHERE ${below('relPath')}`,
            )
            .all(params) as { name: string; transfer: Exclude<Transfer, null> }[];
        const out = new Map<string, Transfer>();
        for (const row of rows) {
            out.set(row.name, worseTransfer(out.get(row.name) ?? null, row.transfer));
        }
        const ignorePatterns = this.stateDb.getSettings().ignorePatterns;
        const markSyncing = (relPath: string) => {
            if (!relPath || relPath === folderRel || !relPath.startsWith(prefix)) {
                return;
            }
            if (matchesIgnorePatterns(relPath, ignorePatterns) || this.policy.hiddenBy(relPath)?.hide === 'hidden') {
                return;
            }
            const name = relPath.slice(prefix.length).split('/')[0]!;
            out.set(name, worseTransfer(out.get(name) ?? null, 'syncing'));
        };
        for (const transfer of this.activeTransfers.values()) {
            markSyncing(transfer.relPath);
        }
        for (const pending of this.pendingUploads) {
            markSyncing(pending);
        }
        return out;
    }

    // Sends the journalled renames, moves and deletes to Proton Drive, in the order they were made (spec §5.2). A network
    // or server error leaves the operation pending and stops until the next time; nothing runs while paused. It never runs
    // alongside a sync pass's walk or one of its listings, which it would make out of date: asked during a pass, it runs
    // once the walk is over, between two listings of the pass's crawl of online-only folders (see indexRemoteSubtree), or
    // once the pass is over when it has no crawl or the crawl is done (#235).
    async replayRemoteOps(): Promise<void> {
        if (this.reconcileRunning) {
            this.replayAfterPass = true;
            return;
        }
        await this.runReplay();
    }

    private runReplay(): Promise<void> {
        if (this.holding()) {
            return Promise.resolve(); // Sent after the move, by the pass at start()
        }
        if (this.accountMismatch) {
            return Promise.resolve(); // Its changes are for the other account's nodes: never sent to this one (#35)
        }
        if (this.replayRun) {
            this.replayAgain = true; // What was journalled meanwhile goes too
            return this.replayRun;
        }
        const run = (async () => {
            try {
                if (!(await this.verifyAccount())) {
                    return; // Never sent before the account is checked to be the records' (#35): the next pass sends it
                }
                do {
                    this.replayAgain = false;
                    await this.replayPending();
                } while (this.replayAgain);
            } catch (error: unknown) {
                this.logger.warn(`Could not send renames and moves made here to Proton Drive; trying again later: ${error}`);
            } finally {
                this.replayRun = null;
            }
        })();
        this.replayRun = run;
        return run;
    }

    private async replayPending(): Promise<void> {
        this.recoverLocalMove();
        let previousId = -1;
        let runsLeft = 0;
        for (;;) {
            if (this.stateDb.getSettings().paused || !this.auth.isLoggedIn()) {
                return;
            }
            const op = this.journal.pending()[0];
            if (!op) {
                return;
            }
            // Every step settles its operation, stops, or asks to run it again (a few times at most): one coming back
            // otherwise would be a bug, never a reason to loop
            if (op.id === previousId) {
                if (runsLeft === 0) {
                    return;
                }
                runsLeft -= 1;
            } else {
                runsLeft = 3;
            }
            previousId = op.id;
            const { retryAfter } = this.journal.failures(op.id);
            if (retryAfter !== null && Date.now() < retryAfter) {
                return; // Backing off (see replayFailed): everything after it waits, keeping the order
            }
            const next = op.kind === 'trash' ? await this.replayTrash(op) : await this.replayMove(op);
            if (next === 'stop') {
                return;
            }
            if (next !== 'again') {
                runsLeft = 0;
            }
        }
    }

    // The identity (see localIdentityOf) of the item at a path, when it is of the kind given; null otherwise, or when it
    // can't be told
    private localIdentityAt(relPath: string, type: 'file' | 'folder'): string | null {
        try {
            const st = lstatSync(this.localPath(relPath), { throwIfNoEntry: false });
            return st && (type === 'folder' ? st.isDirectory() : st.isFile()) ? localIdentityOf(st) : null;
        } catch {
            return null;
        }
    }

    // Whether nothing is at a path here. A path that can't be looked at for another reason, or that could lead outside
    // the local root (#536), doesn't count as empty: nothing is ever taken for moved away from it.
    private nothingAt(relPath: string): boolean {
        try {
            return lstatSync(this.localPath(relPath), { throwIfNoEntry: false }) === undefined;
        } catch (error: unknown) {
            return (error as NodeJS.ErrnoException).code === 'ENOTDIR';
        }
    }

    // Where the record is of the recorded item that the unrecorded one at relPath is: the one record last seen with its
    // identity, of its kind, with nothing left at its path. Null when there is none, or more than one (as hard links of
    // one file can leave), which tells nothing.
    private movedFrom(relPath: string, st: Stats): string | null {
        const identity = localIdentityOf(st);
        if (identity === null) {
            return null;
        }
        const type = st.isDirectory() ? 'folder' : 'file';
        const gone = this.stateDb
            .getItemsByIdentity(identity)
            .filter((record) => record.localRelPath !== relPath && record.type === type && this.nothingAt(record.localRelPath));
        return gone.length === 1 ? gone[0]!.localRelPath : null;
    }

    // The move that the unrecorded item at relPath came here by: from where its record is, or, when the folder it is in is
    // a recorded folder moved here too (the items in a folder keep their names as it moves), the move of that folder, as
    // high up as that goes. Null when it came by none.
    private localMoveTo(relPath: string, st: Stats): { from: string; to: string } | null {
        const from = this.movedFrom(relPath, st);
        if (from === null) {
            return null;
        }
        let move = { from, to: relPath };
        for (;;) {
            const fromParent = parentOf(move.from);
            const toParent = parentOf(move.to);
            if (fromParent === '' || toParent === '' || fromParent === toParent || this.stateDb.getItemByPath(toParent) !== null) {
                return move;
            }
            let parent: Stats | undefined;
            try {
                parent = lstatSync(this.localPath(toParent), { throwIfNoEntry: false });
            } catch {
                return move;
            }
            if (!parent?.isDirectory() || this.movedFrom(toParent, parent) !== fromParent) {
                return move;
            }
            move = { from: fromParent, to: toParent };
        }
    }

    // The unrecorded item at relPath (reported by the watcher, or found by a pass) is a recorded one the user moved or
    // renamed here within the sync folder: followed as a move (see adoptLocalMove). Says whether it was.
    private async followLocalMoveTo(relPath: string, st: Stats): Promise<boolean> {
        if ((!st.isFile() && !st.isDirectory()) || this.stateDb.getItemByPath(relPath) !== null) {
            return false;
        }
        const move = this.localMoveTo(relPath, st);
        return move !== null && (await this.adoptLocalMove(move.from, move.to));
    }

    // The recorded item at relPath is gone from here. If the user moved it, or the recorded folder it was in, elsewhere in
    // the sync folder, that is followed as a move (see adoptLocalMove), and it says so. Where they went is looked for
    // after it was seen gone: a rename is done at once, so it is there by then. Items moved out of it before it went are
    // followed too, so that its trash doesn't take them along; it is still gone (false). `found` is a look already taken
    // after it was seen gone (see unrecordedByIdentity). `reported`: when its going was reported (see
    // handleLocalFileChange), so that a look started since answers it.
    private async followLocalMoveFrom(relPath: string, found?: Map<string, string[]>, reported?: number): Promise<boolean> {
        // It and every recorded folder above it that is gone too, topmost first
        const chain: string[] = [];
        for (let p = relPath; p !== '' && this.stateDb.getItemByPath(p) !== null && this.nothingAt(p); p = parentOf(p)) {
            chain.unshift(p);
        }
        if (chain.length === 0) {
            return false;
        }
        const top = chain[0]!;
        if (!this.stateDb.hasIdentityUnder(top)) {
            return false; // Recorded before items were known by their identity: nothing to look for
        }
        const places = found ?? (await this.unrecordedByIdentity(this.movedSince(top), reported));
        for (const from of chain) {
            const identity = this.stateDb.getItemByPath(from)?.localIdentity;
            const at = identity ? (places.get(identity) ?? []) : [];
            if (at.length === 1 && (await this.adoptLocalMove(from, at[0]!))) {
                return true;
            }
        }
        // Moved out of it before it went: found by what is where they may have gone (far fewer than what can be under
        // it), topmost first, each with what is in it
        const movedOut: Array<{ from: string; to: string }> = [];
        for (const [identity, at] of places) {
            if (at.length !== 1) {
                continue;
            }
            for (const record of this.stateDb.getItemsByIdentity(identity)) {
                if (isWithin(record.localRelPath, top) && record.localRelPath !== top && !chain.includes(record.localRelPath)) {
                    movedOut.push({ from: record.localRelPath, to: at[0]! });
                }
            }
        }
        movedOut.sort((a, b) => (a.from < b.from ? -1 : a.from > b.from ? 1 : 0));
        const followed: string[] = [];
        for (const move of movedOut) {
            if (!followed.some((f) => isSameOrUnder(move.from, f)) && (await this.adoptLocalMove(move.from, move.to))) {
                followed.push(move.from);
            }
        }
        return false;
    }

    // Since when (by the system clock) an item gone from under the folder holding `top` may have been moved: a while
    // before that folder last changed, which a move out of it did. Any time at all when that can't be told.
    private movedSince(top: string): number {
        try {
            const parent = lstatSync(this.localPath(parentOf(top)), { throwIfNoEntry: false });
            return parent ? parent.ctimeMs - LOCAL_MOVE_LOOKBACK_MS : 0;
        } catch {
            return 0;
        }
    }

    // The unrecorded items of the sync folder by their identity (see localIdentityOf): where recorded items gone from their
    // paths may have been moved to. Only the recorded folders changed since `since` are read (by ctime: a move into a
    // folder changes it, and nothing can set it back), each with every unrecorded folder in it, whatever its age: a
    // moved item is in one of those, unless in an unrecorded folder held by a recorded one unchanged since (one never
    // synced, as while paused), which the next pass, reading everything, finds. Ignored and hidden items, symbolic links
    // and the engine's own temporary files are never synced, so never where anything was moved to. Taken anew for each who
    // asks, after it was asked for; askers before it starts share it. A deletion the watcher reported (`reported`, see
    // handleLocalFileChange) is answered by the last look that started after that report, from a cutoff no later than
    // its own: the move came before the report, so that look saw where it went (whoever takes a move from it checks the
    // item is still there, see adoptLocalMove). So a burst of deletions reported at once, as `rm -r` makes, takes one look.
    private unrecordedByIdentity(since: number, reported?: number): Promise<Map<string, string[]>> {
        const last = this.lastIdentityScan;
        if (reported !== undefined && last !== null && last.startedAt >= reported && last.since <= since) {
            return last.result;
        }
        const waiting = this.identityScan;
        if (waiting && !waiting.started) {
            waiting.since = Math.min(waiting.since, since);
            return waiting.result;
        }
        const scan: { since: number; started: boolean; result: Promise<Map<string, string[]>> } = {
            since,
            started: false,
            result: Promise.resolve(new Map()),
        };
        scan.result = (async () => {
            await new Promise((resolve) => setImmediate(resolve));
            scan.started = true;
            if (this.identityScan === scan) {
                this.identityScan = null;
            }
            const reading = this.readUnrecordedItems(scan.since);
            this.lastIdentityScan = { startedAt: this.localReports, since: scan.since, result: reading };
            return reading;
        })();
        this.identityScan = scan;
        return scan.result;
    }

    private async readUnrecordedItems(since: number): Promise<Map<string, string[]>> {
        const found = new Map<string, string[]>();
        const ignorePatterns = this.stateDb.getSettings().ignorePatterns;
        const read = new Set<string>();
        const readFolder = async (rel: string, changed: boolean): Promise<void> => {
            if (read.has(rel)) {
                return;
            }
            read.add(rel);
            let full: string;
            try {
                full = this.localPath(rel);
            } catch {
                return;
            }
            if (!changed) {
                let st: Stats | undefined;
                try {
                    st = lstatSync(full, { throwIfNoEntry: false }); // one per recorded folder: a stat each, no wait each
                } catch {
                    return;
                }
                if (!st?.isDirectory() || st.ctimeMs < since) {
                    return;
                }
            }
            const prefix = rel === '' ? '' : `${rel}/`;
            const recorded = new Set(this.stateDb.getChildPaths(rel).map((p) => p.slice(prefix.length)));
            const names = await readdir(full).catch(() => [] as string[]);
            for (const name of names) {
                if (recorded.has(name) || isEngineTempName(name)) {
                    continue;
                }
                const childRel = prefix + name;
                if (!isSafeRelPath(childRel) || matchesIgnorePatterns(childRel, ignorePatterns) || this.policy.hiddenBy(childRel) !== null) {
                    continue;
                }
                const st = await lstat(localPathIn(full, name)).catch(() => null);
                if (!st || !(st.isFile() || st.isDirectory())) {
                    continue; // Gone meanwhile, a symbolic link, or neither a file nor a folder
                }
                const identity = localIdentityOf(st);
                if (identity !== null) {
                    found.set(identity, [...(found.get(identity) ?? []), childRel]);
                }
                if (st.isDirectory()) {
                    await readFolder(childRel, true);
                }
            }
        };
        for (const rel of ['', ...this.stateDb.getFolderPaths()]) {
            await readFolder(rel, false);
        }
        return found;
    }

    // The recorded item at fromRel is now at toRel, moved there by the user within the sync folder (it has the identity
    // its record was last seen with, and nothing is left at fromRel): it is moved or renamed in Proton Drive as it is when
    // renamed in Proton Drive, with its records, so nothing in it is trashed, uploaded again, or
    // downloaded again on other devices, which follow the move. What Proton Drive has in a moved folder that isn't here
    // (online-only or hidden items) moves along with it there. Checked and done with nothing able to run in between.
    // Nothing is done, and it says so, when the move can't be followed safely: the item is then taken for a delete and a
    // new item, as without this. That is so for anything in or into an ignored or hidden place, for a node not in Proton
    // Drive yet, for a conflict in it waiting for the user or being resolved, for anything recorded at toRel, and while the
    // engine is paused or held (the pass after that looks again).
    private async adoptLocalMove(fromRel: string, toRel: string): Promise<boolean> {
        if (
            this.holding() ||
            this.stateDb.getSettings().paused ||
            isSameOrUnder(toRel, fromRel) ||
            isSameOrUnder(fromRel, toRel)
        ) {
            return false;
        }
        const record = this.stateDb.getItemByPath(fromRel);
        const ignorePatterns = this.stateDb.getSettings().ignorePatterns;
        if (
            !record?.localIdentity ||
            isProvisional(record.nodeUid) ||
            !this.nothingAt(fromRel) ||
            this.stateDb.hasItemsUnder(toRel) ||
            !isSafeRelPath(toRel) ||
            matchesIgnorePatterns(fromRel, ignorePatterns) ||
            matchesIgnorePatterns(toRel, ignorePatterns) ||
            this.policy.hiddenBy(fromRel) !== null ||
            this.policy.hiddenBy(toRel) !== null ||
            this.symlinkIn(toRel) !== null ||
            this.localIdentityAt(toRel, record.type) !== record.localIdentity ||
            this.isResolvingWithin(fromRel) ||
            this.stateDb.listConflicts().some((conflict) => isSameOrUnder(conflict.localRelPath, fromRel)) ||
            this.stateDb.getItemsUnder(fromRel).some((item) => item.syncStatus === 'conflict')
        ) {
            return false;
        }
        const kind = parentOf(fromRel) === parentOf(toRel) ? 'rename' : 'move';
        const kept = this.keptForPendingOps();
        const moved = await this.whileRemoving(
            async (records) => {
                try {
                    this.stateDb.connection.transaction(() => {
                        this.stateDb.renameItemPath(fromRel, toRel, this.cloudParentOf(toRel));
                        this.journal.retarget(fromRel, toRel);
                        this.journal.enqueue(
                            { kind, nodeUid: record.nodeUid, toPath: toRel, fromPath: fromRel },
                            this.cloudPathInPending(record.nodeUid, fromRel) ?? undefined,
                        );
                        this.stateDb.moveEditBaselines(fromRel, toRel);
                        this.stateDb.moveCutShort(fromRel, toRel);
                    })();
                } catch (error: unknown) {
                    this.logger.warn(`Could not follow the move of ${fromRel} to ${toRel}; it syncs as a new item: ${error}`);
                    return false;
                }
                // Work still under way in the old place (an upload, say) records nothing there once done; a node it makes
                // follows the item (see adoptStrayNode)
                records.dropSubtree(fromRel);
                this.movePendingUploads(fromRel, toRel);
                for (const rel of [...this.settlingFiles.keys()]) {
                    if (isSameOrUnder(rel, fromRel)) {
                        this.forgetSettling(rel);
                    }
                }
                return true;
            },
            { from: fromRel, to: toRel },
        );
        if (!moved) {
            return false;
        }
        this.applyPendingOpsToIndex(kept);
        this.stateDb.logActivity({
            action: 'sync',
            localRelPath: toRel,
            details: `${kind === 'rename' ? 'Renamed' : 'Moved'} on this computer: ${fromRel} → ${toRel}`,
        });
        void this.replayRemoteOps();
        return true;
    }

    // What the pass found gone from here (see passGone), now that it has walked everything: each one the user moved
    // elsewhere in the sync folder is followed there, with one look at the folder for all of them, taken now; the others
    // go to the Proton Drive trash, as a delete. Each is looked at again first: back, moved already, or no longer
    // recorded, it is left as it is.
    private async settleGoneDuringPass(gone: Array<{ relPath: string; remoteNode: NodeEntity }> | null, failed: SyncFailure[]): Promise<void> {
        const stillGone = () =>
            (gone ?? []).filter(({ relPath }) => this.stateDb.getItemByPath(relPath) !== null && this.nothingAt(relPath));
        const looked = stillGone();
        if (looked.length === 0) {
            return;
        }
        // Only for items known by their identity (see followLocalMoveFrom): records from before that have nothing to find
        const known = looked.some(({ relPath }) => this.stateDb.hasIdentityUnder(relPath));
        const found = known ? await this.unrecordedByIdentity(0) : new Map<string, string[]>();
        for (const { relPath, remoteNode } of stillGone()) {
            if (this.stateDb.getSettings().paused) {
                return; // The next pass looks at them again
            }
            try {
                if (this.stateDb.getItemByPath(relPath) === null || !this.nothingAt(relPath) || this.heldBack(relPath)) {
                    continue;
                }
                if (!(await this.followLocalMoveFrom(relPath, found))) {
                    const now = await this.stillWhereListed(relPath, remoteNode);
                    if (now) {
                        await this.trashForDeletedLocal(relPath, now);
                    }
                }
            } catch (error: unknown) {
                this.itemFailed(relPath, error, failed);
            }
        }
    }

    // Whether a recorded item is in a conflict waiting for the user (prompt)
    private inQueuedConflict(relPath: string, record: SyncedItemRecord, conflictPaths?: Set<string>): boolean {
        return (
            record.syncStatus === 'conflict' ||
            (conflictPaths ? conflictPaths.has(relPath) : this.unresolvedConflictsAt(relPath).length > 0)
        );
    }

    // This computer's side of the conflicts waiting at these paths is gone: what stays is the cloud's version
    private endConflictsAsKeepRemote(paths: string[]): void {
        if (paths.length === 0) {
            return;
        }
        const ending = new Set(paths);
        for (const conflict of this.stateDb.listConflicts()) {
            if (ending.has(conflict.localRelPath)) {
                this.stateDb.markConflictResolved(conflict.id, 'keep-remote');
            }
        }
    }

    // The uid of the cloud folder a path is in, as the remote index has it now, or undefined while that isn't known (a
    // folder not in Proton Drive yet has only a provisional uid): what a moved item's record names as its parent (#80)
    private cloudParentOf(relPath: string): string | undefined {
        const parent = this.index.getByPath(parentOf(relPath));
        return parent && parent.type === 'folder' && !isProvisional(parent.uid) ? parent.uid : undefined;
    }

    private unresolvedConflictsAt(relPath: string): ConflictRecord[] {
        return this.stateDb.listConflicts().filter((conflict) => conflict.localRelPath === relPath);
    }

    // Where Proton Drive currently has `uid` when a pending rename or move of it (or of a folder above it) hasn't
    // reached Proton Drive yet; null when neither it nor any ancestor has a pending move with a known cloud path.
    private cloudPathInPending(uid: string, localRelPath?: string): string | null {
        const latest = new Map(this.latestOpPerNode().map((op) => [op.nodeUid, op]));
        const ownOp = latest.get(uid);
        if (ownOp !== undefined && ownOp.kind !== 'trash') {
            const cloudAt = this.journal.cloudPathOf(ownOp.id);
            if (cloudAt !== null) {
                return cloudAt;
            }
        }
        const entry = this.index.getByUid(uid);
        if (entry) {
            for (let e: RemoteIndexEntry | null = entry; e; e = e.parentUid ? this.index.getByUid(e.parentUid) : null) {
                const op = latest.get(e.uid);
                if (op !== undefined && op.kind !== 'trash') {
                    const cloudAt = this.journal.cloudPathOf(op.id);
                    if (cloudAt !== null) {
                        return cloudAt + entry.relPath.slice(e.relPath.length);
                    }
                }
            }
            return null;
        }
        if (localRelPath === undefined) {
            return null;
        }
        // Not in the remote index (dropped between listings, say): fall back to the deepest pending folder move above it
        let best: { toPath: string; cloudAt: string } | null = null;
        for (const op of latest.values()) {
            if (op.kind === 'trash' || !isWithin(localRelPath, op.toPath)) {
                continue;
            }
            const cloudAt = this.journal.cloudPathOf(op.id);
            if (cloudAt !== null && (best === null || op.toPath.length > best.toPath.length)) {
                best = { toPath: op.toPath, cloudAt };
            }
        }
        return best ? best.cloudAt + localRelPath.slice(best.toPath.length) : null;
    }

    private latestOpPerNode(): RemoteOp[] {
        const latest = new Map<string, RemoteOp>();
        for (const op of this.journal.pending()) {
            latest.set(op.nodeUid, op);
        }
        return [...latest.values()];
    }

    // Whether a pending remote operation is about this path (or one above it), or about the cloud node found at it: the
    // sync pass and local change handling leave those alone until it has run, as they would otherwise undo it here (a
    // local copy moved back to where the cloud still has it), or do it twice (a new file uploaded onto the old item).
    private awaitsRemoteOp(relPath: string, remoteUid?: string): boolean {
        const { uids, paths } = this.journal.guard();
        return (remoteUid !== undefined && uids.has(remoteUid)) || paths.some((p) => isWithin(relPath, p));
    }

    // The remote index is a copy of the cloud, written from its listings; with renames, moves and deletes through the
    // drive pending, it shows them as done (see applyPendingOpsToIndex). Every write of it goes through here: the entries
    // of nodes with pending renames and moves are kept aside first (a listing of the folder they were put in drops them),
    // and the pending operations applied again after.
    private indexWrite(write: () => void): void {
        const kept = this.keptForPendingOps();
        write();
        this.applyPendingOpsToIndex(kept);
    }

    private keptForPendingOps(): Map<string, RemoteIndexEntry[]> {
        const kept = new Map<string, RemoteIndexEntry[]>();
        for (const op of this.latestOpPerNode()) {
            const entry = op.kind === 'trash' ? null : this.index.getByUid(op.nodeUid);
            if (entry) {
                kept.set(op.nodeUid, this.index.listSubtree(entry.relPath).filter((e) => !isProvisional(e.uid)));
            }
        }
        return kept;
    }

    // The remote index as it will be once the pending operations reach Proton Drive, so listings show the result at once
    // (spec §5.2), whatever a listing of the cloud put back meanwhile:
    // - a node deleted here is left out;
    // - a renamed or moved node is at its new path, unless the cloud has another node there or its folder isn't there
    //   (then it stays where it was, if that is still free, or is left out until a listing puts it back; either way it
    //   is no longer anything at that path here: see liveIndexEntry);
    // - a folder made here that Proton Drive doesn't have yet is a provisional entry holding what was moved into it.
    // Nothing the cloud has is removed for it but what was deleted here, and provisional entries go once no pending move
    // needs them. `kept` has the entries of nodes a write just dropped, to put back at their new paths.
    // Deletes go first, as the name one frees can be what a rename takes. Then every node with a pending rename or move
    // that isn't in place yet is taken out of the tree, with what is under it, so that none is in the way of another (a
    // name one frees can be what another takes, at any depth, or two can swap names), and each goes to the target of
    // its latest operation, folders before what goes in them: targets are where the items are here now, which a later
    // rename of a folder above takes along (see RemoteOpsJournal.retarget).
    private applyPendingOpsToIndex(kept = new Map<string, RemoteIndexEntry[]>()): void {
        try {
            this.stateDb.connection.transaction(() => {
                const pending = this.journal.pending();
                for (const op of pending) {
                    if (op.kind === 'trash') {
                        this.index.removeSubtree(op.nodeUid);
                    }
                }
                const latest = new Map<string, RemoteOp>(pending.map((op) => [op.nodeUid, op]));
                const moves = [...latest.values()]
                    .filter((op): op is Exclude<RemoteOp, { kind: 'trash' }> => op.kind !== 'trash')
                    .sort((a, b) => depthOf(a.toPath) - depthOf(b.toPath) || a.id - b.id);
                // In place: at its target, in the folder the cloud has there (one in a folder made here is placed afresh,
                // as a node renamed to that folder's name may take its place)
                const was = new Map<string, string>();
                const outOfPlace: string[] = [];
                for (const op of moves) {
                    const entry = this.index.getByUid(op.nodeUid);
                    if (!entry) {
                        continue;
                    }
                    was.set(op.nodeUid, entry.relPath);
                    const parent = entry.parentUid ? this.index.getByUid(entry.parentUid) : null;
                    const inPlace =
                        entry.relPath === op.toPath &&
                        parent !== null &&
                        !isProvisional(parent.uid) &&
                        parent.relPath === parentOf(op.toPath);
                    if (!inPlace) {
                        outOfPlace.push(op.nodeUid);
                    }
                }
                // Only once every place is noted: a detach takes along what is under the node
                for (const uid of outOfPlace) {
                    this.index.detach(uid);
                }
                const needed = new Set<string>();
                const stuck: RemoteIndexEntry[] = [];
                for (const op of moves) {
                    const parent = this.indexedFolderFor(parentOf(op.toPath), needed);
                    const occupant = this.index.getByPath(op.toPath);
                    const entry = this.index.getByUid(op.nodeUid);
                    // A provisional folder at the target is only a stand-in for what goes there
                    if (!parent || (occupant && occupant.uid !== op.nodeUid && !isProvisional(occupant.uid))) {
                        if (entry) {
                            stuck.push(entry);
                        }
                        continue;
                    }
                    const name = path.posix.basename(op.toPath);
                    if (entry) {
                        if (entry.relPath !== op.toPath || entry.parentUid !== parent.uid) {
                            this.index.upsert({ ...entry, parentUid: parent.uid, relPath: op.toPath, name });
                        }
                        continue;
                    }
                    const [top, ...below] = kept.get(op.nodeUid) ?? [];
                    if (top) {
                        this.index.upsert({ ...top, parentUid: parent.uid, relPath: op.toPath, name });
                        for (const e of below) {
                            this.index.upsert({ ...e, relPath: op.toPath + e.relPath.slice(top.relPath.length) });
                        }
                    }
                }
                // One that can't go to its target goes back where it was, folders before what was in them, unless another
                // has taken that place
                stuck.sort((a, b) => depthOf(was.get(a.uid) ?? '') - depthOf(was.get(b.uid) ?? ''));
                for (const entry of stuck) {
                    const parent = entry.parentUid ? this.index.getByUid(entry.parentUid) : null;
                    const back = parent && !this.index.isDetached(parent) ? joinRel(parent.relPath, entry.name) : null;
                    const there = back === null ? null : this.index.getByPath(back);
                    if (back !== null && (!there || there.uid === entry.uid)) {
                        this.index.upsert({ ...entry, relPath: back });
                    } else {
                        this.index.removeSubtree(entry.uid);
                    }
                }
                for (const uid of this.index.uidsWithPrefix(PROVISIONAL)) {
                    if (!needed.has(uid)) {
                        this.index.removeSubtree(uid);
                    }
                }
            })();
        } catch (error: unknown) {
            this.logger.warn(`Failed to show pending changes in the remote index: ${error}`);
        }
    }

    // The index folder at a path, for a pending move into it: one the cloud has, or a provisional one (made now if need
    // be) for a folder of this computer that Proton Drive doesn't have yet. Provisional ones used are noted in `needed`.
    private indexedFolderFor(relPath: string, needed: Set<string>): RemoteIndexEntry | null {
        const entry = this.index.getByPath(relPath);
        if (entry) {
            for (let e: RemoteIndexEntry | null = entry; e && isProvisional(e.uid); e = e.parentUid ? this.index.getByUid(e.parentUid) : null) {
                needed.add(e.uid);
            }
            return entry.type === 'folder' ? entry : null;
        }
        if (relPath === '' || matchesIgnorePatterns(relPath, this.stateDb.getSettings().ignorePatterns)) {
            return null;
        }
        const local = lstatSync(this.localPath(relPath), { throwIfNoEntry: false });
        const parent = local?.isDirectory() ? this.indexedFolderFor(parentOf(relPath), needed) : null;
        if (!local || !parent) {
            return null;
        }
        const provisional: RemoteIndexEntry = {
            uid: `${PROVISIONAL}${randomUUID()}`,
            parentUid: parent.uid,
            relPath,
            name: path.posix.basename(relPath),
            type: 'folder',
            size: 0,
            mtimeMs: local.mtimeMs,
            sha1: null,
        };
        this.index.upsert(provisional);
        needed.add(provisional.uid);
        return provisional;
    }

    // The index entry at a path as this computer sees it. None for a node (or what is in one) that a pending operation
    // deletes or takes elsewhere, left where the cloud has it because its new place is taken there: deleting or moving
    // that would act on the item at its new place.
    private liveIndexEntry(relPath: string): RemoteIndexEntry | null {
        const entry = this.index.getByPath(relPath);
        if (!entry) {
            return null;
        }
        const latest = new Map(this.latestOpPerNode().map((op) => [op.nodeUid, op]));
        if (latest.size > 0) {
            for (let node: RemoteIndexEntry | null = entry; node; node = node.parentUid ? this.index.getByUid(node.parentUid) : null) {
                if (takesAway(latest.get(node.uid), node)) {
                    return null;
                }
                if (node.relPath === '') {
                    break;
                }
            }
        }
        return entry;
    }

    // A node's index entry from what Proton Drive says, for one a replayed operation just changed
    private indexFromCloud(node: NodeEntity): void {
        const parent = node.parentUid ? this.index.getByUid(node.parentUid) : null;
        const entry = parent?.type === 'folder' && !node.trashTime ? entryFromNode(node, parent.relPath) : null;
        try {
            this.indexWrite(() => {
                if (entry) {
                    this.index.upsert(entry);
                } else {
                    this.index.removeSubtree(node.uid);
                }
            });
            if (entry || node.trashTime) {
                this.givenUpMoves.delete(node.uid);
            }
        } catch (error: unknown) {
            this.logger.warn(`Failed to update the remote index for ${node.uid}: ${error}`);
        }
    }

    // A folder just made in Proton Drive for a local one goes into the remote index at once (in place of a provisional
    // entry), so a move into it can find it and listings show it without waiting for its parent to be listed again.
    private indexCreatedFolder(folder: NodeEntity, relPath: string): void {
        const parent = this.index.getByPath(parentOf(relPath));
        const entry = parent && parent.uid === folder.parentUid ? entryFromNode(folder, parent.relPath) : null;
        if (!entry || entry.relPath !== relPath) {
            return;
        }
        try {
            this.indexWrite(() => this.index.upsert(entry));
        } catch (error: unknown) {
            this.logger.warn(`Failed to add ${relPath} to the remote index: ${error}`);
        }
    }

    // A file just uploaded, as a new node or a new revision, goes into the remote index at once, as a listing of its folder
    // would put it there (#47): Free up space and the status then see it without waiting for
    // the next pass to list that folder. Its size, time and checksum are what the upload claimed. A new revision updates
    // the node's entry where it is (it doesn't rename the node), and only while the index has it: one dropped meanwhile,
    // deleted in the cloud, isn't put back. A new node goes into its folder, if the index has that folder (if not, the
    // listing that adds the folder adds the file too).
    private indexUploaded(uid: string, parentUid: string, name: string, result: UploadResult): void {
        this.recentOwnChanges.noteUploaded(uid, result.sha1);
        this.onCloudChanged();
        const claimed = { size: result.size, mtimeMs: new Date(result.mtimeMs).getTime(), sha1: result.sha1 };
        const known = this.index.getByUid(uid);
        const parent = known || result.status !== 'uploaded' ? null : this.index.getByUid(parentUid);
        let entry: RemoteIndexEntry;
        if (known) {
            entry = { ...known, ...claimed };
        } else if (parent?.type === 'folder') {
            entry = { uid, parentUid, relPath: joinRel(parent.relPath, name), name, type: 'file', ...claimed };
        } else {
            return;
        }
        try {
            this.indexWrite(() => this.index.upsert(entry));
        } catch (error: unknown) {
            this.logger.warn(`Failed to add ${entry.relPath} to the remote index: ${error}`);
        }
    }

    // What a local move or replacement can change in the state database (records and holds of files cut short at and
    // under both paths, the journal, and the index entries of the moving node and at both paths), taken just before it,
    // to put back exactly as it was if the file system step then fails.
    private snapshotLocalStep(paths: string[], uids: string[]): LocalStepSnapshot {
        const records = paths.flatMap((p) => this.stateDb.getItemsUnder(p));
        const cutShort = this.stateDb.listCutShort().filter((hold) => paths.some((p) => isSameOrUnder(hold.relPath, p)));
        const indexRoots: string[] = [];
        const index: RemoteIndexEntry[] = [];
        const keep = (entry: RemoteIndexEntry | null) => {
            if (entry) {
                indexRoots.push(entry.uid);
                index.push(...this.index.listSubtree(entry.relPath));
            }
        };
        for (const uid of uids) {
            keep(this.index.getByUid(uid));
        }
        for (const p of paths) {
            keep(this.index.getByPath(p));
        }
        return { paths, records, cutShort, ops: this.journal.snapshot(), indexRoots, index };
    }

    // A record or an index entry of a path that can't be one on this computer (#536), which the snapshot can hold only if
    // one got past the drop at the start of the pass, isn't put back: refused, it would undo the whole restore.
    private restoreLocalStep(snapshot: LocalStepSnapshot): void {
        this.stateDb.connection.transaction(() => {
            for (const p of snapshot.paths) {
                this.stateDb.removeItemByPath(p);
            }
            for (const record of snapshot.records) {
                if (isSafeRelPath(record.localRelPath)) {
                    this.stateDb.upsertItem(record);
                }
            }
            for (const p of snapshot.paths) {
                this.stateDb.dropCutShort(p);
            }
            for (const hold of snapshot.cutShort) {
                this.stateDb.holdCutShort(hold);
            }
            this.journal.restore(snapshot.ops);
            for (const uid of snapshot.indexRoots) {
                this.index.removeSubtree(uid);
            }
            for (const p of snapshot.paths) {
                const occupant = this.index.getByPath(p);
                if (occupant) {
                    this.index.removeSubtree(occupant.uid);
                }
            }
            for (const entry of snapshot.index) {
                if (!isProvisional(entry.uid) && (entry.relPath === '' || (isSafeRelPath(entry.relPath) && remoteNameProblem(entry.name) === null))) {
                    this.index.upsert(entry);
                }
            }
            this.applyPendingOpsToIndex();
            this.stateDb.deleteMeta(LOCAL_MOVE_IN_PROGRESS);
        })();
    }

    // The file system half of a local move, once its records went in one transaction with the note of it: a replacing
    // rename(2) when the user asked to replace, otherwise a move that never replaces what is there. If it fails, the state
    // database is put back as it was and the error is thrown (`Already exists: <path>` for something now at toRel).
    // onMoved runs as soon as the item is where it goes, before anything after that can fail (#145)
    private moveLocalOrUndo(
        fromRel: string,
        toRel: string,
        replace: boolean,
        snapshot: LocalStepSnapshot,
        onMoved?: () => void,
    ): void {
        const root = this.localRoot();
        let moved = false;
        let failure: unknown = null;
        try {
            // Made inside the try: a path that could lead outside the root (#536) or crosses a symbolic link (#540) fails
            // the step, which puts the records back
            const fromAncestorLink = findSymlinkInPath(root, parentOf(fromRel));
            if (fromAncestorLink !== null) {
                throw new SymlinkPathError(root, fromRel, fromAncestorLink);
            }
            const toLink = findSymlinkInPath(root, toRel);
            if (toLink !== null) {
                throw new SymlinkPathError(root, toRel, toLink);
            }
            const from = localPathIn(root, fromRel);
            const to = localPathIn(root, toRel);
            if (replace) {
                renameSync(from, to);
                moved = true;
            } else {
                moved = moveWithoutReplacing(from, to);
            }
        } catch (error: unknown) {
            failure = error;
        }
        if (!moved) {
            this.restoreLocalStep(snapshot);
            throw driveOpErrorOf(failure, toRel);
        }
        onMoved?.();
        this.stateDb.deleteMeta(LOCAL_MOVE_IN_PROGRESS);
    }

    // A crash between a local move's transaction (records moved, cloud change journalled) and the move itself leaves the
    // records at the new path without the item: once the change reached Proton Drive, they would read as the user
    // deleting it there, which trashes it. So the move is finished on the next start, and before the files move to a new
    // sync folder. Whatever happens, no record is left where nothing is: if the item can't be
    // put there, it syncs as a new one from where it is (nothing lost or trashed).
    // What a local move is about to do, for recoverLocalMove: with the item it moves (inode and birth time, which a rename
    // keeps, and which a new file never has both of), so that a move found done already is never done again over what
    // was put at its old path since (#153)
    private moveIntent(fromRel: string, toRel: string, replace: boolean): string {
        const st = lstatSync(this.localPath(fromRel), { throwIfNoEntry: false, bigint: true });
        return JSON.stringify({
            from: fromRel,
            to: toRel,
            replace,
            ...(st ? { ino: st.ino.toString(), born: st.birthtimeNs.toString() } : {}),
        });
    }

    recoverLocalMove(): void {
        const raw = this.stateDb.getMeta(LOCAL_MOVE_IN_PROGRESS);
        if (raw === null) {
            return;
        }
        if (this.filesGone(true)) {
            return; // Not in a folder that is missing or replaced: the marker stays, for once the files are back
        }
        let intent: { from?: unknown; to?: unknown; replace?: unknown; ino?: unknown; born?: unknown } = {};
        try {
            intent = JSON.parse(raw) as typeof intent;
        } catch {
            // Unreadable: nothing to finish
        }
        if (typeof intent.from === 'string' && typeof intent.to === 'string' && intent.from && intent.to) {
            const root = this.localRoot();
            let from: string;
            let to: string;
            try {
                from = localPathIn(root, intent.from);
                to = localPathIn(root, intent.to);
                const fromAncestorLink = findSymlinkInPath(root, parentOf(intent.from));
                if (fromAncestorLink !== null) {
                    throw new SymlinkPathError(root, intent.from, fromAncestorLink);
                }
                const toLink = findSymlinkInPath(root, intent.to);
                if (toLink !== null) {
                    throw new SymlinkPathError(root, intent.to, toLink);
                }
            } catch (error: unknown) {
                // A path that could lead outside the sync folder (#536): nothing is moved or dropped for it
                this.logger.warn(`Not finishing a move after an interruption: ${error}`);
                this.stateDb.deleteMeta(LOCAL_MOVE_IN_PROGRESS);
                return;
            }
            const exists = (fullPath: string) => lstatSync(fullPath, { throwIfNoEntry: false }) !== undefined;
            // The item the move was about is at its target already: the move happened, and only clearing the marker
            // didn't. Whatever is at the source now was put there since, and is never moved over it. Only this firm sign
            // stops a move: an identity that doesn't match (a marker from before #153, an inode renumbered by a remount)
            // leaves recovery as it always was, as a move not finished is undone in the cloud too otherwise
            const movedAlready = () => {
                if (typeof intent.ino !== 'string' || typeof intent.born !== 'string') {
                    return false;
                }
                const st = lstatSync(to, { throwIfNoEntry: false, bigint: true });
                return st !== undefined && st.ino.toString() === intent.ino && st.birthtimeNs.toString() === intent.born;
            };
            try {
                if (movedAlready()) {
                    // Nothing to finish
                } else if (intent.replace === true) {
                    // The replaced file is there either way: the source still being there says the rename didn't happen
                    if (exists(from)) {
                        renameSync(from, to);
                    }
                } else if (exists(from) && !exists(to)) {
                    moveWithoutReplacing(from, to);
                }
            } catch (error: unknown) {
                this.logger.warn(`Could not finish moving ${intent.from} to ${intent.to}: ${error}`);
            }
            const finished = exists(to);
            if (!finished) {
                this.stateDb.removeItemByPath(intent.to);
                if (exists(from)) {
                    this.stateDb.moveCutShort(intent.to, intent.from); // Its holds went ahead of it (#300): back with it
                }
            }
            this.stateDb.logActivity({
                action: 'sync',
                localRelPath: intent.to,
                details: finished
                    ? `Finished moving ${intent.from} to ${intent.to} after an interruption`
                    : `Could not finish moving ${intent.from} to ${intent.to} after an interruption; it syncs from where it is`,
            });
        }
        this.stateDb.deleteMeta(LOCAL_MOVE_IN_PROGRESS);
    }

    private async replayTrash(op: Extract<RemoteOp, { kind: 'trash' }>): Promise<'next' | 'stop'> {
        // Before trashing, confirm the node is still in Proton Drive at the path the op was journalled for (#460):
        // another device may have moved or renamed it while the index had dropped it between listings or had not heard
        // of the move at all. A node already gone or trashed completes as today (#179); one that moved stays where it is.
        let rootUid = this.resolveFolderUid('');
        if (rootUid === null) {
            try {
                rootUid = (await this.getRootFolder()).uid;
            } catch (error: unknown) {
                return this.replayFailed(op, op.path, error);
            }
        }
        let node: NodeEntity | null;
        let livePath: string | null = null;
        try {
            node = await this.liveNode(op.nodeUid);
            if (node !== null) {
                livePath = await this.livePathOf(node, rootUid, new Map());
            }
        } catch (error: unknown) {
            return this.replayFailed(op, op.path, error);
        }
        if (node === null) {
            this.journal.complete(op.id);
            this.givenUpMoves.delete(op.nodeUid);
            this.indexWrite(() => this.index.removeSubtree(op.nodeUid));
            this.stateDb.logActivity({
                action: 'trash-remote',
                localRelPath: op.path,
                details: 'Already in Proton Drive Trash',
            });
            return 'next';
        }
        if (livePath !== op.path) {
            if (livePath !== null) {
                this.givenUpMoves.add(op.nodeUid);
            } else {
                this.givenUpMoves.delete(op.nodeUid);
            }
            this.journal.complete(op.id);
            this.onlineOnlyCrawlDue = true;
            if (livePath !== null) {
                this.indexFromCloud(node);
            } else {
                this.indexWrite(() => this.index.removeSubtree(op.nodeUid));
            }
            this.logger.warn(
                livePath !== null
                    ? `Not trashing ${op.path}: it is now at ${livePath} in Proton Drive, so it stays there`
                    : `Not trashing ${op.path}: it is no longer at that path in Proton Drive`,
            );
            this.stateDb.logActivity({
                action: 'sync',
                localRelPath: op.path,
                details:
                    livePath !== null
                        ? `Not moved to Proton Drive Trash: it is now at ${livePath} in Proton Drive, so it stays there`
                        : 'Not moved to Proton Drive Trash: it is no longer at that path in Proton Drive',
            });
            return 'next';
        }
        try {
            for await (const result of this.sdk.trashNodes([op.nodeUid])) {
                if (result.uid === op.nodeUid && !result.ok) {
                    throw result.error;
                }
            }
            this.noteTrashedHere(op.nodeUid);
        } catch (error: unknown) {
            if (await this.alreadyTrashed(op.nodeUid, error)) {
                // In the Proton Drive trash already, or gone (a trash sent before a restart, say): done (#179)
                this.journal.complete(op.id);
                this.givenUpMoves.delete(op.nodeUid);
                this.indexWrite(() => this.index.removeSubtree(op.nodeUid));
                this.stateDb.logActivity({
                    action: 'trash-remote',
                    localRelPath: op.path,
                    details: 'Already in Proton Drive Trash',
                });
                return 'next';
            }
            if (error instanceof ValidationError) {
                // Not allowed, say: nothing more to do for it
                this.journal.complete(op.id);
                this.stateDb.logActivity({
                    action: 'sync',
                    localRelPath: op.path,
                    details: `Not moved to Proton Drive Trash: ${messageOf(error)}`,
                });
                return 'next';
            }
            return this.replayFailed(op, op.path, error);
        }
        this.journal.complete(op.id);
        this.givenUpMoves.delete(op.nodeUid);
        this.indexWrite(() => this.index.removeSubtree(op.nodeUid));
        this.stateDb.logActivity({
            action: 'trash-remote',
            localRelPath: op.path,
            details: 'Moved to Proton Drive Trash after it was deleted or replaced on this computer',
        });
        return 'next';
    }

    private async replayMove(queued: Exclude<RemoteOp, { kind: 'trash' }>): Promise<'next' | 'stop' | 'again'> {
        if (this.isSuperseded(queued)) {
            this.journal.complete(queued.id);
            return 'next';
        }
        if (this.resolveFolderUid('') === null) {
            try {
                await this.getRootFolder();
            } catch (error: unknown) {
                return this.replayFailed(queued, queued.toPath, error);
            }
        }
        let node: NodeEntity | null = null;
        try {
            node = await this.sdk.getNode(queued.nodeUid);
        } catch (error: unknown) {
            // The SDK says ValidationError when the API has no such node
            if (!(error instanceof ValidationError)) {
                return this.replayFailed(queued, queued.toPath, error);
            }
        }
        // As it is now: a rename here while the cloud was asked may have moved its target, or superseded it. From here to
        // the decision below nothing waits, so nothing can change it in between.
        const op = this.journal.get(queued.id);
        if (!op || op.kind === 'trash') {
            return 'next';
        }
        if (this.isSuperseded(op)) {
            this.journal.complete(op.id);
            return 'next';
        }
        if (!node || node.trashTime) {
            return this.afterMoveSourceGone(op);
        }
        if (this.trashFollows(op)) {
            return this.renameBeforeTrash(op, node);
        }
        const parentRel = parentOf(op.toPath);
        const parentUid = this.resolveFolderUid(parentRel);
        if (parentUid === null) {
            // Folders made here that Proton Drive doesn't have yet are made there now, rather than waiting for the sync
            // pass or the watcher, which leave alone what is under a pending rename (and that may be waiting on this)
            const missing = this.missingCloudFolders(parentRel);
            if (missing === null) {
                // Its folder is gone from here since, or is never synced (ignored): Proton Drive keeps it where it is
                this.givenUpMoves.add(op.nodeUid);
                this.journal.complete(op.id);
                this.indexFromCloud(node);
                this.stateDb.logActivity({
                    action: 'sync',
                    localRelPath: op.toPath,
                    details: `Not moved in Proton Drive: ${parentRel} isn't synced`,
                });
                return 'next';
            }
            try {
                await this.makeCloudFolders(missing);
            } catch (error: unknown) {
                return this.replayFailed(op, op.toPath, error);
            }
            return 'again'; // Looked at afresh: a rename here meanwhile may have moved where it goes
        }
        // Deleted here while this runs (a trash of it follows now), the item takes no conflict name, which the user never
        // gave it, and a refusal of it isn't told: given up on (see replayFailed), it goes to the trash as Proton Drive has it
        let placedAs: string;
        try {
            placedAs = await this.placeNode(node, parentUid, op.toPath, () => !this.trashFollows(op));
        } catch (error: unknown) {
            if (error instanceof ValidationError && !(error instanceof NodeWithSameNameExistsValidationError) && !this.trashFollows(op)) {
                const gone = await this.isGoneFromCloud(op.nodeUid);
                if (gone === true) {
                    return this.afterMoveSourceGone(op);
                }
                if (gone === false) {
                    // Refused (a name Proton Drive doesn't take, say): the next sync puts the local copy back where the
                    // cloud has it
                    this.givenUpMoves.add(op.nodeUid);
                    this.journal.complete(op.id);
                    this.indexFromCloud(node);
                    this.tellUser(
                        'sync',
                        'Proton Drive: rename not applied',
                        op.toPath,
                        `${op.toPath} could not be renamed or moved in Proton Drive: ${messageOf(error)}`,
                    );
                    return 'next';
                }
            }
            return this.replayFailed(op, op.toPath, error);
        }
        await this.afterMoveReplayed(op, parentUid, placedAs);
        return 'next';
    }

    // The folders at and above relPath that Proton Drive doesn't have yet, top down, all of them folders of this computer
    // that are synced (not ignored or hidden); null when one of them isn't, so there is nowhere to move into.
    private missingCloudFolders(relPath: string): string[] | null {
        const missing: string[] = [];
        for (let p = relPath; p !== '' && this.resolveFolderUid(p) === null; p = parentOf(p)) {
            const local = lstatSync(this.localPath(p), { throwIfNoEntry: false });
            if (
                !local?.isDirectory() ||
                matchesIgnorePatterns(p, this.stateDb.getSettings().ignorePatterns) ||
                this.policy.hiddenBy(p)?.hide === 'hidden'
            ) {
                return null;
            }
            missing.unshift(p);
        }
        return missing;
    }

    // Makes those folders in Proton Drive, each recorded and put in the remote index on its turn (one renamed or deleted
    // here meanwhile is followed up instead: see recordFolderMadeFor).
    private async makeCloudFolders(missing: string[]): Promise<void> {
        await this.observingLocal(async (since) => {
            for (const relPath of missing) {
                const parentUid = this.resolveFolderUid(parentOf(relPath));
                if (parentUid === null) {
                    return; // Renamed or deleted here meanwhile: the operation is looked at again
                }
                const { node, created } = await createRemoteFolder(this.sdk, parentUid, path.posix.basename(relPath));
                await this.inAvailabilityRun(async () => this.recordFolderMadeFor(relPath, node, created, since), 'a folder made in Proton Drive');
            }
        });
    }

    // A later rename or move of the same item decides where it ends up: an earlier one has nothing left to do. A later
    // trash doesn't: the new name goes first, so the item is in the Proton Drive trash under the name the user last gave
    // it (#234, see renameBeforeTrash).
    private isSuperseded(op: RemoteOp): boolean {
        return this.journal.hasLaterOn(op.id, op.nodeUid, 'moves');
    }

    // Whether a trash of the item follows a rename or move of it
    private trashFollows(op: RemoteOp): boolean {
        return op.kind !== 'trash' && this.journal.hasLaterOn(op.id, op.nodeUid, 'trash');
    }

    // A rename or move of an item deleted here since (a trash of it follows) brings Proton Drive only its new name, in the
    // folder Proton Drive has it in, so it goes to the trash under the name the user last gave it (#234). It is never
    // moved into another folder first, where it would be seen (by those the folder is shared with, say) until its trash
    // lands, which the network can hold up for long; nor is a folder made for it. A move alone has nothing left to do,
    // and a name taken there gives no conflict name: the refusal gives the rename up (see replayFailed).
    private async renameBeforeTrash(op: Exclude<RemoteOp, { kind: 'trash' }>, node: NodeEntity): Promise<'next' | 'stop'> {
        const name = path.posix.basename(op.toPath);
        if (getName(node) === name) {
            this.journal.complete(op.id);
            return 'next';
        }
        try {
            await this.sdk.renameNode(node.uid, name);
        } catch (error: unknown) {
            return this.replayFailed(op, op.toPath, error);
        }
        // What follows names the item where Proton Drive has it now: in its folder there, under its new name
        const at = this.journal.cloudPathOf(op.id);
        this.stateDb.connection.transaction(() => {
            if (at !== null) {
                this.journal.setCloudPathAfter(op.id, op.nodeUid, joinRel(parentOf(at), name));
            }
            this.journal.complete(op.id);
        })();
        return 'next';
    }

    // A failed operation stays pending and replay stops, keeping the order; one that keeps failing for a reason that
    // isn't the network or the server is given up on in the end, and the user told (the next sync then follows what the
    // cloud has).
    // Refusals Proton Drive answers with are ServerErrors too, yet not all are trouble a later try gets past (#39): a
    // permanent one (see permanentRefusal) is given up on after MAX_PERMANENT_REFUSALS tries; an API code outside the
    // 2xxx family, which an outage or an expired session can answer with, only after GIVE_UP_UNMAPPED_AFTER_MS of
    // failing in a row (MIN_UNMAPPED_FAILURES times at least), tried again with backoff meanwhile; a failure of any other
    // kind ends that run. Network failures, 5xx, 401 and rate limits are never given up on.
    // A rename that a trash of the item follows (see renameBeforeTrash) keeps the order only for the network, an aborted
    // request, or a server error a later try may get past (a 5xx, 401, 408 or 429, a rate limit). Any other failure gives
    // it up at once, so the trash isn't held up for a name (#234): a permanent refusal, a name taken there, and an API
    // code outside the 2xxx family too, though an outage can answer with one. The item goes to the trash under the name
    // Proton Drive has, as it was deleted here anyway. Only noted in the activity: there is nothing for the user to do.
    private async replayFailed(op: RemoteOp, where: string, error: unknown): Promise<'next' | 'stop'> {
        const message = messageOf(error);
        const now = Date.now();
        const keep = (opts: { retryAfter?: number; unmapped?: boolean } = {}): 'stop' => {
            this.journal.failed(op.id, message, opts);
            this.logger.warn(`Could not apply a change to ${where} in Proton Drive yet; trying again later: ${message}`);
            return 'stop';
        };
        if (this.trashFollows(op)) {
            if (isTransient(error) && !permanentRefusal(error) && !unmappedApiCode(error)) {
                return keep();
            }
            this.journal.complete(op.id);
            this.stateDb.logActivity({
                action: 'sync',
                localRelPath: where,
                details: `Not renamed or moved in Proton Drive before going to its trash: ${message}`,
            });
            return 'next';
        }
        if (permanentRefusal(error)) {
            if (op.attempts + 1 < MAX_PERMANENT_REFUSALS) {
                return keep();
            }
        } else if (unmappedApiCode(error)) {
            const run = this.journal.failures(op.id);
            const firstFailedAt = run.firstFailedAt ?? now;
            if (now - firstFailedAt < GIVE_UP_UNMAPPED_AFTER_MS || run.unmappedFailures + 1 < MIN_UNMAPPED_FAILURES) {
                const retryAfter = now + Math.min(2 ** run.unmappedFailures * 60_000, MAX_REPLAY_BACKOFF_MS);
                return keep({ retryAfter, unmapped: true });
            }
        } else if (isTransient(error) || op.attempts + 1 < MAX_UNEXPECTED_FAILURES) {
            return keep();
        }
        if (op.kind !== 'trash') {
            this.givenUpMoves.add(op.nodeUid);
        }
        this.journal.complete(op.id);
        this.tellUser(
            'error',
            'Proton Drive: change not applied',
            where,
            `A change to ${where} could not be made in Proton Drive, and was given up on: ${message}. The next sync follows what Proton Drive has`,
        );
        await this.followCloudAfterGivingUp(op);
        return 'next';
    }

    // After an operation is given up on, this computer follows what Proton Drive has of its node: its index entry goes
    // back to where the cloud has it now (a local copy follows at the next pass, as for a move made in the cloud), and the
    // next pass crawls the online-only folders, so listings show the item where it is (#39). Nothing is deleted: a
    // rename or move given up on leaves the item under its old name, a delete given up on brings it back.
    private async followCloudAfterGivingUp(op: RemoteOp): Promise<void> {
        this.onlineOnlyCrawlDue = true;
        try {
            this.indexFromCloud(await this.sdk.getNode(op.nodeUid));
        } catch (error: unknown) {
            this.logger.warn(`Could not look up ${op.nodeUid} in Proton Drive after giving up on a change to it; the next crawl does: ${error}`);
        }
    }

    private async isGoneFromCloud(uid: string): Promise<boolean | undefined> {
        try {
            return Boolean((await this.sdk.getNode(uid)).trashTime);
        } catch (error: unknown) {
            return error instanceof ValidationError ? true : undefined;
        }
    }

    // The node of the folder at a path here, for a move into it: from its record, from a pending rename or move that put
    // it there, or from the remote index (at that path, or under a folder found one of those ways, as a listing can put
    // the index back to where the cloud still has a renamed folder). Null for a folder Proton Drive doesn't have yet.
    private resolveFolderUid(relPath: string): string | null {
        if (relPath === '') {
            return this.index.getByPath('')?.uid ?? this.rootNode?.uid ?? null;
        }
        const record = this.stateDb.getItemByPath(relPath);
        if (record) {
            return record.type === 'folder' ? record.nodeUid : null;
        }
        for (const op of this.latestOpPerNode()) {
            if (op.kind !== 'trash' && op.toPath === relPath) {
                return op.nodeUid;
            }
        }
        const entry = this.liveIndexEntry(relPath);
        if (entry && !isProvisional(entry.uid)) {
            return entry.type === 'folder' ? entry.uid : null;
        }
        const parentUid = this.resolveFolderUid(parentOf(relPath));
        const parent = parentUid === null ? null : this.index.getByUid(parentUid);
        if (!parent) {
            return null;
        }
        const child = this.liveIndexEntry(joinRel(parent.relPath, path.posix.basename(relPath)));
        return child && !isProvisional(child.uid) && child.type === 'folder' && child.parentUid === parentUid ? child.uid : null;
    }

    // Puts a node into its new folder under its new name, as far as Proton Drive lets it, and returns the name it got: a
    // conflict name when the one asked for is taken there, if `conflictName` says so at that moment (otherwise that
    // refusal is thrown). It looks at where the node is first, so running it again after an interruption carries on from
    // there.
    private async placeNode(node: NodeEntity, parentUid: string, toPath: string, conflictName: () => boolean): Promise<string> {
        const name = path.posix.basename(toPath);
        const currentName = getName(node);
        const underConflictName = (taken: unknown, inParent: boolean): Promise<string> => {
            if (!conflictName()) {
                throw taken;
            }
            return this.placeUnderConflictName(node.uid, parentUid, toPath, inParent);
        };
        if (node.parentUid !== parentUid) {
            try {
                await this.moveNodeTo(node.uid, parentUid);
            } catch (error: unknown) {
                if (!(error instanceof NodeWithSameNameExistsValidationError)) {
                    throw error;
                }
                // Its present name is taken in the new folder, which the new name may not be: renamed first, then moved
                if (currentName === name) {
                    return underConflictName(error, false);
                }
                try {
                    await this.sdk.renameNode(node.uid, name);
                    await this.moveNodeTo(node.uid, parentUid);
                    return name;
                } catch (retryError: unknown) {
                    if (!(retryError instanceof NodeWithSameNameExistsValidationError)) {
                        throw retryError;
                    }
                    return underConflictName(retryError, false);
                }
            }
        }
        if (currentName !== name) {
            try {
                await this.sdk.renameNode(node.uid, name);
            } catch (error: unknown) {
                if (!(error instanceof NodeWithSameNameExistsValidationError)) {
                    throw error;
                }
                return underConflictName(error, true);
            }
        }
        return name;
    }

    // The name being taken in Proton Drive, the item gets the usual conflict name there instead (one free here too)
    private async placeUnderConflictName(uid: string, parentUid: string, toPath: string, inParent: boolean): Promise<string> {
        const parentRel = parentOf(toPath);
        const baseName = path.posix.basename(toPath);
        const when = new Date();
        for (let attempt = 0; attempt < 10; attempt++) {
            const candidate = formatConflictFileName(baseName, when, undefined, attempt);
            const candidatePath = joinRel(parentRel, candidate);
            if (
                (await this.existsLocally(candidatePath)) ||
                this.stateDb.getItemByPath(candidatePath) ||
                this.index.getByPath(candidatePath)
            ) {
                continue;
            }
            try {
                await this.sdk.renameNode(uid, candidate);
                if (!inParent) {
                    await this.moveNodeTo(uid, parentUid);
                }
                return candidate;
            } catch (error: unknown) {
                if (!(error instanceof NodeWithSameNameExistsValidationError)) {
                    throw error;
                }
            }
        }
        throw new Error(`No free name for ${toPath} in Proton Drive`);
    }

    private async moveNodeTo(uid: string, parentUid: string): Promise<void> {
        for await (const result of this.sdk.moveNodes([uid], parentUid)) {
            if (result.uid === uid && !result.ok) {
                throw result.error;
            }
        }
    }

    // The rename or move is in Proton Drive: `op` is as it was when it was sent, and placedAs the name it got there. When
    // that is a conflict name, its local copy, records and pending operations take that name too (unless it was renamed
    // again here meanwhile, which a later operation brings to the cloud), and the user is told. The operations on the
    // node after it (a trash, say) take where it put the node, not where the node has gone here since. Then the remote
    // index takes what the cloud says.
    private async afterMoveReplayed(op: Exclude<RemoteOp, { kind: 'trash' }>, parentUid: string, placedAs: string): Promise<void> {
        const wanted = path.posix.basename(op.toPath);
        const conflict = await this.inAvailabilityRun(async () => {
            // As it is now: a folder above it may have been renamed here meanwhile
            const fresh = this.journal.get(op.id);
            let renamed: { from: string; to: string } | null = null;
            if (placedAs !== wanted && fresh && fresh.kind !== 'trash' && path.posix.basename(fresh.toPath) === wanted) {
                renamed = { from: fresh.toPath, to: joinRel(parentOf(fresh.toPath), placedAs) };
                try {
                    await this.moveLocalToConflictName(op.nodeUid, renamed.from, renamed.to);
                } catch (error: unknown) {
                    this.logger.warn(`Could not rename ${renamed.from} to ${renamed.to} here as in Proton Drive: ${error}`);
                }
            }
            const rootUid = this.resolveFolderUid('');
            const freshParent = parentOf(fresh && fresh.kind !== 'trash' ? fresh.toPath : op.toPath);
            const cloudParent = parentUid === rootUid ? '' : (this.cloudPathInPending(parentUid, freshParent) ?? parentOf(op.toPath));
            this.stateDb.connection.transaction(() => {
                this.journal.setCloudPathAfter(op.id, op.nodeUid, joinRel(cloudParent, placedAs));
                this.journal.complete(op.id);
            })();
            this.givenUpMoves.delete(op.nodeUid);
            return renamed;
        }, 'a rename or move sent to Proton Drive');
        try {
            this.indexFromCloud(await this.sdk.getNode(op.nodeUid));
        } catch (error: unknown) {
            this.logger.warn(`Could not read ${op.toPath} back from Proton Drive for the remote index: ${error}`);
        }
        // Not told of an item deleted here meanwhile (a trash of it follows): that name is only the one it is trashed under
        if (conflict && !this.trashFollows(op)) {
            this.tellUser(
                'conflict',
                'Proton Drive: name already taken',
                conflict.to,
                `${conflict.from} already exists in Proton Drive, so it was renamed to ${path.posix.basename(conflict.to)}`,
            );
        }
    }

    private async moveLocalToConflictName(uid: string, fromRel: string, toRel: string): Promise<void> {
        const record = this.stateDb.getItemByPath(fromRel);
        const hasLocalCopy =
            record?.nodeUid === uid &&
            (await this.existsLocally(fromRel)) &&
            !(await this.existsLocally(toRel)) &&
            !this.stateDb.hasItemsUnder(toRel);
        if (!hasLocalCopy) {
            // Online-only (or not where it was): only what leads to it moves
            this.journal.retarget(fromRel, toRel);
            return;
        }
        this.watcher.suppressPath(fromRel);
        this.watcher.suppressPath(toRel);
        await this.whileRemoving(async (records) => {
            const snapshot = this.snapshotLocalStep([fromRel, toRel], [uid]);
            this.stateDb.connection.transaction(() => {
                this.stateDb.renameItemPath(fromRel, toRel, this.cloudParentOf(toRel));
                this.journal.retarget(fromRel, toRel);
                this.stateDb.setMeta(LOCAL_MOVE_IN_PROGRESS, this.moveIntent(fromRel, toRel, false));
            })();
            this.moveLocalOrUndo(fromRel, toRel, false, snapshot, () => records.dropSubtree(fromRel));
        }, { from: fromRel, to: toRel });
    }

    // The item was deleted or trashed in Proton Drive before its rename or move reached it. A local copy stays and
    // uploads as a new item from where it is now, so nothing is lost; an online-only one has nothing left to move, and
    // the user is told, unless it was deleted here too (a trash of it follows), which is all the user wanted of it.
    private async afterMoveSourceGone(op: Exclude<RemoteOp, { kind: 'trash' }>): Promise<'next'> {
        await this.inAvailabilityRun(async () => {
            const trashFollows = this.trashFollows(op);
            const fresh = this.journal.get(op.id);
            const toPath = fresh && fresh.kind !== 'trash' ? fresh.toPath : op.toPath;
            const record = this.stateDb.getItemByPath(toPath);
            const hasLocalCopy = record?.nodeUid === op.nodeUid && (await this.existsLocally(toPath));
            this.stateDb.connection.transaction(() => {
                if (record?.nodeUid === op.nodeUid) {
                    this.stateDb.removeItemByPath(toPath);
                }
                this.journal.complete(op.id);
                this.indexWrite(() => this.index.removeSubtree(op.nodeUid));
            })();
            this.givenUpMoves.delete(op.nodeUid);
            if (hasLocalCopy) {
                this.stateDb.logActivity({
                    action: 'sync',
                    localRelPath: toPath,
                    details: `${toPath} was deleted from Proton Drive before its rename reached it, so it uploads again as a new item`,
                });
            } else if (!trashFollows) {
                this.tellUser(
                    'sync',
                    'Proton Drive: rename not applied',
                    toPath,
                    `${toPath} could not be renamed or moved in Proton Drive: it was deleted there`,
                );
            }
        }, 'a rename or move sent to Proton Drive');
        return 'next';
    }

    private tellUser(action: 'sync' | 'conflict' | 'error', title: string, relPath: string, notice: string): void {
        this.stateDb.logActivity({ action, localRelPath: relPath, details: notice });
        sendDesktopNotification({
            title,
            body: notice,
            urgency: 'normal',
            enabled: this.stateDb.getSettings().notificationsEnabled,
        });
    }

    get remoteIndex(): RemoteIndex {
        return this.index;
    }

    get availability(): AvailabilityPolicy {
        return this.policy;
    }

    // Pin, free, hide or unhide an item of My files by its path ('' is the whole drive, for pin and free only). The
    // changes run one at a time on availabilityRun, in the order asked; asking again about the same item supersedes
    // what is still waiting or running for it. Nothing in a turn reads from Proton Drive, so other changes and local
    // change handling don't wait for that: the item is looked for there before its turn, and a pin's download and an
    // unhide's read of what it unhid run after it. A sync pass never holds the queue, only steps of it do (a removal
    // after a delete in Proton Drive, say), so a change doesn't wait for a pass either. Rejects with
    // `Not in Proton Drive: <path>` for a path the remote index doesn't hold.
    // keepPinned (a free only): what is marked Always keep below the item keeps its mark and its files (#296).
    async setAvailability(
        relPath: string,
        action: AvailabilityAction,
        opts: { keepPinned?: boolean } = {},
    ): Promise<AvailabilityResult> {
        this.catchUpPending = false; // What it does is left to a walk, not to a catch-up from the events
        if (this.holding()) {
            throw new Error(BUSY_MOVING);
        }
        await this.refuseUntilAccountChecked();
        if (this.holding()) {
            throw new Error(BUSY_MOVING); // again: a move of the files may have begun while it looked
        }
        this.refuseWhileFilesGone();
        return this.tracked(() => this.setAvailabilityNow(relPath, action, opts.keepPinned === true));
    }

    private async setAvailabilityNow(
        relPath: string,
        action: AvailabilityAction,
        keepPinned: boolean,
    ): Promise<AvailabilityResult> {
        if (!AVAILABILITY_ACTIONS.includes(action)) {
            throw new Error(`Unknown availability action: ${action}`);
        }
        if (keepPinned && action !== 'free') {
            throw new Error(`keepPinned goes only with free, not ${action}`);
        }
        if (relPath === '' && (action === 'hide' || action === 'unhide')) {
            throw new Error(`Can't ${action} the whole of Proton Drive: only pin, keep, unpin and free apply to it`);
        }
        const what = `${action} ${relPath || '/my-files'}`;
        const timing: AvailabilityTiming = { askedAt: performance.now(), queuedAt: null, turnAt: null, readMs: 0, downloadMs: null };
        const asked = this.askAvailability(this.index.getByPath(relPath)?.uid);
        const pinned: { stillAsked: (() => boolean) | null } = { stillAsked: null };
        const unhid: { uid: string | null } = { uid: null };
        let ahead = '';
        const earlier = this.availabilityEntry;
        let entered!: () => void;
        this.availabilityEntry = new Promise<void>((resolve) => (entered = resolve));
        try {
            // Found in Proton Drive before its turn, so that no other change waits while it is looked for there (a
            // failure is met again in its turn, which looks again, finding it at once unless it moved meanwhile). Then it
            // takes its turn after the changes asked for before it.
            await this.readingFromCloud(timing, () => this.indexPathFromCloud(relPath)).catch(() => {});
            await earlier;
            ahead = this.turnsAhead();
            if (ahead) {
                this.logger.info(`${capitalize(what)}: waits for its turn behind ${ahead}`);
            }
            timing.queuedAt = performance.now();
            const turn = this.inAvailabilityRun(async () => {
                timing.turnAt = performance.now();
                await this.readingFromCloud(timing, () => this.indexPathFromCloud(relPath));
                const entry = this.index.getByPath(relPath);
                if (!entry || isProvisional(entry.uid)) {
                    throw new Error(`Not in Proton Drive: ${relPath}`);
                }
                // The path may lead to another node by now (a move in the cloud); then this ask is about that one
                const ask = asked && asked.uid === entry.uid ? asked.n : this.askAvailability(entry.uid)!.n;
                const current = () => this.availabilityAsks.get(entry.uid) === ask;
                if (!current()) {
                    return this.availabilityResult(relPath); // Asked again since: the later ask decides
                }
                switch (action) {
                    case 'pin':
                    case 'keep': {
                        // A keep of a hidden item unhides it first, as an unhide does, in the same turn
                        const unhiding = action === 'keep' && this.hasOwnHide(relPath);
                        if (unhiding) {
                            await this.dropRecordsWithoutFiles(relPath);
                            unhid.uid = entry.uid;
                        }
                        this.stateDb.connection.transaction(() => {
                            if (relPath === '') {
                                this.stateDb.deleteMeta(PIN_ROOT_ON_FIRST_SYNC); // An explicit choice wins over the default
                            }
                            if (unhiding) {
                                this.policy.setHide(entry.uid, null);
                            }
                            this.policy.setPin(entry.uid, 'pinned', true);
                        })();
                        pinned.stillAsked = current;
                        return this.availabilityResult(relPath);
                    }
                    case 'free':
                        return this.freeUpSpace(relPath, entry.uid, current, keepPinned);
                    case 'unpin':
                        // Only the mark: nothing is downloaded, removed or uploaded for it
                        this.stateDb.connection.transaction(() => {
                            if (relPath === '') {
                                this.stateDb.deleteMeta(PIN_ROOT_ON_FIRST_SYNC); // An explicit choice wins over the default
                            }
                            this.policy.setPin(entry.uid, 'unpinned', false);
                        })();
                        return this.availabilityResult(relPath);
                    case 'hide':
                        return this.hide(relPath, entry.uid, current, false);
                    case 'unhide':
                        if (await this.unhide(relPath, entry.uid)) {
                            unhid.uid = entry.uid;
                        }
                        return this.availabilityResult(relPath);
                }
            }, what);
            entered();
            const result = await turn;
            // Not a pin, or asked again since (a free, say): no download
            let listedAll = false;
            if (pinned.stillAsked?.()) {
                const downloadFrom = performance.now();
                listedAll = await this.downloadPinned(relPath);
                timing.downloadMs = performance.now() - downloadFrom;
            }
            if (unhid.uid !== null && !listedAll) {
                // Read after its turn, so that other changes don't wait for it; nothing below is acted on meanwhile
                // without a listing of its own (a pin's download lists what it goes into, a hide looks at the files).
                // A keep's download that went through all of it listed it already.
                await this.readingFromCloud(timing, () => this.readUnhidden(relPath, unhid.uid!));
            } else if (unhid.uid !== null) {
                this.stateEvents.touchSubtree(relPath); // As readUnhidden says it (#408)
            }
            if (unhid.uid !== null) {
                // Hidden, it went unwatched (a daemon started with it hidden never watched it), and a folder already here
                // raises no event of its own: without this, what is saved into it waited for a full pass. What it holds
                // already (made while it was hidden) is looked at too, unless the keep's download just went through it.
                await this.watcher.watchFolder(relPath, !listedAll);
            }
            this.logAvailabilityTiming(what, timing, ahead, null);
            return unhid.uid === null && timing.downloadMs === null ? result : this.availabilityResult(relPath);
        } catch (error: unknown) {
            this.logAvailabilityTiming(what, timing, ahead, error);
            throw error;
        } finally {
            entered();
        }
    }

    // Times a read from Proton Drive made for an availability change (see logAvailabilityTiming)
    private async readingFromCloud<T>(timing: AvailabilityTiming, read: () => Promise<T>): Promise<T> {
        const from = performance.now();
        try {
            return await read();
        } finally {
            timing.readMs += performance.now() - from;
        }
    }

    // One line in the log for each availability change once it is over: how long it took, how long it waited for its
    // turn on availabilityRun and behind what, how long it read from Proton Drive, and a pin's downloads
    private logAvailabilityTiming(what: string, timing: AvailabilityTiming, ahead: string, error: unknown): void {
        const now = performance.now();
        const waited = timing.queuedAt === null ? 0 : (timing.turnAt ?? now) - timing.queuedAt;
        const parts = [
            `waited ${formatSeconds(waited)} for its turn${ahead ? ` behind ${ahead}` : ''}`,
            `read from Proton Drive ${formatSeconds(timing.readMs)}`,
        ];
        if (timing.downloadMs !== null) {
            parts.push(`downloads ${formatSeconds(timing.downloadMs)}`);
        }
        const outcome = error === null ? 'done in' : 'failed after';
        const why = error === null ? '' : `: ${error instanceof Error ? error.message : String(error)}`;
        this.logger.info(`${capitalize(what)}: ${outcome} ${formatSeconds(now - timing.askedAt)} (${parts.join('; ')})${why}`);
    }

    // For the app's Free up space (#296): how many items below the top level are marked Always keep, and whether the
    // whole drive is, by its own mark or by the one a fresh install's first sync is still to make. Reads only.
    pinnedSummary(): { items: number; wholeDrive: boolean } {
        const { items, wholeDrive } = this.policy.pinnedSummary();
        return { items, wholeDrive: wholeDrive || this.stateDb.getMeta(PIN_ROOT_ON_FIRST_SYNC) === '1' };
    }

    // What is hidden from this computer, for the app's list with Unhide: each hidden item by its path, sorted, a hide
    // still waiting on uploads as hiding. Reads only.
    // How big an item is in Proton Drive, and how many files it holds, hidden or online-only or not: its subtree is
    // listed afresh, several folders at once, and only added up. Nothing is recorded (a hidden folder stays unlisted
    // in the index) nor changed, here or in Proton Drive. A size is the claimed size of each file's active revision,
    // as the index has it. Throws when the path isn't in Proton Drive.
    async remoteSize(relPath: string): Promise<{ size: number; files: number; folders: number }> {
        if (!this.auth.isLoggedIn()) {
            throw new Error('Not signed in');
        }
        const node = await this.remoteNodeAt(relPath.replace(/^\/+|\/+$/g, ''));
        if (node.type !== NodeType.Folder) {
            return { size: getClaimedSize(node) ?? 0, files: 1, folders: 0 };
        }
        const total = { size: 0, files: 0, folders: 0 };
        const slots = new Slots(SIZE_LISTING_CONCURRENCY);
        const walk = async (folder: NodeEntity): Promise<void> => {
            const children = await slots.run(() => listFolderChildren(this.sdk, folder));
            const below: Promise<void>[] = [];
            for (const child of children) {
                if (isUnsupportedRemoteNode(child) || syncableName(child) === null) {
                    continue; // Not a file here (Docs, Sheets, an unusable name), as in the index
                }
                if (child.type === NodeType.Folder) {
                    total.folders += 1;
                    below.push(walk(child));
                } else {
                    total.files += 1;
                    total.size += getClaimedSize(child) ?? 0;
                }
            }
            await Promise.all(below);
        };
        await walk(node);
        return total;
    }

    // The node at a path of My files: from the index when it has it, else found by name from the nearest folder above
    // that it has (a hidden folder's insides are never in it), listing one folder a level
    private async remoteNodeAt(relPath: string): Promise<NodeEntity> {
        const indexed = this.index.getByPath(relPath);
        if (indexed) {
            return this.sdk.getNode(indexed.uid);
        }
        const names = relPath === '' ? [] : relPath.split('/');
        let depth = names.length;
        while (depth > 0 && !this.index.getByPath(names.slice(0, depth).join('/'))) {
            depth--;
        }
        let node = depth === 0 ? await this.getRootFolder() : await this.sdk.getNode(this.index.getByPath(names.slice(0, depth).join('/'))!.uid);
        for (const name of names.slice(depth)) {
            if (node.type !== NodeType.Folder) {
                throw new Error(`Not in Proton Drive: ${relPath}`);
            }
            const next = (await listFolderChildren(this.sdk, node)).find((child) => syncableName(child) === name);
            if (!next) {
                throw new Error(`Not in Proton Drive: ${relPath}`);
            }
            node = next;
        }
        return node;
    }

    hiddenItems(): Array<{ path: string; state: 'hidden' | 'hiding' }> {
        return this.policy
            .hiddenItems()
            .map(({ relPath, hide }) => ({ path: relPath, state: hide === 'pending' ? 'hiding' : 'hidden' }));
    }

    // The availability of an item of My files by its path, for `status <path>`. A path the remote index doesn't hold
    // resolves through its nearest indexed folder only while it exists on this computer (new local items aren't indexed
    // until they are uploaded, ruling R3); otherwise this rejects with `Not in Proton Drive: <path>`.
    // A symbolic link (or anything inside one) isn't synced, whatever Proton Drive has at its name (#540, #590).
    async availabilityOf(relPath: string): Promise<ItemAvailability | 'not synced' | 'this computer only'> {
        if (relPath !== '') {
            let link: string | null = null;
            try {
                link = this.symlinkIn(relPath);
            } catch {
                // An unsafe path: Not in Proton Drive below
            }
            if (link !== null) {
                return 'not synced';
            }
        }
        if (!this.index.getByPath(relPath) && !(await this.existsInSyncFolder(relPath))) {
            throw new Error(`Not in Proton Drive: ${relPath}`);
        }
        // Made here in a frozen folder, and not published: it stays on this computer, whatever is kept around it
        if (relPath !== '' && frozenEntryHolding(relPath) !== null && (await this.existsInSyncFolder(relPath))) {
            return 'this computer only';
        }
        return this.policy.stateOf(relPath);
    }

    // `proton_drive publish <path>`: an entry made here in a publishable frozen folder (see syncScope.ts) goes to Proton
    // Drive, with all it holds, as any new item does. It is recorded as published (kept across restarts, see PUBLISHED_ENTRIES), so
    // the sync scope takes it in from now on, then it and what it holds are looked at as the watcher's reports are, at
    // once: the watcher ignored them while they stayed here, and starts watching the folder. Nothing is overwritten or
    // trashed for it: a cloud item of the same name met meanwhile is decided by the conflict handling, as for any new file.
    // Refused, with why, for anything but an entry of a publishable frozen folder (PROTONDRIVE_PUBLISHABLE; unset, none)
    // that is here (a folder or a file, not a link) and whose folder syncs; one Proton Drive has already is said so and left as it is. Answers before the uploads end.
    async publish(relPath: string): Promise<PublishResult> {
        if (this.holding()) {
            throw new Error(BUSY_MOVING);
        }
        await this.refuseUntilAccountChecked();
        if (this.holding()) {
            throw new Error(BUSY_MOVING); // again: a move of the files may have begun while it looked
        }
        this.refuseWhileFilesGone();
        const rel = relPath.replace(/^\/+|\/+$/g, '');
        const cant = `Can't publish ${rel || '/my-files'}`;
        if (rel === '' || !isSafeRelPath(rel)) {
            throw new Error(`${cant}: name a file or folder in a frozen folder (PROTONDRIVE_FROZEN)`);
        }
        if (outsideSyncOnly(rel)) {
            throw new Error(`${cant}: it is outside the folders that sync (PROTONDRIVE_SYNC_ONLY)`);
        }
        const { publishable } = currentSyncScope();
        if (publishable.length === 0) {
            throw new Error(`${cant}: no folder allows publishing (PROTONDRIVE_PUBLISHABLE): none is set`);
        }
        const onlyThese = `only entries of ${publishable.join(', ')} are`;
        const folder = path.posix.dirname(rel);
        if (isFrozenEntry(rel) && !isPublishableEntry(rel)) {
            throw new Error(`${cant}: entries of ${folder} aren't published here (PROTONDRIVE_PUBLISHABLE): ${onlyThese}`);
        }
        // What keeps it here, when it isn't an entry of a publishable folder, or keeps that folder here
        const holder = frozenEntryHolding(isPublishableEntry(rel) ? folder : rel);
        if (holder !== null && holder !== rel) {
            throw new Error(
                isPublishableEntry(holder)
                    ? `${cant}: only an entry of a publishable folder is published, with all it holds, and this is inside ${holder}, which stays on this computer: publish ${holder}`
                    : `${cant}: ${holder} stays on this computer, and isn't publishable (PROTONDRIVE_PUBLISHABLE): ${onlyThese}`,
            );
        }
        if (!isPublishableEntry(rel)) {
            throw new Error(`${cant}: it is not an entry of a publishable frozen folder, so nothing keeps it here: it syncs as anything else does`);
        }
        let link: string | null;
        try {
            link = this.symlinkIn(rel);
        } catch {
            link = null;
        }
        if (link !== null) {
            throw new Error(`${cant}: ${link} is a symbolic link, which is never synced`);
        }
        if (!(await this.existsInSyncFolder(rel))) {
            throw new Error(`${cant}: it isn't on this computer`);
        }
        if (this.index.getByPath(rel) !== null) {
            return { state: 'in-cloud', message: `${rel} is in Proton Drive already: it syncs as it is, nothing to publish` };
        }
        const already = this.published.has(rel);
        if (!already) {
            const next = new Set(this.published).add(rel);
            this.stateDb.setMeta(PUBLISHED_ENTRIES, JSON.stringify([...next].sort()));
            this.published.add(rel); // Recorded first: what is in the scope from now on stays in it after a restart
            this.logger.info(`Published ${rel}: it uploads to Proton Drive, with all it holds`);
        }
        this.stateEvents.touchSubtree(rel);
        void this.uploadPublished(rel).catch((error: unknown) => {
            this.logger.warn(`Publishing ${rel}: ${error instanceof Error ? error.message : String(error)}; the next sync pass uploads it`);
        });
        return already
            ? { state: 'already-published', message: `${rel} is published already: it uploads to Proton Drive, or is there` }
            : { state: 'published', message: `${rel} is published: it uploads to Proton Drive now, with all it holds` };
    }

    // A published entry and what it holds, looked at as the watcher's reports are (see publish): the folder watched, then
    // each folder made in Proton Drive before what it holds, and the files uploaded several at once (see
    // handleLocalFileChange). Links are never followed (each is skipped as the watcher's report of one would be).
    private async uploadPublished(relPath: string): Promise<void> {
        const st = await lstat(this.localPath(relPath)).catch(() => null);
        if (st?.isDirectory()) {
            await this.watcher.watchFolder(relPath);
        }
        await this.handleLocalFileChange(relPath);
        if (!st?.isDirectory()) {
            return;
        }
        const files: Promise<void>[] = [];
        const walk = async (folderRel: string): Promise<void> => {
            const entries = await readdir(this.localPath(folderRel), { withFileTypes: true }).catch(() => []);
            for (const entry of entries) {
                const childRel = `${folderRel}/${entry.name}`;
                if (!isSafeRelPath(childRel)) {
                    continue;
                }
                if (entry.isDirectory()) {
                    await this.handleLocalFileChange(childRel);
                    await walk(childRel);
                } else {
                    files.push(this.handleLocalFileChange(childRel));
                }
            }
        };
        await walk(relPath);
        await Promise.all(files);
    }

    // The children of a folder of My files as Proton Drive has them, for the app's Choose files (#569), folders first,
    // each with its state here (see RemoteChild). Read from the cloud, never recorded: not in the remote index, the
    // records, the skipped names or the log, so it lists below a hidden folder (which the index never holds) without
    // changing what is hidden for the sync. The folder is found from its nearest indexed folder by listing down. Docs and
    // Sheets, and names that can't be one on this computer, are left out as the index leaves them out (entryFromNode).
    // Rejects with `Not in Proton Drive: <path>`, or `Not a folder: <path>` for a file.
    async remoteChildren(relPath: string): Promise<RemoteChild[]> {
        const folder = await this.remoteFolderAt(relPath);
        const children = (await listFolderChildren(this.sdk, folder)).flatMap((child) => {
            const entry = entryFromNode(child, relPath);
            if (!entry) {
                return [];
            }
            const state = this.remoteChildState(entry.relPath, entry.type);
            const out: RemoteChild =
                entry.type === 'folder' ? { name: entry.name, type: 'folder', state } : { name: entry.name, type: 'file', size: entry.size, state };
            return [out];
        });
        return children.sort((a, b) =>
            a.type !== b.type ? (a.type === 'folder' ? -1 : 1) : a.name < b.name ? -1 : a.name > b.name ? 1 : 0,
        );
    }

    private remoteChildState(relPath: string, type: 'file' | 'folder'): RemoteChild['state'] {
        if (this.policy.hiddenBy(relPath)) {
            return 'hidden';
        }
        if (type === 'folder' && this.policy.hiddenWithin(relPath).length > 0) {
            return 'partly';
        }
        switch (this.policy.stateOf(relPath)) {
            case 'online-only':
                return 'online';
            case 'partial':
                return 'some';
            default:
                return 'here';
        }
    }

    // An item not in the index yet (a first sync paused, or not got to: Choose files shows what Proton Drive has), found
    // by listing down from its nearest indexed folder, each listing recorded as a pass records it, so that it can be
    // hidden, pinned, freed or unhidden. Nothing below a hidden folder is listed, as the index never holds it there; an
    // item Proton Drive hasn't got is left out, for the caller's "Not in Proton Drive".
    private async indexPathFromCloud(relPath: string): Promise<void> {
        if (relPath === '' || this.index.getByPath(relPath)) {
            return;
        }
        const segments = relPath.split('/');
        if (segments.some((segment) => remoteNameProblem(segment) !== null)) {
            return;
        }
        let depth = segments.length - 1;
        let entry: RemoteIndexEntry | null = null;
        for (; depth > 0; depth--) {
            entry = this.index.getByPath(segments.slice(0, depth).join('/'));
            if (entry && !isProvisional(entry.uid)) {
                break;
            }
            entry = null;
        }
        if (depth > 0 && entry?.type !== 'folder') {
            return;
        }
        let folderRel = depth > 0 ? segments.slice(0, depth).join('/') : '';
        if (folderRel !== '' && this.policy.hiddenBy(folderRel)) {
            return;
        }
        let node: NodeEntity;
        try {
            node = entry ? await this.sdk.getNode(entry.uid) : await this.getRootFolder();
        } catch (error: unknown) {
            if (error instanceof ValidationError) {
                return;
            }
            throw error;
        }
        for (let i = depth; i < segments.length; i++) {
            const children = await listFolderChildren(this.sdk, node);
            if (!this.recordListing(node, folderRel, children)) {
                return;
            }
            const nextRel = childRel(folderRel, segments[i]);
            if (i === segments.length - 1 || this.policy.hiddenBy(nextRel)) {
                return;
            }
            const child = children.find((c) => !isUnsupportedRemoteNode(c) && syncableName(c) === segments[i]);
            if (!child || child.type !== NodeType.Folder) {
                return;
            }
            node = child;
            folderRel = nextRel;
        }
    }

    // The folder node at a path of My files, found by listing down from its nearest indexed folder; reads only.
    private async remoteFolderAt(relPath: string): Promise<NodeEntity> {
        const notThere = () => new Error(`Not in Proton Drive: ${relPath}`);
        const segments = relPath === '' ? [] : relPath.split('/');
        if (segments.some((segment) => remoteNameProblem(segment) !== null)) {
            throw notThere();
        }
        let depth = segments.length;
        let entry: RemoteIndexEntry | null = null;
        for (; depth > 0; depth--) {
            entry = this.index.getByPath(segments.slice(0, depth).join('/'));
            if (entry && !isProvisional(entry.uid)) {
                break;
            }
            entry = null;
        }
        let node: NodeEntity;
        if (entry) {
            if (entry.type !== 'folder') {
                throw new Error(`Not a folder: ${relPath}`);
            }
            try {
                node = await this.sdk.getNode(entry.uid);
            } catch (error: unknown) {
                if (error instanceof ValidationError) {
                    throw notThere(); // Gone from Proton Drive since it was indexed
                }
                throw error;
            }
        } else {
            node = await this.getRootFolder();
        }
        for (const segment of segments.slice(depth)) {
            const child = (await listFolderChildren(this.sdk, node)).find(
                (c) => !isUnsupportedRemoteNode(c) && syncableName(c) === segment,
            );
            if (!child) {
                throw notThere();
            }
            if (child.type !== NodeType.Folder) {
                throw new Error(`Not a folder: ${relPath}`);
            }
            node = child;
        }
        if (node.type !== NodeType.Folder) {
            throw new Error(`Not a folder: ${relPath}`);
        }
        return node;
    }

    // Like existsLocally, for a path from outside the engine: one that could lead out of the sync folder is not in it.
    private async existsInSyncFolder(relPath: string): Promise<boolean> {
        let fullPath: string;
        try {
            fullPath = this.localPath(relPath);
        } catch {
            return false;
        }
        return lstat(fullPath).then(
            () => true,
            () => false,
        );
    }

    private askAvailability(uid: string | undefined): { uid: string; n: number } | null {
        if (!uid) {
            return null;
        }
        const n = (this.availabilityAsks.get(uid) ?? 0) + 1;
        this.availabilityAsks.set(uid, n);
        return { uid, n };
    }

    // `what` names the step for the log of the changes that wait behind it (see turnsAhead)
    private inAvailabilityRun<T>(step: () => Promise<T>, what = 'other sync work'): Promise<T> {
        const turn = { what };
        this.availabilityTurns.push(turn);
        const run = this.availabilityRun.then(step).finally(() => {
            this.availabilityTurns.splice(this.availabilityTurns.indexOf(turn), 1);
        });
        this.availabilityRun = run.then(
            () => {},
            () => {},
        );
        return run;
    }

    // What a step put on availabilityRun now would wait behind, in order, each kind once with how many there are
    private turnsAhead(): string {
        const counts = new Map<string, number>();
        for (const { what } of this.availabilityTurns) {
            counts.set(what, (counts.get(what) ?? 0) + 1);
        }
        return [...counts].map(([what, n]) => (n > 1 ? `${what} (×${n})` : what)).join(', ');
    }

    private availabilityResult(relPath: string, kept: string[] = [], refused: string | null = null): AvailabilityResult {
        return { state: this.policy.stateOf(relPath), kept, refused };
    }

    // Drops records for a removal of local copies (each just before its file goes). The records are kept aside so
    // that one whose file stayed after all, because it changed at the very last moment, can be put back: without it an
    // edit would read as a conflict on the next sync, kept as a conflict copy beside the cloud version.
    private recordDropper(takenAway: TakenAway) {
        const dropped = new Map<string, SyncedItemRecord>();
        return {
            drop: (relPath: string) => {
                const record = this.stateDb.getItemByPath(relPath);
                if (record) {
                    dropped.set(relPath, record);
                }
                takenAway.paths.add(relPath);
                this.stateDb.removeItemByPath(relPath);
            },
            dropSubtree: (relPath: string) => {
                takenAway.subtrees.add(relPath);
                this.stateDb.removeItemByPath(relPath);
            },
            // Only notes a subtree whose records are gone already
            noteSubtree: (relPath: string) => {
                takenAway.subtrees.add(relPath);
            },
            putBack: async (stayed: string[]) => {
                for (const relPath of stayed) {
                    const record = dropped.get(relPath);
                    if (record && !this.stateDb.getItemByPath(relPath) && (await this.existsLocally(relPath))) {
                        this.stateDb.upsertItem(record);
                    }
                }
            },
        };
    }

    // Drops the records at or below relPath whose local copies are gone: any of them would read as the user deleting
    // that item, and trash it in the cloud.
    private async dropRecordsWithoutFiles(relPath: string): Promise<void> {
        for (const item of this.stateDb.getItemsUnder(relPath)) {
            if (!(await this.existsLocally(item.localRelPath))) {
                this.stateDb.removeItemByPath(item.localRelPath);
            }
        }
    }

    // Brings a just pinned item down now: its folders as plain local folders (online-only in the app) and then the
    // item, or its whole subtree. It is marked as syncing meanwhile, so the full sync leaves it alone. A failure is
    // logged; the pin stands and the next sync tries again. Whether it went through all of the item, each folder of it
    // listed and recorded in the remote index (a folder it doesn't sync, an ignored one, as a sync pass leaves it).
    private async downloadPinned(relPath: string): Promise<boolean> {
        const settings = this.stateDb.getSettings();
        if (settings.paused || !this.auth.isLoggedIn()) {
            return false; // The next sync brings it down
        }
        if (relPath === '') {
            await this.reconcileNow();
            return false;
        }
        // The exact path (names can end in a space), so the full sync skips it and the finally below clears it
        this.syncingFolders.add(relPath);
        this.state = 'syncing';
        try {
            const entry = this.index.getByPath(relPath);
            if (!entry) {
                return false;
            }
            const node = await this.sdk.getNode(entry.uid);
            for (let slash = relPath.indexOf('/'); slash !== -1; slash = relPath.indexOf('/', slash + 1)) {
                this.watcher.suppressPath(relPath.slice(0, slash));
            }
            const localFullPath = this.localPath(relPath);
            const symlinkRel = this.symlinkIn(relPath);
            if (symlinkRel !== null) {
                this.noteSkippedSymlink(symlinkRel);
                return false;
            }
            await ensureNoSymlinkDir(this.localRoot(), parentOf(relPath), this.mayMakeFolder);
            const st = await lstat(localFullPath).catch(() => null);
            const localInfo =
                st && (st.isDirectory() || st.isFile())
                    ? { isDirectory: st.isDirectory(), size: st.isDirectory() ? 0 : st.size, mtimeMs: st.mtimeMs, ctimeMs: st.ctimeMs }
                    : undefined;
            const remoteMap = new Map<string, NodeEntity>([[relPath, node]]);
            const onlineOnly: OnlineOnlyFolder[] = [];
            const failed: SyncFailure[] = [];
            let walked = node.type !== NodeType.Folder;
            const noRecordsBefore = !this.stateDb.hasItemsUnder(relPath);
            this.currentAction = `Syncing ${relPath}`;
            await this.observingLocal(async (since) => {
                await this.reconcileSinglePath(
                    relPath,
                    node,
                    localInfo,
                    this.stateDb.getItemByPath(relPath) ?? undefined,
                    remoteMap,
                    settings,
                    since,
                );
                const isLocalFolder = await lstat(localFullPath).then(
                    (s) => s.isDirectory(),
                    () => false,
                );
                if (node.type === NodeType.Folder && isLocalFolder) {
                    // Nothing of it was here, neither a copy nor a record: its files come down while the walk goes on
                    const downloads = !localInfo && noRecordsBefore ? new WalkDownloads() : undefined;
                    try {
                        await this.reconcileDirectoryIncremental(node, relPath, remoteMap, settings, since, onlineOnly, failed, {
                            fetchAhead: false,
                            downloads,
                        });
                    } finally {
                        await downloads?.settled().catch(() => {}); // None is left going, however the walk ended
                    }
                    await downloads?.settled(); // Its first failure that ends a pass ends the pin
                    walked = true;
                }
            });
            // A pin always reads its own subtree in full
            await this.crawlOnlineOnly(onlineOnly);
            return walked && failed.length === 0 && !this.stateDb.getSettings().paused;
        } catch (error: unknown) {
            this.logger.warn(`Could not download ${relPath} now; the next sync tries again: ${error}`);
            return false;
        } finally {
            this.syncingFolders.delete(relPath);
            if (!this.reconcileRunning && this.syncingFolders.size === 0) {
                this.currentAction = null;
                this.state = this.stateDb.getSettings().paused ? 'paused' : 'idle';
                void this.syncQuickAfterPass(); // Changes in Proton Drive that came meanwhile
            }
        }
    }

    // Free up space: the item becomes online-only, and its local copies go where they are exactly what Proton Drive
    // holds. Anything else (ignored, not a regular file, new or edited, or changed while this runs) stays, with its
    // record, and the user is told. Without keepPinned the marks below the item go too; with it (#296) they stay, and
    // what they keep is left alone, untouched: a free inside a kept folder still frees there.
    private async freeUpSpace(
        relPath: string,
        uid: string,
        current: () => boolean,
        keepPinned: boolean,
    ): Promise<AvailabilityResult> {
        this.stateDb.connection.transaction(() => {
            if (relPath === '') {
                this.stateDb.deleteMeta(PIN_ROOT_ON_FIRST_SYNC); // An explicit choice wins over the default
            }
            this.policy.setPin(uid, 'unpinned', !keepPinned);
        })();
        const settings = this.stateDb.getSettings();
        const scan = await scanLocalCopies({
            syncDir: this.localRoot(),
            relPath,
            ignorePatterns: settings.ignorePatterns,
            stopAtFirst: false,
            isUnchangedSyncedCopy: (rel, fullPath, st) => this.isUnchangedSyncedCopy(rel, fullPath, st),
        });
        if (!current()) {
            return this.availabilityResult(relPath); // Asked again while it was being looked at: that ask decides
        }
        // With keepPinned, what is still marked Always keep is left out of the removal, so nothing of it is touched, its
        // records included. Leaving it out, rather than adding it to `keep`, matters: `keep` also keeps everything inside
        // a kept folder, and a file freed by hand inside a kept folder is to go. The folders that hold something kept
        // stay, as they aren't empty.
        const entries = keepPinned ? scan.entries.filter((entry) => !this.policy.isPinned(entry.relPath)) : scan.entries;
        const holdingKept = new Set<string>();
        if (entries.length < scan.entries.length) {
            const removing = new Set(entries.map((entry) => entry.relPath));
            for (const { relPath: keptPath } of scan.entries) {
                if (!removing.has(keptPath)) {
                    for (let slash = keptPath.lastIndexOf('/'); slash > 0; slash = keptPath.lastIndexOf('/', slash - 1)) {
                        holdingKept.add(keptPath.slice(0, slash));
                    }
                }
            }
        }
        // What exists only here is kept, but a Mac's .DS_Store files (isFreeDisposable), removed as the rest is: only while
        // unchanged since the scan
        const keep = new Set<string>();
        for (const item of scan.localOnly) {
            if (!(await isFreeDisposable(this.localRoot(), item))) {
                keep.add(item.relPath);
            }
        }
        if (!current()) {
            return this.availabilityResult(relPath);
        }
        const removal = await this.whileRemoving(async (records) => {
            const result = await removeScannedEntries({
                syncDir: this.localRoot(),
                entries,
                keep,
                mode: 'keep-changed',
                dropRecord: records.drop,
                shouldContinue: () => current() && !this.policy.isPinned(relPath),
            });
            await records.putBack(result.kept);
            return result;
        });
        this.clearMissingPendingUploadsWithin(relPath);
        // Its files waiting for room aren't to come any more (one still kept below it waits again from the next pass on),
        // and what went may have made room for others
        for (const waiting of [...this.waitingForRoom.keys()]) {
            if (relPath === '' || isWithin(waiting, relPath)) {
                this.forgetWaitingForRoom(waiting);
            }
        }
        this.roomMayHaveCome();
        // A folder left because it holds something kept isn't what the user is told stayed: only what isn't in Proton
        // Drive yet is
        const kept = removal.kept.filter((p) => !holdingKept.has(p));
        if (entries.length > removal.kept.length) {
            this.stateDb.logActivity({
                action: 'free-up',
                localRelPath: relPath || '/',
                details: 'Freed up space (removed the local copies; kept in Proton Drive)',
            });
        }
        // The kept things themselves, not the folders holding them, and not the engine's own downloads in progress
        const stayed = kept
            .filter((p) => !isEngineTempName(path.posix.basename(p)) && !kept.some((q) => q.startsWith(`${p}/`)))
            .sort();
        if (stayed.length > 0) {
            const message = `${stayed.length} item(s) in ${relPath || 'your Proton Drive folder'} stayed on this computer because they aren't in Proton Drive yet (e.g. ${stayed[0]})`;
            this.stateDb.logActivity({ action: 'sync', localRelPath: relPath || '/', details: message });
            sendDesktopNotification({
                title: 'Proton Drive: some items stayed on this computer',
                body: message,
                urgency: 'normal',
                enabled: settings.notificationsEnabled,
            });
        }
        return this.availabilityResult(relPath, kept);
    }

    // Hide: waits as 'hiding' while the item holds new or edited files, which keep uploading. Then what it holds that
    // can never be uploaded (ignored, or not a regular file) goes: removed when nothing is lost with it (disposable.ts),
    // else moved to the desktop Trash (refused if it can't be). Then it is flagged hidden and its local copies go, all
    // or nothing. `rerun` is a pending hide being tried again after a sync.
    private async hide(
        relPath: string,
        uid: string,
        current: () => boolean,
        rerun: boolean,
    ): Promise<AvailabilityResult> {
        if (this.policy.hiddenBy(relPath)?.hide === 'hidden') {
            return this.availabilityResult(relPath); // Already hidden, by itself or by a folder above
        }
        const settings = this.stateDb.getSettings();
        const scan = await scanLocalCopies({
            syncDir: this.localRoot(),
            relPath,
            ignorePatterns: settings.ignorePatterns,
            stopAtFirst: false,
            isUnchangedSyncedCopy: (rel, fullPath, st) => this.isUnchangedSyncedCopy(rel, fullPath, st),
        });
        // What exists only here and can never be uploaded goes with it: removed when nothing is lost with it (a
        // node_modules, a .git all on its remote), else moved to the desktop Trash
        const disposable: string[] = [];
        const toTrash: string[] = [];
        for (const item of scan.localOnly) {
            if (item.reason !== 'not-in-cloud') {
                ((await isDisposable(this.localRoot(), item)) ? disposable : toTrash).push(item.relPath);
            }
        }
        // Looked at again, as the scan took a while: asked again (an unhide, say), moved, or no longer waiting to be
        // hidden means it stops here, having changed nothing
        if (
            !current() ||
            this.index.getByUid(uid)?.relPath !== relPath ||
            (rerun && !this.hasOwnHide(relPath, 'pending'))
        ) {
            return this.availabilityResult(relPath);
        }
        if (scan.localOnly.some((item) => item.reason === 'not-in-cloud')) {
            this.policy.setHide(uid, 'pending'); // Waits for the uploads; the sync after them finishes it
            return this.availabilityResult(relPath);
        }
        const blocker = await this.trashForHide(toTrash);
        if (blocker) {
            const refused = `Can't hide ${relPath}: ${blocker} exists only on this computer, and couldn't be moved to the Trash`;
            if (this.hasOwnHide(relPath)) {
                this.policy.setHide(uid, null); // A hide that was waiting can no longer happen
            }
            this.stateDb.logActivity({ action: 'error', localRelPath: relPath, details: refused });
            if (rerun) {
                sendDesktopNotification({
                    title: 'Proton Drive: folder not hidden',
                    body: refused,
                    urgency: 'normal',
                    enabled: settings.notificationsEnabled,
                });
            }
            return this.availabilityResult(relPath, [], refused);
        }
        this.policy.setHide(uid, 'hidden');
        for (const gone of disposable) {
            await rm(localPathIn(this.localRoot(), gone), { recursive: true, force: true });
            this.stateDb.logActivity({
                action: 'hide',
                localRelPath: gone,
                details: 'Removed with the hide: it exists only on this computer, and nothing is lost with it',
            });
        }
        const removal = await this.whileRemoving(async (records) => {
            const result = await removeScannedEntries({
                syncDir: this.localRoot(),
                entries: scan.entries,
                keep: new Set(),
                mode: 'all-or-nothing',
                dropRecord: records.drop,
                shouldContinue: () =>
                    current() && this.index.getByUid(uid)?.relPath === relPath && this.hasOwnHide(relPath, 'hidden'),
            });
            await records.putBack(result.kept);
            return result;
        });
        if (!removal.complete) {
            // Something changed, or it was called off: what is left waits as hiding, and is looked at again later
            if (this.hasOwnHide(relPath, 'hidden')) {
                this.policy.setHide(uid, 'pending');
            }
            return this.availabilityResult(relPath);
        }
        // Its local copy is gone, so no record under it may be left (say, for a file deleted while it was hiding)
        this.clearPendingUploadsWithin(relPath);
        await this.dropRecordsWithoutFiles(relPath);
        // Emit again after local removal completes so listeners (the file manager) observe the finished hide even if removal took >250ms (#408)
        this.stateEvents.touchSubtree(relPath);
        this.stateDb.logActivity({
            action: 'hide',
            localRelPath: relPath,
            details: 'Hidden from this computer (removed the local copy; kept in Proton Drive)',
        });
        return this.availabilityResult(relPath);
    }

    // Moves what a hide would otherwise lose to the desktop Trash, telling the user. Returns the first item it couldn't
    // move (the hide is then refused; what was moved before it stays in the Trash), or null.
    private async trashForHide(items: string[]): Promise<string | null> {
        for (const rel of items) {
            let moved = false;
            try {
                moved = await this.moveToDesktopTrash(localPathIn(this.localRoot(), rel));
            } catch {
                // Counts as not moved
            }
            if (!moved) {
                return rel;
            }
            const details = `${rel} existed only on this computer, so it was moved to your Trash`;
            this.stateDb.logActivity({ action: 'delete-local', localRelPath: rel, details });
            sendDesktopNotification({
                title: 'Proton Drive: moved to the Trash',
                body: details,
                urgency: 'normal',
                enabled: this.stateDb.getSettings().notificationsEnabled,
            });
        }
        return null;
    }

    // Whether the item itself (not a folder above it) carries a hide flag, of the given kind if one is given.
    private hasOwnHide(relPath: string, hide?: 'pending' | 'hidden'): boolean {
        const hidden = this.policy.hiddenBy(relPath);
        return hidden !== null && hidden.relPath === relPath && (hide === undefined || hidden.hide === hide);
    }

    // Unhide: the item comes back online-only. Records whose local copies are gone are dropped first: once the flag is
    // cleared they would read as the user deleting those files, and trash them in the cloud. Whether it was unhidden:
    // not when it isn't hidden, or is hidden by a folder above, which is what to unhide. What it holds is read again
    // afterwards (readUnhidden).
    private async unhide(relPath: string, uid: string): Promise<boolean> {
        if (!this.hasOwnHide(relPath)) {
            return false;
        }
        await this.dropRecordsWithoutFiles(relPath);
        this.stateDb.connection.transaction(() => {
            this.policy.setHide(uid, null);
            if (this.policy.isPinned(relPath)) {
                this.policy.setPin(uid, 'unpinned', true); // Online-only, even inside a pinned folder
            }
        })();
        return true;
    }

    // Nothing listed an item while it was hidden, so its part of the remote index is read again once it is unhidden,
    // out of the queue of availability changes and with listing turns of its own, not a sync pass's. It stops at a
    // folder hidden again meanwhile, and a listing is recorded only for a folder still where the index has it.
    private async readUnhidden(relPath: string, uid: string): Promise<void> {
        try {
            await this.indexRemoteSubtree(await this.sdk.getNode(uid), relPath, { slots: this.availabilityListingSlots });
        } catch (error: unknown) {
            this.logger.warn(`Could not read ${relPath} again for the remote index: ${error}`);
        }
        // Emit after re-indexing completes so the file manager sees the unhidden entry even if getNode/index took >250ms (#408)
        this.stateEvents.touchSubtree(relPath);
    }

    // Tries again every hide that was waiting for uploads, once a sync has run.
    private async completePendingHides(): Promise<void> {
        // Counted now, before waiting for a turn: a request about one of them made meanwhile (an unhide) supersedes it
        const askedBefore = new Map<string, number | undefined>();
        for (const relPath of this.policy.pendingHides()) {
            const uid = this.index.getByPath(relPath)?.uid;
            if (uid) {
                askedBefore.set(uid, this.availabilityAsks.get(uid));
            }
        }
        if (askedBefore.size === 0) {
            return;
        }
        await this.inAvailabilityRun(async () => {
            for (const relPath of this.policy.pendingHides()) {
                const uid = this.index.getByPath(relPath)?.uid;
                if (!uid || !askedBefore.has(uid) || this.stateDb.getSettings().paused) {
                    continue; // Pending only since this was asked for: tried after the next sync
                }
                const ask = askedBefore.get(uid);
                try {
                    await this.hide(relPath, uid, () => this.availabilityAsks.get(uid) === ask, true);
                } catch (error: unknown) {
                    this.logger.warn(`Could not finish hiding ${relPath}; trying again after the next sync: ${error}`);
                }
            }
        }, 'hides waiting for uploads');
    }

    private async getRootFolder(): Promise<NodeEntity> {
        if (this.rootNode) {
            return this.rootNode;
        }
        const generation = this.accountGeneration;
        const root = await this.sdk.getMyFilesRootFolder();
        if (generation === this.accountGeneration) {
            this.rootNode = root; // Not when stopped or started again meanwhile: it may be another account's (#35)
        }
        return root;
    }

    // The cloud folder that relPath goes into, made (with any missing above it) where Proton Drive doesn't have it. Each
    // one made or found by name for a folder of this computer is recorded (see recordFolderMadeFor): unrecorded, it
    // would be renamed or deleted here without its node.
    private async ensureParentFolderNode(
        relPath: string,
        remoteMap: Map<string, NodeEntity>,
        since: number,
    ): Promise<NodeEntity> {
        const dirRel = path.posix.dirname(relPath);
        const root = await this.getRootFolder();
        if (!dirRel || dirRel === '.') {
            return root;
        }

        const cached = remoteMap.get(dirRel);
        if (cached) {
            return cached;
        }

        const dbItem = this.stateDb.getItemByPath(dirRel);
        if (dbItem && dbItem.type === 'folder') {
            const existing = await this.sdk.getNode(dbItem.nodeUid).catch(() => null);
            if (existing) {
                remoteMap.set(dirRel, existing);
                return existing;
            }
        }

        // Down from the root, each folder: as the listing had it, as its record names it, or made by name. A recorded
        // folder whose node is gone from Proton Drive (deleted for good elsewhere, not yet removed here) is never made
        // again by name, at any depth, or the folder the other device deleted would come back: refused, and what was to
        // go in it stays here unrecorded, which that folder's removal keeps (#161). One of that name made since in the
        // cloud stands in for it, so a stale record never holds anything up for good
        const segments = dirRel.split('/').filter(Boolean);
        let currentParent = root;
        let currentRel = '';

        for (const seg of segments) {
            currentRel = currentRel ? `${currentRel}/${seg}` : seg;
            const foundInMap = remoteMap.get(currentRel);
            if (foundInMap) {
                currentParent = foundInMap;
                continue;
            }
            const recorded = this.stateDb.getItemByPath(currentRel);
            if (recorded?.type === 'folder') {
                const node = await this.sdk.getNode(recorded.nodeUid).then(
                    (found) => found,
                    (error: unknown) => {
                        if (error instanceof ValidationError) return null;
                        throw error;
                    },
                );
                if (node && !node.trashTime) {
                    remoteMap.set(currentRel, node);
                    currentParent = node;
                    continue;
                }
                if (!node) {
                    const parentUid = currentParent.uid;
                    const madeSince = (await listFolderChildren(this.sdk, currentParent)).find(
                        (child) => child.type === NodeType.Folder && getName(child) === seg && child.parentUid === parentUid,
                    );
                    if (!madeSince) {
                        throw new Error(`${currentRel} is gone from Proton Drive: nothing is put there`);
                    }
                    remoteMap.set(currentRel, madeSince);
                    currentParent = madeSince;
                    continue;
                }
                // In the Proton Drive trash: as it is (the callers that put things in it check that, #160)
                remoteMap.set(currentRel, node);
                currentParent = node;
                continue;
            }
            const { node: ensured, created } = await createRemoteFolder(this.sdk, currentParent, seg);
            remoteMap.set(currentRel, ensured);
            this.recordFolderMadeFor(currentRel, ensured, created, since);
            currentParent = ensured;
        }

        return currentParent;
    }

    private indexEntries(children: NodeEntity[], parentRelPath: string) {
        return children.flatMap((child) => {
            const entry = entryFromNode(child, parentRelPath);
            return entry ? [entry] : [];
        });
    }

    // The index is a cache: a listing is written only for a folder the index still holds at that path (so no orphan rows),
    // and a failed write is logged without aborting the sync.
    // A child whose name can't be one on this computer is left out, as entryFromNode leaves it out, and said
    // once (#536).
    private recordListing(folder: NodeEntity, relPath: string, children: NodeEntity[]): boolean {
        try {
            if (relPath !== '' && this.index.getByUid(folder.uid)?.relPath !== relPath) {
                return false;
            }
            for (const child of children) {
                this.skipsName(child, relPath);
            }
            // Docs and Sheets are not synced files, so the index leaves them out
            this.indexWrite(() => this.index.replaceChildren(folder.uid, relPath, this.indexEntries(children, relPath)));
            for (const child of children) {
                this.givenUpMoves.delete(child.uid);
            }
            return true;
        } catch (error: unknown) {
            this.logger.warn(`Failed to update the remote index for ${relPath || '/'}: ${error}`);
            return false;
        }
    }

    // Lists and records a remote folder's subtree in the index without touching disk or sync state. Returns whether the
    // whole subtree was recorded: false when paused, when the folder is not indexed at relPath, or when a listing failed
    // (that is logged, and the rest is still crawled). Nothing is listed below a hidden folder. The index leaves out
    // Proton Docs and Sheets, and nodes whose name can't be one on this computer (with what is in them, #536), so the
    // folders whose listing holds one are added to `unsupportedIn` when given.
    // With replayFirst (the sync pass's crawl of online-only folders), the renames and moves asked for during the pass
    // are sent before each folder is listed: between two listings, never while one is on its way, so no listing asked for before a
    // change is sent is recorded after it (#235). As one may have renamed, moved or deleted the folder, it is then taken
    // where the index has it now, by its uid, and skipped if the index no longer has it. Its listing is looked up that way
    // again once it is in: a rename or move made here meanwhile changed only where this computer has the folder
    // (none reached Proton Drive while the listing was out), so the listing is still the folder's own, recorded at its
    // new path; one deleted or hidden meanwhile is not recorded.
    // The listings of the next subfolders are fetched ahead of the crawl (see LISTINGS_AHEAD), and each is recorded when
    // the crawl gets to its folder, in the same order, if it is still fresh then; `fetched` is this folder's, fetched so
    // by the folder above.
    private async indexRemoteSubtree(
        node: NodeEntity,
        relPath: string,
        opts: { unsupportedIn?: Set<string>; replayFirst?: boolean; slots?: Slots } = {},
        fetched?: ListingAhead,
    ): Promise<boolean> {
        const { unsupportedIn, replayFirst = false, slots = this.listingAheadSlots } = opts;
        if (replayFirst) {
            await this.replayAskedDuringPass();
            relPath = this.index.getByUid(node.uid)?.relPath ?? relPath;
        }
        if (this.stateDb.getSettings().paused || this.index.getByUid(node.uid)?.relPath !== relPath) {
            return false;
        }
        if (this.policy.hiddenBy(relPath)?.hide === 'hidden') {
            return true;
        }
        let children: NodeEntity[];
        try {
            children = await this.listingWhenReached(node, fetched);
        } catch (error: unknown) {
            this.logger.warn(`Could not list ${relPath} for the remote index: ${error}`);
            return false;
        }
        if (replayFirst) {
            const now = this.index.getByUid(node.uid)?.relPath;
            if (now === undefined) {
                return false;
            }
            if (this.policy.hiddenBy(now)?.hide === 'hidden') {
                return true;
            }
            relPath = now;
        }
        if (!this.recordListing(node, relPath, children)) {
            return false;
        }
        // A child whose name can't be one on this computer (#536) is left out like a Doc: what holds one is never all here
        if (unsupportedIn && children.some((child) => entryFromNode(child, relPath) === null)) {
            unsupportedIn.add(relPath);
        }
        const subfolders: Array<{ node: NodeEntity; relPath: string }> = [];
        for (const child of children) {
            const name = syncableName(child);
            if (child.type === NodeType.Folder && name !== null) {
                subfolders.push({ node: child, relPath: childRel(relPath, name) });
            }
        }
        let complete = true;
        await this.intoSubfolders(
            subfolders,
            true,
            async (sub, subFetched) => {
                complete = (await this.indexRemoteSubtree(sub.node, sub.relPath, opts, subFetched)) && complete;
            },
            slots,
        );
        return complete;
    }

    // Goes into each of `subfolders` in turn, through `goInto`, which answers 'stop' to go no further. With fetchAhead, the
    // listings of the next LISTINGS_AHEAD are fetched while it is in the one before them (by position), each handed to
    // goInto with its folder, and those not used yet are held to that many: none is left running once this is over,
    // however that ends, as the folder above waits for none. They take their turns on `slots`: a sync pass's own, unless
    // given others.
    private async intoSubfolders<T extends { node: NodeEntity; relPath: string }>(
        subfolders: readonly T[],
        fetchAhead: boolean,
        goInto: (sub: T, fetched: ListingAhead | undefined) => Promise<'stop' | void>,
        slots: Slots = this.listingAheadSlots,
    ): Promise<void> {
        const ahead = new Map<number, ListingAhead>();
        const onTheirWay = new Set<Promise<unknown>>();
        let aheadUpTo = 0; // Those before it were fetched ahead, or the walk got to them first
        try {
            for (const [i, sub] of subfolders.entries()) {
                const fetched = ahead.get(i);
                ahead.delete(i);
                if (fetchAhead && this.listingsAhead > 0) {
                    for (aheadUpTo = Math.max(aheadUpTo, i + 1); aheadUpTo <= i + this.listingsAhead; aheadUpTo += 1) {
                        const next = subfolders[aheadUpTo];
                        if (!next) {
                            break;
                        }
                        const listing = this.fetchListingAhead(next.node, next.relPath, slots);
                        ahead.set(aheadUpTo, listing);
                        onTheirWay.add(listing.children);
                        void listing.children.then(() => onTheirWay.delete(listing.children));
                    }
                }
                try {
                    if ((await goInto(sub, fetched)) === 'stop') {
                        return;
                    }
                } finally {
                    if (fetched) {
                        fetched.cancelled = true; // Not asked for now, if its turn hasn't come yet
                    }
                }
            }
        } finally {
            for (const listing of ahead.values()) {
                listing.cancelled = true;
            }
            await Promise.allSettled(onTheirWay);
        }
    }

    // Asks for the listing of a subfolder a walk goes into next, ahead of it (see LISTINGS_AHEAD), once one of the
    // LISTINGS_AHEAD turns is free. Not if, by then, the walk has got there or gone past it, is paused, or has ended, nor
    // if the engine is stopping or held, the folder is now ignored or hidden, or a change of this engine's to Proton Drive
    // is under way: then, as when it fails (a rate limit, say, which may well be over when the walk gets there), there is
    // none, and the walk lists the folder itself.
    private fetchListingAhead(node: NodeEntity, relPath: string, slots: Slots): ListingAhead {
        const listing: ListingAhead = {
            node,
            started: false,
            cancelled: false,
            askedAt: { wall: 0, monotonic: 0 },
            changesAt: 0,
            children: Promise.resolve(null),
        };
        listing.children = slots.run(async () => {
            try {
                const settings = this.stateDb.getSettings();
                if (
                    listing.cancelled ||
                    this.stopped ||
                    this.holding() ||
                    settings.paused ||
                    matchesIgnorePatterns(relPath, settings.ignorePatterns) ||
                    this.policy.hiddenBy(relPath)?.hide === 'hidden' ||
                    this.ownChangesRunning > 0 // It couldn't be used (see freshListingAhead)
                ) {
                    return null;
                }
                listing.started = true;
                listing.askedAt = this.listingAheadNow();
                listing.changesAt = this.cloudChangesSeen;
                return await listFolderChildren(this.sdk, node);
            } catch (error: unknown) {
                this.logger.debug(`Could not list ${relPath} ahead; listed again when the walk gets there: ${error}`);
                return null;
            }
        });
        return listing;
    }

    // A folder's listing as a walk gets to it: the one fetched ahead, if it is still fresh (see freshListingAhead), else
    // one asked for now. One still waiting for its turn is never asked for then.
    private async listingWhenReached(folder: NodeEntity, fetched: ListingAhead | undefined): Promise<NodeEntity[]> {
        if (fetched?.started) {
            const fresh = this.freshListingAhead(fetched, folder, await fetched.children);
            if (fresh) {
                return fresh;
            }
        } else if (fetched) {
            fetched.cancelled = true;
        }
        return listFolderChildren(this.sdk, folder);
    }

    // A listing fetched ahead, if it may be used as the folder's listing now: of this very folder, and asked for at most
    // LISTING_AHEAD_MAX_AGE_MS ago, with no change of Proton Drive seen since: no event come in, and no change of this
    // engine's begun or ended (none was under way when it was asked for, so none ran meanwhile). Anything else may have
    // changed in it since: an item moved elsewhere, trashed, or deleted or renamed here and so trashed there, which an old
    // listing would have the walk trash, move back, or bring back here with a record.
    // Its age is the larger of the two clocks' (a sleep of the computer moves only the wall clock, and events from while it
    // slept come in after it wakes), and one the wall clock was set back across is taken as too old.
    private freshListingAhead(listing: ListingAhead, folder: NodeEntity, children: NodeEntity[] | null): NodeEntity[] | null {
        const now = this.listingAheadNow();
        const wallAge = now.wall - listing.askedAt.wall;
        const monotonicAge = now.monotonic - listing.askedAt.monotonic;
        if (
            children === null ||
            listing.node.uid !== folder.uid ||
            listing.changesAt !== this.cloudChangesSeen ||
            wallAge < 0 ||
            Math.max(wallAge, monotonicAge) > LISTING_AHEAD_MAX_AGE_MS
        ) {
            return null;
        }
        return children;
    }

    // A new file's download (see reconcileDirectoryIncremental), in its turn: one of NEW_DOWNLOAD_CONCURRENCY, and a large
    // one also one of LARGE_DOWNLOAD_CONCURRENCY, taken first so that it holds no turn of the small ones while it waits.
    // Known by its node meanwhile (newDownloadsByUid).
    private downloadNew(node: NodeEntity, download: () => Promise<void>): Promise<void> {
        const size = node.activeRevision?.claimedSize ?? 0;
        const inTurn = () => this.newDownloadSlots.run(download);
        const running = size > this.largeDownloadBytes ? this.largeDownloadSlots.run(inTurn) : inTurn();
        const known = running.finally(() => {
            if (this.newDownloadsByUid.get(node.uid) === known) {
                this.newDownloadsByUid.delete(node.uid);
            }
        });
        known.catch(() => {}); // Its failure is the caller's, through `running`
        this.newDownloadsByUid.set(node.uid, known);
        return running;
    }

    // Syncs a folder that is on this computer and, depth first, its subfolders that are too. Remote folders that aren't
    // here are added to `onlineOnly`, for the caller to crawl (or not) once the whole local pass is done.
    // With fetchAhead (a sync pass's walk, not a pin's own sync), the listings of the next subfolders are fetched ahead
    // of it (see LISTINGS_AHEAD); `fetched` is this folder's, fetched so by the folder above. With `downloads`, its new
    // files go on downloading while the walk goes into its subfolders (see WalkDownloads).
    private async reconcileDirectoryIncremental(
        folderNode: NodeEntity,
        prefix: string,
        remoteMap: Map<string, NodeEntity>,
        _initialSettings: SyncSettings,
        since: number,
        onlineOnly: OnlineOnlyFolder[],
        failed: SyncFailure[] = [],
        walk: { fetchAhead: boolean; fetched?: ListingAhead; downloads?: WalkDownloads; yieldToChanges?: boolean } = {
            fetchAhead: false,
        },
    ): Promise<void> {
        walk.downloads?.throwIfFailed();
        const liveSettings = this.stateDb.getSettings();
        if (liveSettings.paused || this.shuttingDown) {
            return;
        }
        if (
            prefix &&
            (matchesIgnorePatterns(prefix, liveSettings.ignorePatterns) || this.policy.hiddenBy(prefix)?.hide === 'hidden')
        ) {
            return;
        }

        const localDirFullPath = this.localPath(prefix);
        const symlinkPrefix = this.symlinkIn(prefix);
        if (symlinkPrefix !== null) {
            this.noteSkippedSymlink(symlinkPrefix);
            return;
        }
        this.watcher.suppressPath(prefix || '.');
        await ensureNoSymlinkDir(this.localRoot(), prefix, this.mayMakeFolder);

        this.currentAction = `Listing /my-files/${prefix || ''}`;
        // Listed here unless one fetched ahead is fresh: nothing comes in between that look and the record below
        const remoteChildren = await this.listingWhenReached(folderNode, walk.fetched);
        // Record the whole listing (ignored children too) before any child is reconciled
        this.recordListing(folderNode, prefix, remoteChildren);
        const freshSettings = this.stateDb.getSettings();
        const remoteChildByName = new Map<string, NodeEntity>();
        for (const child of remoteChildren) {
            // Never synced, nor anything in it: its name would lead elsewhere than an item of this folder (#536). Like
            // anything else Proton Drive has that isn't here, it never reads as gone from here either
            if (this.skipsName(child, prefix)) {
                continue;
            }
            const name = getName(child);
            const relPath = prefix ? `${prefix}/${name}` : name;
            if (!matchesIgnorePatterns(relPath, freshSettings.ignorePatterns)) {
                remoteChildByName.set(name, child);
                remoteMap.set(relPath, child);
            }
        }

        // A folder that can't be listed (EACCES, EIO) fails, rather than reading as everything in it deleted (#714)
        const localEntries = await readdir(localDirFullPath, { withFileTypes: true }).catch((error: unknown) => {
            if (saysGone(error)) return [];
            throw error;
        });

        const localChildByName = new Map<
            string,
            { isDirectory: boolean; size: number; mtimeMs: number; ctimeMs: number; identity: string | null }
        >();
        for (const entry of localEntries) {
            const relPath = prefix ? `${prefix}/${entry.name}` : entry.name;
            if (matchesIgnorePatterns(relPath, freshSettings.ignorePatterns)) {
                continue;
            }
            const fullPath = localPathIn(localDirFullPath, entry.name);
            const st = await lstat(fullPath).catch(() => null);
            if (st?.isSymbolicLink()) {
                // Never synced, and what was recorded through it goes before the records are read below (#540, #578)
                this.clearPendingUpload(relPath);
                this.noteSkippedSymlink(relPath);
                continue;
            }
            if (st && (st.isDirectory() || st.isFile())) {
                localChildByName.set(entry.name, {
                    isDirectory: st.isDirectory(),
                    size: st.isDirectory() ? 0 : st.size,
                    mtimeMs: st.mtimeMs,
                    ctimeMs: st.ctimeMs,
                    identity: localIdentityOf(st),
                });
            }
        }

        // Direct children previously tracked in DB under this prefix (only those: reading every record for each folder
        // made a pass over many folders slower with every record)
        const dbChildByName = new Map<string, SyncedItemRecord>();
        for (const item of this.stateDb.getChildItems(prefix)) {
            if (relPathProblem(item.localRelPath) !== null) {
                continue; // Never acted on (#536): dropped at the start of the pass
            }
            if (!matchesIgnorePatterns(item.localRelPath, freshSettings.ignorePatterns)) {
                dbChildByName.set(path.posix.basename(item.localRelPath), item);
            }
        }

        // Each record notes the local item found at its path, by which a move of it is told from a delete and a new item
        // (see followLocalMoveTo): records from before that get theirs here, and a file replaced (saved through a temporary
        // file, say) its new one
        const seenWith = [...dbChildByName].flatMap(([name, record]) => {
            const local = localChildByName.get(name);
            return local && local.isDirectory === (record.type === 'folder') && local.identity !== (record.localIdentity ?? null)
                ? [{ relPath: record.localRelPath, identity: local.identity }]
                : [];
        });
        if (seenWith.length > 0) {
            this.stateDb.connection.transaction(() => {
                for (const { relPath, identity } of seenWith) {
                    this.stateDb.setItemIdentity(relPath, identity);
                }
            })();
        }

        const childNames = Array.from(
            new Set([...remoteChildByName.keys(), ...localChildByName.keys(), ...dbChildByName.keys()]),
        ).sort((a, b) => a.localeCompare(b));

        // Prune any stale pending upload entries under this folder whose local entry is gone, and mark local-only or
        // modified local entries as pending upload so folders show syncing immediately during a pass (#53)
        const dirPrefix = prefix ? `${prefix}/` : '';
        for (const pending of [...this.pendingUploads]) {
            if (pending !== prefix && pending.startsWith(dirPrefix)) {
                const seg = pending.slice(dirPrefix.length).split('/')[0]!;
                if (
                    !localChildByName.has(seg) &&
                    (matchesIgnorePatterns(pending, freshSettings.ignorePatterns) || !this.localItemExists(pending))
                ) {
                    this.clearPendingUpload(pending);
                }
            }
        }
        for (const [name, localChild] of localChildByName) {
            const relPath = prefix ? `${prefix}/${name}` : name;
            if (this.policy.hiddenBy(relPath)?.hide === 'hidden') {
                continue;
            }
            if (!localChild.isDirectory && this.stateDb.getCutShort(relPath)) {
                this.clearPendingUpload(relPath);
                continue;
            }
            const remoteChild = remoteChildByName.get(name);
            const dbRecord = dbChildByName.get(name);
            if (
                (!remoteChild && !dbRecord) ||
                (!localChild.isDirectory &&
                    remoteChild &&
                    (!dbRecord ||
                        dbRecord.syncStatus !== 'synced' ||
                        changedSinceRecord(localChild, dbRecord) ||
                        !notWrittenSince(localChild, dbRecord)))
            ) {
                this.markPendingUpload(relPath);
            }
        }

        const subFoldersToRecurse: Array<{ node: NodeEntity; relPath: string; newlyCreated: boolean }> = [];
        // New files being downloaded or uploaded alongside the rest of this folder's children, all done before its subfolders
        // (a pin's walk: before it is over, see WalkDownloads), and none left running after the pass however it ends. Each
        // one's failure is recorded on its own; the first that would end the pass (offline, a 5xx, a rate limit: see
        // itemFailed) is kept here, no other starts after it, and it ends the folder once those going are done.
        const newTransfers: Promise<void>[] = [];
        let temporaryError: { error: unknown } | null = null;
        // One new file's transfer, in its turn (`inTurn`: the slots it waits for, a large download's two of them: the
        // checks below are made in the last, as it starts). Its failure is recorded inside its
        // turn, so a temporary one is kept before the slot is handed on and none starts after it; the promise kept here
        // never rejects, and a pin's walk is told of a temporary failure (WalkDownloads).
        // fromHere: an upload of what the pass found here, which the user may move away before its turn
        const startTransfer = (
            relPath: string,
            inTurn: (task: () => Promise<void>) => Promise<void>,
            task: () => Promise<void>,
            fromHere = false,
        ) => {
            let ownError: { error: unknown } | null = null;
            const transfer = inTurn(async () => {
                // Its turn came after one ended the folder, or once paused, held for a move or shutting down: it doesn't
                // start, and the next pass syncs it. Only those already going finish, so a pause, a hold or a pin's own
                // downloads wait for them, not for the whole folder
                if (temporaryError || this.shuttingDown || this.holding() || this.stateDb.getSettings().paused) {
                    return;
                }
                try {
                    await task();
                    this.forgetFailure(relPath);
                } catch (error: unknown) {
                    if (fromHere && this.movedAwayMidPass(relPath, error)) {
                        return;
                    }
                    try {
                        this.itemFailed(relPath, error, failed);
                    } catch (ending: unknown) {
                        ownError = { error: ending };
                        temporaryError ??= ownError;
                    }
                }
            });
            newTransfers.push(transfer);
            walk.downloads?.add(
                transfer.then(() => {
                    if (ownError) {
                        throw ownError.error;
                    }
                }),
            );
        };
        const throwIfEnded = () => {
            if (temporaryError) {
                throw temporaryError.error;
            }
        };
        const newTransfersDone = async (): Promise<void> => {
            await Promise.allSettled(newTransfers.splice(0));
            throwIfEnded();
        };

        try {
            for (const name of childNames) {
                walk.downloads?.throwIfFailed();
                const stepSettings = this.stateDb.getSettings();
                if (stepSettings.paused || this.shuttingDown || temporaryError) {
                    await newTransfersDone(); // Those already going finish; a temporary error of one ends the folder
                    return;
                }
                const relPath = prefix ? `${prefix}/${name}` : name;
                if (matchesIgnorePatterns(relPath, stepSettings.ignorePatterns)) {
                    continue;
                }
                if (this.policy.hiddenBy(relPath)?.hide === 'hidden') {
                    continue; // Skipped entirely: not downloaded, uploaded or trashed, and its listing is not fetched
                }
                if (this.syncingFolders.has(relPath)) {
                    // Being synced on its own right now (just pinned); avoid concurrent duplicate work
                    continue;
                }
                if (this.awaitsRemoteOp(relPath, remoteChildByName.get(name)?.uid)) {
                    continue; // Nor what is in it: a rename or move made here is on its way to Proton Drive
                }
                const listedChild = remoteChildByName.get(name);
                if (listedChild && this.recentOwnChanges.trashedRecently(listedChild.uid)) {
                    // Put in the Proton Drive trash from here minutes ago, still listed: a late answer, nothing of it (nor
                    // in it) is brought back, nor what is here now taken for it; a later pass decides
                    continue;
                }

                const backingOff = this.failingItems.get(relPath);
                if (backingOff && Date.now() < backingOff.retryAt) {
                    failed.push({ relPath, message: backingOff.message }); // Still failing, as far as this pass knows
                    continue;
                }

                this.currentAction = `Syncing ${relPath}`;
                const remoteChild = remoteChildByName.get(name);
                const localChild = localChildByName.get(name);
                const dbRecord = dbChildByName.get(name);

                // A new file: in Proton Drive, and nothing of it here, neither a copy nor a record. Its download decides
                // nothing about anything else (it only ever adds a file where there was none), so several go at once.
                // Anything else (an edit on either side, a move, a delete, a collision, a folder) waits until everything
                // before it in this folder is done, new files included: it is reached as it was when all went one by one.
                // The same file already downloading at another path (moved in Proton Drive since that folder was listed)
                // waits for that download, and is then looked at as anything else, as it would have been one by one.
                if (remoteChild && remoteChild.type !== NodeType.Folder && !localChild && !dbRecord) {
                    const elsewhere = this.newDownloadsByUid.get(remoteChild.uid);
                    if (elsewhere === undefined) {
                        startTransfer(
                            relPath,
                            (task) => this.downloadNew(remoteChild, task),
                            () => this.reconcileSinglePath(relPath, remoteChild, localChild, dbRecord, remoteMap, stepSettings, since),
                        );
                        continue;
                    }
                    await elsewhere.catch(() => {});
                }

                // A new file here, the other way round: nothing of it in Proton Drive at its path, no record of it, and none of
                // anything it may have been moved from (by its identity, as followLocalMoveTo finds one). Its upload only adds
                // a file where Proton Drive had none, so several go at once, as new downloads do. One with no identity to tell
                // it by, or whose identity a record has, waits its turn as anything else.
                if (
                    localChild &&
                    !localChild.isDirectory &&
                    !remoteChild &&
                    !dbRecord &&
                    localChild.identity !== null &&
                    this.stateDb.getItemsByIdentity(localChild.identity).length === 0
                ) {
                    startTransfer(
                        relPath,
                        (task) => this.newUploadSlots.run(task),
                        () => this.reconcileSinglePath(relPath, remoteChild, localChild, dbRecord, remoteMap, stepSettings, since),
                        true,
                    );
                    continue;
                }

                // A new folder, in Proton Drive and nothing of it anywhere here: making it here only adds a folder where
                // there was none, as a new file's download only adds a file, so the downloads before it go on
                const newFolder =
                    remoteChild?.type === NodeType.Folder &&
                    !localChild &&
                    !dbRecord &&
                    this.stateDb.getItemByNodeUid(remoteChild.uid) === null;
                if (!newFolder) {
                    await newTransfersDone();
                    // And those of the walk in other folders: a move followed here, say, would take a folder from under one
                    await walk.downloads?.settled();
                }
                try {
                    await this.reconcileSinglePath(relPath, remoteChild, localChild, dbRecord, remoteMap, stepSettings, since);
                } catch (error: unknown) {
                    if (localChild && this.movedAwayMidPass(relPath, error)) {
                        continue;
                    }
                    this.itemFailed(relPath, error, failed);
                    continue; // Nor what is in it, this pass
                }

                const resolvedFolderNode = remoteMap.get(relPath) ?? remoteChild;
                const localStillExists = await lstat(this.localPath(relPath))
                    .then((s) => s.isDirectory())
                    .catch(() => false);
                if (resolvedFolderNode && resolvedFolderNode.type === NodeType.Folder && localStillExists) {
                    const newlyCreated = !remoteChild;
                    if (newlyCreated) {
                        // Keep newly created folders marked syncing until their subtree has been scanned and uploaded (#53)
                        this.markPendingUpload(relPath);
                    }
                    subFoldersToRecurse.push({ node: resolvedFolderNode, relPath, newlyCreated }); // Its failure is forgotten once listed
                    continue;
                }
                this.forgetFailure(relPath);
                if (resolvedFolderNode && resolvedFolderNode.type === NodeType.Folder) {
                    onlineOnly.push({ node: resolvedFolderNode, relPath });
                }
            }
        } finally {
            // Whatever ends the loop, a check that throws included: none is left running after the pass, and none's own
            // failure takes the place of what ended it
            if (!walk.downloads) {
                await Promise.allSettled(newTransfers.splice(0));
            }
        }

        throwIfEnded();

        await this.intoSubfolders(subFoldersToRecurse, walk.fetchAhead, async (sub, fetched) => {
            // Between two folders, what came meanwhile goes first. It may have moved this one, renamed it, or taken it
            // away: it is then walked where its record has it now, or not at all (see walkedFolderNow)
            let relPath = sub.relPath;
            if (walk.yieldToChanges && (await this.yieldToChanges(walk.downloads))) {
                remoteMap.clear(); // What it holds of the folders walked may be out of date: each is looked up again
                const now = await this.walkedFolderNow(sub.node.uid);
                if (now !== relPath && sub.newlyCreated) {
                    this.clearPendingUpload(relPath);
                }
                if (now === null) {
                    return;
                }
                relPath = now;
            }
            const nextSettings = this.stateDb.getSettings();
            if (nextSettings.paused || this.shuttingDown) {
                return 'stop';
            }
            if (
                matchesIgnorePatterns(relPath, nextSettings.ignorePatterns) ||
                this.policy.hiddenBy(relPath)?.hide === 'hidden'
            ) {
                if (sub.newlyCreated) {
                    this.clearPendingUpload(relPath);
                }
                return;
            }
            try {
                await this.reconcileDirectoryIncremental(sub.node, relPath, remoteMap, nextSettings, since, onlineOnly, failed, {
                    fetchAhead: walk.fetchAhead,
                    fetched,
                    downloads: walk.downloads,
                    yieldToChanges: walk.yieldToChanges,
                });
            } catch (error: unknown) {
                this.itemFailed(relPath, error, failed); // Its listing, say: nothing in it is looked at this pass
                return;
            } finally {
                if (sub.newlyCreated && !this.stateDb.getSettings().paused) {
                    this.clearPendingUpload(relPath);
                }
            }
            this.forgetFailure(relPath);
        });
    }

    // An item a pass listed here that failed for being gone, and is gone from here: moved or deleted since, by the user.
    // No failure (no backoff, nothing said), and no proof of a delete either: the next pass finds it missing, or where
    // it went, and decides as it does for anything. One that is there and fails, or can't be looked at, still fails
    private movedAwayMidPass(relPath: string, error: unknown): boolean {
        if (!saysGone(error) || !knownNothingAt(this.localPath(relPath))) {
            return false;
        }
        this.logger.info(`${relPath} was moved or deleted here while this sync reached it: looked at again by the next one`);
        this.clearPendingUpload(relPath);
        return true;
    }

    // An item a sync pass couldn't sync (#18): marked as failed, logged, and left for the next pass to try again, while
    // this one goes on with the rest. Nothing is decided about it, or about what is in it, this pass. A failure of the
    // network or the server (offline, a 5xx, a rate limit) would fail every item alike: it ends the pass, as before. A
    // refusal of this one request (see permanentRefusal and unmappedApiCode) is this item's failure: an outage ends the
    // pass all the same, as the SDK answers with a plain ServerError once its requests keep failing.
    private itemFailed(relPath: string, error: unknown, failed: SyncFailure[]): void {
        if (error instanceof NoRoomError) {
            return; // Waits for room, which is no failure: noted as waiting (see roomToDownload), and nothing here changed
        }
        if (error instanceof ChangedWhileUploadingError) {
            this.failingItems.delete(relPath);
            return; // No failure: it uploads once it has settled again, from a copy (see changedAsUploaded)
        }
        this.loseConsistency();
        this.catchUpPending = false;
        if (isTransient(error) && !permanentRefusal(error) && !unmappedApiCode(error)) {
            throw error;
        }
        const message = messageOf(error);
        const failures = (this.failingItems.get(relPath)?.failures ?? 0) + 1;
        const waitMs = Math.min(2 ** (failures - 1) * 60_000, MAX_ITEM_BACKOFF_MS);
        this.failingItems.set(relPath, { message, failures, retryAt: Date.now() + waitMs });
        this.logger.warn(`Could not sync ${relPath}; trying again in ${Math.round(waitMs / 60_000)} min: ${message}`);
        if (this.stateDb.getItemByPath(relPath)) {
            this.stateDb.setItemStatus(relPath, 'error', message);
        }
        this.logFailureOnce(relPath, message, `Could not sync: ${message}; trying again later`);
        failed.push({ relPath, message });
    }

    // An item's failure goes to the activity log once, until its error changes: one that keeps failing pass after
    // pass would otherwise fill the log
    private logFailureOnce(relPath: string, message: string, details: string): void {
        if (this.loggedFailures.get(relPath) === message) {
            return;
        }
        this.loggedFailures.set(relPath, message);
        this.stateDb.logActivity({ action: 'error', localRelPath: relPath, details });
    }

    private forgetFailure(relPath: string): void {
        this.forgetWaitingForRoom(relPath); // Synced, or nothing to download there any more
        this.loggedFailures.delete(relPath);
        this.failingItems.delete(relPath);
        // Its failed mark goes too: a folder that synced unchanged has no record rewritten to clear it, and would show
        // as failed for ever (and a file's mark would outlive a pass that found nothing to do)
        if (this.stateDb.getItemByPath(relPath)?.syncStatus === 'error') {
            this.stateDb.setItemStatus(relPath, 'synced');
        }
        if (!this.passFailedPaths.delete(relPath) || this.passFailedPaths.size > 0) {
            return;
        }
        // The last of what the pass couldn't sync has synced: its message goes, unless something else said since
        if (this.passFailureError !== null && this.lastError === this.passFailureError) {
            this.lastError = null;
            if (this.state === 'error') {
                this.state = this.stateDb.getSettings().paused ? 'paused' : 'idle';
            }
        }
        this.passFailureError = null;
    }
}

// An item a sync pass couldn't sync, and why (see itemFailed)
interface SyncFailure {
    relPath: string;
    message: string;
}

// What is missing while held (see stillMissing)
interface MissingItems {
    names: string[];
    items: number;
    whole: boolean;
    replaced?: boolean; // another folder is in the place of the one synced (see replacedFolders)
}

// What the status says while held (see filesMissing)
export interface FilesMissingStatus {
    root: string;
    names: string[];
    items: number;
    message: string;
}

// What one removal of local copies took away: paths whose records it dropped, and whole subtrees it moved away (a move
// can't list everything in them: an ignored node_modules can be huge).
interface TakenAway {
    paths: Set<string>;
    subtrees: Set<string>;
    // For a rename or move made here: where the subtree went (null when deleted, or replaced by the user)
    drive?: DriveChange;
}

interface DriveChange {
    from: string;
    to: string | null;
}

// The state database as it was before a local move or replacement (see snapshotLocalStep)
interface LocalStepSnapshot {
    paths: string[];
    records: SyncedItemRecord[];
    cutShort: CutShortFile[];
    ops: unknown[];
    indexRoots: string[];
    index: RemoteIndexEntry[];
}

function sleep(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

// Whether the promise settled within ms; its timer never outlives it
async function settlesWithin(promise: Promise<unknown>, ms: number): Promise<boolean> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
        return await Promise.race([
            promise.then(() => true),
            new Promise<boolean>((resolve) => (timer = setTimeout(() => resolve(false), ms))),
        ]);
    } finally {
        clearTimeout(timer);
    }
}

export type Transfer = 'syncing' | 'error' | 'conflict' | null;
export interface ItemState {
    availability: 'pinned' | 'downloaded' | 'partial' | 'online-only';
    transfer: Transfer;
}
export interface FolderStates {
    self: ItemState | null; // null for the root
    children: Record<string, ItemState | null>; // null: no emblem (a local item matching an ignore pattern)
}

const TRANSFER_RANK: Record<string, number> = { syncing: 1, error: 2, conflict: 3 };

// A conflict shows over an error, and an error over a transfer under way
function worseTransfer(a: Transfer, b: Transfer): Transfer {
    return (b ? TRANSFER_RANK[b] : 0) > (a ? TRANSFER_RANK[a] : 0) ? b : a;
}

function childRel(parentRel: string, name: string): string {
    return parentRel === '' ? name : `${parentRel}/${name}`;
}

// A path given over the control socket as a path of My files: no slash at either end, and no empty, '.' or '..'
// segment, so it can't climb out of it
function normalizeDrivePath(relPath: string): string {
    const trimmed = relPath.replace(/^\/+|\/+$/g, '');
    if (relPathProblem(trimmed) !== null) {
        throw new Error(`Invalid path: ${relPath}`);
    }
    return trimmed;
}

// A drive path of an item of My files, or null for the top or a path that isn't one (see normalizeDrivePath)
function drivePathOrNull(relPath: string): string | null {
    try {
        return normalizeDrivePath(relPath) || null;
    } catch {
        return null;
    }
}

function isProvisional(uid: string): boolean {
    return uid.startsWith(PROVISIONAL);
}

// Whether a node's latest pending operation takes it away from where its index entry is: deleted, or moved elsewhere
function takesAway(op: RemoteOp | undefined, entry: RemoteIndexEntry): boolean {
    return op !== undefined && (op.kind === 'trash' || op.toPath !== entry.relPath);
}

// Why the file system step of a local move failed, as a DriveOpError where its errno says what happened (null is
// something having taken toRel since the look at it)
function driveOpErrorOf(failure: unknown, toRel: string): unknown {
    const code = (failure as NodeJS.ErrnoException | null)?.code;
    if (failure === null || code === 'EEXIST' || code === 'ENOTEMPTY') {
        return new DriveOpError('EEXIST', `Already exists: ${toRel}`, { cause: failure ?? undefined });
    }
    if (code === 'ENOENT') {
        return new DriveOpError('ENOENT', messageOf(failure), { cause: failure });
    }
    return failure;
}

// Whether nothing has written to a file since the content its record holds was read, by its ctime, which the system
// sets on every write (unlike the mtime, which cp -p, touch -r or an encrypted container can put back). Measured from
// when the content was read, not when the record was written, as a write in between (during an upload, say) is one the
// record knows nothing of (#109). The system's ctime may run up to a clock tick behind (CTIME_TICK_MS): a write that
// close to the read counts as one after it. Without a ctime or a read time it can't be told, which counts as written:
// the caller then compares contents (#105).
function notWrittenSince(local: { ctimeMs?: number }, record: SyncedItemRecord): boolean {
    const readAt = record.contentReadAt;
    return local.ctimeMs !== undefined && readAt !== null && readAt !== undefined && local.ctimeMs + CTIME_TICK_MS < readAt;
}
const CTIME_TICK_MS = 20;

// A download's beforePlacing for a file it replaces: true only while the file is still as it was looked at (`before`,
// a stat taken before its content was hashed), so a save made since, during the download, is never overwritten. Its
// ctime, which any write moves, tells; without one, its size and mtime have to do.
function unwrittenSince(fullPath: string, before: { size: number; mtimeMs: number; ctimeMs?: number }): () => Promise<boolean> {
    return async () => {
        const st = await lstat(fullPath).catch(() => null);
        return Boolean(
            st?.isFile() &&
                st.size === before.size &&
                st.mtimeMs === before.mtimeMs &&
                (before.ctimeMs === undefined || st.ctimeMs === before.ctimeMs),
        );
    };
}

// The read time for a file just placed by a download: the ctime its placing gave it, as seen at once after, so that
// what placed it isn't taken for a write after (which would have the watcher upload the download back). Just above it
// (notWrittenSince then holds for a ctime no newer than the one seen, and not for any later one, however close): only
// a write within the same clock tick as that stat, keeping the size and the old mtime, is left unseen. A file written
// between its placing and that stat (#199) gets no read time instead, and is looked at again
function placedReadAt(placedCtimeMs: number, readFrom: number): number {
    return Math.max(readFrom, placedCtimeMs + CTIME_TICK_MS + PLACED_CTIME_EPSILON_MS);
}
// Above the rounding of a ctime in ms at today's dates (about 0.0002 ms), below any later ctime the system gives
const PLACED_CTIME_EPSILON_MS = 0.001;

// Whether a local file differs from its record by size or time (as a pass's fast path tells), or has none: an upload
// is what it would come to
function changedSinceRecord(local: { size: number; mtimeMs: number }, record: SyncedItemRecord | null | undefined): boolean {
    return !record || local.size !== record.size || Math.abs(local.mtimeMs - record.localMtimeMs) >= 10;
}

// What a file still being written was seen as at a look (see stillBeingWritten): its size and times
function seenAs(st: Stats): string {
    return `${st.size}:${st.mtimeMs}:${st.ctimeMs}`;
}

function parentOf(relPath: string): string {
    const slash = relPath.lastIndexOf('/');
    return slash === -1 ? '' : relPath.slice(0, slash);
}

// How many folders down a path is: a folder's path is less deep than anything in it
function depthOf(relPath: string): number {
    return relPath.split('/').length;
}

function joinRel(parentRel: string, name: string): string {
    return parentRel === '' ? name : `${parentRel}/${name}`;
}

function isWithin(relPath: string, dir: string): boolean {
    return relPath === dir || relPath.startsWith(`${dir}/`);
}

function messageOf(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

function isTakenAway(takenAway: TakenAway, relPath: string): boolean {
    if (takenAway.paths.has(relPath)) {
        return true;
    }
    for (const subtree of takenAway.subtrees) {
        if (relPath === subtree || relPath.startsWith(`${subtree}/`)) {
            return true;
        }
    }
    return false;
}

// How long an availability change took, in milliseconds (performance.now), for the log (see logAvailabilityTiming)
interface AvailabilityTiming {
    askedAt: number;
    queuedAt: number | null; // When it was put on availabilityRun, once found in Proton Drive
    turnAt: number | null; // When its turn came
    readMs: number; // Spent reading from Proton Drive: finding the item, and an unhide's subtree
    downloadMs: number | null; // A pin's downloads, when they ran
}

function capitalize(text: string): string {
    return text.charAt(0).toUpperCase() + text.slice(1);
}

// A duration for the log: tenths of a second under ten seconds, whole seconds above
export function formatSeconds(ms: number): string {
    return ms < 10_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 1000)} s`;
}

export function formatBytes(bytes: number): string {
    if (bytes < 1024) {
        return `${bytes} B`;
    }
    const units = ['KB', 'MB', 'GB', 'TB'];
    let value = bytes / 1024;
    let unitIndex = 0;
    while (value >= 1024 && unitIndex < units.length - 1) {
        value /= 1024;
        unitIndex++;
    }
    return `${value.toFixed(1)} ${units[unitIndex]}`;
}
