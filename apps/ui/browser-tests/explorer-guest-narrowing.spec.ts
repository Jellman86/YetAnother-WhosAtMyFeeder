import { expect, test, type Page, type Route } from '@playwright/test';

// The real App shell as a guest (#1121). When the owner hides or deletes a record, the guest's
// live stream says only that something left the shared history. The Explorer drops what it holds
// at once and reads again only at the scheduled history refresh, which at the default 30 requests
// a minute comes about 11 seconds later. The record search drops its answer and searches again only
// when the guest asks. A new capture discards nothing: the scheduled refresh checks the page while it
// stays in view (#1390), unless the stream dropped and may have missed a removal.

const environment = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
// Where the review screenshots go; unset in CI, which then runs no screenshot step.
const shots = environment.EXPLORER_SHOTS;

const FRIGATE_ID = '1793624285.74056-6j3htl';
const GARDEN_ID = 'f0'.padEnd(32, '0');
const guestStatus = (cap: number, garden: boolean) => ({
    auth_required: true, is_authenticated: false, public_access_enabled: true, needs_initial_setup: false,
    birdnet_enabled: false, public_access_show_audio: false, public_access_rate_limit_per_minute: cap,
    garden_animals_enabled: garden
});
const fox = {
    id: GARDEN_ID, camera: 'patio', frigate_label: 'cat', observed_at: '2033-10-03T08:00:00Z', status: 'confirmed', reviewed_at: null,
    snapshot_url: null, crop_url: null, source_kind: 'frigate_event', motion_source: null, automatic_check: null, automatic_check_overridden: false,
    review_token: null, owner_identification: null,
    identification: { outcome: 'suggestion', reason: 'confident', review: 'accepted', automatic: false, name: 'Red fox', rank: 'species', score: 0.93, country: 'GBR', variant: '4.0.3b', provider: 'cpu', devices: ['cpu'], output_index: 1, input_kind: 'whole_image', box_xywh: null, frame_size: [160, 120], identified_at: '2033-10-03T08:00:00Z' }
};
const gardenVisitsOf = (...captures: typeof fox[]) => ({
    visits: captures.map((capture) => ({ id: capture.id, kind: 'single', capture_count: 1, start_time: capture.observed_at, end_time: capture.observed_at, representative: capture })),
    total: captures.length, capture_total: captures.length, limit: 25, offset: 0
});
const dunnockSpecies = { value: 'Prunella modularis', display_name: 'Dunnock', common_name: 'Dunnock', scientific_name: 'Prunella modularis', count: 1 };

function visitOf(id: string, scientific: string, common: string) {
    const representative = {
        frigate_event: id, display_name: scientific, scientific_name: scientific, common_name: common,
        camera_name: 'birdcam', detection_time: '2033-10-03T08:00:00Z', score: 0.91, has_clip: false
    };
    return {
        visit_id: id, start_time: representative.detection_time, end_time: representative.detection_time, capture_count: 1,
        best_score: 0.91, needs_review: false, audio_confirmed: false, representative, latest: representative, peak_capture: null
    };
}
const dunnock = visitOf(FRIGATE_ID, 'Prunella modularis', 'Dunnock');
const robin = visitOf('1793624286.10000-robin1', 'Erithacus rubecula', 'European Robin');
const visitsOf = (...visits: unknown[]) => ({ total: visits.length, gap_seconds: 60, visits });
const searchRecord = { kind: 'detection', id: FRIGATE_ID, observed_at: '2033-10-03T08:00:00Z', display_name: 'Dunnock', scientific_name: 'Prunella modularis', common_name: 'Dunnock', camera: 'birdcam', hidden: false };

interface Guest {
    visitReads: number;
    searchReads: number;
    /** What the next visits read answers; null holds it until the test releases it. */
    visits: unknown | null;
    held: Route[];
    /** Whether the record search still finds the Dunnock. */
    recordVisible: boolean;
    /** Reads that open a linked record, and what the next one answers; null holds it. */
    recordReads: number;
    record: unknown | null;
    heldRecords: Route[];
    gardenVisits: unknown;
    captureReads: number;
    capture: { status: number; json: unknown } | null;
    heldCaptures: Route[];
    /** What the captures list answers; null holds it. */
    eventsList: unknown | null;
    heldLists: Route[];
}

interface GuestOptions {
    cap?: number;
    path?: string;
    garden?: boolean;
    /** The visits every read answers, until a test changes them. */
    visits?: unknown;
    /** Hold the first read of a linked record or Garden capture until the test releases it. */
    holdLink?: boolean;
    /** Signed in as the owner instead of a guest. */
    owner?: boolean;
}

/** A stand-in for the live stream the test can speak through. */
async function installStream(page: Page): Promise<void> {
    await page.addInitScript(() => {
        type Listener = (event: MessageEvent) => void;
        const streams: Array<{ onmessage: Listener | null; onerror: ((event: Event) => void) | null }> = [];
        class FakeEventSource extends EventTarget {
            onopen: ((event: Event) => void) | null = null;
            onmessage: Listener | null = null;
            onerror: ((event: Event) => void) | null = null;
            readyState = 1;
            constructor(readonly url: string) {
                super();
                streams.push(this);
                setTimeout(() => this.onopen?.(new Event('open')), 0);
            }
            close(): void {
                this.readyState = 2;
            }
        }
        Object.assign(window, {
            EventSource: FakeEventSource,
            __dropStream: () => {
                streams.at(-1)?.onerror?.(new Event('error'));
                return streams.length;
            },
            __emitStream: (payload: unknown) => {
                for (const stream of streams) stream.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
                return streams.length;
            }
        });
    });
}

async function openGuestExplorer(page: Page, options: GuestOptions = {}): Promise<Guest> {
    const { cap = 30, path = '/events', garden = false, holdLink = false } = options;
    const guest: Guest = {
        visitReads: 0, searchReads: 0, visits: options.visits ?? visitsOf(dunnock, robin), held: [], recordVisible: true,
        recordReads: 0, record: holdLink ? null : [dunnock.representative], heldRecords: [],
        gardenVisits: gardenVisitsOf(fox), captureReads: 0, capture: holdLink ? null : { status: 200, json: fox }, heldCaptures: [],
        eventsList: [], heldLists: []
    };
    await installStream(page);
    // Screenshots are judged in the Classic theme, so they keep its web fonts.
    if (!shots) {
        await page.route('https://fonts.googleapis.com/**', (route) => route.fulfill({ contentType: 'text/css', body: '' }));
        await page.route('https://fonts.gstatic.com/**', (route) => route.abort());
    }
    await page.route('**/health', (route) => route.fulfill({ json: { status: 'healthy' } }));
    await page.route((url) => url.pathname.startsWith('/api/'), (route) => {
        const url = new URL(route.request().url());
        if (url.pathname === '/api/visits') {
            guest.visitReads += 1;
            if (guest.visits === null) {
                guest.held.push(route);
                return;
            }
            return route.fulfill({ json: guest.visits });
        }
        if (url.pathname === '/api/events' && url.searchParams.has('event_id')) {
            guest.recordReads += 1;
            if (guest.record === null) {
                guest.heldRecords.push(route);
                return;
            }
            return route.fulfill({ json: guest.record });
        }
        if (url.pathname === '/api/events') {
            if (guest.eventsList === null) {
                guest.heldLists.push(route);
                return;
            }
            return route.fulfill({ json: guest.eventsList });
        }
        if (url.pathname === '/api/garden/visits') return route.fulfill({ json: guest.gardenVisits });
        if (url.pathname === `/api/garden/captures/${GARDEN_ID}`) {
            guest.captureReads += 1;
            if (guest.capture === null) {
                guest.heldCaptures.push(route);
                return;
            }
            return route.fulfill({ status: guest.capture.status, json: guest.capture.json });
        }
        if (url.pathname === '/api/explorer/search') {
            guest.searchReads += 1;
            const record = guest.recordVisible && url.searchParams.get('q') === FRIGATE_ID ? searchRecord : null;
            return route.fulfill({ json: { taxa: [], truncated: false, record } });
        }
        const responses: Record<string, unknown> = {
            '/api/auth/status': options.owner
                ? { auth_required: false, is_authenticated: true, needs_initial_setup: false, birdnet_enabled: false, garden_animals_enabled: false }
                : guestStatus(cap, garden),
            '/api/settings': { birdnet_enabled: false, classification_threshold: 0.6, beta_garden_animals: false },
            '/api/events/hidden-count': { hidden_count: 0 },
            '/api/settings/public': {},
            '/api/events/count': { count: 0 },
            '/api/events/filters': { species: [dunnockSpecies], cameras: ['birdcam'], camera_counts: { birdcam: 1 }, totals: { total: 1, favorites: 0, audio_matched: 0, hidden: 0 } },
            '/api/classifier/labels': { labels: [] },
            '/api/version': { version: 'unknown', base_version: 'unknown' }
        };
        if (url.pathname in responses) return route.fulfill({ json: responses[url.pathname] });
        return route.fulfill({ status: 503, json: { detail: 'Not part of this fixture' } });
    });
    await page.goto(path);
    return guest;
}

const results = (page: Page) => page.locator('[data-explorer-results]');
const emit = (page: Page, type: string) => page.evaluate((message) => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream(message), { type });
const searchBox = (page: Page) => page.getByRole('combobox', { name: 'Search the Explorer' });
const searchStatus = (page: Page) => page.locator('[data-explorer-search-status]');

async function streamOpen(page: Page): Promise<void> {
    await expect.poll(() => page.evaluate(() => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream({ type: 'heartbeat' }))).toBeGreaterThan(0);
}

/** The live stream drops, history moves on meanwhile, and the app connects again by itself. */
async function reconnect(page: Page, meanwhile: () => void): Promise<void> {
    const streams = await page.evaluate(() => (window as unknown as { __dropStream: () => number }).__dropStream());
    meanwhile();
    await expect.poll(() => page.evaluate(() => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream({ type: 'heartbeat' })), { timeout: 10_000 }).toBeGreaterThan(streams);
    await emit(page, 'connected');
}

test('a hidden record leaves the guest Explorer at once, and the list is read again at the scheduled refresh', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'results');
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const readsBefore = guest.visitReads;

    guest.visits = visitsOf(robin);
    const narrowedAt = Date.now();
    await emit(page, 'public_history_narrowed');
    // Well inside the 8 second refresh window: gone, waiting in the loading state, nothing asked for.
    await expect(results(page).getByText('Dunnock')).toHaveCount(0, { timeout: 2_000 });
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'first-load');
    expect(Date.now() - narrowedAt).toBeLessThan(4_000);
    expect(guest.visitReads).toBe(readsBefore);

    await expect(results(page).getByText('European Robin').first()).toBeVisible({ timeout: 15_000 });
    expect(Date.now() - narrowedAt, 'the re-read waited for the scheduled refresh').toBeGreaterThan(6_000);
    await expect(results(page).getByText('Dunnock')).toHaveCount(0);
    expect(guest.visitReads).toBe(readsBefore + 1);
});

test('at one request a minute, a narrowing still clears at once and asks for nothing more', async ({ page }) => {
    const guest = await openGuestExplorer(page, { cap: 1 });
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const readsBefore = guest.visitReads;
    await emit(page, 'public_history_narrowed');
    await expect(results(page).getByText('Dunnock')).toHaveCount(0, { timeout: 2_000 });
    await page.waitForTimeout(3_000);
    expect(guest.visitReads).toBe(readsBefore);
});

test('an answer asked for before the narrowing is not shown when it arrives', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    guest.visits = null;
    await expect.poll(() => guest.held.length).toBe(1);
    await streamOpen(page);
    await emit(page, 'public_history_narrowed');
    await guest.held[0].fulfill({ json: visitsOf(dunnock, robin) });
    await page.waitForTimeout(1_000);
    await expect(results(page).getByText('Dunnock')).toHaveCount(0);
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'first-load');
});

test('new captures arriving while the list is read discard nothing, and the page loads', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    guest.visits = null;
    await expect.poll(() => guest.held.length).toBe(1);
    await streamOpen(page);
    for (let i = 0; i < 10; i += 1) await emit(page, 'public_history_changed');
    await guest.held[0].fulfill({ json: visitsOf(dunnock, robin) });
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'results', { timeout: 2_000 });
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
});

test('a scheduled refresh checks the guest page in place, takes out what is gone and offers what is new (#1390)', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    await expect(results(page).getByText('European Robin').first()).toBeVisible();
    await streamOpen(page);
    await emit(page, 'connected');
    await page.evaluate(() => {
        const seen = { blank: 0, dimmed: 0 };
        (window as unknown as { __seen: typeof seen }).__seen = seen;
        new MutationObserver(() => {
            const pane = document.querySelector('[data-explorer-results]');
            if (pane?.getAttribute('data-explorer-results') !== 'results') seen.blank += 1;
            if (pane?.getAttribute('data-explorer-stale') === 'true') seen.dimmed += 1;
        }).observe(document.body, { subtree: true, childList: true, attributes: true });
    });
    const readsBefore = guest.visitReads;
    guest.visits = visitsOf(visitOf('1793624290.10000-wren01', 'Troglodytes troglodytes', 'Eurasian Wren'), robin);
    for (let i = 0; i < 10; i += 1) await emit(page, 'public_history_changed');

    // The Dunnock is no longer in the answer, although nothing said so; the Wren waits to be asked for.
    await expect(results(page).getByText('Dunnock')).toHaveCount(0, { timeout: 15_000 });
    await expect(results(page).getByText('European Robin').first()).toBeVisible();
    await expect(results(page).getByText('Eurasian Wren')).toHaveCount(0);
    expect(await page.evaluate(() => (window as unknown as { __seen: unknown }).__seen)).toEqual({ blank: 0, dimmed: 0 });
    expect(guest.visitReads).toBe(readsBefore + 1);
    await page.locator('[data-explorer-live-updates="new"]').click();
    await expect(results(page).getByText('Eurasian Wren').first()).toBeVisible();
});

test('after the live stream dropped, the next refresh withdraws the guest page before it reads (#1390)', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    await emit(page, 'connected');
    await page.evaluate(async () => {
        const path = '/src/lib/stores/detections.svelte.ts';
        const mod: { detectionsStore: { setConnected: (value: boolean) => void } } = await import(/* @vite-ignore */ path);
        mod.detectionsStore.setConnected(false);
    });
    await emit(page, 'connected');
    // The read is held: what may have been removed while nobody could say so is not on the page meanwhile.
    guest.visits = null;
    await emit(page, 'public_history_changed');
    await expect.poll(() => guest.held.length, { timeout: 15_000 }).toBe(1);
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'first-load');
    await expect(results(page).getByText('Dunnock')).toHaveCount(0);
    await guest.held[0].fulfill({ json: visitsOf(robin) });
    await expect(results(page).getByText('European Robin').first()).toBeVisible();
});

test('a guest who missed a hide while disconnected no longer sees the record after reconnecting (#1390)', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    await emit(page, 'connected');
    const readsBefore = guest.visitReads;
    await reconnect(page, () => { guest.visits = visitsOf(robin); });
    // The stream says nothing more: what was missed is asked for at the scheduled refresh.
    await expect(results(page).getByText('Dunnock')).toHaveCount(0, { timeout: 15_000 });
    await expect(results(page).getByText('European Robin').first()).toBeVisible();
    expect(guest.visitReads).toBe(readsBefore + 1);
});

test('the first connection asks a guest page for nothing (#1390)', async ({ page }) => {
    const guest = await openGuestExplorer(page, { cap: 120 });
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const readsBefore = guest.visitReads;
    await emit(page, 'connected');
    await page.waitForTimeout(3_500);
    expect(guest.visitReads).toBe(readsBefore);
});

test('an owner is offered a fresh list after the live stream was away (#1390)', async ({ page }) => {
    const guest = await openGuestExplorer(page, { owner: true });
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    await emit(page, 'connected');
    const offer = page.locator('[data-explorer-live-updates]');
    await expect(offer).toHaveCount(0);
    const readsBefore = guest.visitReads;
    await reconnect(page, () => { guest.visits = visitsOf(robin); });
    await expect(offer).toHaveText('Refresh list');
    // Said, not done: the list stays as it was read until its owner asks.
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    expect(guest.visitReads).toBe(readsBefore);
    await offer.click();
    await expect(results(page).getByText('Dunnock')).toHaveCount(0);
    await expect(offer).toHaveCount(0);
});

const searchCleared = 'These results were cleared because the shared history changed. Press Enter to search again.';

test('the record search drops a found record at once, keeps the text and focus, and asks again only when the guest does', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const box = searchBox(page);
    await box.fill(FRIGATE_ID);
    await expect(page.getByRole('option', { name: /Dunnock/ })).toContainText('Open record');
    const searchesBefore = guest.searchReads;

    guest.recordVisible = false;
    guest.visits = visitsOf(robin);
    await emit(page, 'public_history_narrowed');
    await expect(page.getByRole('option', { name: /Dunnock/ })).toHaveCount(0, { timeout: 2_000 });
    await expect(box).toHaveValue(FRIGATE_ID);
    await expect(box).toBeFocused();
    await expect(searchStatus(page)).toHaveText(searchCleared);

    // The scheduled refresh reads the list again; the search does not ask by itself, then or on reopening.
    await expect(results(page).getByText('European Robin').first()).toBeVisible({ timeout: 15_000 });
    await box.blur();
    await box.focus();
    await page.waitForTimeout(500);
    expect(guest.searchReads).toBe(searchesBefore);
    await expect(searchStatus(page)).toHaveText(searchCleared);

    await box.press('Enter');
    await expect(searchStatus(page)).toHaveText('No record you can open has this ID.');
    expect(guest.searchReads).toBe(searchesBefore + 1);
    await expect(box).toBeFocused();
});

test('Enter after a narrowing chooses a highlighted date instead of searching again', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const box = searchBox(page);
    await box.fill('today');
    await expect(page.locator('[data-explorer-search-option="date"]')).toHaveAttribute('aria-selected', 'true');
    await expect.poll(() => guest.searchReads).toBeGreaterThan(0);
    await page.waitForTimeout(500);
    const searchesBefore = guest.searchReads;
    await emit(page, 'public_history_narrowed');
    await expect(page.locator('[data-explorer-search-option="date"]')).toHaveAttribute('aria-selected', 'true');
    await expect(searchStatus(page)).not.toHaveText(searchCleared);
    await box.press('Enter');
    await expect(box).toHaveValue('');
    expect(guest.searchReads).toBe(searchesBefore);
});

test('typing after a narrowing searches as usual', async ({ page }) => {
    const guest = await openGuestExplorer(page);
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const box = searchBox(page);
    await box.fill(FRIGATE_ID);
    await expect(page.getByRole('option', { name: /Dunnock/ })).toContainText('Open record');
    const searchesBefore = guest.searchReads;
    await emit(page, 'public_history_narrowed');
    await expect(searchStatus(page)).toHaveText(searchCleared);
    await box.press('End');
    await box.pressSequentially(' ');
    await expect(page.getByRole('option', { name: /Dunnock/ })).toContainText('Open record');
    expect(guest.searchReads).toBe(searchesBefore + 1);
});

test('a record link still being read when records leave the history is dropped for good', async ({ page }) => {
    const guest = await openGuestExplorer(page, { path: `/events?event=${encodeURIComponent(FRIGATE_ID)}`, visits: visitsOf(robin), holdLink: true });
    await expect.poll(() => guest.heldRecords.length).toBe(1);
    await streamOpen(page);
    await emit(page, 'public_history_narrowed');
    await guest.heldRecords[0].fulfill({ json: [dunnock.representative] }).catch(() => undefined);
    await expect.poll(() => new URL(page.url()).searchParams.has('event')).toBe(false);
    // The scheduled refresh and the captures after it read the list again, never the link.
    await expect(results(page).getByText('European Robin').first()).toBeVisible({ timeout: 15_000 });
    await emit(page, 'public_history_changed');
    await page.waitForTimeout(1_000);
    await expect(page.getByRole('dialog')).toHaveCount(0);
    expect(guest.recordReads).toBe(1);
});

test('a record link opens even when a capture refresh replaces the list while it is read', async ({ page }) => {
    const guest = await openGuestExplorer(page, { path: `/events?event=${encodeURIComponent(FRIGATE_ID)}`, visits: visitsOf(robin), holdLink: true });
    await expect.poll(() => guest.heldRecords.length).toBe(1);
    await streamOpen(page);
    const readsBefore = guest.visitReads;
    guest.visits = null;
    await emit(page, 'public_history_changed');
    await expect.poll(() => guest.visitReads, { timeout: 15_000 }).toBe(readsBefore + 1);
    await guest.heldRecords[0].fulfill({ json: [dunnock.representative] });
    await expect(page.getByRole('dialog')).toBeVisible({ timeout: 2_000 });
});

test('an owner record link opens even when Multi-select replaces the list while it is read', async ({ page }) => {
    const guest = await openGuestExplorer(page, { owner: true, path: `/events?event=${encodeURIComponent(FRIGATE_ID)}`, visits: visitsOf(robin), holdLink: true });
    await expect.poll(() => guest.heldRecords.length).toBe(1);
    guest.eventsList = null;
    await page.getByRole('button', { name: 'Multi-select' }).first().click();
    await expect.poll(() => guest.heldLists.length).toBe(1);
    await guest.heldRecords[0].fulfill({ json: [dunnock.representative] });
    await expect(page.getByRole('dialog')).toBeVisible({ timeout: 2_000 });
});

test('Garden captures leave the guest Explorer at once on a narrowing', async ({ page }) => {
    const guest = await openGuestExplorer(page, { garden: true, path: '/events?visitors=garden' });
    await expect(page.locator('[data-garden-card="confirmed"]')).toHaveCount(1);
    await streamOpen(page);
    guest.gardenVisits = gardenVisitsOf();
    await emit(page, 'public_history_narrowed');
    await expect(page.locator('[data-garden-card]')).toHaveCount(0, { timeout: 2_000 });
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'first-load');
});

test('an open Garden record is checked at each scheduled refresh, and closes once it is no longer shared (#1390)', async ({ page }) => {
    const guest = await openGuestExplorer(page, { garden: true, cap: 100, path: `/events?garden_capture=${GARDEN_ID}` });
    const record = page.getByRole('dialog');
    await expect(record).toBeVisible();
    await streamOpen(page);
    const opened = guest.captureReads;
    await emit(page, 'public_history_changed');
    await expect.poll(() => guest.captureReads, { timeout: 10_000 }).toBe(opened + 1);
    await expect(record).toBeVisible();
    guest.capture = { status: 404, json: { detail: 'Not found' } };
    guest.gardenVisits = gardenVisitsOf();
    await emit(page, 'public_history_changed');
    await expect(record).toHaveCount(0, { timeout: 10_000 });
});

test('a Garden link still being read when records leave the history is dropped for good', async ({ page }) => {
    const guest = await openGuestExplorer(page, { garden: true, path: `/events?garden_capture=${GARDEN_ID}`, holdLink: true });
    await expect.poll(() => guest.heldCaptures.length).toBe(1);
    await streamOpen(page);
    await emit(page, 'public_history_narrowed');
    await guest.heldCaptures[0].fulfill({ json: fox }).catch(() => undefined);
    await expect.poll(() => new URL(page.url()).searchParams.has('garden_capture')).toBe(false);
    await expect(results(page).getByText('European Robin').first()).toBeVisible({ timeout: 15_000 });
    await page.waitForTimeout(1_000);
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.getByText('This Garden capture is no longer available, or is not shared here.')).toHaveCount(0);
    expect(guest.captureReads).toBe(1);
});

test('the filter rail says it is counting after a narrowing, not that no species were recorded', async ({ page }) => {
    await openGuestExplorer(page);
    const rail = page.locator('[data-events-filter-bar]');
    const toggle = page.locator('[data-explorer-filter-toggle]');
    if (await toggle.isVisible()) await toggle.click();
    await expect(rail.getByRole('button', { name: /Dunnock/ }).first()).toBeVisible();
    await streamOpen(page);
    await emit(page, 'public_history_narrowed');
    await expect(rail.getByRole('button', { name: /Dunnock/ })).toHaveCount(0, { timeout: 2_000 });
    await expect(page.locator('[data-explorer-no-species]')).toHaveCount(0);
    await expect(rail.getByText('Counting…').first()).toBeVisible();
});

const shotSurfaces = [
    { name: '1440-light', size: { width: 1440, height: 900 }, theme: 'light' },
    { name: '1440-dark', size: { width: 1440, height: 900 }, theme: 'dark' },
    { name: '390-light', size: { width: 390, height: 844 }, theme: 'light' }
];
for (const surface of shotSurfaces) {
    test(`screenshot: the record search after a narrowing (${surface.name})`, async ({ page }) => {
        test.skip(!shots, 'Screenshots are taken for review only');
        await page.setViewportSize(surface.size);
        await page.addInitScript((theme) => {
            localStorage.setItem('theme', theme);
            localStorage.setItem('font_theme', 'classic');
        }, surface.theme);
        await openGuestExplorer(page);
        await expect(results(page).getByText('Dunnock').first()).toBeVisible();
        await streamOpen(page);
        const box = searchBox(page);
        await box.fill(FRIGATE_ID);
        await expect(page.getByRole('option', { name: /Dunnock/ })).toContainText('Open record');
        await page.evaluate(() => document.fonts.ready);
        await page.screenshot({ path: `${shots}/search-before-narrowing-${surface.name}.png` });
        await emit(page, 'public_history_narrowed');
        await expect(searchStatus(page)).toHaveText(searchCleared);
        await page.screenshot({ path: `${shots}/search-after-narrowing-${surface.name}.png` });
    });
}
