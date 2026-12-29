// What this computer itself changed in Proton Drive in the last few minutes. Right after a change, Proton's servers can
// still answer, for a few seconds, with the state from before it. A look at a file or a folder in that moment must not
// take that older state for a change made elsewhere: download a version this computer has since replaced over the newer
// one, record it as synced, make a conflict of it, or bring back an item it has just put in the Proton Drive trash. For
// OWN_CHANGE_WINDOW_MS after the change, such an answer is taken for a late one, and the item is left as it is until a
// later look. After that, it is taken at its word: an older version restored elsewhere on purpose still comes down, only
// later.

/** How long after its own change this computer takes an answer from before it for a late one. */
export const OWN_CHANGE_WINDOW_MS = 10 * 60_000;

// A version of a cloud file, as its active revision claims it: its SHA1 (null when the uploader gave none), modified
// time and size
export interface CloudVersion {
    sha1: string | null;
    mtimeMs: number;
    size: number;
}

// Whether the cloud's file has changed since a version of it seen before: what the drive showed (an edit baseline), or
// what a record says it held. Two checksums decide it alone. A missing checksum never makes it the same (#24): then the
// checksums, the time and the size must all match.
export function cloudChangedSince(seen: CloudVersion, now: CloudVersion): boolean {
    if (seen.sha1 !== null && now.sha1 !== null) {
        return now.sha1 !== seen.sha1;
    }
    return now.sha1 !== seen.sha1 || now.mtimeMs !== seen.mtimeMs || now.size !== seen.size;
}

export class RecentOwnChanges {
    // By node: the versions its record (or edit baseline) held until this computer replaced them, by an upload or a
    // download, and when
    private readonly superseded = new Map<string, Array<{ version: CloudVersion; at: number }>>();
    // By node: the SHA1 of each version this computer uploaded, and when
    private readonly uploaded = new Map<string, Array<{ sha1: string; at: number }>>();
    // Nodes this computer put in the Proton Drive trash, and when
    private readonly trashed = new Map<string, number>();
    // When what is past the window was last let go of (see prune)
    private prunedAt = -Infinity;

    // A monotonic clock by default: a step of the wall clock (an NTP correction at boot, say) neither stretches nor ends
    // the window
    constructor(private readonly now: () => number = () => performance.now()) {}

    // A node's record moved on from `was` to `is`: an answer with `was` from now on is a late one, for a while
    noteRecorded(nodeUid: string, was: CloudVersion, is: CloudVersion): void {
        this.prune();
        if (!cloudChangedSince(was, is)) {
            return;
        }
        const versions = this.superseded.get(nodeUid) ?? [];
        versions.push({ version: was, at: this.now() });
        this.superseded.set(nodeUid, versions);
    }

    // This computer uploaded a version of the node with this SHA1
    noteUploaded(nodeUid: string, sha1: string): void {
        this.prune();
        const uploads = (this.uploaded.get(nodeUid) ?? []).filter((u) => u.sha1 !== sha1);
        uploads.push({ sha1, at: this.now() });
        this.uploaded.set(nodeUid, uploads);
    }

    // Whether Proton Drive answering with this version of the node is, for now, a late answer: one its record held
    // before this computer replaced it, within the window
    isLateVersion(nodeUid: string, version: CloudVersion): boolean {
        this.prune();
        const since = this.windowStart();
        return (this.superseded.get(nodeUid) ?? []).some((seen) => seen.at > since && !cloudChangedSince(seen.version, version));
    }

    // Whether it is a late answer that this computer uploaded itself: what it replaced it with is its own later upload,
    // or a download of a change made elsewhere since, either way what is here now is newer than it
    isLateOwnUpload(nodeUid: string, version: CloudVersion): boolean {
        const sha1 = version.sha1;
        return (
            sha1 !== null &&
            this.isLateVersion(nodeUid, version) &&
            (this.uploaded.get(nodeUid) ?? []).some((upload) => upload.at > this.windowStart() && upload.sha1 === sha1)
        );
    }

    noteTrashed(nodeUid: string): void {
        this.prune();
        this.trashed.set(nodeUid, this.now());
    }

    // Whether this computer put the node in the Proton Drive trash within the window: listed as live, it is a late answer
    trashedRecently(nodeUid: string): boolean {
        this.prune();
        const at = this.trashed.get(nodeUid);
        return at !== undefined && at > this.windowStart();
    }

    private windowStart(): number {
        return this.now() - OWN_CHANGE_WINDOW_MS;
    }

    // Lets go of what is past the window. Looked at for every file of a pass, so at most once a minute: each lookup
    // checks the times of what it finds itself
    private prune(): void {
        const now = this.now();
        if (now - this.prunedAt < 60_000) {
            return;
        }
        this.prunedAt = now;
        const since = now - OWN_CHANGE_WINDOW_MS;
        for (const map of [this.superseded, this.uploaded] as Array<Map<string, Array<{ at: number }>>>) {
            for (const [uid, entries] of map) {
                const kept = entries.filter((entry) => entry.at > since);
                if (kept.length === 0) {
                    map.delete(uid);
                } else if (kept.length !== entries.length) {
                    map.set(uid, kept);
                }
            }
        }
        for (const [uid, at] of this.trashed) {
            if (at <= since) {
                this.trashed.delete(uid);
            }
        }
    }
}
