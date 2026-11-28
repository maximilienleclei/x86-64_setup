import { describe, expect, test } from 'bun:test';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';

// The project's Markdown files: their relative links must all lead somewhere, and the README must credit what the
// project is built from.
const ROOT = path.resolve(import.meta.dir, '..');
const read = (rel: string) => readFileSync(path.join(ROOT, rel), 'utf8');
const DOCS = ['README.md', 'AGENTS.md', 'THIRD_PARTY_NOTICES.md'];

/** GitHub's anchor for a heading: lower case, punctuation dropped (but - and _ kept), spaces to hyphens. */
export function anchorOf(heading: string): string {
    return heading
        .trim()
        .toLowerCase()
        .replace(/`/g, '')
        .replace(/[^\p{L}\p{N}\s_-]/gu, '')
        .replace(/\s/g, '-');
}

function anchorsIn(markdown: string): Set<string> {
    const out = new Set<string>();
    let fenced = false;
    for (const line of markdown.split('\n')) {
        if (line.startsWith('```')) fenced = !fenced;
        const m = !fenced && line.match(/^#{1,6} (.+)$/);
        if (m) out.add(anchorOf(m[1]!));
    }
    return out;
}

/** Every relative link and image target in a Markdown file: [text](target), <img src="target">, <a href="target">. */
function relativeTargets(markdown: string): string[] {
    const body = markdown.replace(/```[\s\S]*?```/g, '');
    const targets = [
        ...[...body.matchAll(/\]\(([^)\s]+)\)/g)].map((m) => m[1]!),
        ...[...body.matchAll(/<(?:img|a)\s[^>]*(?:src|href)="([^"]+)"/g)].map((m) => m[1]!),
    ];
    return targets.filter((t) => !/^[a-z]+:/i.test(t));
}

describe('anchors (#521)', () => {
    test('match GitHub\'s', () => {
        expect(anchorOf('Works best with')).toBe('works-best-with');
        expect(anchorOf('Uninstalling, or going back to an older version')).toBe('uninstalling-or-going-back-to-an-older-version');
        expect(anchorOf('Debian, Ubuntu, Mint and Pop!_OS (`.deb`)')).toBe('debian-ubuntu-mint-and-pop_os-deb');
    });
});

describe('the README and docs', () => {
    for (const doc of DOCS) {
        test(`every relative link and anchor in ${doc} leads somewhere`, () => {
            const broken: string[] = [];
            for (const target of relativeTargets(read(doc))) {
                const [file, anchor] = target.split('#') as [string, string | undefined];
                const resolved = file === '' ? path.join(ROOT, doc) : path.resolve(path.dirname(path.join(ROOT, doc)), file);
                if (!existsSync(resolved)) {
                    broken.push(`${target}: no such file`);
                } else if (anchor !== undefined && resolved.endsWith('.md') && !anchorsIn(readFileSync(resolved, 'utf8')).has(anchor)) {
                    broken.push(`${target}: no such heading`);
                }
            }
            expect(broken).toEqual([]);
        });
    }

    test('the README credits kosidhar/proton-drive and Proton\'s Drive SDK, and says how to build and test', () => {
        const readme = read('README.md').replace(/\s+/g, ' ');
        expect(readme).toContain(
            "Built from kosidhar/proton-drive (MIT) by Gautam Chauhan, https://github.com/kosidhar/proton-drive, and Proton's Drive SDK (MIT), https://github.com/ProtonDriveApps/sdk",
        );
        expect(readme).toContain('bun install --frozen-lockfile && bun ./scripts/build.ts');
        expect(readme).toContain('bun test tests');
    });

    test('AGENTS.md lists every check', () => {
        const agents = read('AGENTS.md');
        for (const check of [
            'bun test tests',
            'bunx tsc --noEmit',
            'python3 linux/tray/test_proton_drive_tray.py',
            'python3 linux/chooser/test_choose_folders.py',
        ]) {
            expect(agents).toContain(`\`${check}\``);
        }
    });
});
