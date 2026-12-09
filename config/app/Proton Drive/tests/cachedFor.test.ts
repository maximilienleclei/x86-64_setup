import { describe, expect, test } from 'bun:test';

import { cachedFor } from '../src/sync/cachedFor';

describe('cachedFor', () => {
    test('works the value out once within its window, and again after it', () => {
        let t = 1000;
        let loads = 0;
        const get = cachedFor(5000, () => ++loads, () => t);
        expect(get()).toBe(1);
        t += 4999;
        expect(get()).toBe(1);
        t += 1;
        expect(get()).toBe(2);
        expect(loads).toBe(2);
    });

    test('a clock set back works it out again rather than keeping it longer', () => {
        let t = 10_000;
        let loads = 0;
        const get = cachedFor(5000, () => ++loads, () => t);
        get();
        t -= 60_000;
        expect(get()).toBe(2);
    });

    test('an async load is shared while it runs, and one that failed is tried again', async () => {
        let loads = 0;
        let fail = true;
        const get = cachedFor(30_000, async () => {
            loads++;
            if (fail) throw new Error('no');
            return loads;
        });
        const [a, b] = [get(), get()];
        expect(a).toBe(b);
        await expect(a).rejects.toThrow('no');
        fail = false;
        expect(await get()).toBe(2);
        expect(await get()).toBe(2);
        expect(loads).toBe(2);
    });
});
