import { describe, expect, test } from 'bun:test';

import { readFileSync } from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dir, '..');
const read = (root: string, rel: string) => readFileSync(path.join(root, rel), 'utf8');
const pkgVersion = (root = ROOT) => JSON.parse(read(root, 'package.json')).version as string;

describe('the version', () => {
    test('package.json holds a MAJOR.MINOR.PATCH version, optionally -pre.N', () => {
        expect(pkgVersion()).toMatch(/^\d+\.\d+\.\d+(-pre\.\d+)?$/);
    });

    test('the Proton API identity is not the app version: Proton sees it, so it changes only on purpose', () => {
        expect(read(ROOT, 'src/sdk/fileOps.ts')).toContain('external-drive-x86_64_setup@1.0.0');
        expect(read(ROOT, 'scripts/build.ts')).toContain('external-drive-x86_64_setup@1.0.0');
    });
});

describe('proton_drive --version', () => {
    test('prints the app version first, then the App Version and SDK Version lines', () => {
        const r = Bun.spawnSync([process.execPath, path.join(ROOT, 'src/cli/main.ts'), '--version'], { stdout: 'pipe', stderr: 'pipe' });
        expect(r.exitCode).toBe(0);
        const lines = r.stdout.toString().split('\n');
        expect(lines[0]).toBe(`proton_drive ${pkgVersion()}`);
        expect(lines[1]).toMatch(/^App Version: external-drive-x86_64_setup@/);
        expect(lines[2]).toMatch(/^SDK Version: /);
    });

    test('--json carries the version too', () => {
        const r = Bun.spawnSync([process.execPath, path.join(ROOT, 'src/cli/main.ts'), '--version', '--json'], { stdout: 'pipe', stderr: 'pipe' });
        const info = JSON.parse(r.stdout.toString());
        expect(info.version).toBe(pkgVersion());
        expect(info.appVersion).toContain('external-drive-x86_64_setup@');
    });
});
