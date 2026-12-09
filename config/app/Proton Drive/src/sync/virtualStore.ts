import { readdirSync } from 'node:fs';
import path from 'node:path';

import type { Logger } from '@protontech/drive-sdk';

import type { SyncStateDatabase } from './syncStateDb';

// The virtual drive's store: a state database can say the files are in <appDir>/files rather than in the sync folder
// (meta driveLayout 'virtual'), or that they are moving between the two (meta layoutMoving), and keep the user's
// switch for it (meta virtualDriveWanted). This client syncs the sync folder only, so it never syncs while the store
// holds anything: the files there would read as deleted from the sync folder.

const DRIVE_LAYOUT = 'driveLayout';
export const LAYOUT_MOVING = 'layoutMoving';
const VIRTUAL_DRIVE_WANTED = 'virtualDriveWanted';

export function virtualStoreDir(appDir: string): string {
    return path.join(appDir, 'files');
}

function namesVirtualStore(stateDb: SyncStateDatabase): boolean {
    return stateDb.getMeta(DRIVE_LAYOUT) === 'virtual' || stateDb.getMeta(LAYOUT_MOVING) !== null;
}

// Whether a folder holds anything; one that can't be read does, as nothing in it can be told apart
function holdsAnything(dir: string): boolean {
    try {
        return readdirSync(dir).length > 0;
    } catch (error: unknown) {
        return (error as NodeJS.ErrnoException).code !== 'ENOENT';
    }
}

// Why nothing may sync: the database names the virtual drive's store and the store holds something. Null otherwise.
export function virtualStoreProblem(stateDb: SyncStateDatabase, appDir: string): string | null {
    if (!namesVirtualStore(stateDb)) {
        return null;
    }
    const store = virtualStoreDir(appDir);
    if (!holdsAnything(store)) {
        return null;
    }
    const syncDir = stateDb.getSettings().syncDir;
    return (
        `Proton Drive's records say the files are in the virtual drive's store, ${store}, which this version doesn't sync. ` +
        `Move everything in it into ${syncDir} (the names match; make the folder writable first if it is read-only), ` +
        'then start Proton Drive again'
    );
}

// At the daemon's start, before anything looks at the files: a database that names the virtual drive's store while the
// store is empty or missing has its files in the sync folder, and the store's meta keys go. Throws virtualStoreProblem
// when the store holds something, with nothing changed.
export function leaveVirtualStore(stateDb: SyncStateDatabase, appDir: string, logger: Logger): void {
    const problem = virtualStoreProblem(stateDb, appDir);
    if (problem !== null) {
        throw new Error(problem);
    }
    if (namesVirtualStore(stateDb)) {
        logger.info(`The virtual drive's store, ${virtualStoreDir(appDir)}, is empty: the files are in ${stateDb.getSettings().syncDir}`);
    }
    stateDb.connection.transaction(() => {
        for (const key of [DRIVE_LAYOUT, LAYOUT_MOVING, VIRTUAL_DRIVE_WANTED]) {
            stateDb.deleteMeta(key);
        }
    })();
}
