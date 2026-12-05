import { test, expect } from '@playwright/test';

for (const outcome of ['success', 'failure'] as const) {
    test(`storage retry shows progress immediately and handles ${outcome}`, async ({ page }) => {
        let reads = 0;
        let completed = false;
        await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ body: '' }));
        await page.route('https://fonts.gstatic.com/**', route => route.abort());
        await page.route(url => url.pathname.startsWith('/api/'), async route => {
            const path = new URL(route.request().url()).pathname;
            if (path === '/api/cache/measurement') {
                if (!new URL(route.request().url()).searchParams.has('measurement_id')) {
                    reads++;
                    if (reads === 1) return route.fulfill({ status: 504, body: 'Gateway timeout' });
                }
                return route.fulfill({ json: {
                    id: 'retry', status: completed ? (outcome === 'success' ? 'completed' : 'failed') : 'running',
                    stats: completed && outcome === 'success' ? { total_size_mb: 184320, storage_available: true } : null
                } });
            }
            if (path === '/api/settings') return route.fulfill({ json: { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883, mqtt_auth: false, classification_threshold: 0.7 } });
            if (path.endsWith('/audio/sources')) return route.fulfill({ json: [] });
            if (path.endsWith('/frigate/config')) return route.fulfill({ json: { cameras: {} } });
            return route.fulfill({ json: {} });
        });
        await page.goto('/browser-tests/settings-backfill.html');
        await page.getByRole('link', { name: 'Storage & upkeep', exact: true }).click();
        await expect(page.locator('[data-cache-size-unavailable]')).toBeVisible();
        await page.locator('[data-cache-size-retry]').click();
        await expect.poll(() => reads).toBe(2);
        await expect(page.locator('[data-cache-size-unavailable]')).toHaveCount(0);
        await expect(page.locator('[data-cache-size-loading]')).toHaveText('Measuring…');
        await expect(page.locator('[data-cache-size-retry]')).toHaveCount(0);
        completed = true;
        if (outcome === 'success') {
            await expect(page.locator('[data-cache-size]')).toHaveText('184320 MB');
        } else {
            await expect(page.locator('[data-cache-size-unavailable]')).toContainText("Couldn't load");
            await expect(page.locator('[data-cache-size-retry]')).toBeVisible();
        }
        await expect(page.locator('[data-cache-size-loading]')).toHaveCount(0);
        expect(reads).toBe(2);
    });
}

test('a measurement that runs out of time explains itself and Retry measures again (#1191)', async ({ page }) => {
    const fresh: string[] = [];
    let polls = 0;
    let expired = false;
    let completed = false;
    await page.clock.install();
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const url = new URL(route.request().url());
        if (url.pathname === '/api/cache/measurement') {
            polls++;
            const polled = url.searchParams.get('measurement_id');
            const id = polled ?? `measurement-${fresh.push('started')}`;
            // The server gives up on the first ID after its deadline; the retry's ID finishes.
            const status = id === 'measurement-1' ? (expired ? 'failed' : 'running') : (completed ? 'completed' : 'running');
            return route.fulfill({ json: {
                id, status,
                stats: status === 'completed'
                    ? { total_size_mb: 2048, storage_available: true, archive_durable: 3, archive_size_mb: 12 }
                    : null,
                error: status === 'failed' ? 'Storage measurement failed. Retry the measurement.' : null
            } });
        }
        if (url.pathname === '/api/settings') return route.fulfill({ json: { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883, mqtt_auth: false, classification_threshold: 0.7 } });
        if (url.pathname.endsWith('/audio/sources')) return route.fulfill({ json: [] });
        if (url.pathname.endsWith('/frigate/config')) return route.fulfill({ json: { cameras: {} } });
        return route.fulfill({ json: {} });
    });
    await page.goto('/browser-tests/settings-backfill.html');
    await page.getByRole('link', { name: 'Storage & upkeep', exact: true }).click();
    const archive = page.locator('[data-archive-usage]');
    // Advance the page's clock in small steps until the next poll arrives, so no request's
    // own timeout is skipped past while it is still in flight.
    const nextPoll = async () => {
        const before = polls;
        await expect.poll(async () => {
            await page.clock.runFor(500);
            return polls;
        }).toBeGreaterThan(before);
    };

    await expect(page.locator('[data-cache-size-loading]')).toHaveText('Measuring…');
    await expect(page.locator('[data-cache-size-slow]')).toHaveCount(0);
    for (let poll = 0; poll < 6; poll++) await nextPoll();
    await expect(page.locator('[data-cache-size-slow]')).toHaveText(
        'Still measuring. A large media folder on a busy disk can take a few minutes.'
    );

    expired = true;
    await nextPoll();
    await expect(page.locator('[data-cache-size-unavailable]')).toContainText("Couldn't load");
    await expect(page.locator('[data-cache-size-failed-reason]')).toContainText('The measurement stopped or ran out of time.');
    await expect(page.locator('[data-cache-size-slow]')).toHaveCount(0);
    await expect(page.locator('[data-cache-size-loading]')).toHaveCount(0);
    // No figure is invented while nothing has been measured.
    await expect(page.locator('[data-cache-size]')).toHaveCount(0);
    await expect(archive).toContainText("Couldn't load");
    await expect(archive).not.toContainText('0 kept');

    await page.locator('[data-cache-size-retry]').click();
    await expect.poll(() => fresh.length).toBe(2);
    await expect(page.locator('[data-cache-size-loading]')).toHaveText('Measuring…');
    await expect(page.locator('[data-cache-size-failed-reason]')).toHaveCount(0);
    completed = true;
    await nextPoll();
    await expect(page.locator('[data-cache-size]')).toHaveText('2048 MB');
    await expect(archive).toContainText('3 kept, 12 MB');
    await expect(page.locator('[data-cache-size-unavailable]')).toHaveCount(0);
    await expect(page.locator('[data-cache-size-failed-reason]')).toHaveCount(0);
});
