/** Work a page does for itself, not for its reader. */
export interface BackgroundRefresh {
    /** Asks for one run; asking again before it starts adds nothing. */
    schedule(): void;
    cancel(): void;
}

/**
 * Runs work that nobody on the page asked for: requests for it are gathered over `delayMs`, and it
 * never starts while the reader's own read is running, so it can neither overtake nor restart it.
 */
export function createBackgroundRefresh(options: { delayMs: number; busy: () => boolean; run: () => void | Promise<void> }): BackgroundRefresh {
    let timer: ReturnType<typeof setTimeout> | null = null;
    function schedule(): void {
        if (timer !== null) return;
        timer = setTimeout(() => {
            timer = null;
            if (options.busy()) schedule();
            else void options.run();
        }, options.delayMs);
    }
    return {
        schedule,
        cancel(): void {
            if (timer !== null) clearTimeout(timer);
            timer = null;
        }
    };
}
