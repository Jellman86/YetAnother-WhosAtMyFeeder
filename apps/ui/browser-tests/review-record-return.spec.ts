import { expect, test, type Locator, type Page, type Route } from '@playwright/test';

/**
 * Watching a capture's video from the walkthrough must not lose the person's place (#1241): closing
 * the video returns to the record it was played from, and closing that record returns to the
 * walkthrough at the same capture, with the same position.
 */

const at = (minutes: number): string => new Date(Date.now() - minutes * 60000).toISOString();
const start = new Date(Date.now() - 86400000).toISOString();
const noSpeciesChecks = { span: 'day', window_start: start, window_end: new Date().toISOString(), nearby_check: 'checked', species: [] };

const capture = (id: string, minutes: number) => ({
    frigate_event: id, display_name: 'Unknown Bird', common_name: null, category_name: 'Unknown Bird',
    scientific_name: null, taxa_id: null, camera_name: 'birdcam', detection_time: at(minutes), score: 0.31, manual_tagged: false,
    has_clip: true, classification_input: { source: 'recording_frame', is_cropped: false }
});

async function serve(page: Page, queue: Array<ReturnType<typeof capture>>): Promise<void> {
    await page.route(url => url.pathname.startsWith('/api/'), async (route: Route) => {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;
        if (path === '/api/events') {
            const eventId = url.searchParams.get('event_id');
            return route.fulfill({ json: eventId ? queue.filter(item => item.frigate_event === eventId) : queue });
        }
        if (path === '/api/events/review-queue') {
            const limit = Number(url.searchParams.get('limit'));
            return route.fulfill({ json: {
                items: queue.slice(0, limit).map(event => ({ event, reason: 'unknown_species' })), total: queue.length,
                unresolved_count: queue.length, additional_new_species_count: 0, window_start: start, window_end: new Date().toISOString()
            } });
        }
        if (path === '/api/settings') return route.fulfill({ json: { classification_threshold: 0.6, birdnet_enabled: false } });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (/\/(?:snapshot|thumbnail)(?:\.jpg)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
        if (path === '/api/leaderboard/species') return route.fulfill({ json: noSpeciesChecks });
        return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
    });
}

async function openQueue(page: Page): Promise<Locator> {
    const queueRead = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/review-queue');
    await page.goto('/browser-tests/dashboard-review.html');
    await queueRead;
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    return page.locator('[data-review-queue-modal]');
}

const position = (modal: Locator) => modal.locator('[data-review-position]');

test('closing a video played from the walkthrough returns to the record, then to the same capture (#1241)', async ({ page }) => {
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20), capture('cap-charlie', 10)]);
    const modal = await openQueue(page);
    await modal.getByRole('button', { name: 'Skip for now' }).click();
    await expect(position(modal)).toHaveText('2 of 3');
    await expect(modal.locator('img[src*="cap-bravo"]').first()).toBeVisible();

    await modal.getByRole('button', { name: 'Open full record' }).click();
    const record = page.locator('[data-detection-detail-modal]');
    await expect(record).toBeVisible();
    await expect(modal).toBeHidden();

    await record.getByRole('button', { name: /^Play video of / }).click();
    const player = page.getByRole('dialog').filter({ has: page.getByRole('button', { name: 'Close video' }) });
    await expect(player).toBeVisible();
    await player.getByRole('button', { name: 'Close video' }).click();

    await expect(player).toBeHidden();
    await expect(record).toBeVisible();
    await expect(record.locator('img[src*="cap-bravo"]').first()).toBeVisible();

    await record.locator('[data-detection-modal-close]').click();

    await expect(record).toBeHidden();
    await expect(modal).toBeVisible();
    await expect(position(modal)).toHaveText('2 of 3');
    await expect(modal.locator('img[src*="cap-bravo"]').first()).toBeVisible();
    await expect(modal.getByRole('button', { name: 'Open full record' })).toBeFocused();
});

test('closing the walkthrough from a record it opened does not bring it back', async ({ page }) => {
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20)]);
    const modal = await openQueue(page);
    await modal.getByRole('button', { name: 'Open full record' }).click();
    const record = page.locator('[data-detection-detail-modal]');
    await expect(record).toBeVisible();
    await record.locator('[data-detection-modal-close]').click();
    await expect(record).toBeHidden();
    await expect(modal).toBeVisible();

    await modal.getByRole('button', { name: 'Close', exact: true }).click();
    await expect(modal).toBeHidden();
    await expect(page.locator('[data-detection-detail-modal]')).toHaveCount(0);
});
