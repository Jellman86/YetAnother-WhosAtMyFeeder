import AxeBuilder from '@axe-core/playwright';
import { test, expect, type Page, type Route } from '@playwright/test';

const minutesAgo = (minutes: number) => new Date(Date.now() - minutes * 60 * 1000).toISOString();

function houseFinchVisit(index: number) {
    const at = minutesAgo(10 + index * 5);
    const representative = {
        frigate_event: `hf-${index}`,
        display_name: 'House Finch',
        scientific_name: 'Haemorhous mexicanus',
        common_name: 'House Finch',
        taxa_id: 1001,
        camera_name: 'feeder-north',
        detection_time: at,
        score: 0.94,
        has_clip: false
    };
    return {
        visit_id: `hf-${index}`,
        start_time: at,
        end_time: at,
        capture_count: 1,
        best_score: 0.94,
        needs_review: false,
        owner_confirmed: false,
        audio_confirmed: false,
        representative,
        latest: representative,
        peak_capture: null
    };
}

const HOUSE_FINCH_VISITS = Array.from({ length: 30 }, (_, index) => houseFinchVisit(index));

function filterPayload() {
    return {
        species: [
            {
                value: 'taxa:1001',
                display_name: 'House Finch',
                common_name: 'House Finch',
                scientific_name: 'Haemorhous mexicanus',
                taxa_id: 1001,
                count: 30
            },
            {
                value: 'taxa:1002',
                display_name: 'Black-capped Chickadee',
                common_name: 'Black-capped Chickadee',
                scientific_name: 'Poecile atricapillus',
                taxa_id: 1002,
                count: 45
            }
        ],
        cameras: ['feeder-north', 'feeder-south'],
        camera_counts: { 'feeder-north': 50, 'feeder-south': 25 },
        totals: { total: 75, favorites: 0, audio_matched: 0, video_analysed: 0, hidden: 0 },
        unit: 'visits',
        gap_seconds: 60
    };
}

interface BurstBoundary {
    visits?: (route: Route, url: URL) => Promise<void> | void;
    filters?: (route: Route, url: URL) => Promise<void> | void;
    record?: (url: URL) => unknown[];
}

type Visit = ReturnType<typeof houseFinchVisit>;

function visitsAnswer(url: URL, visits: Visit[] = HOUSE_FINCH_VISITS) {
    const limit = Number(url.searchParams.get('limit') ?? 24);
    const offset = Number(url.searchParams.get('offset') ?? 0);
    return { total: visits.length, capture_total: visits.length, gap_seconds: 60, visits: visits.slice(offset, offset + limit) };
}

async function openFilteredExplorer(page: Page, boundary: BurstBoundary = {}, query = 'species=taxa:1001') {
    const requests: { visits: URL[]; filters: URL[]; events: URL[] } = { visits: [], filters: [], events: [] };
    const errors: string[] = [];
    page.on('pageerror', (error) => {
        if (!error.message.includes('ResizeObserver loop')) errors.push(error.message);
    });
    if (!page.viewportSize() || page.viewportSize()?.width === 1280) await page.setViewportSize({ width: 1280, height: 900 });
    await page.route('https://fonts.googleapis.com/**', (route) => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', (route) => route.abort());
    await page.route((url) => url.pathname.startsWith('/api/'), (route) => {
        const url = new URL(route.request().url());
        if (url.pathname === '/api/visits') {
            requests.visits.push(url);
            return boundary.visits ? boundary.visits(route, url) : route.fulfill({ json: visitsAnswer(url) });
        }
        if (url.pathname === '/api/events/filters') {
            requests.filters.push(url);
            return boundary.filters ? boundary.filters(route, url) : route.fulfill({ json: filterPayload() });
        }
        if (url.pathname === '/api/events') {
            requests.events.push(url);
            return route.fulfill({ json: boundary.record?.(url) ?? [] });
        }
        if (url.pathname === '/api/events/hidden-count') return route.fulfill({ json: { hidden_count: 0 } });
        if (url.pathname === '/api/garden/visits') return route.fulfill({ json: { visits: [], total: 0, capture_total: 0, limit: 24, offset: 0 } });
        if (url.pathname.endsWith('.jpg')) {
            return route.fulfill({
                contentType: 'image/svg+xml',
                body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="120"><rect width="160" height="120" fill="#4d7c0f"/></svg>'
            });
        }
        if (url.pathname.endsWith('/labels') || url.pathname.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: { count: 0 } });
    });

    await page.goto(`/browser-tests/owner-history.html?surface=explorer&${query}`);
    await expect(card(page, 'hf-0')).toBeVisible();
    await expect.poll(() => requests.filters.length).toBeGreaterThanOrEqual(1);
    await expect(results(page)).toHaveAttribute('aria-busy', 'false');
    return { requests, errors };
}

const results = (page: Page) => page.locator('[data-explorer-results]');
const card = (page: Page, id: string) => page.locator(`[data-explorer-visit="${id}"] [data-detection-card]`);
const notice = (page: Page) => page.locator('[data-explorer-live-updates]');
const nextPage = (page: Page) => page.getByRole('button', { name: 'Next page' });

const HOUSE_FINCH = { display_name: 'House Finch', scientific_name: 'Haemorhous mexicanus', common_name: 'House Finch', taxa_id: 1001 };
const CHICKADEE = { display_name: 'Black-capped Chickadee', scientific_name: 'Poecile atricapillus', common_name: 'Black-capped Chickadee', taxa_id: 1002 };
type Species = typeof HOUSE_FINCH;

/** The store calls the app's live stream makes for each message, made without a server. */
async function live(page: Page, call: 'addDetection' | 'updateDetection' | 'removeDetection' | 'startReclassification' | 'completeReclassification', ...args: unknown[]) {
    await page.evaluate(async ({ call, args }) => {
        const path = '/src/lib/stores/detections.svelte.ts';
        const mod: { detectionsStore: Record<string, (...given: unknown[]) => void> } = await import(/* @vite-ignore */ path);
        mod.detectionsStore[call](...args);
    }, { call, args });
}

const arrive = (page: Page, id: string, species: Species) =>
    live(page, 'addDetection', { frigate_event: id, ...species, camera_name: 'feeder-north', detection_time: new Date().toISOString(), score: 0.92 });

/** Every moment the results were dimmed, or their first card changed, from now on. */
async function watchResults(page: Page) {
    await page.evaluate(() => {
        const pane = document.querySelector('[data-explorer-results]');
        const first = () => document.querySelector('[data-explorer-visit]')?.getAttribute('data-explorer-visit') ?? null;
        const seen = { dimmed: 0, firstCards: [first()] };
        (window as unknown as { __seen: typeof seen }).__seen = seen;
        const look = () => {
            if (document.querySelector('[data-explorer-results]')?.getAttribute('data-explorer-stale') === 'true') seen.dimmed += 1;
            if (first() !== seen.firstCards.at(-1)) seen.firstCards.push(first());
        };
        if (pane?.parentElement) new MutationObserver(look).observe(pane.parentElement, { subtree: true, childList: true, attributes: true });
    });
    return () => page.evaluate(() => (window as unknown as { __seen: { dimmed: number; firstCards: (string | null)[] } }).__seen);
}

test('captures of other species leave a filtered Explorer alone (#1390)', async ({ page }) => {
    const { requests, errors } = await openFilteredExplorer(page);
    const before = [requests.visits.length, requests.filters.length];
    const seen = await watchResults(page);

    for (let i = 0; i < 4; i++) {
        await arrive(page, `chickadee-${i}`, CHICKADEE);
        await page.waitForTimeout(250);
    }
    await page.waitForTimeout(900);

    expect([requests.visits.length, requests.filters.length]).toEqual(before);
    expect(await seen()).toEqual({ dimmed: 0, firstCards: ['hf-0'] });
    await expect(notice(page)).toHaveCount(0);
    expect(errors).toEqual([]);
});

test('matching captures wait behind a quiet notice until the reader brings them in (#1390)', async ({ page }) => {
    let visits = HOUSE_FINCH_VISITS;
    let release: (() => void) | null = null;
    let hold = false;
    const { requests, errors } = await openFilteredExplorer(page, {
        visits: async (route, url) => {
            if (hold) await new Promise<void>((resolve) => { release = resolve; });
            await route.fulfill({ json: visitsAnswer(url, visits) });
        }
    });
    const before = requests.visits.length;
    const seen = await watchResults(page);
    const place = await card(page, 'hf-0').boundingBox();
    const status = page.locator('[data-explorer-live-status]');
    await expect(status).toHaveText('');

    for (let i = 0; i < 5; i++) await arrive(page, `hf-live-${i}`, HOUSE_FINCH);
    await expect(notice(page)).toHaveText('Show new captures');
    await expect(status).toHaveText('New captures are ready to show.');
    await page.waitForTimeout(900);
    // Nothing was asked for, and the notice took no room from the list.
    expect(requests.visits.length).toBe(before);
    expect(await seen()).toEqual({ dimmed: 0, firstCards: ['hf-0'] });
    expect(await card(page, 'hf-0').boundingBox()).toEqual(place);

    visits = [{ ...houseFinchVisit(0), visit_id: 'hf-live-0', representative: { ...houseFinchVisit(0).representative, frigate_event: 'hf-live-0' } }, ...HOUSE_FINCH_VISITS];
    hold = true;
    await notice(page).focus();
    await page.keyboard.press('Enter');
    // Their own action: it says it is loading, and moves the reader to the count that will announce it.
    await expect(results(page)).toHaveAttribute('aria-busy', 'true');
    await expect(notice(page)).toHaveCount(0);
    await expect(page.locator('[data-explorer-count]')).toBeFocused();
    await expect.poll(() => release).not.toBeNull();
    (release as (() => void) | null)?.();
    await expect(card(page, 'hf-live-0')).toBeVisible();
    await expect(notice(page)).toHaveCount(0);
    expect(requests.visits.length).toBe(before + 1);
    expect(errors).toEqual([]);
});

test('page 2 holds still, and new captures are brought in where they are: on the first page (#1390)', async ({ page }) => {
    const { requests, errors } = await openFilteredExplorer(page);
    await arrive(page, 'hf-before-page2', HOUSE_FINCH);
    await nextPage(page).click();
    await expect(card(page, 'hf-24')).toBeVisible();
    // It is still news: page 2 does not hold it.
    await expect(notice(page)).toHaveText('Show new captures');
    const before = requests.visits.length;
    const seen = await watchResults(page);

    for (let i = 0; i < 3; i++) {
        await arrive(page, `hf-on-page2-${i}`, HOUSE_FINCH);
        await page.waitForTimeout(250);
    }
    await page.waitForTimeout(900);
    expect(requests.visits.length).toBe(before);
    expect(await seen()).toEqual({ dimmed: 0, firstCards: ['hf-24'] });

    await notice(page).hover();
    await expect(page.getByRole('tooltip')).toContainText('New captures are on the first page.');
    await notice(page).click();
    await expect(card(page, 'hf-0')).toBeVisible();
    expect(requests.visits.at(-1)?.searchParams.get('offset')).toBe('0');
    expect(requests.visits.length).toBe(before + 1);
    await expect(notice(page)).toHaveCount(0);
    expect(errors).toEqual([]);
});

test('scroll, focus, an open record and a selection survive a burst (#1390)', async ({ page }) => {
    const { requests } = await openFilteredExplorer(page);
    await card(page, 'hf-12').scrollIntoViewIfNeeded();
    const link = card(page, 'hf-12').getByRole('button').first();
    await link.focus();
    const at = await page.evaluate(() => ({ scroll: window.scrollY, focus: document.activeElement?.closest('[data-explorer-visit]')?.getAttribute('data-explorer-visit') }));
    expect(at.focus).toBe('hf-12');
    const reads = requests.visits.length;
    for (let i = 0; i < 6; i++) await arrive(page, `burst-${i}`, i % 2 ? CHICKADEE : HOUSE_FINCH);
    await page.waitForTimeout(1_200);
    expect(await page.evaluate(() => ({ scroll: window.scrollY, focus: document.activeElement?.closest('[data-explorer-visit]')?.getAttribute('data-explorer-visit') }))).toEqual(at);

    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog')).toBeVisible();
    for (let i = 0; i < 6; i++) await arrive(page, `burst-open-${i}`, HOUSE_FINCH);
    await page.waitForTimeout(1_200);
    await expect(page.getByRole('dialog')).toBeVisible();
    expect(requests.visits.length).toBe(reads);
});

test('a capture renamed, checked or removed on screen shows it in place, without reading the list (#1390)', async ({ page }) => {
    const checked = { ...houseFinchVisit(2).representative, ...HOUSE_FINCH, score: 0.99, video_classification_status: 'completed', video_classification_label: 'House Finch', video_classification_score: 0.99 };
    const { requests, errors } = await openFilteredExplorer(page, { record: (url) => (url.searchParams.get('event_id') === 'hf-2' ? [checked] : []) });
    const before = [requests.visits.length, requests.filters.length];
    // Where each card sits in the document, so that the page scrolling to a focused card is not a move.
    const places = () => page.evaluate(() => [0, 1, 2, 3, 8].map((index) => {
        const box = document.querySelector(`[data-explorer-visit="hf-${index}"]`)?.getBoundingClientRect();
        return box ? [box.left + scrollX, box.top + scrollY, box.width, box.height].map(Math.round) : null;
    }));
    const placed = await places();

    // Renamed elsewhere: the new name is on the card at once, and the list says it may differ now.
    await live(page, 'updateDetection', { ...houseFinchVisit(1).representative, ...CHICKADEE }, { fromSse: true });
    await expect(card(page, 'hf-1')).toContainText('Black-capped Chickadee');
    await expect(notice(page)).toHaveText('Refresh list');

    // A finished clip check reads its own record and nothing else.
    await live(page, 'startReclassification', 'hf-2', 15, 'video');
    await live(page, 'completeReclassification', 'hf-2', [], 'success');
    await expect.poll(() => requests.events.map((url) => url.searchParams.get('event_id'))).toEqual(['hf-2']);
    await expect(card(page, 'hf-2')).toContainText('99%');

    // Deleted elsewhere: the card is out of sight and reach, its place is kept, and focus stays there.
    await card(page, 'hf-3').getByRole('button').first().focus();
    await live(page, 'removeDetection', 'hf-3');
    const gone = page.locator('[data-explorer-visit="hf-3"]');
    await expect(gone.locator('[data-explorer-departed]')).toHaveText('This capture was hidden or deleted.');
    await expect(gone.locator('[data-explorer-departed]')).toBeFocused();
    await expect(card(page, 'hf-3')).toBeHidden();
    // Hidden elsewhere: the same.
    await live(page, 'updateDetection', { ...houseFinchVisit(8).representative, is_hidden: true }, { fromSse: true });
    await expect(page.locator('[data-explorer-visit="hf-8"] [data-explorer-departed]')).toBeVisible();

    expect(await places()).toEqual(placed);
    expect([requests.visits.length, requests.filters.length]).toEqual(before);
    expect(errors).toEqual([]);
});

test('a clip check that changes the bird shows the new bird’s name on its card', async ({ page }) => {
    // As the server answers: the light list fields leave out the names and the video reading.
    const LIST_FIELDS = ['frigate_event', 'display_name', 'camera_name', 'detection_time', 'score', 'has_clip'];
    const checked = { ...houseFinchVisit(2).representative, ...CHICKADEE, display_name: 'Poecile atricapillus', score: 0.97 };
    const { requests, errors } = await openFilteredExplorer(page, {
        record: (url) => [url.searchParams.get('fields') === 'list' ? Object.fromEntries(Object.entries(checked).filter(([field]) => LIST_FIELDS.includes(field))) : checked]
    });
    await expect(card(page, 'hf-2')).toContainText('House Finch');

    await live(page, 'startReclassification', 'hf-2', 15, 'video');
    await live(page, 'completeReclassification', 'hf-2', [], 'success');

    await expect(card(page, 'hf-2')).toContainText('97%');
    await expect(card(page, 'hf-2')).toContainText('Black-capped Chickadee');
    await expect(card(page, 'hf-2')).not.toContainText('House Finch');
    expect(requests.events).toHaveLength(1);
    expect(errors).toEqual([]);
});

for (const { name, width, size } of [{ name: '390px', width: 390, size: '100%' }, { name: '320px with text at 200%', width: 320, size: '200%' }]) {
    test(`on a phone at ${name} the notice covers nothing and moves nothing`, async ({ page }) => {
        await page.setViewportSize({ width, height: 800 });
        // The longest wording of any language.
        await page.addInitScript(() => localStorage.setItem('preferred-language', 'fr'));
        await openFilteredExplorer(page);
        await page.evaluate((fontSize) => { document.documentElement.style.fontSize = fontSize; }, size);
        const search = page.locator('[data-explorer-search]').first();
        const top = async () => Math.round((await search.boundingBox())?.y ?? 0);
        const before = await top();

        await arrive(page, 'hf-new', HOUSE_FINCH);

        await expect(notice(page)).toHaveText('Afficher les nouvelles captures');
        const box = await notice(page).boundingBox();
        expect(await top()).toBe(before);
        expect(Math.round((box?.y ?? 0) + (box?.height ?? 0))).toBeLessThanOrEqual(before);
        expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(width);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    });
}

test('a record removed elsewhere leaves the selection (#1390)', async ({ page }) => {
    const rows = HOUSE_FINCH_VISITS.map((visit) => visit.representative);
    await openFilteredExplorer(page, { record: () => rows.slice(0, 24) });
    await page.getByRole('button', { name: 'Multi-select' }).first().click();
    await expect(page.locator('[data-explorer-selection-count]')).toHaveText('No captures selected');
    await page.locator('[data-detection-card]').nth(0).getByRole('button').first().click();
    await page.locator('[data-detection-card]').nth(1).getByRole('button').first().click();
    await expect(page.locator('[data-explorer-selection-count]')).toHaveText('2 captures selected');
    await arrive(page, 'hf-new', HOUSE_FINCH);
    await live(page, 'removeDetection', 'hf-0');
    await expect(page.locator('[data-explorer-selection-count]')).toHaveText('1 capture selected');
});

test('turning a page cancels the counts being read, shows it is loading and is never restarted (#1390)', async ({ page }) => {
    const cancelled: string[] = [];
    let holdCounts = false;
    let release: (() => void) | null = null;
    const { requests } = await openFilteredExplorer(page, {
        filters: async (route) => {
            if (holdCounts) return;
            await route.fulfill({ json: filterPayload() });
        },
        visits: async (route, url) => {
            if (url.searchParams.get('offset') === '24') await new Promise<void>((resolve) => { release = resolve; });
            await route.fulfill({ json: visitsAnswer(url) });
        }
    });
    page.on('requestfailed', (request) => cancelled.push(new URL(request.url()).pathname));
    holdCounts = true;
    await arrive(page, 'hf-new', HOUSE_FINCH);
    await notice(page).click();
    await expect(results(page)).toHaveAttribute('aria-busy', 'false');
    await expect.poll(() => requests.filters.length).toBe(2);

    await nextPage(page).click();
    await expect(results(page)).toHaveAttribute('aria-busy', 'true');
    await expect(results(page)).toHaveAttribute('data-explorer-stale', 'true');
    await expect.poll(() => cancelled).toEqual(['/api/events/filters']);
    for (let i = 0; i < 5; i++) {
        await arrive(page, `during-${i}`, HOUSE_FINCH);
        await page.waitForTimeout(250);
    }
    expect(requests.visits.filter((url) => url.searchParams.get('offset') === '24')).toHaveLength(1);
    expect(cancelled).toEqual(['/api/events/filters']);
    (release as (() => void) | null)?.();
    await expect(card(page, 'hf-24')).toBeVisible();
});

test('with nothing on screen, the first match appears without being asked for (#1390)', async ({ page }) => {
    let visits: Visit[] = HOUSE_FINCH_VISITS;
    const { requests } = await openFilteredExplorer(page, { visits: (route, url) => route.fulfill({ json: visitsAnswer(url, visits) }) });
    visits = [];
    await page.locator('[data-explorer-visit]').first().waitFor();
    await arrive(page, 'hf-new', HOUSE_FINCH);
    await notice(page).click();
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'empty-filtered');
    const before = requests.visits.length;
    await arrive(page, 'chickadee', CHICKADEE);
    await page.waitForTimeout(900);
    expect(requests.visits.length).toBe(before);
    visits = HOUSE_FINCH_VISITS.slice(0, 1);
    await arrive(page, 'hf-newer', HOUSE_FINCH);
    await expect(card(page, 'hf-0')).toBeVisible();
});

for (const theme of ['light', 'dark'] as const) {
    test(`the notice and a removed capture have no serious accessibility violation, ${theme} (#1390)`, async ({ page }) => {
        await openFilteredExplorer(page, {}, `species=taxa:1001&theme=${theme}`);
        await arrive(page, 'hf-new', HOUSE_FINCH);
        await live(page, 'removeDetection', 'hf-1');
        await expect(notice(page)).toBeVisible();
        await expect(page.locator('[data-explorer-departed]')).toBeVisible();
        const found = await new AxeBuilder({ page }).include('[data-explorer-count-line]').include('[data-explorer-visit="hf-1"]').analyze();
        expect(found.violations.filter((violation) => ['serious', 'critical'].includes(violation.impact ?? '')).map((violation) => violation.id)).toEqual([]);
    });
}

/** One heavy read at a time, as the server runs them, each taking this long. */
const SERVER_READ_MS = 400;

test('paging through 20 seconds of five captures a second asks only for the pages turned (#1390)', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    let lane = Promise.resolve();
    const inTurn = async () => {
        const turn = lane.then(() => new Promise<void>((resolve) => { setTimeout(resolve, SERVER_READ_MS); }));
        lane = turn;
        await turn;
    };
    const visits = Array.from({ length: 200 }, (_, index) => houseFinchVisit(index));
    const { requests, errors } = await openFilteredExplorer(page, {
        visits: async (route, url) => { await inTurn(); await route.fulfill({ json: visitsAnswer(url, visits) }).catch(() => undefined); },
        filters: async (route) => { await inTurn(); await route.fulfill({ json: filterPayload() }).catch(() => undefined); }
    });
    const before = requests.visits.length;
    const seen = await watchResults(page);

    // The page itself keeps the beat, so a slow test runner cannot thin the burst.
    await page.evaluate(async ({ finch, chickadee }) => {
        const path = '/src/lib/stores/detections.svelte.ts';
        const mod: { detectionsStore: { addDetection: (det: Record<string, unknown>) => void } } = await import(/* @vite-ignore */ path);
        const burst = { sent: 0 };
        (window as unknown as { __burst: typeof burst }).__burst = burst;
        const timer = setInterval(() => {
            burst.sent += 1;
            mod.detectionsStore.addDetection({ frigate_event: `burst-${burst.sent}`, ...(burst.sent % 2 ? finch : chickadee), camera_name: 'feeder-north', detection_time: new Date().toISOString(), score: 0.9 });
            if (burst.sent >= 100) clearInterval(timer);
        }, 200);
    }, { finch: HOUSE_FINCH, chickadee: CHICKADEE });

    const pageChanges: number[] = [];
    for (const offset of [24, 48, 72, 96]) {
        await page.waitForTimeout(4_000);
        const asked = Date.now();
        await nextPage(page).click();
        await expect(card(page, `hf-${offset}`)).toBeVisible({ timeout: 30_000 });
        await expect(results(page)).toHaveAttribute('aria-busy', 'false', { timeout: 30_000 });
        pageChanges.push(Date.now() - asked);
    }
    await expect.poll(() => page.evaluate(() => (window as unknown as { __burst: { sent: number } }).__burst.sent), { timeout: 30_000 }).toBe(100);

    const measured = { listRequests: requests.visits.length - before, countRequests: requests.filters.length, pageChanges, firstCards: (await seen()).firstCards };
    await testInfo.attach('burst', { body: JSON.stringify(measured), contentType: 'application/json' });
    console.log(`burst: ${JSON.stringify(measured)}`);
    expect(measured.listRequests).toBe(4);
    expect(measured.firstCards).toEqual(['hf-0', 'hf-24', 'hf-48', 'hf-72', 'hf-96']);
    // One read of the page, with room for a slow machine, and never a second read ahead of it.
    expect(Math.max(...pageChanges)).toBeLessThan(SERVER_READ_MS * 4);
    expect(errors).toEqual([]);
});
