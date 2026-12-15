const MODAL_STATE_KEY = '__yawamfModal';

interface ModalHistoryMarker {
    readonly session: string;
    readonly depth: number;
}

interface ModalEntry {
    readonly onBack: () => void | boolean;
}

interface PendingNavigation {
    readonly url: string;
    readonly replace: boolean;
}

export interface ModalHistoryHost {
    readonly history: {
        readonly state: unknown;
        scrollRestoration?: ScrollRestoration;
        pushState(data: unknown, unused: string, url?: string | URL | null): void;
        replaceState(data: unknown, unused: string, url?: string | URL | null): void;
        go(delta?: number): void;
    };
    readonly location: {
        readonly pathname: string;
        readonly search: string;
        readonly hash: string;
    };
    addEventListener(type: 'popstate', listener: (event: PopStateEvent) => void): void;
    addEventListener(type: 'beforeunload' | 'pagehide', listener: () => void): void;
    removeEventListener(type: 'popstate', listener: (event: PopStateEvent) => void): void;
    removeEventListener(type: 'beforeunload' | 'pagehide', listener: () => void): void;
    setTimeout(handler: () => void, timeout?: number): ReturnType<typeof setTimeout>;
    clearTimeout(id: ReturnType<typeof setTimeout>): void;
}

interface ModalHistoryController {
    register(onBack: () => void | boolean): () => void;
    handlePopState(event: PopStateEvent): boolean;
    applyNavigation(url: string, opts?: { replace?: boolean }): void;
    noteUrlReplaced(url: string): void;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function readDepthMarker(state: unknown, session: string): number {
    if (!isPlainObject(state)) return 0;
    const raw = state[MODAL_STATE_KEY];
    if (!isPlainObject(raw)) return 0;
    if (raw.session !== session) return 0;
    const depth = raw.depth;
    return typeof depth === 'number' && Number.isInteger(depth) && depth > 0 ? depth : 0;
}

function withDepthMarker(state: unknown, session: string, depth: number): Record<string, unknown> {
    const marker: ModalHistoryMarker = { session, depth };
    if (isPlainObject(state)) {
        return { ...state, [MODAL_STATE_KEY]: marker };
    }
    return { [MODAL_STATE_KEY]: marker };
}

function generateSessionId(): string {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID();
    }
    return `mh-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * Coordinates open modal/dialog layers with browser history so Back (including Android PWA
 * edge-swipe navigation) closes the topmost overlay instead of leaving the page or exiting
 * the installed app.
 *
 * The controller maintains one invariant at rest: the number of tagged modal entries pushed
 * onto `window.history` above the underlying route (`historyDepth`) equals `stack.length`.
 * Programmatic closes defer `history.go(-delta)` to a macrotask so same-tick modal swaps
 * (such as opening VideoPlayer from DetectionModal) and in-modal route navigations reuse
 * the active history slot cleanly without triggering async `history.back()` races.
 */
export function createModalHistoryController(
    host: ModalHistoryHost,
    session: string = generateSessionId()
): ModalHistoryController {
    const stack: ModalEntry[] = [];
    const consumedEvents = new WeakMap<PopStateEvent, boolean>();

    let historyDepth = 0;
    let inFlightUnwinds = 0;
    let baseUrl: string | null = null;
    let updatedUrl: string | null = null;
    let savedScrollRestoration: ScrollRestoration | null = null;
    let reconcileTimer: ReturnType<typeof setTimeout> | null = null;
    let pendingNavigation: PendingNavigation | null = null;
    let listenerAttached = false;
    let unloading = false;

    const currentUrl = (): string =>
        `${host.location.pathname}${host.location.search}${host.location.hash}`;

    const lockScrollRestoration = (): void => {
        if (savedScrollRestoration !== null) return;
        const current = host.history.scrollRestoration;
        if (current === 'auto' || current === 'manual') {
            savedScrollRestoration = current;
            if (current !== 'manual') {
                host.history.scrollRestoration = 'manual';
            }
        }
    };

    const restoreScrollRestoration = (): void => {
        if (savedScrollRestoration === null) return;
        if (historyDepth > 0 || inFlightUnwinds > 0 || stack.length > 0) return;
        const previous = savedScrollRestoration;
        savedScrollRestoration = null;
        if (host.history.scrollRestoration !== previous) {
            host.history.scrollRestoration = previous;
        }
    };

    const clearReconcileTimer = (): void => {
        if (reconcileTimer !== null) {
            host.clearTimeout(reconcileTimer);
            reconcileTimer = null;
        }
    };

    const ensureListener = (): void => {
        if (listenerAttached) return;
        listenerAttached = true;
        host.addEventListener('popstate', (event) => {
            handlePopState(event);
        });
        const cancelOnUnload = (): void => {
            unloading = true;
            clearReconcileTimer();
        };
        host.addEventListener('beforeunload', cancelOnUnload);
        host.addEventListener('pagehide', cancelOnUnload);
    };

    const restoreUpdatedUrlOnBase = (): void => {
        if (updatedUrl !== null && currentUrl() !== updatedUrl) {
            host.history.replaceState(host.history.state, '', updatedUrl);
        }
        updatedUrl = null;
        baseUrl = null;
    };

    const executeNavigation = (nav: PendingNavigation): void => {
        if (nav.replace) {
            if (historyDepth > 0) {
                const delta = historyDepth;
                historyDepth = 0;
                baseUrl = null;
                pendingNavigation = { url: nav.url, replace: true };
                lockScrollRestoration();
                inFlightUnwinds += 1;
                host.history.go(-delta);
                return;
            }
            baseUrl = null;
            host.history.replaceState(null, '', nav.url);
            if (stack.length > 0) {
                scheduleReconcile();
            } else {
                restoreScrollRestoration();
            }
            return;
        }

        if (historyDepth === 0) {
            baseUrl = null;
            host.history.pushState(null, '', nav.url);
            if (stack.length > 0) {
                scheduleReconcile();
            } else {
                restoreScrollRestoration();
            }
            return;
        }

        if (historyDepth === 1) {
            // Reuse the single modal slot directly as the new route entry.
            historyDepth = 0;
            baseUrl = null;
            host.history.replaceState(null, '', nav.url);
            if (stack.length > 0) {
                scheduleReconcile();
            } else {
                restoreScrollRestoration();
            }
            return;
        }

        const delta = historyDepth - 1;
        historyDepth = 0;
        baseUrl = null;
        pendingNavigation = { url: nav.url, replace: true };
        lockScrollRestoration();
        inFlightUnwinds += 1;
        host.history.go(-delta);
    };

    const reconcile = (): void => {
        clearReconcileTimer();
        if (unloading || inFlightUnwinds > 0) return;

        if (pendingNavigation !== null) {
            const nav = pendingNavigation;
            pendingNavigation = null;
            executeNavigation(nav);
            return;
        }

        while (historyDepth < stack.length) {
            lockScrollRestoration();
            if (historyDepth === 0 && baseUrl === null) {
                baseUrl = currentUrl();
                updatedUrl = null;
            }
            historyDepth += 1;
            host.history.pushState(
                withDepthMarker(host.history.state, session, historyDepth),
                '',
                currentUrl()
            );
        }

        if (historyDepth > stack.length) {
            const delta = historyDepth - stack.length;
            historyDepth -= delta;
            lockScrollRestoration();
            inFlightUnwinds += 1;
            host.history.go(-delta);
            return;
        }

        if (stack.length === 0 && historyDepth === 0) {
            restoreUpdatedUrlOnBase();
            restoreScrollRestoration();
        }
    };

    const scheduleReconcile = (): void => {
        if (unloading || reconcileTimer !== null || inFlightUnwinds > 0) return;
        reconcileTimer = host.setTimeout(() => {
            reconcileTimer = null;
            reconcile();
        }, 0);
    };

    const register = (onBack: () => void | boolean): (() => void) => {
        ensureListener();
        const entry: ModalEntry = { onBack };
        stack.push(entry);

        if (inFlightUnwinds === 0) {
            if (historyDepth < stack.length) {
                lockScrollRestoration();
                if (historyDepth === 0 && baseUrl === null) {
                    baseUrl = currentUrl();
                    updatedUrl = null;
                }
                historyDepth += 1;
                host.history.pushState(
                    withDepthMarker(host.history.state, session, historyDepth),
                    '',
                    currentUrl()
                );
            } else if (historyDepth === stack.length) {
                // Reused an orphaned slot left by a same-tick close; cancel its pending unwind.
                clearReconcileTimer();
            }
        }

        let released = false;
        return (): void => {
            if (released) return;
            released = true;
            const index = stack.indexOf(entry);
            if (index === -1) return;
            stack.splice(index, 1);
            if (historyDepth > stack.length) {
                scheduleReconcile();
            } else if (stack.length === 0 && historyDepth === 0 && inFlightUnwinds === 0) {
                clearReconcileTimer();
                restoreScrollRestoration();
            }
        };
    };

    const handlePopState = (event: PopStateEvent): boolean => {
        const cached = consumedEvents.get(event);
        if (cached !== undefined) return cached;

        const finish = (consumed: boolean): boolean => {
            consumedEvents.set(event, consumed);
            return consumed;
        };

        // Branch 1: synthetic unwind initiated by programmatic close or navigation.
        if (inFlightUnwinds > 0) {
            inFlightUnwinds -= 1;
            if (inFlightUnwinds === 0) {
                if (pendingNavigation !== null) {
                    const nav = pendingNavigation;
                    pendingNavigation = null;
                    executeNavigation(nav);
                } else {
                    reconcile();
                }
            }
            return finish(true);
        }

        const targetDepth = readDepthMarker(event.state, session);

        // Branch 2: user pressed Back while modal history entries are active or awaiting unwind.
        if (historyDepth > 0 && targetDepth < historyDepth) {
            clearReconcileTimer();

            // Every modal was already closed programmatically, and Back arrived before the
            // deferred unwind ran: forward the Back gesture past the base route unless it
            // already landed past base.
            if (stack.length === 0) {
                const savedBaseUrl = baseUrl;
                const landedUrl = currentUrl();
                historyDepth = 0;
                baseUrl = null;
                updatedUrl = null;
                if (targetDepth === 0 && savedBaseUrl !== null && landedUrl !== savedBaseUrl) {
                    restoreScrollRestoration();
                    return finish(false);
                }
                restoreScrollRestoration();
                host.history.go(-(targetDepth + 1));
                return finish(true);
            }

            const stepsBack = historyDepth - targetDepth;
            const toCloseCount = Math.min(stack.length, stepsBack);
            const savedBaseUrl = baseUrl;
            const landedUrl = currentUrl();
            const jumpedPastBase =
                targetDepth === 0 &&
                toCloseCount === stack.length &&
                savedBaseUrl !== null &&
                landedUrl !== savedBaseUrl;

            historyDepth = targetDepth;
            const popped = stack.splice(stack.length - toCloseCount, toCloseCount).reverse();

            const kept: ModalEntry[] = [];
            for (const entry of popped) {
                const result = entry.onBack();
                if (result === false && !jumpedPastBase) {
                    kept.push(entry);
                }
            }

            if (kept.length > 0) {
                for (let i = kept.length - 1; i >= 0; i -= 1) {
                    stack.push(kept[i]);
                }
            }

            if (jumpedPastBase) {
                baseUrl = null;
                updatedUrl = null;
                restoreScrollRestoration();
                return finish(false);
            }

            if (historyDepth !== stack.length) {
                reconcile();
            } else if (stack.length === 0 && historyDepth === 0) {
                restoreUpdatedUrlOnBase();
                restoreScrollRestoration();
            }

            return finish(true);
        }

        // Branch 3: stale forward navigation into an entry left behind by a previously closed modal.
        // Bounce straight back to the underlying route entry so stale modal URLs/query strings
        // never desynchronize the active page state.
        if (historyDepth === 0 && stack.length === 0 && targetDepth > 0) {
            lockScrollRestoration();
            inFlightUnwinds += 1;
            host.history.go(-targetDepth);
            return finish(true);
        }

        return finish(false);
    };

    const applyNavigation = (url: string, opts: { replace?: boolean } = {}): void => {
        clearReconcileTimer();
        updatedUrl = null;

        const nav: PendingNavigation = { url, replace: Boolean(opts.replace) };
        if (inFlightUnwinds > 0) {
            pendingNavigation = nav;
            return;
        }
        executeNavigation(nav);
    };

    const noteUrlReplaced = (url: string): void => {
        if (historyDepth > 0 || stack.length > 0) {
            updatedUrl = url;
        }
    };

    return {
        register,
        handlePopState,
        applyNavigation,
        noteUrlReplaced
    };
}

let defaultController: ModalHistoryController | null = null;

function getDefaultController(): ModalHistoryController | null {
    if (typeof window === 'undefined') return null;
    if (defaultController === null) {
        defaultController = createModalHistoryController(window);
    }
    return defaultController;
}

/**
 * Registers an open modal/dialog/sheet with browser history and returns an idempotent release
 * function. Pressing Back invokes `onBack`; returning `false` keeps the modal open and restores
 * its history guard.
 */
export function registerModalHistory(onBack: () => void | boolean): () => void {
    const controller = getDefaultController();
    if (!controller) return () => {};
    return controller.register(onBack);
}

/**
 * Consulted by route/page `popstate` listeners (`App.svelte`, `Events.svelte`). Returns `true`
 * when the event was consumed by closing a modal or unwinding a closed modal's history slot.
 */
export function handleModalPopState(event: PopStateEvent): boolean {
    const controller = getDefaultController();
    if (!controller) return false;
    return controller.handlePopState(event);
}

/**
 * Updates browser history for an in-app route navigation while keeping any open or unwinding
 * modal history entries from creating duplicate entries or undoing the navigation.
 */
export function applyRouteNavigation(url: string, opts: { replace?: boolean } = {}): void {
    const controller = getDefaultController();
    if (!controller) return;
    controller.applyNavigation(url, opts);
}

/**
 * Records an in-place URL replacement (such as Explorer filter query updates) performed while a
 * modal or sheet is open so the updated URL survives closing that overlay.
 */
export function noteHistoryUrlReplaced(url: string): void {
    const controller = getDefaultController();
    if (!controller) return;
    controller.noteUrlReplaced(url);
}
