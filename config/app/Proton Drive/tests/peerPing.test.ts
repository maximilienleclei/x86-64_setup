import { describe, expect, test } from 'bun:test';

import { PeerPing, peersFromEnv } from '../src/daemon/peerPing';
import { EventManager } from '@protontech/drive-sdk/internal/events/eventManager';

const MESSAGE = 'protondrive-look v1';

function harness(peers: string[], own = ['192.168.1.5']) {
    const sent: Array<[string, number, string]> = [];
    const looks: number[] = [];
    let hear: ((data: Buffer, address: string) => void) | null = null;
    let clock = 1_000_000;
    const timers: Array<{ at: number; run: () => void; cancelled: boolean }> = [];
    const ping = new PeerPing({
        peers,
        port: 47127,
        look: () => looks.push(clock),
        logger: { info: () => {}, warn: () => {} },
        localAddresses: () => new Set(own),
        bind: async (_port, onData) => {
            hear = onData;
            return { send: (data, port, address) => sent.push([data, port, address]) > 0, close: () => {} };
        },
        schedule: (run, delayMs) => {
            const timer = { at: clock + delayMs, run, cancelled: false };
            timers.push(timer);
            return () => (timer.cancelled = true);
        },
        now: () => clock,
    });
    const advance = (ms: number) => {
        clock += ms;
        for (const timer of timers.filter((t) => !t.cancelled && t.at <= clock)) {
            timer.cancelled = true;
            timer.run();
        }
    };
    return { ping, sent, looks, hear: (data: string, address: string) => hear!(Buffer.from(data), address), advance };
}

describe('telling the other computers to look now', () => {
    test('peers come from the environment, and a bad port is the default', () => {
        expect(peersFromEnv({ PROTONDRIVE_PEERS: '100.64.0.1, 100.64.0.2,,', PROTONDRIVE_PEER_PORT: '4000' })).toEqual({
            peers: ['100.64.0.1', '100.64.0.2'],
            port: 4000,
        });
        expect(peersFromEnv({}).peers).toEqual([]);
        expect(peersFromEnv({ PROTONDRIVE_PEER_PORT: 'nope' }).port).toBe(47127);
    });

    test('changes made together are one ping to each peer, never to this computer itself', async () => {
        const h = harness(['100.64.0.1', '100.64.0.2', '192.168.1.5']);
        await h.ping.start();
        h.ping.changed();
        h.ping.changed();
        h.ping.changed();
        expect(h.sent).toEqual([]);
        h.advance(300);
        expect(h.sent).toEqual([
            [MESSAGE, 47127, '100.64.0.1'],
            [MESSAGE, 47127, '100.64.0.2'],
        ]);
        h.ping.changed();
        h.advance(300);
        expect(h.sent.length).toBe(4);
    });

    test('a ping from a peer looks now and once more a little later; anything else is ignored', async () => {
        const h = harness(['100.64.0.1']);
        await h.ping.start();
        h.hear('something else', '100.64.0.1');
        h.hear(MESSAGE, '100.64.0.9'); // Not a peer
        expect(h.looks).toEqual([]);
        h.hear(MESSAGE, '::ffff:100.64.0.1');
        expect(h.looks.length).toBe(1);
        h.advance(3_000);
        expect(h.looks.length).toBe(2);
    });

    test('pings in a burst look at most once a second', async () => {
        const h = harness(['100.64.0.1']);
        await h.ping.start();
        for (let i = 0; i < 10; i++) h.hear(MESSAGE, '100.64.0.1');
        expect(h.looks.length).toBe(1);
        h.advance(1_000);
        h.hear(MESSAGE, '100.64.0.1');
        expect(h.looks.length).toBe(2);
    });

    test('no peers: nothing is bound, sent or heard', async () => {
        const h = harness([]);
        await h.ping.start();
        expect(h.ping.enabled).toBe(false);
        h.ping.changed();
        h.advance(1_000);
        expect(h.sent).toEqual([]);
    });
});

describe("the SDK's events fetched now", () => {
    const manager = () => {
        const fetches: string[] = [];
        let release: (() => void) | null = null;
        const specialized = {
            getLogger: () => ({ info: () => {}, error: () => {}, warn: () => {}, debug: () => {} }),
            getLatestEventId: async () => 'e0',
            async *getEvents(eventId: string) {
                fetches.push(eventId);
                if (release === null) {
                    await new Promise<void>((resolve) => (release = resolve));
                }
            },
        };
        const m = new EventManager(specialized as never, 3600, 'e0');
        return { m, fetches, release: () => release?.() };
    };

    test('pollNow fetches at once instead of waiting for the next poll, and once more after a fetch going', async () => {
        const { m, fetches, release } = manager();
        await m.start(); // Fetches at once (it has an event id), and waits on the first fetch
        expect(fetches.length).toBe(1);
        m.pollNow(); // During that fetch: one more follows it
        expect(fetches.length).toBe(1);
        release();
        await Bun.sleep(5);
        expect(fetches.length).toBe(2);
        m.pollNow(); // Idle, waiting for its next poll an hour away: now
        await Bun.sleep(5);
        expect(fetches.length).toBe(3);
        await m.stop();
        m.pollNow();
        await Bun.sleep(5);
        expect(fetches.length).toBe(3);
    });
});

describe('the real UDP socket', () => {
    test('a ping to a peer that is off (port unreachable) never ends the process', async () => {
        const ping = new PeerPing({
            peers: ['127.0.0.1'],
            port: 47998,
            look: () => {},
            logger: { info: () => {}, warn: () => {} },
            localAddresses: () => new Set(),
            schedule: (run) => {
                run();
                return () => {};
            },
        });
        await ping.start();
        // Nothing listens there but this socket itself is the peer port: point it at a closed port instead
        (ping as any).port = 9;
        ping.changed();
        ping.changed();
        await Bun.sleep(300);
        ping.stop();
        expect(true).toBe(true); // Still here
    });
});

describe("how often Proton Drive's events are fetched", () => {
    test("every 30 s for the own volume, as Proton asks of third-party apps (peer pings bring the user's own changes sooner)", async () => {
        const { OWN_VOLUME_POLLING_INTERVAL } = await import('@protontech/drive-sdk/internal/events/index');
        expect(OWN_VOLUME_POLLING_INTERVAL).toBe(30);
    });

    test('each wait varies by up to a fifth either way, so clients started together drift apart', () => {
        const specialized = {
            getLogger: () => ({ info: () => {}, error: () => {}, warn: () => {}, debug: () => {} }),
            getLatestEventId: async () => 'e0',
            async *getEvents() {},
        };
        const m = new EventManager(specialized as never, 30, 'e0');
        const waits = Array.from({ length: 200 }, () => (m as any).nextPollTimeout as number);
        expect(Math.min(...waits)).toBeGreaterThanOrEqual(24_000);
        expect(Math.max(...waits)).toBeLessThanOrEqual(36_000);
        expect(new Set(waits).size).toBeGreaterThan(50);
    });
});
