import { AbortError } from '../../errors';

/**
 * A queue that limits the number of concurrent downloads.
 *
 * This is used to limit the number of concurrent downloads to avoid
 * overloading the server, or get rate limited.
 *
 * Each file download consumes memory and is limited by the number of
 * concurrent block downloads for each file.
 *
 * This queue is straitforward and does not have any priority mechanism
 * or other features, such as limiting total number of blocks being
 * downloaded. That is something we want to add in the future to be
 * more performant for many small file downloads.
 *
 * Local patch (not in upstream SDK): 16 downloads at once instead of 5, as a
 * file of one block is mostly round trips, so a folder of many small files went
 * at 5 round trips at a time (the API itself is asked 15 at a time when listing,
 * nodes/apiService.ts API_CONCURRENCY). A waiting download is handed the slot of
 * one that ends right then, in the order they asked, instead of looking again
 * every 50 ms (waitForCondition).
 */
export const MAX_CONCURRENT_DOWNLOADS = 16;

export class DownloadQueue {
    private capacity = 0;
    // Local patch (not in upstream SDK): the downloads waiting for a slot, first first
    private waiting: Array<() => void> = [];

    async waitForCapacity(signal?: AbortSignal) {
        if (signal?.aborted) {
            throw new AbortError();
        }
        if (this.capacity < MAX_CONCURRENT_DOWNLOADS && this.waiting.length === 0) {
            this.capacity++;
            return;
        }
        // The slot is handed over by releaseCapacity, already counted
        await new Promise<void>((resolve, reject) => {
            const onAbort = () => {
                this.waiting = this.waiting.filter((waiter) => waiter !== handOver);
                reject(new AbortError());
            };
            const handOver = () => {
                signal?.removeEventListener('abort', onAbort);
                resolve();
            };
            this.waiting.push(handOver);
            signal?.addEventListener('abort', onAbort, { once: true });
        });
    }

    releaseCapacity() {
        const next = this.waiting.shift();
        if (next) {
            next();
        } else {
            this.capacity--;
        }
    }
}
