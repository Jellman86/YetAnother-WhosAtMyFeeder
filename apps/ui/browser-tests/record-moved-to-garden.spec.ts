import { expect, test, type Page } from '@playwright/test';

/**
 * Score again, or a later photo or video result, can name a bird the owner keeps. The server then
 * hides the bird record and gives it to Garden while the record may still be open.
 */
const at = new Date(Date.now() - 3 * 24 * 60 * 60 * 1000).toISOString();
const pheasant = {
    frigate_event: 'hen', display_name: 'Common Pheasant', scientific_name: 'Phasianus colchicus', common_name: 'Common Pheasant',
    category_name: 'Phasianus colchicus', camera_name: 'patio', detection_time: at, score: 0.8, has_clip: false
};
const junglefowl = {
    frigate_event: 'hen', display_name: 'Red Junglefowl', scientific_name: 'Gallus gallus', common_name: 'Red Junglefowl',
    category_name: 'Gallus gallus', camera: 'patio', timestamp: at, score: 0.99, manual_tagged: false
};

async function openRecord(page: Page): Promise<string[]> {
    const writes: string[] = [];
    await page.route(/^https:\/\/fonts\./, (route) => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route((url) => url.pathname.startsWith('/api/'), (route) => {
        const path = new URL(route.request().url()).pathname;
        if (route.request().method() !== 'GET') writes.push(path);
        if (path === '/api/garden/domestic-birds') return route.fulfill({ json: [{ key: 'chicken', declared: true, scientific_names: ['Gallus gallus'], species_ids: [650] }] });
        if (path === '/api/garden/visits') return route.fulfill({ json: { visits: [], total: 0 } });
        if (path === '/api/garden/timeline') return route.fulfill({ json: [] });
        if (path === '/api/visits') {
            return route.fulfill({ json: { total: 1, gap_seconds: 60, visits: [{
                visit_id: 'hen', start_time: at, end_time: at, capture_count: 1, best_score: 0.8, needs_review: false,
                owner_confirmed: false, audio_confirmed: false, representative: pheasant, latest: pheasant, peak_capture: null
            }] } });
        }
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (path.endsWith('/filters')) return route.fulfill({ json: { species: [], cameras: [], camera_counts: {}, totals: { total: 1, favorites: 0, audio_matched: 0 } } });
        if (path.endsWith('.jpg')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="120"/>' });
        if (path === '/api/events' || path.startsWith('/api/audio/context/') || path.endsWith('/labels') || path.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: { count: 0 } });
    });
    await page.goto('/browser-tests/owner-history.html?surface=explorer&garden=1');
    await page.locator('[data-explorer-visit="hen"] [data-detection-card]').click();
    await expect(page.locator('[data-detection-detail-modal] [data-detection-modal-close]')).toBeVisible({ timeout: 30_000 });
    return writes;
}

const send = (page: Page, data: Record<string, unknown>): Promise<unknown> =>
    page.evaluate((detail) => window.dispatchEvent(new CustomEvent('fixture-detection-updated', { detail })), data);

test('an open record that moves to Garden says so and stops offering the move', async ({ page }) => {
    const writes = await openRecord(page);
    const record = page.locator('[data-detection-detail-modal]');
    const offer = record.locator('[data-detection-move-to-garden]');

    // The rename is announced first, while the record is still in bird history.
    await send(page, { ...junglefowl, is_hidden: false });
    await expect(offer).toBeVisible();

    await send(page, { ...junglefowl, is_hidden: true, moved_to_garden: true });
    await expect(offer).toHaveCount(0);
    await expect(page.getByText('Moved to Garden.', { exact: false })).toBeVisible();
    await expect(record).toBeVisible();
    await expect(record).toContainText('Red Junglefowl');
    await record.getByRole('button', { name: 'More actions' }).click();
    await expect(record.locator('[data-detection-hide]')).toHaveText('Unhide');
    expect(writes).toEqual([]);
});
