import { mapGuarded, type Guarded } from '../api/core';
import type { DiagnosticsHealthDetail } from '../api/diagnostics';
import { INITIAL_READ, readFreshness, settleRead, type ReadSettled } from '../utils/read-freshness';

/**
 * Health's one live reading: every part's state, the connections and what is measured wrong now.
 * A newer read cancels the one in flight, so a slow answer never lands over a newer one, and
 * stopping cancels whatever is still on its way.
 */
export class HealthReading {
    detail = $state.raw<DiagnosticsHealthDetail | null>(null);
    settled = $state<ReadSettled>(INITIAL_READ);
    refreshing = $state(false);
    readonly freshness = $derived(readFreshness(this.detail !== null, this.settled));

    private token = 0;
    private current: AbortController | null = null;
    private readonly fetch: (signal: AbortSignal) => Guarded<DiagnosticsHealthDetail>;

    constructor(fetch: (signal: AbortSignal) => Guarded<DiagnosticsHealthDetail>) {
        this.fetch = fetch;
    }

    /**
     * Reads now. False when the read failed, so a follower retries it; true when it landed or a
     * newer read took its place, since that one answers for it.
     */
    refresh(signal?: AbortSignal): Guarded<boolean> {
        this.current?.abort();
        const controller = new AbortController();
        this.current = controller;
        const cancel = (): void => controller.abort();
        signal?.addEventListener('abort', cancel, { once: true });
        const token = ++this.token;
        this.refreshing = true;
        const settle = (): boolean => {
            signal?.removeEventListener('abort', cancel);
            if (this.current === controller) {
                this.current = null;
                this.refreshing = false;
            }
            return controller.signal.aborted;
        };
        return mapGuarded(
            this.fetch(controller.signal),
            (detail) => {
                if (settle()) return token < this.token;
                this.detail = detail;
                this.settled = settleRead(this.settled, token, { ok: true, at: Date.now() });
                return true;
            },
            (error) => {
                if (settle()) return token < this.token;
                const message = error instanceof Error && error.message ? error.message : String(error);
                this.settled = settleRead(this.settled, token, { ok: false, error: message });
                return false;
            }
        );
    }

    /** The page closed: nothing still on its way may land. */
    stop(): void {
        this.current?.abort();
        this.current = null;
        this.refreshing = false;
    }
}
