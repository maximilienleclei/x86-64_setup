import { describe, expect, test } from 'bun:test';

import { AbortError } from '@protontech/drive-sdk/errors';
import { NodeType } from '@protontech/drive-sdk/interface';
import { DownloadAPIService } from '@protontech/drive-sdk/internal/download/apiService';
import { initDownloadModule } from '@protontech/drive-sdk/internal/download/index';
import { DownloadQueue, MAX_CONCURRENT_DOWNLOADS } from '@protontech/drive-sdk/internal/download/queue';
import { makeNodeRevisionUid } from '@protontech/drive-sdk/internal/uids';

// The local patches of the SDK's download module (vendor/sdk/UPSTREAM): what a folder of many small files waits on

describe("the SDK's download queue", () => {
    test('lets 16 downloads go at once', async () => {
        expect(MAX_CONCURRENT_DOWNLOADS).toBe(16);
        const queue = new DownloadQueue();
        for (let i = 0; i < MAX_CONCURRENT_DOWNLOADS; i++) {
            await queue.waitForCapacity();
        }
        let next = false;
        void queue.waitForCapacity().then(() => (next = true));
        await Bun.sleep(5);
        expect(next).toBe(false);
    });

    test('a waiting download goes as soon as one ends, not at the next look', async () => {
        const queue = new DownloadQueue();
        for (let i = 0; i < MAX_CONCURRENT_DOWNLOADS; i++) {
            await queue.waitForCapacity();
        }
        let next = false;
        const waiting = queue.waitForCapacity().then(() => (next = true));
        queue.releaseCapacity();
        await waiting;
        await Promise.resolve();
        expect(next).toBe(true); // Within the same turn: no 50 ms timer in between
    });

    test('waiting downloads go in the order they asked, one per slot freed', async () => {
        const queue = new DownloadQueue();
        for (let i = 0; i < MAX_CONCURRENT_DOWNLOADS; i++) {
            await queue.waitForCapacity();
        }
        const went: number[] = [];
        const waits = [1, 2, 3].map((n) => queue.waitForCapacity().then(() => went.push(n)));
        queue.releaseCapacity();
        queue.releaseCapacity();
        await Promise.all(waits.slice(0, 2));
        await Bun.sleep(1);
        expect(went).toEqual([1, 2]);
        queue.releaseCapacity();
        await waits[2];
        expect(went).toEqual([1, 2, 3]);
    });

    test('an aborted wait gives up its place, and takes no slot', async () => {
        const queue = new DownloadQueue();
        for (let i = 0; i < MAX_CONCURRENT_DOWNLOADS; i++) {
            await queue.waitForCapacity();
        }
        const controller = new AbortController();
        const aborted = queue.waitForCapacity(controller.signal);
        let after = false;
        const waiting = queue.waitForCapacity().then(() => (after = true));
        controller.abort();
        expect(aborted).rejects.toBeInstanceOf(AbortError);
        queue.releaseCapacity();
        await waiting;
        expect(after).toBe(true);
        // The queue is full again (the one freed went to the second wait): a new one waits
        let more = false;
        void queue.waitForCapacity().then(() => (more = true));
        await Bun.sleep(5);
        expect(more).toBe(false);
    });

    test('an already aborted signal is refused straight away', async () => {
        const queue = new DownloadQueue();
        const controller = new AbortController();
        controller.abort();
        expect(queue.waitForCapacity(controller.signal)).rejects.toBeInstanceOf(AbortError);
    });
});

const REVISION = makeNodeRevisionUid('vol', 'file', 'rev');

// A page of a revision as the API gives it, with the blocks from `from` on, `count` of them
function revisionPage(from: number, count: number): any {
    return {
        ID: 'rev',
        State: 1,
        CreateTime: 1_700_000_000,
        Size: count,
        SignatureEmail: 'me@example.com',
        XAttr: null,
        ManifestSignature: 'manifest',
        Thumbnails: [],
        Blocks: Array.from({ length: count }, (_, i) => ({
            Index: from + i,
            BareURL: `https://storage/${from + i}`,
            Token: `token${from + i}`,
            Hash: btoa(`hash${from + i}`),
        })),
    };
}

// The API, answering every revision request from `blocks` blocks in pages, and counting what it is asked
function fakeApi(blocks: number) {
    const asked: string[] = [];
    const storage: string[] = [];
    const api: any = {
        get: async (url: string) => {
            asked.push(url);
            const from = Number(new URL(url, 'https://api/').searchParams.get('FromBlockIndex') ?? 1);
            const size = Number(new URL(url, 'https://api/').searchParams.get('PageSize') ?? 0);
            return { Revision: revisionPage(from, Math.max(0, Math.min(size, blocks - from + 1))) };
        },
        getBlockStream: async (baseUrl: string) => {
            storage.push(baseUrl);
            return new Response(new Uint8Array([Number(baseUrl.split('/').pop())])).body; // A block holds its index
        },
    };
    return { api, asked, storage };
}

async function listBlocks(service: DownloadAPIService, firstPage?: any): Promise<number[]> {
    const indexes: number[] = [];
    for await (const item of service.iterateRevisionBlocks(REVISION, undefined, 1, firstPage)) {
        if (item.type === 'block') {
            indexes.push(item.index);
        }
    }
    return indexes;
}

describe("the SDK's list of a revision's blocks", () => {
    test('a file of one block: one request, not one more for an empty page', async () => {
        const { api, asked } = fakeApi(1);
        expect(await listBlocks(new DownloadAPIService(api))).toEqual([1]);
        expect(asked.length).toBe(1);
    });

    test('an empty file: one request', async () => {
        const { api, asked } = fakeApi(0);
        expect(await listBlocks(new DownloadAPIService(api))).toEqual([]);
        expect(asked.length).toBe(1);
    });

    test('a full page asks for the next one, and a short page is the last', async () => {
        const { api, asked } = fakeApi(45);
        expect(await listBlocks(new DownloadAPIService(api))).toEqual(Array.from({ length: 45 }, (_, i) => i + 1));
        expect(asked.map((url) => new URL(url, 'https://api/').searchParams.get('FromBlockIndex'))).toEqual(['1', '21', '41']);
    });

    test('exactly a page of blocks: one more request finds the end', async () => {
        const { api, asked } = fakeApi(20);
        expect((await listBlocks(new DownloadAPIService(api))).length).toBe(20);
        expect(asked.length).toBe(2);
    });

    test('a first page already asked for is not asked again', async () => {
        const { api, asked } = fakeApi(25);
        const service = new DownloadAPIService(api);
        const first = await service.getRevisionPage(REVISION);
        expect(asked.length).toBe(1);
        expect((await listBlocks(service, first)).length).toBe(25);
        expect(asked.map((url) => new URL(url, 'https://api/').searchParams.get('FromBlockIndex'))).toEqual(['1', '21']);
    });
});

describe("the SDK's download of a revision", () => {
    const logger: any = { debug() {}, info() {}, warn() {}, error() {} };
    const telemetry: any = { getLogger: () => logger, recordMetric() {} };

    function downloadModule(blocks: number) {
        const { api, asked, storage } = fakeApi(blocks);
        const decrypted: any[] = [];
        const nodes: any = {
            getNode: async () => ({ uid: 'vol~file', type: NodeType.File }),
            getNodeKeys: async () => ({ key: 'node key', contentKeyPacketSessionKey: 'session key' }),
        };
        const revisions: any = {
            getRevision: async () => {
                throw new Error('asked for the revision on its own');
            },
            decryptRevision: async (uid: string, encrypted: any) => {
                decrypted.push(encrypted);
                return { uid, state: encrypted.state, creationTime: encrypted.creationTime, claimedSize: blocks };
            },
        };
        const module = initDownloadModule(telemetry, api, {} as any, {} as any, {} as any, nodes, revisions);
        return { module, api, asked, storage, decrypted };
    }

    // The cryptography is beside the point here: every block "decrypts" to itself
    function withoutCrypto(downloader: any) {
        downloader.cryptoService = {
            getRevisionKeys: async () => ({}),
            verifyBlockIntegrity: async () => {},
            decryptBlock: async (block: Uint8Array) => block,
            verifyManifest: async () => {},
        };
        return downloader;
    }

    test('a file of one block: one request to the API, then the block itself', async () => {
        const { module, asked, storage, decrypted } = downloadModule(1);
        const downloader = withoutCrypto(await module.getFileRevisionDownloader(REVISION));
        expect(asked.length).toBe(1);
        expect(asked[0]).toContain('PageSize=20&FromBlockIndex=1');
        expect(decrypted.map((r) => r.uid)).toEqual([REVISION]);
        expect(decrypted[0].signatureEmail).toBe('me@example.com');
        const chunks: Uint8Array[] = [];
        await downloader.downloadToStream(new WritableStream({ write: (chunk) => void chunks.push(chunk) })).completion();
        expect(asked.length).toBe(1);
        expect(storage).toEqual(['https://storage/1']);
        expect(chunks.map((c) => [...c])).toEqual([[1]]);
    });

    test('a file of 30 blocks: two requests to the API, every block once, in order', async () => {
        const { module, asked, storage } = downloadModule(30);
        const downloader = withoutCrypto(await module.getFileRevisionDownloader(REVISION));
        const chunks: Uint8Array[] = [];
        await downloader.downloadToStream(new WritableStream({ write: (chunk) => void chunks.push(chunk) })).completion();
        expect(asked.length).toBe(2);
        expect(storage.length).toBe(30);
        expect(new Set(storage).size).toBe(30);
        expect(chunks.map((c) => c[0])).toEqual(Array.from({ length: 30 }, (_, i) => i + 1));
    });

    test('a revision that could not be asked for frees its place in the queue', async () => {
        const { module, api } = downloadModule(1);
        const working = api.get;
        api.get = async () => {
            throw new Error('offline');
        };
        for (let i = 0; i <= MAX_CONCURRENT_DOWNLOADS; i++) {
            await expect(module.getFileRevisionDownloader(REVISION)).rejects.toThrow('offline');
        }
        api.get = working;
        const downloader = await Promise.race([module.getFileRevisionDownloader(REVISION), Bun.sleep(200).then(() => null)]);
        expect(downloader).not.toBeNull();
    });
});
