import os from 'node:os';

// "Something changed in Proton Drive, look now": a UDP datagram between the user's own computers (on a private network
// such as a tailnet), so one that changed something has the others fetch Proton Drive's events at once instead of at
// their next poll. It carries nothing else: what changed still comes from Proton Drive, so a ping from anywhere can at
// worst make a computer fetch its events once more. Only the peers listed are heard, and at most once a second.
//
// The env var names and the ping message keep upstream's `protondrive` spelling on purpose: peers running an older
// build must still hear each other, and existing setups keep working.
// PROTONDRIVE_PEERS: the peers' addresses, comma-separated (this computer's own is left out by itself);
// PROTONDRIVE_PEER_PORT: the UDP port, the same on every peer (default 47127). No peers: nothing is sent or heard.

export const PEER_PING_DEFAULT_PORT = 47127;
const MESSAGE = 'protondrive-look v1';
const SEND_DEBOUNCE_MS = 300; // Changes made together go in one ping
const MIN_LOOK_INTERVAL_MS = 1_000;
const LOOK_AGAIN_MS = 3_000; // Proton Drive may not list a change the very moment it is made

interface Logger {
    info(message: string): void;
    warn(message: string): void;
}

interface UdpSocket {
    send(data: string, port: number, address: string): boolean;
    close(): void;
}

export interface PeerPingOptions {
    peers: string[];
    port?: number;
    look: () => void; // Fetch Proton Drive's events now
    logger: Logger;
    localAddresses?: () => Set<string>;
    bind?: (port: number, onData: (data: Buffer, address: string) => void) => Promise<UdpSocket>;
    schedule?: (run: () => void, delayMs: number) => () => void;
    now?: () => number;
}

export function peersFromEnv(env: Record<string, string | undefined> = process.env): { peers: string[]; port: number } {
    const peers = (env.PROTONDRIVE_PEERS ?? '')
        .split(',')
        .map((peer) => peer.trim())
        .filter(Boolean);
    const port = Number(env.PROTONDRIVE_PEER_PORT ?? PEER_PING_DEFAULT_PORT);
    return { peers, port: Number.isInteger(port) && port > 0 && port < 65536 ? port : PEER_PING_DEFAULT_PORT };
}

function ownAddresses(): Set<string> {
    const found = new Set<string>();
    for (const addresses of Object.values(os.networkInterfaces())) {
        for (const address of addresses ?? []) {
            found.add(address.address);
        }
    }
    return found;
}

async function bindUdp(port: number, onData: (data: Buffer, address: string) => void): Promise<UdpSocket> {
    return Bun.udpSocket({
        hostname: '0.0.0.0',
        port,
        socket: {
            data(_socket, data, _port, address) {
                onData(Buffer.from(data), address);
            },
            // A peer that is off answers a ping with "port unreachable", which comes back as an error on this socket:
            // without a handler it would end the daemon. It is no matter: that peer looks at its next poll
            error() {},
        },
    });
}

const defaultSchedule = (run: () => void, delayMs: number) => {
    const timer = setTimeout(run, delayMs);
    return () => clearTimeout(timer);
};

export class PeerPing {
    private socket: UdpSocket | null = null;
    private readonly peers: string[];
    private readonly port: number;
    private readonly schedule: NonNullable<PeerPingOptions['schedule']>;
    private readonly now: () => number;
    private cancelSend: (() => void) | null = null;
    private cancelLookAgain: (() => void) | null = null;
    private lastLook = 0;

    constructor(private readonly options: PeerPingOptions) {
        const own = (options.localAddresses ?? ownAddresses)();
        this.peers = [...new Set(options.peers)].filter((peer) => !own.has(peer));
        this.port = options.port ?? PEER_PING_DEFAULT_PORT;
        this.schedule = options.schedule ?? defaultSchedule;
        this.now = options.now ?? Date.now;
    }

    get enabled(): boolean {
        return this.peers.length > 0;
    }

    async start(): Promise<void> {
        if (!this.enabled || this.socket) {
            return;
        }
        try {
            this.socket = await (this.options.bind ?? bindUdp)(this.port, (data, address) => this.heard(data, address));
            this.options.logger.info(`Telling ${this.peers.join(', ')} of changes, and listening to them, on UDP ${this.port}`);
        } catch (error: unknown) {
            this.options.logger.warn(`Not telling other computers of changes: UDP ${this.port} can't be used: ${error}`);
        }
    }

    stop(): void {
        this.cancelSend?.();
        this.cancelLookAgain?.();
        this.cancelSend = this.cancelLookAgain = null;
        this.socket?.close();
        this.socket = null;
    }

    // This computer changed something in Proton Drive: the peers are told, once for changes made together
    changed(): void {
        if (!this.socket || this.cancelSend) {
            return;
        }
        this.cancelSend = this.schedule(() => {
            this.cancelSend = null;
            for (const peer of this.peers) {
                try {
                    this.socket?.send(MESSAGE, this.port, peer);
                } catch {
                    // A peer that is off, or unreachable: it fetches at its next poll, as without pings
                }
            }
        }, SEND_DEBOUNCE_MS);
    }

    private heard(data: Buffer, from: string): void {
        const address = from.replace(/^::ffff:/, '');
        if (data.toString('utf8') !== MESSAGE || !this.peers.includes(address)) {
            return;
        }
        if (this.now() - this.lastLook < MIN_LOOK_INTERVAL_MS) {
            return; // Just looked; the look again below still comes
        }
        this.lastLook = this.now();
        this.options.look();
        this.cancelLookAgain?.();
        this.cancelLookAgain = this.schedule(() => {
            this.cancelLookAgain = null;
            this.options.look();
        }, LOOK_AGAIN_MS);
    }
}
