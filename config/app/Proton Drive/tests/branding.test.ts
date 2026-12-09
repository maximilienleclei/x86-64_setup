import { describe, expect, test } from 'bun:test';

import { lstatSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { projectFileList } from './helpers/projectFileList';

const ROOT = path.resolve(import.meta.dir, '..');
const SELF = 'tests/branding.test.ts';

// Files the scan must always see: if they are missing from the list, the list is wrong and a pass would mean nothing.
const SENTINELS = ['src/sdk/config.ts', 'linux/tray/proton_drive_tray.py', 'package.json'];

// The project's text files, except vendor/, bun.lock and binary assets. Throws when the list cannot be trusted.
function scannedFiles(cwd: string = ROOT): string[] {
    const listed = projectFileList(cwd);
    for (const sentinel of SENTINELS) {
        if (!listed.includes(sentinel)) throw new Error(`the file list in ${cwd} did not include ${sentinel}: the scan would be vacuous`);
    }
    return listed.filter(
        (f) =>
            !f.startsWith('vendor/') &&
            f !== 'bun.lock' &&
            !/\.(png|jpg|jpeg|gif|ico|woff2?|ttf|otf|zip|gz|pdf|webp)$/i.test(f),
    );
}

function occurrences(pattern: RegExp, allowed: (file: string, line: string) => boolean): string[] {
    const found: string[] = [];
    for (const file of scannedFiles()) {
        if (file === SELF) continue;
        // A link is scanned through the file it points to (#512)
        if (lstatSync(path.join(ROOT, file), { throwIfNoEntry: false })?.isSymbolicLink()) continue;
        let text: string;
        try {
            text = readFileSync(path.join(ROOT, file), 'utf8');
        } catch (err) {
            if ((err as NodeJS.ErrnoException).code === 'ENOENT') continue; // deleted in the working tree but still listed
            throw err;
        }
        text.split('\n').forEach((line, i) => {
            if (pattern.test(line) && !allowed(file, line)) found.push(`${file}:${i + 1}: ${line.trim()}`);
        });
    }
    return found;
}

// proton-drive-ubuntu was the data folders' name: only the comment saying where they went names it now
const DATA_FOLDER_ALLOWED: Array<[file: string, line: RegExp, why: string]> = [
    ['src/sdk/config.ts', /^\/\/ .*proton-drive-ubuntu\) there/, 'where the folders of before went'],
];

describe('names after #413', () => {
    test('the scan refuses a file list it cannot trust', () => {
        const dir = mkdtempSync(path.join(os.tmpdir(), 'branding-'));
        try {
            expect(() => scannedFiles(dir)).toThrow(/vacuous/); // a plain folder with nothing in it
            Bun.spawnSync(['git', 'init', '-q'], { cwd: dir });
            expect(() => scannedFiles(dir)).toThrow(/vacuous/); // a repo that lists nothing
        } finally {
            rmSync(dir, { recursive: true, force: true });
        }
        expect(scannedFiles().length).toBeGreaterThan(100);
    });

    test('ch.proton.drive and ch_proton appear nowhere', () => {
        expect(occurrences(/ch\.proton\.drive|ch_proton/, () => false)).toEqual([]);
    });

    test('proton-drive-ubuntu is no folder any more', () => {
        const found = occurrences(/proton-drive-ubuntu/, (file, line) =>
            DATA_FOLDER_ALLOWED.some(([f, re]) => f === file && re.test(line)),
        );
        expect(found).toEqual([]);
    });

    test('what must not change is unchanged', () => {
        // How the client identifies itself to Proton's servers, which check it
        const fileOps = readFileSync(path.join(ROOT, 'src/sdk/fileOps.ts'), 'utf8');
        expect(fileOps).toContain("process.env.PROTON_DRIVE_APP_VERSION || 'external-drive-x86_64_setup@1.0.0'");
        expect(fileOps).toContain("export const DEFAULT_CLIENT_UID_PREFIX = 'x86_64_setup';");
        // A machine's client UID from before is kept
        expect(fileOps).toContain("export const LEGACY_CLIENT_UID_PREFIXES = ['ubuntu-sync'];");
    });

    test('the package is proton_drive', () => {
        const pkg = JSON.parse(readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
        expect(pkg.name).toBe('proton_drive');
        expect(Object.keys(pkg.bin)).toEqual(['proton_drive']);
        expect(occurrences(/\/usr\/bin\/proton-drive-ubuntu/, () => false)).toEqual([]);
    });

    test('the daemon is built and run as proton_drive, under proton_drive.service', () => {
        const read = (p: string) => readFileSync(path.join(ROOT, p), 'utf8');
        expect(read('scripts/build.ts')).not.toContain('alias');
        expect(read('scripts/build.ts')).toContain("path.join(outDir, 'proton_drive')");
        expect(read('src/linux/notifications.ts')).toContain("serviceName = 'proton_drive.service'");
    });
});
