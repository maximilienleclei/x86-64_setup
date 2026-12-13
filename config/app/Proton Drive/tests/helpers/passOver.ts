// Waits until no sync pass runs: an event that needs one starts it and doesn't wait for it (see passForEvent), so a
// test that looks at what that pass did waits for it here
export async function passOver(engine: unknown): Promise<void> {
    const e = engine as { reconcileRunning: boolean };
    await Bun.sleep(0);
    for (let i = 0; i < 2000 && e.reconcileRunning; i++) {
        await Bun.sleep(2);
    }
}
