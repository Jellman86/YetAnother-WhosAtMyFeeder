import { test, expect, type Page } from '@playwright/test';

// Feeder refills on the Leaderboard timeline (#946): markers for the owner, a dialog to record one,
// delete and record again, and nothing at all for a guest.
const start = '2026-09-01T00:00:00Z';
const end = '2026-09-08T00:00:00Z';
const points = Array.from({ length: 7 }, (_, index) => ({
    bucket_start: `2026-09-${String(index + 1).padStart(2, '0')}T00:00:00Z`,
    label: `${index + 1} Sep`,
    count: [3, 5, 9, 7, 12, 8, 10][index],
    unique_species: 3
}));
const species = ['Robin', 'Dunnock', 'Wren'].map((name, index) => ({
    species: name, common_name: name, scientific_name: name,
    window_count: 22 - index * 4, window_prev_count: 20, window_delta: 2, window_percent: 10,
    window_avg_confidence: 0.87, window_camera_count: 1, window_first_seen: start, window_last_seen: end
}));
const stored = [
    { id: 11, refilled_at: '2026-09-03T08:30:00Z', camera_name: 'birdcam', note: 'Sunflower <b>hearts</b>' },
    { id: 12, refilled_at: '2026-09-06T17:00:00Z', camera_name: null, note: null }
];

type Fixture = { refills: typeof stored | null; latest: (typeof stored)[number] | null };
type Sent = { method: string; path: string; body: unknown };

async function openLeaderboard(page: Page, fixture: Fixture, query = ''): Promise<Sent[]> {
    const sent: Sent[] = [];
    let nextId = 40;
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;
        if (path.startsWith('/api/refills')) {
            sent.push({ method: request.method(), path, body: request.postDataJSON() });
            if (request.method() === 'POST') {
                const body = request.postDataJSON() as { refilled_at: string; camera_name: string | null; note: string | null };
                const refill = { id: nextId++, refilled_at: body.refilled_at, camera_name: body.camera_name, note: body.note, source: 'manual', source_event_id: null, created_at: body.refilled_at };
                await route.fulfill({ status: 201, json: { outcome: 'recorded', refill } });
            } else if (request.method() === 'DELETE') {
                await route.fulfill({ json: { id: Number(path.split('/').pop()), deleted: true } });
            } else {
                await route.fulfill({ json: { items: [], total: 0, limit: 1, offset: 0, start, end, latest: { ...stored[0], source: 'manual', source_event_id: null, created_at: stored[0].refilled_at } } });
            }
        } else if (path === '/api/leaderboard/species') {
            await route.fulfill({ json: { span: 'month', species, window_start: start, window_end: end } });
        } else if (path === '/api/leaderboard/portraits') {
            await route.fulfill({ json: { span: 'month', portraits: [] } });
        } else if (path === '/api/stats/detections/timeline') {
            await route.fulfill({ json: {
                span: url.searchParams.get('span') ?? 'month', bucket: 'day', points, total_count: 54,
                window_start: start, window_end: end, refills: fixture.refills, latest_refill: fixture.latest
            } });
        } else if (path === '/api/stats/detections/activity-heatmap') {
            await route.fulfill({ json: { span: 'month', window_start: start, window_end: end, total_count: 54, max_cell_count: 12, cells: [] } });
        } else if (path === '/api/leaderboard/analysis') {
            await route.fulfill({ status: 204 });
        } else if (path === '/api/events') {
            await route.fulfill({ json: [] });
        } else if (path.includes('/species/') && path.endsWith('/info')) {
            await route.fulfill({ json: {} });
        } else {
            throw new Error(`Unexpected refill fixture API request: ${request.url()}`);
        }
    });
    await page.goto(`/browser-tests/species-charts.html${query}`);
    await expect(page.locator('canvas[aria-label^="Captures over time"]')).toBeVisible();
    return sent;
}

const chartPlugins = (page: Page) => page.locator('canvas[aria-label^="Captures over time"]').evaluate(node => {
    const chart = (node as HTMLCanvasElement & { __chartjs?: { config: { plugins: Array<{ id: string }> } } }).__chartjs;
    return chart?.config.plugins.map(plugin => plugin.id) ?? [];
});

test('the owner sees each refill marked, named in a key, listed with its time and in the chart table', async ({ page }) => {
    await openLeaderboard(page, { refills: stored, latest: stored[1] }, '?cameras=birdcam');
    await expect.poll(() => chartPlugins(page)).toContain('leaderboardRefills');
    const refills = page.locator('[data-leaderboard-refills]');
    await expect(refills.locator('[data-leaderboard-last-refill]')).toContainText('Last refilled');
    await expect(page.locator('[data-leaderboard-refill-key]')).toContainText('Refill: a dashed line with a triangle');
    await expect(page.getByText('2 refills marked', { exact: false })).toBeVisible();

    await refills.getByText('2 refills in this window').click();
    const rows = refills.locator('[data-leaderboard-refill-row]');
    await expect(rows).toHaveCount(2);
    // The note is shown as text, never as markup.
    await expect(rows.nth(1)).toContainText('Sunflower <b>hearts</b>');
    await expect(rows.nth(1)).toContainText('birdcam');

    const figure = page.locator('figure', { has: page.getByRole('heading', { name: 'Captures over time' }) });
    await figure.getByText('Show the data as a table').click();
    const table = figure.locator('table');
    await expect(table.getByRole('columnheader', { name: 'Refills' })).toBeVisible();
    await expect(table.getByRole('row', { name: /3 Sep/ })).toContainText('09:30 (birdcam)');
    await expect(table.getByRole('row', { name: /6 Sep/ })).toContainText('18:00');
});

test('recording a refill by keyboard preselects the only camera and marks it at once', async ({ page }) => {
    const sent = await openLeaderboard(page, { refills: [], latest: null }, '?cameras=birdcam');
    await expect(page.locator('[data-leaderboard-last-refill]')).toHaveText(/No refill recorded yet/);
    await expect(page.locator('[data-leaderboard-refill-key]')).toHaveCount(0);

    const open = page.getByRole('button', { name: 'Record a refill' });
    await open.focus();
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Record a refill' });
    await expect(dialog).toBeVisible();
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

    const posts = sent.filter(entry => entry.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0].body).toEqual({ refilled_at: '2026-09-05T06:15:00.000Z', camera_name: 'birdcam', note: 'Suet and seed', source: 'manual' });
    await expect(page.locator('[data-leaderboard-refill-status]')).toContainText('Refill recorded for');
    await expect(page.locator('[data-leaderboard-last-refill]')).toContainText('(birdcam)');
    await expect.poll(() => chartPlugins(page)).toContain('leaderboardRefills');
    await expect(page.getByText('1 refill in this window')).toBeVisible();
});

test('with several cameras the dialog starts on no camera, and a future time is refused before anything is sent', async ({ page }) => {
    const sent = await openLeaderboard(page, { refills: [], latest: null }, '?cameras=birdcam,patiocam');
    await page.getByRole('button', { name: 'Record a refill' }).click();
    const dialog = page.getByRole('dialog', { name: 'Record a refill' });
    await expect(dialog.getByLabel('Camera')).toHaveValue('');
    await expect(dialog.getByLabel('Camera').locator('option')).toHaveText(['No camera', 'birdcam', 'patiocam']);
    await dialog.getByLabel('Filled at').fill('2099-01-01T08:00');
    await dialog.getByRole('button', { name: 'Record refill' }).click();
    await expect(dialog.getByRole('alert')).toContainText('That time is in the future');
    await expect(dialog.getByLabel('Filled at')).toBeFocused();
    expect(sent.filter(entry => entry.method === 'POST')).toHaveLength(0);
});

test('deleting a refill asks first, says it is permanent, and takes the marker away', async ({ page }) => {
    const sent = await openLeaderboard(page, { refills: stored, latest: stored[1] }, '?cameras=birdcam');
    const refills = page.locator('[data-leaderboard-refills]');
    await refills.getByText('2 refills in this window').click();
    await refills.getByRole('button', { name: /^Delete the refill at/ }).first().click();
    const question = page.getByRole('alertdialog', { name: 'Delete this refill?' });
    await expect(question).toContainText('removed for good');
    await question.getByRole('button', { name: 'Delete refill' }).click();

    await expect(refills.locator('[data-leaderboard-refill-row]')).toHaveCount(1);
    expect(sent.filter(entry => entry.method === 'DELETE').map(entry => entry.path)).toEqual(['/api/refills/12']);
    // The newest refill was deleted, so the line asks the server which one is newest now.
    expect(sent.filter(entry => entry.method === 'GET')).toHaveLength(1);
    await expect(refills.locator('[data-leaderboard-last-refill]')).toContainText('(birdcam)');
    await expect(page.getByText('1 refill marked', { exact: false })).toBeVisible();
});

test('a guest sees no refill, no button and makes no refill request', async ({ page }) => {
    const sent = await openLeaderboard(page, { refills: null, latest: null }, '?guest');
    await expect.poll(() => chartPlugins(page)).toContain('leaderboardRainBands');
    await expect(page.locator('[data-leaderboard-refills]')).toHaveCount(0);
    await expect(page.locator('[data-leaderboard-refill-key]')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Record a refill' })).toHaveCount(0);
    expect(sent).toEqual([]);
});
