/**
 * Coordinates asynchronous search-result reveals in the family tree so an older, slower request
 * can never overwrite a newer selection or take focus back after the user cleared or left it.
 */

export interface SearchRevealSteps<T> {
    /** Fetch the lineage for the chosen search hit, abortable when superseded or cancelled. */
    load: (signal: AbortSignal) => Promise<T>;
    /** Apply the highlight and load its ancestor branches; return false to skip focusing. */
    apply: (value: T) => Promise<boolean> | boolean;
    /** Centre and focus the revealed node once ancestor branches are rendered. */
    focus: (value: T) => Promise<void> | void;
    /** Handle a failure for a request that is still current. */
    onError: (error: unknown) => void;
}

export interface SearchRevealController {
    reveal<T>(steps: SearchRevealSteps<T>): Promise<void>;
    cancel(): void;
}

export function createSearchRevealController(): SearchRevealController {
    let sequence = 0;
    let activeController: AbortController | null = null;

    function cancel(): void {
        sequence += 1;
        activeController?.abort();
        activeController = null;
    }

    async function reveal<T>(steps: SearchRevealSteps<T>): Promise<void> {
        cancel();
        const token = sequence;
        const controller = new AbortController();
        activeController = controller;
        const isCurrent = (): boolean => token === sequence && !controller.signal.aborted;

        try {
            const value = await steps.load(controller.signal);
            if (!isCurrent()) return;
            const shouldFocus = await steps.apply(value);
            if (!shouldFocus || !isCurrent()) return;
            await steps.focus(value);
        } catch (error) {
            if (!isCurrent()) return;
            steps.onError(error);
        } finally {
            if (activeController === controller) {
                activeController = null;
            }
        }
    }

    return { reveal, cancel };
}
