import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';

/** Where the Choose folders window may be: installed, else in the source tree (run from it, or next to release/). */
export function chooserCandidates(): string[] {
    return [
        '/usr/share/proton_drive/choose_folders.py',
        path.join(process.cwd(), 'linux', 'chooser', 'choose_folders.py'),
        path.resolve(path.dirname(process.execPath), '..', 'linux', 'chooser', 'choose_folders.py'),
    ];
}

interface Spawned {
    on(event: 'error', listener: (err: Error) => void): unknown;
    unref(): void;
}

interface LaunchDeps {
    exists: (p: string) => boolean;
    spawn: (cmd: string, args: string[], opts: { detached: true; stdio: 'ignore' }) => Spawned;
}

const realDeps: LaunchDeps = { exists: existsSync, spawn };

/**
 * Opens the desktop window, which is the Choose folders window (linux/chooser/choose_folders.py, a script with its own
 * #!/usr/bin/python3, that keeps itself to one window). Whether one was found to run.
 */
export function launchDesktopWindow(_url?: string, deps: LaunchDeps = realDeps): boolean {
    const script = chooserCandidates().find((p) => deps.exists(p));
    if (!script) {
        console.error('[proton_drive] The Choose folders window is not installed (/usr/share/proton_drive/choose_folders.py)');
        return false;
    }
    const child = deps.spawn(script, [], { detached: true, stdio: 'ignore' });
    child.on('error', () => {});
    child.unref();
    return true;
}
