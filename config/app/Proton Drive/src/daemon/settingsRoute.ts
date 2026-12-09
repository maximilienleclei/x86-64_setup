import path from 'node:path';

import { type ProtonDriveSyncEngine, resolveSyncDirInput } from '../sync/syncEngine';
import type { SyncStateDatabase } from '../sync/syncStateDb';
import type { SettingsChange } from './settingsValidation';
import type { SyncFolder } from './syncFolder';

export interface SettingsRouteDeps {
    stateDb: SyncStateDatabase;
    folder: Pick<SyncFolder, 'relocate' | 'status'>;
    engine: Pick<ProtonDriveSyncEngine, 'reconcileNow'>;
}

// The folder, last, so that it can't stop the rest from saving; answers why it was refused or its move failed, or null.
// The sync folder moves only when syncDir names another folder than the stored one (normalized: '~', trailing
// slashes); the same folder is nothing to do, even while files move or a move waits for an action (those are moved
// back or retried only by POST /drive/move on the control socket).
async function changeFolder(syncDir: string | undefined, deps: SettingsRouteDeps): Promise<string | null> {
    const { stateDb, folder, engine } = deps;
    const prev = stateDb.getSettings();
    let folderError: string | null = null;
    if (typeof syncDir === 'string' && syncDir.trim() && resolveSyncDirInput(syncDir.trim()) !== path.resolve(prev.syncDir)) {
        try {
            stateDb.updateSettings({ syncDir: await folder.relocate(syncDir.trim()) });
        } catch (error: unknown) {
            folderError = messageOf(error);
        }
    }
    if (prev.syncDir !== stateDb.getSettings().syncDir) {
        void engine.reconcileNow();
    }
    return folderError;
}

// POST /drive/settings (the user-only control socket, via startControlServer): saves every setting the app changes,
// the plain ones (ignorePatterns, conflictStrategy, notificationsEnabled) and the sync folder, which moves the user's
// files. The caller has checked the whole request (parseSettingsRequest), so nothing invalid is stored, and a bad field
// stops the others. Answers 200 { ok: true, settings, vfs, folderError }: the plain settings are saved, and folderError
// is null or why the folder was refused or its move failed. 500 { error, code } when the settings themselves can't be
// saved.
export async function driveSettings(change: SettingsChange, deps: SettingsRouteDeps): Promise<Response> {
    const { stateDb, engine, folder } = deps;
    try {
        const prev = stateDb.getSettings();
        stateDb.updateSettings(change.settings);
        if (JSON.stringify(prev.ignorePatterns) !== JSON.stringify(stateDb.getSettings().ignorePatterns)) {
            void engine.reconcileNow();
        }
        const folderError = await changeFolder(change.syncDir, deps);
        return Response.json({ ok: true, settings: stateDb.getSettings(), vfs: folder.status(), folderError });
    } catch (error: unknown) {
        return Response.json({ error: messageOf(error), code: 'EIO' }, { status: 500 });
    }
}

function messageOf(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}
