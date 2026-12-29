import { test, expect, type Locator, type Page, type Route } from '@playwright/test';

const start = '2026-09-01T00:00:00Z';
const end = '2026-09-08T00:00:00Z';
const points = Array.from({ length: 7 }, (_, index) => ({
    bucket_start: `2026-09-${String(index + 1).padStart(2, '0')}T00:00:00Z`,
    label: `${index + 1} Sep`,
    count: [3, 5, 9, 7, 12, 8, 10][index],
    unique_species: 3,
}));
const species = [
    { species: 'Robin', count: 22 },
    { species: 'Dunnock', count: 18 },
    { species: 'Wren', count: 14 },
].map(({ species, count }) => ({
    species, common_name: species, scientific_name: species,
    window_count: count, window_prev_count: count - 2, window_delta: 2, window_percent: 10,
    window_avg_confidence: 0.87, window_camera_count: 1,
    window_first_seen: start, window_last_seen: end,
}));

// The wall's captures: one visit each (an hour apart), Robin, Dunnock and Wren in turn.
const pixel = '<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"><rect width="4" height="4" fill="#7a9a6a"/></svg>';
let wallCaptures: Array<Record<string, unknown>>;
const captures = (count: number) => Array.from({ length: count }, (_, index) => ({
    frigate_event: `wall-${index}`,
    display_name: species[index % 3].species,
    scientific_name: species[index % 3].species,
    score: 0.7 + (index % 5) / 20,
    detection_time: new Date(Date.parse('2026-09-07T20:00:00Z') - index * 3_600_000).toISOString(),
    camera_name: 'feeder',
    has_snapshot: true,
    has_clip: index % 4 === 0,
}));

let capturedImage: string | null;
// Set by a test that wants every wall picture to fail, as a missing showcase file would.
let showcaseFails = false;
test.beforeEach(async ({ page }) => {
    capturedImage = null;
    wallCaptures = [];
    showcaseFails = false;
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const url = new URL(route.request().url());
        const path = url.pathname;
        if (path === '/api/leaderboard/species') {
            await route.fulfill({ json: { span: 'month', species, window_start: start, window_end: end } });
        } else if (path === '/api/leaderboard/portraits') {
            await route.fulfill({ json: { span: 'month', portraits: [] } });
        } else if (path === '/api/stats/detections/timeline') {
            await route.fulfill({ json: {
                span: url.searchParams.get('span') ?? 'month', bucket: 'day', points, total_count: 54,
                window_start: start, window_end: end,
                compare_series: species.map(({ species }, speciesIndex) => ({
                    species,
                    points: points.map((point, index) => ({ bucket_start: point.bucket_start, count: [1, 2, 2][speciesIndex] + index % 3 })),
                })),
                weather: points.map((point, index) => ({ bucket_start: point.bucket_start, temp_avg: 12 + index, wind_avg: 6 + index, rain_total: index === 3 ? 2 : 0 })),
            } });
        } else if (path === '/api/stats/detections/activity-heatmap') {
            await route.fulfill({ json: {
                span: 'month', window_start: start, window_end: end, total_count: 54, max_cell_count: 12,
                cells: [{ day_of_week: 1, hour: 8, count: 12 }, { day_of_week: 6, hour: 17, count: 5 }],
            } });
        } else if (path === '/api/leaderboard/analysis') {
            await route.fulfill({ status: 204 });
        } else if (path === '/api/leaderboard/analyze') {
            const body = route.request().postDataJSON();
            capturedImage = body.image_base64;
            await route.fulfill({ json: { analysis: 'Activity peaks on 5 September.', analysis_timestamp: end } });
        } else if (path === '/api/events') {
            await route.fulfill({ json: wallCaptures });
        } else if (path.startsWith('/api/about/showcase/') && path.endsWith('.jpg')) {
            if (showcaseFails && Number(path.match(/wall-(\d+)/)?.[1] ?? -1) % 3 === 0) await route.fulfill({ status: 404, contentType: 'text/plain', body: 'gone' });
            else await route.fulfill({ contentType: 'image/svg+xml', body: pixel });
        } else if (path.includes('/species/') && path.endsWith('/info')) {
            await route.fulfill({ json: {} });
        } else if (path === '/api/taxonomy/lineage') {
            await route.fulfill({ status: 404, json: {} });
        } else {
            throw new Error(`Unexpected species fixture API request: ${route.request().url()}`);
        }
    });
    await page.goto('/browser-tests/species-charts.html');
});

test('trend, composition and heatmap render and respond to controls', async ({ page }, testInfo) => {
    const trend = page.locator('canvas[aria-label^="Captures over time"]');
    const donut = page.locator('canvas[aria-label="Species composition"]');
    await expect(trend).toBeVisible();
    await expect(donut).toBeVisible();
    await expect.poll(() => trend.evaluate(node => Boolean((node as HTMLCanvasElement & { __chartjs?: unknown }).__chartjs))).toBe(true);
    // A chart below the fold is drawn when it comes near the viewport, not at load.
    await donut.scrollIntoViewIfNeeded();
    await expect.poll(() => donut.evaluate(node => Boolean((node as HTMLCanvasElement & { __chartjs?: unknown }).__chartjs))).toBe(true);
    await expect.poll(() => trend.evaluate(node => {
        const chart = (node as HTMLCanvasElement & { __chartjs?: { data: { datasets: unknown[] } } }).__chartjs;
        return chart?.data.datasets.length;
    })).toBe(4);
    await expect(page.getByRole('grid', { name: /Activity by weekday and hour/ }).getByRole('gridcell')).toHaveCount(168);
    await expect(page.getByRole('gridcell', { name: 'Mon 08:00 to 09:00: 12 captures. Busiest slot', exact: true })).toBeVisible();

    await page.getByRole('group', { name: 'Species composition' }).getByRole('button', { name: 'Hide Robin' }).focus();
    await page.keyboard.press('Enter');
    await expect.poll(() => donut.evaluate(node => (node as HTMLCanvasElement & { __chartjs?: { getDataVisibility(index: number): boolean } }).__chartjs?.getDataVisibility(0))).toBe(false);
    await expect(page.getByRole('group', { name: 'Species composition' }).getByRole('button', { name: 'Show Robin' })).toHaveAttribute('aria-pressed', 'false');

    await page.getByRole('button', { name: 'Toggle theme' }).click();
    await expect(page.getByRole('group', { name: 'Species composition' }).getByRole('button', { name: 'Hide Robin' })).toHaveAttribute('aria-pressed', 'true');
    // The theme control is at the top of the page; the recoloured chart is drawn once it is near again.
    await donut.scrollIntoViewIfNeeded();
    await expect.poll(() => donut.evaluate(node => (node as HTMLCanvasElement & { __chartjs?: { getDataVisibility(index: number): boolean } }).__chartjs?.getDataVisibility(0))).toBe(true);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: testInfo.outputPath('species-charts.png'), fullPage: true });
});

test('AI analysis receives a PNG capture of the chart', async ({ page }) => {
    await page.getByRole('button', { name: /Analyze chart/i }).click();
    await expect.poll(() => capturedImage?.startsWith('data:image/png;base64,')).toBe(true);
    await expect(page.getByText('Activity peaks on 5 September.')).toBeVisible();
});

test('weather overlays and reduced motion preserve an understandable trend', async ({ page }) => {
    const trend = page.locator('canvas[aria-label^="Captures over time"]');
    await expect(trend).toBeVisible();
    await page.getByText('Weather overlays', { exact: true }).click();
    await page.getByRole('button', { name: 'Temperature' }).click();
    await page.getByRole('button', { name: 'Avg wind' }).click();
    const temperature = page.locator('[data-leaderboard-weather-panel="temperature"] canvas');
    const wind = page.locator('[data-leaderboard-weather-panel="wind"] canvas');
    await expect(temperature).toBeVisible();
    await expect(wind).toBeVisible();
    for (const [canvas, expected] of [[temperature, [12, 13, 14, 15, 16, 17, 18]], [wind, [6, 7, 8, 9, 10, 11, 12]]] as const) {
        await expect.poll(() => canvas.evaluate(node => {
            const chart = (node as HTMLCanvasElement & { __chartjs?: { data: { datasets: Array<{ data: unknown[] }> }; scales: Record<string, unknown> } }).__chartjs;
            return { values: chart?.data.datasets[0].data, scales: Object.keys(chart?.scales ?? {}).sort() };
        })).toEqual({ values: expected, scales: ['x', 'y'] });
    }
    await expect.poll(() => trend.evaluate(node => {
        const chart = (node as HTMLCanvasElement & { __chartjs?: { data: { datasets: Array<{ label?: string }> } } }).__chartjs;
        return chart?.data.datasets.map(dataset => dataset.label);
    })).toEqual(['Robin', 'Dunnock', 'Wren', 'Other']);
    // The configured 300 ms chart animation must settle before sampling pixels.
    await page.waitForTimeout(350);
    const beforeRain = await rainPixels(trend);
    if (!beforeRain) throw new Error('Trend chart did not initialize');
    await page.getByRole('button', { name: 'Show precip' }).click();
    await expect.poll(async () => {
        const pixels = await rainPixels(trend);
        return pixels !== null && JSON.stringify(pixels[0]) !== JSON.stringify(beforeRain[0]) && JSON.stringify(pixels[1]) === JSON.stringify(beforeRain[1]);
    }).toBe(true);
    await page.getByRole('button', { name: 'Show precip' }).click();
    await expect.poll(() => rainPixels(trend)).toEqual(beforeRain);
    await page.getByRole('button', { name: 'Temperature', exact: true }).click();
    await expect(temperature).toHaveCount(0);
    await expect(wind).toBeVisible();

    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.reload();
    await expect.poll(() => trend.evaluate(node => (node as HTMLCanvasElement & { __chartjs?: { options: { animation: unknown } } }).__chartjs?.options.animation)).toBe(false);
});

test('heatmap keyboard reading starts at the peak and follows grid navigation', async ({ page }) => {
    const grid = page.getByRole('grid', { name: /Activity by weekday and hour/ });
    const peak = grid.getByRole('gridcell', { name: 'Mon 08:00 to 09:00: 12 captures. Busiest slot', exact: true });
    await page.keyboard.press('Tab');
    await grid.focus();
    await expect(grid).toBeFocused();
    await expect.poll(() => grid.getAttribute('aria-activedescendant')).toBe(await peak.getAttribute('id'));
    const tooltip = page.locator('[data-heatmap-tooltip]');
    await expect(tooltip).toContainText('12 captures');
    for (const [key, slot] of [['ArrowRight', 'Mon 09:00'], ['ArrowLeft', 'Mon 08:00'], ['ArrowDown', 'Tue 08:00'], ['Home', 'Tue 00:00'], ['End', 'Tue 23:00'], ['ArrowUp', 'Mon 23:00']] as const) {
        await page.keyboard.press(key);
        await expect(tooltip).toContainText(slot);
        const cell = grid.getByRole('gridcell', { name: new RegExp(`^${slot}`) });
        await expect.poll(() => grid.getAttribute('aria-activedescendant')).toBe(await cell.getAttribute('id'));
    }
    await page.keyboard.press('Escape');
    await expect(tooltip).toHaveCount(0);
    await expect(grid).toBeFocused();
});

test('heatmap pointer and touch reading show the selected slot and dismiss cleanly', async ({ page, isMobile }) => {
    const grid = page.getByRole('grid', { name: /Activity by weekday and hour/ });
    const peak = grid.getByRole('gridcell', { name: 'Mon 08:00 to 09:00: 12 captures. Busiest slot', exact: true });
    const tooltip = page.locator('[data-heatmap-tooltip]');
    if (isMobile) {
        await peak.tap();
        await expect(tooltip).toContainText('12 captures');
        await peak.tap();
        await expect(tooltip).toHaveCount(0);
        await grid.getByRole('gridcell', { name: 'Sat 17:00 to 18:00: 5 captures', exact: true }).tap();
        await expect(tooltip).toContainText('5 captures');
        await page.getByRole('button', { name: 'Toggle theme' }).tap();
    } else {
        await peak.hover();
        await expect(tooltip).toContainText('12 captures');
        await page.getByRole('button', { name: 'Toggle theme' }).hover();
    }
    await expect(tooltip).toHaveCount(0);
});

test('guest revalidation clears old records without collapsing the scrolled page', async ({ page }) => {
    await page.goto('/browser-tests/species-charts.html?guest');
    await expect(page.getByRole('grid', { name: /Activity by weekday and hour/ })).toBeVisible();
    const oldGeometry = await page.evaluate(() => {
        window.scrollTo(0, Math.min(900, document.documentElement.scrollHeight - innerHeight - 40));
        return { y: scrollY, height: document.documentElement.scrollHeight };
    });
    expect(oldGeometry.y).toBeGreaterThan(100);
    let release = () => {};
    const waiting = new Promise<void>(resolve => { release = resolve; });
    let requested = false;
    await page.route('**/api/leaderboard/species?*', async route => {
        requested = true;
        await waiting;
        await route.fulfill({ json: { span: 'month', species, window_start: start, window_end: end } });
    });
    try {
        await page.evaluate(() => document.dispatchEvent(new Event('fixture-public-history')));
        await expect.poll(() => requested).toBe(true);
        await expect(page.locator('[data-leaderboard-rankings]')).toHaveCount(0);
        await expect.poll(() => page.evaluate(() => scrollY)).toBeCloseTo(oldGeometry.y, 0);
        await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight)).toBeGreaterThanOrEqual(oldGeometry.height - 2);
    } finally {
        release();
    }
    await expect(page.getByRole('grid', { name: /Activity by weekday and hour/ })).toBeVisible();
    await expect.poll(() => page.evaluate(() => scrollY)).toBeCloseTo(oldGeometry.y, 0);
    await expect(page.locator('[data-leaderboard-page]')).not.toHaveAttribute('style', /min-height: [1-9]/);
});

test('a failed guest refresh drops old records and releases the temporary page height', async ({ page }) => {
    await page.goto('/browser-tests/species-charts.html?guest');
    await expect(page.getByRole('grid', { name: /Activity by weekday and hour/ })).toBeVisible();
    await page.route('**/api/leaderboard/species?*', route => route.fulfill({ status: 503, json: { detail: 'Unavailable' } }));
    await page.evaluate(() => document.dispatchEvent(new Event('fixture-public-history')));
    await expect(page.getByRole('button', { name: 'Retry', exact: true })).toBeVisible();
    await expect(page.locator('[data-leaderboard-rankings]')).toHaveCount(0);
    await expect(page.locator('[data-leaderboard-page]')).not.toHaveAttribute('style', /min-height: [1-9]/);
});

test('repeated guest refreshes and a new window do not leave a fixed page height', async ({ page }) => {
    await page.goto('/browser-tests/species-charts.html?guest');
    await expect(page.getByRole('grid', { name: /Activity by weekday and hour/ })).toBeVisible();
    for (let index = 0; index < 3; index += 1) {
        await page.evaluate(() => document.dispatchEvent(new Event('fixture-public-history')));
        await expect(page.getByRole('grid', { name: /Activity by weekday and hour/ })).toBeVisible();
        await expect(page.locator('[data-leaderboard-page]')).not.toHaveAttribute('style', /min-height: [1-9]/);
    }
    await page.getByRole('button', { name: 'Last 7 days', exact: true }).click();
    await expect(page.getByRole('grid', { name: /Activity by weekday and hour/ })).toBeVisible();
    await expect(page.locator('[data-leaderboard-page]')).not.toHaveAttribute('style', /min-height: [1-9]/);
});

test('the wall shows visits, the share bar lights a species and Escape lets go of a pin', async ({ page }) => {
    wallCaptures = captures(30);
    await page.reload();
    const tiles = page.locator('[data-capture-wall-tile]');
    await expect.poll(() => tiles.count()).toBeGreaterThanOrEqual(24);
    // One Tab stop for the whole wall.
    await expect(page.locator('[data-capture-wall-tile][tabindex="0"]')).toHaveCount(1);

    const robin = page.locator('[data-capture-wall-segment="species"]').first();
    await robin.hover();
    await expect.poll(() => page.locator('[data-capture-wall-tile].lit').count()).toBeGreaterThan(0);
    const lit = await page.locator('[data-capture-wall-tile].lit').evaluateAll(nodes => [...new Set(nodes.map(node => node.getAttribute('data-species')))]);
    expect(lit).toEqual(['Robin']);

    await robin.click();
    await expect(robin).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('[data-capture-wall-open]')).toBeVisible();
    await page.mouse.move(0, 0);
    await expect(page.locator('[data-capture-wall-grid].has-active')).toHaveCount(1);
    await page.keyboard.press('Escape');
    await expect(robin).toHaveAttribute('aria-pressed', 'false');
    await expect(page.locator('[data-capture-wall-grid].has-active')).toHaveCount(0);
});

test('a visit opens its pop-out on keyboard focus, arrows move between visits and Escape closes it', async ({ page }) => {
    wallCaptures = captures(30);
    await page.reload();
    const first = page.locator('[data-capture-wall-tile][tabindex="0"]');
    await expect(first).toBeVisible();
    await first.focus();
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowLeft');
    await expect(page.locator('[data-capture-wall-popout]')).toBeVisible();
    await expect(page.locator('[data-capture-wall-popout]')).toContainText('Confidence');
    const before = await page.evaluate(() => document.activeElement?.getAttribute('data-capture-wall-tile'));
    await page.keyboard.press('ArrowRight');
    const after = await page.evaluate(() => document.activeElement?.getAttribute('data-capture-wall-tile'));
    expect(after).not.toBe(before);
    await page.keyboard.press('Escape');
    await expect(page.locator('[data-capture-wall-popout]')).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

// The record is another page; standing it in keeps the fixture from booting the whole app.
async function standInRecord(page: Page): Promise<void> {
    await page.route(url => url.pathname === '/events', route => route.fulfill({ contentType: 'text/html', body: '<h1>Record</h1>' }));
}

test('a photograph opens the record of the capture it shows, not its species (#1185)', async ({ page }) => {
    wallCaptures = captures(30);
    await standInRecord(page);
    await page.reload();
    const tile = page.locator('[data-capture-wall-tile]').nth(5);
    await expect(tile).toBeVisible();
    const event = await tile.getAttribute('data-capture-wall-event');
    expect(event).toMatch(/^wall-\d+$/);
    await expect(tile).toHaveAttribute('href', `/events?event=${event}`);
    await tile.click();
    await expect(page).toHaveURL(new RegExp(`/events\\?event=${event}$`));
});

test('a visit the rankings do not name still opens its record', async ({ page }) => {
    wallCaptures = captures(30).map((capture, index) => (index === 1 ? { ...capture, display_name: 'Blackbird', scientific_name: 'Turdus merula' } : capture));
    await page.reload();
    const unranked = page.locator('[data-capture-wall-event="wall-1"]');
    await expect(unranked).toBeVisible();
    await expect(unranked).toHaveAttribute('data-species', '');
    await expect(unranked).not.toHaveAttribute('aria-disabled', /.*/);
    await expect(unranked).toHaveAttribute('href', '/events?event=wall-1');
});

test('the pop-out offers the record and the species, and the keyboard reaches both (#1185)', async ({ page }) => {
    wallCaptures = captures(30);
    await page.route(url => url.pathname.startsWith('/api/species/') && !url.pathname.endsWith('/info'), route => route.fulfill({ status: 404, json: { detail: 'Not in this fixture' } }));
    await page.reload();
    const first = page.locator('[data-capture-wall-tile][tabindex="0"]');
    await expect(first).toBeVisible();
    await first.focus();
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowLeft');
    const popout = page.locator('[data-capture-wall-popout]');
    await expect(popout).toBeVisible();
    // A pop-out that holds controls is a group named for its subject, not a tooltip.
    await expect(popout).toHaveAttribute('role', 'group');
    const event = await first.getAttribute('data-capture-wall-event');
    const record = popout.getByRole('link', { name: 'Open the record' });
    await expect(record).toHaveAttribute('href', `/events?event=${event}`);
    const speciesName = await first.getAttribute('data-species');
    const speciesAction = popout.getByRole('button', { name: `Open ${speciesName}` });
    await expect(speciesAction).toBeVisible();

    // Tab carries focus into the pop-out as if it sat after its visit; Shift+Tab goes back.
    await page.keyboard.press('Tab');
    await expect(record).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await expect(first).toBeFocused();
    await expect(popout).toBeVisible();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    await expect(speciesAction).toBeFocused();
    // Escape from inside the pop-out closes it and hands focus back to its visit.
    await page.keyboard.press('Escape');
    await expect(popout).toHaveCount(0);
    await expect(first).toBeFocused();

    // Tab past the pop-out leaves the wall, never back to the visit in a loop.
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowLeft');
    await expect(popout).toBeVisible();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    await expect(popout).toHaveCount(0);
    expect(await page.evaluate(() => Boolean(document.activeElement?.closest('[data-capture-wall-grid], [data-capture-wall-popout]')))).toBe(false);
    expect(await page.evaluate(() => document.activeElement === document.body)).toBe(false);

    // The species stays one click away from the pointer.
    const tile = page.locator('[data-capture-wall-tile]').nth(2);
    await tile.hover();
    await expect(popout).toBeVisible();
    const hoveredSpecies = await tile.getAttribute('data-species');
    await popout.getByRole('button', { name: `Open ${hoveredSpecies}` }).click();
    await expect(page.getByRole('dialog').first()).toBeVisible();
    await expect(popout).toHaveCount(0);
});

for (const pointerMove of ['onto another tile', 'out of the preview'] as const) {
    test(`keyboard focus stays in the preview when the pointer moves ${pointerMove}`, async ({ page }) => {
        wallCaptures = captures(30);
        await page.reload();
        const tiles = page.locator('[data-capture-wall-tile]');
        const first = tiles.first();
        await first.focus();
        await page.keyboard.press('ArrowRight');
        await page.keyboard.press('ArrowLeft');
        const preview = page.locator('[data-capture-wall-popout]');
        const record = preview.locator('[data-capture-wall-popout-record]');
        await page.keyboard.press('Tab');
        await expect(record).toBeFocused();
        const recordHref = await first.getAttribute('href');

        await page.clock.install();
        await record.hover();
        if (pointerMove === 'onto another tile') await tiles.nth(3).hover();
        else await page.mouse.move(0, 0);
        await page.clock.runFor(250);

        await expect(record).toHaveAttribute('href', recordHref ?? '');
        await expect(record).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(preview).toHaveCount(0);
        await expect(first).toBeFocused();
    });
}

test.describe('on touch', () => {
    test.use({ hasTouch: true });

    test('a tap on a photograph opens its record (#1185)', async ({ page }) => {
        wallCaptures = captures(30);
        await standInRecord(page);
        await page.reload();
        const tile = page.locator('[data-capture-wall-tile]').nth(3);
        await expect(tile).toBeVisible();
        const event = await tile.getAttribute('data-capture-wall-event');
        await tile.tap();
        await expect(page).toHaveURL(new RegExp(`/events\\?event=${event}$`));
    });
});

async function rainPixels(canvas: Locator): Promise<number[][] | null> {
    return canvas.evaluate(node => {
        const element = node as HTMLCanvasElement & { __chartjs?: { scales: { x: { getPixelForValue(index: number): number } }; chartArea: { top: number }; currentDevicePixelRatio: number } };
        const chart = element.__chartjs;
        const context = element.getContext('2d');
        if (!chart || !context) return null;
        return [3, 0].map(index => Array.from(context.getImageData(
            Math.floor((chart.scales.x.getPixelForValue(index) + 4) * chart.currentDevicePixelRatio),
            Math.floor((chart.chartArea.top + 4) * chart.currentDevicePixelRatio), 1, 1
        ).data));
    });
}

test('the trend chart keeps its set height on a wide screen', async ({ page }) => {
    await page.setViewportSize({ width: 2560, height: 1440 });
    const trend = page.locator('canvas[aria-label^="Captures over time"]');
    await expect(trend).toBeVisible();
    await expect.poll(() => trend.evaluate(node => Boolean((node as HTMLCanvasElement & { __chartjs?: unknown }).__chartjs))).toBe(true);
    // Chart.js sizes the canvas to its box; a box that grows with the canvas balloons to half the width.
    await page.waitForTimeout(400);
    const { width, height } = await trend.evaluate(node => node.getBoundingClientRect());
    // The root size grows on a large display, so the rem cap is measured, not assumed to be 16px.
    const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize));
    // Bounded by its rem cap (38rem when stacked), and never flattened past about 4.5:1.
    expect(height).toBeGreaterThan(200);
    expect(height).toBeLessThanOrEqual(38 * rem);
    expect(width / height).toBeLessThanOrEqual(4.5);
});

test('two taxa that translate to the same name still render and stay separate', async ({ page }) => {
    const nuthatches = [
        { name: 'Sitta europaea', count: 49 },
        { name: 'Sittidae', count: 33 },
    ].map(({ name, count }) => ({ ...species[0], species: 'Kleiber', common_name: 'Kleiber', scientific_name: name, window_count: count }));
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/leaderboard/species?*', route => route.fulfill({ json: { span: 'month', species: nuthatches, window_start: start, window_end: end } }));
    await page.route('**/api/stats/detections/timeline?*', route => route.fulfill({ json: {
        span: 'month', bucket: 'day', points, total_count: 54, window_start: start, window_end: end,
        compare_series: nuthatches.map(({ scientific_name }) => ({
            species: scientific_name,
            points: points.map(point => ({ bucket_start: point.bucket_start, count: 2 })),
        })),
    } }));
    const heatmapSpecies: Array<string | null> = [];
    await page.route('**/api/stats/detections/activity-heatmap?*', route => {
        const asked = new URL(route.request().url()).searchParams.get('species');
        heatmapSpecies.push(asked);
        return route.fulfill({ json: {
            span: 'month', window_start: start, window_end: end, total_count: 54, max_cell_count: 12, species: asked,
            cells: [{ day_of_week: 1, hour: 8, count: 12 }],
        } });
    });
    await page.reload();

    const legend = page.getByRole('group', { name: 'Series in this chart' });
    await expect(legend.getByRole('button', { name: 'Hide Kleiber (Sitta europaea)', exact: true })).toBeVisible();
    await legend.getByRole('button', { name: 'Hide Kleiber (Sittidae)', exact: true }).click();
    await expect(legend.getByRole('button', { name: 'Show Kleiber (Sittidae)', exact: true })).toHaveAttribute('aria-pressed', 'false');
    await expect(legend.getByRole('button', { name: 'Hide Kleiber (Sitta europaea)', exact: true })).toHaveAttribute('aria-pressed', 'true');

    const heatmapPicker = page.getByRole('group', { name: 'Show the activity of' });
    await heatmapPicker.getByRole('button', { name: 'Kleiber (Sittidae)', exact: true }).click();
    await expect.poll(() => heatmapSpecies.at(-1)).toBe('Sittidae');
    await expect(page.getByRole('grid', { name: /Kleiber \(Sittidae\)/ })).toBeVisible();
    await expect(heatmapPicker.getByRole('button', { name: 'Kleiber (Sittidae)', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(heatmapPicker.getByRole('button', { name: 'Kleiber (Sitta europaea)', exact: true })).toHaveAttribute('aria-pressed', 'false');
    expect(errors).toEqual([]);
});

test('the Dashboard link opens the 24 hour window at the species checks', async ({ page }) => {
    const spans: string[] = [];
    const junglefowl = {
        ...species[0], species: 'Red Junglefowl', common_name: 'Red Junglefowl', scientific_name: 'Gallus gallus',
        window_count: 3, window_confirmed_count: 0, reported_nearby: false
    };
    await page.route('**/api/leaderboard/species?*', (route) => {
        spans.push(new URL(route.request().url()).searchParams.get('span') ?? '');
        return route.fulfill({ json: { span: 'day', species: [...species, junglefowl], window_start: start, window_end: end, nearby_radius_km: 50, nearby_days_back: 14 } });
    });
    await page.goto('/browser-tests/species-charts.html?span=day#checks');
    await expect(page.getByRole('button', { name: 'Last 24 hours', exact: true })).toHaveAttribute('aria-pressed', 'true');
    const checks = page.locator('[data-spotlight-checks]');
    await expect(checks).toContainText('Red Junglefowl');
    await expect(checks.getByRole('button').first()).toBeFocused();
    // The shared beforeEach already opened the page on its default window; this load asks for the day.
    expect(spans).toContain('day');
});

test('a bird kept from the Species page is not offered again while its reload fails', async ({ page }) => {
    const junglefowl = {
        ...species[0], species: 'Red Junglefowl', common_name: 'Red Junglefowl', scientific_name: 'Gallus gallus',
        window_count: 3, window_confirmed_count: 0, reported_nearby: false
    };
    // Reads before the move (including the shared beforeEach page's) flag the bird; every reload after it fails.
    let kept = false;
    let reloads = 0;
    let releaseReload: () => void = () => undefined;
    const reloadHeld = new Promise<void>((resolve) => { releaseReload = resolve; });
    await page.route('**/api/leaderboard/species?*', async (route) => {
        if (!kept) {
            return route.fulfill({ json: { span: 'month', species: [...species, junglefowl], window_start: start, window_end: end, nearby_check: 'checked', nearby_radius_km: 50, nearby_days_back: 30 } });
        }
        reloads++;
        await reloadHeld;
        return route.fulfill({ status: 503, json: { detail: 'Unavailable' } });
    });
    await page.route('**/api/garden/domestic-birds', (route) =>
        route.fulfill({ json: [{ key: 'chicken', declared: false, species_ids: [], scientific_names: ['Gallus gallus'] }] }));
    const keeps: string[] = [];
    await page.route('**/api/garden/domestic-birds/chicken/keep', (route) => {
        keeps.push(route.request().method());
        kept = true;
        return route.fulfill({ json: { bird: 'chicken', declared: true, moved: 3, skipped: 0, remaining: 0 } });
    });
    await page.goto('/browser-tests/species-charts.html?garden');
    const offer = page.locator('[data-spotlight-kept-bird="chicken"]');
    await offer.getByRole('button', { name: 'I keep Chickens: move to Garden' }).click();
    // Closed as soon as the move succeeds, while the reload is still in flight...
    await expect(offer).toHaveCount(0);
    releaseReload();
    // ...and still closed once that reload has failed.
    await expect.poll(() => reloads).toBeGreaterThanOrEqual(1);
    await expect(page.locator('[data-spotlight-kept-bird]')).toHaveCount(0);
    expect(keeps).toEqual(['POST']);
});

test('a wall picture that fails keeps its cell, so nothing on the wall moves', async ({ page }) => {
    const positions = () => page.locator('[data-capture-wall-tile]').evaluateAll(nodes => nodes.map(node => {
        const box = node.getBoundingClientRect();
        return `${node.getAttribute('data-capture-wall-tile')} ${Math.round(box.x)},${Math.round(box.y)} ${Math.round(box.width)}x${Math.round(box.height)}`;
    }));
    wallCaptures = captures(36);
    await page.reload();
    await expect(page.locator('[data-capture-wall-tile]').first()).toBeVisible();
    await page.waitForLoadState('networkidle');
    const loaded = await positions();

    // Every third picture is missing, as when Frigate has expired some snapshots.
    showcaseFails = true;
    await page.reload();
    await expect(page.locator('[data-capture-wall-tile]').first()).toBeVisible();
    await page.waitForLoadState('networkidle');
    await expect(page.locator('[data-capture-wall-missing]').first()).toBeVisible();
    expect(await positions()).toEqual(loaded);

    // A missing picture is a neutral cell that names the bird, never a broken image.
    const missing = page.locator('[data-capture-wall-tile]:has([data-capture-wall-missing])');
    expect(await missing.count()).toBeGreaterThan(0);
    await expect(missing.first().locator('[data-capture-wall-missing]')).toHaveText(/Robin|Dunnock|Wren/);
    const broken = await page.locator('[data-capture-wall-grid] img').evaluateAll(images => images.filter(image =>
        image instanceof HTMLImageElement && image.complete && image.naturalWidth === 0 && getComputedStyle(image).visibility !== 'hidden'
    ).length);
    expect(broken).toBe(0);
});

test('expanding Show more visits loads revealed tiles and hover poster, and retries after transient failure', async ({ page }) => {
    const requestedUrls: string[] = [];
    let transientWallFailure = false;
    await page.route(url => url.pathname === '/api/leaderboard/species', async route => {
        const span = new URL(route.request().url()).searchParams.get('span') ?? 'month';
        await route.fulfill({ json: { span, species, window_start: start, window_end: end } });
    });
    await page.route(url => url.pathname.startsWith('/api/about/showcase/') && url.pathname.endsWith('.jpg'), async route => {
        requestedUrls.push(route.request().url());
        const id = Number(route.request().url().match(/wall-(?:retry-)?(\d+)\.jpg/)?.[1] ?? -1);
        if (transientWallFailure && id >= 50) {
            await route.fulfill({ status: 503, headers: { 'Retry-After': '5', 'Cache-Control': 'no-store' }, contentType: 'text/plain', body: 'busy' });
            return;
        }
        await route.fulfill({ headers: { 'Cache-Control': 'no-store' }, contentType: 'image/svg+xml', body: pixel });
    });

    wallCaptures = captures(80);
    transientWallFailure = true;
    await page.reload();
    await expect(page.locator('[data-capture-wall-tile]').first()).toBeVisible();
    await page.waitForLoadState('networkidle');
    const initialCount = await page.locator('[data-capture-wall-tile]').count();
    expect(initialCount).toBeGreaterThan(0);

    // Expanding while the backend is transiently unavailable shows missing cells for failed tiles without breaking layout.
    await page.locator('[data-capture-wall-more]').click();
    await expect.poll(() => page.locator('[data-capture-wall-tile]').count()).toBeGreaterThan(initialCount);
    await expect(page.locator('[data-capture-wall-missing]').first()).toBeVisible();

    // Once the upstream recovers, a real wall refetch (period switch) clears stale failures via retryGeneration without collapsing.
    transientWallFailure = false;
    await page.getByRole('button', { name: 'Last 7 days', exact: true }).click();
    await page.waitForLoadState('networkidle');
    await expect(page.locator('[data-capture-wall-missing]')).toHaveCount(0);

    // Collapsing and re-expanding also retries tiles that failed transiently while expanded.
    transientWallFailure = true;
    wallCaptures = captures(80).map((item, index) => ({ ...item, frigate_event: `wall-retry-${index}` }));
    await page.getByRole('button', { name: 'Last 30 days', exact: true }).click();
    await expect(page.locator('[data-capture-wall-missing]').first()).toBeVisible();
    transientWallFailure = false;
    await page.locator('[data-capture-wall-more]').click();
    await page.locator('[data-capture-wall-more]').click();
    await page.waitForLoadState('networkidle');
    await expect(page.locator('[data-capture-wall-missing]')).toHaveCount(0);

    const lastTile = page.locator('[data-capture-wall-tile]').last();
    await lastTile.scrollIntoViewIfNeeded();
    await expect.poll(() => lastTile.locator('img').evaluate(img => img instanceof HTMLImageElement && img.complete && img.naturalWidth > 0)).toBe(true);
    const tileSrc = await lastTile.locator('img').getAttribute('src');
    const focusedEvent = tileSrc?.match(/\/api\/about\/showcase\/(wall-(?:retry-)?\d+)\.jpg/)?.[1] ?? null;
    expect(focusedEvent).not.toBeNull();

    // Move the pointer off the wall so expanding does not trigger an unrelated tile hover,
    // then focus the last expanded tile and verify its popout loads that exact visit's card poster.
    await page.mouse.move(0, 0);
    await page.locator('[data-capture-wall-tile][tabindex="0"]').focus();
    await page.keyboard.press('End');
    const popout = page.locator('[data-capture-wall-popout]');
    await expect(popout).toBeVisible();
    await expect(popout.locator('img')).toHaveAttribute('src', `/api/about/showcase/${focusedEvent}.jpg`);
    await expect.poll(() => popout.locator('img').evaluate(img => img instanceof HTMLImageElement && img.complete && img.naturalWidth > 0)).toBe(true);
    expect(
        requestedUrls.some(url => {
            const parsed = new URL(url);
            return parsed.pathname === `/api/about/showcase/${focusedEvent}.jpg` && !parsed.searchParams.has('size');
        })
    ).toBe(true);
});

test('the chart says from which day its counts come from daily totals, and nothing when none do', async ({ page }) => {
    // The default fixture counts stored captures only.
    await expect(page.locator('canvas[aria-label^="Captures over time"]')).toBeVisible();
    await expect(page.locator('[data-daily-totals-note]')).toHaveCount(0);

    await page.route('**/api/stats/detections/timeline?*', route => route.fulfill({ json: {
        span: 'all', bucket: 'day', points, total_count: 54, window_start: start, window_end: end,
        daily_totals: { totals_through: '2026-09-03', complete_from: '2026-09-02', partial: true },
    } }));
    await page.reload();
    const note = page.locator('[data-daily-totals-note]');
    await expect(note).toBeVisible();
    await expect(note).toHaveText(
        /^Counts before 4 Sept?( 2026)? come from daily totals; photos and clips from those days are no longer stored\. Totals before 2 Sept?( 2026)? were counted after some older captures had already been removed, so they can be lower than what visited\.$/
    );
    // The note belongs to the chart it describes.
    await expect(page.getByRole('figure', { name: 'Captures over time' }).locator('[data-daily-totals-note]')).toHaveCount(1);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('the hour and weekday heatmap says sealed days have no time of day rather than that nothing was seen', async ({ page }) => {
    await page.route('**/api/stats/detections/timeline?*', route => route.fulfill({ json: {
        span: 'all', bucket: 'day', points, total_count: 54, window_start: start, window_end: end,
        daily_totals: { totals_through: '2026-09-03', complete_from: null, partial: false },
    } }));
    await page.route('**/api/stats/detections/activity-heatmap?*', route => route.fulfill({ json: {
        span: 'all', window_start: start, window_end: end, total_count: 0, max_cell_count: 0, cells: [],
    } }));
    await page.reload();
    await expect(page.locator('[data-heatmap-empty]')).toHaveText(
        'These days come from daily totals, which keep the count of captures but not the time of day.'
    );

    await page.route('**/api/stats/detections/activity-heatmap?*', route => route.fulfill({ json: {
        span: 'all', window_start: start, window_end: end, total_count: 12, max_cell_count: 12,
        cells: [{ day_of_week: 1, hour: 8, count: 12 }],
    } }));
    await page.reload();
    await expect(page.locator('[data-heatmap-stored-only]')).toHaveText(
        'Hour and weekday count stored captures only: a daily total has no time of day.'
    );
});

test('All time counts visits as Today does, from the same route, and claims no trend', async ({ page }) => {
    // One approach is several captures, so a species has fewer visits than captures in every range.
    const visited = (visits: number[]) => species.map((row, index) => ({
        ...row, window_visit_count: visits[index], window_prev_visit_count: 0, window_prev_count: 0, window_confirmed_count: 0,
    }));
    const asked: string[] = [];
    await page.route(url => url.pathname === '/api/leaderboard/species', route => {
        const span = new URL(route.request().url()).searchParams.get('span') ?? '';
        asked.push(span);
        return route.fulfill({ json: {
            span, species: visited(span === 'all' ? [900, 600, 400] : [9, 6, 4]),
            window_start: span === 'all' ? '1970-01-01T00:00:00Z' : start, window_end: end,
            previous_window_complete: false, previous_window_mismatch: null, nearby_check: 'off',
        } });
    });
    const standing = page.locator('[data-leaderboard-standing]');
    const table = page.locator('[data-leaderboard-table-rankings]');
    const robin = table.getByRole('row').filter({ hasText: 'Robin' });

    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Today');
    await expect(table.getByRole('columnheader', { name: 'Visits', exact: true })).toBeVisible();
    await expect(standing.getByText('Visits', { exact: true })).toBeVisible();
    await expect(robin).toContainText('9');

    await page.getByRole('button', { name: 'All time', exact: true }).click();
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('All time');
    // The unit does not change with the range (#1148): the same heading, the whole history's visits.
    await expect(table.getByRole('columnheader', { name: 'Visits', exact: true })).toBeVisible();
    await expect(table.getByRole('columnheader', { name: 'Captures', exact: true })).toHaveCount(0);
    await expect(standing.getByText('Visits', { exact: true })).toBeVisible();
    await expect(standing.getByText('1,900', { exact: true })).toBeVisible();
    await expect(robin).toContainText('900');
    await expect(standing).toContainText('No earlier window for all time');
    // The fixture refuses any other route, so the older all-species list was not asked.
    expect(asked).toContain('all');
});

const todayRanking = (species: unknown[], extra: Record<string, unknown> = {}) => ({
    span: 'today', species, window_start: start, window_end: end,
    previous_window_complete: false, previous_window_mismatch: null, nearby_check: 'off', ...extra,
});

test('Today asks Seen, Heard, the portraits and every chart, the one-species heatmap too, for today', async ({ page }) => {
    const charted = ['/api/leaderboard/species', '/api/audio/species', '/api/leaderboard/portraits', '/api/stats/detections/timeline', '/api/stats/detections/activity-heatmap'];
    const asked = new Map<string, string[]>();
    await page.route(url => charted.includes(url.pathname), async route => {
        const url = new URL(route.request().url());
        const key = url.searchParams.get('species') ? `${url.pathname}?species` : url.pathname;
        asked.set(key, [...(asked.get(key) ?? []), url.searchParams.get('span') ?? '']);
        if (url.pathname === '/api/audio/species') {
            return route.fulfill({ json: { span: url.searchParams.get('span'), species: [], window_start: start, window_end: end, previous_window_complete: false } });
        }
        return route.fallback();
    });
    await page.goto('/browser-tests/species-charts.html?birdnet');
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Today');
    await page.locator('[data-leaderboard-heatmap-species]').getByRole('button', { name: 'Robin', exact: true }).click();
    for (const path of [...charted, '/api/stats/detections/activity-heatmap?species']) {
        await expect.poll(() => asked.get(path) ?? [], { message: path }).toContain('today');
    }
});

test('an early Today says no visits have arrived yet and states a cut start', async ({ page }) => {
    await page.route('**/api/leaderboard/species?span=today', route => route.fulfill({ json: todayRanking([], { window_shortened: true, previous_window_mismatch: 'shared_window' }) }));
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Today', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('heading', { name: 'No visits yet today' })).toBeVisible();
    await expect(page.getByText('Today counts from midnight, so it starts empty each morning.')).toBeVisible();
    await expect(page.locator('[data-leaderboard-window-shortened]')).toContainText('Counted from');
});

test('a Today that failed to load shows its error, never an empty day', async ({ page }) => {
    await page.route('**/api/leaderboard/species?span=today', route => route.fulfill({ status: 400, json: { detail: 'Bad span' } }));
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'No visits yet today' })).toHaveCount(0);
    await expect(page.getByRole('heading', { name: 'No birds recorded yet' })).toHaveCount(0);
});

test('a Today of Unknown bird alone says the filter hides it, not that nothing came', async ({ page }) => {
    const unknown = { ...species[0], species: 'Unknown Bird', common_name: null, scientific_name: null };
    await page.route('**/api/leaderboard/species?span=today', route => route.fulfill({ json: todayRanking([unknown]) }));
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.getByText('Only Unknown bird visits are available right now.')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'No visits yet today' })).toHaveCount(0);
});

test('Species counts the named species only, with Include Unknown bird ticked as well (#1146)', async ({ page }) => {
    const confirmed = species.map((row, index) => ({ ...row, window_confirmed_count: index === 0 ? 2 : 0 }));
    const unknown = { ...confirmed[0], species: 'Unknown Bird', common_name: null, scientific_name: null, window_count: 5, window_confirmed_count: 1 };
    await page.route('**/api/leaderboard/species?span=today', route => route.fulfill({ json: todayRanking([...confirmed, unknown]) }));
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    const figure = page.locator('[data-leaderboard-standing-species]');
    const corroborated = page.locator('[data-leaderboard-corroboration]');
    const table = page.locator('[data-leaderboard-table-rankings]');
    await expect(figure).toHaveText('3');
    await expect(corroborated).toContainText(/1\s*\/\s*3 species/);

    await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();
    // The Unknown bird row is shown, but it is not a species, so the figures stay as the Dashboard counts them.
    await expect(table.getByRole('row').filter({ hasText: 'Unknown bird' })).toBeVisible();
    await expect(figure).toHaveText('3');
    await expect(corroborated).toContainText(/1\s*\/\s*3 species/);
});

// A week of Robin, Dunnock, Wren and Unknown bird captures. Each timeline answer carries a series
// for every compare species it was asked for, and the totals hold the Unknown bird captures, so
// what is not asked for falls into Other.
const withUnknown = [...species, { ...species[2], species: 'Unknown Bird', common_name: null, scientific_name: null, window_count: 9 }];
const perBucket: Record<string, number> = { Robin: 3, Dunnock: 2, Wren: 1, 'Unknown Bird': 2 };
function timelineFor(compare: string[]) {
    return {
        span: 'month', bucket: 'day', total_count: points.length * 8, window_start: start, window_end: end,
        points: points.map(point => ({ ...point, count: 8 })),
        compare_series: compare.map(name => ({
            species: name,
            points: points.map(point => ({ bucket_start: point.bucket_start, count: perBucket[name] ?? 0 })),
        })),
    };
}
async function trendLabels(page: import('@playwright/test').Page): Promise<string[] | undefined> {
    return page.locator('canvas[aria-label^="Captures over time"]').evaluate(node => {
        const chart = (node as HTMLCanvasElement & { __chartjs?: { data: { datasets: Array<{ label?: string }> } } }).__chartjs;
        return chart?.data.datasets.map(dataset => dataset.label ?? '');
    });
}

// The colour Captures over time and Species composition give Unknown bird: one bird, one colour.
async function unknownBirdColours(page: import('@playwright/test').Page): Promise<{ trend: string; composition: string }> {
    const trend = await page.locator('canvas[aria-label^="Captures over time"]').evaluate(node => {
        const chart = (node as HTMLCanvasElement & { __chartjs?: { data: { datasets: Array<{ label?: string; borderColor?: unknown }> } } }).__chartjs;
        return String(chart?.data.datasets.find(dataset => dataset.label === 'Unknown bird')?.borderColor ?? '');
    });
    const composition = await page.locator('canvas[aria-label="Species composition"]').evaluate(node => {
        const chart = (node as HTMLCanvasElement & { __chartjs?: { data: { labels?: unknown[]; datasets: Array<{ backgroundColor?: unknown }> } } }).__chartjs;
        const index = chart?.data.labels?.indexOf('Unknown bird') ?? -1;
        const colours = chart?.data.datasets[0]?.backgroundColor;
        return Array.isArray(colours) && index >= 0 ? String(colours[index]) : '';
    });
    return { trend, composition };
}

for (const view of ['owner', 'guest'] as const) {
    test(`Include Unknown bird asks Captures over time again with its own series, without reloading the rankings (${view}, #1176)`, async ({ page }) => {
        let rankings = 0;
        const asked: string[][] = [];
        await page.route('**/api/leaderboard/species?*', route => {
            rankings += 1;
            return route.fulfill({ json: { span: 'month', species: withUnknown, window_start: start, window_end: end } });
        });
        await page.route('**/api/stats/detections/timeline?*', route => {
            const compare = new URL(route.request().url()).searchParams.getAll('compare_species');
            asked.push(compare);
            return route.fulfill({ json: timelineFor(compare) });
        });
        await page.goto(`/browser-tests/species-charts.html${view === 'guest' ? '?guest' : ''}`);

        await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Other']);
        expect(asked.at(-1)).toEqual(['Robin', 'Dunnock', 'Wren']);
        // The page loaded before this test's routes may still have asked through them; count from here.
        rankings = 0;
        asked.length = 0;

        await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();
        await expect.poll(() => asked.at(-1)).toEqual(['Robin', 'Dunnock', 'Wren', 'Unknown Bird']);
        await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Unknown bird']);
        const legend = page.getByRole('group', { name: 'Series in this chart' });
        await expect(legend.getByRole('button', { name: 'Hide Unknown bird', exact: true })).toBeVisible();
        await expect(legend.getByRole('button', { name: 'Hide Other', exact: true })).toHaveCount(0);
        await page.locator('canvas[aria-label="Species composition"]').scrollIntoViewIfNeeded();
        await expect.poll(async () => {
            const { trend, composition } = await unknownBirdColours(page);
            return trend !== '' && trend === composition;
        }).toBe(true);

        await page.getByRole('checkbox', { name: 'Include Unknown bird' }).uncheck();
        await expect.poll(() => asked.at(-1)).toEqual(['Robin', 'Dunnock', 'Wren']);
        await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Other']);
        // Only the timeline was read again: the rankings on screen already hold Unknown bird.
        expect(rankings).toBe(0);
        expect(asked).toEqual([['Robin', 'Dunnock', 'Wren', 'Unknown Bird'], ['Robin', 'Dunnock', 'Wren']]);
    });
}

async function trendSeriesColours(page: Page): Promise<Record<string, string>> {
    return page.locator('canvas[aria-label^="Captures over time"]').evaluate(node => {
        const chart = (node as HTMLCanvasElement & { __chartjs?: { data: { datasets: Array<{ label?: string; borderColor?: unknown }> } } }).__chartjs;
        const map: Record<string, string> = {};
        for (const dataset of chart?.data.datasets ?? []) {
            if (dataset.label) map[dataset.label] = String(dataset.borderColor ?? '');
        }
        return map;
    });
}

async function compositionSeriesColours(page: Page): Promise<Record<string, string>> {
    return page.locator('canvas[aria-label="Species composition"]').evaluate(node => {
        const chart = (node as HTMLCanvasElement & { __chartjs?: { data: { labels?: unknown[]; datasets: Array<{ backgroundColor?: unknown }> } } }).__chartjs;
        const map: Record<string, string> = {};
        const labels = chart?.data.labels ?? [];
        const colours = chart?.data.datasets[0]?.backgroundColor;
        if (Array.isArray(colours)) {
            labels.forEach((label, index) => {
                map[String(label)] = String(colours[index] ?? '');
            });
        }
        return map;
    });
}

async function wallShareColours(page: Page): Promise<Record<string, string>> {
    return page.locator('[data-capture-wall-key] li').evaluateAll(items => {
        const map: Record<string, string> = {};
        for (const item of items) {
            const swatch = item.querySelector('span');
            if (!swatch) continue;
            // Read the species name text node right after the swatch span.
            const label = (item.childNodes[1]?.textContent ?? '').trim();
            if (label) map[label] = getComputedStyle(swatch).backgroundColor;
        }
        return map;
    });
}

function rgbStringToHex(value: string): string {
    if (value.startsWith('#')) return value.toLowerCase();
    const match = value.match(/rgb\(\s*(\d+),\s*(\d+),\s*(\d+)\s*\)/i);
    if (!match) return value.toLowerCase();
    return `#${[match[1], match[2], match[3]].map(n => Number(n).toString(16).padStart(2, '0')).join('')}`;
}

test('a high-count Unknown bird uses its own neutral colour across all charts and never shifts any of seven named species (#1176)', async ({ page }) => {
    const sevenNamed = [
        { species: 'Great Tit', count: 420 },
        { species: 'Blue Tit', count: 210 },
        { species: 'Robin', count: 150 },
        { species: 'Dunnock', count: 110 },
        { species: 'House Sparrow', count: 90 },
        { species: 'Wren', count: 65 },
        { species: 'Goldfinch', count: 40 },
    ];
    const rankingRows = [
        sevenNamed[0],
        { species: 'Unknown Bird', count: 357 },
        ...sevenNamed.slice(1),
    ].map(({ species: name, count }) => ({
        ...species[0],
        species: name,
        common_name: name === 'Unknown Bird' ? null : name,
        scientific_name: name === 'Unknown Bird' ? null : name,
        window_count: count,
    }));
    const perSpeciesBucket: Record<string, number> = {
        'Great Tit': 6, 'Unknown Bird': 5, 'Blue Tit': 4, Robin: 3, Dunnock: 2, 'House Sparrow': 2, Wren: 1, Goldfinch: 1,
    };
    const bucketTotal = Object.values(perSpeciesBucket).reduce((sum, n) => sum + n, 0);
    const asked: string[][] = [];
    await page.route('**/api/leaderboard/species?*', route =>
        route.fulfill({ json: { span: 'week', species: rankingRows, window_start: start, window_end: end } })
    );
    await page.route('**/api/stats/detections/timeline?*', route => {
        const compare = new URL(route.request().url()).searchParams.getAll('compare_species');
        asked.push(compare);
        return route.fulfill({ json: {
            span: 'week', bucket: 'day', total_count: points.length * bucketTotal, window_start: start, window_end: end,
            points: points.map(point => ({ ...point, count: bucketTotal })),
            compare_series: compare.map(name => ({
                species: name,
                points: points.map(point => ({ bucket_start: point.bucket_start, count: perSpeciesBucket[name] ?? 0 })),
            })),
        } });
    });

    await page.goto('/browser-tests/species-charts.html');
    const trend = page.locator('canvas[aria-label^="Captures over time"]');
    const donut = page.locator('canvas[aria-label="Species composition"]');
    await trend.scrollIntoViewIfNeeded();
    const namedLabels = sevenNamed.map(row => row.species);
    await expect.poll(() => trendLabels(page)).toEqual([...namedLabels, 'Other']);
    await donut.scrollIntoViewIfNeeded();
    await expect.poll(async () => Object.keys(await compositionSeriesColours(page))).toEqual(namedLabels);

    const untickedTrend = await trendSeriesColours(page);
    const untickedComposition = await compositionSeriesColours(page);
    const untickedWall = await wallShareColours(page);
    for (const name of namedLabels) {
        expect(untickedTrend[name]).toBeTruthy();
        expect(untickedComposition[name]).toBe(untickedTrend[name]);
    }
    expect(untickedComposition['Other']).toBeUndefined();

    await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();
    await expect.poll(() => asked.at(-1)).toEqual([...namedLabels, 'Unknown Bird']);
    await trend.scrollIntoViewIfNeeded();
    await expect.poll(() => trendLabels(page)).toEqual([...namedLabels, 'Unknown bird']);
    await donut.scrollIntoViewIfNeeded();
    await expect.poll(async () => Object.keys(await compositionSeriesColours(page))).toEqual([...namedLabels, 'Unknown bird']);

    const tickedTrend = await trendSeriesColours(page);
    const tickedComposition = await compositionSeriesColours(page);
    const tickedWall = await wallShareColours(page);

    // Every named species keeps its exact colour with Include Unknown bird ticked, and Other is 0.
    for (const name of namedLabels) {
        expect(tickedTrend[name], `timeline ${name}`).toBe(untickedTrend[name]);
        expect(tickedComposition[name], `composition ${name}`).toBe(untickedComposition[name]);
    }
    for (const name of namedLabels.slice(0, 6)) {
        expect(tickedWall[name], `wall ${name}`).toBe(untickedWall[name]);
    }
    expect(tickedTrend['Other']).toBeUndefined();
    expect(tickedComposition['Other']).toBeUndefined();

    // Unknown bird wears the same quiet mid-tone neutral colour (with its subtle hatch) in Captures over time, Species composition and the capture wall.
    const unknownTrendHex = rgbStringToHex(tickedTrend['Unknown bird']);
    const unknownCompositionHex = rgbStringToHex(tickedComposition['Unknown bird']);
    const unknownWallHex = rgbStringToHex(tickedWall['Unknown bird']);
    expect(unknownTrendHex).toBe('#7b8ca2');
    expect(unknownCompositionHex).toBe(unknownTrendHex);
    expect(unknownWallHex).toBe(unknownTrendHex);
    const unknownSegmentBg = await page.locator('[data-capture-wall-segment="species"]').last().evaluate(node => getComputedStyle(node).backgroundImage);
    expect(unknownSegmentBg).toContain('repeating-linear-gradient');

    // Switching to light mode keeps all three charts agreed on the light neutral token.
    await page.getByRole('button', { name: 'Toggle theme' }).click();
    await trend.scrollIntoViewIfNeeded();
    await expect.poll(async () => rgbStringToHex((await trendSeriesColours(page))['Unknown bird'] ?? '')).toBe('#64748b');
    await donut.scrollIntoViewIfNeeded();
    await expect.poll(async () => rgbStringToHex((await compositionSeriesColours(page))['Unknown bird'] ?? '')).toBe('#64748b');
    await expect.poll(async () => rgbStringToHex((await wallShareColours(page))['Unknown bird'] ?? '')).toBe('#64748b');
});

test('with more than seven named species plus Unknown bird, Other holds only the extra named species in its own muted slate (#1176)', async ({ page }) => {
    const nineNamed = [
        { species: 'Great Tit', count: 420 },
        { species: 'Blue Tit', count: 210 },
        { species: 'Robin', count: 150 },
        { species: 'Dunnock', count: 110 },
        { species: 'House Sparrow', count: 90 },
        { species: 'Wren', count: 65 },
        { species: 'Goldfinch', count: 40 },
        { species: 'Chaffinch', count: 20 },
        { species: 'Greenfinch', count: 10 },
    ];
    const rankingRows = [
        { species: 'Unknown Bird', count: 357 },
        ...nineNamed,
    ].map(({ species: name, count }) => ({
        ...species[0],
        species: name,
        common_name: name === 'Unknown Bird' ? null : name,
        scientific_name: name === 'Unknown Bird' ? null : name,
        window_count: count,
    }));
    const perSpeciesBucket: Record<string, number> = {
        'Unknown Bird': 5, 'Great Tit': 6, 'Blue Tit': 4, Robin: 3, Dunnock: 2, 'House Sparrow': 2, Wren: 1, Goldfinch: 1, Chaffinch: 1, Greenfinch: 1,
    };
    const bucketTotal = Object.values(perSpeciesBucket).reduce((sum, n) => sum + n, 0);
    await page.route('**/api/leaderboard/species?*', route =>
        route.fulfill({ json: { span: 'week', species: rankingRows, window_start: start, window_end: end } })
    );
    await page.route('**/api/stats/detections/timeline?*', route => {
        const compare = new URL(route.request().url()).searchParams.getAll('compare_species');
        return route.fulfill({ json: {
            span: 'week', bucket: 'day', total_count: points.length * bucketTotal, window_start: start, window_end: end,
            points: points.map(point => ({ ...point, count: bucketTotal })),
            compare_series: compare.map(name => ({
                species: name,
                points: points.map(point => ({ bucket_start: point.bucket_start, count: perSpeciesBucket[name] ?? 0 })),
            })),
        } });
    });

    await page.goto('/browser-tests/species-charts.html');
    await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();
    const topSeven = nineNamed.slice(0, 7).map(row => row.species);
    await page.locator('canvas[aria-label^="Captures over time"]').scrollIntoViewIfNeeded();
    await expect.poll(() => trendLabels(page)).toEqual([...topSeven, 'Unknown bird', 'Other']);
    await page.locator('canvas[aria-label="Species composition"]').scrollIntoViewIfNeeded();
    await expect.poll(async () => Object.keys(await compositionSeriesColours(page))).toEqual([...topSeven, 'Unknown bird', 'Other']);

    const trendColours = await trendSeriesColours(page);
    const compositionColours = await compositionSeriesColours(page);
    expect(trendColours['Unknown bird']).not.toBe(trendColours['Other']);
    expect(compositionColours['Unknown bird']).toBe(trendColours['Unknown bird']);
    expect(compositionColours['Other']).toBe(trendColours['Other']);
});

test('high contrast keeps capture-wall share-bar fills, hatch and readable ink alongside cyan outlines (#1176)', async ({ page }) => {
    const sevenNamed = [
        { species: 'Great Tit', count: 420 },
        { species: 'Blue Tit', count: 210 },
        { species: 'Robin', count: 150 },
        { species: 'Dunnock', count: 110 },
        { species: 'House Sparrow', count: 90 },
        { species: 'Wren', count: 65 },
        { species: 'Goldfinch', count: 40 },
    ];
    const rankingRows = [
        sevenNamed[0],
        { species: 'Unknown Bird', count: 357 },
        ...sevenNamed.slice(1),
    ].map(({ species: name, count }) => ({
        ...species[0],
        species: name,
        common_name: name === 'Unknown Bird' ? null : name,
        scientific_name: name === 'Unknown Bird' ? null : name,
        window_count: count,
    }));
    const perSpeciesBucket: Record<string, number> = {
        'Great Tit': 6, 'Unknown Bird': 5, 'Blue Tit': 4, Robin: 3, Dunnock: 2, 'House Sparrow': 2, Wren: 1, Goldfinch: 1,
    };
    const bucketTotal = Object.values(perSpeciesBucket).reduce((sum, n) => sum + n, 0);
    await page.addInitScript(() => {
        localStorage.setItem('accessibility_device', JSON.stringify({ highContrast: true }));
        document.documentElement.classList.add('high-contrast', 'dark');
    });
    await page.route('**/api/leaderboard/species?*', route =>
        route.fulfill({ json: { span: 'week', species: rankingRows, window_start: start, window_end: end } })
    );
    await page.route('**/api/stats/detections/timeline?*', route => {
        const compare = new URL(route.request().url()).searchParams.getAll('compare_species');
        return route.fulfill({ json: {
            span: 'week', bucket: 'day', total_count: points.length * bucketTotal, window_start: start, window_end: end,
            points: points.map(point => ({ ...point, count: bucketTotal })),
            compare_series: compare.map(name => ({
                species: name,
                points: points.map(point => ({ bucket_start: point.bucket_start, count: perSpeciesBucket[name] ?? 0 })),
            })),
        } });
    });

    await page.goto('/browser-tests/species-charts.html');
    await page.evaluate(() => document.documentElement.classList.add('high-contrast', 'dark'));
    await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();

    const segments = page.locator('[data-capture-wall-segment]');
    await expect(segments).toHaveCount(8);
    const computed = await segments.evaluateAll(nodes =>
        nodes.map(node => {
            const style = getComputedStyle(node);
            const share = node.querySelector('.segment-share');
            const shareStyle = share ? getComputedStyle(share) : null;
            return {
                label: node.getAttribute('aria-label') ?? '',
                bg: style.backgroundColor,
                color: style.color,
                bgImage: style.backgroundImage,
                borderColor: style.borderTopColor,
                shareBg: shareStyle?.backgroundColor ?? '',
                shareColor: shareStyle?.color ?? '',
            };
        })
    );

    const unknownSeg = computed.find(item => item.label.startsWith('Unknown bird'));
    expect(unknownSeg).toBeDefined();
    expect(rgbStringToHex(unknownSeg!.bg)).toBe('#c8c8c8');
    expect(rgbStringToHex(unknownSeg!.color)).toBe('#000000');
    expect(unknownSeg!.bgImage).toContain('repeating-linear-gradient');
    expect(rgbStringToHex(unknownSeg!.borderColor)).toBe('#00ffff');
    expect(rgbStringToHex(unknownSeg!.shareBg)).toBe('#000000');
    expect(rgbStringToHex(unknownSeg!.shareColor)).toBe('#ffffff');

    const greatTitSeg = computed.find(item => item.label.startsWith('Great Tit'));
    expect(greatTitSeg).toBeDefined();
    expect(rgbStringToHex(greatTitSeg!.bg)).toBe('#3987e5');
    expect(rgbStringToHex(greatTitSeg!.color)).toBe('#000000');
    expect(rgbStringToHex(greatTitSeg!.borderColor)).toBe('#00ffff');
    expect(rgbStringToHex(greatTitSeg!.shareBg)).toBe('#000000');
    expect(rgbStringToHex(greatTitSeg!.shareColor)).toBe('#ffffff');

    // No share-bar segment collapses to black on the black high-contrast track.
    for (const seg of computed) {
        expect(rgbStringToHex(seg.bg), seg.label).not.toBe('#000000');
    }

    await page.locator('canvas[aria-label^="Captures over time"]').scrollIntoViewIfNeeded();
    await expect.poll(async () => rgbStringToHex((await trendSeriesColours(page))['Unknown bird'] ?? '')).toBe('#c8c8c8');
    await page.locator('canvas[aria-label="Species composition"]').scrollIntoViewIfNeeded();
    await expect.poll(async () => rgbStringToHex((await compositionSeriesColours(page))['Unknown bird'] ?? '')).toBe('#c8c8c8');
});

test('the capture wall hero names Unknown bird when it has the most visits and Include Unknown bird is ticked (#1176)', async ({ page }) => {
    const rankingRows = [
        { species: 'Unknown Bird', count: 357 },
        { species: 'Great Tit', count: 320 },
        { species: 'Blue Tit', count: 180 },
    ].map(({ species: name, count }) => ({
        ...species[0],
        species: name,
        common_name: name === 'Unknown Bird' ? null : name,
        scientific_name: name === 'Unknown Bird' ? null : name,
        window_count: count,
    }));
    await page.route('**/api/leaderboard/species?*', route =>
        route.fulfill({ json: { span: 'week', species: rankingRows, window_start: start, window_end: end } })
    );

    await page.goto('/browser-tests/species-charts.html');
    const wallHeader = page.locator('[data-capture-wall] header');
    await expect(wallHeader.getByRole('heading', { level: 2 })).toHaveText('Great Tit');
    await expect(wallHeader).toContainText('320');

    await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();
    await expect(wallHeader.getByRole('heading', { level: 2 })).toHaveText('Unknown bird');
    await expect(wallHeader).toContainText('357');
});

test('the Unknown bird hatch stays strictly inside current-frame geometry during chart animations (#1176)', async ({ page }) => {
    const rankingRows = [
        { species: 'Great Tit', count: 420 },
        { species: 'Unknown Bird', count: 357 },
        { species: 'Blue Tit', count: 210 },
        { species: 'Robin', count: 150 },
    ].map(({ species: name, count }) => ({
        ...species[0],
        species: name,
        common_name: name === 'Unknown Bird' ? null : name,
        scientific_name: name === 'Unknown Bird' ? null : name,
        window_count: count,
    }));
    const perSpeciesBucket: Record<string, number> = {
        'Great Tit': 6, 'Unknown Bird': 5, 'Blue Tit': 4, Robin: 3,
    };
    const bucketTotal = Object.values(perSpeciesBucket).reduce((sum, n) => sum + n, 0);
    await page.route('**/api/leaderboard/species?*', route =>
        route.fulfill({ json: { span: 'week', species: rankingRows, window_start: start, window_end: end } })
    );
    await page.route('**/api/stats/detections/timeline?*', route => {
        const compare = new URL(route.request().url()).searchParams.getAll('compare_species');
        return route.fulfill({ json: {
            span: 'week', bucket: 'day', total_count: points.length * bucketTotal, window_start: start, window_end: end,
            points: points.map(point => ({ ...point, count: bucketTotal })),
            compare_series: compare.map(name => ({
                species: name,
                points: points.map(point => ({ bucket_start: point.bucket_start, count: perSpeciesBucket[name] ?? 0 })),
            })),
        } });
    });

    await page.goto('/browser-tests/species-charts.html');
    await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();
    const donut = page.locator('canvas[aria-label="Species composition"]');
    await donut.scrollIntoViewIfNeeded();
    await expect.poll(async () => Object.keys(await compositionSeriesColours(page))).toEqual(['Great Tit', 'Blue Tit', 'Robin', 'Unknown bird']);
    await page.waitForTimeout(350);

    // Hide Great Tit to trigger a real 250ms Chart.js doughnut animation and sample mid-flight frames.
    const probePromise = donut.evaluate(node => new Promise<{ frames: number; spillOnNamed: number }>((resolve) => {
        const canvas = node as HTMLCanvasElement & {
            __chartjs?: {
                currentDevicePixelRatio: number;
                data: { datasets: Array<{ backgroundColor?: string[] }> };
                getDatasetMeta: (index: number) => {
                    data: Array<{ getProps: (props: string[], final?: boolean) => Record<string, number> }>;
                };
            };
        };
        const ctx = canvas.getContext('2d');
        const hexToRgb = (hex: string) => [
            parseInt(hex.slice(1, 3), 16),
            parseInt(hex.slice(3, 5), 16),
            parseInt(hex.slice(5, 7), 16),
        ];
        let frames = 0;
        let spillOnNamed = 0;
        const started = performance.now();
        function sample() {
            const chart = canvas.__chartjs;
            if (chart && ctx) {
                const dpr = chart.currentDevicePixelRatio || 1;
                const meta = chart.getDatasetMeta(0);
                const colours = chart.data.datasets[0]?.backgroundColor ?? [];
                // Check interior midpoints of visible named slices (Blue Tit = 1, Robin = 2) at current-frame angles.
                for (const sliceIndex of [1, 2]) {
                    const arc = meta.data[sliceIndex];
                    const colour = colours[sliceIndex];
                    if (!arc || typeof colour !== 'string' || !colour.startsWith('#')) continue;
                    const p = arc.getProps(['x', 'y', 'startAngle', 'endAngle', 'innerRadius', 'outerRadius'], false);
                    const sweep = p.endAngle - p.startAngle;
                    if (sweep < 0.25) continue;
                    const [er, eg, eb] = hexToRgb(colour);
                    // Sample a small grid near the outer half of the named slice (away from the centered % label and borders).
                    const r = p.innerRadius + (p.outerRadius - p.innerRadius) * 0.78;
                    for (const frac of [0.2, 0.35, 0.65, 0.8]) {
                        const angle = p.startAngle + sweep * frac;
                        const px = Math.round((p.x + Math.cos(angle) * r) * dpr);
                        const py = Math.round((p.y + Math.sin(angle) * r) * dpr);
                        const [dr, dg, db, da] = ctx.getImageData(px, py, 1, 1).data;
                        if (da > 200 && (Math.abs(dr - er) > 8 || Math.abs(dg - eg) > 8 || Math.abs(db - eb) > 8)) {
                            spillOnNamed += 1;
                        }
                    }
                }
                frames += 1;
            }
            if (performance.now() - started < 320) requestAnimationFrame(sample);
            else resolve({ frames, spillOnNamed });
        }
        requestAnimationFrame(sample);
    }));

    await page.getByRole('group', { name: 'Species composition' }).getByRole('button', { name: 'Hide Great Tit' }).click();
    const result = await probePromise;
    expect(result.frames).toBeGreaterThan(2);
    expect(result.spillOnNamed).toBe(0);
});

test('a timeline answer for an earlier tick of Include Unknown bird never replaces a newer one (#1176)', async ({ page }) => {
    const asked: string[][] = [];
    let releaseFirstTick: () => void = () => undefined;
    const firstTickHeld = new Promise<void>(resolve => { releaseFirstTick = resolve; });
    let firstTickAnswered = false;
    await page.route('**/api/leaderboard/species?*', route => route.fulfill({ json: { span: 'month', species: withUnknown, window_start: start, window_end: end } }));
    await page.route('**/api/stats/detections/timeline?*', async route => {
        const compare = new URL(route.request().url()).searchParams.getAll('compare_species');
        asked.push(compare);
        // The first answer with Unknown bird arrives last of all.
        const held = compare.includes('Unknown Bird') && asked.filter(list => list.includes('Unknown Bird')).length === 1;
        if (held) await firstTickHeld;
        // The page may have given up on the held request; that answer then has nowhere to go.
        await route.fulfill({ json: timelineFor(compare) }).catch(() => undefined);
        if (held) firstTickAnswered = true;
    });
    await page.reload();
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Other']);

    const box = page.getByRole('checkbox', { name: 'Include Unknown bird' });
    await box.check();
    await expect.poll(() => asked.filter(list => list.includes('Unknown Bird')).length).toBe(1);
    await box.uncheck();
    await box.check();
    await expect.poll(() => asked.filter(list => list.includes('Unknown Bird')).length).toBe(2);
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Unknown bird']);
    await box.uncheck();
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Other']);

    releaseFirstTick();
    await expect.poll(() => firstTickAnswered).toBe(true);
    await page.waitForTimeout(200);
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Other']);
    await expect(page.getByRole('group', { name: 'Series in this chart' }).getByRole('button', { name: 'Hide Unknown bird', exact: true })).toHaveCount(0);
});

test('ticking Include Unknown bird while the board is still reading its charts draws Unknown bird all the same (#1176)', async ({ page }) => {
    const asked: string[][] = [];
    let reloaded = false;
    let loadHeld = false;
    let releaseLoad: () => void = () => undefined;
    const loadAnswer = new Promise<void>(resolve => { releaseLoad = resolve; });
    await page.route('**/api/leaderboard/species?*', route => route.fulfill({ json: { span: 'month', species: withUnknown, window_start: start, window_end: end } }));
    await page.route('**/api/stats/detections/timeline?*', async route => {
        const compare = new URL(route.request().url()).searchParams.getAll('compare_species');
        if (!reloaded) return route.fulfill({ json: timelineFor(compare) });
        asked.push(compare);
        // The load has chosen its compare species and waits for its chart while the box is ticked.
        if (asked.length === 1) {
            loadHeld = true;
            await loadAnswer;
        }
        await route.fulfill({ json: timelineFor(compare) }).catch(() => undefined);
    });
    reloaded = true;
    await page.reload();
    await expect.poll(() => loadHeld).toBe(true);
    expect(asked[0]).toEqual(['Robin', 'Dunnock', 'Wren']);

    await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();
    await expect.poll(() => asked.at(-1)).toEqual(['Robin', 'Dunnock', 'Wren', 'Unknown Bird']);
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Unknown bird']);

    // The load's answer, chosen before the tick, arrives last and has nowhere to go.
    releaseLoad();
    await page.waitForTimeout(200);
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Unknown bird']);
});

test('a refill read asked for before a tick of Include Unknown bird cannot bring back the old series (#1176)', async ({ page }) => {
    const saved: Array<{ id: number; refilled_at: string; camera_name: string | null; note: string | null }> = [];
    let refillReadHeld = false;
    let refillReadAnswered = false;
    let releaseRefillRead: () => void = () => undefined;
    const refillReadAnswer = new Promise<void>(resolve => { releaseRefillRead = resolve; });
    await page.route('**/api/leaderboard/species?*', route => route.fulfill({ json: { span: 'month', species: withUnknown, window_start: start, window_end: end } }));
    await page.route('**/api/refills/cameras', route => route.fulfill({ json: { cameras: ['birdcam'], source: 'chosen' } }));
    await page.route('**/api/refills', async route => {
        const body = route.request().postDataJSON() as { refilled_at: string; camera_name: string | null; note: string | null };
        const refill = { id: 40 + saved.length, refilled_at: body.refilled_at, camera_name: body.camera_name, note: body.note };
        saved.push(refill);
        await route.fulfill({ status: 201, json: { outcome: 'recorded', refill: { ...refill, source: 'manual', source_event_id: null, created_at: refill.refilled_at } } });
    });
    await page.route('**/api/stats/detections/timeline?*', async route => {
        const compare = new URL(route.request().url()).searchParams.getAll('compare_species');
        const answer = { ...timelineFor(compare), refills: [...saved], latest_refill: saved.at(-1) ?? null };
        // The read after the write still asks for the series on screen before the tick; it answers last.
        const held = saved.length > 0 && !refillReadHeld && !compare.includes('Unknown Bird');
        if (held) {
            refillReadHeld = true;
            await refillReadAnswer;
        }
        await route.fulfill({ json: answer }).catch(() => undefined);
        if (held) refillReadAnswered = true;
    });
    await page.goto('/browser-tests/species-charts.html?cameras=birdcam');
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Other']);

    await page.getByRole('button', { name: 'Record a refill' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Filled at').fill('2026-09-05T07:15');
    await dialog.getByRole('button', { name: 'Record refill' }).click();
    await expect.poll(() => refillReadHeld).toBe(true);

    await page.getByRole('checkbox', { name: 'Include Unknown bird' }).check();
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Unknown bird']);
    await expect(page.locator('[data-leaderboard-refill-key]')).toBeVisible();

    releaseRefillRead();
    await expect.poll(() => refillReadAnswered).toBe(true);
    await page.waitForTimeout(200);
    await expect.poll(() => trendLabels(page)).toEqual(['Robin', 'Dunnock', 'Wren', 'Unknown bird']);
    await expect(page.locator('[data-leaderboard-refill-key]')).toBeVisible();
});

test('while Today loads, the rows and charts on screen keep the name of the period they counted', async ({ page }) => {
    let answer: () => void = () => undefined;
    const held = new Promise<void>(resolve => { answer = resolve; });
    await page.route('**/api/leaderboard/species?span=today', async route => {
        await held;
        await route.fulfill({ json: todayRanking(species) });
    });
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Last 30 days');
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Today', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Last 30 days');
    await expect(page.locator('[data-leaderboard-rankings-window]')).not.toContainText('Today');
    await expect(page.locator('[data-leaderboard-analytics-window]')).not.toContainText('Today');
    answer();
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Today');
    await expect(page.locator('[data-leaderboard-analytics-window]')).toContainText('Today');
});

// The 7 days open at midnight too, so they straddle it as Today does.
for (const [span, name] of [['today', 'Today'], ['week', 'Last 7 days']] as const) test(`a ${name} load answered either side of midnight is asked again, and shows one window throughout`, async ({ page }) => {
    const yesterday = '2026-09-07T23:00:00Z';
    const today = '2026-09-08T23:00:00Z';
    const todayEnd = '2026-09-09T00:10:00Z';
    let rankings = 0;
    await page.route(`**/api/leaderboard/species?span=${span}`, route => {
        rankings += 1;
        // The first ranking was read a moment before midnight; the charts after it.
        return route.fulfill({ json: todayRanking(species, { span, window_start: rankings === 1 ? yesterday : today, window_end: todayEnd }) });
    });
    await page.route(url => url.pathname === '/api/stats/detections/timeline' && url.searchParams.get('span') === span, route => route.fulfill({ json: {
        span, bucket: span === 'today' ? 'hour' : 'day', points: [], total_count: 0, window_start: today, window_end: todayEnd,
    } }));
    await page.route(url => url.pathname === '/api/stats/detections/activity-heatmap' && url.searchParams.get('span') === span, route => route.fulfill({ json: {
        span, window_start: today, window_end: todayEnd, total_count: 0, max_cell_count: 0, cells: [],
    } }));
    await page.getByRole('button', { name, exact: true }).click();
    const rankingsWindow = page.locator('[data-leaderboard-rankings-window]');
    await expect(rankingsWindow).toContainText(name);
    await expect.poll(() => rankings).toBe(2);
    // The rankings, the wall and the charts all name the one window that was accepted.
    const accepted = (await rankingsWindow.textContent())?.trim() ?? '';
    await expect(page.locator('[data-leaderboard-analytics-window]')).toHaveText(accepted);
    await expect(page.locator('[data-capture-wall] header p').first()).toContainText(accepted);
    await page.waitForTimeout(500);
    expect(rankings).toBe(2);
});

test('a Today that straddles midnight on every try is refused, and the last period stays whole', async ({ page }) => {
    let heard = 0;
    await page.route('**/api/leaderboard/species?span=today', route => route.fulfill({ json: todayRanking(species, { window_start: '2026-09-07T23:00:00Z' }) }));
    await page.route(url => url.pathname === '/api/audio/species', route => {
        if (url_span(route) === 'today') heard += 1;
        // Heard always answers for the next day, so no try ever agrees.
        return route.fulfill({ json: { span: url_span(route), species: [], window_start: url_span(route) === 'today' ? '2026-09-08T23:00:00Z' : start, window_end: end, previous_window_complete: false } });
    });
    await page.goto('/browser-tests/species-charts.html?birdnet');
    const rankingsWindow = page.locator('[data-leaderboard-rankings-window]');
    await expect(rankingsWindow).toContainText('Last 30 days');
    const before = await page.locator('[data-leaderboard-rankings]').textContent();
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.getByRole('alert')).toContainText('The day changed while the Leaderboard was loading');
    expect(heard).toBe(3);
    await expect(rankingsWindow).toContainText('Last 30 days');
    expect(await page.locator('[data-leaderboard-rankings]').textContent()).toBe(before);
});

test('switching to Today keeps the last period whole until Seen and Heard have both answered', async ({ page }) => {
    let answer: () => void = () => undefined;
    const heardHeld = new Promise<void>(resolve => { answer = resolve; });
    const calls = (span: string | null) => span === 'today'
        ? [{ species: 'Robin', scientific_name: 'Robin', heard_count: 1, heard_prev_count: 0, heard_delta: 1, heard_percent: 0, avg_confidence: 0.8 }]
        : [{ species: 'Robin', scientific_name: 'Robin', heard_count: 50, heard_prev_count: 40, heard_delta: 10, heard_percent: 25, avg_confidence: 0.8 }];
    await page.route('**/api/leaderboard/species?span=today', route => route.fulfill({ json: todayRanking([{ ...species[0], window_count: 2, window_prev_count: 0 }]) }));
    await page.route(url => url.pathname === '/api/audio/species', async route => {
        const span = url_span(route);
        if (span === 'today') await heardHeld;
        await route.fulfill({ json: { span, species: calls(span), window_start: start, window_end: end, previous_window_complete: false } });
    });
    await page.goto('/browser-tests/species-charts.html?birdnet');
    await page.locator('[data-leaderboard-source="both"]').first().click();
    const rankings = page.locator('[data-leaderboard-rankings]');
    // Robin: 22 captures beside 50 calls over the last 30 days.
    await expect(rankings).toContainText('Robin2250');
    const before = await rankings.textContent();
    const dates = await page.locator('[data-leaderboard-rankings-window]').textContent();

    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Today', exact: true })).toHaveAttribute('aria-pressed', 'true');
    // Seen has answered for today; Heard has not, so nothing of either is shown yet.
    await page.waitForTimeout(300);
    expect(await rankings.textContent()).toBe(before);
    await expect(page.locator('[data-leaderboard-rankings-window]')).toHaveText(dates ?? '');

    answer();
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Today');
    // Today's 2 captures beside today's 1 call, never today's captures beside 30 days of calls.
    await expect(rankings).toContainText('Robin21');
    await expect(rankings).not.toContainText('Robin250');
});

function url_span(route: { request(): { url(): string } }): string | null {
    return new URL(route.request().url()).searchParams.get('span');
}

test('a one-species grid answered for another day replaces the old period\'s grid with an honest gap', async ({ page }) => {
    await page.locator('[data-leaderboard-heatmap-species]').getByRole('button', { name: 'Robin', exact: true }).click();
    const grid = page.getByRole('grid', { name: /Activity by weekday and hour/ });
    await expect(grid).toBeVisible();
    await page.route('**/api/leaderboard/species?span=today', route => route.fulfill({ json: todayRanking(species) }));
    await page.route(url => url.pathname === '/api/stats/detections/activity-heatmap' && url.searchParams.get('span') === 'today' && url.searchParams.has('species'), route => route.fulfill({ json: {
        span: 'today', species: 'Robin', window_start: '2026-08-31T23:00:00Z', window_end: end, total_count: 9, max_cell_count: 9,
        cells: [{ day_of_week: 1, hour: 8, count: 9 }],
    } }));
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Today');
    await expect(page.getByText('That species’ activity could not be loaded.')).toBeVisible();
    await expect(grid).toHaveCount(0);
});

test('Today charts that answer for another day on every try are taken down with a retry', async ({ page }) => {
    let charts = 0;
    await page.route('**/api/leaderboard/species?span=today', route => route.fulfill({ json: todayRanking(species) }));
    await page.route(url => url.pathname === '/api/stats/detections/timeline' && url.searchParams.get('span') === 'today', route => {
        charts += 1;
        return route.fulfill({ json: { span: 'today', bucket: 'hour', points, total_count: 54, window_start: '2026-09-02T00:00:00Z', window_end: end } });
    });
    await expect(page.locator('canvas[aria-label^="Captures over time"]')).toBeVisible();
    await page.getByRole('button', { name: 'Today', exact: true }).click();
    const notice = page.locator('[data-leaderboard-charts-day-changed]');
    await expect(notice).toContainText('The day changed while the charts were loading');
    await expect(notice.getByRole('button', { name: 'Retry' })).toBeVisible();
    expect(charts).toBe(3);
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Today');
    // Neither the last period's charts nor the other day's are left on screen.
    await expect(page.locator('canvas[aria-label^="Captures over time"]')).toHaveCount(0);
    await expect(page.getByRole('grid', { name: /Activity by weekday and hour/ })).toHaveCount(0);
});

/** Charts that count from the same start as a test's own week and month rankings, as one load's answers do. */
async function chartsCountFrom(page: Page, windows: Record<'week' | 'month', { start: string; end: string }>): Promise<void> {
    const answered = (route: Route) => {
        const span = url_span(route) === 'week' ? 'week' : 'month';
        return { span, window_start: windows[span].start, window_end: windows[span].end, total_count: 0 };
    };
    await page.route('**/api/stats/detections/timeline?*', route => route.fulfill({ json: { ...answered(route), bucket: 'day', points: [] } }));
    await page.route('**/api/stats/detections/activity-heatmap?*', route => route.fulfill({ json: { ...answered(route), max_cell_count: 0, cells: [] } }));
}

test('switching span aborts in-flight wall and portrait requests for the previous period and loads the new span (#1299)', async ({ page }) => {
    const monthStart = '2026-08-10T00:00:00Z';
    const monthEnd = '2026-09-08T00:00:00Z';
    const weekStart = '2026-09-02T00:00:00Z';
    const weekEnd = '2026-09-08T00:00:00Z';
    const spanCaptures = (prefix: string, anchorIso: string, count: number) => Array.from({ length: count }, (_, index) => ({
        frigate_event: `${prefix}-${index}`,
        display_name: species[index % 3].species,
        scientific_name: species[index % 3].species,
        score: 0.85,
        detection_time: new Date(Date.parse(anchorIso) - index * 3_600_000).toISOString(),
        camera_name: 'feeder',
        has_snapshot: true,
        has_clip: false,
    }));

    await page.addInitScript(() => {
        const tracked: Array<{ url: string; aborted: boolean }> = [];
        (window as unknown as { __trackedFetches?: typeof tracked }).__trackedFetches = tracked;
        const originalFetch = window.fetch.bind(window);
        window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            const entry = { url, aborted: Boolean(init?.signal?.aborted) };
            tracked.push(entry);
            init?.signal?.addEventListener('abort', () => {
                entry.aborted = true;
            }, { once: true });
            return originalFetch(input, init);
        };
    });

    let releaseMonthWall = () => {};
    let releaseMonthPortraits = () => {};
    let releaseWeekRankings = () => {};
    const monthWallHeld = new Promise<void>(resolve => { releaseMonthWall = resolve; });
    const monthPortraitsHeld = new Promise<void>(resolve => { releaseMonthPortraits = resolve; });
    const weekRankingsHeld = new Promise<void>(resolve => { releaseWeekRankings = resolve; });

    let monthWallRequested = false;
    let monthPortraitsRequested = false;
    let weekRankingsRequested = false;

    await chartsCountFrom(page, { week: { start: weekStart, end: weekEnd }, month: { start: monthStart, end: monthEnd } });
    await page.route('**/api/leaderboard/species?*', async route => {
        const spanParam = url_span(route);
        if (spanParam === 'week') {
            weekRankingsRequested = true;
            await weekRankingsHeld;
            await route.fulfill({ json: { span: 'week', species, window_start: weekStart, window_end: weekEnd } });
            return;
        }
        await route.fulfill({ json: { span: spanParam ?? 'month', species, window_start: monthStart, window_end: monthEnd } });
    });

    await page.route('**/api/leaderboard/portraits?*', async route => {
        const spanParam = url_span(route);
        if (spanParam === 'month') {
            monthPortraitsRequested = true;
            await monthPortraitsHeld;
            await route.fulfill({ json: {
                span: 'month',
                window_start: monthStart,
                portraits: [{
                    species: 'Robin',
                    scientific_name: 'Robin',
                    frigate_event: 'portrait-month-robin',
                    image_url: '/api/about/showcase/portrait-month-robin.jpg',
                    film_url: null,
                }],
            } });
            return;
        }
        await route.fulfill({ json: {
            span: spanParam ?? 'week',
            window_start: weekStart,
            portraits: [{
                species: 'Robin',
                scientific_name: 'Robin',
                frigate_event: 'portrait-week-robin',
                image_url: '/api/about/showcase/portrait-week-robin.jpg',
                film_url: null,
            }],
        } });
    });

    await page.route(url => url.pathname === '/api/events', async route => {
        const url = new URL(route.request().url());
        if (url.searchParams.get('start_date') === '2026-08-10') {
            monthWallRequested = true;
            await monthWallHeld;
            await route.fulfill({ json: spanCaptures('wall-month', '2026-09-07T20:00:00Z', 16) });
            return;
        }
        await route.fulfill({ json: spanCaptures('wall-week', '2026-09-07T20:00:00Z', 16) });
    });

    try {
        await page.goto('/browser-tests/species-charts.html');
        await expect.poll(() => monthWallRequested && monthPortraitsRequested).toBe(true);

        // Period A's wall and portraits are in flight while rankings for A have committed.
        // Switching to period B must immediately abort both in-flight period-A requests.
        await page.getByRole('button', { name: 'Last 7 days', exact: true }).click();
        await expect(page.getByRole('button', { name: 'Last 7 days', exact: true })).toHaveAttribute('aria-pressed', 'true');
        await expect.poll(() => weekRankingsRequested).toBe(true);

        await expect.poll(() => page.evaluate(() => {
            const tracked = (window as unknown as { __trackedFetches?: Array<{ url: string; aborted: boolean }> }).__trackedFetches ?? [];
            const monthPortraits = tracked.find(item => item.url.includes('/api/leaderboard/portraits') && item.url.includes('span=month'));
            const monthWall = tracked.find(item => item.url.includes('/api/events') && item.url.includes('start_date=2026-08-10'));
            return {
                portraitsAborted: monthPortraits?.aborted ?? false,
                wallAborted: monthWall?.aborted ?? false,
            };
        })).toEqual({ portraitsAborted: true, wallAborted: true });

        // Releasing the aborted period-A routes while period B rankings are still pending must not
        // paint period-A wall tiles or portraits.
        releaseMonthWall();
        releaseMonthPortraits();
        await page.waitForTimeout(150);
        await expect(page.locator('[data-capture-wall-event^="wall-month-"]')).toHaveCount(0);
        await expect(page.locator('[data-leaderboard-species-portrait="photo"] img[src*="portrait-month-robin"]')).toHaveCount(0);
        await expect(page.locator('[data-capture-wall-grid]').getByRole('status')).toHaveText('Loading photographs');

        // Once period B's rankings commit, period B's wall and portraits load cleanly.
        releaseWeekRankings();
        await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Last 7 days');
        await expect.poll(() => page.locator('[data-capture-wall-event^="wall-week-"]').count()).toBeGreaterThanOrEqual(8);
        await expect(page.locator('[data-capture-wall-event^="wall-month-"]')).toHaveCount(0);
        await expect(page.locator('[data-leaderboard-species-portrait="photo"] img[src*="portrait-week-robin"]').first()).toBeVisible();
        await expect(page.locator('[data-leaderboard-species-portrait="photo"] img[src*="portrait-month-robin"]')).toHaveCount(0);
    } finally {
        releaseMonthWall();
        releaseMonthPortraits();
        releaseWeekRankings();
    }
});

test('a delayed response for the previous span cannot overwrite wall or portraits after switching span (#1299)', async ({ page }) => {
    const monthStart = '2026-08-10T00:00:00Z';
    const monthEnd = '2026-09-08T00:00:00Z';
    const weekStart = '2026-09-02T00:00:00Z';
    const weekEnd = '2026-09-08T00:00:00Z';
    const spanCaptures = (prefix: string, anchorIso: string, count: number) => Array.from({ length: count }, (_, index) => ({
        frigate_event: `${prefix}-${index}`,
        display_name: species[index % 3].species,
        scientific_name: species[index % 3].species,
        score: 0.85,
        detection_time: new Date(Date.parse(anchorIso) - index * 3_600_000).toISOString(),
        camera_name: 'feeder',
        has_snapshot: true,
        has_clip: false,
    }));

    const monthWallPayload = spanCaptures('wall-month', '2026-09-07T20:00:00Z', 16);
    const monthPortraitsPayload = {
        span: 'month',
        window_start: monthStart,
        portraits: [{
            species: 'Robin',
            scientific_name: 'Robin',
            frigate_event: 'portrait-month-robin',
            image_url: '/api/about/showcase/portrait-month-robin.jpg',
            film_url: null,
        }],
    };

    // Simulate a late-arriving period-A response that resolves even after abort signal fires.
    await page.addInitScript(({ wallBody, portraitsBody }) => {
        const originalFetch = window.fetch.bind(window);
        let resolveStaleWall: (() => void) | null = null;
        let resolveStalePortraits: (() => void) | null = null;
        (window as unknown as {
            __staleState?: {
                wallStarted: boolean;
                portraitsStarted: boolean;
                resolveAll: () => void;
            };
        }).__staleState = {
            wallStarted: false,
            portraitsStarted: false,
            resolveAll: () => {
                resolveStaleWall?.();
                resolveStalePortraits?.();
            },
        };
        const state = (window as unknown as {
            __staleState: { wallStarted: boolean; portraitsStarted: boolean; resolveAll: () => void };
        }).__staleState;

        window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            if (url.includes('/api/events') && url.includes('start_date=2026-08-10')) {
                state.wallStarted = true;
                return new Promise<Response>(resolve => {
                    resolveStaleWall = () => resolve(new Response(JSON.stringify(wallBody), {
                        status: 200,
                        headers: { 'Content-Type': 'application/json' },
                    }));
                });
            }
            if (url.includes('/api/leaderboard/portraits') && url.includes('span=month')) {
                state.portraitsStarted = true;
                return new Promise<Response>(resolve => {
                    resolveStalePortraits = () => resolve(new Response(JSON.stringify(portraitsBody), {
                        status: 200,
                        headers: { 'Content-Type': 'application/json' },
                    }));
                });
            }
            return originalFetch(input, init);
        };
    }, { wallBody: monthWallPayload, portraitsBody: monthPortraitsPayload });

    let releaseWeekRankings = () => {};
    const weekRankingsHeld = new Promise<void>(resolve => { releaseWeekRankings = resolve; });
    let weekRankingsRequested = false;

    await chartsCountFrom(page, { week: { start: weekStart, end: weekEnd }, month: { start: monthStart, end: monthEnd } });
    await page.route('**/api/leaderboard/species?*', async route => {
        const spanParam = url_span(route);
        if (spanParam === 'week') {
            weekRankingsRequested = true;
            await weekRankingsHeld;
            await route.fulfill({ json: { span: 'week', species, window_start: weekStart, window_end: weekEnd } });
            return;
        }
        await route.fulfill({ json: { span: spanParam ?? 'month', species, window_start: monthStart, window_end: monthEnd } });
    });

    await page.route('**/api/leaderboard/portraits?*', async route => {
        await route.fulfill({ json: {
            span: 'week',
            window_start: weekStart,
            portraits: [{
                species: 'Robin',
                scientific_name: 'Robin',
                frigate_event: 'portrait-week-robin',
                image_url: '/api/about/showcase/portrait-week-robin.jpg',
                film_url: null,
            }],
        } });
    });

    await page.route(url => url.pathname === '/api/events', async route => {
        await route.fulfill({ json: spanCaptures('wall-week', '2026-09-07T20:00:00Z', 16) });
    });

    try {
        await page.goto('/browser-tests/species-charts.html');
        await expect.poll(() => page.evaluate(() => {
            const state = (window as unknown as { __staleState?: { wallStarted: boolean; portraitsStarted: boolean } }).__staleState;
            return Boolean(state?.wallStarted && state?.portraitsStarted);
        })).toBe(true);

        await page.getByRole('button', { name: 'Last 7 days', exact: true }).click();
        await expect.poll(() => weekRankingsRequested).toBe(true);

        // Force both delayed period-A promises to resolve while period B rankings are still pending.
        await page.evaluate(() => {
            (window as unknown as { __staleState?: { resolveAll: () => void } }).__staleState?.resolveAll();
        });
        await page.waitForTimeout(150);

        await expect(page.locator('[data-capture-wall-event^="wall-month-"]')).toHaveCount(0);
        await expect(page.locator('[data-leaderboard-species-portrait="photo"] img[src*="portrait-month-robin"]')).toHaveCount(0);
        await expect(page.locator('[data-capture-wall-grid]').getByRole('status')).toHaveText('Loading photographs');

        releaseWeekRankings();
        await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Last 7 days');
        await expect.poll(() => page.locator('[data-capture-wall-event^="wall-week-"]').count()).toBeGreaterThanOrEqual(8);
        await expect(page.locator('[data-capture-wall-event^="wall-month-"]')).toHaveCount(0);
        await expect(page.locator('[data-leaderboard-species-portrait="photo"] img[src*="portrait-week-robin"]').first()).toBeVisible();
    } finally {
        releaseWeekRankings();
    }
});

test('the last 24 hours are read again whole when the hour turns during a load or before a species is chosen', async ({ page }) => {
    const hours = ['2026-09-06T13:00:00+00:00', '2026-09-06T14:00:00+00:00', '2026-09-06T15:00:00+00:00'];
    let hour = 0;
    const rankings: string[] = [];
    const answeredFrom = (json: Record<string, unknown>) => ({ ...json, span: 'day', window_start: hours[hour], window_end: end });
    // The page the shared beforeEach opened may still be asking for its own period, so only this one counts.
    await page.route((url) => url.pathname === '/api/leaderboard/species' && url.searchParams.get('span') === 'day', async (route) => {
        rankings.push(hours[hour]);
        await route.fulfill({ json: answeredFrom({ species }) });
        // The first rankings are answered just before the hour, and everything after them just past it.
        if (hour === 0) hour = 1;
    });
    await page.route((url) => url.pathname === '/api/stats/detections/timeline', (route) => route.fulfill({ json: answeredFrom({
        bucket: 'hour', total_count: 54, compare_series: [],
        points: points.map((point, index) => ({ ...point, bucket_start: new Date(Date.parse(hours[hour]) + index * 3_600_000).toISOString() }))
    }) }));
    await page.route((url) => url.pathname === '/api/stats/detections/activity-heatmap', (route) => {
        const asked = new URL(route.request().url()).searchParams.get('species');
        return route.fulfill({ json: answeredFrom({
            species: asked, total_count: 5, max_cell_count: 5, cells: [{ day_of_week: 1, hour: 8, count: 5 }]
        }) });
    });
    await page.goto('/browser-tests/species-charts.html?span=day');
    const picker = page.getByRole('group', { name: 'Show the activity of' });
    await expect(picker).toBeVisible({ timeout: 30_000 });
    await expect.poll(() => rankings).toEqual([hours[0], hours[1]]);
    await expect(page.locator('[data-leaderboard-analytics-window]')).toBeVisible();

    // Left open past the next hour, a species' grid would count from a later start than the rankings.
    hour = 2;
    await picker.getByRole('button', { name: 'Dunnock', exact: true }).click();
    await expect.poll(() => rankings.at(-1)).toBe(hours[2]);
    await expect(picker.getByRole('button', { name: 'Dunnock', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('grid', { name: /Dunnock/ })).toBeVisible();
    expect(rankings).toEqual(hours);
});
