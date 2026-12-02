import { test, expect, type Page, type Route } from '@playwright/test';

// Feeder refills on the Leaderboard timeline (#946): markers for the owner, a dialog to record one,
// delete and record again, and nothing at all when the server says the viewer is a guest. After
// every write the page reads the timeline again and shows only what that answer carries.
const start = '2026-09-01T00:00:00Z';
const points = Array.from({ length: 7 }, (_, index) => ({
    bucket_start: `2026-09-${String(index + 1).padStart(2, '0')}T00:00:00Z`,
    label: `${index + 1} Sep`,
    count: [3, 5, 9, 7, 12, 8, 10][index],
    unique_species: 3
}));
const species = ['Robin', 'Dunnock', 'Wren'].map((name, index) => ({
    species: name, common_name: name, scientific_name: name,
    window_count: 22 - index * 4, window_prev_count: 20, window_delta: 2, window_percent: 10,
    window_avg_confidence: 0.87, window_camera_count: 1, window_first_seen: start, window_last_seen: '2026-09-08T00:00:00Z'
}));

type Refill = { id: number; refilled_at: string; camera_name: string | null; note: string | null };
const robinRefill: Refill = { id: 11, refilled_at: '2026-09-03T08:30:00Z', camera_name: 'birdcam', note: 'Sunflower <b>hearts</b>' };
const laterRefill: Refill = { id: 12, refilled_at: '2026-09-06T17:00:00Z', camera_name: null, note: null };

/** A small stand-in for the server: what it has saved, and how the next answers behave. */
class Server {
    saved: Refill[];
    windowStart = start;
    windowEnd = '2026-09-08T00:00:00Z';
    bucket = 'day';
    points: Array<{ bucket_start: string; label: string; count: number; unique_species: number }> = points;
    /** The timeline carries refills (an owner) or null (a guest). */
    owner = true;
    /** The ranked species; none is an empty window, as on an early Today. */
    species: unknown[] = species;
    total = 54;
    /** What the server says a refill may name: Settings' chosen cameras, or Frigate's when none are chosen. */
    cameraList: { cameras: string[]; source: 'chosen' | 'frigate' | 'frigate_unreadable' } = { cameras: ['birdcam'], source: 'chosen' };
    cameraReads = 0;
    /** What the timeline carried at first, when that differs from what is saved. */
    firstTimeline: Refill[] | null = null;
    postOutcome: 'recorded' | 'within_cooldown' | 'same_event' | 'lost' = 'recorded';
    failNextTimeline = false;
    holdTimeline: Promise<void> | null = null;
    sent: Array<{ method: string; path: string; body: unknown }> = [];
    timelineReads = 0;
    private nextId = 40;

    constructor(saved: Refill[]) {
        this.saved = [...saved];
    }

    private timeline(url: URL) {
        const visible = this.timelineReads === 1 && this.firstTimeline ? this.firstTimeline : this.saved;
        const inWindow = visible.filter((refill) => refill.refilled_at >= this.windowStart && refill.refilled_at <= this.windowEnd)
            .sort((a, b) => a.refilled_at.localeCompare(b.refilled_at));
        const latest = [...visible].sort((a, b) => b.refilled_at.localeCompare(a.refilled_at))[0] ?? null;
        return {
            span: url.searchParams.get('span') ?? 'month', bucket: this.bucket, points: this.points, total_count: this.total,
            window_start: this.windowStart, window_end: this.windowEnd,
            refills: this.owner ? inWindow : null, latest_refill: this.owner ? latest : null
        };
    }

    async handle(route: Route): Promise<void> {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;
        if (path === '/api/refills/cameras' && request.method() === 'GET') {
            this.cameraReads += 1;
            await route.fulfill({ json: this.cameraList });
        } else if (path.startsWith('/api/refills')) {
            this.sent.push({ method: request.method(), path, body: request.postDataJSON() });
            if (request.method() === 'POST') {
                const body = request.postDataJSON() as Refill;
                if (this.postOutcome === 'recorded' || this.postOutcome === 'lost') {
                    this.saved.push({ id: this.nextId++, refilled_at: body.refilled_at, camera_name: body.camera_name, note: body.note });
                }
                // The server stored it, then the connection went before the answer arrived.
                if (this.postOutcome === 'lost') return route.abort('connectionreset');
                const refill = this.postOutcome === 'recorded' ? this.saved.at(-1) : this.saved[0];
                await route.fulfill({ status: this.postOutcome === 'recorded' ? 201 : 200, json: { outcome: this.postOutcome, refill: { ...refill, source: 'manual', source_event_id: null, created_at: refill?.refilled_at } } });
            } else if (request.method() === 'DELETE') {
                const id = Number(path.split('/').pop());
                this.saved = this.saved.filter((refill) => refill.id !== id);
                await route.fulfill({ json: { id, deleted: true } });
            } else {
                throw new Error(`The page asked for ${request.url()}; refills come with the timeline`);
            }
        } else if (path === '/api/stats/detections/timeline') {
            this.timelineReads += 1;
            if (this.holdTimeline && this.timelineReads > 1) await this.holdTimeline;
            if (this.failNextTimeline && this.timelineReads > 1) {
                this.failNextTimeline = false;
                return route.fulfill({ status: 503, json: { detail: 'busy' } });
            }
            await route.fulfill({ json: this.timeline(url) });
        } else if (path === '/api/leaderboard/species') {
            await route.fulfill({ json: { span: url.searchParams.get('span') ?? 'month', species: this.species, window_start: this.windowStart, window_end: this.windowEnd } });
        } else if (path === '/api/leaderboard/portraits') {
            await route.fulfill({ json: { span: 'month', portraits: [] } });
        } else if (path === '/api/stats/detections/activity-heatmap') {
            await route.fulfill({ json: { span: url.searchParams.get('span') ?? 'month', window_start: this.windowStart, window_end: this.windowEnd, total_count: this.total, max_cell_count: 12, cells: [] } });
        } else if (path === '/api/leaderboard/analysis') {
            await route.fulfill({ status: 204 });
        } else if (path === '/api/events') {
            await route.fulfill({ json: [] });
        } else if (path.includes('/species/') && path.endsWith('/info')) {
            await route.fulfill({ json: {} });
        } else {
            throw new Error(`Unexpected refill fixture API request: ${request.url()}`);
        }
    }
}

async function openLeaderboard(page: Page, server: Server, query = ''): Promise<void> {
    await page.route(url => url.pathname.startsWith('/api/'), route => server.handle(route));
    await page.goto(`/browser-tests/species-charts.html${query}`);
    await expect(page.locator('canvas[aria-label^="Captures over time"]')).toBeVisible();
}

const trend = (page: Page) => page.locator('canvas[aria-label^="Captures over time"]');
const chartPlugins = (page: Page) => trend(page).evaluate(node => {
    const chart = (node as HTMLCanvasElement & { __chartjs?: { config: { plugins: Array<{ id: string }> } } }).__chartjs;
    return chart?.config.plugins.map(plugin => plugin.id) ?? [];
});
const refillBlock = (page: Page) => page.locator('[data-leaderboard-refills]');
const lastLine = (page: Page) => page.locator('[data-leaderboard-last-refill]');
const status = (page: Page) => page.locator('[data-leaderboard-refill-status]');

test('the owner sees each refill marked, named in a key, listed with its time and in the chart table', async ({ page }) => {
    await openLeaderboard(page, new Server([robinRefill, laterRefill]));
    await expect.poll(() => chartPlugins(page)).toContain('leaderboardRefills');
    await expect(lastLine(page)).toContainText('Last refilled');
    await expect(page.locator('[data-leaderboard-refill-key]')).toHaveText('Refill (dashed line). Exact times are in the table.');
    await expect(page.getByText('2 refills marked', { exact: false })).toBeVisible();

    await refillBlock(page).getByText('2 refills in this window').click();
    const rows = refillBlock(page).locator('[data-leaderboard-refill-row]');
    await expect(rows).toHaveCount(2);
    // The note is shown as text, never as markup.
    await expect(rows.nth(1)).toContainText('Sunflower <b>hearts</b>');
    // Each delete names its refill by time and camera, or the lack of one.
    await expect(rows.nth(0).getByRole('button')).toHaveAccessibleName(/^Delete the refill at .*18:00 \(no camera\)$/);
    await expect(rows.nth(1).getByRole('button')).toHaveAccessibleName(/^Delete the refill at .*09:30 \(birdcam\)$/);

    const figure = page.locator('figure', { has: page.getByRole('heading', { name: 'Captures over time' }) });
    await figure.getByText('Show the data as a table').click();
    const table = figure.locator('table');
    await expect(table.getByRole('columnheader', { name: 'Refills' })).toBeVisible();
    await expect(table.getByRole('row', { name: /3 Sep/ })).toContainText('09:30 (birdcam)');
    await expect(table.getByRole('row', { name: /6 Sep/ })).toContainText('18:00');
});

test('a refill in a last bucket still filling is drawn at its place across that whole bucket', async ({ page }) => {
    // At 00:20 the only bucket is the hour from midnight (23:00Z in summer time); a 00:10 refill sits
    // a sixth of the way across it. Measuring by the 20 minutes elapsed would put it halfway.
    const server = new Server([{ id: 13, refilled_at: '2026-09-07T23:10:00Z', camera_name: null, note: null }]);
    server.bucket = 'hour';
    server.windowStart = '2026-09-07T23:00:00Z';
    server.windowEnd = '2026-09-07T23:20:00Z';
    server.points = [{ bucket_start: '2026-09-07T23:00:00Z', label: '00:00', count: 4, unique_species: 2 }];
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await openLeaderboard(page, server);
    await expect.poll(() => chartPlugins(page)).toContain('leaderboardRefills');
    const inkAt = (fraction: number) => trend(page).evaluate((node, fraction) => {
        const canvas = node as HTMLCanvasElement & { __chartjs?: { scales: { x: { getPixelForValue(index: number): number } }; chartArea: { top: number; left: number; width: number } } };
        const chart = canvas.__chartjs;
        const context = canvas.getContext('2d');
        if (!chart || !context) return null;
        // One bucket fills the plot, as the marker plugin measures it.
        const gap = chart.chartArea.width;
        const at = chart.scales.x.getPixelForValue(0) - gap / 2 + fraction * gap;
        const ratio = canvas.width / canvas.getBoundingClientRect().width;
        // Read a strip down the plot: the dashed line leaves gaps, so any marked pixel counts.
        const pixels = context.getImageData(Math.round(at * ratio), Math.round((chart.chartArea.top + 12) * ratio), 1, Math.round(30 * ratio)).data;
        // Pixels in the marker's ink, the page's strongest text colour, in either theme.
        const ink = getComputedStyle(document.documentElement).getPropertyValue('--ink-strong').trim().split(/\s+/).map(Number);
        let marked = 0;
        for (let index = 0; index < pixels.length; index += 4) {
            const near = [0, 1, 2].every((channel) => Math.abs(pixels[index + channel] - ink[channel]) < 40);
            if (pixels[index + 3] > 200 && near) marked += 1;
        }
        return marked;
    }, fraction);
    await expect.poll(() => inkAt(1 / 6)).toBeGreaterThan(0);
    expect(await inkAt(0.5)).toBe(0);
});

test('recording a refill by keyboard preselects the only camera and shows what the server then reads', async ({ page }) => {
    const server = new Server([]);
    await openLeaderboard(page, server);
    await expect(lastLine(page)).toHaveText(/No refill recorded yet/);
    await expect(page.locator('[data-leaderboard-refill-key]')).toHaveCount(0);

    const open = page.getByRole('button', { name: 'Record a refill' });
    await open.focus();
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Record a refill' });
    await expect(dialog.getByLabel('Filled at')).toBeFocused();
    await expect(dialog.getByLabel('Camera')).toHaveValue('birdcam');

    // Escape closes it without recording and hands focus back to the button that opened it.
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(open).toBeFocused();

    await page.keyboard.press('Enter');
    await dialog.getByLabel('Filled at').fill('2026-09-05T07:15');
    await dialog.getByLabel('Note (optional)').fill('Suet and seed');
    await dialog.getByRole('button', { name: 'Record refill' }).click();
    await expect(dialog).toHaveCount(0);

    expect(server.sent.filter(entry => entry.method === 'POST').map(entry => entry.body)).toEqual([
        { refilled_at: '2026-09-05T06:15:00.000Z', camera_name: 'birdcam', note: 'Suet and seed', source: 'manual' }
    ]);
    await expect(status(page)).toContainText('Refill recorded for');
    await expect(lastLine(page)).toContainText('(birdcam)');
    await expect(page.getByText('1 refill in this window')).toBeVisible();
    expect(server.timelineReads).toBe(2);
});

test('a refill recorded at the default time after the minute turns is marked, not called outside the window', async ({ page }) => {
    await page.clock.setFixedTime(new Date('2026-09-07T21:59:30Z'));
    const server = new Server([]);
    server.windowEnd = '2026-09-07T21:59:30Z';
    await openLeaderboard(page, server);
    // The page stays open past the minute; the next read of the window ends later.
    await page.clock.setFixedTime(new Date('2026-09-07T22:01:10.250Z'));
    server.windowEnd = '2026-09-07T22:01:12Z';
    await page.getByRole('button', { name: 'Record a refill' }).click();
    await page.getByRole('dialog', { name: 'Record a refill' }).getByRole('button', { name: 'Record refill' }).click();

    // The untouched default keeps its exact instant, not the minute the field shows.
    expect(server.sent.find(entry => entry.method === 'POST')?.body).toMatchObject({ refilled_at: '2026-09-07T22:01:10.250Z' });
    await expect(status(page)).toHaveText(/^Refill recorded for/);
    await expect(status(page)).not.toContainText('outside');
    await expect(page.getByText('1 refill marked', { exact: false })).toBeVisible();
});

for (const outcome of ['within_cooldown', 'same_event'] as const) {
    test(`a ${outcome} repeat says nothing new was added and shows the saved refill from a stale start`, async ({ page }) => {
        const server = new Server([robinRefill]);
        // The page was read before the refill was saved elsewhere.
        server.firstTimeline = [];
        server.postOutcome = outcome;
        await openLeaderboard(page, server);
        await expect(lastLine(page)).toHaveText(/No refill recorded yet/);
        await page.getByRole('button', { name: 'Record a refill' }).click();
        await page.getByRole('dialog', { name: 'Record a refill' }).getByRole('button', { name: 'Record refill' }).click();
        await expect(status(page)).toContainText('so nothing new was added');
        await expect(lastLine(page)).toContainText('(birdcam)');
        await expect(page.getByText('1 refill in this window')).toBeVisible();
    });
}

test('a lost answer to a record says it was not confirmed and shows what the server saved', async ({ page }) => {
    // Now is inside the chart's window, so the refill the server kept is one of this chart's.
    await page.clock.setFixedTime(new Date('2026-09-07T10:00:00Z'));
    const server = new Server([]);
    server.postOutcome = 'lost';
    await openLeaderboard(page, server);
    await page.getByRole('button', { name: 'Record a refill' }).click();
    await page.getByRole('dialog', { name: 'Record a refill' }).getByRole('button', { name: 'Record refill' }).click();
    await expect(page.getByRole('dialog', { name: 'Record a refill' })).toHaveCount(0);
    await expect(status(page)).toHaveText('YA-WAMF did not confirm the refill. The list shows what is saved; record it again only if it is missing.');
    await expect(page.getByText('1 refill in this window')).toBeVisible();
});

test('with several cameras the dialog starts on no camera, and a future time is refused before anything is sent', async ({ page }) => {
    const server = new Server([]);
    server.cameraList = { cameras: ['birdcam', 'patiocam'], source: 'chosen' };
    await openLeaderboard(page, server);
    await page.getByRole('button', { name: 'Record a refill' }).click();
    const dialog = page.getByRole('dialog', { name: 'Record a refill' });
    await expect(dialog.getByLabel('Camera')).toHaveValue('');
    await expect(dialog.getByLabel('Camera').locator('option')).toHaveText(['No camera', 'birdcam', 'patiocam']);
    await dialog.getByLabel('Filled at').fill('2099-01-01T08:00');
    await dialog.getByRole('button', { name: 'Record refill' }).click();
    await expect(dialog.getByRole('alert')).toContainText('That time is in the future');
    await expect(dialog.getByLabel('Filled at')).toBeFocused();
    expect(server.sent).toEqual([]);
});

test('deleting a refill asks first, says it is permanent, and shows what the server then reads', async ({ page }) => {
    const server = new Server([robinRefill, laterRefill]);
    await openLeaderboard(page, server);
    await refillBlock(page).getByText('2 refills in this window').click();
    await refillBlock(page).getByRole('button', { name: /^Delete the refill at/ }).first().click();
    const question = page.getByRole('alertdialog', { name: 'Delete this refill?' });
    await expect(question).toContainText('removed for good');
    await question.getByRole('button', { name: 'Delete refill' }).click();

    await expect(refillBlock(page).locator('[data-leaderboard-refill-row]')).toHaveCount(1);
    expect(server.sent.map(entry => `${entry.method} ${entry.path}`)).toEqual(['DELETE /api/refills/12']);
    await expect(lastLine(page)).toContainText('(birdcam)');
    await expect(page.getByText('1 refill marked', { exact: false })).toBeVisible();
});

test('the refill actions wait while the read after a delete is held, so a stale answer cannot return', async ({ page }) => {
    const server = new Server([robinRefill, laterRefill]);
    await openLeaderboard(page, server);
    await refillBlock(page).getByText('2 refills in this window').click();
    let release = () => {};
    server.holdTimeline = new Promise<void>((resolve) => (release = resolve));
    const deletes = refillBlock(page).getByRole('button', { name: /^Delete the refill at/ });
    await deletes.first().click();
    await page.getByRole('alertdialog', { name: 'Delete this refill?' }).getByRole('button', { name: 'Delete refill' }).click();

    // While the read is held, nothing else can be written.
    await expect(deletes.nth(1)).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Record a refill' })).toBeDisabled();
    server.holdTimeline = null;
    release();

    await expect(deletes).toHaveCount(1);
    await expect(deletes.first()).toBeEnabled();
    await deletes.first().click();
    await page.getByRole('alertdialog', { name: 'Delete this refill?' }).getByRole('button', { name: 'Delete refill' }).click();
    await expect(lastLine(page)).toHaveText(/No refill recorded yet/);
    await expect(refillBlock(page).locator('[data-leaderboard-refill-row]')).toHaveCount(0);
    expect(server.sent.map(entry => `${entry.method} ${entry.path}`)).toEqual(['DELETE /api/refills/12', 'DELETE /api/refills/11']);
});

test('a page refresh asked for before a write lands cannot take the new marker away', async ({ page }) => {
    const server = new Server([]);
    let releasePost = () => {};
    const postHeld = new Promise<void>((resolve) => (releasePost = resolve));
    let releaseHeatmap = () => {};
    const heatmapHeldUntil = new Promise<void>((resolve) => (releaseHeatmap = resolve));
    let postStarted = false;
    let holdHeatmap = false;
    let heatmapHeld = false;
    const handle = server.handle.bind(server);
    server.handle = async (route) => {
        const path = new URL(route.request().url()).pathname;
        if (path === '/api/refills' && route.request().method() === 'POST') {
            postStarted = true;
            await postHeld;
        }
        if (path === '/api/stats/detections/activity-heatmap' && holdHeatmap) {
            heatmapHeld = true;
            await heatmapHeldUntil;
        }
        await handle(route);
    };
    await openLeaderboard(page, server);
    await page.getByRole('button', { name: 'Record a refill' }).click();
    await page.getByLabel('Filled at').fill('2026-09-05T07:15');
    await page.getByRole('button', { name: 'Record refill', exact: true }).click();
    await expect.poll(() => postStarted).toBe(true);

    // The page refresh reads the timeline before the refill is saved, then waits on its heatmap.
    holdHeatmap = true;
    const refreshed = page.evaluate(async () => {
        const modulePath = '/src/lib/stores/page_refresh_action.svelte.ts';
        const { pageRefreshAction } = await import(modulePath);
        await pageRefreshAction.run();
    });
    await expect.poll(() => heatmapHeld).toBe(true);
    expect(server.timelineReads).toBe(2);
    releasePost();
    await expect(page.locator('[data-leaderboard-refill-key]')).toBeVisible();

    // The refresh lands last with its older timeline; the refills are read once more after it.
    releaseHeatmap();
    await refreshed;
    await expect.poll(() => server.timelineReads).toBe(4);
    await expect(page.locator('[data-leaderboard-refill-key]')).toBeVisible();
    await expect(page.getByText('1 refill in this window')).toBeVisible();
    expect(server.saved).toHaveLength(1);
});

test.describe('when midnight is skipped in Havana', () => {
    test.use({ timezoneId: 'America/Havana' });

    test('noon on the last full day before the change is drawn halfway across that day', async ({ page }) => {
        // 8 March has no midnight, so the server starts it at 05:00Z; 7 March lasts 24 hours, not 23.
        const server = new Server([{ id: 13, refilled_at: '2026-03-07T17:00:00Z', camera_name: null, note: null }]);
        server.windowStart = '2026-03-06T05:00:00Z';
        server.windowEnd = '2026-03-08T04:30:00Z';
        server.points = [
            { bucket_start: '2026-03-06T05:00:00Z', label: '6 Mar', count: 4, unique_species: 2 },
            { bucket_start: '2026-03-07T05:00:00Z', label: '7 Mar', count: 1, unique_species: 1 }
        ];
        await page.emulateMedia({ reducedMotion: 'reduce' });
        await openLeaderboard(page, server);
        await expect.poll(() => chartPlugins(page)).toContain('leaderboardRefills');
        const inkAt = (fraction: number) => trend(page).evaluate((node, fraction) => {
            const canvas = node as HTMLCanvasElement & { __chartjs?: { scales: { x: { getPixelForValue(index: number): number } }; chartArea: { top: number } } };
            const chart = canvas.__chartjs;
            const context = canvas.getContext('2d');
            if (!chart || !context) return null;
            const center = chart.scales.x.getPixelForValue(1);
            const gap = center - chart.scales.x.getPixelForValue(0);
            const at = center - gap / 2 + fraction * gap;
            const ratio = canvas.width / canvas.getBoundingClientRect().width;
            const pixels = context.getImageData(Math.round(at * ratio), Math.round((chart.chartArea.top + 12) * ratio), 1, Math.round(30 * ratio)).data;
            const ink = getComputedStyle(document.documentElement).getPropertyValue('--ink-strong').trim().split(/\s+/).map(Number);
            let marked = 0;
            for (let index = 0; index < pixels.length; index += 4) {
                const near = [0, 1, 2].every((channel) => Math.abs(pixels[index + channel] - ink[channel]) < 40);
                if (pixels[index + 3] > 200 && near) marked += 1;
            }
            return marked;
        }, fraction);
        await expect.poll(() => inkAt(0.5)).toBeGreaterThan(0);
        expect(await inkAt(12 / 23)).toBe(0);
    });
});

test('a failed read after a delete hides the refills until they are read again', async ({ page }) => {
    const server = new Server([robinRefill, laterRefill]);
    server.failNextTimeline = true;
    await openLeaderboard(page, server);
    await refillBlock(page).getByText('2 refills in this window').click();
    await refillBlock(page).getByRole('button', { name: /^Delete the refill at/ }).first().click();
    await page.getByRole('alertdialog', { name: 'Delete this refill?' }).getByRole('button', { name: 'Delete refill' }).click();

    await expect(lastLine(page)).toHaveText(/could not be read again/);
    await expect(refillBlock(page).locator('[data-leaderboard-refill-row]')).toHaveCount(0);
    await expect(page.locator('[data-leaderboard-refill-key]')).toHaveCount(0);
    await page.getByRole('button', { name: 'Read refills again' }).click();
    await expect(lastLine(page)).toContainText('(birdcam)');
    await expect(page.getByText('1 refill marked', { exact: false })).toBeVisible();
});

test('an owner page whose timeline carries no refill list shows no refill and asks for none', async ({ page }) => {
    // The auth store says owner, but the server answered as it does a guest.
    const server = new Server([robinRefill]);
    server.owner = false;
    await openLeaderboard(page, server);
    await expect.poll(() => chartPlugins(page)).toContain('leaderboardRainBands');
    await expect(refillBlock(page)).toHaveCount(0);
    await expect(page.locator('[data-leaderboard-refill-key]')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Record a refill' })).toHaveCount(0);
    expect(server.sent).toEqual([]);
});

test('a guest sees no refill, no button and makes no refill request', async ({ page }) => {
    const server = new Server([robinRefill]);
    server.owner = false;
    await openLeaderboard(page, server, '?guest');
    await expect.poll(() => chartPlugins(page)).toContain('leaderboardRainBands');
    await expect(refillBlock(page)).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Record a refill' })).toHaveCount(0);
    expect(server.sent).toEqual([]);
});

/** An early Today in London (BST): midnight is 23:00Z, and no visit has come by 07:30. */
function emptyToday(server: Server): void {
    server.species = [];
    server.total = 0;
    server.bucket = 'hour';
    server.windowStart = '2026-09-06T23:00:00Z';
    server.windowEnd = '2026-09-07T06:31:00Z';
    server.points = Array.from({ length: 8 }, (_, index) => ({
        bucket_start: new Date(Date.parse('2026-09-06T23:00:00Z') + index * 3_600_000).toISOString().replace('.000Z', 'Z'),
        label: `${String(index).padStart(2, '0')}:00`,
        count: 0,
        unique_species: 0
    }));
}

test('an empty Today still says no visits have come, offers the refill, and marks it once saved (#1174)', async ({ page }) => {
    await page.clock.setFixedTime(new Date('2026-09-07T06:30:00Z'));
    const server = new Server([]);
    emptyToday(server);
    await openLeaderboard(page, server, '?span=today');
    await expect(page.getByRole('heading', { name: 'No visits yet today' })).toBeVisible();
    await expect(lastLine(page)).toHaveText(/No refill recorded yet/);
    // The empty chart counts in whole captures, not "0 0 1 1".
    const valueTicks = () => trend(page).evaluate(node => (node as HTMLCanvasElement & { __chartjs?: { scales: { y: { ticks: Array<{ value: number }> } } } }).__chartjs?.scales.y.ticks.map(tick => tick.value) ?? []);
    await expect.poll(valueTicks).toEqual([0, 1]);

    await page.getByRole('button', { name: 'Record a refill' }).click();
    const dialog = page.getByRole('dialog', { name: 'Record a refill' });
    await expect(dialog.getByLabel('Camera')).toHaveValue('birdcam');
    await dialog.getByRole('button', { name: 'Record refill' }).click();
    await expect(dialog).toHaveCount(0);

    expect(server.sent.filter(entry => entry.method === 'POST').map(entry => entry.body)).toEqual([
        { refilled_at: '2026-09-07T06:30:00.000Z', camera_name: 'birdcam', note: null, source: 'manual' }
    ]);
    await expect(status(page)).toHaveText(/^Refill recorded for/);
    await expect.poll(() => chartPlugins(page)).toContain('leaderboardRefills');
    await expect(page.locator('[data-leaderboard-refill-key]')).toBeVisible();
    await expect(page.getByText('1 refill marked', { exact: false })).toBeVisible();
    // The day is still honest about its visits.
    await expect(page.getByRole('heading', { name: 'No visits yet today' })).toBeVisible();
});

test('a guest on an empty Today sees the empty day and no refill', async ({ page }) => {
    const server = new Server([robinRefill]);
    emptyToday(server);
    server.owner = false;
    await page.route(url => url.pathname.startsWith('/api/'), route => server.handle(route));
    await page.goto('/browser-tests/species-charts.html?guest&span=today');
    await expect(page.getByRole('heading', { name: 'No visits yet today' })).toBeVisible();
    // A guest's empty day draws no chart either: there is no refill to mark.
    await expect(trend(page)).toHaveCount(0);
    await expect(refillBlock(page)).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Record a refill' })).toHaveCount(0);
    expect(server.sent).toEqual([]);
});

test('with every Frigate camera watched and none chosen, the dialog offers Frigate\'s camera and records it (#1174)', async ({ page }) => {
    const server = new Server([]);
    server.cameraList = { cameras: ['birdcam'], source: 'frigate' };
    await openLeaderboard(page, server);
    await page.getByRole('button', { name: 'Record a refill' }).click();
    const dialog = page.getByRole('dialog', { name: 'Record a refill' });
    await expect(dialog.getByLabel('Camera')).toHaveValue('birdcam');
    await expect(dialog.getByLabel('Camera').locator('option')).toHaveText(['No camera', 'birdcam']);
    await expect(dialog.getByLabel('Camera')).toHaveAccessibleDescription(/^The camera that watches this feeder/);
    await dialog.getByRole('button', { name: 'Record refill' }).click();
    expect(server.sent.find(entry => entry.method === 'POST')?.body).toMatchObject({ camera_name: 'birdcam' });
    expect(server.cameraReads).toBe(1);
});

test('when Frigate\'s camera list cannot be read, the dialog says why only No camera is offered', async ({ page }) => {
    const server = new Server([]);
    server.cameraList = { cameras: [], source: 'frigate_unreadable' };
    await openLeaderboard(page, server);
    await page.getByRole('button', { name: 'Record a refill' }).click();
    const dialog = page.getByRole('dialog', { name: 'Record a refill' });
    const camera = dialog.getByLabel('Camera');
    await expect(camera).toHaveAccessibleDescription(/could not read the camera list from Frigate, so only No camera can be chosen/);
    await expect(camera.locator('option')).toHaveText(['No camera']);
    await dialog.getByRole('button', { name: 'Record refill' }).click();
    expect(server.sent.find(entry => entry.method === 'POST')?.body).toMatchObject({ camera_name: null });
});
