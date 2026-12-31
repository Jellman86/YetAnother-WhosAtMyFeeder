import { test, expect, type Page, type Route } from '@playwright/test';

// The Explorer checks what is on screen again where it is, for a visitor and for Garden animals
// alone: neither is told which record changed (#1390). The server here filters, orders and caps
// its answers as the real one does, and its history moves on while the page is open.

const MINUTE = 60_000;
const startedAt = Date.now();
/** What the server gives a visitor at most, whatever is asked for. */
const GUEST_CAP = 50;

function visit(id: string, at: number) {
    const time = new Date(at).toISOString();
    const representative = {
        frigate_event: id, display_name: 'House Finch', scientific_name: 'Haemorhous mexicanus', common_name: 'House Finch', taxa_id: 1001,
        camera_name: 'feeder-north', detection_time: time, score: 0.94, has_clip: false
    };
    return {
        visit_id: id, start_time: time, end_time: time, capture_count: 1, best_score: 0.94, needs_review: false, owner_confirmed: false,
        audio_confirmed: false, representative, latest: representative, peak_capture: null
    };
}

function gardenVisit(id: string, at: number) {
    const time = new Date(at).toISOString();
    const representative = {
        id, camera: 'patio', frigate_label: 'cat', observed_at: time, status: 'pending', reviewed_at: null, snapshot_url: null, crop_url: null,
        source_kind: 'frigate_event', motion_source: null, automatic_check: null, automatic_check_overridden: false, review_token: 'a'.repeat(64),
        owner_identification: null, identification: null
    };
    return { id, kind: 'single', capture_count: 1, start_time: time, end_time: time, representative };
}

const finches = (count: number) => Array.from({ length: count }, (_, index) => visit(`hf-${index}`, startedAt - (10 + index * 5) * MINUTE));
/** Visits that came after the page was read, each a second newer than the one before it. */
const arrivals = (from: number, to: number) => Array.from({ length: to - from }, (_, index) => visit(`new-${from + index}`, Date.now() + (index - to) * 10));

interface Feeder {
    visits: ReturnType<typeof visit>[];
    garden: ReturnType<typeof gardenVisit>[];
    reads: URL[];
    gardenReads: URL[];
    /** Runs once an answer is made and before it is sent; what it returns is waited for. */
    before: ((url: URL, route: Route) => Promise<void> | void) | null;
    /** The count beside the House Finch filter. */
    finchCount: number;
    /** What an open visit's captures are called. */
    captureName: string;
}

function part<T>(rows: T[], at: (row: T) => string, url: URL, cap: number): { rows: T[]; total: number; limit: number; offset: number } {
    const bound = (name: string) => Date.parse(url.searchParams.get(name) ?? '');
    const from = Math.max(bound('start_time') || 0, bound('start') || 0, bound('page_start') || 0);
    const to = Math.min(bound('end_time') || Infinity, bound('end') || Infinity, bound('page_end') || Infinity);
    const inWindow = rows.filter((row) => Date.parse(at(row)) >= from && Date.parse(at(row)) <= to).sort((a, b) => Date.parse(at(b)) - Date.parse(at(a)));
    const limit = Math.min(Number(url.searchParams.get('limit') ?? 24), cap);
    const offset = Number(url.searchParams.get('offset') ?? 0);
    return { rows: inWindow.slice(offset, offset + limit), total: inWindow.length, limit, offset };
}

async function openExplorer(page: Page, query: string, feeder: Partial<Feeder> = {}): Promise<Feeder> {
    const served: Feeder = { visits: finches(30), garden: [], reads: [], gardenReads: [], before: null, finchCount: 30, captureName: 'House Finch', ...feeder };
    const cap = query.includes('guest=1') ? GUEST_CAP : 500;
    await page.route('https://fonts.googleapis.com/**', (route) => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', (route) => route.abort());
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        const url = new URL(route.request().url());
        const answer = (json: unknown) => route.fulfill({ json }).catch(() => undefined);
        if (url.pathname === '/api/visits') {
            served.reads.push(url);
            const { rows, total } = part(served.visits, (row) => row.end_time, url, cap);
            await served.before?.(url, route);
            return answer({ visits: rows, total, capture_total: total, gap_seconds: 60 });
        }
        if (url.pathname === '/api/garden/visits') {
            served.gardenReads.push(url);
            const { rows, ...rest } = part(served.garden, (row) => row.end_time, url, cap);
            await served.before?.(url, route);
            return answer({ visits: rows, capture_total: rest.total, ...rest });
        }
        if (url.pathname === '/api/events/filters') {
            const count = served.finchCount;
            await served.before?.(url, route);
            return answer({
                species: [{ value: 'taxa:1001', display_name: 'House Finch', common_name: 'House Finch', scientific_name: 'Haemorhous mexicanus', taxa_id: 1001, count }],
                cameras: ['feeder-north'], camera_counts: { 'feeder-north': count },
                totals: { total: count, favorites: 0, audio_matched: 0, video_analysed: 0, hidden: 0 }, unit: 'visits', gap_seconds: 60
            });
        }
        if (url.pathname.endsWith('/captures')) {
            const named = { ...served.visits[0].representative, common_name: served.captureName, display_name: served.captureName };
            return answer({ captures: [0, 1, 2].map((index) => ({ ...named, frigate_event: index ? `hf-0-${index}` : 'hf-0' })), total: 3 });
        }
        if (url.pathname.endsWith('.jpg')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="120"/>' });
        if (url.pathname.endsWith('/labels') || url.pathname.endsWith('/species')) return answer([]);
        return answer({ count: 0 });
    });
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(`/browser-tests/owner-history.html?surface=explorer&${query}`);
    await expect(rows(page).first()).toBeVisible();
    await expect(results(page)).toHaveAttribute('aria-busy', 'false');
    return served;
}

const results = (page: Page) => page.locator('[data-explorer-results]');
const rows = (page: Page) => page.locator('[data-explorer-visit], [data-garden-card]');
const notice = (page: Page) => page.locator('[data-explorer-live-updates]');
const shownVisits = (page: Page) => page.locator('[data-explorer-visit]').evaluateAll((nodes) => nodes.map((node) => node.getAttribute('data-explorer-visit')));
const firstVisits = (count: number) => Array.from({ length: count }, (_, index) => `hf-${index}`);

/** The visitor's scheduled refresh came round, as the app tells it to the page. */
const guestRefresh = (page: Page) => page.evaluate(async () => {
    const path = '/src/lib/stores/detections.svelte.ts';
    const store: { detectionsStore: { publicHistoryVersion: number } } = await import(/* @vite-ignore */ path);
    store.detectionsStore.publicHistoryVersion += 1;
});
/** The owner's live stream came back after a gap, as the app tells it to the page. */
const ownerReturns = (page: Page) => page.evaluate(async () => {
    const path = '/src/lib/stores/detections.svelte.ts';
    const store: { detectionsStore: { markChangesMissed: () => void } } = await import(/* @vite-ignore */ path);
    store.detectionsStore.markChangesMissed();
});
/** For nine seconds the refresh comes round again well before a slow read has had time to answer. */
const guestBurst = (page: Page) => page.evaluate(async () => {
    const path = '/src/lib/stores/detections.svelte.ts';
    const store: { detectionsStore: { publicHistoryVersion: number } } = await import(/* @vite-ignore */ path);
    const timer = setInterval(() => { store.detectionsStore.publicHistoryVersion += 1; }, 900);
    setTimeout(() => clearInterval(timer), 9_000);
});
const gardenChange = (page: Page) => page.evaluate(() => { window.dispatchEvent(new Event('fixture-garden-change')); });

/** Every number of rows on screen, and every loading state, from now on. */
async function watchRows(page: Page) {
    await page.evaluate(() => {
        const count = () => document.querySelectorAll('[data-explorer-visit], [data-garden-card]').length;
        const seen = { counts: [count()], states: [] as (string | null | undefined)[] };
        (window as unknown as { __rows: typeof seen }).__rows = seen;
        new MutationObserver(() => {
            if (count() !== seen.counts.at(-1)) seen.counts.push(count());
            const state = document.querySelector('[data-explorer-results]')?.getAttribute('data-explorer-results');
            if (state !== seen.states.at(-1)) seen.states.push(state);
        }).observe(document.body, { subtree: true, childList: true, attributes: true });
    });
    return () => page.evaluate(() => (window as unknown as { __rows: { counts: number[]; states: string[] } }).__rows);
}

test('a visitor keeps every row still shared, however many visits arrive (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'species=taxa:1001&guest=1');
    expect(await shownVisits(page)).toEqual(firstVisits(24));
    const seen = await watchRows(page);
    let arrived = 0;
    for (const total of [30, 40, 47, 60, 200]) {
        feeder.visits = [...arrivals(arrived, total), ...feeder.visits];
        arrived = total;
        const before = feeder.reads.length;
        await guestRefresh(page);
        await expect.poll(() => feeder.reads.length).toBeGreaterThan(before);
        await page.waitForTimeout(400);
        expect(await shownVisits(page), `after ${total} new visits`).toEqual(firstVisits(24));
        await expect(notice(page)).toHaveText('Show new captures');
    }
    expect(await seen()).toEqual({ counts: [24], states: ['results'] });

    // One that is no longer shared still goes, from the middle of what is on screen.
    feeder.visits = feeder.visits.filter((row) => row.visit_id !== 'hf-5');
    await guestRefresh(page);
    await expect(page.locator('[data-explorer-visit="hf-5"]')).toHaveCount(0);
    expect(await shownVisits(page)).toEqual(firstVisits(24).filter((id) => id !== 'hf-5'));

    await notice(page).click();
    await expect(page.locator('[data-explorer-visit^="new-"]')).toHaveCount(24);
});

test('a visitor on a later page keeps its rows too, and is told of new captures (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'species=taxa:1001&guest=1', { visits: finches(60) });
    await page.getByRole('button', { name: 'Next page' }).click();
    await expect(page.locator('[data-explorer-visit="hf-24"]')).toBeVisible();
    await expect(results(page)).toHaveAttribute('aria-busy', 'false');
    const second = firstVisits(48).slice(24);
    feeder.visits = [...arrivals(0, 60), ...feeder.visits];
    await guestRefresh(page);
    await expect(notice(page)).toHaveText('Show new captures');
    expect(await shownVisits(page)).toEqual(second);

    // Rows ahead of the page left the history, so everything on it now sits earlier in the list.
    feeder.visits = feeder.visits.filter((row) => !['hf-1', 'hf-2', 'hf-3', 'hf-30'].includes(row.visit_id));
    await guestRefresh(page);
    await expect(page.locator('[data-explorer-visit="hf-30"]')).toHaveCount(0);
    expect(await shownVisits(page)).toEqual(second.filter((id) => id !== 'hf-30'));
});

test('when a row’s place cannot be confirmed, the visitor’s page is withdrawn and read in full (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'species=taxa:1001&guest=1');
    const seen = await watchRows(page);
    // Captures filed late, all timed inside the page: more than the bounded search reads through.
    feeder.visits = [...Array.from({ length: 300 }, (_, index) => visit(`late-${index}`, startedAt - 9 * MINUTE - index)), ...feeder.visits];
    const before = feeder.reads.length;
    await guestRefresh(page);
    await expect(page.locator('[data-explorer-visit="late-0"]')).toBeVisible();
    await expect(rows(page)).toHaveCount(24);
    // Never part of a page: all of it, nothing while it is read, then all of what is there now.
    expect((await seen()).counts).toEqual([24, 0, 24]);
    // Three to look for the rows, and the full read that follows.
    expect(feeder.reads.length - before).toBe(4);
});

test('Garden animals alone keep their rows, however many arrive (#1390)', async ({ page }) => {
    const animals = (prefix: string, count: number, first: number) => Array.from({ length: count }, (_, index) => gardenVisit(`${prefix}${String(index).padStart(31, '0')}`, first - index * MINUTE));
    const feeder = await openExplorer(page, 'garden=1&visitors=garden', { garden: animals('a', 30, startedAt - 200 * MINUTE) });
    await expect(page.locator('[data-garden-card]')).toHaveCount(24);
    const seen = await watchRows(page);
    for (const [prefix, count, first] of [['b', 60, 190], ['c', 60, 100]] as const) {
        const before = feeder.gardenReads.length;
        feeder.garden = [...animals(prefix, count, startedAt - first * MINUTE), ...feeder.garden];
        await gardenChange(page);
        await expect.poll(() => feeder.gardenReads.length).toBeGreaterThan(before);
        await page.waitForTimeout(400);
        await expect(notice(page)).toHaveText('Show new captures');
    }
    expect((await seen()).counts).toEqual([24]);
});

test('when an owner’s rows cannot be found again they stay, and a fresh list is offered (#1390)', async ({ page }) => {
    const animals = (prefix: string, count: number, first: number) => Array.from({ length: count }, (_, index) => gardenVisit(`${prefix}${String(index).padStart(31, '0')}`, first - index * 1_000));
    const feeder = await openExplorer(page, 'garden=1&visitors=garden', { garden: animals('a', 30, startedAt - 200 * MINUTE) });
    const seen = await watchRows(page);
    feeder.garden = [...animals('b', 900, startedAt - 10 * MINUTE), ...feeder.garden];
    await gardenChange(page);
    await expect(notice(page)).toHaveText('Refresh list');
    expect((await seen()).counts).toEqual([24]);
});

test('a slow refresh finishes during a burst, so what is no longer shared goes (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'species=taxa:1001&guest=1');
    const slow = 1_500;
    feeder.before = (url) => (url.pathname === '/api/visits' ? new Promise<void>((resolve) => { setTimeout(resolve, slow); }) : undefined);
    feeder.visits = feeder.visits.filter((row) => row.visit_id !== 'hf-3');
    const before = feeder.reads.length;
    await guestBurst(page);
    await expect(page.locator('[data-explorer-visit="hf-3"]')).toHaveCount(0, { timeout: 6_000 });
    const reads = feeder.reads.length - before;
    expect(reads, 'reads begun by the time the first had answered').toBeLessThanOrEqual(3);
    expect(await shownVisits(page)).toEqual(firstVisits(24).filter((id) => id !== 'hf-3'));

    // A change heard while a read runs is read once more after it.
    feeder.visits = feeder.visits.filter((row) => row.visit_id !== 'hf-4');
    await expect(page.locator('[data-explorer-visit="hf-4"]')).toHaveCount(0, { timeout: 6_000 });
});

test('a Garden change waits for the Garden animals of the page the reader turned to (#1390)', async ({ page }) => {
    // One animal beside the visits of page 1, and one beside those of page 2.
    const garden = [gardenVisit('a'.repeat(32), startedAt - 31 * MINUTE), gardenVisit('b'.repeat(32), startedAt - 161 * MINUTE)];
    const feeder = await openExplorer(page, 'garden=1', { visits: finches(60), garden });
    const animals = page.locator('[data-garden-card]');
    await expect(animals).toHaveCount(1);
    let release: (() => void) | null = null;
    feeder.before = (url) => (url.pathname === '/api/garden/visits' && !release ? new Promise<void>((resolve) => { release = resolve; }) : undefined);
    await page.getByRole('button', { name: 'Next page' }).click();
    await expect(page.locator('[data-explorer-visit="hf-24"]')).toBeVisible();
    await expect.poll(() => release).not.toBeNull();
    await expect(results(page)).toHaveAttribute('aria-busy', 'false');
    const reads = feeder.gardenReads.length;
    await gardenChange(page);
    await page.waitForTimeout(900);
    const readsMeanwhile = feeder.gardenReads.length - reads;
    (release as (() => void) | null)?.();
    await expect(animals).toHaveCount(1);
    await expect.poll(() => feeder.gardenReads.length).toBe(reads + 1);
    await page.waitForTimeout(300);
    await expect(animals).toHaveCount(1);
    expect(readsMeanwhile, 'reads begun over the reader’s own').toBe(0);
});

test('a visitor’s refresh reads the counts beside the filters again (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'guest=1');
    const count = page.locator('[data-explorer-species-list] [data-explorer-facet-count]').first();
    await expect(count).toHaveText('30');
    feeder.finchCount = 31;
    await guestRefresh(page);
    await expect(count).toHaveText('31');
});

test('slow counts land during a burst too (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'guest=1');
    const count = page.locator('[data-explorer-species-list] [data-explorer-facet-count]').first();
    await expect(count).toHaveText('30');
    feeder.before = (url) => (url.pathname === '/api/events/filters' ? new Promise<void>((resolve) => { setTimeout(resolve, 1_500); }) : undefined);
    feeder.finchCount = 31;
    await guestBurst(page);
    await expect(count).toHaveText('31', { timeout: 6_000 });
});

test('a page that could be confirmed stays when only what is new could not be asked (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'species=taxa:1001&guest=1');
    const seen = await watchRows(page);
    feeder.before = (url, route) => (url.searchParams.has('start_time') ? route.fulfill({ status: 503, json: { detail: 'Service unavailable' } }) : undefined);
    feeder.visits = [...arrivals(0, 3), ...feeder.visits.filter((row) => row.visit_id !== 'hf-5')];
    await guestRefresh(page);
    await expect.poll(() => feeder.reads.some((url) => url.searchParams.has('start_time'))).toBe(true);
    await page.waitForTimeout(400);
    expect((await seen()).counts).toEqual([24, 23]);
    // The next refresh asks again.
    feeder.before = null;
    await guestRefresh(page);
    await expect(notice(page)).toHaveText('Show new captures');
});

test('a visitor’s page is withdrawn when its refresh fails, and read again in full (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'species=taxa:1001&guest=1');
    let release: (() => void) | null = null;
    const before = feeder.reads.length;
    feeder.before = (url, route) => {
        if (url.pathname !== '/api/visits') return;
        return feeder.reads.length === before + 1
            ? route.fulfill({ status: 503, json: { detail: 'Service unavailable' } })
            : new Promise<void>((resolve) => { release = resolve; });
    };
    await guestRefresh(page);
    // Nothing that could not be confirmed stays while the full read is under way.
    await expect(rows(page)).toHaveCount(0);
    await expect(results(page)).toHaveAttribute('data-explorer-results', 'first-load');
    await expect.poll(() => release).not.toBeNull();
    (release as (() => void) | null)?.();
    await expect(rows(page)).toHaveCount(24);
});

for (const view of [{ name: 'Garden animals alone', query: 'garden=1&visitors=garden&guest=1' }, { name: 'birds and Garden animals together', query: 'garden=1&guest=1' }]) {
    test(`a visitor’s Garden animals go too when the page cannot be confirmed: ${view.name} (#1390)`, async ({ page }) => {
        const garden = Array.from({ length: 10 }, (_, index) => gardenVisit(`a${String(index).padStart(31, '0')}`, startedAt - (12 + index * 5) * MINUTE));
        const feeder = await openExplorer(page, view.query, { garden });
        await expect(page.locator('[data-garden-card]')).toHaveCount(10);
        feeder.garden = garden.slice(5);
        feeder.before = (_, route) => route.fulfill({ status: 503, json: { detail: 'Service unavailable' } });
        await guestRefresh(page);
        await expect(page.locator('[data-garden-card]')).toHaveCount(0);
    });
}

test('turning a page stops the refresh that was running, before the page is read (#1390)', async ({ page }) => {
    const feeder = await openExplorer(page, 'species=taxa:1001&guest=1');
    const stopped: string[] = [];
    page.on('requestfailed', (request) => { if (new URL(request.url()).pathname === '/api/visits') stopped.push(request.url()); });
    const held: { url: URL; release: () => void }[] = [];
    feeder.before = (url) => (url.pathname === '/api/visits' ? new Promise<void>((resolve) => { held.push({ url, release: resolve }); }) : undefined);
    await guestRefresh(page);
    await expect.poll(() => held.length).toBe(1);
    await page.getByRole('button', { name: 'Next page' }).click();
    await expect.poll(() => held.length).toBe(2);
    await expect.poll(() => stopped).toEqual([held[0].url.href]);
    held[1].release();
    await expect(page.locator('[data-explorer-visit="hf-24"]')).toBeVisible();
    expect(stopped).toEqual([held[0].url.href]);
});

for (const reader of [
    { who: 'a visitor’s refresh', query: 'guest=1', tell: guestRefresh },
    { who: 'an owner’s return after a dropped connection', query: 'garden=0', tell: ownerReturns }
]) {
    test(`${reader.who} reaches the captures of an open visit without blanking them (#1390)`, async ({ page }) => {
        const visits = finches(30);
        visits[0].capture_count = 3;
        const feeder = await openExplorer(page, `species=taxa:1001&${reader.query}`, { visits });
        await page.locator('[data-visit-captures="hf-0"] [data-visit-captures-toggle]').click();
        const captures = page.locator('[data-visit-capture]');
        await expect(captures).toHaveCount(3);
        const seen = await page.evaluateHandle(() => {
            const counts: number[] = [];
            new MutationObserver(() => {
                const count = document.querySelectorAll('[data-visit-capture]').length;
                if (count !== counts.at(-1)) counts.push(count);
            }).observe(document.body, { subtree: true, childList: true });
            return counts;
        });
        feeder.captureName = 'Purple Finch';
        await reader.tell(page);
        await expect(captures.first()).toContainText('Purple Finch');
        expect((await seen.jsonValue()).filter((count) => count !== 3)).toEqual([]);
    });
}
