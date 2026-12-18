import { expect, test, type BrowserContext, type Page } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';
import { gardenVisitResponse } from './garden-visits-fixture';
import type { GardenCapture } from '../src/lib/api/garden';

// Explorer and Audio history open on the range this browser last chose (#1313). A link's own
// filters always win over it, and never replace it.

const READY = { timeout: 15_000 };
const RECORD_ID = '1793624285.74056-linked';
const GUEST = {
    auth_required: true, is_authenticated: false, public_access_enabled: true, needs_initial_setup: false,
    birdnet_enabled: true, public_access_show_audio: true, public_access_rate_limit_per_minute: 100, garden_animals_enabled: false
};

/** Without Garden the address of a view at the defaults is empty, as a menu link's is. */
const withoutGarden = (json: unknown, url: URL): unknown =>
    url.pathname === '/api/settings' ? { ...(json as object), beta_garden_animals: false } : json;

const when = (page: Page) => page.locator('[data-explorer-date-facet]');
const explorerRange = (page: Page, name: string) => when(page).getByRole('button', { name, exact: true, pressed: true });
const shows = (page: Page, view: 'visits' | 'captures') => expect(page.locator(`[data-explorer-show="${view}"]`)).toHaveAttribute('aria-pressed', 'true', READY);
const audioWindow = (page: Page, name: string) => page.locator('[data-audio-window-bar]').getByRole('button', { name, exact: true, pressed: true });
const menu = (page: Page, name: string) => page.getByRole('navigation').getByRole('link', { name, exact: true }).or(page.getByRole('navigation').getByRole('button', { name, exact: true })).first();

async function chooseExplorerView(page: Page): Promise<void> {
    await when(page).getByRole('button', { name: 'Last 7 days', exact: true }).click(READY);
    await page.locator('[data-explorer-show="captures"]').click();
    await expect(explorerRange(page, 'Last 7 days')).toBeVisible();
    await shows(page, 'captures');
}

async function chooseAudioWindow(page: Page): Promise<void> {
    await page.locator('[data-audio-window-bar]').getByRole('button', { name: 'Last 7 days', exact: true }).click(READY);
    await expect(audioWindow(page, 'Last 7 days')).toBeVisible();
}

async function newTab(context: BrowserContext, path: string): Promise<Page> {
    const page = await context.newPage();
    await replayFeeder(page, 'light');
    await page.goto(path);
    return page;
}

/** Puts a choice in this browser before the app starts, without choosing it through the page. */
async function saved(page: Page, entries: Record<string, string>): Promise<void> {
    await page.addInitScript((items) => {
        for (const [key, value] of Object.entries(items)) if (localStorage.getItem(key) === null) localStorage.setItem(key, value);
    }, entries);
}

/** The bounds each read asked for, newest last. */
function readsOf(page: Page, path: string): URL[] {
    const reads: URL[] = [];
    page.on('request', (request) => {
        const url = new URL(request.url());
        if (url.pathname === path) reads.push(url);
    });
    return reads;
}

test.describe('Explorer', () => {
    test('keeps the chosen range and Captures after leaving and returning', async ({ page }) => {
        await replayFeeder(page, 'light');
        await page.goto('/events');
        await expect(explorerRange(page, 'All time')).toBeVisible(READY);
        await shows(page, 'visits');
        await chooseExplorerView(page);
        await menu(page, 'Dashboard').click();
        await expect(page).toHaveURL(/\/$/);
        await menu(page, 'Explorer').click();
        await expect(explorerRange(page, 'Last 7 days')).toBeVisible(READY);
        await shows(page, 'captures');
    });

    test('keeps them in a new tab and after a reload', async ({ page, context }) => {
        await replayFeeder(page, 'light');
        await page.goto('/events');
        await chooseExplorerView(page);
        await page.reload();
        await expect(explorerRange(page, 'Last 7 days')).toBeVisible(READY);
        await shows(page, 'captures');
        const second = await newTab(context, '/events');
        await expect(explorerRange(second, 'Last 7 days')).toBeVisible(READY);
        await shows(second, 'captures');
    });

    test('a link to one species shows all time and visits, and leaves the choice alone', async ({ page }) => {
        const reads = readsOf(page, '/api/visits');
        await replayFeeder(page, 'light');
        await page.goto('/events');
        await chooseExplorerView(page);
        reads.length = 0;
        await page.goto('/events?species=Prunella%20modularis');
        await expect(explorerRange(page, 'All time')).toBeVisible(READY);
        await shows(page, 'visits');
        await expect.poll(() => reads.at(-1)?.searchParams.get('species')).toBe('taxa:13988');
        expect(reads.every((url) => !url.searchParams.has('start_date'))).toBe(true);
        expect(new URL(page.url()).search).not.toContain('date=');
        await page.goto('/events');
        await expect(explorerRange(page, 'Last 7 days')).toBeVisible(READY);
        await shows(page, 'captures');
    });

    test('a link to one capture opens it whatever range is saved', async ({ page }) => {
        await replayFeeder(page, 'light', {}, withoutGarden);
        await saved(page, {
            'yawamf.explorer.date': 'custom',
            'yawamf.explorer.custom_range': JSON.stringify({ start: '2020-01-01', end: '2020-01-02' })
        });
        const lists = readsOf(page, '/api/visits');
        await page.route((url) => url.pathname === '/api/events' && url.searchParams.get('event_id') === RECORD_ID, (route) => route.fulfill({
            json: [{
                id: 1, frigate_event: RECORD_ID, display_name: 'Dunnock', scientific_name: 'Prunella modularis', common_name: 'Dunnock',
                camera_name: 'birdcam', detection_time: '2026-10-03T08:00:00Z', score: 0.91, has_clip: false, detection_index: 0, category_name: 'Dunnock'
            }]
        }));
        await page.goto(`/events?event=${RECORD_ID}`);
        await expect(page.getByRole('dialog')).toContainText('Dunnock', READY);
        expect(lists.length).toBeGreaterThan(0);
        expect(lists.every((url) => !url.searchParams.has('start_date'))).toBe(true);
        // Once opened, the link leaves the address; a reload still shows the view it opened on.
        await expect.poll(() => new URL(page.url()).searchParams.has('event')).toBe(false);
        // The record hears Escape once it holds the focus, a moment after it is drawn.
        await expect(page.getByRole('dialog').locator(':focus')).toHaveCount(1);
        await page.keyboard.press('Escape');
        await expect(page.getByRole('dialog')).toHaveCount(0);
        await page.reload();
        await expect(explorerRange(page, 'All time')).toBeVisible(READY);
    });

    test('a linked view cleared to the defaults stays so on reload, and Back and Forward restore each view', async ({ page }) => {
        await replayFeeder(page, 'light', {}, withoutGarden);
        await saved(page, { 'yawamf.explorer.date': 'week' });
        await page.goto('/events?camera=nosuchcamera');
        await expect(explorerRange(page, 'All time')).toBeVisible(READY);
        await page.locator('[data-explorer-token]').filter({ hasText: 'nosuchcamera' }).click();
        await expect.poll(() => new URL(page.url()).search).toBe('');
        await page.reload();
        await expect(explorerRange(page, 'All time')).toBeVisible(READY);
        await menu(page, 'Dashboard').click();
        await menu(page, 'Explorer').click();
        await expect(explorerRange(page, 'Last 7 days')).toBeVisible(READY);
        await expect(page).toHaveURL(/\?date=week$/);
        await page.goBack();
        await page.goBack();
        await expect(explorerRange(page, 'All time')).toBeVisible(READY);
        await page.goForward();
        await page.goForward();
        await expect(explorerRange(page, 'Last 7 days')).toBeVisible(READY);
    });

    test('Clear all is remembered as all time, and keeps Captures', async ({ page }) => {
        await replayFeeder(page, 'light');
        await page.goto('/events');
        await chooseExplorerView(page);
        await page.locator('[data-explorer-clear-all]').click();
        await page.goto('/');
        await page.goto('/events');
        await expect(explorerRange(page, 'All time')).toBeVisible(READY);
        await shows(page, 'captures');
    });

    test('other filters are not remembered', async ({ page }) => {
        await replayFeeder(page, 'light');
        await page.goto('/events');
        await when(page).getByRole('button', { name: 'Last 7 days', exact: true }).click(READY);
        await page.locator('[data-explorer-species-list] button').first().click();
        await expect.poll(() => new URL(page.url()).searchParams.has('species')).toBe(true);
        await page.goto('/');
        await page.goto('/events');
        await expect(explorerRange(page, 'Last 7 days')).toBeVisible(READY);
        await expect.poll(() => new URL(page.url()).searchParams.get('date')).toBe('week');
        expect(new URL(page.url()).searchParams.has('species')).toBe(false);
    });

    test('a custom range keeps its days', async ({ page }) => {
        await replayFeeder(page, 'light');
        await page.goto('/events');
        await when(page).getByRole('button', { name: 'Custom', exact: true }).click(READY);
        await page.getByLabel('From', { exact: true }).fill('2026-10-01');
        await page.getByLabel('To', { exact: true }).fill('2026-10-12');
        await page.goto('/');
        await page.goto('/events');
        await expect(explorerRange(page, 'Custom')).toBeVisible(READY);
        await expect(page.getByLabel('From', { exact: true })).toHaveValue('2026-10-01');
        await expect(page.getByLabel('To', { exact: true })).toHaveValue('2026-10-12');
    });

    for (const view of ['visits', 'captures'] as const) {
        test(`a guest whose saved dates are not shared sees all time, not an empty page (${view})`, async ({ page }) => {
            const path = view === 'visits' ? '/api/visits' : '/api/events/count';
            const reads = readsOf(page, path);
            await replayFeeder(page, 'light', { '/api/auth/status': GUEST }, (json, url) => {
                if (url.searchParams.get('start_date') !== '2020-01-01') return json;
                if (url.pathname === '/api/visits') return { total: 0, capture_total: 0, gap_seconds: 60, visits: [] };
                if (url.pathname === '/api/events') return [];
                if (url.pathname === '/api/events/count') return { count: 0 };
                return json;
            });
            await saved(page, {
                'yawamf.explorer.date': 'custom', 'yawamf.explorer.show': view,
                'yawamf.explorer.custom_range': JSON.stringify({ start: '2020-01-01', end: '2020-01-31' })
            });
            await page.goto('/events');
            await expect(explorerRange(page, 'All time')).toBeVisible(READY);
            await shows(page, view);
            await expect(page.locator('[data-explorer-results]')).toHaveAttribute('data-explorer-results', 'results', READY);
            await expect(page.locator('[data-explorer-empty]')).toHaveCount(0);
            expect(reads[0].searchParams.get('start_date')).toBe('2020-01-01');
            expect(reads.at(-1)?.searchParams.has('start_date')).toBe(false);
            // The owner's choice in this browser is still there to come back to.
            expect(await page.evaluate(() => localStorage.getItem('yawamf.explorer.date'))).toBe('custom');
            // A link naming those dates is what was asked for, so it opens on them, empty or not.
            await page.goto(`/events?date=custom&start=2020-01-01&end=2020-01-31${view === 'captures' ? '&show=captures' : ''}`);
            await expect(page.locator('[data-explorer-empty]')).toBeVisible(READY);
            await expect(explorerRange(page, 'Custom')).toBeVisible();
        });
    }

    for (const garden of ['a fox', 'a failed read'] as const) {
        test(`a guest's saved dates without a bird are kept when Garden answers with ${garden}`, async ({ page }) => {
            await replayFeeder(page, 'light', { '/api/auth/status': { ...GUEST, garden_animals_enabled: true } }, (json, url) =>
                url.pathname === '/api/visits' && url.searchParams.get('start_date') === '2020-01-01'
                    ? { total: 0, capture_total: 0, gap_seconds: 60, visits: [] } : json);
            const fox = {
                id: 'f0'.padEnd(32, '0'), camera: 'patio', frigate_label: 'cat', observed_at: '2020-01-05T21:00:00Z', status: 'confirmed', reviewed_at: null,
                snapshot_url: null, crop_url: null, source_kind: 'frigate_event', motion_source: null, automatic_check: null, automatic_check_overridden: false,
                review_token: null, owner_identification: null, identification: null
            } as unknown as GardenCapture;
            let gardenReads = 0;
            await page.route((url) => url.pathname === '/api/garden/visits', (route) => (gardenReads += 1, garden === 'a fox')
                ? route.fulfill({ json: gardenVisitResponse([fox], new URL(route.request().url())) })
                : route.fulfill({ status: 503, json: { detail: 'The database is busy.' } }));
            await saved(page, {
                'yawamf.explorer.date': 'custom',
                'yawamf.explorer.custom_range': JSON.stringify({ start: '2020-01-01', end: '2020-01-31' })
            });
            const reads = readsOf(page, '/api/visits');
            await page.goto('/events');
            await expect(page.locator('[data-explorer-results]')).toHaveAttribute('data-explorer-results', /results|empty/, READY);
            await expect(explorerRange(page, 'Custom')).toBeVisible();
            expect(reads.every((url) => url.searchParams.get('start_date') === '2020-01-01')).toBe(true);
            if (garden === 'a fox') expect(gardenReads).toBe(reads.length);
        });
    }

    for (const shown of ['Garden animals alone', 'both as Captures'] as const) {
        test(`a guest's saved dates are kept when ${shown} cannot say whether they hold anything`, async ({ page }) => {
            await replayFeeder(page, 'light', { '/api/auth/status': { ...GUEST, garden_animals_enabled: true } }, (json, url) => {
                if (url.pathname === '/api/events') return [];
                return url.pathname === '/api/events/count' ? { count: 0, visit_count: 0 } : json;
            });
            const starts: (string | null)[] = [];
            page.on('request', (request) => {
                const url = new URL(request.url());
                if (url.pathname === '/api/garden/visits') starts.push(url.searchParams.get('start'));
                if (url.pathname === '/api/events' && url.searchParams.has('offset')) starts.push(url.searchParams.get('start_date'));
            });
            await page.route((url) => url.pathname === '/api/garden/visits', (route) =>
                route.fulfill({ json: gardenVisitResponse([], new URL(route.request().url())) }));
            await saved(page, {
                'yawamf:explorer-subjects': shown === 'Garden animals alone' ? 'garden' : 'all',
                'yawamf.explorer.show': shown === 'both as Captures' ? 'captures' : 'visits',
                'yawamf.explorer.date': 'custom', 'yawamf.explorer.custom_range': JSON.stringify({ start: '2026-10-01', end: '2026-10-12' })
            });
            await page.goto('/events');
            await expect(page.locator('[data-explorer-results]')).toHaveAttribute('data-explorer-results', /^empty/, READY);
            await expect(explorerRange(page, 'Custom')).toBeVisible();
            expect(starts.length).toBeGreaterThan(0);
            expect(starts).not.toContain(null);
        });
    }

    test("a filter chosen before a guest's saved dates are read is judged on those dates, not on all time", async ({ page }) => {
        await replayFeeder(page, 'light', { '/api/auth/status': GUEST });
        const filtered: URL[] = [];
        let release = (): void => {};
        const firstRead = new Promise<void>((resolve) => { release = resolve; });
        await page.route((url) => url.pathname === '/api/visits', async (route) => {
            const url = new URL(route.request().url());
            if (url.searchParams.get('favorites') !== 'true') { await firstRead; return route.fallback(); }
            filtered.push(url);
            return route.fulfill({ json: { total: 0, capture_total: 0, gap_seconds: 60, visits: [] } });
        });
        await saved(page, {
            'yawamf.explorer.date': 'custom', 'yawamf.explorer.custom_range': JSON.stringify({ start: '2026-10-01', end: '2026-10-12' })
        });
        await page.goto('/events');
        const only = page.locator('[data-explorer-only-facet]');
        await only.locator('summary').click(READY);
        await only.getByRole('button', { name: /^Favourites/ }).click();
        await expect.poll(() => filtered.length, READY).toBeGreaterThan(0);
        release();
        await expect(page.locator('[data-explorer-empty]')).toBeVisible(READY);
        await expect(explorerRange(page, 'Custom')).toBeVisible();
        expect(filtered.length).toBeGreaterThan(0);
        expect(filtered.every((url) => url.searchParams.get('start_date') === '2026-10-01')).toBe(true);
    });
});

test.describe('Audio history', () => {
    test('keeps the chosen window after leaving and returning', async ({ page }) => {
        await replayFeeder(page, 'light');
        await page.goto('/audio');
        await expect(audioWindow(page, 'Last 30 days')).toBeVisible(READY);
        await chooseAudioWindow(page);
        await menu(page, 'Dashboard').click();
        await expect(page).toHaveURL(/\/$/);
        await menu(page, 'Audio history').click();
        await expect(audioWindow(page, 'Last 7 days')).toBeVisible(READY);
    });

    test('keeps it after a reload and in a new tab', async ({ page, context }) => {
        await replayFeeder(page, 'light');
        await page.goto('/audio');
        await chooseAudioWindow(page);
        await page.reload();
        await expect(audioWindow(page, 'Last 7 days')).toBeVisible(READY);
        const second = await newTab(context, '/audio');
        await expect(audioWindow(second, 'Last 7 days')).toBeVisible(READY);
    });

    test('a link opens on its own window and leaves the choice alone', async ({ page }) => {
        await replayFeeder(page, 'light');
        const reads = readsOf(page, '/api/audio/summary');
        await page.goto('/audio');
        await chooseAudioWindow(page);
        reads.length = 0;
        await page.goto('/audio?window=24h');
        await expect(audioWindow(page, 'Last 24 hours')).toBeVisible(READY);
        await expect.poll(() => reads.at(-1)?.searchParams.get('days')).toBe('1');
        await page.goBack();
        await expect(audioWindow(page, 'Last 7 days')).toBeVisible(READY);
        await page.goForward();
        await expect(audioWindow(page, 'Last 24 hours')).toBeVisible(READY);
        await page.goto('/audio');
        await expect(audioWindow(page, 'Last 7 days')).toBeVisible(READY);
    });

    test('the phone menu remembers the choice, and a custom range keeps its days', async ({ page }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await replayFeeder(page, 'light');
        await page.goto('/audio');
        await page.locator('[data-audio-window-select]').selectOption('custom', READY);
        await page.locator('[data-audio-custom-start]').fill('2026-10-01');
        await page.locator('[data-audio-custom-end]').fill('2026-10-12');
        await page.reload();
        await expect(page.locator('[data-audio-window-select]')).toHaveValue('custom', READY);
        await expect(page.locator('[data-audio-custom-start]')).toHaveValue('2026-10-01');
        await expect(page.locator('[data-audio-custom-end]')).toHaveValue('2026-10-12');
    });

    test('a guest whose saved dates are not shared sees the last 30 days, not an empty page', async ({ page }) => {
        await replayFeeder(page, 'light', { '/api/auth/status': GUEST }, (json, url) => {
            if (url.searchParams.get('start_date') !== '2020-01-01') return json;
            if (url.pathname === '/api/audio/history') return { items: [], total: 0, limit: 25, offset: 0 };
            if (url.pathname === '/api/audio/summary') return { ...(json as object), total: 0, species_count: 0, source_count: 0, top_species: [], daily_counts: [], hourly_counts: [], sources: [] };
            return json;
        });
        await saved(page, {
            'yawamf.audio_history.window': 'custom',
            'yawamf.audio_history.custom_range': JSON.stringify({ start: '2020-01-01', end: '2020-01-31' })
        });
        await page.goto('/audio');
        await expect(page.locator('[data-audio-history-page]')).toHaveAttribute('data-audio-reading', 'ready', READY);
        await expect(audioWindow(page, 'Last 30 days')).toBeVisible();
        expect(await page.evaluate(() => localStorage.getItem('yawamf.audio_history.window'))).toBe('custom');
        await page.goto('/audio?window=custom&start=2020-01-01&end=2020-01-31');
        await expect(page.locator('[data-audio-history-empty]')).toBeVisible(READY);
        await expect(audioWindow(page, 'Custom')).toBeVisible();
    });

    test("a search typed before a guest's saved dates are read is judged on those dates, not on 30 days", async ({ page }) => {
        let release = (): void => {};
        const firstRead = new Promise<void>((resolve) => { release = resolve; });
        await replayFeeder(page, 'light', { '/api/auth/status': GUEST });
        const empty = { items: [], total: 0, limit: 25, offset: 0 };
        const searched: URL[] = [];
        await page.route((url) => url.pathname === '/api/audio/history', async (route) => {
            const url = new URL(route.request().url());
            if (!url.searchParams.has('search')) { await firstRead; return route.fallback(); }
            searched.push(url);
            return route.fulfill({ json: empty });
        });
        await saved(page, {
            'yawamf.audio_history.window': 'custom',
            'yawamf.audio_history.custom_range': JSON.stringify({ start: '2026-10-01', end: '2026-10-12' })
        });
        await page.goto('/audio');
        await page.getByRole('searchbox').first().fill('no such bird', READY);
        await expect.poll(() => searched.length, READY).toBeGreaterThan(0);
        release();
        await expect(page.locator('[data-audio-history-page]')).toHaveAttribute('data-audio-reading', 'ready', READY);
        await expect(audioWindow(page, 'Custom')).toBeVisible();
        expect(searched.every((url) => url.searchParams.get('start_date') === '2026-10-01')).toBe(true);
    });
});

for (const storage of ['invalid', 'blocked'] as const) {
    test(`both pages open on their defaults, without an error, when the saved choice is ${storage}`, async ({ page }) => {
        const errors: string[] = [];
        page.on('pageerror', (error) => errors.push(error.message));
        await replayFeeder(page, 'light');
        await page.addInitScript((mode) => {
            const ours = (key: string) => /^yawamf\.(explorer|audio_history)\./.test(key);
            if (mode === 'invalid') {
                for (const key of ['explorer.date', 'explorer.show', 'audio_history.window']) localStorage.setItem(`yawamf.${key}`, 'obsolete');
                return;
            }
            const { getItem, setItem } = Storage.prototype;
            Storage.prototype.getItem = function (name) {
                if (ours(name)) throw new DOMException('Storage blocked', 'SecurityError');
                return getItem.call(this, name);
            };
            Storage.prototype.setItem = function (name, value) {
                if (ours(name)) throw new DOMException('Storage blocked', 'SecurityError');
                setItem.call(this, name, value);
            };
        }, storage);
        await page.goto('/events');
        await expect(explorerRange(page, 'All time')).toBeVisible(READY);
        await shows(page, 'visits');
        await chooseExplorerView(page);
        await page.goto('/audio');
        await expect(audioWindow(page, 'Last 30 days')).toBeVisible(READY);
        await chooseAudioWindow(page);
        expect(errors).toEqual([]);
    });
}
