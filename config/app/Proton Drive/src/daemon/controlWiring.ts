import type { ProtonDriveSyncEngine } from '../sync/syncEngine';
import type { SyncStateDatabase } from '../sync/syncStateDb';
import type { ControlServerOptions } from './controlServer';
import { driveSettings } from './settingsRoute';
import type { SyncFolder } from './syncFolder';

// What the daemon gives the control socket: the routes that change things, reachable only there, never through the
// TCP API. Kept apart from startSyncDaemon so that a test can check what each route reaches.
export function controlServerOptions(deps: {
    socketPath: string;
    engine: ControlServerOptions['engine'] &
        Pick<
            ProtonDriveSyncEngine,
            | 'resolveConflictManually'
            | 'startFreshForThisAccount'
            | 'reconcileNow'
            | 'confirmFilesMissingDeleted'
            | 'keepFilesMissingOnlineOnly'
            | 'itemStates'
            | 'stateEvents'
        >;
    folder: Pick<SyncFolder, 'resolveMove' | 'relocate' | 'status'>;
    stateDb: SyncStateDatabase;
    signIn: NonNullable<ControlServerOptions['login']>;
    signOut: NonNullable<ControlServerOptions['logout']>;
    reloadSession?: ControlServerOptions['reloadSession'];
    saveSession?: ControlServerOptions['saveSession'];
    makeRemoteFolder: NonNullable<ControlServerOptions['remoteMkdir']>;
    space?: ControlServerOptions['space'];
    share?: ControlServerOptions['share'];
    sharedWithMe?: ControlServerOptions['sharedWithMe'];
    shareSignedIn?: ControlServerOptions['shareSignedIn'];
    shareLog?: ControlServerOptions['shareLog'];
    onChanged?: ControlServerOptions['onChanged'];
}): ControlServerOptions {
    const { socketPath, engine, folder, stateDb } = deps;
    return {
        socketPath,
        onChanged: deps.onChanged,
        engine,
        space: deps.space,
        share: deps.share,
        sharedWithMe: deps.sharedWithMe,
        shareSignedIn: deps.shareSignedIn,
        shareLog: deps.shareLog,
        folderMove: (action, from, to) => folder.resolveMove(action, from, to),
        driveSettings: (change) => driveSettings(change, { stateDb, folder, engine }),
        login: deps.signIn,
        logout: deps.signOut,
        reloadSession: deps.reloadSession,
        saveSession: deps.saveSession,
        resolveConflict: (id, choice) => engine.resolveConflictManually(id, choice),
        // Then the first sync with this account, as a fresh install's (#35)
        startFresh: async () => {
            await engine.startFreshForThisAccount();
            void engine.reconcileNow();
        },
        // Only the exact delete action reaches the delete: an action not wired here reaches nothing
        resolveFilesMissing: async (action, expected) => {
            switch (action) {
                case 'delete-in-cloud':
                    return engine.confirmFilesMissingDeleted(expected);
                case 'keep-online-only':
                    return engine.keepFilesMissingOnlineOnly(expected);
                default: {
                    const unknown: never = action;
                    throw new Error(`Unknown action: ${String(unknown)}`);
                }
            }
        },
        remoteMkdir: deps.makeRemoteFolder,
        fileManager: {
            root: () => ({ syncDir: stateDb.getSettings().syncDir, mode: 'plain', mounted: false }),
            states: (relPath) => engine.itemStates(relPath),
            events: engine.stateEvents,
        },
    };
}
