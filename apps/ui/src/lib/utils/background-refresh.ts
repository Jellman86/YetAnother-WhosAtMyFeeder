/** Work a page does for itself, not for its reader. */
export interface BackgroundRefresh {
    /** Asks for one run. Asking again before it starts adds nothing; asking while it runs adds one more after it. */
    schedule(): void;
    /** Stops the run under way and forgets what was asked for. */
    cancel(): void;
    /** Stops the run under way and asks for it again, so that its reader's own read comes first. */
    giveWay(): void;
    readonly running: boolean;
}

/**
 * Runs work that nobody on the page asked for: requests for it are gathered over `delayMs`, and it
 * never starts while the reader's own read is running, so it can neither overtake nor restart it.
 *
 * A run that has begun is finished before the next: during a burst, starting again at every request
 * would mean that a read slower than the burst never lands (#1390). Only the reader stops one.
 */
export function createBackgroundRefresh(options: {
    delayMs: number;
    busy: () => boolean;
    run: (signal: AbortSignal) => void | Promise<void>;
}): BackgroundRefresh {
    let timer: ReturnType<typeof setTimeout> | null = null;
    let current: AbortController | null = null;
    let again = false;

    function schedule(): void {
        if (current) again = true;
        else timer ??= setTimeout(() => void start(), options.delayMs);
    }

    async function start(): Promise<void> {
        timer = null;
        if (options.busy()) return schedule();
        const run = new AbortController();
        current = run;
        try {
            await options.run(run.signal);
        } finally {
            if (current === run) {
                current = null;
                if (again) {
                    again = false;
                    schedule();
                }
            }
        }
    }

    function cancel(): void {
        if (timer !== null) clearTimeout(timer);
        timer = null;
        again = false;
        current?.abort();
        current = null;
    }

    return {
        schedule,
        cancel,
        giveWay(): void {
            const due = timer !== null || current !== null;
            cancel();
            if (due) schedule();
        },
        get running(): boolean {
            return current !== null;
        }
    };
}

/** Follows reads that outlast the call that began them, so background work can wait for them too. */
export interface ReadsUnderWay {
    track<T>(read: Promise<T>): Promise<T>;
    readonly any: boolean;
}

export function createReadsUnderWay(): ReadsUnderWay {
    let count = 0;
    return {
        async track<T>(read: Promise<T>): Promise<T> {
            count += 1;
            try {
                return await read;
            } finally {
                count -= 1;
            }
        },
        get any(): boolean {
            return count > 0;
        }
    };
}
