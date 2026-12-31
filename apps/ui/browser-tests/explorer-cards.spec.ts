import { test, expect, type Locator, type Page } from '@playwright/test';

// Set EXPLORER_SHOTS to a directory to keep review screenshots outside the test output.
const environment = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const shots = environment.EXPLORER_SHOTS;

function record(id: string, at: string) {
    return {
        frigate_event: id, display_name: 'Prunella modularis', scientific_name: 'Prunella modularis', common_name: 'Dunnock',
        camera_name: 'birdcam', detection_time: at, score: 0.91, has_clip: true, temperature: 13.5, weather_condition: 'Clear sky'
    };
}

/** `other` answers any further path with JSON, or returns undefined for the quiet default. */
async function openExplorer(page: Page, query = '', other?: (path: string, method: string) => unknown) {
    const errors: string[] = [];
    page.on('pageerror', error => { if (!error.message.includes('ResizeObserver loop')) errors.push(error.message); });
    const visitAt = new Date(Date.now() - 60 * 60 * 1000).toISOString();
    const singleAt = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();
    const visit = (id: string, at: string, count: number) => ({
        visit_id: id, start_time: at, end_time: at, capture_count: count, best_score: 0.91, needs_review: false,
        audio_confirmed: false, representative: record(id, at), latest: record(id, at), peak_capture: null
    });
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), route => {
        const path = new URL(route.request().url()).pathname;
        const answer = other?.(path, route.request().method());
        if (answer !== undefined) return route.fulfill({ json: answer });
        if (path === '/api/events') return route.fulfill({ json: [record('first', visitAt), record('single', singleAt)] });
        if (path === '/api/visits') return route.fulfill({ json: { total: 2, gap_seconds: 60, visits: [visit('first', visitAt, 3), visit('single', singleAt, 1)] } });
        if (path === '/api/visits/first/captures') {
            return route.fulfill({ json: { total: 3, captures: [0, 1, 2].map(index => ({ ...record(index ? `first-${index}` : 'first', visitAt), score: 0.8 + index / 20 })) } });
        }
        if (path.endsWith('/filters')) return route.fulfill({ json: { species: [], cameras: [], camera_counts: {}, totals: { total: 4, favorites: 0, audio_matched: 0 } } });
        if (path.endsWith('.jpg')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="120"><rect width="160" height="120" fill="#4d7c0f"/></svg>' });
        if (path.endsWith('/labels') || path.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: { count: 0 } });
    });
    await page.goto(`/browser-tests/owner-history.html?surface=explorer${query}`);
    await expect(page.locator('[data-explorer-visit="first"] [data-detection-card]')).toBeVisible();
    return errors;
}

function radii(element: Locator) {
    return element.evaluate(node => {
        const style = getComputedStyle(node);
        return [style.borderTopLeftRadius, style.borderTopRightRadius, style.borderBottomRightRadius, style.borderBottomLeftRadius]
            .map(value => Number.parseFloat(value));
    });
}

/** The whole Explorer item, card and captures together, has exactly one outline. */
async function expectOneOutline(item: Locator) {
    const frame = item.locator('[data-detection-card]');
    // The wrapper draws nothing of its own; the card's frame is the only outline.
    expect(await item.evaluate(node => getComputedStyle(node).borderTopWidth)).toBe('0px');
    expect(await item.evaluate(node => getComputedStyle(node).boxShadow)).toBe('none');
    for (const radius of await radii(frame)) expect(radius).toBeGreaterThan(8);
    // Measure both edges together, once the card has been laid out.
    await expect.poll(() => item.evaluate(node => {
        const frame = node.querySelector('[data-detection-card]');
        if (!frame) return Infinity;
        return Math.abs(node.getBoundingClientRect().bottom - frame.getBoundingClientRect().bottom);
    })).toBeLessThanOrEqual(1);
    return frame;
}

for (const theme of ['light', 'dark']) {
    test(`an Explorer card and its captures share one outline (${theme})`, async ({ page }) => {
        const errors = await openExplorer(page, `&theme=${theme}`);
        const item = page.locator('[data-explorer-visit="first"]');
        const frame = await expectOneOutline(item);
        // The captures bar is inside the card's own frame, not a second box beneath it.
        const toggle = frame.locator('[data-visit-captures] [data-visit-captures-toggle]');
        await expect(toggle).toHaveCount(1);
        const toggleBox = await toggle.boundingBox();
        const frameBox = await frame.boundingBox();
        expect((toggleBox?.y ?? 0) + (toggleBox?.height ?? 0)).toBeLessThanOrEqual((frameBox?.y ?? 0) + (frameBox?.height ?? 0) + 0.5);
        if (shots) await item.screenshot({ path: `${shots}/explorer-card-collapsed-${theme}.png` });

        // A single capture keeps the plain card: all four corners, no footer.
        const single = page.locator('[data-explorer-visit="single"]');
        await expectOneOutline(single);
        await expect(single.locator('[data-visit-captures]')).toHaveCount(0);

        // The record and the captures are separate actions: the bar is not under the card's link.
        await toggle.scrollIntoViewIfNeeded();
        const hit = await toggle.evaluate(node => {
            const rect = node.getBoundingClientRect();
            const top = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
            return node === top || node.contains(top);
        });
        expect(hit).toBe(true);
        const restingFrame = await frame.boundingBox();
        await toggle.click();
        await expect(toggle).toHaveAttribute('aria-expanded', 'true');
        await expect(page.getByRole('dialog')).toHaveCount(0);
        await expect(frame.locator('[data-visit-capture]')).toHaveCount(3);
        await expectOneOutline(item);
        const expandedFrame = await frame.boundingBox();
        expect(expandedFrame?.height).toBe(restingFrame?.height);
        await expect(frame.locator('[data-visit-captures-floating]')).toBeVisible();
        if (shots) await page.screenshot({ path: `${shots}/explorer-card-expanded-${theme}.png` });
        await page.keyboard.press('Escape');
        await expect(toggle).toHaveAttribute('aria-expanded', 'false');
        expect(errors).toEqual([]);
    });
}

test('keyboard focus is visible on the card and on its captures bar, each inside the one outline', async ({ page }) => {
    const errors = await openExplorer(page);
    const item = page.locator('[data-explorer-visit="first"]');
    const frame = item.locator('[data-detection-card]');
    const open = frame.getByRole('button', { name: 'Dunnock detected at birdcam' });
    // Set keyboard modality before focusing; native Safari tab order can skip buttons.
    await page.keyboard.press('Tab');
    await open.focus();
    await expect(open).toBeFocused();
    // The card clips its overflow to its rounded frame, so an outer ring would be cut away entirely.
    expect(await open.evaluate(node => getComputedStyle(node).boxShadow)).toContain('inset');
    if (shots) await item.screenshot({ path: `${shots}/explorer-card-focus-record.png` });
    const toggle = frame.locator('[data-visit-captures-toggle]');
    await toggle.focus();
    await expect(toggle).toBeFocused();
    expect(await toggle.evaluate(node => getComputedStyle(node).boxShadow)).not.toBe('none');
    // The ring is drawn inside the toggle, so the frame's rounded clip cannot cut it off.
    expect(await toggle.evaluate(node => getComputedStyle(node).boxShadow)).toContain('inset');
    if (shots) await item.screenshot({ path: `${shots}/explorer-card-focus.png` });
    await page.keyboard.press('Enter');
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    expect(errors).toEqual([]);
});

for (const mode of ['normal', 'high contrast'] as const) {
    test(`selection switches to individual captures and keeps one card outline (${mode})`, async ({ page }) => {
        const errors = await openExplorer(page);
        // The app turns the mode on with these two classes; the fixture page does it by hand.
        if (mode === 'high contrast') await page.evaluate(() => document.documentElement.classList.add('high-contrast', 'dark'));
        const raw = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events');
        await page.getByRole('button', { name: 'Multi-select' }).click();
        await raw;
        // While selecting, each card is a toggle named by the capture it picks.
        const item = page.locator('[data-detection-card]').filter({ has: page.getByRole('button', { name: /^Select Dunnock, / }) }).first().locator('..').locator('..');
        const frame = item.locator('[data-detection-card]');
        const toggle = frame.getByRole('button', { name: /^Select Dunnock, / });
        // The ring is the accent's edge colour, two pixels wide, as the mode resolves it.
        const ring = await page.evaluate(() => `rgb(${getComputedStyle(document.documentElement).getPropertyValue('--accent-line').trim().split(/\s+/).join(', ')}) 0px 0px 0px 2px`);
        const shadow = () => frame.evaluate(node => getComputedStyle(node).boxShadow);
        const before = await frame.boundingBox();
        expect(await shadow()).not.toContain(ring);
        await expect(frame.locator('[data-detection-card-check="selected"]')).toHaveCount(0);

        await toggle.click();
        await expect(toggle).toHaveAttribute('aria-pressed', 'true');
        await expect.poll(shadow).toContain(ring);
        await expect(frame.locator('[data-detection-card-check="selected"]')).toBeVisible();
        // A one-pixel edge in every state, so choosing a card never changes its size.
        expect(await frame.evaluate(node => getComputedStyle(node).borderTopWidth)).toBe('1px');
        expect((await frame.boundingBox())?.height).toBe(before?.height);
        await expectOneOutline(item);
        await expect(frame.locator('[data-visit-captures-toggle]')).toHaveCount(0);
        if (shots) await item.screenshot({ path: `${shots}/explorer-card-selected-${mode === 'normal' ? 'normal' : 'high-contrast'}.png` });
        expect(errors).toEqual([]);
    });
}

for (const theme of ['light', 'dark']) {
    test(`phone width keeps one outline, collapsed and expanded (${theme})`, async ({ page }) => {
        await page.setViewportSize({ width: 390, height: 1400 });
        const errors = await openExplorer(page, `&theme=${theme}`);
        const item = page.locator('[data-explorer-visit="first"]');
        await expectOneOutline(item);
        await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
        if (shots) await item.screenshot({ path: `${shots}/explorer-card-mobile-collapsed-${theme}.png` });
        const next = page.locator('[data-explorer-visit="single"]');
        // Where the next card sits on the page, not in the window: opening the captures may scroll
        // the page a few pixels to bring them into view, which moves nothing on the page itself.
        const pageY = async (): Promise<number> => ((await next.boundingBox())?.y ?? NaN) + await page.evaluate(() => scrollY);
        const before = await pageY();
        await item.locator('[data-visit-captures-toggle]').click();
        await expect(item.locator('[data-visit-capture]')).toHaveCount(3);
        await expectOneOutline(item);
        expect(await pageY()).toBe(before);
        await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
        if (shots) await page.screenshot({ path: `${shots}/explorer-card-mobile-expanded-${theme}.png` });
        expect(errors).toEqual([]);
    });
}

test('favouriting a capture opened from its visit marks that capture in the visit\'s list', async ({ page }) => {
    const favourites = new Set<string>();
    const errors = await openExplorer(page, '', (path, method) => {
        const favourite = /^\/api\/events\/([^/]+)\/favorite$/.exec(path);
        if (favourite && method === 'POST') {
            favourites.add(decodeURIComponent(favourite[1]));
            return { status: 'favorited', archive_state: 'pending' };
        }
        // The server's own answer after the change, if the list reads it again.
        if (path === '/api/visits/first/captures') {
            return { total: 3, captures: ['first', 'first-1', 'first-2'].map(id => ({ ...record(id, new Date(Date.now() - 60 * 60 * 1000).toISOString()), is_favorite: favourites.has(id) })) };
        }
        if (path.startsWith('/api/audio/context/')) return [];
        if (path.endsWith('/snapshot/candidates')) return { candidates: [], birds: [], current_source: 'frigate_snapshot' };
        return undefined;
    });
    const item = page.locator('[data-explorer-visit="first"]');
    const toggle = item.locator('[data-visit-captures-toggle]');
    await toggle.click();
    const row = item.locator('[data-visit-capture="first-1"]');
    await expect(row).toBeVisible();
    await expect(row).not.toContainText('Favourited');

    await row.getByRole('button', { name: /^Open Dunnock capture at/ }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('button', { name: 'Add favourite', exact: true }).click();
    await expect(dialog.getByRole('button', { name: 'Remove favourite', exact: true })).toBeVisible();
    expect([...favourites]).toEqual(['first-1']);
    await dialog.locator('[data-detection-modal-close]').click();
    await expect(dialog).toHaveCount(0);

    await toggle.click();
    await expect(row).toContainText('Favourited');
    await expect(item.locator('[data-visit-capture="first-2"]')).not.toContainText('Favourited');
    expect(errors).toEqual([]);
});

test('under Owner confirmed, a change to a capture re-reads the capture list and its count (#1099)', async ({ page }) => {
    const at = new Date(Date.now() - 60 * 60 * 1000).toISOString();
    const reads: URL[] = [];
    const errors = await openExplorer(page, '&confirmed=1', (path, method) => {
        if (/^\/api\/events\/[^/]+\/favorite$/.test(path) && method === 'POST') return { status: 'favorited', archive_state: 'pending' };
        if (path.startsWith('/api/audio/context/')) return [];
        if (path.endsWith('/snapshot/candidates')) return { candidates: [], birds: [], current_source: 'frigate_snapshot' };
        return undefined;
    });
    // Registered after the page's own routes, so it answers first.
    await page.route(url => url.pathname === '/api/events' || url.pathname === '/api/events/count', route => {
        const url = new URL(route.request().url());
        reads.push(url);
        if (url.pathname === '/api/events/count') return route.fulfill({ json: { count: 1, filtered: true } });
        return route.fulfill({ json: [{ ...record('first', at), manual_tagged: true }] });
    });
    await page.getByRole('button', { name: 'Captures', exact: true }).click();
    await expect.poll(() => reads.filter(url => url.pathname === '/api/events/count').length).toBeGreaterThan(0);
    for (const url of reads) expect(url.searchParams.get('owner_confirmed_only')).toBe('true');
    const before = reads.length;
    const captureCard = page.getByRole('button', { name: 'Dunnock detected at birdcam', exact: true });
    // The visit's card is still leaving for a moment after the capture's own card has come.
    await expect(captureCard).toHaveCount(1);
    await captureCard.click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('button', { name: 'Add favourite', exact: true }).click();
    await expect(dialog.getByRole('button', { name: 'Remove favourite', exact: true })).toBeVisible();
    // The edited capture may have left the filter, so the list and its count are read again.
    for (const path of ['/api/events', '/api/events/count']) {
        await expect.poll(() => reads.slice(before).some(url => url.pathname === path && url.searchParams.get('owner_confirmed_only') === 'true')).toBe(true);
    }
    expect(errors).toEqual([]);
});

for (const manualTagged of [false, true]) {
    test(`a visit whose favourite photo shows Unknown Bird still says another capture was confirmed, favourite manual_tagged ${manualTagged} (#1099)`, async ({ page }) => {
        const at = new Date(Date.now() - 60 * 60 * 1000).toISOString();
        // The favourite leads the visit; its raw label 'life' is one the presenter shows as Unknown Bird.
        const favourite = { ...record('first', at), display_name: 'Unknown Bird', category_name: 'Unknown Bird', common_name: null, scientific_name: null, is_favorite: true, manual_tagged: manualTagged };
        const visit = {
            visit_id: 'first', start_time: at, end_time: at, capture_count: 2, best_score: 0.91, needs_review: true, owner_confirmed: true,
            audio_confirmed: false, representative: favourite, latest: favourite, peak_capture: null
        };
        await openExplorer(page, '', path => {
            if (path === '/api/visits') return { total: 1, gap_seconds: 60, visits: [visit] };
            return undefined;
        });
        const card = page.locator('[data-explorer-visit="first"] [data-detection-card]');
        await expect(card.locator('[data-explorer-owner-confirmed="visit"]')).toHaveAccessibleName('Owner confirmed');
        await page.getByRole('button', { name: 'List', exact: true }).click();
        await expect(page.locator('[data-explorer-visit="first"] [data-explorer-owner-confirmed="visit"]')).toHaveText('Owner confirmed');
    });
}

test('a confirmed species says so on Explorer visits and on single captures (#918)', async ({ page }) => {
    const at = new Date(Date.now() - 60 * 60 * 1000).toISOString();
    const visitOf = (id: string, confirmed: boolean) => ({
        visit_id: id, start_time: at, end_time: at, capture_count: 2, best_score: 0.91, needs_review: false, owner_confirmed: confirmed,
        audio_confirmed: false, representative: record(id, at), latest: record(id, at), peak_capture: null
    });
    await openExplorer(page, '', path => {
        if (path === '/api/visits') return { total: 2, gap_seconds: 60, visits: [visitOf('first', true), visitOf('single', false)] };
        if (path === '/api/events') return [{ ...record('first', at), manual_tagged: true }, record('single', at)];
        return undefined;
    });
    // The card's photo is not the confirmed capture: the visit still answers for it.
    const confirmedCard = page.locator('[data-explorer-visit="first"] [data-detection-card]');
    await expect(confirmedCard.locator('[data-explorer-owner-confirmed="visit"]')).toHaveAccessibleName('Owner confirmed');
    await expect(page.locator('[data-explorer-visit="single"] [data-explorer-owner-confirmed]')).toHaveCount(0);
    await page.getByRole('button', { name: 'List', exact: true }).click();
    const confirmedRow = page.locator('[data-explorer-visit="first"] [data-explorer-owner-confirmed="visit"]');
    await expect(confirmedRow).toHaveText('Owner confirmed');
    await expect(page.locator('[data-explorer-visit="single"] [data-explorer-owner-confirmed]')).toHaveCount(0);
    if (shots) await page.screenshot({ path: `${shots}/explorer-owner-confirmed-list.png` });

    // A single capture speaks for itself: only the one a person tagged carries the mark.
    await page.getByRole('button', { name: 'Captures', exact: true }).click();
    await expect(page.locator('[data-explorer-owner-confirmed="capture"]')).toHaveText('Owner confirmed');
    await expect(page.locator('[data-explorer-owner-confirmed="visit"]')).toHaveCount(0);
    if (shots) {
        await page.screenshot({ path: `${shots}/explorer-owner-confirmed-captures.png` });
        await page.setViewportSize({ width: 390, height: 780 });
        await page.screenshot({ path: `${shots}/explorer-owner-confirmed-mobile.png` });
    }
});

