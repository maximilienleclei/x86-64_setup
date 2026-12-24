// A Map and a Set that say when they change, for what the engine's status reads (src/daemon/statusStream.ts): every
// change goes through them, so none can be left out of the status stream.

export class ObservedMap<K, V> extends Map<K, V> {
    constructor(private readonly onChange: () => void) {
        super();
    }

    override set(key: K, value: V): this {
        super.set(key, value);
        this.onChange();
        return this;
    }

    override delete(key: K): boolean {
        const deleted = super.delete(key);
        if (deleted) this.onChange();
        return deleted;
    }

    override clear(): void {
        const had = this.size > 0;
        super.clear();
        if (had) this.onChange();
    }
}

export class ObservedSet<T> extends Set<T> {
    constructor(private readonly onChange: () => void) {
        super();
    }

    override add(value: T): this {
        const had = this.has(value);
        super.add(value);
        if (!had) this.onChange();
        return this;
    }

    override delete(value: T): boolean {
        const deleted = super.delete(value);
        if (deleted) this.onChange();
        return deleted;
    }

    override clear(): void {
        const had = this.size > 0;
        super.clear();
        if (had) this.onChange();
    }
}
