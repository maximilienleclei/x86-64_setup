import { readdirSync } from 'node:fs';
import path from 'node:path';

// Folders that are never the project's own files: dependencies, build output, caches.
const SKIPPED_DIRS = new Set(['.git', 'node_modules', 'release', 'dist', 'build', '__pycache__']);

/**
 * The project's own files under `root`, as paths relative to it. In a git work tree: what git lists there (tracked
 * files, plus untracked ones it doesn't ignore), so a check sees a new file before it is committed. Outside one (the
 * folder copied on its own): every file under `root` but the SKIPPED_DIRS.
 */
export function projectFileList(root: string): string[] {
    const inGit = Bun.spawnSync(['git', 'rev-parse', '--is-inside-work-tree'], { cwd: root, stdout: 'pipe', stderr: 'pipe' });
    if (inGit.exitCode === 0 && inGit.stdout.toString().trim() === 'true') {
        const ls = Bun.spawnSync(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], { cwd: root, stdout: 'pipe', stderr: 'pipe' });
        if (ls.exitCode !== 0) throw new Error(`git ls-files failed (exit ${ls.exitCode}) in ${root}: ${ls.stderr.toString().trim()}`);
        return [...new Set(ls.stdout.toString().split('\0').filter(Boolean))];
    }
    const found: string[] = [];
    const walk = (dir: string) => {
        for (const entry of readdirSync(path.join(root, dir), { withFileTypes: true })) {
            const rel = dir === '' ? entry.name : `${dir}/${entry.name}`;
            if (entry.isDirectory()) {
                if (!SKIPPED_DIRS.has(entry.name)) walk(rel);
            } else {
                found.push(rel);
            }
        }
    };
    walk('');
    return found;
}
