import type { GardenCapture } from '../src/lib/api/garden';
import { gardenVisitResponse } from './garden-visits-fixture';
import { test, expect, type Page } from '@playwright/test';

// Set EXPLORER_SHOTS to a directory to keep review screenshots outside the test output.
const environment = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const shots = environment.EXPLORER_SHOTS;

const hoursAgo = (hours: number) => new Date(Date.now() - hours * 60 * 60 * 1000).toISOString();

function bird(id: string, at: string) {
    return {
        frigate_event: id, display_name: 'Prunella modularis', scientific_name: 'Prunella modularis', common_name: 'Dunnock',
        camera_name: 'birdcam', detection_time: at, score: 0.91, has_clip: false
    };
}

function capture(id: string, at: string, status: 'pending' | 'confirmed', name?: string, box?: [number, number, number, number]) {
    return {
        id: id.padEnd(32, '0'), camera: 'patio', frigate_label: 'cat', observed_at: at, status, reviewed_at: null,
        snapshot_url: `/api/garden/${id.padEnd(32, '0')}/snapshot` as string | null, crop_url: null as string | null, source_kind: 'frigate_event', motion_source: null,
        automatic_check: null, automatic_check_overridden: false, review_token: 'a'.repeat(64),
        owner_identification: null as GardenCapture['owner_identification'],
        identification: name ? {
            outcome: 'suggestion', reason: 'confident', review: 'accepted', automatic: false, name, rank: 'species', score: 0.93,
            country: 'GBR', variant: '4.0.3b', provider: 'cpu', devices: ['cpu'], output_index: 1, input_kind: box ? 'tracked_crop' : 'whole_image', box_xywh: box ?? null,
            frame_size: [160, 120], identified_at: at
        } : null
    };
}

/** `gardenGate` holds the Garden timeline read until it settles; a rejection answers it with a 503. */
async function openExplorer(page: Page, query = '', cropped = false, birdCameraCounts: Record<string, number> = {}, gardenGate?: Promise<void>) {
    const errors: string[] = [];
    page.on('pageerror', error => { if (!error.message.includes('ResizeObserver loop')) errors.push(error.message); });
    const visits = [bird('morning', hoursAgo(1)), bird('night', hoursAgo(5))];
    const garden = [capture('fox', hoursAgo(3), 'confirmed', 'Red fox', cropped ? [0.05, 0.1, 0.2, 0.3] : undefined), capture('cat', hoursAgo(0.5), 'pending')];
    const timelineQueries: URLSearchParams[] = [];
    const captureQueries: URLSearchParams[] = [];
    const confirmed: string[] = [];
    const requested: string[] = [];
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const url = new URL(route.request().url());
        const path = url.pathname;
        requested.push(path);
        if (path === '/api/garden/visits' && gardenGate) {
            try {
                await gardenGate;
            } catch {
                return route.fulfill({ status: 503, json: { detail: 'Service unavailable' } });
            }
        }
        if (path === '/api/visits') {
            return route.fulfill({ json: { total: 2, gap_seconds: 60, visits: visits.map(record => ({
                visit_id: record.frigate_event, start_time: record.detection_time, end_time: record.detection_time, capture_count: 1,
                best_score: 0.91, needs_review: false, audio_confirmed: false, representative: record, latest: record, peak_capture: null
            })) } });
        }
        if (path === '/api/garden/visits' || (path.startsWith('/api/garden/visits/') && path.endsWith('/captures'))) {
            if (!path.endsWith('/captures')) timelineQueries.push(url.searchParams);
            else captureQueries.push(url.searchParams);
            return route.fulfill({ json: gardenVisitResponse(garden, url) });
        }
        if (path === '/api/garden/timeline') {
            const status = url.searchParams.get('status') ?? 'reviewable';
            const items = garden.filter(item => item.camera === url.searchParams.get('camera')
                && item.observed_at === url.searchParams.get('start')
                && (status === 'reviewable' || item.status === status));
            return route.fulfill({ json: { items, total: items.length, limit: 200, offset: 0 } });
        }
        if (path.startsWith('/api/garden/captures/')) {
            // Notification links carry the server's hex capture ID.
            const item = [...garden, capture('f0', hoursAgo(3), 'confirmed', 'Red fox')].find(record => record.id === path.split('/')[4]);
            return item ? route.fulfill({ json: item }) : route.fulfill({ status: 404, json: { detail: 'Garden capture not found' } });
        }
        if (path === '/api/garden/identification') {
            // Both Garden models are here: manual review and dismissal open once the automatic check can run.
            return route.fulfill({ json: { country: 'GBR', catalogue_ready: true, busy: false, models: [{ variant: '4.0.3a', installed: true, size_bytes: 1 }, { variant: '4.0.3b', installed: true, size_bytes: 1 }] } });
        }
        if (path.endsWith('/confirm')) {
            const id = path.split('/')[3];
            confirmed.push(id);
            const index = garden.findIndex(item => item.id === id);
            garden[index] = { ...garden[index], status: 'confirmed' };
            return route.fulfill({ json: garden[index] });
        }
        if (path.endsWith('/snapshot') || path.endsWith('/crop') || path.endsWith('.jpg')) {
            return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="120"><rect width="160" height="120" fill="#4d7c0f"/></svg>' });
        }
        if (path.endsWith('/filters')) return route.fulfill({ json: { species: [], cameras: Object.keys(birdCameraCounts), camera_counts: birdCameraCounts, totals: { total: 2, favorites: 0, audio_matched: 0 } } });
        if (path.endsWith('/labels') || path.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: { count: 0 } });
    });
    await page.goto(`/browser-tests/owner-history.html?surface=explorer${query}`);
    await expect(page.locator('[data-explorer-visit="morning"]')).toBeVisible();
    return { errors, timelineQueries, captureQueries, confirmed, garden, requested };
}

test('Garden captures sit between the visits they fell between, marked Garden in words', async ({ page }) => {
    const { errors, timelineQueries } = await openExplorer(page, '&garden=1');
    const order = page.locator('[data-explorer-visit], [data-garden-card]');
    await expect(order).toHaveCount(4);
    const kinds = await order.evaluateAll(nodes => nodes.map(node => node.getAttribute('data-explorer-visit') ?? `garden:${node.getAttribute('data-garden-card')}`));
    expect(kinds).toEqual(['garden:pending', 'morning', 'garden:confirmed', 'night']);
    await expect(page.locator('[data-garden-card="confirmed"]')).toContainText('Red fox');
    // The owner did confirm it, so the owner reads it in the second person.
    await expect(page.locator('[data-garden-card="confirmed"]')).toContainText('Species confirmed by you');
    await expect(page.locator('[data-garden-card="pending"]')).toContainText('Waiting for automatic identification');
    await expect(page.locator('[data-garden-card] [data-garden-marker]').first()).toHaveText(/Garden/);
    expect(timelineQueries[0]?.get('order')).toBe('newest');
    if (shots) await page.screenshot({ path: `${shots}/garden-explorer-cards.png`, fullPage: true });

    await page.locator('[data-explorer-view-toggle="list"]').click();
    await expect(page.locator('[data-garden-row]')).toHaveCount(2);
    if (shots) await page.screenshot({ path: `${shots}/garden-explorer-list.png`, fullPage: true });
    expect(errors).toEqual([]);
});

function gate(): { held: Promise<void>; release: () => void; fail: () => void } {
    let release!: () => void;
    let fail!: () => void;
    const held = new Promise<void>((resolve, reject) => { release = resolve; fail = () => reject(new Error('held read failed')); });
    held.catch(() => {});
    return { held, release, fail };
}

/** Sum of layout shifts not caused by the reader's own input, from now on. */
async function watchLayoutShift(page: Page): Promise<() => Promise<number>> {
    await page.evaluate(() => {
        const target = window as unknown as { __shift: number };
        target.__shift = 0;
        new PerformanceObserver(list => {
            for (const entry of list.getEntries() as Array<PerformanceEntry & { value: number; hadRecentInput: boolean }>) {
                if (!entry.hadRecentInput) target.__shift += entry.value;
            }
        }).observe({ type: 'layout-shift' });
    });
    return () => page.evaluate(() => (window as unknown as { __shift: number }).__shift);
}

test('a slow Garden read does not hold the visits back, and its captures are offered rather than dropped in', async ({ page }) => {
    const garden = gate();
    const started = Date.now();
    const { errors } = await openExplorer(page, '&garden=1', false, {}, garden.held);
    // The visits were already read; they wait for Garden for a fraction of a second, not for its timeout.
    expect(Date.now() - started).toBeLessThan(5_000);
    const row = page.locator('[data-explorer-garden-late]');
    await expect(row).toHaveAttribute('data-explorer-garden-late', 'reading');
    await expect(row).toContainText('Reading Garden captures');
    await expect(page.locator('[data-explorer-visit]')).toHaveCount(2);
    await expect(page.locator('[data-garden-card]')).toHaveCount(0);

    const shifted = await watchLayoutShift(page);
    const before = await page.locator('[data-explorer-visit="night"]').boundingBox();
    garden.release();
    await expect(row).toHaveAttribute('data-explorer-garden-late', 'ready');
    await expect(row).toContainText('2 Garden captures on this page were read after the visits.');
    // Nothing moved under the reader: the captures are held until asked for.
    await expect(page.locator('[data-garden-card]')).toHaveCount(0);
    await page.waitForTimeout(600);
    expect(await shifted()).toBe(0);
    expect(await page.locator('[data-explorer-visit="night"]').boundingBox()).toEqual(before);

    await row.getByRole('button', { name: 'Show Garden captures', exact: true }).click();
    const order = page.locator('[data-explorer-visit], [data-garden-card]');
    await expect(order).toHaveCount(4);
    expect(await order.evaluateAll(nodes => nodes.map(node => node.getAttribute('data-explorer-visit') ?? `garden:${node.getAttribute('data-garden-card')}`)))
        .toEqual(['garden:pending', 'morning', 'garden:confirmed', 'night']);
    await expect(row).toHaveCount(0);
    expect(errors).toEqual([]);
});

test('a Garden read that fails after the visits are shown says so in the held row and can be retried', async ({ page }) => {
    const garden = gate();
    await openExplorer(page, '&garden=1', false, {}, garden.held);
    const row = page.locator('[data-explorer-garden-late]');
    await expect(row).toHaveAttribute('data-explorer-garden-late', 'reading');

    const shifted = await watchLayoutShift(page);
    garden.fail();
    await expect(row).toHaveAttribute('data-explorer-garden-late', 'failed');
    await expect(row).toContainText('Could not load the Garden captures. The visits are unaffected.');
    await expect(row.getByRole('button', { name: 'Retry', exact: true })).toBeVisible();
    await expect(page.locator('[data-explorer-visit]')).toHaveCount(2);
    await page.waitForTimeout(600);
    expect(await shifted()).toBe(0);
});

test('a Garden read that answers in time is drawn with the visits and leaves no held row', async ({ page }) => {
    await openExplorer(page, '&garden=1');
    await expect(page.locator('[data-garden-card]')).toHaveCount(2);
    await expect(page.locator('[data-explorer-garden-late]')).toHaveCount(0);
});

test('Garden on its own lists only captures, and its record confirms an animal without bird actions', async ({ page }) => {
    const { errors, confirmed } = await openExplorer(page, '&garden=1');
    const option = page.locator('[data-explorer-subjects-option="garden"]');
    // On a phone the filter rail opens from the Filters button.
    if (!(await option.isVisible())) await page.locator('[data-explorer-filter-toggle]').click();
    await option.click();
    await expect(page.locator('[data-explorer-visit]')).toHaveCount(0);
    await expect(page.locator('[data-explorer-count]')).toContainText('2 Garden visits · 2 captures');

    await page.getByRole('button', { name: /Open Garden capture: Possible animal/ }).click();
    const dialog = page.getByRole('dialog');
    // Both Garden models are here, so the capture only waits; a missing model is covered below.
    await expect(dialog).toContainText('Waiting for automatic identification');
    await expect(dialog.locator('[data-garden-capture-status]')).not.toHaveAttribute('data-garden-capture-status', 'confirmed');
    await expect(dialog.getByRole('button', { name: /Reclassify|Play/i })).toHaveCount(0);
    if (shots) await page.screenshot({ path: `${shots}/garden-explorer-record.png` });
    await expect(dialog.getByRole('button', { name: 'Confirm animal manually' })).not.toBeVisible();
    await dialog.getByText('Manual override', { exact: true }).click();
    await dialog.getByRole('button', { name: 'Confirm animal manually' }).click();
    await expect(dialog.locator('[data-garden-capture-status]')).toHaveAttribute('data-garden-capture-status', 'confirmed');
    await expect(dialog.locator('[data-garden-capture-status]')).toContainText('Animal confirmed');
    expect(confirmed).toEqual(['cat'.padEnd(32, '0')]);

    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(page.locator('[data-garden-card="confirmed"]')).toHaveCount(2);
    expect(errors).toEqual([]);
});

test('a visitor browses confirmed Garden animals beside birds and opens a record without owner decisions', async ({ page }) => {
    const { errors, requested, garden } = await openExplorer(page, '&guest=1');
    // The server shares confirmed animals only and gives a visitor no review snapshot.
    garden.splice(garden.findIndex(item => item.status === 'pending'), 1);
    garden[0] = { ...garden[0], review_token: null as unknown as string };
    const option = page.locator('[data-explorer-subjects-option="garden"]');
    if (!(await option.isVisible())) await page.locator('[data-explorer-filter-toggle]').click();
    await option.click();
    await expect(page.locator('[data-explorer-visit]')).toHaveCount(0);
    await expect(page.locator('[data-garden-card="confirmed"]')).toHaveCount(1);
    // Visitors have no review state to choose.
    await expect(page.locator('[data-explorer-garden-review-facet]')).toHaveCount(0);
    // A visitor confirmed nothing, so the card credits the owner, never "you".
    await expect(page.locator('[data-garden-card="confirmed"]')).toContainText('Owner confirmed');
    await expect(page.locator('body')).not.toContainText('by you');

    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.locator('[data-garden-capture-status]')).toHaveAttribute('data-garden-capture-status', 'confirmed');
    await expect(dialog.locator('[data-garden-capture-identity]')).toContainText('Identified by the owner');
    await expect(dialog.locator('[data-garden-capture-status]')).toContainText('Owner confirmed');
    await expect(dialog).not.toContainText('by you');
    if (shots) await page.screenshot({ path: `${shots}/garden-explorer-guest-record.png` });
    await expect(dialog.locator('[data-garden-capture-actions]')).toHaveCount(0);
    await expect(dialog.locator('[data-garden-capture-bottom-actions]')).toHaveCount(0);
    await expect(dialog.locator('[data-garden-capture-dismiss]')).toHaveCount(0);
    expect(requested).not.toContain('/api/garden/identification');
    expect(requested.some(path => path.startsWith('/api/garden/') && /\/(confirm|dismiss|identify)$/.test(path))).toBe(false);
    expect(errors).toEqual([]);
});

const foxId = 'f0'.padEnd(32, '0');
const goneId = 'dead'.padEnd(32, '0');

for (const visitor of [false, true]) {
    test(`a notification link opens its Garden capture's record once (${visitor ? 'visitor' : 'owner'})`, async ({ page }) => {
        const { errors, requested } = await openExplorer(page, `${visitor ? '&guest=1' : '&garden=1'}&garden_capture=${foxId}`);
        const dialog = page.getByRole('dialog');
        await expect(dialog.locator('[data-garden-capture-status]')).toHaveAttribute('data-garden-capture-status', 'confirmed');
        await expect(dialog).toContainText('Red fox');
        expect(requested).toContain(`/api/garden/captures/${foxId}`);
        // The link has done its job: Back, a reload or a filter change does not reopen it.
        await expect.poll(() => new URL(page.url()).searchParams.has('garden_capture')).toBe(false);
        await page.keyboard.press('Escape');
        await expect(dialog).toHaveCount(0);
        expect(errors).toEqual([]);
    });
}

test('a notification link to a capture that is gone says so instead of opening nothing', async ({ page }) => {
    const { errors, requested } = await openExplorer(page, `&garden=1&garden_capture=${goneId}`);
    await expect(page.getByText('This Garden capture is no longer available, or is not shared here.')).toBeVisible();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    expect(requested).toContain(`/api/garden/captures/${goneId}`);
    expect(errors).toEqual([]);
});

test('a malformed capture link is ignored without asking the server', async ({ page }) => {
    const { requested } = await openExplorer(page, '&garden=1&garden_capture=../../settings');
    await expect.poll(() => new URL(page.url()).searchParams.has('garden_capture')).toBe(false);
    expect(requested.some(path => path.startsWith('/api/garden/captures/'))).toBe(false);
    await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('without the Garden beta the Explorer shows birds and asks for nothing about Garden', async ({ page }) => {
    const { timelineQueries } = await openExplorer(page);
    await expect(page.locator('[data-explorer-visitors-facet]')).toHaveCount(0);
    await expect(page.locator('[data-garden-card]')).toHaveCount(0);
    expect(timelineQueries).toEqual([]);
});


for (const gardenOnly of [false, true]) {
    test(`automatic Garden changes refresh the open record and privacy removal closes it (Garden only: ${gardenOnly})`, async ({ page }) => {
        const { garden, timelineQueries, errors } = await openExplorer(page, '&garden=1');
        if (gardenOnly) {
            const option = page.locator('[data-explorer-subjects-option="garden"]');
            if (!(await option.isVisible())) await page.locator('[data-explorer-filter-toggle]').click();
            await option.click();
            await expect(page.locator('[data-explorer-visit]')).toHaveCount(0);
        }
        await page.getByRole('button', { name: /Open Garden capture: Possible animal/ }).click();
        const dialog = page.getByRole('dialog');
        await expect(dialog).toContainText('Waiting for automatic identification');
        const previousReads = timelineQueries.length;
        const named = capture('cat', garden[1].observed_at, 'confirmed', 'Domestic cat');
        if (named.identification) named.identification.automatic = true;
        garden[1] = named;
        await page.evaluate(() => {
            window.dispatchEvent(new Event('fixture-garden-change'));
            window.dispatchEvent(new Event('fixture-garden-change'));
        });
        await expect(dialog).toContainText('Domestic cat');
        await expect(dialog.locator('[data-garden-capture-status]')).toHaveText('Confirmed and named automatically');
        expect(timelineQueries.length).toBe(previousReads + 1);
        garden.splice(1, 1);
        await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
        await expect(dialog).toHaveCount(0);
        await expect(page.locator('[data-garden-card]')).toHaveCount(1);
        expect(errors).toEqual([]);
    });
}


test('Garden cards, list previews and records crop to saved animal geometry with a whole-scene peek', async ({ page }) => {
    const { errors } = await openExplorer(page, '&garden=1', true);
    const preview = page.locator('[data-garden-card="confirmed"] [data-garden-preview="crop"] img');
    await expect(preview).toBeVisible();
    const geometry = await preview.evaluate(img => ({ width: img.getBoundingClientRect().width, container: img.parentElement?.getBoundingClientRect().width }));
    expect(geometry.width).toBeGreaterThan(geometry.container ?? 0);
    await expect(page.locator('[data-garden-card="pending"] [data-garden-preview="full"]')).toBeVisible();
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    await expect(page.locator('[data-garden-capture-photo]')).toBeVisible();
    await page.getByRole('button', { name: 'Show whole photo', exact: true }).click();
    await expect(page.locator('[data-garden-capture-box]')).toBeVisible();
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    await page.locator('[data-explorer-view-toggle="list"]').click();
    await expect(page.locator('[data-garden-row="confirmed"] [data-garden-preview="crop"]')).toBeVisible();
    expect(errors).toEqual([]);
});

test('a saved animal crop remains visible after full-photo expiry without becoming model input', async ({ page }) => {
    const { garden, errors } = await openExplorer(page, '&garden=1');
    const item = garden[0];
    item.snapshot_url = null;
    item.crop_url = `/api/garden/${item.id}/crop`;
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    const card = page.locator('[data-garden-card="confirmed"]');
    await expect(card.locator('img')).toHaveAttribute('src', new RegExp(`${item.id}/crop`));
    await expect(card.locator('img')).toHaveCSS('object-fit', 'contain');
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.locator('[data-garden-saved-crop]')).toBeVisible();
    await expect(dialog.locator('[data-garden-capture-box]')).toHaveCount(0);
    await expect(dialog.locator('[data-garden-capture-photo]')).toHaveAttribute('src', new RegExp(`${item.id}/crop`));
    expect(errors).toEqual([]);
});


test('a reclaimed crop falls back to an available full photo', async ({ page }) => {
    const { garden } = await openExplorer(page, '&garden=1');
    const item = garden[0];
    item.crop_url = `/api/garden/${item.id}/crop`;
    await page.route('**/api/garden/*/crop*', route => route.fulfill({ status: 404, json: { detail: 'Crop unavailable' } }));
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    const image = page.locator('[data-garden-card="confirmed"] img');
    await expect(image).toHaveAttribute('src', new RegExp(`${item.id}/snapshot`));
    await expect(image).toBeVisible();
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    await expect(page.locator('[data-garden-capture-photo]')).toHaveAttribute('src', new RegExp(`${item.id}/snapshot`));
});

test('a Garden record opens its saved crop before the available original', async ({ page }) => {
    const { garden } = await openExplorer(page, '&garden=1');
    const item = garden[0];
    item.crop_url = `/api/garden/${item.id}/crop`;
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    await expect(page.locator('[data-garden-capture-photo]')).toHaveAttribute('src', new RegExp(`${item.id}/crop`));
    await page.getByRole('button', { name: 'Show whole photo', exact: true }).click();
    await expect(page.locator('[data-garden-capture-photo]')).toHaveAttribute('src', new RegExp(`${item.id}/snapshot`));
    await page.keyboard.press('Escape');
    await expect(page.locator('[data-garden-capture-modal]')).toBeVisible();
    await expect(page.locator('[data-garden-capture-photo]')).toHaveAttribute('src', new RegExp(`${item.id}/crop`));
});

test('the record has read-only technical evidence and suggestions follow Detection settings', async ({ page }) => {
    const { garden } = await openExplorer(page, '&garden=1');
    garden[0].identification = null;
    await page.route('**/api/garden/identification', route => route.fulfill({ json: {
        country: 'GBR', catalogue_ready: true, busy: false, preferred_provider: 'intel_npu',
        models: [{ variant: '4.0.3b', installed: true, size_bytes: 1 }]
    } }));
    let request: unknown = null;
    await page.route('**/api/garden/*/identify', route => {
        request = route.request().postDataJSON();
        return route.fulfill({ json: garden[0] });
    });
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    await page.getByRole('button', { name: /Open Garden capture: Animal/ }).click();
    const dialog = page.locator('[data-garden-capture-modal]');
    await expect(dialog.getByRole('button', { name: 'Suggest species', exact: true })).toBeVisible();
    await expect(dialog.locator('[data-garden-capture-actions]')).not.toContainText('Runs SpeciesNet');
    await dialog.locator('[data-garden-capture-details] summary').click();
    await expect(dialog.locator('select')).toHaveCount(0);
    await expect(dialog.locator('[data-garden-capture-model]')).toHaveCount(0);
    await expect(dialog.locator('[data-garden-capture-details]')).toContainText(garden[0].id);
    // A plain panel: the identifier and the evidence, with no imitation command line.
    await expect(dialog.locator('[data-garden-capture-details]')).not.toContainText('yawamf');
    await dialog.getByRole('button', { name: 'Suggest species', exact: true }).click();
    expect(request).toEqual({ variant: '4.0.3b', provider: 'intel_npu' });
});

test('a Garden visit offers selectable crop thumbnails rather than sequential photo buttons', async ({ page }, testInfo) => {
    const { garden, errors } = await openExplorer(page, '&garden=1');
    const first = garden[0];
    first.crop_url = `/api/garden/${first.id}/crop`;
    const second = capture('fox2', new Date(Date.parse(first.observed_at) + 10_000).toISOString(), 'confirmed', 'Red fox');
    second.crop_url = `/api/garden/${second.id}/crop`;
    garden.push(second);
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    await expect(page.locator('[data-garden-card-group]')).toHaveText('2 captures in this visit');
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    const dialog = page.locator('[data-garden-capture-modal]');
    await expect(dialog.locator('[data-garden-capture-choice]')).toHaveCount(2);
    const choice = dialog.locator(`[data-garden-capture-choice="${first.id}"]`);
    await expect(choice.locator('img')).toHaveAttribute('src', new RegExp(`${first.id}/crop`));
    await choice.click();
    await expect(choice).toHaveAttribute('aria-pressed', 'true');
    await expect(dialog.locator('[data-garden-capture-photo]')).toHaveAttribute('src', new RegExp(`${first.id}/crop`));
    await expect(dialog.getByRole('button', { name: /^(Previous|Next) photo$/ })).toHaveCount(0);
    if (shots) await page.screenshot({ path: `${shots}/garden-record-crops-${testInfo.project.name}.png` });
    expect(errors).toEqual([]);
});


for (const [provider, device] of [['cpu', 'CPU'], ['intel_npu', 'NPU']] as const) {
    test(`the capture keeps its recorded ${device} evidence independently of the current device preference`, async ({ page }) => {
        const { garden } = await openExplorer(page, '&garden=1');
        const identity = garden[0].identification;
        if (!identity) throw new Error('Expected a saved identification');
        identity.provider = provider;
        identity.devices = [device];
        identity.automatic = true;
        await page.route('**/api/garden/identification', route => route.fulfill({ json: {
            country: 'GBR', catalogue_ready: true, busy: false, preferred_provider: 'intel_npu',
            last_execution: { provider: 'intel_npu', devices: ['NPU'], checked_at: new Date().toISOString() },
            models: [{ variant: '4.0.3b', installed: true, size_bytes: 1 }]
        } }));
        await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
        await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
        await page.locator('[data-garden-capture-details] summary').click();
        const evidence = page.locator('[data-garden-capture-identification]');
        await expect(evidence).toContainText(`SpeciesNet 4.0.3b · ${device}`);
        await expect(evidence).toContainText('GBR');
    });
}

test('confirmed visit dismissal sends only the displayed review snapshots and offers return to review', async ({ page }) => {
    const { garden, errors } = await openExplorer(page, '&garden=1', true);
    const first = garden[0];
    first.id = '1'.repeat(32);
    Object.assign(first, { review_token: 'a'.repeat(64) });
    const second = capture('2'.repeat(32), new Date(Date.parse(first.observed_at) + 7_000).toISOString(), 'confirmed', 'Red fox');
    Object.assign(second, { review_token: 'b'.repeat(64) });
    garden.push(second);
    let submitted: unknown = null;
    let release = (): void => {};
    const complete = new Promise<void>((resolve) => { release = resolve; });
    await page.route('**/api/garden/dismiss-captures', async route => {
        submitted = route.request().postDataJSON();
        await complete;
        garden.splice(garden.indexOf(first), 1);
        garden.splice(garden.indexOf(second), 1);
        return route.fulfill({ json: { updated_ids: [first.id, second.id], skipped_count: 0 } });
    });
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    // Under new ids they are new captures, which wait to be shown (#1390); open the visit they produce.
    await page.getByRole('button', { name: 'Show new captures' }).click();
    await expect(page.locator('[data-garden-card-group]')).toHaveText('2 captures in this visit');
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    const dialog = page.locator('[data-garden-capture-modal]');
    // The hide control dismisses the whole visit, as a bird's does; one capture is dismissed beside its photo.
    const bottomRow = dialog.locator('[data-garden-capture-bottom-actions]');
    await expect(bottomRow.getByRole('button')).toHaveCount(1);
    await expect(dialog.locator('[data-garden-capture-group]').getByRole('button', { name: 'Dismiss capture', exact: true })).toBeVisible();
    await expect(dialog).not.toContainText('Dismiss these captures together');
    await bottomRow.getByRole('button', { name: 'Dismiss 2 captures in this visit' }).click();
    try {
        await expect(dialog).toHaveAttribute('aria-busy', 'true');
        await page.keyboard.press('Escape');
        await expect(dialog).toBeVisible();
    } finally { release(); }
    expect(submitted).toEqual({ captures: [
        { id: first.id, review_token: 'a'.repeat(64) }, { id: second.id, review_token: 'b'.repeat(64) }
    ] });
    await expect(dialog).toBeHidden();
    await expect(page.locator('[data-explorer-garden-undo]').getByRole('button', { name: 'Return captures to Needs your call' })).toBeVisible();
    expect(errors).toEqual([]);
});

for (const knownIdentity of [true, false]) {
    test(`a dog's reference is bound to its catalogue identity (${knownIdentity ? 'known' : 'unavailable'})`, async ({ page }) => {
        await page.setViewportSize({ width: 390, height: 1000 });
        const { garden, errors } = await openExplorer(page, '&garden=1', true);
        const dog = garden[0];
        if (!dog.identification) throw new Error('Expected a saved identification');
        dog.identification.name = 'Domestic Dog';
        Object.assign(dog, { scientific_name: knownIdentity ? 'Canis familiaris' : null });
        const requests: string[] = [];
        await page.route('**/api/species/*/info*', route => {
            const scientificName = new URL(route.request().url()).searchParams.get('scientific_name');
            requests.push(scientificName ?? '');
            const matches = scientificName === 'Canis familiaris';
            return route.fulfill({ json: {
                title: matches ? 'Dog' : 'Cessna O-1 Bird Dog',
                description: null, extract: matches ? 'The dog is a domesticated mammal.' : 'A liaison and observation aircraft.',
                thumbnail_url: matches ? '/api/reference-dog.jpg' : '/api/aircraft.jpg', scientific_name: scientificName,
                source: 'Wikipedia', summary_source: 'Wikipedia'
            } });
        });
        await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
        await page.getByRole('button', { name: /Open Garden capture: Domestic Dog/ }).click();
        const dialog = page.locator('[data-garden-capture-modal]');
        if (knownIdentity) {
            await expect(dialog.locator('[data-garden-species-info]')).toContainText('domesticated mammal');
            await expect(dialog.locator('[data-garden-species-reference]')).toHaveAttribute('src', '/api/reference-dog.jpg');
            expect(requests).toEqual(['Canis familiaris']);
        } else {
            await expect(dialog.locator('[data-garden-capture-details] summary')).toBeVisible();
            await expect(dialog.locator('[data-garden-species-info]')).toHaveCount(0);
            expect(requests).toEqual([]);
        }
        await expect(dialog).not.toContainText('aircraft');
        expect(errors).toEqual([]);
    });
}

for (const width of [390, 1280]) {
    test(`a named animal's record reads like a bird's: catalogue names, lineage, one state and closed details at ${width}px`, async ({ page }, testInfo) => {
        await page.setViewportSize({ width, height: 1000 });
        const { garden, errors } = await openExplorer(page, '&garden=1', true);
        const fox = garden[0];
        if (!fox.identification) throw new Error('Expected a saved identification');
        fox.identification.automatic = true;
        Object.assign(fox.identification, { model_sha256: 'a'.repeat(64), package_sha256: 'b'.repeat(64), image_sha256: 'c'.repeat(64) });
        Object.assign(fox, { scientific_name: 'Vulpes vulpes', automatic_check: {
            outcome: 'animal', checked_at: fox.observed_at, devices: ['NPU'], variant: '4.0.3a', decision_reason: null
        } });
        const companion = capture('fox2', new Date(Date.parse(fox.observed_at) + 7_000).toISOString(), 'confirmed', 'Red fox', [0.05, 0.1, 0.2, 0.3]);
        garden.push(companion);
        const speciesReads: string[] = [];
        await page.route('**/api/species/*/info?*', route => {
            expect(new URL(route.request().url()).searchParams.get('scientific_name')).toBe('Vulpes vulpes');
            speciesReads.push(decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3]));
            return route.fulfill({ json: {
                title: 'Red fox', description: null, extract: 'The red fox is the largest of the true foxes.',
                thumbnail_url: '/api/garden/reference/snapshot', wikipedia_url: null, source: 'Wikipedia', source_url: null,
                summary_source: 'Wikipedia', summary_source_url: 'https://en.wikipedia.org/wiki/Red_fox',
                scientific_name: 'Vulpes vulpes', conservation_status: null, cached_at: null
            } });
        });
        await page.route('**/api/taxonomy/lineage?*', route => route.fulfill({ json: { lineage: [
            { taxon_id: 1, rank: 'class', scientific_name: 'Mammalia', name: 'Mammals', principal: true },
            { taxon_id: 2, rank: 'order', scientific_name: 'Carnivora', name: 'Carnivores', principal: true },
            { taxon_id: 3, rank: 'family', scientific_name: 'Canidae', name: 'Dogs', principal: true },
            { taxon_id: 4, rank: 'genus', scientific_name: 'Vulpes', name: null, principal: true },
            { taxon_id: 5, rank: 'species', scientific_name: 'Vulpes vulpes', name: 'Red fox', principal: true }
        ] } }));
        await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
        await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
        const dialog = page.locator('[data-garden-capture-modal]');

        const identity = dialog.locator('[data-garden-capture-identity]');
        await expect(identity.getByRole('heading', { name: 'Red fox', level: 3 })).toBeVisible();
        await expect(identity.locator('[data-garden-scientific-name]')).toHaveText('Vulpes vulpes');
        await expect(identity.locator('[data-garden-named-from]')).toHaveText("Named from Frigate's tracked animal in the snapshot");
        await expect(identity.locator('[data-garden-species-reference]')).toBeVisible();
        await expect(dialog.locator('[data-garden-capture-status]')).toHaveText('Confirmed and named automatically');
        await expect(dialog.locator('[data-taxonomy-ladder]')).toContainText('Canidae');
        // The catalogue holds only the model's animals and its counts are bird visits: no worldwide or feeder claim.
        await expect(dialog.locator('[data-taxonomy-lineage-context]')).toHaveCount(0);
        await expect(dialog.locator('[data-garden-species-info]')).toContainText('largest of the true foxes');
        expect(speciesReads).toContain('Red fox');

        // The state is said once; the model run and manual choices wait behind Details.
        await expect(dialog.getByText('Confident animal. Confirmed and named automatically', { exact: false })).toBeHidden();
        await expect(dialog.locator('[data-garden-capture-model]')).toBeHidden();
        await dialog.locator('[data-garden-capture-details] summary').click();
        await expect(dialog.locator('[data-garden-capture-identification]')).toContainText('SpeciesNet 4.0.3b');
        await expect(dialog.locator('[data-garden-automatic-check]')).toBeVisible();
        const technical = dialog.locator('[data-garden-capture-details]');
        await expect(technical).toContainText('a'.repeat(64));
        await expect(technical.locator('select')).toHaveCount(0);
        await expect.poll(() => technical.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
        await technical.scrollIntoViewIfNeeded();
        await technical.screenshot({ path: testInfo.outputPath(`garden-technical-${width}.png`) });

        // Captures seconds apart are told apart by their seconds.
        const times = await dialog.locator('[data-garden-capture-choice] span').allInnerTexts();
        expect(new Set(times).size).toBe(2);
        await expect(dialog.locator('[data-garden-capture-bottom-actions] [data-garden-entry-dismiss="visit"]')).toBeVisible();
        await expect(dialog.locator('[data-garden-capture-group] [data-garden-capture-dismiss]')).toBeVisible();

        await page.screenshot({ path: testInfo.outputPath(`garden-record-${width}.png`), fullPage: true });
        if (shots) await page.screenshot({ path: `${shots}/garden-record-parity-${width}.png` });
        expect(errors).toEqual([]);
    });
}


for (const mode of ['cards', 'list']) {
    test(`Garden ${mode} capture details page independently and open the exact selected photo`, async ({ page }) => {
        const { garden, errors, captureQueries } = await openExplorer(page, '&garden=1');
        const at = Date.parse(garden[0].observed_at);
        garden.splice(0, 1, ...Array.from({ length: 26 }, (_, index) => capture(
            (index + 1).toString(16).padStart(32, '0'), new Date(at + index * 1000).toISOString(), 'confirmed', 'Red fox'
        )).map(item => ({ ...item, crop_url: `/api/garden/${item.id}/crop` })));
        await page.reload();
        if (mode === 'list') await page.locator('[data-explorer-view-toggle="list"]').click();
        expect(captureQueries).toHaveLength(0);
        const toggle = page.locator('[data-garden-visit-captures-toggle]');
        await toggle.focus();
        await page.keyboard.press('Enter');
        const panelId = await toggle.getAttribute('aria-controls');
        const panel = page.locator(`[id="${panelId}"]`);
        await expect(panel).toBeVisible();
        await expect(panel.locator('[data-garden-visit-capture]')).toHaveCount(20);
        expect(captureQueries[0].get('limit')).toBe('20');
        await panel.getByRole('button', { name: 'Load more captures', exact: true }).click();
        await expect(panel.locator('[data-garden-visit-capture]')).toHaveCount(26);
        expect(captureQueries[1].get('offset')).toBe('20');
        const chosen = panel.locator('[data-garden-visit-capture]').nth(23);
        const chosenId = await chosen.getAttribute('data-garden-visit-capture');
        await expect(chosen.locator('time')).toHaveText(/\d{2}:\d{2}:\d{2}/);
        await chosen.getByRole('button', { name: /^Open Red fox capture at/ }).click();
        const modal = page.locator('[data-garden-capture-modal]');
        await expect(modal).toBeVisible();
        await expect(modal.locator(`[data-garden-capture-choice="${chosenId}"]`)).toHaveAttribute('aria-pressed', 'true');
        await expect(modal.locator('[data-garden-capture-photo]')).toHaveAttribute('src', new RegExp(`${chosenId}/crop`));
        expect(errors).toEqual([]);
    });
}


for (const width of [320, 1280]) {
    test(`owner species correction keeps original evidence and works after photo expiry at ${width}px`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        const { garden, errors } = await openExplorer(page, '&garden=1');
        const item = garden[0];
        item.snapshot_url = null;
        item.crop_url = `/api/garden/${item.id}/crop`;
        const requests: object[] = [];
        await page.route('**/api/garden/species?**', route => route.fulfill({ json: [{ species_id: 123, name: 'Domestic Cat', scientific_name: 'Felis catus' }] }));
        await page.route(`**/api/garden/${item.id}/species**`, route => {
            requests.push({ method: route.request().method(), body: route.request().postDataJSON(), query: new URL(route.request().url()).searchParams.get('review_token') });
            if (route.request().method() === 'PUT') {
                item.owner_identification = { species_id: 123, name: 'Domestic Cat', scientific_name: 'Felis catus', changed_at: '2026-10-29T00:00:00Z' };
            } else item.owner_identification = null;
            item.review_token = 'b'.repeat(64);
            return route.fulfill({ json: { ...item, scientific_name: item.owner_identification?.scientific_name ?? 'Vulpes vulpes' } });
        });
        await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
        await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
        const dialog = page.getByRole('dialog');
        await dialog.getByRole('button', { name: 'Pick a different species', exact: true }).click();
        const picker = dialog.locator('[data-garden-species-picker]');
        await expect(picker.getByRole('button', { name: 'Save species', exact: true })).toBeDisabled();
        await picker.getByRole('textbox', { name: 'Search animal species' }).fill('Felis');
        await picker.getByRole('button', { name: 'Domestic Cat Felis catus' }).focus();
        await page.keyboard.press('Enter');
        const ownerRefresh = page.waitForResponse(response => new URL(response.url()).pathname === '/api/garden/timeline');
        await picker.getByRole('button', { name: 'Save species', exact: true }).click();
        await ownerRefresh;
        await expect(dialog.getByRole('heading', { name: 'Domestic Cat', exact: true, level: 3 })).toBeVisible();
        await expect(dialog.locator('[data-garden-capture-score]')).toHaveCount(0);
        await expect(dialog.getByText('Species chosen by you', { exact: true })).toBeVisible();
        await dialog.locator('[data-garden-capture-details] summary').click();
        await expect(dialog.locator('[data-garden-capture-identification]')).toContainText('Red fox');
        await expect(dialog.locator('[data-garden-capture-identification]')).toContainText('93%');
        await expect(dialog.locator('[data-garden-owner-identity]')).toContainText('Domestic Cat');
        expect(requests[0]).toEqual({ method: 'PUT', body: { species_id: 123, review_token: 'a'.repeat(64) }, query: null });
        expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
        const restoredRefresh = page.waitForResponse(response => new URL(response.url()).pathname === '/api/garden/timeline');
        await dialog.getByRole('button', { name: 'Remove my species correction' }).click();
        await restoredRefresh;
        await expect(dialog.getByRole('heading', { name: 'Red fox', exact: true, level: 3 })).toBeVisible();
        expect(errors).toEqual([]);
    });
}

test('a stale correction reports the conflict and preserves the selected species for review', async ({ page }) => {
    const { garden } = await openExplorer(page, '&garden=1');
    await page.route('**/api/garden/species?**', route => route.fulfill({ json: [{ species_id: 123, name: 'Domestic Cat', scientific_name: 'Felis catus' }] }));
    await page.route(`**/api/garden/${garden[0].id}/species**`, route => route.fulfill({ status: 409, json: { detail: 'This capture changed. Refresh it before changing its species.' } }));
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('button', { name: 'Pick a different species', exact: true }).click();
    await dialog.getByRole('textbox', { name: 'Search animal species' }).fill('Felis');
    await dialog.getByRole('button', { name: 'Domestic Cat Felis catus' }).click();
    await dialog.getByRole('button', { name: 'Save species', exact: true }).click();
    await expect(dialog).toContainText('This capture changed. Refresh it before changing its species.');
    await expect(dialog.getByRole('textbox', { name: 'Search animal species' })).toHaveValue('Domestic Cat');
    await expect(dialog.getByRole('heading', { name: 'Red fox', exact: true, level: 3 })).toBeVisible();
});

test("an animal's family tree follows its lineage and makes no bird-feeder claims", async ({ page }) => {
    const { garden, errors } = await openExplorer(page, '&garden=1', true);
    Object.assign(garden[0], { scientific_name: 'Vulpes vulpes' });
    const lineage = [
        { taxon_id: 1, rank: 'kingdom', scientific_name: 'Animalia', name: 'Animal', principal: true, parent_id: null },
        { taxon_id: 2, rank: 'class', scientific_name: 'Mammalia', name: 'Mammal', principal: true, parent_id: 1, seen_species: 0, seen_count: 0 },
        { taxon_id: 3, rank: 'order', scientific_name: 'Carnivora', name: 'Carnivorous Mammal', principal: true, parent_id: 2, seen_species: 0 },
        { taxon_id: 4, rank: 'family', scientific_name: 'Canidae', name: 'Canine Family', principal: true, parent_id: 3, species_count: 12, seen_species: 0 },
        { taxon_id: 5, rank: 'genus', scientific_name: 'Vulpes', name: null, principal: true, parent_id: 4, seen_species: 0 },
        { taxon_id: 6, rank: 'species', scientific_name: 'Vulpes vulpes', name: 'Red Fox', principal: true, parent_id: 5, seen_count: 0 }
    ];
    await page.route('**/api/taxonomy/lineage?*', route => route.fulfill({ json: { lineage } }));
    await page.route(/\/api\/taxonomy\/\d+\/children/, route => {
        const parent = Number(new URL(route.request().url()).pathname.split('/')[3]);
        return route.fulfill({ json: { parent_id: parent, children: lineage.filter(taxon => taxon.parent_id === parent) } });
    });
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    const dialog = page.locator('[data-garden-capture-modal]');
    const ladder = dialog.locator('[data-taxonomy-ladder]');
    await expect(ladder).toContainText('Mammal');
    await expect(ladder).toContainText('Vulpes');
    await expect(dialog.locator('[data-taxonomy-lineage-context]')).toHaveCount(0);

    await dialog.locator('[data-taxonomy-open-tree]').click();
    const tree = page.locator('[data-family-tree]');
    await expect(tree).toContainText('Path to this animal');
    await expect(tree).toContainText('SpeciesNet and the Catalogue of Life (CC BY)');
    await expect(tree).not.toContainText('Seen at this feeder');
    await expect(tree).not.toContainText('IOC World Bird List');
    if (shots) await page.screenshot({ path: `${shots}/garden-family-tree.png` });
    expect(errors).toEqual([]);
});

test('a list row keeps its visit species, and names another species in one capture by catalogue name', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 900 });
    const { errors } = await openExplorer(page, '&garden=1');
    const at = hoursAgo(1);
    const peak = {
        ...bird('busy', at),
        bird_summary: { counted: 3, unknown: 0, excluded: 0, hint_only: false, species: [
            { species: 'Prunella modularis', count: 2, common_name: 'Dunnock', scientific_name: 'Prunella modularis' },
            { species: 'Rattus norvegicus', count: 1, common_name: 'Brown Rat', scientific_name: 'Rattus norvegicus' }
        ] }
    };
    await page.route(url => url.pathname === '/api/visits', route => route.fulfill({ json: { total: 1, gap_seconds: 60, visits: [{
        visit_id: 'mixed', start_time: at, end_time: at, capture_count: 2, best_score: 0.91, needs_review: false, audio_confirmed: false,
        representative: bird('mixed', at), latest: bird('mixed', at), peak_capture: peak
    }] } }));
    await page.reload();
    await page.locator('[data-explorer-view-toggle="list"]').click();
    const row = page.locator('[data-explorer-visit="mixed"] [data-detection-row]');
    await expect(row).toContainText('Dunnock');
    await expect(row).not.toContainText('Multiple species');
    // The visit's own photo, alone: a stack of another capture's photo claimed several birds it did not show.
    await expect(row.locator('[data-detection-preview-stack]')).toHaveCount(0);
    const note = row.locator('[data-visit-companions="busy"]');
    await expect(note).toHaveText('Also in one capture: Brown Rat');
    await expect(note).not.toContainText('Rattus norvegicus');
    if (shots) await page.screenshot({ path: `${shots}/explorer-mixed-row.png` });
    expect(errors).toEqual([]);
});

test('a Garden row reads like a bird row and plays its Frigate clip', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 900 });
    const { garden, errors } = await openExplorer(page, '&garden=1', true);
    const fox = garden[0];
    Object.assign(fox, { scientific_name: 'Vulpes vulpes', clip_event: '1729000000.123-fox', crop_url: `/api/garden/${fox.id}/crop` });
    if (fox.identification) fox.identification.automatic = true;
    garden.push(capture('fox2', new Date(Date.parse(fox.observed_at) + 7_000).toISOString(), 'confirmed', 'Red fox', [0.05, 0.1, 0.2, 0.3]));
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    await page.locator('[data-explorer-view-toggle="list"]').click();
    const row = page.locator('[data-garden-row="confirmed"]').filter({ hasText: 'Red fox' }).first();
    await expect(row.locator('[data-garden-row-scientific]')).toHaveText('Vulpes vulpes');
    await expect(row).not.toContainText('Named automatically');
    await expect(row.locator('[data-garden-preview] img')).toHaveClass(/object-cover/);
    await expect(page.locator('[data-garden-visit-captures-span]').first()).toContainText(/\d{2}:\d{2}/);

    const pending = page.locator('[data-garden-row="pending"]');
    await expect(pending.locator('[data-garden-row-play]')).toHaveCount(0);

    await row.locator('[data-garden-row-play]').click();
    const player = page.getByRole('dialog', { name: 'Red fox' });
    await expect(player).toBeVisible();
    await expect(page.locator('[data-garden-capture-modal]')).toHaveCount(0);
    if (shots) await page.screenshot({ path: `${shots}/garden-list-row.png` });
    expect(errors).toEqual([]);
});

test('the rail offers the cameras of the chosen subjects, and counts only what it measured', async ({ page }) => {
    // greenhousecam watches Garden animals only, so the bird filter read never names it.
    const { timelineQueries, errors } = await openExplorer(page, '&garden=1&gardencams=patio,greenhousecam', false, { birdcam: 12 });
    const cameras = page.locator('[data-explorer-camera-facet]');
    // On a phone the filter rail opens from the Filters button.
    if (!(await cameras.isVisible())) await page.locator('[data-explorer-filter-toggle]').click();
    await cameras.locator('summary').click();
    // Both: every camera once, and no count, because the bird counts do not cover animals.
    await expect(cameras.getByRole('button')).toHaveText(['birdcam', 'greenhousecam', 'patio']);

    await page.locator('[data-explorer-subjects-option="birds"]').click();
    await expect(cameras.getByRole('button')).toHaveCount(1);
    await expect(cameras.getByRole('button', { name: /^birdcam 12 (visits?|captures?)$/ })).toBeVisible();

    await page.locator('[data-explorer-subjects-option="garden"]').click();
    await expect(cameras.getByRole('button')).toHaveText(['greenhousecam', 'patio']);
    const before = timelineQueries.length;
    await cameras.getByRole('button', { name: 'greenhousecam', exact: true }).click();
    await expect(cameras.getByRole('button', { name: 'greenhousecam', exact: true })).toHaveAttribute('aria-pressed', 'true');
    // The Garden reads are narrowed to that camera, and the address keeps it.
    await expect.poll(() => timelineQueries.slice(before).at(-1)?.get('camera')).toBe('greenhousecam');
    expect(new URL(page.url()).searchParams.get('camera')).toBe('greenhousecam');
    expect(new URL(page.url()).searchParams.get('visitors')).toBe('garden');
    expect(errors).toEqual([]);
});

test('a visitor is offered the Garden cameras the shared captures came from', async ({ page }) => {
    const { errors } = await openExplorer(page, '&guest=1', false, { birdcam: 4 });
    const option = page.locator('[data-explorer-subjects-option="garden"]');
    // On a phone the filter rail opens from the Filters button.
    if (!(await option.isVisible())) await page.locator('[data-explorer-filter-toggle]').click();
    await option.click();
    const cameras = page.locator('[data-explorer-camera-facet]');
    await cameras.locator('summary').click();
    await expect(cameras.getByRole('button')).toHaveText(['patio']);
    expect(errors).toEqual([]);
});

test('a Garden record plays its Frigate clip, named for the animal, only when the capture has one', async ({ page }) => {
    const { garden, errors } = await openExplorer(page, '&garden=1');
    Object.assign(garden[0], { clip_event: '1729000000.123-fox' });
    await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
    await expect(page.locator('[data-garden-card="confirmed"] [data-garden-card-play]')).toBeVisible();

    // A capture with no clip has nothing to play.
    await page.getByRole('button', { name: /Open Garden capture: Possible animal/ }).click();
    await expect(page.locator('[data-garden-capture-modal]')).toBeVisible();
    await expect(page.locator('[data-garden-capture-play]')).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(page.locator('[data-garden-capture-modal]')).toHaveCount(0);

    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
    const play = page.locator('[data-garden-capture-modal]').getByRole('button', { name: 'Play clip of Red fox', exact: true });
    await expect(play).toBeVisible();
    await expect(play).toHaveText('Play clip');
    if (shots) await page.screenshot({ path: `${shots}/garden-record-play.png` });
    await play.click();
    // The record closes, as a bird record does, so the player is the only dialog.
    await expect(page.getByRole('dialog', { name: 'Red fox' })).toBeVisible();
    await expect(page.locator('[data-garden-capture-modal]')).toHaveCount(0);
    expect(errors).toEqual([]);
});

for (const kept of [true, false]) {
    test(`after Frigate drops a confirmed capture, its record ${kept ? 'shows the kept photo and plays the kept clip' : 'says the photo has expired'}`, async ({ page }) => {
        const { garden, errors } = await openExplorer(page, '&garden=1');
        const fox = garden[0];
        Object.assign(fox, { clip_event: kept ? '1729000000.123-fox' : null, photo_kept: kept, clip_kept: kept });
        // A fresh URL, so the browser cannot reuse the photo the card loaded before Frigate dropped it.
        if (!kept) fox.snapshot_url = `/api/garden/${fox.id}/snapshot?after=expiry`;
        const clipRequests: string[] = [];
        // Frigate has let the event go. Only the copies YA-WAMF kept can still answer.
        await page.route(url => url.pathname.startsWith('/api/frigate/') || url.pathname === `/api/garden/${fox.id}/snapshot`, route => {
            const path = new URL(route.request().url()).pathname;
            if (kept && path.endsWith('/clip.mp4')) {
                clipRequests.push(route.request().method());
                return route.fulfill({ status: 200, contentType: 'video/mp4', body: '' });
            }
            if (kept && path.endsWith('/snapshot')) {
                return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="120"><rect width="160" height="120" fill="#4d7c0f"/></svg>' });
            }
            return route.fulfill({ status: 404, json: { detail: 'Frigate no longer has this snapshot' } });
        });
        await page.evaluate(() => window.dispatchEvent(new Event('fixture-garden-change')));
        await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).click();
        const dialog = page.locator('[data-garden-capture-modal]');
        const expired = dialog.getByText('The photo has expired. The confirmed record is kept.');
        const play = dialog.getByRole('button', { name: 'Play clip of Red fox', exact: true });
        await dialog.locator('[data-garden-capture-details] summary').click();
        if (!kept) {
            await expect(expired).toBeVisible();
            await expect(play).toHaveCount(0);
            await expect(dialog.locator('[data-garden-capture-details]')).toContainText(/kept_media\s*none/);
            expect(errors).toEqual([]);
            return;
        }
        await expect(dialog.locator('[data-garden-capture-photo]')).toHaveAttribute('src', new RegExp(`${fox.id}/snapshot`));
        await expect(expired).toHaveCount(0);
        await expect(dialog.locator('[data-garden-capture-details]')).toContainText(/kept_media\s*photo, clip/);
        await expect(play).toBeVisible();
        await play.click();
        await expect(page.getByRole('dialog', { name: 'Red fox' })).toBeVisible();
        // Frigate's stream is gone, so the player falls back to the clip proxy, which serves the kept copy.
        await expect.poll(() => clipRequests.length).toBeGreaterThan(0);
        expect(errors).toEqual([]);
    });
}

// A Garden row's thumbnail answers "which animal is that" as a bird row's does (layout-patterns §1.4, §4).
const gardenTrigger = (page: Page, status: string) => page.locator(`[data-garden-row="${status}"] [data-garden-capture-preview] button`);
const gardenPanel = (page: Page) => page.locator('[data-garden-capture-preview-panel]');

async function reopenList(page: Page) {
    await page.reload();
    await expect(page.locator('[data-explorer-visit="morning"]')).toBeVisible();
    await page.locator('[data-explorer-view-toggle="list"]').click();
    await expect(page.locator('[data-garden-row]').first()).toBeVisible();
}

test('a Garden list row opens the bird pop-out on hover and keyboard focus without moving the list', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    const { errors, garden } = await openExplorer(page, '&garden=1');
    const fox = garden.findIndex(item => item.status === 'confirmed');
    garden[fox] = { ...garden[fox], crop_url: `/api/garden/${garden[fox].id}/crop` };
    await reopenList(page);

    const row = page.locator('[data-garden-row="confirmed"]');
    const before = await row.boundingBox();
    // The bird row's photo cell, so the column reads as one.
    const trigger = await gardenTrigger(page, 'confirmed').boundingBox();
    const bird = await page.locator('[data-explorer-visit="morning"] [data-detection-preview] button').boundingBox();
    expect(trigger && bird && Math.abs(trigger.x - bird.x)).toBeLessThanOrEqual(1);
    expect(trigger?.width).toBeCloseTo(bird?.width ?? 0, 0);

    await gardenTrigger(page, 'confirmed').hover();
    const panel = gardenPanel(page);
    await expect(panel).toHaveAttribute('data-garden-capture-preview-panel', 'crop');
    await expect(panel.locator('img')).toHaveAttribute('src', new RegExp(`/api/garden/${garden[fox].id}/crop`));
    await expect(panel).toContainText('Red fox');
    await expect(panel).toContainText('93%');
    await expect(panel.locator('[data-garden-capture-preview-state]')).toHaveText('Species confirmed by you');
    expect(await row.boundingBox()).toEqual(before);
    // The list frame rounds its corners by hiding overflow; the panel escapes it rather than being clipped.
    expect(await panel.evaluate(element => element.parentElement === document.body)).toBe(true);
    await page.mouse.move(5, 5);
    await expect(panel).toHaveCount(0);

    // A pending capture has no name and no score yet, and says only what is true of it.
    await gardenTrigger(page, 'pending').hover();
    await expect(panel).toHaveAttribute('data-garden-capture-preview-panel', 'snapshot');
    await expect(panel).toContainText('Possible animal');
    await expect(panel.locator('[data-garden-capture-preview-state]')).toHaveText('Waiting for automatic identification');
    await expect(panel).not.toContainText('%');
    await page.mouse.move(5, 5);
    await expect(panel).toHaveCount(0);

    // By keyboard: the row's open control comes first, the thumbnail next.
    await page.getByRole('button', { name: /Open Garden capture: Red fox/ }).focus();
    await page.keyboard.press('Tab');
    await expect(gardenTrigger(page, 'confirmed')).toBeFocused();
    await expect(gardenTrigger(page, 'confirmed')).toHaveAccessibleName('Preview Red fox');
    await expect(panel).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(panel).toHaveCount(0);
    await expect(gardenTrigger(page, 'confirmed')).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await expect(panel).toHaveCount(0);

    if (shots) {
        await gardenTrigger(page, 'confirmed').hover();
        await page.screenshot({ path: `${shots}/garden-explorer-row-popout.png` });
    }
    // Activating the thumbnail opens the record, as the row does.
    await gardenTrigger(page, 'confirmed').click();
    await expect(page.getByRole('dialog')).toBeVisible();
    expect(errors).toEqual([]);
});

test('a visitor sees a Garden row pop-out only for a photo the owner shares', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    const { errors, garden, requested } = await openExplorer(page, '&guest=1');
    // The server shares confirmed animals only; this one's photo is not shared, so no address is listed.
    garden.splice(garden.findIndex(item => item.status === 'pending'), 1);
    garden[0] = { ...garden[0], review_token: null as unknown as string, snapshot_url: null, crop_url: null };
    // Lazy images from the first render may still be loading; only requests after this point are the guest's.
    await page.waitForLoadState('networkidle');
    requested.length = 0;
    await reopenList(page);
    const row = page.locator('[data-garden-row="confirmed"]');
    await expect(row.locator('[data-garden-capture-preview]')).toHaveCount(0);
    await expect(row.locator('[data-garden-capture-preview-unlisted]')).toHaveAttribute('aria-hidden', 'true');
    await row.locator('[data-garden-capture-preview-unlisted]').hover();
    await expect(gardenPanel(page)).toHaveCount(0);
    expect(requested.some(path => /^\/api\/garden\/[^/]+\/(crop|snapshot)$/.test(path))).toBe(false);

    // Once the owner shares it, the visitor's row previews it, crediting the owner.
    garden[0] = { ...garden[0], snapshot_url: `/api/garden/${garden[0].id}/snapshot` };
    await reopenList(page);
    await gardenTrigger(page, 'confirmed').hover();
    await expect(gardenPanel(page)).toHaveAttribute('data-garden-capture-preview-panel', 'snapshot');
    await expect(gardenPanel(page).locator('[data-garden-capture-preview-state]')).toHaveText('Owner confirmed');
    expect(errors).toEqual([]);
});

const WORKER_STUCK = 'Garden worker did not stop. Restart the application before running more Garden work.';
const BOTH_MODELS = [{ variant: '4.0.3a', installed: true, size_bytes: 1 }, { variant: '4.0.3b', installed: true, size_bytes: 1 }];
const BY_HAND = 'The automatic check can’t run here, so you decide by hand.';

async function openPending(page: Page) {
    const option = page.locator('[data-explorer-subjects-option="garden"]');
    if (!(await option.isVisible())) await page.locator('[data-explorer-filter-toggle]').click();
    await option.click();
    await page.getByRole('button', { name: /Open Garden capture: Possible animal/ }).click();
    const dialog = page.getByRole('dialog');
    return {
        dialog,
        status: dialog.locator('[data-garden-capture-status]'),
        setup: dialog.locator('[data-garden-model-setup]'),
        closed: dialog.locator('[data-garden-manual-closed]'),
        override: dialog.locator('[data-garden-manual-override]'),
        byHand: dialog.locator('[data-garden-manual-by-hand]'),
        // Dismissal is a reversible action and is never gated on the model.
        dismiss: dialog.locator('[data-garden-capture-bottom-actions]').getByRole('button', { name: /Dismiss/ })
    };
}

for (const [checkModel, installed, extra] of [
    ['missing', false, {}],
    ['ready', true, {}],
    ['blocked by missing species data', true, { catalogue_ready: false }],
    ['blocked by a stopped worker', true, { error: WORKER_STUCK }]
] as const) {
    test(`a pending capture says why it waits when the automatic check model is ${checkModel}`, async ({ page }, testInfo) => {
        await openExplorer(page, '&garden=1');
        await page.route('**/api/garden/identification', route => route.fulfill({ json: {
            country: 'GBR', catalogue_ready: true, busy: false,
            models: [{ variant: '4.0.3a', installed, size_bytes: 1 }, { variant: '4.0.3b', installed: true, size_bytes: 1 }],
            ...extra
        } }));
        const { dialog, status, setup, closed, override, byHand, dismiss } = await openPending(page);
        await expect(override).toBeVisible();
        // The section stays collapsed; any reason it is the owner's to decide is on its summary.
        await expect(override).not.toHaveAttribute('open', '');
        if (!installed || 'catalogue_ready' in extra || 'error' in extra) await expect(override.locator('summary').locator('[data-garden-manual-by-hand]')).toBeVisible();
        await expect(closed).toHaveCount(0);
        await expect(dismiss).toBeEnabled();
        if ('catalogue_ready' in extra || 'error' in extra) {
            // What Garden measured, in its own words: never a model that "could not load", and no
            // model-setup link, because setting a model up would not clear it.
            await expect(status).toHaveText('error' in extra
                ? `Waiting: Garden checks have stopped. ${WORKER_STUCK}`
                : 'Waiting: Garden species data is unavailable, so nothing can identify this yet.');
            await expect(dialog).not.toContainText('could not load');
            await expect(setup).toHaveCount(0);
            // The check is known not to be able to run here, so the owner decides, and is told so.
            await expect(byHand).toHaveText(BY_HAND);
            await page.screenshot({ path: testInfo.outputPath(`garden-pending-${'error' in extra ? 'worker-stopped' : 'species-data'}.png`) });
        } else if (installed) {
            await expect(status).toHaveText('Waiting for automatic identification');
            await expect(setup).toHaveCount(0);
            await expect(byHand).toHaveCount(0);
        } else {
            // The wait has a cause the owner can act on, and the one action that clears it. Until
            // then (offline, or a download that keeps failing) the owner can still decide by hand.
            await expect(status).toHaveText('Waiting: the automatic check model is not downloaded, so nothing can identify this yet.');
            await expect(setup).toHaveText('Set up the automatic check model');
            await expect(setup).toHaveAttribute('href', '/settings/identification#beta');
            await expect(byHand).toHaveText(BY_HAND);
            await page.screenshot({ path: testInfo.outputPath('garden-pending-model-missing.png') });
        }
    });
}

test('model setup is offered whenever the model is what is missing, on a capture the owner already overrode too', async ({ page }) => {
    const { garden } = await openExplorer(page, '&garden=1');
    const pending = garden.find(item => item.status === 'pending')!;
    Object.assign(pending, { automatic_check_overridden: true });
    await page.route('**/api/garden/identification', route => route.fulfill({ json: {
        country: 'GBR', catalogue_ready: true, busy: false,
        models: [{ variant: '4.0.3a', installed: false, size_bytes: 1 }, { variant: '4.0.3b', installed: true, size_bytes: 1 }]
    } }));
    const { setup, override, byHand } = await openPending(page);
    await expect(setup).toHaveText('Set up the automatic check model');
    await expect(override).toBeVisible();
    await expect(byHand).toHaveText(BY_HAND);
});

test('manual override stays closed while the status is being read and after a failed read, with a retry; dismissal never waits', async ({ page }, testInfo) => {
    await openExplorer(page, '&garden=1');
    let answer: 'hold' | 'fail' | 'ok' = 'hold';
    let release = (): void => {};
    await page.route('**/api/garden/identification', async route => {
        if (answer === 'hold') await new Promise<void>(resolve => { release = resolve; });
        if (answer === 'ok') return route.fulfill({ json: { country: 'GBR', catalogue_ready: true, busy: false, models: BOTH_MODELS } });
        return route.fulfill({ status: 503, json: { detail: 'Garden is starting' } });
    });
    const { closed, override, dismiss, dialog } = await openPending(page);

    // Still reading: nothing is opened on a guess.
    await expect(closed).toHaveAttribute('data-garden-manual-closed', 'reading');
    await expect(closed).toContainText('Checking whether the automatic check can run…');
    await expect(override).toHaveCount(0);
    await expect(dismiss).toBeEnabled();

    // The read fails (a 503, or no network): the cause is stated and a retry offered.
    answer = 'fail';
    release();
    await expect(closed).toHaveAttribute('data-garden-manual-closed', 'unread');
    await expect(closed).toContainText('Could not read whether the automatic check can run.');
    const retry = dialog.locator('[data-garden-status-retry]');
    await expect(retry).toHaveText('Try again');
    await expect(override).toHaveCount(0);
    await expect(dismiss).toBeEnabled();
    await page.screenshot({ path: testInfo.outputPath('garden-pending-status-unread.png') });

    // It keeps failing: still closed, still retryable, and the owner is not stuck.
    await retry.click();
    await expect(closed).toHaveAttribute('data-garden-manual-closed', 'unread');
    await expect(dismiss).toBeEnabled();

    // The status comes back: the override opens.
    answer = 'ok';
    await retry.click();
    await expect(override).toBeVisible();
    await expect(closed).toHaveCount(0);
});

test('manual override waits only while the check model is downloading', async ({ page }) => {
    await openExplorer(page, '&garden=1');
    let downloading = true;
    await page.route('**/api/models/activity', route => route.fulfill({ json: { activity: downloading ? { 'garden-speciesnet-4.0.3a': 'downloading' } : {} } }));
    await page.route('**/api/garden/identification', route => route.fulfill({ json: {
        country: 'GBR', catalogue_ready: true, busy: false,
        models: downloading ? [{ variant: '4.0.3a', installed: false, size_bytes: 1 }] : BOTH_MODELS
    } }));
    const { dialog, status, closed, override, dismiss, setup } = await openPending(page);
    // The server reports the download, whichever page or tab started it.
    await expect(status).toHaveText('Waiting: the automatic check model is downloading. Identification starts when it finishes.');
    await expect(closed).toHaveAttribute('data-garden-manual-closed', 'working');
    // The closed note in full: its label and one sentence, with no cause in it.
    await expect(closed.locator('p')).toHaveText(['Manual override', 'Opens once the automatic check can run.']);
    await expect(dialog.locator('#garden-capture-secondary-note')).toHaveText('Opens once the automatic check can run.');
    // The cause is said once in the whole dialog, in the waiting line.
    const said = (await dialog.innerText()).match(/downloading/gi) ?? [];
    expect(said).toHaveLength(1);
    expect((await dialog.innerText()).match(/automatic check model/gi) ?? []).toHaveLength(1);
    await expect(setup).toHaveCount(0);
    await expect(dismiss).toBeEnabled();
    // The download ends on the server: the dialog reads the status again and opens, with no reload.
    downloading = false;
    await expect(override).toBeVisible({ timeout: 10_000 });
    await expect(status).toHaveText('Waiting for automatic identification');
});
