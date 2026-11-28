import { describe, expect, test } from 'bun:test';
import path from 'node:path';
import { chooserCandidates, launchDesktopWindow } from '../src/gui/launcher';

// `proton_drive gui` opens the Choose folders window (linux/chooser/choose_folders.py), not the old app
describe('launchDesktopWindow', () => {
    function launch(existing: string[]) {
        const spawned: { cmd: string; args: string[]; opts: unknown }[] = [];
        const fakeSpawn = (cmd: string, args: string[], opts: unknown) => {
            spawned.push({ cmd, args, opts });
            return { on: () => {}, unref: () => {} };
        };
        const opened = launchDesktopWindow(undefined, { exists: (p) => existing.includes(p), spawn: fakeSpawn });
        return { opened, spawned };
    }

    test('looks for the installed chooser first, then the source tree', () => {
        const candidates = chooserCandidates();
        expect(candidates[0]).toBe('/usr/share/proton_drive/choose_folders.py');
        expect(candidates).toContain(path.join(process.cwd(), 'linux', 'chooser', 'choose_folders.py'));
        expect(candidates.some((c) => c.includes('protondrive-gui'))).toBe(false);
    });

    test('runs the installed chooser, detached', () => {
        const { opened, spawned } = launch(['/usr/share/proton_drive/choose_folders.py', chooserCandidates()[1]!]);
        expect(opened).toBe(true);
        expect(spawned).toHaveLength(1);
        expect(spawned[0]!.cmd).toBe('/usr/share/proton_drive/choose_folders.py');
        expect(spawned[0]!.args).toEqual([]);
        expect(spawned[0]!.opts).toMatchObject({ detached: true, stdio: 'ignore' });
    });

    test('falls back to the one in the source tree', () => {
        const dev = path.join(process.cwd(), 'linux', 'chooser', 'choose_folders.py');
        const { spawned } = launch([dev]);
        expect(spawned.map((s) => s.cmd)).toEqual([dev]);
    });

    test('runs nothing when there is no chooser', () => {
        const { opened, spawned } = launch([]);
        expect(opened).toBe(false);
        expect(spawned).toEqual([]);
    });
});
