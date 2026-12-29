import { afterEach, beforeEach, describe, expect, jest, test } from 'bun:test';

import { DriveAPIService } from '@protontech/drive-sdk/internal/apiService/apiService';
import { APIHTTPError } from '@protontech/drive-sdk/internal/apiService/errors';
import { UploadController } from '@protontech/drive-sdk/internal/upload/controller';
import { StreamUploader } from '@protontech/drive-sdk/internal/upload/streamUploader';

import { isTransient, permanentRefusal } from '../src/sync/remoteErrors';

// Fixes backported from the SDK's upstream main (vendor/sdk/UPSTREAM): a block upload the server cuts because it takes
// too long (408, 499, 504) is not sent again as it was, the uploader sends fewer blocks at once instead

const noLogs = { debug() {}, info() {}, warn() {}, error() {} };
const sdkEvents = { transfersPaused() {}, transfersResumed() {}, requestsThrottled() {}, requestsUnthrottled() {} };

function apiWithBlobs(fetchBlob: () => Promise<Response>, fetchJson?: () => Promise<Response>) {
    const calls = { blob: 0, json: 0 };
    const httpClient = {
        fetchJson: () => {
            calls.json++;
            return fetchJson ? fetchJson() : Promise.resolve(new Response('{"Code":1000}', { status: 200 }));
        },
        fetchBlob: () => {
            calls.blob++;
            return fetchBlob();
        },
    };
    const telemetry = { getLogger: () => noLogs, recordMetric() {} };
    const api = new DriveAPIService(telemetry as never, sdkEvents as never, httpClient as never, 'https://x', 'en');
    return { api, calls };
}

/** Runs the retries' waits until the request settles. */
async function settle<T>(promise: Promise<T>): Promise<T> {
    let settled = false;
    const watched = promise.finally(() => (settled = true));
    watched.catch(() => {});
    while (!settled) {
        jest.advanceTimersByTime(1000);
        await new Promise((resolve) => setImmediate(resolve));
    }
    return watched;
}

describe("the SDK's API service, given a server timeout", () => {
    beforeEach(() => jest.useFakeTimers());
    afterEach(() => jest.useRealTimers());

    test('a block upload cut with 504 is not sent again by the API service', async () => {
        let first = true;
        const { api, calls } = apiWithBlobs(async () => {
            if (first) {
                first = false;
                return new Response('', { status: 504, statusText: 'Gateway timeout' });
            }
            return new Response('');
        });
        const failure = await settle(api.postBlockStream('https://x/block', 'token', new Blob())).catch((e) => e);
        expect(failure).toMatchObject({ name: 'APIHTTPError', statusCode: 504 });
        expect(calls.blob).toBe(1);
    });

    test.each([408, 499])('a block upload cut with %d keeps its HTTP status, even with a JSON body', async (status) => {
        const { api } = apiWithBlobs(
            async () => new Response(JSON.stringify({ Code: 42, Error: 'General error' }), { status }),
        );
        const failure = await settle(api.postBlockStream('https://x/block', 'token', new Blob())).catch((e) => e);
        expect(failure).toBeInstanceOf(APIHTTPError);
        expect(failure).toMatchObject({ statusCode: status });
    });

    test('a block download or an API request cut with 504 is still asked again', async () => {
        let blobFirst = true;
        let jsonFirst = true;
        const { api, calls } = apiWithBlobs(
            async () => {
                if (blobFirst) {
                    blobFirst = false;
                    return new Response('', { status: 504, statusText: 'Gateway timeout' });
                }
                return new Response(new Uint8Array([1, 2, 3]));
            },
            async () => {
                if (jsonFirst) {
                    jsonFirst = false;
                    return new Response('', { status: 504, statusText: 'Gateway timeout' });
                }
                return new Response('{"Code":1000}', { status: 200 });
            },
        );
        const stream = await settle(api.getBlockStream('https://x/block', 'token'));
        expect(await Array.fromAsync(stream)).toEqual([new Uint8Array([1, 2, 3])]);
        expect(await settle(api.get('test'))).toEqual({ Code: 1000 });
        expect(calls).toEqual({ blob: 2, json: 2 });
    });
});

const MB = 1024 * 1024;

/** A StreamUploader of a file of `size` bytes, no thumbnail, whose block uploads go through `uploadBlock`. */
function uploaderOf(size: number, uploadBlock: (bareUrl: string) => Promise<void>) {
    const uploads: string[] = [];
    let tokenRequests = 0;
    const telemetry = {
        getLoggerForRevision: () => noLogs,
        logBlockVerificationError() {},
        uploadFailed() {},
        uploadFinished() {},
    };
    const apiService = {
        requestBlockUpload: async (_: string, __: string, blocks: { contentBlocks: { index: number }[] }) => {
            tokenRequests++;
            return {
                blockTokens: blocks.contentBlocks.map(({ index }) => ({
                    index,
                    bareUrl: `bareUrl/block:${index}`,
                    token: `token/block:${index}`,
                })),
                thumbnailTokens: [],
            };
        },
        uploadBlock: async (bareUrl: string, _: string, data: Uint8Array, onProgress: (n: number) => void) => {
            uploads.push(bareUrl);
            await uploadBlock(bareUrl);
            onProgress(data.length);
        },
    };
    const cryptoService = {
        encryptBlock: async (verify: (b: Uint8Array) => Promise<void>, _: unknown, block: Uint8Array, index: number) => {
            await verify(block);
            return {
                index,
                encryptedData: block,
                armoredSignature: 'signature',
                verificationToken: 'verificationToken',
                originalSize: block.length,
                encryptedSize: block.length + 10000,
                hashPromise: Promise.resolve('blockHash'),
            };
        },
    };
    const uploadManager = { commitDraft: async () => {} };
    const blockVerifier = { verifyBlock: async () => {} };
    const revisionDraft = {
        nodeRevisionUid: 'vol~node~rev',
        nodeUid: 'vol~node',
        nodeKeys: { signingKeys: { addressId: 'addressId' } },
    };
    const uploader = new StreamUploader(
        telemetry as never,
        apiService as never,
        cryptoService as never,
        uploadManager as never,
        blockVerifier as never,
        revisionDraft as never,
        { expectedSize: size } as never,
        async () => {},
        new UploadController(),
        new AbortController(),
    );
    const stream = new ReadableStream<Uint8Array>({
        start(controller) {
            for (let sent = 0; sent < size; sent += MB) {
                controller.enqueue(new Uint8Array(Math.min(MB, size - sent)));
            }
            controller.close();
        },
    });
    return {
        uploader,
        uploads,
        tokenRequests: () => tokenRequests,
        capacity: () => (uploader as unknown as { maxUploadingBlocks: number }).maxUploadingBlocks,
        setCapacity: (n: number) => ((uploader as unknown as { maxUploadingBlocks: number }).maxUploadingBlocks = n),
        start: () => uploader.start(stream, [], () => {}),
    };
}

describe("the SDK's stream uploader, given a server timeout", () => {
    test.each([408, 499, 504])('a block cut with %d is sent again, one block at a time from then on', async (status) => {
        let failed = false;
        const upload = uploaderOf(10 * MB, async (bareUrl) => {
            if (bareUrl === 'bareUrl/block:1' && !failed) {
                failed = true;
                throw new APIHTTPError(`status code ${status}`, status);
            }
        });
        expect(upload.capacity()).toBe(5);
        await upload.start();
        expect(upload.uploads).toHaveLength(4); // 3 blocks, one of them twice
        expect(upload.capacity()).toBe(1);
    });

    test('a server that keeps cutting the block fails the upload after 3 retries', async () => {
        const upload = uploaderOf(10 * MB, async (bareUrl) => {
            if (bareUrl === 'bareUrl/block:1') {
                throw new APIHTTPError('status code 504', 504);
            }
        });
        await expect(upload.start()).rejects.toThrow('status code 504');
        expect(upload.uploads.filter((url) => url === 'bareUrl/block:1')).toHaveLength(4);
    });

    test('never sends more blocks at once than its capacity, and asks for their tokens in batches', async () => {
        let ongoing = 0;
        let most = 0;
        const upload = uploaderOf(46 * MB, async () => {
            ongoing++;
            most = Math.max(most, ongoing);
            await Bun.sleep(20); // A slow upload: every block is encrypted and waiting meanwhile
            ongoing--;
        });
        upload.setCapacity(2);
        await upload.start();
        expect(upload.uploads).toHaveLength(12);
        expect(most).toBe(2);
        expect(upload.tokenRequests()).toBeLessThanOrEqual(3);
    });
});

describe('how a server timeout reaches the sync', () => {
    test.each([408, 499, 504])('a %d is transient, never a permanent refusal', (status) => {
        const error = new APIHTTPError(`status code ${status}`, status);
        expect(isTransient(error)).toBe(true);
        expect(permanentRefusal(error)).toBe(false);
    });
});
