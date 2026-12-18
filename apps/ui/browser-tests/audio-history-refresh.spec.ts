import { test, expect, type Page } from '@playwright/test';

/**
 * Hiding or restoring calls asks the server the same question again. The reading on screen stays
 * while it does: the acted-on rows leave at once, the figures stay put and change when the new
 * reading lands, and only a different question (another window or page) shows the loading rows.
 */
type Call = { id: number; timestamp: string; species: string; confidence: number; sensor_id: string; source_name: string; birdnet_id: number; matched_visual_event_id: null; hidden: boolean };

const calls: Call[] = [
    { id: 101, timestamp: '2026-11-23T08:05:00Z', species: 'European Robin', confidence: 0.94, sensor_id: 'garden-mic', source_name: 'Garden Mic', birdnet_id: 1, matched_visual_event_id: null, hidden: false },
    { id: 102, timestamp: '2026-11-23T08:03:00Z', species: 'Eurasian Wren', confidence: 0.87, sensor_id: 'garden-mic', source_name: 'Garden Mic', birdnet_id: 2, matched_visual_event_id: null, hidden: false },
    { id: 103, timestamp: '2026-11-23T08:01:00Z', species: 'Dunnock', confidence: 0.91, sensor_id: 'garden-mic', source_name: 'Garden Mic', birdnet_id: 3, matched_visual_event_id: null, hidden: false }
];

interface Server {
    /** Holds every read of the list, summary and grid from now until `release`. */
    hold(): void;
    release(): void;
    failReads(): void;
    hideCall(id: number): void;
    holdWrites(): { received: Promise<void>; release(): void };
}

async function serve(page: Page, guest = false, initial: Call[] = calls): Promise<Server> {
    const state = initial.map((call) => ({ ...call }));
    let held: Promise<void> | null = null;
    let open: () => void = () => {};
    let failing = false;
    let writeHeld: Promise<void> | null = null;
    let writeReceived = () => {};
    const waitIfHeld = async () => { if (held) await held; };
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        const url = new URL(route.request().url());
        const method = route.request().method();
        const onlyHidden = url.searchParams.get('only_hidden') === 'true';
        const shown = () => state.filter((item) => item.hidden === onlyHidden);
        if (url.pathname === '/api/audio/history/hidden-count') {
            return route.fulfill({ json: { hidden_count: state.filter((item) => item.hidden).length } });
        }
        if (url.pathname === '/api/audio/history/visibility' && method === 'PATCH') {
            const body = route.request().postDataJSON() as { ids: number[]; hidden: boolean };
            for (const item of state) if (body.ids.includes(item.id)) item.hidden = body.hidden;
            writeReceived();
            await writeHeld;
            return route.fulfill({ json: { updated_count: body.ids.length, ids: body.ids, hidden: body.hidden } });
        }
        if (url.pathname.startsWith('/api/audio/history/') && method === 'PATCH') {
            const id = Number(url.pathname.split('/').pop());
            const body = route.request().postDataJSON() as { hidden: boolean };
            const found = state.find((item) => item.id === id);
            if (found) found.hidden = body.hidden;
            writeReceived();
            await writeHeld;
            return route.fulfill({ json: { id, hidden: body.hidden } });
        }
        if (['/api/audio/history', '/api/audio/summary', '/api/audio/activity-heatmap'].includes(url.pathname)) {
            await waitIfHeld();
            if (failing) return route.fulfill({ status: 503, json: { detail: 'BirdNET history is unavailable' } });
            const matching = shown();
            if (url.pathname === '/api/audio/history') {
                // Paged as the server pages: a page past the end answers with no rows and the full total.
                const offset = Number(url.searchParams.get('offset') ?? 0);
                return route.fulfill({ json: { items: matching.slice(offset, offset + 25), total: matching.length, limit: 25, offset } });
            }
            if (url.pathname === '/api/audio/summary') {
                return route.fulfill({
                    json: {
                        total: matching.length,
                        species_count: matching.length,
                        source_count: matching.length > 0 ? 1 : 0,
                        top_species: matching.map((item) => ({ species: item.species, count: 1, avg_confidence: item.confidence, max_confidence: item.confidence, last_heard: item.timestamp })),
                        daily_counts: [{ date: '2026-11-23', count: matching.length }],
                        hourly_counts: [],
                        sources: [{ source_name: 'Garden Mic', count: matching.length, last_heard: '2026-11-23T08:05:00Z' }]
                    }
                });
            }
            return route.fulfill({
                json: { window_start: '2026-11-01T00:00:00Z', window_end: '2026-11-23T15:00:00Z', total_count: matching.length, max_cell_count: matching.length, cells: [{ day_of_week: 1, hour: 8, count: matching.length }] }
            });
        }
        if (url.pathname.startsWith('/api/audio/spectrogram/')) return route.fulfill({ status: 404 });
        if (guest && url.pathname === '/api/auth/status') {
            return route.fulfill({ json: {
                auth_required: true, is_authenticated: false, needs_initial_setup: false, public_access_enabled: true,
                birdnet_enabled: true, public_access_show_audio: true, public_access_rate_limit_per_minute: 100
            } });
        }
        if (guest && url.pathname === '/api/events') return route.fulfill({ json: [] });
        if (guest && url.pathname === '/api/events/count') return route.fulfill({ json: { count: 0 } });
        if (guest) return route.fulfill({ json: {} });
        if (url.pathname === '/api/settings' || url.pathname.includes('/species/') && url.pathname.endsWith('/info')) {
            return route.fulfill({ json: {} });
        }
        throw new Error(`Unexpected audio fixture API request: ${route.request().url()}`);
    });
    return {
        hold() { held = new Promise<void>((resolve) => { open = resolve; }); },
        release() { held = null; open(); },
        failReads() { failing = true; },
        hideCall(id) {
            const call = state.find((item) => item.id === id);
            if (call) call.hidden = true;
        },
        holdWrites() {
            let release = () => {};
            const received = new Promise<void>((resolve) => { writeReceived = resolve; });
            writeHeld = new Promise<void>((resolve) => { release = resolve; });
            return { received, release };
        }
    };
}

const log = (page: Page) => page.locator('[data-audio-history-log]');
const rows = (page: Page) => page.locator('[data-audio-history-table] tbody tr');
const callsHeardFigure = (page: Page) => page.locator('[data-audio-standing] > div').nth(1);

async function openPage(page: Page): Promise<Server> {
    const server = await serve(page);
    page.on('pageerror', (error) => { throw error; });
    await page.goto('/browser-tests/audio-charts.html');
    await expect(rows(page)).toHaveCount(3);
    await expect(callsHeardFigure(page)).toContainText('3');
    return server;
}

/** While the new reading is held, nothing of the reading on screen is swapped for loading rows. */
async function expectReadingKept(page: Page): Promise<void> {
    await expect(log(page).locator('.animate-pulse')).toHaveCount(0);
    await expect(page.locator('[data-audio-stat-pending]')).toHaveCount(0);
    await expect(page.locator('[data-audio-history-page]')).not.toHaveAttribute('data-audio-reading', 'loading');
    await expect(log(page)).toHaveAttribute('aria-busy', 'true');
    await expect(page.locator('[data-audio-refreshing]')).toBeVisible();
}

test('hiding one call takes its row away at once and keeps the rest of the log and the figures on screen', async ({ page }) => {
    const server = await openPage(page);
    server.hold();
    await page.locator('[data-audio-visibility-toggle]').nth(1).click();

    await expect(rows(page)).toHaveCount(2);
    await expect(log(page)).not.toContainText('Eurasian Wren');
    await expectReadingKept(page);
    // The figures are the last reading's until the new one is measured.
    await expect(callsHeardFigure(page)).toContainText('3');

    server.release();
    await expect(callsHeardFigure(page)).toContainText('2');
    await expect(log(page)).toHaveAttribute('aria-busy', 'false');
    await expect(page.locator('[data-audio-refreshing]')).toHaveCount(0);
    await expect(rows(page)).toHaveCount(2);
});

test('hiding selected calls and Undo keep the reading on screen while it is read again', async ({ page }) => {
    const server = await openPage(page);
    await page.locator('[data-audio-multiselect-toggle]').click();
    await page.locator('[data-audio-select-row="101"]').check();
    await page.locator('[data-audio-select-row="103"]').check();
    server.hold();
    await page.locator('[data-audio-bulk-visibility]').click();

    await expect(rows(page)).toHaveCount(1);
    await expect(log(page)).toContainText('Eurasian Wren');
    await expectReadingKept(page);
    server.release();
    await expect(callsHeardFigure(page)).toContainText('1');

    // Undo brings the calls back with the new reading; the row on screen stays meanwhile.
    server.hold();
    await page.locator('[data-audio-visibility-undo]').click();
    await expect(rows(page)).toHaveCount(1);
    await expectReadingKept(page);
    server.release();
    await expect(rows(page)).toHaveCount(3);
    await expect(callsHeardFigure(page)).toContainText('3');
});

test('a refresh that fails after a hide keeps the reading, says it is out of date, and leaves the hidden call off', async ({ page }) => {
    const server = await openPage(page);
    server.failReads();
    await page.locator('[data-audio-visibility-toggle]').first().click();

    await expect(page.locator('[data-audio-stale]')).toBeVisible();
    await expect(rows(page)).toHaveCount(2);
    await expect(log(page)).not.toContainText('European Robin');
    await expect(page.locator('[data-audio-read-failed]')).toHaveCount(0);
});

test('another window is a new question, so its loading rows replace the old window\'s', async ({ page }) => {
    const server = await openPage(page);
    server.hold();
    await page.locator('[data-audio-window-bar] [data-segment="7d"]').click();
    await expect(log(page).locator('.animate-pulse').first()).toBeVisible();
    await expect(rows(page)).toHaveCount(0);
    server.release();
    await expect(rows(page)).toHaveCount(3);
});

test('a late restore acknowledgment keeps the restored call in an already refreshed visible list', async ({ page }) => {
    const server = await openPage(page);
    await page.locator('[data-audio-visibility-toggle]').nth(1).click();
    await expect(rows(page)).toHaveCount(2);
    await page.locator('[data-audio-hidden-toggle]').click();
    await expect(rows(page)).toContainText('Eurasian Wren');

    const write = server.holdWrites();
    await page.locator('[data-audio-visibility-toggle]').click();
    await write.received;
    await page.getByRole('button', { name: 'Show visible calls' }).click();
    await expect(rows(page)).toHaveCount(3);
    server.failReads();
    write.release();
    await expect(page.locator('[data-audio-stale]')).toBeVisible();
    await expect(rows(page)).toHaveCount(3);
});

test('guest history clears withdrawn audio immediately and does not revive it if refresh fails', async ({ page }) => {
    await page.addInitScript(() => {
        class FakeEventSource extends EventTarget {
            readyState = 1;
            onopen?: () => void;
            onmessage?: (event: MessageEvent) => void;
            constructor() {
                super();
                Object.assign(window, { emitHistoryNarrowed: () => this.onmessage?.(new MessageEvent('message', {
                    data: JSON.stringify({ type: 'public_history_narrowed' })
                })) });
                queueMicrotask(() => this.onopen?.());
            }
            close() { this.readyState = 2; }
        }
        Object.assign(window, { EventSource: FakeEventSource });
    });
    const server = await serve(page, true);
    await page.goto('/audio');
    await expect(rows(page)).toHaveCount(3);
    const signalName = 'emitHistoryNarrowed';
    await expect.poll(() => page.evaluate((key) => key in window, signalName)).toBe(true);
    await page.clock.pauseAt(new Date(Date.now() + 1000));
    server.hideCall(102);
    server.failReads();
    await page.evaluate((key) => Reflect.get(window, key)(), signalName);

    await expect(rows(page)).toHaveCount(0, { timeout: 2000 });
    await expect(callsHeardFigure(page)).not.toContainText('3');
    await page.clock.runFor(10_000);
    await expect(page.locator('[data-audio-read-failed]')).toBeVisible();
    await expect(rows(page)).toHaveCount(0);
});

async function openPageWithOneCall(page: Page): Promise<Server> {
    const server = await serve(page, false, calls.slice(0, 1));
    page.on('pageerror', (error) => { throw error; });
    await page.goto('/browser-tests/audio-charts.html');
    await expect(rows(page)).toHaveCount(1);
    await expect(callsHeardFigure(page)).toContainText('1');
    return server;
}

const emptyLog = (page: Page) => log(page).locator('[data-audio-history-empty]');

test('hiding the only call on the page says the list is read again, not that no calls match', async ({ page }) => {
    const server = await openPageWithOneCall(page);
    server.hold();
    await page.locator('[data-audio-visibility-toggle]').first().click();

    await expect(rows(page)).toHaveCount(0);
    // The figures above still say one call: the body must not claim none while the list is read again.
    await expect(emptyLog(page)).toHaveText('No calls left on this page. Reading the list again.');
    await expect(log(page)).not.toContainText('No calls match');
    await expect(log(page)).not.toContainText('No calls heard');

    server.release();
    await expect(callsHeardFigure(page)).toContainText('0');
    await expect(emptyLog(page)).not.toContainText('No calls left on this page');
});

test('a failed refresh after hiding the only call on the page does not claim that none match', async ({ page }) => {
    const server = await openPageWithOneCall(page);
    server.failReads();
    await page.locator('[data-audio-visibility-toggle]').first().click();

    await expect(page.locator('[data-audio-stale]')).toBeVisible();
    await expect(emptyLog(page)).toHaveText('No calls left on this page from that reading. Select Retry to read the list again.');
    await expect(log(page)).not.toContainText('No calls match');
    await expect(log(page)).not.toContainText('No calls heard');
});

test('a refresh that finds its page emptied elsewhere opens the last page that still has calls', async ({ page }) => {
    const many = Array.from({ length: 26 }, (_, index) => ({ ...calls[0], id: 1000 + index, birdnet_id: 1000 + index }));
    const server = await serve(page, false, many);
    page.on('pageerror', (error) => { throw error; });
    await page.goto('/browser-tests/audio-charts.html');
    await expect(rows(page)).toHaveCount(25);
    await log(page).getByRole('button', { name: 'Next' }).click();
    await expect(rows(page)).toHaveCount(1);

    // Another tab hides the second page's only call; this page's Refresh asks for a page past the end.
    server.hideCall(1025);
    await log(page).getByRole('button', { name: 'Refresh', exact: true }).click();

    await expect(callsHeardFigure(page)).toContainText('25');
    await expect(rows(page)).toHaveCount(25);
    await expect(log(page)).toContainText('Showing 1-25 of 25');
    await expect(log(page)).not.toContainText('No calls match');
    await expect(log(page)).not.toContainText('No calls left on this page');
});

test('the next page is read as of the reading it belongs to, so a call heard since repeats no row', async ({ page }) => {
    const many = Array.from({ length: 26 }, (_, index) => ({ ...calls[0], id: 1000 + index, birdnet_id: 1000 + index }));
    await serve(page, false, many);
    const ends: (string | null)[] = [];
    page.on('request', (request) => {
        const url = new URL(request.url());
        if (url.pathname === '/api/audio/history') ends.push(url.searchParams.get('end_date'));
    });
    await page.goto('/browser-tests/audio-charts.html');
    await expect(rows(page)).toHaveCount(25);
    const first = ends.at(-1);
    expect(first).toContain('T');
    await log(page).getByRole('button', { name: 'Next' }).click();
    await expect(rows(page)).toHaveCount(1);
    expect(ends.at(-1)).toBe(first);
    // Refresh asks about now again.
    const asked = ends.length;
    await log(page).getByRole('button', { name: 'Refresh', exact: true }).click();
    await expect.poll(() => ends.length).toBeGreaterThan(asked);
    expect(ends.at(-1)).not.toBe(first);
});

test('a filter that matches nothing still says that no calls match', async ({ page }) => {
    const server = await openPageWithOneCall(page);
    server.hideCall(101);
    await log(page).getByRole('button', { name: 'Refresh', exact: true }).click();

    await expect(callsHeardFigure(page)).toContainText('0');
    await expect(emptyLog(page)).toBeVisible();
    await expect(emptyLog(page)).not.toContainText('No calls left on this page');
});
