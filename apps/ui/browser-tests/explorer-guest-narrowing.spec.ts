import { expect, test, type Page, type Route } from '@playwright/test';

// The real App shell as a guest (#1121). When the owner hides or deletes a record, the guest's
// live stream says only that something left the shared history. The Explorer and its record
// search drop what they hold at once, and read again only at the scheduled history refresh,
// which at the default 30 requests a minute comes about 8 seconds later. A new capture
// discards nothing.

const FRIGATE_ID = '1793624285.74056-6j3htl';
const guestStatus = (cap: number) => ({
    auth_required: true, is_authenticated: false, public_access_enabled: true, needs_initial_setup: false,
    birdnet_enabled: false, public_access_show_audio: false, public_access_rate_limit_per_minute: cap
});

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
}

/** A stand-in for the live stream the test can speak through. */
async function installStream(page: Page): Promise<void> {
    await page.addInitScript(() => {
        type Listener = (event: MessageEvent) => void;
        const streams: Array<{ onmessage: Listener | null }> = [];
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
            __emitStream: (payload: unknown) => {
                for (const stream of streams) stream.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
                return streams.length;
            }
        });
    });
}

async function openGuestExplorer(page: Page, cap: number): Promise<Guest> {
    const guest: Guest = { visitReads: 0, searchReads: 0, visits: visitsOf(dunnock, robin), held: [], recordVisible: true };
    await installStream(page);
    await page.route('https://fonts.googleapis.com/**', (route) => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', (route) => route.abort());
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
        if (url.pathname === '/api/explorer/search') {
            guest.searchReads += 1;
            const record = guest.recordVisible && url.searchParams.get('q') === FRIGATE_ID ? searchRecord : null;
            return route.fulfill({ json: { taxa: [], truncated: false, record } });
        }
        const responses: Record<string, unknown> = {
            '/api/auth/status': guestStatus(cap),
            '/api/settings/public': {},
            '/api/events': [],
            '/api/events/count': { count: 0 },
            '/api/events/filters': { species: [], cameras: [] },
            '/api/garden/visits': { visits: [], total: 0, capture_total: 0, limit: 200, offset: 0 },
            '/api/classifier/labels': { labels: [] },
            '/api/version': { version: 'unknown', base_version: 'unknown' }
        };
        if (url.pathname in responses) return route.fulfill({ json: responses[url.pathname] });
        return route.fulfill({ status: 503, json: { detail: 'Not part of this fixture' } });
    });
    await page.goto('/events');
    return guest;
}

const results = (page: Page) => page.locator('[data-explorer-results]');
const emit = (page: Page, type: string) => page.evaluate((message) => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream(message), { type });
const searchBox = (page: Page) => page.getByRole('combobox', { name: 'Search the Explorer' });
const searchStatus = (page: Page) => page.locator('[data-explorer-search-status]');

async function streamOpen(page: Page): Promise<void> {
    await expect.poll(() => page.evaluate(() => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream({ type: 'heartbeat' }))).toBeGreaterThan(0);
}

test('a hidden record leaves the guest Explorer at once, and the list is read again at the scheduled refresh', async ({ page }) => {
    const guest = await openGuestExplorer(page, 30);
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
    const guest = await openGuestExplorer(page, 1);
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const readsBefore = guest.visitReads;
    await emit(page, 'public_history_narrowed');
    await expect(results(page).getByText('Dunnock')).toHaveCount(0, { timeout: 2_000 });
    await page.waitForTimeout(3_000);
    expect(guest.visitReads).toBe(readsBefore);
});

test('an answer asked for before the narrowing is not shown when it arrives', async ({ page }) => {
    const guest = await openGuestExplorer(page, 30);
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
    const guest = await openGuestExplorer(page, 30);
    guest.visits = null;
    await expect.poll(() => guest.held.length).toBe(1);
    await streamOpen(page);
    for (let i = 0; i < 10; i += 1) await emit(page, 'public_history_changed');
    await guest.held[0].fulfill({ json: visitsOf(dunnock, robin) });
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'results', { timeout: 2_000 });
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
});

test('the record search drops a found record at once, keeps the text and focus, and asks once after the refresh', async ({ page }) => {
    const guest = await openGuestExplorer(page, 30);
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const box = searchBox(page);
    await box.fill(FRIGATE_ID);
    await expect(page.getByRole('option', { name: /Dunnock/ })).toContainText('Open record');
    const searchesBefore = guest.searchReads;

    guest.recordVisible = false;
    await emit(page, 'public_history_narrowed');
    await expect(page.getByRole('option', { name: /Dunnock/ })).toHaveCount(0, { timeout: 2_000 });
    await expect(box).toHaveValue(FRIGATE_ID);
    await expect(box).toBeFocused();
    await expect(searchStatus(page)).toHaveText('Searching…');
    expect(guest.searchReads).toBe(searchesBefore);

    await expect(searchStatus(page)).toHaveText('No record you can open has this ID.', { timeout: 15_000 });
    expect(guest.searchReads).toBe(searchesBefore + 1);
    await expect(box).toBeFocused();
});

test('a search closed when the refresh came asks once when it is opened again', async ({ page }) => {
    const guest = await openGuestExplorer(page, 30);
    await expect(results(page).getByText('Dunnock').first()).toBeVisible();
    await streamOpen(page);
    const box = searchBox(page);
    await box.fill(FRIGATE_ID);
    await expect(page.getByRole('option', { name: /Dunnock/ })).toContainText('Open record');
    const searchesBefore = guest.searchReads;

    guest.recordVisible = false;
    guest.visits = visitsOf(robin);
    await emit(page, 'public_history_narrowed');
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'first-load', { timeout: 2_000 });
    await box.blur();
    await expect(results(page).getByText('European Robin').first()).toBeVisible({ timeout: 15_000 });
    await expect(results(page).getByText('Dunnock')).toHaveCount(0);
    expect(guest.searchReads).toBe(searchesBefore);

    await box.focus();
    await expect(searchStatus(page)).toHaveText('No record you can open has this ID.', { timeout: 2_000 });
    await box.blur();
    await box.focus();
    await page.waitForTimeout(500);
    expect(guest.searchReads).toBe(searchesBefore + 1);
});
