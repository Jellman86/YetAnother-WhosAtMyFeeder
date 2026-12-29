import type { AudioActivityHeatmapResponse, AudioHistoryResponse, AudioSummaryResponse } from '../api';

/** The weekday-by-hour grid's own answer: read, or failed on its own while the list was read. */
type AudioHeatmapRead = { heatmap: AudioActivityHeatmapResponse } | { error: unknown };

/**
 * Keep history and its aggregate projections (the summary and the weekday-by-hour grid) in the same
 * latest-request epoch, so every figure on the page counts the same calls and an older answer never
 * lands over a newer one.
 *
 * A refresh of the request already on screen keeps that reading in view while it is read, and a
 * failed one keeps it and reports it stale; a failed read of anything else (another window, filter
 * or page) withdraws what was shown, because it would otherwise stand in for the answer that was
 * asked for. The grid is a view of the list,
 * not part of it: a grid that cannot be read is reported as its own failure beside a list and
 * summary that were read, never a reason to withdraw them.
 */
export function createAudioHistoryLoader<Request = undefined>(options: {
    /**
     * Settles what one load asks for, once, before any read starts: a window that ends "now" would
     * otherwise end at a different instant for each of the reads it is made of.
     */
    resolveRequest?: () => Request;
    /** Identifies what is being asked for, so a failed refresh can tell it apart from a new question. */
    requestKey?: (request: Request) => string;
    fetchHistory: (request: Request, signal?: AbortSignal) => Promise<AudioHistoryResponse>;
    fetchSummary: (request: Request, signal?: AbortSignal) => Promise<AudioSummaryResponse>;
    fetchHeatmap: (request: Request, signal?: AbortSignal) => Promise<AudioActivityHeatmapResponse>;
    /**
     * A load starts. `refreshing` is true when it asks again exactly what the reading on screen
     * answered (a hidden call, a change of language, Refresh): that reading may stay in view while it
     * is read. Anything else is a new question, which the rows on screen do not answer.
     */
    begin: (state: { refreshing: boolean }) => void;
    apply: (history: AudioHistoryResponse, summary: AudioSummaryResponse, heatmap: AudioHeatmapRead, request: Request) => void;
    /**
     * Calls hidden elsewhere can leave the page asked for past the end of the list: no rows, though
     * calls remain. Returns true once the page has moved its request to a page that has them; that
     * request is then read instead, and the empty page is never shown.
     */
    movedPastEnd?: (history: AudioHistoryResponse, request: Request) => boolean;
    clear: () => void;
    fail: (error: unknown, state: { stale: boolean }) => void;
    finish: () => void;
}) {
    let generation = 0;
    let shownKey: string | null = null;
    let activeController: AbortController | null = null;
    function abortInFlight(): void {
        activeController?.abort();
        activeController = null;
    }
    function clearReading(): void {
        shownKey = null;
        options.clear();
    }
    const loader = {
        async load(invalidated = false): Promise<void> {
            abortInFlight();
            const controller = new AbortController();
            activeController = controller;
            const requestGeneration = ++generation;
            // Without a resolver there is nothing to settle, and every callback ignores its argument.
            const request = (options.resolveRequest ? options.resolveRequest() : undefined) as Request;
            const key = options.requestKey?.(request) ?? '';
            if (invalidated) clearReading();
            options.begin({ refreshing: shownKey !== null && shownKey === key });
            // Settled on its own, so its failure can neither reject the list's read nor go unhandled.
            const heatmapRead: Promise<AudioHeatmapRead> = options.fetchHeatmap(request, controller.signal).then(
                (heatmap) => ({ heatmap }),
                (error: unknown) => ({ error })
            );
            try {
                const [history, summary] = await Promise.all([
                    options.fetchHistory(request, controller.signal),
                    options.fetchSummary(request, controller.signal)
                ]);
                const heatmap = await heatmapRead;
                if (requestGeneration === generation && !controller.signal.aborted) {
                    if (options.movedPastEnd?.(history, request)) {
                        // A newer load now owns the page; this one neither applies nor finishes.
                        void loader.load();
                        return;
                    }
                    options.apply(history, summary, heatmap, request);
                    shownKey = key;
                }
            } catch (error) {
                if (requestGeneration !== generation || controller.signal.aborted) return;
                const stale = shownKey !== null && shownKey === key;
                if (!stale) clearReading();
                options.fail(error, { stale });
            } finally {
                if (requestGeneration === generation) {
                    if (activeController === controller) activeController = null;
                    options.finish();
                }
            }
        },
        invalidate() {
            generation += 1;
            abortInFlight();
            clearReading();
            options.begin({ refreshing: false });
        },
        cancel() {
            generation += 1;
            abortInFlight();
            options.finish();
        },
        dispose() {
            generation += 1;
            abortInFlight();
        }
    };
    return loader;
}
