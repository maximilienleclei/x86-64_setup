import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { gitHasNothingOfItsOwn, isDisposable } from '../src/sync/disposable';

describe('what a hide may take along', () => {
    let dir: string;
    const git = (cwd: string, ...args: string[]) => {
        const run = Bun.spawnSync(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', ...args], { cwd });
        expect(run.exitCode).toBe(0);
    };
    const pushed = async () => {
        git(dir, 'init', '-q', '--bare', 'remote.git');
        await mkdir(path.join(dir, 'work'));
        await writeFile(path.join(dir, 'work/a.txt'), 'a');
        git(path.join(dir, 'work'), 'init', '-q', '-b', 'main');
        git(path.join(dir, 'work'), 'remote', 'add', 'origin', path.join(dir, 'remote.git'));
        git(path.join(dir, 'work'), 'add', '-A');
        git(path.join(dir, 'work'), 'commit', '-q', '-m', 'one');
        git(path.join(dir, 'work'), 'push', '-q', 'origin', 'main');
        return path.join(dir, 'work/.git');
    };

    beforeEach(async () => {
        dir = await mkdtemp(path.join(tmpdir(), 'disposable-'));
    });
    afterEach(async () => {
        await rm(dir, { recursive: true, force: true });
    });

    test('a repository all on its remote', async () => {
        expect(await gitHasNothingOfItsOwn(await pushed())).toBe(true);
    });

    test('a commit on no remote, a new branch, a stash or something staged keeps it', async () => {
        const gitDir = await pushed();
        const work = path.dirname(gitDir);
        git(work, 'commit', '-q', '--allow-empty', '-m', 'own');
        expect(await gitHasNothingOfItsOwn(gitDir)).toBe(false);
        git(work, 'reset', '-q', '--hard', 'origin/main');
        expect(await gitHasNothingOfItsOwn(gitDir)).toBe(true);

        git(work, 'checkout', '-q', '-b', 'side');
        git(work, 'commit', '-q', '--allow-empty', '-m', 'side');
        expect(await gitHasNothingOfItsOwn(gitDir)).toBe(false);
        git(work, 'checkout', '-q', 'main');
        git(work, 'branch', '-q', '-D', 'side');

        await writeFile(path.join(work, 'a.txt'), 'changed');
        git(work, 'stash', '-q');
        expect(await gitHasNothingOfItsOwn(gitDir)).toBe(false);
        git(work, 'stash', 'drop', '-q');

        await writeFile(path.join(work, 'a.txt'), 'staged');
        git(work, 'add', 'a.txt');
        expect(await gitHasNothingOfItsOwn(gitDir)).toBe(false);
    });

    test('a repository with no remote, or not a repository, keeps it', async () => {
        await mkdir(path.join(dir, 'solo'));
        git(path.join(dir, 'solo'), 'init', '-q');
        expect(await gitHasNothingOfItsOwn(path.join(dir, 'solo/.git'))).toBe(false);
        await mkdir(path.join(dir, 'fake/.git'), { recursive: true });
        await writeFile(path.join(dir, 'fake/.git/HEAD'), 'ref: refs/heads/main');
        expect(await gitHasNothingOfItsOwn(path.join(dir, 'fake/.git'))).toBe(false);
    });

    test('only an ignored node_modules or .git folder', async () => {
        await mkdir(path.join(dir, 'p/node_modules'), { recursive: true });
        await writeFile(path.join(dir, 'p/notes~'), 'backup');
        await writeFile(path.join(dir, 'p/.git'), 'gitdir: elsewhere');
        expect(await isDisposable(dir, { relPath: 'p/node_modules', reason: 'ignored' })).toBe(true);
        expect(await isDisposable(dir, { relPath: 'p/node_modules', reason: 'not-a-file' })).toBe(false);
        expect(await isDisposable(dir, { relPath: 'p/notes~', reason: 'ignored' })).toBe(false);
        expect(await isDisposable(dir, { relPath: 'p/.git', reason: 'ignored' })).toBe(false); // A worktree's .git file
        await pushed();
        expect(await isDisposable(dir, { relPath: 'work/.git', reason: 'ignored' })).toBe(true);
    });
});
