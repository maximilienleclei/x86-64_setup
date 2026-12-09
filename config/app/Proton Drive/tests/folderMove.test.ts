import { afterEach, describe, expect, test } from 'bun:test';
import {
    chmodSync,
    copyFileSync,
    existsSync,
    linkSync,
    lstatSync,
    mkdirSync,
    mkdtempSync,
    readdirSync,
    readFileSync,
    readlinkSync,
    realpathSync,
    rmSync,
    statSync,
    symlinkSync,
    utimesSync,
    writeFileSync,
} from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { formatConflictFileName } from '../src/sync/conflictResolver';
import { finishRelocation, type MoveSeams, relocateFiles, SYNC_DIR_MOVING } from '../src/sync/folderMove';
import { mergeInto } from '../src/sync/localMerge';
import { SyncStateDatabase } from '../src/sync/syncStateDb';

const cleanups: Array<() => void> = [];
afterEach(() => {
    while (cleanups.length) cleanups.pop()!();
});

const exdev = () => Object.assign(new Error('EXDEV: cross-device link not permitted'), { code: 'EXDEV' });
const enospc = () => Object.assign(new Error('ENOSPC: no space left on device'), { code: 'ENOSPC' });
const modeOf = (p: string) => statSync(p).mode & 0o777;
const when = new Date(2026, 9, 26, 14, 5, 9);

// Every entry under a folder: its kind, mode, mtime, size, content or link target (what a move must keep). A folder
// whose copy across disks was cut short by a crash gets a new time: its source's changed as its files went.
function snapshot(root: string, opts: { folderTimes?: boolean } = {}): Record<string, string> {
    const out: Record<string, string> = {};
    const walk = (dir: string) => {
        for (const name of readdirSync(dir).sort()) {
            const full = path.join(dir, name);
            const rel = path.relative(root, full);
            const st = lstatSync(full);
            const mode = (st.mode & 0o7777).toString(8);
            if (st.isSymbolicLink()) {
                out[rel] = `link ${readlinkSync(full)} ${st.mtimeMs}`;
            } else if (st.isDirectory()) {
                out[rel] = opts.folderTimes === false ? `dir ${mode}` : `dir ${mode} ${st.mtimeMs}`;
                walk(full);
            } else {
                out[rel] = `file ${mode} ${st.mtimeMs} ${st.size} ${readFileSync(full, 'base64')}`;
            }
        }
    };
    walk(root);
    return out;
}

const acrossDisks = (extra: MoveSeams = {}): MoveSeams => ({
    moveSameDisk: () => {
        throw exdev();
    },
    ...extra,
});

function setup() {
    const root = realpathSync(mkdtempSync(path.join(os.tmpdir(), 'pd-folder-move-')));
    const appDir = path.join(root, 'app');
    const syncDir = path.join(root, 'ProtonDrive');
    const newDir = path.join(root, 'Elsewhere');
    mkdirSync(appDir);
    mkdirSync(syncDir);
    const stateDb = new SyncStateDatabase(path.join(appDir, 'state.sqlite'));
    stateDb.updateSettings({ syncDir, notificationsEnabled: false });
    cleanups.push(() => {
        stateDb.close();
        const unlock = (dir: string) => {
            try {
                chmodSync(dir, 0o700);
                for (const name of readdirSync(dir)) {
                    const full = path.join(dir, name);
                    if (lstatSync(full).isDirectory()) unlock(full);
                }
            } catch {
                // gone already
            }
        };
        unlock(root);
        rmSync(root, { recursive: true, force: true });
    });
    const logs: string[] = [];
    const logger = {
        debug: (m: string) => logs.push(`debug ${m}`),
        info: (m: string) => logs.push(`info ${m}`),
        warn: (m: string) => logs.push(`warn ${m}`),
        error: (m: string) => logs.push(`error ${m}`),
    };
    const put = (p: string, content: string, mtimeSec?: number, mode?: number) => {
        mkdirSync(path.dirname(p), { recursive: true });
        writeFileSync(p, content);
        if (mode !== undefined) chmodSync(p, mode);
        if (mtimeSec !== undefined) utimesSync(p, mtimeSec, mtimeSec);
    };
    // A tree like a real sync folder: nested folders, an executable, a symlink, odd names and a temporary file
    const fillTree = (dir: string) => {
        put(path.join(dir, 'Docs', 'report.odt'), 'report', 1_700_000_000.123456);
        put(path.join(dir, 'Docs', 'Deep', 'Deeper', 'notes.txt'), 'deep notes', 1_700_000_100);
        put(path.join(dir, 'Photos', 'a b c.jpg'), 'jpeg bytes', 1_700_000_200);
        put(path.join(dir, 'run.sh'), '#!/bin/sh\necho hi\n', 1_700_000_300, 0o755);
        put(path.join(dir, 'Prôton ünïcode.txt'), 'ü', 1_700_000_400);
        put(path.join(dir, '.proton-drive-tmp-upload-1234'), 'staging', 1_700_000_500);
        mkdirSync(path.join(dir, 'Empty'));
        symlinkSync('Docs/report.odt', path.join(dir, 'link-to-report'));
        utimesSync(path.join(dir, 'Docs', 'Deep'), 1_700_000_600, 1_700_000_600);
    };
    // Records as the engine keeps them: by relative path, untouched by any move
    const record = (rel: string) =>
        stateDb.upsertItem({
            localRelPath: rel,
            nodeUid: `uid-${rel}`,
            parentNodeUid: null,
            type: 'file',
            localSha1: 'sha',
            remoteSha1: 'sha',
            localMtimeMs: 1,
            remoteMtimeMs: 1,
            size: 1,
            syncStatus: 'synced',
            lastError: null,
        });
    // The sync folder's files into the new folder (or between any two folders)
    const move = (seams?: MoveSeams, from = syncDir, to = newDir) => relocateFiles({ stateDb, from, to, logger, now: when, seams });
    // A move cut short: the new folder may hold what it moved already
    const resuming = (from = syncDir, to = newDir) => stateDb.setMeta(SYNC_DIR_MOVING, JSON.stringify({ from, to }));
    return { root, appDir, syncDir, newDir, stateDb, logs, logger, put, fillTree, record, move, resuming };
}

describe('moving the sync folder on one disk', () => {
    test('puts every file in the new folder, leaves the old one empty, keeps the records and saves the new folder', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        s.record('Docs/report.odt');
        s.record('Photos/a b c.jpg');
        const before = snapshot(s.syncDir);
        const records = s.stateDb.getAllItems();

        await s.move();

        expect(snapshot(s.newDir)).toEqual(before);
        expect(readdirSync(s.syncDir)).toEqual([]);
        expect(s.stateDb.getSettings().syncDir).toBe(s.newDir);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        expect(s.stateDb.getAllItems()).toEqual(records);
    });

    test('a crash after the first entry is finished by running it again, with nothing duplicated or lost', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir);
        let entries = 0;
        const crash: MoveSeams = {
            onStep: (step) => {
                if (step === 'entry' && ++entries === 1) throw new Error('killed');
            },
        };

        await expect(s.move(crash)).rejects.toThrow('killed');
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).not.toBeNull();
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
        expect(readdirSync(s.newDir)).toHaveLength(1);

        await s.move();
        expect(snapshot(s.newDir)).toEqual(before);
        expect(readdirSync(s.syncDir)).toEqual([]);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
    });

    test('a crash between linking a file at its new path and unlinking the old one leaves no duplicate', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'a.txt'), 'a', 1_700_000_000);
        mkdirSync(s.newDir);
        // What moveWithoutReplacing leaves when it dies between link(2) and unlink(2)
        linkSync(path.join(s.syncDir, 'a.txt'), path.join(s.newDir, 'a.txt'));
        s.resuming();

        await s.move();
        expect(readdirSync(s.newDir)).toEqual(['a.txt']);
        expect(readFileSync(path.join(s.newDir, 'a.txt'), 'utf8')).toBe('a');
        expect(readdirSync(s.syncDir)).toEqual([]);
    });

    test('the folders it changed are synced to disk before the move counts as done', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const synced: string[] = [];
        const seams: MoveSeams = {
            fsyncDir: (dir) => {
                expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).not.toBeNull();
                expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
                synced.push(dir.toString());
            },
        };
        await s.move(seams);
        expect(synced).toContain(s.syncDir);
        expect(synced).toContain(s.newDir);
    });

    test('a read-only folder made writable to move is read-only again after a crash and a resume', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'Locked', 'a.txt'), 'a');
        chmodSync(path.join(s.syncDir, 'Locked'), 0o555);
        let crashed = false;
        const crash: MoveSeams = {
            onStep: (step) => {
                if (step === 'opened' && !crashed) {
                    crashed = true;
                    throw new Error('killed');
                }
            },
        };
        await expect(s.move(crash)).rejects.toThrow('killed');
        await s.move();
        expect(modeOf(path.join(s.newDir, 'Locked'))).toBe(0o555);
        expect(readFileSync(path.join(s.newDir, 'Locked', 'a.txt'), 'utf8')).toBe('a');
    });

    test('names and link targets that are not UTF-8 move byte for byte, on one disk and across disks', async () => {
        const s = setup();
        const odd = (...parts: Array<string | number[]>) =>
            Buffer.concat(parts.map((p) => (typeof p === 'string' ? Buffer.from(p) : Buffer.from(p))));
        const sync = Buffer.from(s.syncDir);
        writeFileSync(odd(s.syncDir, '/bad-', [0xff, 0xfe], '.txt'), 'odd bytes');
        mkdirSync(path.join(s.syncDir, 'Docs'));
        writeFileSync(odd(s.syncDir, '/Docs/inner-', [0xff], '.txt'), 'inner');
        symlinkSync(odd('tgt-', [0xff]), odd(s.syncDir, '/ln'));
        s.put(path.join(s.newDir, 'Docs', 'other.txt'), 'x'); // Docs is merged, not renamed
        s.resuming(); // as only then can the new folder hold a name already
        const names = (dir: Buffer) => readdirSync(dir, { encoding: 'buffer' }).map((b) => b.toString('hex')).sort();
        const before = { top: names(sync), docs: names(odd(s.syncDir, '/Docs')) };

        await s.move();
        const moved = Buffer.from(s.newDir);
        expect(names(moved)).toEqual(before.top);
        expect(names(odd(s.newDir, '/Docs')).filter((h) => h !== Buffer.from('other.txt').toString('hex'))).toEqual(before.docs);
        expect((readlinkSync(odd(s.newDir, '/ln'), { encoding: 'buffer' }) as Buffer).toString('hex')).toBe(odd('tgt-', [0xff]).toString('hex'));

        rmSync(path.join(s.newDir, 'Docs', 'other.txt'));
        await s.move(acrossDisks(), s.newDir, s.syncDir);
        expect(names(sync)).toEqual(before.top);
        expect(names(odd(s.syncDir, '/Docs'))).toEqual(before.docs);
        expect(readFileSync(odd(s.syncDir, '/bad-', [0xff, 0xfe], '.txt'), 'utf8')).toBe('odd bytes');
        expect((readlinkSync(odd(s.syncDir, '/ln'), { encoding: 'buffer' }) as Buffer).toString('hex')).toBe(odd('tgt-', [0xff]).toString('hex'));
    });

    test('a long name taken in the new folder gets a conflict name that fits, never splitting a character', async () => {
        const s = setup();
        const long = `${'L'.repeat(246)}.txt`; // 250 bytes
        const accented = `${'é'.repeat(125)}`; // 250 bytes, two per character
        for (const name of [long, accented]) {
            s.put(path.join(s.syncDir, name), 'synced');
            s.put(path.join(s.newDir, name), 'was there', 1_600_000_000);
        }
        s.resuming();
        await s.move();
        const stored = readdirSync(s.newDir, { encoding: 'buffer' });
        expect(stored).toHaveLength(4);
        for (const name of stored) {
            expect(name.length).toBeLessThanOrEqual(255);
            expect(Buffer.from(name.toString('utf8')).equals(name)).toBe(true); // still valid UTF-8
        }
        expect(readFileSync(path.join(s.newDir, long), 'utf8')).toBe('synced');
        expect(readFileSync(path.join(s.newDir, accented), 'utf8')).toBe('synced');
        const kept = stored.map((b) => b.toString()).filter((n) => n.includes('(conflict '));
        expect(kept.map((n) => readFileSync(path.join(s.newDir, n), 'utf8'))).toEqual(['was there', 'was there']);
        expect(kept.some((n) => n.endsWith('.txt'))).toBe(true);
    });

    test('a step aside cut short between its link and unlink leaves one conflict name, not two', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'a.txt'), 'synced');
        s.put(path.join(s.newDir, 'a.txt'), 'was there', 1_600_000_000);
        // What the step aside leaves when it dies between link(2) and unlink(2), in an earlier run
        const earlier = formatConflictFileName('a.txt', new Date(2026, 0, 1, 10, 0, 0));
        linkSync(path.join(s.newDir, 'a.txt'), path.join(s.newDir, earlier));
        s.resuming();

        await s.move();
        expect(readdirSync(s.newDir).sort()).toEqual([earlier, 'a.txt'].sort());
        expect(readFileSync(path.join(s.newDir, 'a.txt'), 'utf8')).toBe('synced');
        expect(readFileSync(path.join(s.newDir, earlier), 'utf8')).toBe('was there');
    });

    test('resuming, nothing in the new folder is replaced: a folder is merged into, a taken name steps aside', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'Docs', 'same.txt'), 'synced copy');
        s.put(path.join(s.syncDir, 'Docs', 'new.txt'), 'new');
        s.put(path.join(s.syncDir, 'top.txt'), 'synced top');
        s.put(path.join(s.newDir, 'Docs', 'same.txt'), 'was there');
        s.put(path.join(s.newDir, 'Docs', 'kept.txt'), 'kept');
        s.put(path.join(s.newDir, 'top.txt'), 'was there too');
        s.resuming();

        await s.move();

        const b = (rel: string) => readFileSync(path.join(s.newDir, rel), 'utf8');
        expect(b('Docs/same.txt')).toBe('synced copy');
        expect(b(`Docs/${formatConflictFileName('same.txt', when)}`)).toBe('was there');
        expect(b('Docs/new.txt')).toBe('new');
        expect(b('Docs/kept.txt')).toBe('kept');
        expect(b('top.txt')).toBe('synced top');
        expect(b(formatConflictFileName('top.txt', when))).toBe('was there too');
        expect(readdirSync(s.syncDir)).toEqual([]);
    });

    test('a folder already in the new folder keeps its own mode, a read-only one too, as entries are merged into it', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'Docs', 'a.txt'), 'a');
        s.put(path.join(s.syncDir, 'Locked', 'b.txt'), 'b');
        chmodSync(path.join(s.syncDir, 'Docs'), 0o775);
        s.put(path.join(s.newDir, 'Docs', 'moved.txt'), 'moved already');
        s.put(path.join(s.newDir, 'Locked', 'moved.txt'), 'moved too');
        chmodSync(path.join(s.newDir, 'Docs'), 0o750);
        chmodSync(path.join(s.newDir, 'Locked'), 0o555);
        s.resuming();

        await s.move();

        expect(modeOf(path.join(s.newDir, 'Docs'))).toBe(0o750);
        expect(modeOf(path.join(s.newDir, 'Locked'))).toBe(0o555);
        expect(readFileSync(path.join(s.newDir, 'Docs', 'a.txt'), 'utf8')).toBe('a');
        expect(readFileSync(path.join(s.newDir, 'Locked', 'b.txt'), 'utf8')).toBe('b');
        expect(readFileSync(path.join(s.newDir, 'Locked', 'moved.txt'), 'utf8')).toBe('moved too');
    });

    test('a file saved into the old folder during the move is moved in another round', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'a.txt'), 'a');
        let saved = false;
        const seams: MoveSeams = {
            onStep: (step) => {
                if (step === 'entry' && !saved) {
                    saved = true;
                    writeFileSync(path.join(s.syncDir, 'late.txt'), 'late'); // an app saves meanwhile
                }
            },
        };
        await s.move(seams);
        expect(readdirSync(s.newDir).sort()).toEqual(['a.txt', 'late.txt']);
        expect(readdirSync(s.syncDir)).toEqual([]);
    });

    test('a missing old folder is an empty one', async () => {
        const s = setup();
        rmSync(s.syncDir, { recursive: true });
        await s.move();
        expect(readdirSync(s.newDir)).toEqual([]);
        expect(s.stateDb.getSettings().syncDir).toBe(s.newDir);
    });

    test('a destination that folds case refuses names that differ only in case, before anything moves, naming them', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'Docs', 'Report.txt'), 'one');
        s.put(path.join(s.syncDir, 'Docs', 'report.txt'), 'two');
        s.put(path.join(s.syncDir, 'fine.txt'), 'fine');
        const before = snapshot(s.syncDir);
        const folds: MoveSeams = { destinationFoldsCase: () => true };
        await expect(s.move(folds)).rejects.toThrow(/differ only in case.*Docs\/(Report|report)\.txt/);
        expect(snapshot(s.syncDir)).toEqual(before);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        // The same tree to a destination that keeps case moves
        await s.move();
        expect(readdirSync(path.join(s.newDir, 'Docs')).sort()).toEqual(['Report.txt', 'report.txt']);
    });

    test('the probes it makes at the destination are gone after the move, either way', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const probes = (dir: string) => readdirSync(dir).filter((n) => n.startsWith('.proton-drive-tmp-move-'));
        await s.move();
        expect(probes(s.newDir)).toEqual([]);
        await s.move(acrossDisks(), s.newDir, s.syncDir);
        expect(probes(s.syncDir)).toEqual([]);
    });
});

describe('moving the sync folder across disks', () => {
    test('copies file by file, keeping modes, times and links, and removes each source once its copy is verified', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir);
        await s.move(acrossDisks());
        expect(snapshot(s.newDir)).toEqual(before);
        expect(readdirSync(s.syncDir)).toEqual([]);
        // No copy in progress is left behind under a temporary name
        expect(Object.keys(snapshot(s.newDir)).filter((rel) => rel.includes('.proton-drive-tmp-move-'))).toEqual([]);
    });

    test('a crash after some files, at any step, is finished by running it again, with nothing lost or duplicated', async () => {
        for (const crashAt of ['copied', 'placed', 'removed'] as const) {
            const s = setup();
            s.fillTree(s.syncDir);
            const before = snapshot(s.syncDir, { folderTimes: false });
            let n = 0;
            const crash = acrossDisks({
                onStep: (step) => {
                    if (step === crashAt && ++n === 3) throw new Error('killed');
                },
            });
            await expect(s.move(crash)).rejects.toThrow('killed');
            expect([crashAt, s.stateDb.getMeta(SYNC_DIR_MOVING) !== null]).toEqual([crashAt, true]);

            await s.move(acrossDisks());
            expect([crashAt, snapshot(s.newDir, { folderTimes: false })]).toEqual([crashAt, before]);
            expect([crashAt, readdirSync(s.syncDir)]).toEqual([crashAt, []]);
        }
    });

    test('a partial copy left by a crash is never shown under the real name and is replaced on the next run', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir, { folderTimes: false });
        let copies = 0;
        let partial: Buffer = Buffer.alloc(0);
        const crash = acrossDisks({
            copyFile: (from, to) => {
                if (++copies === 2) {
                    partial = to;
                    throw new Error('killed');
                }
                copyFileSync(from, to);
            },
        });
        await expect(s.move(crash)).rejects.toThrow('killed');
        // A real crash mid-copy leaves the partial copy where it was being written
        writeFileSync(partial, 'half');
        expect(path.dirname(partial.toString()).startsWith(s.newDir)).toBe(true);
        expect(path.basename(partial.toString())).toStartWith('.proton-drive-tmp-');

        await s.move(acrossDisks());
        expect(snapshot(s.newDir, { folderTimes: false })).toEqual(before);
    });

    test('a file already copied by an earlier run counts as moved; a different one there steps aside', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'same.txt'), 'same', 1_700_000_000);
        s.put(path.join(s.syncDir, 'differs.txt'), 'ours', 1_700_000_000);
        s.put(path.join(s.newDir, 'same.txt'), 'same', 1_700_000_000); // copied, source not yet removed
        s.put(path.join(s.newDir, 'differs.txt'), 'something else', 1_700_000_000);
        s.resuming();

        await s.move(acrossDisks());

        expect(readdirSync(s.newDir).sort()).toEqual([formatConflictFileName('differs.txt', when), 'differs.txt', 'same.txt'].sort());
        expect(readFileSync(path.join(s.newDir, 'differs.txt'), 'utf8')).toBe('ours');
        expect(readFileSync(path.join(s.newDir, formatConflictFileName('differs.txt', when)), 'utf8')).toBe('something else');
        expect(readdirSync(s.syncDir)).toEqual([]);
    });

    test('read-only folders move, keeping their modes', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'Locked', 'Inner', 'a.txt'), 'a', 1_700_000_000);
        chmodSync(path.join(s.syncDir, 'Locked', 'Inner'), 0o555);
        chmodSync(path.join(s.syncDir, 'Locked'), 0o555);
        const before = snapshot(s.syncDir, { folderTimes: false });
        await s.move(acrossDisks());
        expect(snapshot(s.newDir, { folderTimes: false })).toEqual(before);
        expect(readdirSync(s.syncDir)).toEqual([]);
    });

    test('a destination that rounds times to 2 s and refuses chmod (exFAT, FAT) takes every file, even after a crash', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir, { folderTimes: false });
        const fat: MoveSeams = {
            setTimes: (p, atime, mtime) => utimesSync(p, Math.round(atime / 2) * 2, Math.round(mtime / 2) * 2),
            setMode: () => {
                throw Object.assign(new Error('EPERM: operation not permitted, chmod'), { code: 'EPERM' });
            },
        };
        let n = 0;
        const crash = acrossDisks({
            ...fat,
            onStep: (step) => {
                if (step === 'placed' && ++n === 2) throw new Error('killed');
            },
        });
        await expect(s.move(crash)).rejects.toThrow('killed');
        await s.move(acrossDisks(fat));
        // Every file whole and once: contents and links as they were (times and modes as the disk allows)
        const after = snapshot(s.newDir, { folderTimes: false });
        const content = (snap: Record<string, string>) =>
            Object.fromEntries(Object.entries(snap).map(([k, v]) => [k, v.startsWith('file') ? v.split(' ').slice(-1)[0] : v.split(' ')[0]]));
        expect(content(after)).toEqual(content(before));
        expect(readdirSync(s.syncDir)).toEqual([]);
        expect(s.logs.some((l) => l.startsWith('warn') && l.includes('EPERM'))).toBe(true);
    });

    test('an I/O error setting a mode is not taken for a disk that can\'t keep modes: the move stops and a re-run finishes it', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir);
        let failed = false;
        const flaky = acrossDisks({
            setMode: (p, mode) => {
                if (!failed && !p.toString().includes('.proton-drive-tmp-move-probe')) {
                    failed = true;
                    throw Object.assign(new Error('EIO: i/o error, chmod'), { code: 'EIO' });
                }
                chmodSync(p, mode);
            },
        });
        await expect(s.move(flaky)).rejects.toThrow('EIO');
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).not.toBeNull();
        await s.move(acrossDisks());
        expect(snapshot(s.newDir, { folderTimes: false })).toEqual(
            Object.fromEntries(Object.entries(before).map(([k, v]) => [k, v.startsWith('dir') ? v.split(' ').slice(0, 2).join(' ') : v])),
        );
    });

    test('a read-only folder whose copy was cut short between making it and opening its source resumes', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'Locked', 'Inner', 'a.txt'), 'a');
        chmodSync(path.join(s.syncDir, 'Locked', 'Inner'), 0o555);
        chmodSync(path.join(s.syncDir, 'Locked'), 0o555);
        // Cut short as Locked is made, then (Locked being there) as Inner is made
        for (let run = 0; run < 2; run++) {
            const crash = acrossDisks({
                onStep: (step) => {
                    if (step === 'made') throw new Error('killed');
                },
            });
            await expect(s.move(crash)).rejects.toThrow('killed');
        }
        await s.move(acrossDisks());
        expect(readFileSync(path.join(s.newDir, 'Locked', 'Inner', 'a.txt'), 'utf8')).toBe('a');
        expect(modeOf(path.join(s.newDir, 'Locked'))).toBe(0o555);
        expect(modeOf(path.join(s.newDir, 'Locked', 'Inner'))).toBe(0o555);
        expect(readdirSync(s.syncDir)).toEqual([]);
    });

    test('a read-only folder holding a fifo is left behind with the fifo, and the move completes', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'Locked', 'a.txt'), 'a');
        expect(Bun.spawnSync(['mkfifo', path.join(s.syncDir, 'Locked', 'pipe')]).exitCode).toBe(0);
        chmodSync(path.join(s.syncDir, 'Locked'), 0o555);

        await s.move(acrossDisks());
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        expect(readFileSync(path.join(s.newDir, 'Locked', 'a.txt'), 'utf8')).toBe('a');
        expect(lstatSync(path.join(s.syncDir, 'Locked', 'pipe')).isFIFO()).toBe(true);
        expect(modeOf(path.join(s.syncDir, 'Locked'))).toBe(0o555);
        expect(modeOf(path.join(s.newDir, 'Locked'))).toBe(0o555);
        expect(s.logs.some((l) => l.startsWith('warn') && l.includes('Locked'))).toBe(true);
    });

    test('a long name copied across disks keeps its name', async () => {
        const s = setup();
        const long = `${'M'.repeat(251)}.txt`;
        s.put(path.join(s.syncDir, long), 'synced');
        await s.move(acrossDisks());
        expect(readFileSync(path.join(s.newDir, long), 'utf8')).toBe('synced');
    });

    test('a fifo is left where it is and logged; everything else moves', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'Docs', 'a.txt'), 'a');
        expect(Bun.spawnSync(['mkfifo', path.join(s.syncDir, 'Docs', 'pipe')]).exitCode).toBe(0);

        await s.move(acrossDisks());

        expect(readFileSync(path.join(s.newDir, 'Docs', 'a.txt'), 'utf8')).toBe('a');
        expect(lstatSync(path.join(s.syncDir, 'Docs', 'pipe')).isFIFO()).toBe(true);
        expect(existsSync(path.join(s.newDir, 'Docs', 'pipe'))).toBe(false);
        expect(s.logs.some((l) => l.startsWith('warn') && l.includes('pipe'))).toBe(true);
    });
});

describe('mergeInto', () => {
    test('a second name of the same file, or an identical copy, is dropped instead of kept twice', () => {
        const s = setup();
        const [from, to] = [path.join(s.root, 'from'), path.join(s.root, 'to')];
        s.put(path.join(from, 'linked.txt'), 'x');
        s.put(path.join(to, 'other.txt'), 'y');
        linkSync(path.join(from, 'linked.txt'), path.join(to, 'linked.txt'));
        s.put(path.join(from, 'copy.txt'), 'same', 1_700_000_000);
        s.put(path.join(to, 'copy.txt'), 'same', 1_700_000_000);
        // The same bytes with another time (a disk that rounds times) are the same file too
        s.put(path.join(from, 'touched.txt'), 'same', 1_700_000_000);
        s.put(path.join(to, 'touched.txt'), 'same', 1_700_000_002);
        s.put(path.join(from, 'differs.txt'), 'abcd', 1_700_000_000);
        s.put(path.join(to, 'differs.txt'), 'abce', 1_700_000_000);
        // The same bytes with another mode (an executable bit) are a different file
        s.put(path.join(from, 'run.sh'), 'echo', 1_700_000_000, 0o755);
        s.put(path.join(to, 'run.sh'), 'echo', 1_700_000_000, 0o644);
        for (const name of ['linked.txt', 'copy.txt', 'touched.txt', 'differs.txt', 'run.sh']) {
            mergeInto(path.join(from, name), path.join(to, name), { now: when });
        }
        expect(readdirSync(from)).toEqual([]);
        expect(readdirSync(to).sort()).toEqual(
            [
                'copy.txt',
                'differs.txt',
                formatConflictFileName('differs.txt', when),
                'linked.txt',
                'other.txt',
                'run.sh',
                formatConflictFileName('run.sh', when),
                'touched.txt',
            ].sort(),
        );
    });
});

// Issue #30: the sync folder moved to a new place
describe('relocateFiles', () => {
    const relocation = (s: ReturnType<typeof setup>) => {
        const to = path.join(s.root, 'Elsewhere');
        const relocate = (seams?: MoveSeams) =>
            relocateFiles({ stateDb: s.stateDb, from: s.syncDir, to, logger: s.logger, now: when, seams });
        return { to, relocate };
    };

    test('across disks: copied and verified file by file, sources removed, the new folder saved', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        s.record('Docs/report.odt');
        const before = snapshot(s.syncDir);
        const records = s.stateDb.getAllItems();
        const { to, relocate } = relocation(s);

        await relocate(acrossDisks());

        expect(snapshot(to)).toEqual(before);
        expect(readdirSync(s.syncDir)).toEqual([]);
        expect(s.stateDb.getSettings().syncDir).toBe(to);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        expect(s.stateDb.getAllItems()).toEqual(records);
    });

    test('a crash part way is finished at the next start, which saves the new folder', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir, { folderTimes: false });
        const { to, relocate } = relocation(s);
        let n = 0;
        const crash = acrossDisks({
            onStep: (step) => {
                if (step === 'placed' && ++n === 2) throw new Error('killed');
            },
        });
        await expect(relocate(crash)).rejects.toThrow('killed');
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
        expect(JSON.parse(s.stateDb.getMeta(SYNC_DIR_MOVING)!)).toEqual({ from: s.syncDir, to });

        expect(await finishRelocation({ stateDb: s.stateDb, logger: s.logger, seams: acrossDisks() })).toBe(true);
        expect(snapshot(to, { folderTimes: false })).toEqual(before);
        expect(readdirSync(s.syncDir)).toEqual([]);
        expect(s.stateDb.getSettings().syncDir).toBe(to);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        expect(await finishRelocation({ stateDb: s.stateDb, logger: s.logger })).toBe(false);
    });

    test('running out of space stops with every file whole in one place or the other, and the move still marked', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir);
        const { to, relocate } = relocation(s);
        let copies = 0;
        await expect(
            relocate(
                acrossDisks({
                    copyFile: (from, dest) => {
                        if (++copies === 2) {
                            writeFileSync(dest, 'part');
                            throw enospc();
                        }
                        copyFileSync(from, dest);
                    },
                }),
            ),
        ).rejects.toThrow(/ENOSPC/);
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).not.toBeNull();
        const moved = snapshot(to);
        const left = snapshot(s.syncDir);
        for (const [rel, entry] of Object.entries(before)) {
            if (!entry.startsWith('dir')) expect([rel, left[rel] ?? moved[rel]]).toEqual([rel, entry]);
        }
        expect(Object.keys(moved).filter((rel) => rel.includes('.proton-drive-tmp-move-'))).toEqual([]);
    });

    test('a new folder that already holds files is refused before anything happens; one holding only our own leftovers is not', async () => {
        const s = setup();
        s.fillTree(s.syncDir);
        const before = snapshot(s.syncDir);
        const { to, relocate } = relocation(s);
        s.put(path.join(to, 'mine.txt'), "the user's own");
        await expect(relocate()).rejects.toThrow(/Choose an empty folder, or a new one: .* already holds files/);
        expect(snapshot(s.syncDir)).toEqual(before);
        expect(readdirSync(to)).toEqual(['mine.txt']);
        expect(s.stateDb.getMeta(SYNC_DIR_MOVING)).toBeNull();
        expect(s.stateDb.getSettings().syncDir).toBe(s.syncDir);

        rmSync(path.join(to, 'mine.txt'));
        s.put(path.join(to, '.proton-drive-tmp-move-0123456789abcdef'), 'a copy a crash left');
        await relocate();
        expect(readFileSync(path.join(to, 'Docs', 'report.odt'), 'utf8')).toBe('report');
        expect(readdirSync(s.syncDir)).toEqual([]);
        expect(s.stateDb.getSettings().syncDir).toBe(to);
    });

    test('a record whose file was already gone is dropped, so the file comes back rather than being trashed', async () => {
        const s = setup();
        s.put(path.join(s.syncDir, 'here.txt'), 'here');
        s.record('here.txt');
        s.record('deleted while the app was closed.txt');
        const { relocate } = relocation(s);
        await relocate();
        expect(s.stateDb.getAllItems().map((r) => r.localRelPath)).toEqual(['here.txt']);
    });
});
