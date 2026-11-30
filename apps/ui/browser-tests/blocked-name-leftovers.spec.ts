import { test, expect, type Page } from '@playwright/test';
import { openMoreOptions, openSettings, saveButton } from './settings-page-mock';

// A capture named before its species was blocked keeps the name, and nothing else asks about it
// (#1146). Settings counts those captures beside the blocked list and links to them in Explorer.

const environment = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const shots = environment.BLOCKED_LEFTOVERS_SHOTS;

const starling = { scientific_name: 'Onychognathus tristramii', common_name: "Tristram's Starling", taxa_id: 123 };
const ibis = { scientific_name: 'Bostrychia hagedash', common_name: 'Hadeda Ibis', taxa_id: 456 };
const LEFTOVERS = '/api/settings/blocked-species/leftovers';
const REVIEW_QUERY = 'species=taxa%3A123&show=captures';

type Report = { species: unknown[]; labels: unknown[] };
const found = (count: number): Report => ({ species: [{ ...starling, capture_count: count, explorer_species: 'taxa:123' }], labels: [] });

async function openBlockedSpecies(page: Page, answer: () => { status?: number; json: unknown }, saved: Record<string, unknown> = {}) {
    const harness = await openSettings(page, { blocked_species: [starling, ibis], blocked_labels: [], ...saved }, {
        route: '/settings/identification',
        respond: path => (path === LEFTOVERS ? answer() : undefined)
    });
    await openMoreOptions(page);
    await expect(page.locator('#settings-group-detection-blocked-labels')).toBeVisible();
    return harness;
}

const leftovers = (page: Page) => page.locator('[data-blocked-leftovers]');

test('a blocked species that saved captures still use says how many, and links to them in Explorer', async ({ page }) => {
    await openBlockedSpecies(page, () => ({ json: found(3) }));

    const lines = leftovers(page).locator('[data-blocked-leftover]');
    await expect(lines).toHaveCount(1);
    await expect(lines).toContainText("Tristram's Starling (Onychognathus tristramii): 3 captures still use this name.");
    await expect(leftovers(page)).not.toContainText('Hadeda Ibis');
    const review = lines.getByRole('link', { name: "Review in Explorer: Tristram's Starling (Onychognathus tristramii)" });
    await expect(review).toHaveText('Review in Explorer');
    expect(new URL(await review.evaluate((link: HTMLAnchorElement) => link.href)).search).toBe(`?${REVIEW_QUERY}`);
    expect(new URL(await review.evaluate((link: HTMLAnchorElement) => link.href)).pathname).toBe('/events');
    // The link is reachable and operable from the keyboard, at a touch-sized height.
    await review.focus();
    await expect(review).toBeFocused();
    expect((await review.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    if (shots) await page.locator('#settings-group-detection-blocked-labels').screenshot({ path: `${shots}/card-${page.viewportSize()?.width}.png` });
});

test('one capture is counted in the singular', async ({ page }) => {
    await openBlockedSpecies(page, () => ({ json: found(1) }));
    await expect(leftovers(page)).toContainText('1 capture still uses this name.');
});

test('nothing is said when no saved capture uses a blocked name', async ({ page }) => {
    await openBlockedSpecies(page, () => ({ json: { species: [], labels: [] } }));
    await expect(page.getByText("Tristram's Starling (Onychognathus tristramii)")).toBeVisible();
    await expect(leftovers(page)).toHaveCount(0);
    await expect(page.locator('[data-blocked-leftovers-failed]')).toHaveCount(0);
});

test('a failed check says so instead of implying nothing was found', async ({ page }) => {
    await openBlockedSpecies(page, () => ({ status: 500, json: { detail: 'History unavailable' } }));
    await expect(page.locator('[data-blocked-leftovers-failed]')).toContainText('Could not check whether saved captures still use a blocked name.');
    await expect(leftovers(page)).toHaveCount(0);
});

test('removing a blocked species takes its line away, and the saved list is checked again after Save', async ({ page }) => {
    let reads = 0;
    await openBlockedSpecies(page, () => {
        reads++;
        return { json: reads === 1 ? found(3) : { species: [], labels: [] } };
    });
    await expect(leftovers(page)).toContainText('3 captures still use this name.');

    await page.getByRole('button', { name: "Remove Tristram's Starling (Onychognathus tristramii) from blocked list" }).click();
    await expect(leftovers(page)).toHaveCount(0);
    expect(reads).toBe(1);

    await saveButton(page).click();
    await expect.poll(() => reads).toBe(2);
    await expect(leftovers(page)).toHaveCount(0);
});

test('the link opens Explorer on that species as captures, showing the captures the line counted', async ({ page }) => {
    const at = (hours: number) => new Date(Date.now() - hours * 60 * 60 * 1000).toISOString();
    const capture = (id: string, hours: number) => ({
        frigate_event: id, display_name: "Tristram's Starling", scientific_name: starling.scientific_name,
        common_name: starling.common_name, taxa_id: 123, camera_name: 'birdcam', detection_time: at(hours), score: 0.79, has_clip: false
    });
    const asked: URLSearchParams[] = [];
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), route => {
        const url = new URL(route.request().url());
        if (url.pathname === '/api/events') {
            asked.push(url.searchParams);
            const captures = url.searchParams.get('species') === 'taxa:123' ? [capture('old-1', 30), capture('old-2', 50), capture('old-3', 70)] : [capture('other', 1)];
            return route.fulfill({ json: captures });
        }
        if (url.pathname === '/api/events/count') return route.fulfill({ json: { count: url.searchParams.get('species') === 'taxa:123' ? 3 : 40 } });
        if (url.pathname === '/api/events/filters') {
            return route.fulfill({ json: {
                species: [{ value: 'taxa:123', display_name: starling.scientific_name, common_name: starling.common_name, scientific_name: starling.scientific_name, taxa_id: 123, count: 3 }],
                cameras: ['birdcam'], camera_counts: { birdcam: 3 }, totals: { total: 3, favorites: 0, audio_matched: 0, hidden: 0 }
            } });
        }
        if (url.pathname === '/api/visits') return route.fulfill({ json: { total: 0, gap_seconds: 60, visits: [] } });
        if (url.pathname.endsWith('.jpg')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="120"><rect width="160" height="120" fill="#4d7c0f"/></svg>' });
        if (url.pathname.endsWith('/labels') || url.pathname.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: {} });
    });

    await page.goto(`/browser-tests/owner-history.html?surface=explorer&${REVIEW_QUERY}`);

    const cards = page.locator('[data-detection-card]');
    await expect(cards).toHaveCount(3);
    await expect(cards.first()).toContainText("Tristram's Starling");
    expect(asked.length).toBeGreaterThan(0);
    for (const params of asked) expect(params.get('species')).toBe('taxa:123');
    await expect(page.locator('[data-explorer-show="captures"]')).toHaveAttribute('aria-pressed', 'true');
    expect(new URL(page.url()).searchParams.get('species')).toBe('taxa:123');
});
