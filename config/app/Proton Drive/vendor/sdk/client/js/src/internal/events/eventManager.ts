import { Logger } from '../../interface';
import { Event, EventManagerInterface, EventSubscription } from './interface';

const FIBONACCI_LIST = [1, 1, 2, 3, 5, 8, 13];

type Listener<T> = (event: T) => Promise<void>;

/**
 * Event manager general helper that is responsible for fetching events
 * from the server and notifying listeners about the events.
 *
 * The specific implementation of fetching the events from the API must
 * be passed as dependency and can be used for any type of events that
 * supports the same structure.
 *
 * The manager will not start fetching events until the `start` method is
 * called. Once started, the manager will fetch events in a loop with
 * a timeout between each fetch. The default timeout is 30 seconds and
 * additional jitter is used in case of failure.
 */
export class EventManager<T extends Event> {
    private logger: Logger;
    private latestEventId?: string;
    private timeoutHandle?: ReturnType<typeof setTimeout>;
    private processPromise?: Promise<void>;
    private listeners: Listener<T>[] = [];
    private retryIndex: number = 0;
    // Local patch (not in upstream SDK): set by stop() and pollNow()
    private stopped = false;
    private pollAgain = false;

    constructor(
        private specializedEventManager: EventManagerInterface<T>,
        private pollingIntervalInSeconds: number,
        latestEventId: string | null,
    ) {
        if (latestEventId !== null) {
            this.latestEventId = latestEventId;
        }
        this.logger = specializedEventManager.getLogger();
    }

    async start(): Promise<void> {
        this.logger.info(`Starting event manager with latestEventId: ${this.latestEventId}`);
        if (this.latestEventId === undefined) {
            this.latestEventId = await this.specializedEventManager.getLatestEventId();
            this.scheduleNextPoll();
            return;
        }
        this.processPromise = this.processEvents();
    }

    addListener(callback: Listener<T>): EventSubscription {
        this.listeners.push(callback);
        return {
            dispose: (): void => {
                const index = this.listeners.indexOf(callback);
                this.listeners.splice(index, 1);
            },
            getLatestEventId: () => this.latestEventId ?? null,
        };
    }

    /**
     * Local patch (not in upstream SDK): fetches events now instead of at
     * the next poll (a client told by another of the user's devices that
     * something changed). While a fetch
     * is going, one more follows it. Does nothing before start() has an event
     * id, or after stop().
     */
    pollNow(): void {
        if (this.stopped || this.latestEventId === undefined) {
            return;
        }
        if (this.processPromise && this.timeoutHandle === undefined) {
            this.pollAgain = true; // Fetching right now
            return;
        }
        if (this.timeoutHandle) {
            clearTimeout(this.timeoutHandle);
            this.timeoutHandle = undefined;
        }
        this.processPromise = this.processEvents();
    }

    setPollingInterval(pollingIntervalInSeconds: number): void {
        this.pollingIntervalInSeconds = pollingIntervalInSeconds;
    }

    async stop(): Promise<void> {
        this.stopped = true;
        if (this.processPromise) {
            this.logger.info(`Stopping event manager`);
            try {
                await this.processPromise;
            } catch (error) {
                this.logger.warn(`Failed to stop cleanly: ${error instanceof Error ? error.message : error}`);
            }
        }

        if (!this.timeoutHandle) {
            return;
        }

        clearTimeout(this.timeoutHandle);
        this.timeoutHandle = undefined;
    }

    private async notifyListeners(event: T): Promise<void> {
        for (const listener of this.listeners) {
            await listener(event);
        }
    }

    private async processEvents() {
        let listenerError;
        try {
            const events = this.specializedEventManager.getEvents(this.latestEventId!);
            for await (const event of events) {
                try {
                    await this.notifyListeners(event);
                } catch (internalListenerError) {
                    listenerError = internalListenerError;
                    break;
                }
                this.latestEventId = event.eventId;
            }
            this.retryIndex = 0;
        } catch (error: unknown) {
            // This could be improved to catch api specific errors and let the listener errors bubble up directly
            this.logger.error(
                `Failed to process events: ${error instanceof Error ? error.message : error} (retry ${this.retryIndex}, last event ID: ${this.latestEventId})`,
            );
            this.retryIndex++;
        }
        if (listenerError) {
            throw listenerError;
        }

        this.scheduleNextPoll();
    }

    private scheduleNextPoll() {
        if (this.timeoutHandle) {
            clearTimeout(this.timeoutHandle);
        }
        // Local patch (not in upstream SDK): no timer after stop(), an immediate one when pollNow() came mid-fetch,
        // and the handle cleared when the timer fires (pollNow() tells a waiting timer from a running fetch by it)
        if (this.stopped) {
            this.timeoutHandle = undefined;
            return;
        }
        const again = this.pollAgain && this.retryIndex === 0;
        this.pollAgain = false;
        this.timeoutHandle = setTimeout(
            () => {
                this.timeoutHandle = undefined;
                this.processPromise = this.processEvents();
            },
            again ? 0 : this.nextPollTimeout,
        );
    }

    /**
     * Polling timeout is using exponential backoff with Fibonacci sequence.
     * Local patch (not in upstream SDK): each wait varied by up to a fifth either way, so clients started together
     * (a whole household's computers after a power cut) don't poll in step.
     */
    private get nextPollTimeout(): number {
        const retryIndex = Math.min(this.retryIndex, FIBONACCI_LIST.length - 1);
        const jitter = 0.8 + Math.random() * 0.4;
        return Math.round(this.pollingIntervalInSeconds * 1000 * FIBONACCI_LIST[retryIndex] * jitter);
    }
}
