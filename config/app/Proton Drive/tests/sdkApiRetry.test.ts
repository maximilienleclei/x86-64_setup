import { afterEach, beforeEach, describe, expect, jest, test } from 'bun:test';

import { DriveAPIService } from '@protontech/drive-sdk/internal/apiService/apiService';

// Fixes backported from the SDK's upstream main (vendor/sdk/UPSTREAM): what the SDK's API service retries

const BASE_URL = 'https://drive.example.com';

const noLogs = { debug() {}, info() {}, warn() {}, error() {} };

function telemetry() {
    const metrics: unknown[] = [];
    return { metrics, telemetry: { getLogger: () => noLogs, recordMetric: (m: unknown) => metrics.push(m) } };
}

const sdkEvents = {
    transfersPaused() {},
    transfersResumed() {},
    requestsThrottled() {},
    requestsUnthrottled() {},
};

function okResponse() {
    return new Response(JSON.stringify({ Code: 1000 }), { status: 200 });
}

function connectionReset() {
    return Object.assign(new Error('The connection was reset'), { code: 'ECONNRESET' });
}

/** Headers arrived with 200, then the connection was reset while the body was still coming. */
function responseWithBrokenBody(error: Error) {
    const body = new ReadableStream<Uint8Array>({
        start(controller) {
            controller.enqueue(new TextEncoder().encode('{"Co'));
            controller.error(error);
        },
    });
    return new Response(body, { status: 200 });
}

function apiWith(fetchJson: () => Promise<Response>) {
    const calls = { count: 0 };
    const httpClient = {
        fetchJson: () => {
            calls.count++;
            return fetchJson();
        },
        fetchBlob: async () => new Response(new Uint8Array([1, 2, 3])),
    };
    const { telemetry: t, metrics } = telemetry();
    const api = new DriveAPIService(t as never, sdkEvents as never, httpClient as never, BASE_URL, 'en');
    return { api, calls, metrics };
}

/** Runs the retries' waits until the request settles. */
async function settle<T>(promise: Promise<T>): Promise<T> {
    let settled = false;
    const watched = promise.finally(() => (settled = true));
    watched.catch(() => {});
    while (!settled) {
        jest.advanceTimersByTime(1000);
        await new Promise((resolve) => setImmediate(resolve)); // Lets the request go on to its next wait
    }
    return watched;
}

describe("the SDK's API service, when the connection drops while the answer is read", () => {
    beforeEach(() => jest.useFakeTimers());
    afterEach(() => jest.useRealTimers());

    test('asks again, and returns the second answer', async () => {
        let first = true;
        const { api, calls, metrics } = apiWith(async () => {
            if (first) {
                first = false;
                return responseWithBrokenBody(connectionReset());
            }
            return okResponse();
        });
        expect(await settle(api.get('test'))).toEqual({ Code: 1000 });
        expect(calls.count).toBe(2);
        expect(metrics).toEqual([]); // A network error is no incident worth a metric
    });

    test('gives up after the network error limit, with the reset itself', async () => {
        const reset = connectionReset();
        const { api, calls } = apiWith(async () => responseWithBrokenBody(reset));
        const failure = await settle(api.get('test')).catch((error: unknown) => error);
        expect(failure).toBe(reset);
        expect(calls.count).toBe(3);
    });

    test('a 5xx answer whose body the HTTP client already read is an HTTP error, retried once', async () => {
        const { api, calls } = apiWith(async () => {
            const response = new Response('<html>Bad gateway</html>', { status: 502, statusText: 'Bad gateway' });
            await response.text();
            return response;
        });
        const failure = await settle(api.get('test')).catch((error: unknown) => error);
        expect(failure).toMatchObject({ name: 'APIHTTPError', statusCode: 502 });
        expect(calls.count).toBe(2);
    });

    test('a malformed body that arrived whole is not asked again', async () => {
        const { api, calls } = apiWith(async () => new Response('{"Co', { status: 200 }));
        const failure = await settle(api.get('test')).catch((error: unknown) => error);
        expect(failure).toMatchObject({ name: 'APIHTTPError', statusCode: 200 });
        expect(calls.count).toBe(1);
    });
});
