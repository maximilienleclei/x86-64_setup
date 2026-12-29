import { describe, expect, test } from 'bun:test';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { actionNotifySendArgs, escapeMarkup, notifySendArgs, sendActionNotification } from '../src/linux/notifications';

// A name in a notification is someone else's text: the desktop reads a body as markup, and notify-send reads anything
// that starts with "-" as one of its options
describe("notify-send's arguments", () => {
    const title = 'Could not sync -h';
    const body = '-h & <b>Tom & Jerry</b>.txt';
    const escaped = '-h &amp; &lt;b&gt;Tom &amp; Jerry&lt;/b&gt;.txt';

    test('markup is escaped', () => {
        expect(escapeMarkup('a<b>&c')).toBe('a&lt;b&gt;&amp;c');
        expect(escapeMarkup('plain')).toBe('plain');
    });

    test('a plain notification: "--" ends the options, and only the body, which is markup, is escaped', () => {
        const argv = notifySendArgs({ title, body });
        expect(argv.slice(-3)).toEqual(['--', title, escaped]);
        expect(argv.indexOf('--')).toBe(argv.length - 3);
    });

    test('a notification with buttons: the same, the buttons before "--"', () => {
        const argv = actionNotifySendArgs({ title, body, actions: [{ key: 'k', label: 'L' }] });
        expect(argv.slice(-3)).toEqual(['--', title, escaped]);
        expect(argv.indexOf('--')).toBe(argv.length - 3);
        expect(argv).toContain('--action=k=L');
        expect(argv).toContain('--wait');
    });

    test('notify-send itself is given them', async () => {
        const dir = mkdtempSync(path.join(os.tmpdir(), 'notify-'));
        try {
            const script = path.join(dir, 'fake-notify');
            writeFileSync(script, `#!/bin/sh\nprintf '%s\\n' "$@" > "${dir}/args"\n`, { mode: 0o755 });
            await sendActionNotification({ title, body, actions: [{ key: 'k', label: 'L' }], command: script });
            expect(readFileSync(path.join(dir, 'args'), 'utf8').split('\n').slice(-4, -1)).toEqual(['--', title, escaped]);
        } finally {
            rmSync(dir, { recursive: true, force: true });
        }
    });
});
