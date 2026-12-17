import { expect, test } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';

const READY = { timeout: 15_000 };

test('Leaderboard custom date range queries all endpoints, aborts stale reads, validates inverted dates, and persists across reload', async ({ page }) => {
    const requests: Array<{ path: string; span: string | null; start: string | null; end: string | null }> = [];
    let holdSlowRange = false;
    let releaseSlowRange: () => void = () => {};
    let slowRangeSeen = false;

    await replayFeeder(page, 'light');
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        const url = new URL(route.request().url());
        const span = url.searchParams.get('span');
        const start = url.searchParams.get('start_date');
        const end = url.searchParams.get('end_date');

        if (span === 'custom' && [
            '/api/leaderboard/species',
            '/api/audio/species',
            '/api/leaderboard/portraits',
            '/api/stats/detections/timeline',
            '/api/stats/detections/activity-heatmap'
        ].includes(url.pathname)) {
            requests.push({ path: url.pathname, span, start, end });
            if (url.pathname === '/api/leaderboard/species' && start === '2026-10-01' && end === '2026-10-05' && holdSlowRange) {
                slowRangeSeen = true;
                await new Promise<void>((resolve) => { releaseSlowRange = resolve; });
            }
            const label = start === '2026-10-10' ? 'Eurasian Nuthatch' : start === '2026-10-01' && end === '2026-10-05' ? 'Stale Slow Bird' : 'European Robin';
            const windowStart = `${start}T00:00:00Z`;
            const windowEnd = `${end}T23:59:59Z`;

            if (url.pathname === '/api/leaderboard/species') {
                return route.fulfill({
                    json: {
                        span: 'custom',
                        window_start: windowStart,
                        window_end: windowEnd,
                        window_shortened: false,
                        previous_window_complete: true,
                        previous_window_mismatch: null,
                        history_start: '2026-01-01T00:00:00Z',
                        nearby_check: 'off',
                        nearby_radius_km: null,
                        nearby_days_back: null,
                        species: [{
                            species: label,
                            scientific_name: label,
                            common_name: label,
                            taxa_id: null,
                            window_count: 5,
                            window_prev_count: 3,
                            window_delta: 2,
                            window_percent: 66.7,
                            window_first_seen: windowStart,
                            window_last_seen: windowEnd,
                            window_avg_confidence: 0.92,
                            window_camera_count: 1,
                            window_confirmed_count: 1,
                            window_audio_confirmed_count: 0,
                            window_visit_count: 4,
                            window_prev_visit_count: 2,
                            reported_nearby: null
                        }]
                    }
                });
            }
            if (url.pathname === '/api/audio/species') {
                return route.fulfill({
                    json: {
                        span: 'custom',
                        window_start: windowStart,
                        window_end: windowEnd,
                        window_shortened: false,
                        previous_window_complete: true,
                        previous_window_mismatch: null,
                        history_start: '2026-01-01T00:00:00Z',
                        species: []
                    }
                });
            }
            if (url.pathname === '/api/leaderboard/portraits') {
                return route.fulfill({ json: { span: 'custom', window_start: windowStart, portraits: [] } });
            }
            if (url.pathname === '/api/stats/detections/timeline') {
                return route.fulfill({
                    json: {
                        span: 'custom',
                        bucket: start === end ? 'hour' : 'day',
                        window_start: windowStart,
                        window_end: windowEnd,
                        total_count: 5,
                        points: [{ bucket_start: windowStart, label: start ?? '', count: 5, unique_species: 1, avg_confidence: 0.92 }],
                        compare_series: [],
                        weather: null,
                        refills: [],
                        latest_refill: null
                    }
                });
            }
            if (url.pathname === '/api/stats/detections/activity-heatmap') {
                return route.fulfill({
                    json: {
                        span: 'custom',
                        window_start: windowStart,
                        window_end: windowEnd,
                        total_count: 5,
                        max_cell_count: 5,
                        species: null,
                        cells: [{ day_of_week: 1, hour: 8, count: 5 }]
                    }
                });
            }
        }
        return route.fallback();
    });

    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto('/species');
    const spanGroup = page.getByRole('group', { name: 'Time span' });
    await expect(spanGroup.getByRole('button', { name: 'Custom' })).toBeVisible(READY);

    // Clicking Custom shows From/To inputs pre-filled with start of month through today and queries all custom endpoints.
    await spanGroup.getByRole('button', { name: 'Custom' }).click();
    const startInput = page.locator('[data-leaderboard-custom-start]');
    const endInput = page.locator('[data-leaderboard-custom-end]');
    await expect(startInput).toBeVisible();
    await expect(endInput).toBeVisible();
    await expect(page.locator('[data-leaderboard-rankings]')).toContainText('European Robin', READY);
    await expect(page.locator('[data-leaderboard-rankings-window]')).toContainText('Custom ·');
    await expect.poll(() => new Set(requests.map((r) => r.path)).has('/api/leaderboard/species')).toBe(true);
    await expect.poll(() => new Set(requests.map((r) => r.path)).has('/api/stats/detections/timeline')).toBe(true);
    await expect.poll(() => new Set(requests.map((r) => r.path)).has('/api/stats/detections/activity-heatmap')).toBe(true);

    // Switching custom dates immediately supersedes/ignores slower responses from the earlier custom range.
    holdSlowRange = true;
    await startInput.fill('2026-10-01');
    await endInput.fill('2026-10-05');
    await expect.poll(() => slowRangeSeen).toBe(true);

    await endInput.fill('2026-10-12');
    await startInput.fill('2026-10-10');
    await expect(page.locator('[data-leaderboard-rankings]')).toContainText('Eurasian Nuthatch', READY);
    releaseSlowRange();
    await page.waitForTimeout(150);
    await expect(page.locator('[data-leaderboard-rankings]')).toContainText('Eurasian Nuthatch');
    await expect(page.locator('[data-leaderboard-rankings]')).not.toContainText('Stale Slow Bird');

    // Inverted range shows inline validation and fires no broken requests.
    const countBeforeInvalid = requests.length;
    await startInput.fill('2026-10-20');
    await expect(page.locator('[data-leaderboard-custom-hint]')).toContainText('Choose a start date on or before the end date.');
    await page.waitForTimeout(100);
    expect(requests.length).toBe(countBeforeInvalid);

    // Valid custom range persists across reload.
    await startInput.fill('2026-10-10');
    await expect(page.locator('[data-leaderboard-rankings]')).toContainText('Eurasian Nuthatch', READY);
    await page.reload();
    await expect(spanGroup.getByRole('button', { name: 'Custom', pressed: true })).toBeVisible(READY);
    await expect(startInput).toHaveValue('2026-10-10');
    await expect(endInput).toHaveValue('2026-10-12');

    // Mobile width renders custom inputs without sideways overflow.
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator('[data-leaderboard-span-select]')).toHaveValue('custom');
    await expect(startInput).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test('Audio history custom date range queries history, summary, and heatmap, cancels stale reads, and validates inverted dates', async ({ page }) => {
    const requests: Array<{ path: string; start: string | null; end: string | null; days: string | null }> = [];
    let holdSlowRange = false;
    let releaseSlowRange: () => void = () => {};
    let slowRangeSeen = false;

    await replayFeeder(page, 'light');
    await page.route((url) => url.pathname.startsWith('/api/audio/'), async (route) => {
        const url = new URL(route.request().url());
        const start = url.searchParams.get('start_date');
        const end = url.searchParams.get('end_date');
        const days = url.searchParams.get('days');

        if (['/api/audio/history', '/api/audio/summary', '/api/audio/activity-heatmap'].includes(url.pathname) && start && !start.includes('T')) {
            requests.push({ path: url.pathname, start, end, days });
            if (url.pathname === '/api/audio/history' && start === '2026-10-01' && end === '2026-10-05' && holdSlowRange) {
                slowRangeSeen = true;
                await new Promise<void>((resolve) => { releaseSlowRange = resolve; });
            }
            const species = start === '2026-10-10' ? 'Common Blackbird' : start === '2026-10-01' && end === '2026-10-05' ? 'Stale Slow Call' : 'Eurasian Wren';
            const ts = `${start}T08:15:00Z`;
            if (url.pathname === '/api/audio/history') {
                return route.fulfill({
                    json: {
                        items: [{
                            id: 501,
                            timestamp: ts,
                            species,
                            confidence: 0.93,
                            sensor_id: 'garden-mic',
                            source_name: 'Garden Mic',
                            birdnet_id: 11,
                            matched_visual_event_id: null
                        }],
                        total: 1,
                        limit: 25,
                        offset: 0
                    }
                });
            }
            if (url.pathname === '/api/audio/summary') {
                return route.fulfill({
                    json: {
                        window_start: `${start}T00:00:00Z`,
                        window_end: `${end}T23:59:59Z`,
                        total: 1,
                        species_count: 1,
                        source_count: 1,
                        top_species: [{ species, scientific_name: species, count: 1, avg_confidence: 0.93, max_confidence: 0.93, first_heard: ts, last_heard: ts }],
                        daily_counts: [{ date: start, count: 1 }],
                        hourly_counts: [{ hour: 8, count: 1 }],
                        sources: [{ source_name: 'Garden Mic', count: 1, last_heard: ts }]
                    }
                });
            }
            return route.fulfill({
                json: {
                    window_start: `${start}T00:00:00Z`,
                    window_end: `${end}T23:59:59Z`,
                    total_count: 1,
                    max_cell_count: 1,
                    cells: [{ day_of_week: 1, hour: 8, count: 1 }]
                }
            });
        }
        return route.fallback();
    });

    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto('/audio');
    const windowBar = page.locator('[data-audio-window-bar]');
    await expect(windowBar.getByRole('button', { name: 'Custom' })).toBeVisible(READY);

    await windowBar.getByRole('button', { name: 'Custom' }).click();
    const startInput = page.locator('[data-audio-custom-start]');
    const endInput = page.locator('[data-audio-custom-end]');
    await expect(startInput).toBeVisible();
    await expect(endInput).toBeVisible();
    await expect(page.locator('[data-audio-history-table]')).toContainText('Eurasian Wren', READY);
    expect(requests.every((r) => r.days === null)).toBe(true);
    expect(new Set(requests.map((r) => r.path))).toEqual(new Set(['/api/audio/history', '/api/audio/summary', '/api/audio/activity-heatmap']));

    // Switching custom dates supersedes slower reads from the old custom range.
    holdSlowRange = true;
    await startInput.fill('2026-10-01');
    await endInput.fill('2026-10-05');
    await expect.poll(() => slowRangeSeen).toBe(true);

    await endInput.fill('2026-10-12');
    await startInput.fill('2026-10-10');
    await expect(page.locator('[data-audio-history-table]')).toContainText('Common Blackbird', READY);
    releaseSlowRange();
    await page.waitForTimeout(150);
    await expect(page.locator('[data-audio-history-table]')).toContainText('Common Blackbird');
    await expect(page.locator('[data-audio-history-table]')).not.toContainText('Stale Slow Call');

    // Inverted range shows validation message and fires zero broken requests.
    const countBeforeInvalid = requests.length;
    await startInput.fill('2026-10-20');
    await expect(page.locator('[data-audio-custom-hint]')).toContainText('Choose a start date on or before the end date.');
    await page.waitForTimeout(100);
    expect(requests.length).toBe(countBeforeInvalid);

    // Mobile width renders custom inputs without sideways overflow.
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator('[data-audio-window-select]')).toHaveValue('custom');
    await expect(startInput).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});
