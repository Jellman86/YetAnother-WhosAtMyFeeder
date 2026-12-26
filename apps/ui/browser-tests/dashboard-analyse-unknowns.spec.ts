import { expect, test, type Page } from '@playwright/test';

/**
 * Analyse all unknowns sits beside Work through the queue (#1358). One press sends one request; the
 * button then stays off, saying how many visits are left, until the server's batch has finished.
 */
const unknown = {
    frigate_event: 'unknown-visit', display_name: 'Unknown Bird', category_name: 'Unknown Bird', camera_name: 'birdcam',
    detection_time: new Date(Date.now() - 3600000).toISOString(), score: .41, manual_tagged: false,
    classification_input: { source: 'full_frame', is_cropped: false }
};

interface Server { requests: number; running: number; answer: () => Promise<Record<string, unknown>> }

async function openDashboard(page: Page, server: Server): Promise<void> {
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const path = new URL(route.request().url()).pathname;
        if (path === '/api/maintenance/analyze-unknowns') {
            server.requests++;
            return route.fulfill({ json: await server.answer() });
        }
        if (path === '/api/maintenance/analysis/status') {
            return route.fulfill({ json: { pending: server.running, active: 0, circuit_open: false, pending_maintenance: server.running, active_maintenance: 0 } });
        }
        if (path === '/api/events') return route.fulfill({ json: [unknown] });
        if (path === '/api/events/review-queue') return route.fulfill({ json: { items: [{ event: unknown, reason: 'unknown_species' }], total: 1 } });
        if (/\/snapshot(?:\/thumbnail)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
        return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
    });
    await page.goto('/browser-tests/dashboard-review.html');
}

test('one press queues the batch, says so, and stays off until it has finished', async ({ page }) => {
    let release: () => void = () => undefined;
    const server: Server = {
        requests: 0,
        running: 0,
        answer: async () => {
            await new Promise<void>(resolve => { release = resolve; });
            server.running = 3;
            return { status: 'queued', count: 3, accepted: 3, total_candidates: 3, remaining_candidates: 0, message: 'Queued 3 unknown detections (batch limit 50' };
        }
    };
    await openDashboard(page, server);
    const card = page.locator('[data-dashboard-review-queue]');
    await expect(card.getByRole('button', { name: 'Work through the queue' })).toBeVisible();
    const analyse = card.locator('[data-review-queue-analyse]');
    await expect(analyse).toHaveText('Analyse all unknowns');
    await expect(analyse).toHaveAccessibleDescription(/all Unknown bird visits again, not only the ones listed here/);

    await analyse.click();
    await expect(analyse).toHaveText('Queueing…');
    await expect(analyse).toBeDisabled();
    await expect.poll(() => server.requests).toBe(1);
    release();

    await expect(page.getByText('3 Unknown bird visits queued for video analysis.')).toBeVisible();
    await expect(analyse).toBeDisabled();
    await expect(analyse).toHaveAccessibleDescription('Video analysis is running: 3 visits left.');
    expect(server.requests).toBe(1);
});

test('a refused request says why and can be tried again', async ({ page }) => {
    const server: Server = {
        requests: 0,
        running: 0,
        answer: async () => ({ status: 'deferred', count: 0, accepted: 0, pending_maintenance: 0, active_maintenance: 0, message: 'Frigate is unavailable.' })
    };
    await openDashboard(page, server);
    const analyse = page.locator('[data-review-queue-analyse]');
    await analyse.click();
    await expect(page.getByText(/^Frigate did not answer, so nothing was queued\./)).toBeVisible();
    await expect(analyse).toBeEnabled();
});

test('both buttons fit on a phone and the work still comes first', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 800 });
    await openDashboard(page, { requests: 0, running: 0, answer: async () => ({}) });
    const work = await page.getByRole('button', { name: 'Work through the queue' }).boundingBox();
    const analyse = await page.locator('[data-review-queue-analyse]').boundingBox();
    if (!work || !analyse) throw new Error('Both buttons should be on the page');
    expect(analyse.x + analyse.width).toBeLessThanOrEqual(360);
    expect(work.y).toBeLessThanOrEqual(analyse.y);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
});
