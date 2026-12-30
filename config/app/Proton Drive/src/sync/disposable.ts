import { lstat } from 'node:fs/promises';
import path from 'node:path';

import type { LocalOnlyItem } from './localCopies';
import { localPathIn } from './localPath';

// What a hide may remove although it exists only on this computer, because nothing is lost with it:
// - a node_modules folder, which its project's install makes again;
// - a .git folder whose every commit is on one of its remotes, with nothing stashed or staged, which a clone makes again.
// Anything else stays, and the hide is refused (a .git file, a repository with a commit of its own, a symlink, ...).

export type RunGit = (args: string[]) => Promise<{ code: number; stdout: string }>;

const runGit: RunGit = async (args) => {
    const proc = Bun.spawn(['git', ...args], {
        stdin: 'ignore',
        stdout: 'pipe',
        stderr: 'ignore',
        // A repository's own settings must not run anything (fsmonitor, hooks) nor ask for anything
        env: { PATH: process.env.PATH ?? '/usr/bin', HOME: process.env.HOME ?? '/', GIT_TERMINAL_PROMPT: '0', LC_ALL: 'C' },
    });
    const stdout = await new Response(proc.stdout).text();
    return { code: await proc.exited, stdout };
};

// Whether the repository at gitDir has nothing that isn't on one of its remotes. Any doubt (git fails) answers no.
export async function gitHasNothingOfItsOwn(gitDir: string, run: RunGit = runGit): Promise<boolean> {
    const git = (...args: string[]) =>
        run(['--git-dir', gitDir, '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null', ...args]);
    try {
        const remotes = await git('remote');
        if (remotes.code !== 0 || remotes.stdout.trim() === '') {
            return false; // No remote: its commits are nowhere else
        }
        const own = await git('rev-list', '--branches', '--tags', '--not', '--remotes');
        if (own.code !== 0 || own.stdout.trim() !== '') {
            return false; // A commit on no remote
        }
        if ((await git('rev-parse', '--verify', '--quiet', 'refs/stash')).code === 0) {
            return false; // Something stashed
        }
        // Something staged and not committed (the working tree itself is synced, so it is in Proton Drive)
        return (await git('diff', '--cached', '--quiet')).code === 0;
    } catch {
        return false;
    }
}

export async function isDisposable(syncDir: string, item: LocalOnlyItem, run: RunGit = runGit): Promise<boolean> {
    if (item.reason !== 'ignored') {
        return false;
    }
    const fullPath = localPathIn(syncDir, item.relPath);
    const st = await lstat(fullPath).catch(() => null);
    if (!st?.isDirectory()) {
        return false;
    }
    switch (path.posix.basename(item.relPath)) {
        case 'node_modules':
            return true;
        case '.git':
            return gitHasNothingOfItsOwn(fullPath, run);
        default:
            return false;
    }
}

// What a free may remove although it exists only on this computer: a .DS_Store file, which a Mac's Finder writes in each
// folder it shows (how it showed it), never the user's own. A free keeps everything else that isn't in Proton Drive, and
// the folders holding it: without this, a folder that came from a Mac would stay after its free, its files gone, empty
// but for these.
export async function isFreeDisposable(syncDir: string, item: LocalOnlyItem): Promise<boolean> {
    if (item.reason !== 'ignored' || path.posix.basename(item.relPath) !== '.DS_Store') {
        return false;
    }
    const st = await lstat(localPathIn(syncDir, item.relPath)).catch(() => null);
    return st?.isFile() ?? false;
}
