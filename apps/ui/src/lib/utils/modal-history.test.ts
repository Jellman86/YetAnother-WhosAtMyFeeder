import { describe, expect, it, vi } from 'vitest';
import { createModalHistoryController, type ModalHistoryHost } from './modal-history';

import appSource from '../../App.svelte?raw';

const componentSources = import.meta.glob('../components/**/*.svelte', {
    eager: true,
    query: '?raw',
    import: 'default'
}) as Record<string, string>;

const pageSources = import.meta.glob('../pages/**/*.svelte', {
    eager: true,
    query: '?raw',
    import: 'default'
}) as Record<string, string>;

interface HistoryEntry {
    url: string;
    state: unknown;
}

interface FakeBrowser {
    host: ModalHistoryHost;
    entries: () => readonly HistoryEntry[];
    index: () => number;
    currentUrl: () => string;
    currentState: () => unknown;
    goCalls: number[];
    pushCount: () => number;
    replaceCount: () => number;
    /** Simulates a browser back/forward traversal (async, like real browsers). */
    browserGo: (delta: number) => void;
    /** Flushes scheduled macrotask timers (e.g. deferred unwind). */
    flushTimers: () => void;
    /** Flushes queued browser history traversals and dispatches popstate events. */
    flushHistory: () => PopStateEvent[];
    /** Flushes both timers and history traversals until quiescent. */
    flushAll: () => PopStateEvent[];
    /** Adds an external popstate listener (e.g. App.svelte or Events.svelte). */
    onPopState: (listener: (event: PopStateEvent) => void) => () => void;
    /** Dispatches a beforeunload event as when reloading the page. */
    triggerUnload: () => void;
}

function parseUrlParts(url: string): { pathname: string; search: string; hash: string } {
    const parsed = new URL(url, 'http://localhost');
    return {
        pathname: parsed.pathname,
        search: parsed.search,
        hash: parsed.hash
    };
}

function createFakeBrowser(initialUrls: string[] = ['/'], initialStates?: unknown[]): FakeBrowser {
    const stack: HistoryEntry[] = initialUrls.map((url, idx) => ({
        url,
        state: initialStates?.[idx] ?? null
    }));
    let cursor = stack.length - 1;
    let pushes = 0;
    let replaces = 0;
    const goCalls: number[] = [];
    const listeners = new Map<string, Set<(event: PopStateEvent) => void>>();

    const listenersFor = (type: string): Set<(event: PopStateEvent) => void> => {
        let bucket = listeners.get(type);
        if (!bucket) {
            bucket = new Set();
            listeners.set(type, bucket);
        }
        return bucket;
    };

    let nextTimerId = 1;
    const timers = new Map<number, () => void>();
    const pendingTraversals: number[] = [];

    const dispatchPopState = (): PopStateEvent => {
        const entry = stack[cursor];
        const event = { type: 'popstate', state: entry.state } as PopStateEvent;
        for (const listener of [...listenersFor('popstate')]) {
            listener(event);
        }
        return event;
    };

    const host: ModalHistoryHost = {
        history: {
            scrollRestoration: 'auto',
            get state(): unknown {
                return stack[cursor].state;
            },
            pushState(data: unknown, _unused: string, url?: string | URL | null): void {
                pushes += 1;
                const nextUrl = url === undefined || url === null ? stack[cursor].url : String(url);
                stack.splice(cursor + 1);
                stack.push({ url: nextUrl, state: data });
                cursor = stack.length - 1;
            },
            replaceState(data: unknown, _unused: string, url?: string | URL | null): void {
                replaces += 1;
                const nextUrl = url === undefined || url === null ? stack[cursor].url : String(url);
                stack[cursor] = { url: nextUrl, state: data };
            },
            go(delta = 0): void {
                goCalls.push(delta);
                if (delta === 0) return;
                pendingTraversals.push(delta);
            }
        },
        location: {
            get pathname(): string {
                return parseUrlParts(stack[cursor].url).pathname;
            },
            get search(): string {
                return parseUrlParts(stack[cursor].url).search;
            },
            get hash(): string {
                return parseUrlParts(stack[cursor].url).hash;
            }
        },
        addEventListener(type: string, listener: (event: PopStateEvent) => void): void {
            listenersFor(type).add(listener);
        },
        removeEventListener(type: string, listener: (event: PopStateEvent) => void): void {
            listenersFor(type).delete(listener);
        },
        setTimeout(handler: () => void): ReturnType<typeof setTimeout> {
            const id = nextTimerId++;
            timers.set(id, handler);
            return id as unknown as ReturnType<typeof setTimeout>;
        },
        clearTimeout(id: ReturnType<typeof setTimeout>): void {
            timers.delete(id as unknown as number);
        }
    };

    const flushTimers = (): void => {
        const batch = [...timers.entries()];
        timers.clear();
        for (const [, fn] of batch) fn();
    };

    const flushHistory = (): PopStateEvent[] => {
        const events: PopStateEvent[] = [];
        while (pendingTraversals.length > 0) {
            const delta = pendingTraversals.shift()!;
            const nextCursor = cursor + delta;
            if (nextCursor < 0 || nextCursor >= stack.length) continue;
            cursor = nextCursor;
            events.push(dispatchPopState());
        }
        return events;
    };

    const flushAll = (): PopStateEvent[] => {
        const events: PopStateEvent[] = [];
        let guard = 0;
        while ((timers.size > 0 || pendingTraversals.length > 0) && guard < 20) {
            guard += 1;
            flushTimers();
            events.push(...flushHistory());
        }
        return events;
    };

    return {
        host,
        entries: () => stack,
        index: () => cursor,
        currentUrl: () => stack[cursor].url,
        currentState: () => stack[cursor].state,
        goCalls,
        pushCount: () => pushes,
        replaceCount: () => replaces,
        browserGo: (delta: number) => {
            pendingTraversals.push(delta);
        },
        flushTimers,
        flushHistory,
        flushAll,
        onPopState: (listener: (event: PopStateEvent) => void) => {
            listenersFor('popstate').add(listener);
            return () => listenersFor('popstate').delete(listener);
        },
        triggerUnload: () => {
            for (const listener of [...listenersFor('beforeunload')]) {
                listener({ type: 'beforeunload' } as unknown as PopStateEvent);
            }
        }
    };
}

describe('modal-history controller', () => {
    it('pushes a tagged history entry preserving URL and existing state, and closes the modal on browser Back', () => {
        const browser = createFakeBrowser(
            ['/', '/events?species=Robin#top'],
            [null, { existing: 'keep' }]
        );
        const controller = createModalHistoryController(browser.host, 'session-1');

        const routePopStates: string[] = [];
        const eventsPopStates: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routePopStates.push(browser.currentUrl());
        });
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            eventsPopStates.push(browser.currentUrl());
        });

        let open = true;
        let release: (() => void) | null = null;
        release = controller.register(() => {
            open = false;
            release?.();
        });

        expect(browser.entries()).toHaveLength(3);
        expect(browser.currentUrl()).toBe('/events?species=Robin#top');
        expect(browser.currentState()).toMatchObject({ existing: 'keep' });

        // First Back closes the modal without notifying route or page listeners.
        browser.browserGo(-1);
        browser.flushAll();

        expect(open).toBe(false);
        expect(browser.currentUrl()).toBe('/events?species=Robin#top');
        expect(routePopStates).toEqual([]);
        expect(eventsPopStates).toEqual([]);
        expect(browser.goCalls).toEqual([]);

        // Second Back navigates normally to the previous route.
        browser.browserGo(-1);
        browser.flushAll();

        expect(browser.currentUrl()).toBe('/');
        expect(routePopStates).toEqual(['/']);
        expect(eventsPopStates).toEqual(['/']);
    });

    it('unwinds the history entry when closed programmatically so a subsequent Back navigates to the previous route', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-2');

        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        const onBack = vi.fn();
        const release = controller.register(onBack);
        expect(browser.entries()).toHaveLength(3);

        // Programmatic close (X button or Escape).
        release();
        browser.flushAll();

        expect(onBack).not.toHaveBeenCalled();
        expect(browser.index()).toBe(1);
        expect(browser.currentUrl()).toBe('/events');
        expect(routeNavigations).toEqual([]);

        // Releasing a second time is idempotent.
        release();
        browser.flushAll();
        expect(browser.index()).toBe(1);

        // Next user Back leaves /events for / with no phantom history entry.
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
        expect(routeNavigations).toEqual(['/']);
    });

    it('closes nested modals in LIFO order on repeated Back presses, then navigates normally', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-3');

        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        const closed: string[] = [];
        let releaseOuter: (() => void) | null = null;
        let releaseInner: (() => void) | null = null;
        releaseOuter = controller.register(() => {
            closed.push('outer');
            releaseOuter?.();
        });
        releaseInner = controller.register(() => {
            closed.push('inner');
            releaseInner?.();
        });

        expect(browser.entries()).toHaveLength(4);

        // Back #1 closes inner dialog.
        browser.browserGo(-1);
        browser.flushAll();
        expect(closed).toEqual(['inner']);
        expect(browser.currentUrl()).toBe('/events');
        expect(routeNavigations).toEqual([]);

        // Back #2 closes outer modal.
        browser.browserGo(-1);
        browser.flushAll();
        expect(closed).toEqual(['inner', 'outer']);
        expect(browser.currentUrl()).toBe('/events');
        expect(routeNavigations).toEqual([]);

        // Back #3 navigates to previous page.
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
        expect(routeNavigations).toEqual(['/']);
    });

    it('reuses the history slot on same-tick modal swaps without calling history.go', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-4');

        const closed: string[] = [];
        const releaseDetection = controller.register(() => {
            closed.push('detection');
        });

        // Simulate RecordDialogs swapping DetectionModal -> VideoPlayer before timer flush.
        releaseDetection();
        const releaseVideo = controller.register(() => {
            closed.push('video');
        });
        browser.flushAll();

        expect(browser.goCalls).toEqual([]);
        expect(browser.entries()).toHaveLength(3);

        // Pressing Back closes VideoPlayer (not DetectionModal).
        browser.browserGo(-1);
        browser.flushAll();
        expect(closed).toEqual(['video']);
        releaseVideo();
        browser.flushAll();

        // Next Back navigates to /.
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
    });

    it('handles a modal reopening inside an onBack callback (VideoPlayer returning to DetectionModal)', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-5');

        const closed: string[] = [];
        let releaseDetection: (() => void) | null = null;
        let releaseVideo: (() => void) | null = null;

        releaseVideo = controller.register(() => {
            closed.push('video');
            releaseVideo?.();
            releaseDetection = controller.register(() => {
                closed.push('detection');
                releaseDetection?.();
            });
        });

        // Back #1 closes VideoPlayer and reopens DetectionModal.
        browser.browserGo(-1);
        browser.flushAll();
        expect(closed).toEqual(['video']);
        expect(browser.currentUrl()).toBe('/events');

        // Back #2 closes the reopened DetectionModal.
        browser.browserGo(-1);
        browser.flushAll();
        expect(closed).toEqual(['video', 'detection']);
        expect(browser.currentUrl()).toBe('/events');

        // Back #3 navigates to /.
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
    });

    it('handles non-LIFO programmatic close when outer unmounts before inner', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-6');

        const closed: string[] = [];
        const releaseOuter = controller.register(() => {
            closed.push('outer');
        });
        let releaseInner: (() => void) | null = null;
        releaseInner = controller.register(() => {
            closed.push('inner');
            releaseInner?.();
        });

        // Outer closes programmatically while inner remains visible.
        releaseOuter();
        browser.flushAll();

        expect(browser.index()).toBe(2);
        expect(closed).toEqual([]);

        // Pressing Back closes the remaining inner modal.
        browser.browserGo(-1);
        browser.flushAll();
        expect(closed).toEqual(['inner']);
        expect(browser.currentUrl()).toBe('/events');

        // Next Back navigates to /.
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
    });

    it('defers pushing a new modal when a synthetic unwind is already in flight', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-7');

        const releaseFirst = controller.register(() => {});
        releaseFirst();
        // Trigger timer so history.go(-1) is in flight, before popstate fires.
        browser.flushTimers();
        expect(browser.goCalls).toEqual([-1]);

        const closedSecond = vi.fn();
        let releaseSecond: (() => void) | null = null;
        releaseSecond = controller.register(() => {
            closedSecond();
            releaseSecond?.();
        });

        // Complete the in-flight unwind; second modal should now push its entry.
        browser.flushAll();
        expect(closedSecond).not.toHaveBeenCalled();
        expect(browser.index()).toBe(2);

        // Back now closes the second modal.
        browser.browserGo(-1);
        browser.flushAll();
        expect(closedSecond).toHaveBeenCalledTimes(1);
        expect(browser.currentUrl()).toBe('/events');
    });

    it('replaces the active modal slot when route navigation occurs from inside a modal', () => {
        const browser = createFakeBrowser(['/']);
        const controller = createModalHistoryController(browser.host, 'session-8');

        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        // Mobile sidebar opens on /, then navigates to /events and closes.
        const releaseSidebar = controller.register(() => {});
        controller.applyNavigation('/events', { replace: false });
        releaseSidebar();
        browser.flushAll();

        expect(browser.goCalls).toEqual([]);
        expect(browser.entries().map((entry) => entry.url)).toEqual(['/', '/events']);
        expect(browser.currentUrl()).toBe('/events');

        // Back from /events goes straight to / without a duplicate / entry.
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
        expect(routeNavigations).toEqual(['/']);
    });

    it('unwinds extra slots cleanly when navigating from stacked modals or with replace: true', () => {
        const browser = createFakeBrowser(['/settings']);
        const controller = createModalHistoryController(browser.host, 'session-9');

        const releaseSidebar = controller.register(() => {});
        const releaseConfirm = controller.register(() => {});

        controller.applyNavigation('/events', { replace: false });
        releaseConfirm();
        releaseSidebar();
        browser.flushAll();

        expect(browser.index()).toBe(1);
        expect(browser.currentUrl()).toBe('/events');
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/settings');

        // Now test replace: true while a modal is open.
        const releaseModal = controller.register(() => {});
        controller.applyNavigation('/dashboard', { replace: true });
        releaseModal();
        browser.flushAll();

        expect(browser.index()).toBe(0);
        expect(browser.currentUrl()).toBe('/dashboard');
    });

    it('leaves the page under a dialog at the address that opens its record again, then goes where it was asked', () => {
        const browser = createFakeBrowser(['/', '/events?camera=Feeder']);
        const controller = createModalHistoryController(browser.host, 'session-return');
        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        const releaseRecord = controller.register(() => {});
        let appliedAt: string | null = null;
        controller.applyNavigation('/family-tree?taxon=7', {
            returnTo: '/events?camera=Feeder&event=abc',
            // The page that opens reads its own address, so it is told only once the address is right.
            onapplied: () => {
                appliedAt = browser.currentUrl();
                releaseRecord();
            }
        });
        expect(appliedAt).toBeNull();
        browser.flushAll();

        expect(appliedAt).toBe('/family-tree?taxon=7');
        expect(browser.entries().map((entry) => entry.url)).toEqual(['/', '/events?camera=Feeder&event=abc', '/family-tree?taxon=7']);
        expect(routeNavigations).toEqual([]);

        browser.browserGo(-1);
        browser.flushAll();
        expect(routeNavigations).toEqual(['/events?camera=Feeder&event=abc']);
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
    });

    it('says an ordinary navigation is done at once, and one from stacked dialogs when the address is', () => {
        const browser = createFakeBrowser(['/']);
        const controller = createModalHistoryController(browser.host, 'session-applied');
        browser.onPopState((event) => void controller.handlePopState(event));
        const applied: string[] = [];
        const onapplied = (): void => void applied.push(browser.currentUrl());

        controller.applyNavigation('/events', { onapplied });
        expect(applied).toEqual(['/events']);

        const releases = [controller.register(() => {}), controller.register(() => {})];
        controller.applyNavigation('/species', { onapplied });
        expect(applied).toEqual(['/events']);
        releases.forEach((release) => release());
        browser.flushAll();
        expect(applied).toEqual(['/events', '/species']);
        expect(browser.entries().slice(0, browser.index() + 1).map((entry) => entry.url)).toEqual(['/', '/events', '/species']);
    });

    it('preserves query URL updates made while a modal (such as FilterSheet) is open', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-10');

        let open = true;
        let release: (() => void) | null = null;
        release = controller.register(() => {
            open = false;
            release?.();
        });

        // FilterSheet updates the Explorer URL via replaceState while open.
        browser.host.history.replaceState(browser.host.history.state, '', '/events?species=Robin');
        controller.noteUrlReplaced('/events?species=Robin');

        // Closing via Back keeps the updated query string on the base entry.
        browser.browserGo(-1);
        browser.flushAll();
        expect(open).toBe(false);
        expect(browser.currentUrl()).toBe('/events?species=Robin');

        // Open again, update query string again, and close programmatically via X.
        const release2 = controller.register(() => {});
        browser.host.history.replaceState(browser.host.history.state, '', '/events?species=Blue+Tit');
        controller.noteUrlReplaced('/events?species=Blue+Tit');
        release2();
        browser.flushAll();

        expect(browser.currentUrl()).toBe('/events?species=Blue+Tit');

        // Subsequent Back navigates to /.
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
    });

    it('re-pushes history if a busy modal refuses to close on Back', () => {
        const browser = createFakeBrowser(['/', '/species']);
        const controller = createModalHistoryController(browser.host, 'session-11');

        let saving = true;
        let open = true;
        let release: (() => void) | null = null;
        release = controller.register(() => {
            if (saving) return false;
            open = false;
            release?.();
            return true;
        });

        // Back while saving keeps modal open and restores its history guard.
        browser.browserGo(-1);
        browser.flushAll();
        expect(open).toBe(true);
        expect(browser.index()).toBe(2);

        // Once saving finishes, Back closes the modal cleanly.
        saving = false;
        browser.browserGo(-1);
        browser.flushAll();
        expect(open).toBe(false);
        expect(browser.index()).toBe(1);
        expect(browser.currentUrl()).toBe('/species');
    });

    it('closes all modals and lets route navigation proceed when jumping back past the base URL', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-12');

        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        const closed: string[] = [];
        const releaseOuter = controller.register(() => {
            closed.push('outer');
        });
        const releaseInner = controller.register(() => {
            closed.push('inner');
        });

        // User jumps 3 steps back directly from inner modal to /.
        browser.browserGo(-3);
        browser.flushAll();
        releaseInner();
        releaseOuter();

        expect(closed).toEqual(['inner', 'outer']);
        expect(browser.currentUrl()).toBe('/');
        expect(routeNavigations).toEqual(['/']);
    });

    it('forwards Back past base if user presses Back before the deferred unwind timer fires', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-13');

        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        const release = controller.register(() => {});
        // Programmatic close schedules deferred unwind, but user presses Back before the timer fires.
        release();
        browser.browserGo(-1);
        browser.flushHistory();
        browser.flushAll();

        expect(browser.currentUrl()).toBe('/');
        expect(routeNavigations).toEqual(['/']);
    });

    it('ignores stale forward-history entries left behind after closing a modal with Back', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-14');

        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        let release: (() => void) | null = null;
        release = controller.register(() => {
            release?.();
        });

        // Close modal via Back.
        browser.browserGo(-1);
        browser.flushAll();

        // User clicks browser Forward into the stale modal entry.
        browser.browserGo(1);
        browser.flushAll();

        expect(browser.index()).toBe(1);
        expect(browser.currentUrl()).toBe('/events');
        expect(routeNavigations).toEqual([]);
    });

    it('bounces back out of a stale forward modal entry even after base query filters changed', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-14b');

        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        let release: (() => void) | null = null;
        release = controller.register(() => {
            release?.();
        });

        // FilterSheet updates URL while open, then closes via Back (base entry carries ?date=week).
        browser.host.history.replaceState(browser.host.history.state, '', '/events?date=week');
        controller.noteUrlReplaced('/events?date=week');
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/events?date=week');

        // User clears filters on Explorer, updating base entry to /events.
        browser.host.history.replaceState(browser.host.history.state, '', '/events');

        // Forward into the stale depth-1 entry (/events?date=week) must bounce right back to /events.
        browser.browserGo(1);
        browser.flushAll();

        expect(browser.index()).toBe(1);
        expect(browser.currentUrl()).toBe('/events');
        expect(routeNavigations).toEqual([]);
    });

    it('keeps history.scrollRestoration manual while modals are active or unwinding, then restores it', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-scroll');

        expect(browser.host.history.scrollRestoration).toBe('auto');

        const release = controller.register(() => {});
        expect(browser.host.history.scrollRestoration).toBe('manual');

        // Programmatic close starts a deferred unwind: scrollRestoration must stay manual
        // until the async history.go(-1) popstate settles.
        release();
        expect(browser.host.history.scrollRestoration).toBe('manual');
        browser.flushTimers();
        expect(browser.host.history.scrollRestoration).toBe('manual');

        browser.flushAll();
        expect(browser.host.history.scrollRestoration).toBe('auto');
    });

    it('preserves open overlays that remain mounted across replaceState canonicalization', () => {
        const browser = createFakeBrowser(['/', '/settings']);
        const controller = createModalHistoryController(browser.host, 'session-canonical');

        let wizardOpen = true;
        let releaseWizard: (() => void) | null = null;
        releaseWizard = controller.register(() => {
            wizardOpen = false;
            releaseWizard?.();
        });

        // Settings canonicalizes the hash with replace: true while WizardShell remains mounted.
        controller.applyNavigation('/settings#identification', { replace: true });
        browser.flushAll();

        expect(wizardOpen).toBe(true);
        expect(browser.currentUrl()).toBe('/settings#identification');
        expect(browser.index()).toBe(2);

        // Pressing Back still closes WizardShell instead of leaving Settings.
        browser.browserGo(-1);
        browser.flushAll();
        expect(wizardOpen).toBe(false);
        expect(browser.currentUrl()).toBe('/settings#identification');
        expect(browser.index()).toBe(1);

        // Next Back leaves Settings for /.
        browser.browserGo(-1);
        browser.flushAll();
        expect(browser.currentUrl()).toBe('/');
    });

    it('runs route navigation cleanly after an in-flight unwind finishes', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-15');

        const release = controller.register(() => {});
        release();
        // Unwind is in flight (history.go(-1) queued, popstate not delivered yet).
        browser.flushTimers();
        expect(browser.goCalls).toEqual([-1]);

        // Route navigation starts before the unwind's popstate fires.
        controller.applyNavigation('/species', { replace: false });
        browser.flushAll();

        expect(browser.currentUrl()).toBe('/species');
        expect(browser.entries().slice(0, browser.index() + 1).map((entry) => entry.url)).toEqual(['/', '/events', '/species']);
    });

    it('does not over-rewind if a multi-step Back already landed past base before deferred unwind ran', () => {
        const browser = createFakeBrowser(['/', '/events']);
        const controller = createModalHistoryController(browser.host, 'session-16');

        const routeNavigations: string[] = [];
        browser.onPopState((event) => {
            if (controller.handlePopState(event)) return;
            routeNavigations.push(browser.currentUrl());
        });

        const release = controller.register(() => {});
        release();
        // Multi-step Back jumps straight to / before the deferred unwind timer fires.
        browser.browserGo(-2);
        browser.flushHistory();
        browser.flushAll();

        expect(browser.currentUrl()).toBe('/');
        expect(routeNavigations).toEqual(['/']);
        expect(browser.goCalls).toEqual([]);
    });

    it('cancels pending deferred unwinds when the page begins reloading or unloading', () => {
        const browser = createFakeBrowser(['/', '/settings/cameras']);
        const controller = createModalHistoryController(browser.host, 'session-unload');

        const release = controller.register(() => {});
        release();
        // Page reloads before the deferred unwind timer fires.
        browser.triggerUnload();
        browser.flushAll();

        expect(browser.goCalls).toEqual([]);
    });

    it('wires every aria-modal dialog component into registerModalHistory', () => {
        const modalFiles = Object.entries(componentSources).filter(([, source]) =>
            /\saria-modal="true"/.test(source)
        );
        expect(modalFiles.length).toBeGreaterThanOrEqual(12);
        for (const [path, source] of modalFiles) {
            expect(
                source,
                `${path} renders aria-modal="true" and should register with modal-history so Back closes it`
            ).toContain('registerModalHistory');
        }
    });

    it('registers modal history before locking document scroll in every scroll-locked overlay', () => {
        const allSources = { ...componentSources, ...pageSources };
        const dualFiles = Object.entries(allSources).filter(([, source]) =>
            /\bimport\s+\{[^}]*\bregisterModalHistory\b[^}]*\}/.test(source) &&
            /\bimport\s+\{[^}]*\blockDocumentScroll\b[^}]*\}/.test(source)
        );
        expect(dualFiles.length).toBeGreaterThanOrEqual(7);

        const extractInstanceScript = (source: string): string => {
            const chunks: string[] = [];
            const lower = source.toLowerCase();
            let pos = 0;
            while (pos < source.length) {
                const start = lower.indexOf('<script', pos);
                if (start === -1) break;
                const openEnd = source.indexOf('>', start);
                if (openEnd === -1) break;
                const closeStart = lower.indexOf('</script', openEnd + 1);
                if (closeStart === -1) break;
                const closeEnd = source.indexOf('>', closeStart);
                if (closeEnd === -1) break;
                const attrs = source.slice(start + 7, openEnd);
                if (!/\bmodule\b/.test(attrs)) {
                    chunks.push(source.slice(openEnd + 1, closeStart));
                }
                pos = closeEnd + 1;
            }
            return chunks.join('\n');
        };

        for (const [path, source] of dualFiles) {
            const script = extractInstanceScript(source);
            const registerCallIndex = script.search(/\bregisterModalHistory\s*\(/);
            const lockCallIndex = script.search(/\blockDocumentScroll\s*\(/);

            expect(registerCallIndex, `${path} should call registerModalHistory(...)`).toBeGreaterThan(-1);
            expect(lockCallIndex, `${path} should call lockDocumentScroll()`).toBeGreaterThan(-1);
            expect(
                registerCallIndex,
                `${path} must register modal history before locking document scroll so pushState snapshots the real scrollY`
            ).toBeLessThan(lockCallIndex);
            expect(
                script,
                `${path} must not lock document scroll in $effect.pre before onMount registers modal history`
            ).not.toMatch(/\$effect\.pre\s*\([\s\S]*?lockDocumentScroll\s*\(/);
            expect(
                script,
                `${path} must not declare $effect(() => lockDocumentScroll()) ahead of onMount(...registerModalHistory...)`
            ).not.toMatch(/\$effect\s*\(\s*\(\)\s*=>\s*lockDocumentScroll\s*\(\)\s*\)[\s\S]*?onMount\s*\([\s\S]*?registerModalHistory\s*\(/);
        }
    });

    it('wires WizardShell skip-setup confirmation alertdialog into registerModalHistory after rerun exit', () => {
        const wizardSource = componentSources['../components/setup/WizardShell.svelte'] ?? '';
        const exitEffectIndex = wizardSource.search(/\$effect\s*\(\(\)\s*=>\s*\{\s*if\s*\(!canExit\)\s*return;\s*return\s+registerModalHistory\s*\(/);
        const skipEffectMatch = wizardSource.match(
            /\$effect\s*\(\(\)\s*=>\s*\{\s*if\s*\(!skipConfirming\)\s*return;\s*return\s+registerModalHistory\s*\(\(\)\s*=>\s*\{([\s\S]*?)\}\);\s*\}\);/
        );

        expect(exitEffectIndex).toBeGreaterThan(-1);
        expect(skipEffectMatch, 'WizardShell should register skipConfirming with registerModalHistory').not.toBeNull();
        expect(skipEffectMatch?.index ?? -1).toBeGreaterThan(exitEffectIndex);

        const skipHandlerBody = skipEffectMatch?.[1] ?? '';
        expect(skipHandlerBody).toContain('if (skipBusy) return false;');
        expect(skipHandlerBody).toContain('skipConfirming = false;');
        expect(skipHandlerBody).toContain('skipError = null;');
        expect(skipHandlerBody).toContain('return true;');
    });

    it('closes the mobile sidebar drawer before requesting login from both guest sign-in buttons', () => {
        const sidebarSource = componentSources['../components/Sidebar.svelte'] ?? '';
        const loginMatches = [...sidebarSource.matchAll(/onclick=\{\(\)\s*=>\s*(\{[\s\S]*?\}|[^\n}]+)\}/g)]
            .filter((match) => match[0].includes('authStore.requestLogin()'));

        expect(loginMatches.length).toBe(2);
        for (const match of loginMatches) {
            const handler = match[0];
            const closeIdx = handler.indexOf('onMobileClose?.();');
            const loginIdx = handler.indexOf('authStore.requestLogin()');
            expect(closeIdx, `Guest sign-in handler should call onMobileClose?.() before requestLogin(): ${handler}`).toBeGreaterThan(-1);
            expect(closeIdx).toBeLessThan(loginIdx);
        }
    });

    it('closes an open CameraStatus viewer when an in-app route navigation occurs', () => {
        const cameraStatusSource = componentSources['../components/CameraStatus.svelte'] ?? '';
        const headerSource = componentSources['../components/AppPageHeader.svelte'] ?? '';

        expect(cameraStatusSource).toContain('routeKey');
        expect(cameraStatusSource).toMatch(/\$effect\s*\(\(\)\s*=>\s*\{[\s\S]*?routeKey[\s\S]*?close\(\)/);
        expect(headerSource).toContain('<CameraStatus');
        expect(headerSource).toMatch(/<CameraStatus[^>]*routeKey=/);
        expect(headerSource).toContain('currentRoute');

        const headerUsages = [...appSource.matchAll(/<AppPageHeader\b[\s\S]*?\/>/g)];
        expect(headerUsages.length).toBeGreaterThanOrEqual(2);
        for (const usage of headerUsages) {
            expect(usage[0]).toMatch(/\{currentRoute\}|currentRoute=/);
        }
    });
});
