/** Run once, after a burst of calls has been quiet for `delayMs`. */
export function createTrailingDebounce(run: () => void, delayMs: number): {
    schedule: () => void;
    cancel: () => void;
} {
    let timer: ReturnType<typeof setTimeout> | null = null;
    return {
        schedule() {
            if (timer !== null) clearTimeout(timer);
            timer = setTimeout(() => {
                timer = null;
                run();
            }, delayMs);
        },
        cancel() {
            if (timer !== null) clearTimeout(timer);
            timer = null;
        }
    };
}

/** Quiet time after the last review edit or live capture update before the desk reads again. */
export const DETECTION_REFRESH_DEBOUNCE_MS = 400;
