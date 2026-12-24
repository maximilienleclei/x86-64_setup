// The daemon's status as it changes, for the tray and other clients that would otherwise ask for it every second or two.
//
// GET /api/status/stream: newline-delimited JSON, one whole status a line (what GET /api/status answers): the status at
//   once, then a line each time it differs from the last one sent. Nothing is sent on a timer. A reader that falls
//   behind is dropped; it reconnects and gets the whole status again.
//
// What says the status may have changed calls StatusChanges.changed(): the engine (each field and collection its
// getStatus() reads, the settings), the folder's moves, the account's refresh, and each request that changes something.
// changed() is cheap and may be called too often: the status is built again DELAY_MS after the first call of a burst,
// and sent only if it differs. A status sent is built once more SETTLE_MS later, for what is cached that long (the
// engine's summary stats).

import { STATUS_STATS_MAX_AGE_MS } from '../sync/syncEngine';

type Schedule = (run: () => void, delayMs: number) => () => void;
type StatusListener = (status: unknown) => void;

const DELAY_MS = 250;
const QUEUE_LINES = 16; // Lines that may wait for a slow reader before it is dropped (each holds the whole status)

const realSchedule: Schedule = (run, delayMs) => {
    const timer = setTimeout(run, delayMs);
    return () => clearTimeout(timer);
};

export class StatusChanges {
    private readonly delayMs: number;
    private readonly settleMs: number;
    private readonly schedule: Schedule;
    private readonly listeners = new Set<StatusListener>();
    private cancel: (() => void) | null = null;
    private building = false;
    private again = false;
    private last: string | null = null; // The status last sent, as JSON

    constructor(
        private readonly build: () => Promise<unknown>,
        opts: { delayMs?: number; settleMs?: number; schedule?: Schedule } = {},
    ) {
        this.delayMs = opts.delayMs ?? DELAY_MS;
        this.settleMs = opts.settleMs ?? STATUS_STATS_MAX_AGE_MS;
        this.schedule = opts.schedule ?? realSchedule;
    }

    get listening(): number {
        return this.listeners.size;
    }

    // What the status shows may have changed
    changed(): void {
        this.later(this.delayMs);
    }

    // listener gets each status that differs from the last one sent; the status as it is now comes from current()
    subscribe(listener: StatusListener): () => void {
        this.listeners.add(listener);
        return () => {
            this.listeners.delete(listener);
            if (this.listeners.size === 0) {
                this.cancel?.();
                this.cancel = null;
                this.last = null;
            }
        };
    }

    // The status now, built at once; it counts as sent
    async current(): Promise<unknown> {
        const status = await this.build();
        this.last = JSON.stringify(status);
        return status;
    }

    private later(delayMs: number): void {
        if (this.listeners.size === 0 || this.cancel) {
            return;
        }
        this.cancel = this.schedule(() => {
            this.cancel = null;
            void this.send();
        }, delayMs);
    }

    private async send(): Promise<void> {
        if (this.building) {
            this.again = true; // Built again once this one is done: what changed meanwhile may not be in it
            return;
        }
        this.building = true;
        try {
            const status = await this.build();
            const json = JSON.stringify(status);
            if (json !== this.last && this.listeners.size > 0) {
                this.last = json;
                for (const listener of [...this.listeners]) {
                    listener(status);
                }
                this.later(this.settleMs);
            }
        } catch {
            // Not built this time (the account asked, say): the next change builds it again
        } finally {
            this.building = false;
            if (this.again) {
                this.again = false;
                this.changed();
            }
        }
    }
}

export async function statusStreamResponse(req: Request, changes: StatusChanges): Promise<Response> {
    const encoder = new TextEncoder();
    let unsubscribe: (() => void) | null = null;
    const done = () => {
        unsubscribe?.();
        unsubscribe = null;
    };
    let first: unknown;
    try {
        first = await changes.current();
    } catch (error: unknown) {
        const message = error instanceof Error ? error.message : String(error);
        return Response.json({ error: `Can't stream the status: ${message}` }, { status: 503 });
    }
    const stream = new ReadableStream<Uint8Array>(
        {
            start(controller) {
                const send = (status: unknown): boolean => {
                    if (controller.desiredSize !== null && controller.desiredSize <= 0) {
                        done(); // Too far behind: dropped, it reconnects
                        controller.close();
                        return false;
                    }
                    controller.enqueue(encoder.encode(`${JSON.stringify(status)}\n`));
                    return true;
                };
                send(first);
                unsubscribe = changes.subscribe((status) => {
                    try {
                        send(status);
                    } catch {
                        done(); // The stream had ended
                    }
                });
                req.signal.addEventListener('abort', done, { once: true });
                if (req.signal.aborted) {
                    done();
                }
            },
            cancel() {
                done();
            },
        },
        new CountQueuingStrategy({ highWaterMark: QUEUE_LINES }),
    );
    return new Response(stream, {
        headers: { 'Content-Type': 'application/x-ndjson', 'Cache-Control': 'no-store' },
    });
}
