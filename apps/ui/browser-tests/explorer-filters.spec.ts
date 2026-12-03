import { test, expect, type Page } from '@playwright/test';

const species = [
    { value: 'Prunella modularis', display_name: 'Dunnock', common_name: 'Dunnock', scientific_name: 'Prunella modularis', count: 12 },
    { value: 'Erithacus rubecula', display_name: 'European Robin', common_name: 'European Robin', scientific_name: 'Erithacus rubecula', count: 8 },
    ...Array.from({ length: 24 }, (_, index) => ({ value: `species-${index}`, display_name: `Species ${index + 1}`, count: 1 }))
];

async function openFilters(page: Page, fixture = '', { settingsFail = false }: { settingsFail?: boolean } = {}) {
    const requests: URL[] = [];
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), route => {
        const url = new URL(route.request().url());
        requests.push(url);
        if (url.pathname === '/api/events/filters') {
            return route.fulfill({ json: { species, cameras: ['birdcam', 'garden'], camera_counts: { birdcam: 12, garden: 8 }, totals: { total: 44, favorites: 3, audio_matched: 2, hidden: 1 } } });
        }
        if (url.pathname === '/api/visits') return route.fulfill({ json: { total: 0, gap_seconds: 60, visits: [] } });
        if (url.pathname === '/api/events/count') return route.fulfill({ json: { count: 1 } });
        if (url.pathname === '/api/events' || url.pathname.endsWith('/labels')) return route.fulfill({ json: [] });
        if (url.pathname === '/api/settings' && settingsFail) return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } });
        return route.fulfill({ json: {} });
    });
    await page.goto(`/browser-tests/owner-history.html?surface=explorer${fixture}`);
    const toggle = page.locator('[data-explorer-filter-toggle]');
    await expect(page.locator('[data-events-filter-bar]')).toBeVisible();
    if ((page.viewportSize()?.width ?? 1280) < 1024) {
        await expect(toggle).toBeVisible();
        await toggle.click();
    }
    await expect(page.getByRole('button', { name: /^Dunnock.* 12 (visits?|captures?)$/ })).toBeVisible();
    return requests;
}

for (const viewport of [{ width: 1280, height: 600 }, { width: 390, height: 844 }]) {
    test(`species remain usable after selecting a filter at ${viewport.width}x${viewport.height}`, async ({ page }) => {
        await page.setViewportSize(viewport);
        const requests = await openFilters(page);
        const list = page.locator('[data-explorer-species-list]');
        await expect.poll(() => list.evaluate(node => node.clientHeight)).toBeGreaterThanOrEqual(176);
        await page.getByRole('button', { name: /^Dunnock.* 12 (visits?|captures?)$/ }).click();
        await expect(page.getByRole('button', { name: /^Dunnock.* 12 (visits?|captures?)$/ })).toHaveAttribute('aria-pressed', 'true');
        // Chosen reads without colour: a check, which the rows not chosen do not carry.
        await expect(page.getByRole('button', { name: /^Dunnock.* 12 (visits?|captures?)$/ }).locator('[data-explorer-chosen-mark]')).toBeVisible();
        await expect(page.getByRole('button', { name: /^European Robin.* 8 (visits?|captures?)$/ }).locator('[data-explorer-chosen-mark]')).toHaveCount(0);
        // A state, never a coloured bar on one edge.
        expect(await page.getByRole('button', { name: /^Dunnock.* 12 (visits?|captures?)$/ }).evaluate(node => getComputedStyle(node).borderLeftWidth)).toBe('0px');
        await expect.poll(() => list.evaluate(node => node.clientHeight)).toBeGreaterThanOrEqual(176);
        await page.getByRole('button', { name: /^European Robin.* 8 (visits?|captures?)$/ }).click();
        await expect(page.getByRole('button', { name: /^European Robin.* 8 (visits?|captures?)$/ })).toHaveAttribute('aria-pressed', 'true');
        await expect.poll(() => requests.some(url => url.pathname === '/api/visits' && url.searchParams.get('species') === 'Erithacus rubecula')).toBe(true);
        await page.getByRole('button', { name: /^Show all 26 species$/ }).click();
        await list.getByRole('button', { name: /^Species 24 1 (visits?|captures?)$/ }).click();
        await expect(list.getByRole('button', { name: /^Species 24 1 (visits?|captures?)$/ })).toHaveAttribute('aria-pressed', 'true');
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    });
}

test('the window is always open, rarer filters fold away and name what is chosen inside them', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 600 });
    await openFilters(page);
    const when = page.locator('[data-explorer-date-facet]');
    const only = page.locator('[data-explorer-only-facet]');
    const cameras = page.locator('[data-explorer-camera-facet]');
    for (const section of [only, cameras]) await expect(section).not.toHaveAttribute('open');
    // The most changed filter sits first and needs no opening.
    await expect(when.getByRole('button', { name: 'Custom', exact: true })).toBeVisible();
    await when.getByRole('button', { name: 'Custom', exact: true }).click();
    // The range is labelled where it is seen, and its token names the dates rather than "Custom".
    await expect(when.getByText('From', { exact: true })).toBeVisible();
    await expect(when.getByText('To', { exact: true })).toBeVisible();
    await page.getByLabel('From', { exact: true }).fill('2026-10-01');
    await page.getByLabel('To', { exact: true }).fill('2026-10-04');
    await expect(page.locator('[data-explorer-token]').filter({ hasText: /1 Oct( 2026)? to 4 Oct( 2026)?/ })).toBeVisible();
    await only.locator('summary').click();
    await page.getByRole('button', { name: /^Favourites 3 (visits?|captures?)$/ }).click();
    await page.getByRole('button', { name: 'Multiple bird species', exact: true }).click();
    await only.locator('summary').click();
    await expect(only.locator('summary')).toContainText('2 on');
    await cameras.locator('summary').click();
    await page.getByRole('button', { name: /^garden 8 (visits?|captures?)$/ }).click();
    await cameras.locator('summary').click();
    await expect(cameras.locator('summary')).toContainText('garden');
    await page.getByRole('button', { name: /^European Robin.* 8 (visits?|captures?)$/ }).click();
    await expect(page.getByRole('button', { name: /^European Robin.* 8 (visits?|captures?)$/ })).toHaveAttribute('aria-pressed', 'true');
    await page.getByRole('button', { name: 'Clear all', exact: true }).click();
    await expect(page.locator('[data-explorer-token]')).toHaveCount(0);
});

test('the species list grows in place inside one scrolling rail', async ({ page, browserName, isMobile }) => {
    test.skip(browserName === 'webkit' && isMobile, 'Mobile WebKit has no mouse wheel; touch access is covered by the filter selection tests.');
    await page.setViewportSize({ width: 1280, height: 600 });
    await openFilters(page);
    const facets = page.locator('[data-explorer-facets]');
    const list = page.locator('[data-explorer-species-list]');
    const more = page.locator('[data-explorer-species-more]');
    // The most recorded species first; the rest wait behind one named control.
    await expect(list.getByRole('button')).toHaveCount(8);
    await expect(more).toHaveText('Show all 26 species');
    await expect(more).toHaveAttribute('aria-expanded', 'false');
    await more.click();
    await expect(list.getByRole('button')).toHaveCount(26);
    await expect(more).toHaveAttribute('aria-expanded', 'true');
    // No scroller inside the scroller: the wheel always moves the rail.
    expect(await list.evaluate(node => node.scrollHeight - node.clientHeight)).toBeLessThanOrEqual(1);
    await list.hover();
    const before = await facets.evaluate(node => node.scrollTop);
    await page.mouse.wheel(0, 600);
    await expect.poll(() => facets.evaluate(node => node.scrollTop)).toBeGreaterThan(before);
    await page.locator('[data-explorer-camera-facet] summary').scrollIntoViewIfNeeded();
    await expect(page.locator('[data-explorer-camera-facet] summary')).toBeInViewport();
});

test('how results are shown is chosen in the filters, explained in words, and kept by Clear all', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    const requests = await openFilters(page);
    const show = page.getByRole('group', { name: 'Show' });
    const visits = show.locator('[data-explorer-show="visits"]');
    const captures = show.locator('[data-explorer-show="captures"]');
    const hint = page.locator('#explorer-show-hint');
    await expect(visits).toHaveAttribute('aria-pressed', 'true');
    await expect(visits).toHaveText('Visits');
    await expect(captures).toHaveText('Captures');
    // The chosen option is explained once, beneath the switch, rather than every option twice.
    await expect(hint).toHaveText("One bird's stay: its captures no more than 60 seconds apart.");
    await expect(visits).toHaveAccessibleDescription("One bird's stay: its captures no more than 60 seconds apart.");
    // The toolbar no longer carries a second switch for the same choice.
    await expect(page.getByRole('group', { name: 'Group captures' })).toHaveCount(0);

    const before = requests.length;
    await captures.click();
    await expect(captures).toHaveAttribute('aria-pressed', 'true');
    await expect(hint).toHaveText('Every capture on its own.');
    await expect.poll(() => requests.slice(before).some(url => url.pathname === '/api/events')).toBe(true);

    await page.getByRole('button', { name: /^Dunnock.* 12 (visits?|captures?)$/ }).click();
    await page.getByRole('button', { name: 'Clear all', exact: true }).click();
    await expect(captures).toHaveAttribute('aria-pressed', 'true');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('under When, the owner is told where a period reaches past the history duration they keep (#1133)', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await openFilters(page, '&retention=7');
    const when = page.getByRole('group', { name: 'When' });
    const hint = when.locator('[data-explorer-history-hint]');
    const words = 'History duration is 1 week, so older days may be incomplete.';
    // All time is the Explorer's first period, and it reaches past one week.
    await expect(when.getByRole('button', { name: 'All time', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(hint).toHaveText(words);
    await expect(when.getByRole('button', { name: 'All time', exact: true })).toHaveAccessibleDescription(words);
    await when.getByRole('button', { name: 'Last 30 days', exact: true }).click();
    await expect(hint).toHaveText(words);
    // A week is kept whole, so the last 7 days and anything shorter say nothing.
    for (const period of ['Last 7 days', 'Today', 'Last 24 hours']) {
        await when.getByRole('button', { name: period, exact: true }).click();
        await expect(hint, period).toHaveCount(0);
    }
    // Custom with no start or an earlier start shows the hint and ties it to the From field.
    await when.getByRole('button', { name: 'Custom', exact: true }).click();
    const fromInput = when.getByLabel('From');
    await expect(hint).toHaveText(words);
    await expect(fromInput).toHaveAccessibleDescription(words);
    await fromInput.fill(new Date().toLocaleDateString('en-CA', { timeZone: 'Europe/London' }));
    await expect(hint).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('an owner who keeps everything, and a guest, see no history duration under When (#1133)', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await openFilters(page, '&retention=0');
    const when = page.getByRole('group', { name: 'When' });
    await expect(when.getByRole('button', { name: 'All time', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(when.locator('[data-explorer-history-hint]')).toHaveCount(0);

    // A guest's history is bounded by what the owner shares, which the owner's duration does not describe.
    await page.goto('/browser-tests/owner-history.html?surface=explorer&guest=1&retention=7');
    await expect(page.locator('[data-events-filter-bar]')).toBeVisible();
    await expect(page.getByRole('group', { name: 'When' }).getByRole('button', { name: 'All time', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('[data-explorer-history-hint]')).toHaveCount(0);
});

test('an owner whose settings could not be read still gets their bird visits, without the history duration (#1133)', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    // settings=late: the page reads /api/settings itself, and here that read fails.
    const requests = await openFilters(page, '&settings=late', { settingsFail: true });
    expect(requests.some(url => url.pathname === '/api/settings')).toBe(true);
    // Birds need no owner setting, so their visits and counts are read as usual.
    await expect.poll(() => requests.some(url => url.pathname === '/api/visits')).toBe(true);
    await expect(page.locator('[data-explorer-error]')).toHaveCount(0);
    // The history duration is an owner setting that was not read, so nothing is said about it.
    await expect(page.getByRole('group', { name: 'When' }).getByRole('button', { name: 'All time', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('[data-explorer-history-hint]')).toHaveCount(0);
});

test('a custom range left open over midnight is judged against the new day (#1133)', async ({ page }) => {
    // The fixture's browser runs in London, which is on UTC in December.
    await page.clock.install({ time: new Date('2026-12-03T23:58:00Z') });
    await page.setViewportSize({ width: 1280, height: 800 });
    await openFilters(page, '&retention=7');
    const when = page.getByRole('group', { name: 'When' });
    const hint = when.locator('[data-explorer-history-hint]');
    await when.getByRole('button', { name: 'Custom', exact: true }).click();
    // On 3 December, a range from 27 November is today and the six days before it: all kept.
    await when.getByLabel('From').fill('2026-11-27');
    await expect(hint).toHaveCount(0);
    // After midnight the same range holds eight days, one more than a week.
    await page.clock.fastForward('05:00');
    await expect(hint).toHaveText('History duration is 1 week, so older days may be incomplete.');
});
