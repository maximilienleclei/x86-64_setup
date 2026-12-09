// A value that is costly to work out and may be a little stale, as a status shows it: worked out at most once every
// maxAgeMs, the answer kept in between. An async load is shared by the callers while it runs; one that fails is not
// kept, so the next call tries again.
export function cachedFor<T>(maxAgeMs: number, load: () => T, now: () => number = Date.now): () => T {
    let kept: { value: T; at: number } | null = null;
    return () => {
        const t = now();
        if (kept !== null && t - kept.at < maxAgeMs && t >= kept.at) {
            return kept.value;
        }
        const value = load();
        kept = { value, at: t };
        if (value instanceof Promise) {
            value.catch(() => {
                if (kept?.value === value) kept = null;
            });
        }
        return value;
    };
}
