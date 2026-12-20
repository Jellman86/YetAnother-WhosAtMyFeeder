import { test, expect } from '@playwright/test';

const HEALTH_READING = { generated_at: new Date().toISOString(), health: { status: 'ok' }, connections: null, measured_problems: [] };

test('owners reach Health from Notifications and generate a fresh system snapshot only when they ask', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', error => pageErrors.push(error.message));
    let pending = 1;
    let denied = false;
    let snapshotReads = 0;
    const workspaceReads: string[] = [];
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const path = new URL(route.request().url()).pathname;
        if (path.endsWith('/diagnostics/workspace')) workspaceReads.push(path);
        if (path.endsWith('/diagnostics/health')) return route.fulfill({ json: HEALTH_READING });
        if (path.endsWith('/diagnostics/captures/recent')) return route.fulfill({ json: { generated_at: new Date().toISOString(), items: [] } });
        if (path.endsWith('/diagnostics/snapshot')) {
            expect(route.request().headers().authorization).toBe('Bearer fixture-owner-session');
            snapshotReads++;
            if (denied) return route.fulfill({ status: 503, json: { detail: 'Diagnostics temporarily unavailable' } });
            return route.fulfill({ json: {
                schema_version: 'support-snapshot-v1',
                generated_at: '2026-12-20T09:41:07Z',
                app_version: '2.20.0-fixture',
                health: { status: 'ok', video_classifier: { pending, active: 0 } },
                connections: null,
                measured_problems: [],
                recent_captures: []
            } });
        }
        if (path.endsWith('/jobs')) return route.fulfill({ json: { items: [], captured_at: new Date().toISOString() } });
        if (path.endsWith('/system-telemetry/history')) return route.fulfill({ json: { points: [], accelerators: [], processes: [], host: { memory_total_bytes: 1024, cpu_count: 1 }, window_seconds: 1800 } });
        if (path.endsWith('/detections')) return route.fulfill({ json: [] });
        return route.fulfill({ json: {} });
    });
    await page.goto('/browser-tests/support.html');
    await page.getByRole('link', { name: 'Open Health', exact: true }).click();
    await expect(page.getByLabel('Current route')).toHaveText('/system-health');
    const panel = page.locator('[data-health-snapshot]');
    await expect(panel).toBeVisible();
    // Opening the page and the section reads nothing; the snapshot is built only on request.
    await panel.locator('[data-health-snapshot-disclosure] > summary').click();
    await expect(panel.locator('[data-health-snapshot-empty]')).toHaveText('No snapshot yet. Nothing is read until you generate one.');
    expect(snapshotReads).toBe(0);

    await panel.getByRole('button', { name: 'Generate fresh snapshot' }).click();
    await expect(panel.locator('[data-health-snapshot-generated]')).toContainText('by YA-WAMF 2.20.0-fixture');
    await expect(panel.getByRole('region', { name: 'Snapshot JSON' })).toContainText('"pending"');
    expect(snapshotReads).toBe(1);

    pending = 31;
    await panel.getByRole('button', { name: 'Generate fresh snapshot' }).click();
    await expect.poll(() => snapshotReads).toBe(2);
    await expect(panel.getByRole('region', { name: 'Snapshot JSON' })).toContainText('31');
    const download = page.waitForEvent('download');
    await panel.getByRole('button', { name: 'Download JSON' }).click();
    const saved = await download;
    expect(saved.suggestedFilename()).toBe('yawamf-system-snapshot-2026-12-20-09-41-07.json');
    const stream = await saved.createReadStream();
    let body = '';
    if (stream) for await (const chunk of stream) body += chunk.toString();
    expect(JSON.parse(body)).toMatchObject({ app_version: '2.20.0-fixture', health: { video_classifier: { pending: 31 } } });

    // A refused read says so and keeps the snapshot already generated, marked as older.
    denied = true;
    await panel.getByRole('button', { name: 'Generate fresh snapshot' }).click();
    await expect(panel.locator('[data-health-snapshot-failed]')).toContainText('The snapshot could not be generated.');
    await expect(panel.getByRole('button', { name: 'Download JSON' })).toBeEnabled();
    expect(workspaceReads).toEqual([]);
    expect(pageErrors).toEqual([]);
});

test('a browser that refuses the clipboard is told to download the snapshot instead', async ({ page }) => {
    await page.addInitScript(() => {
        Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: () => Promise.reject(new DOMException('Denied', 'NotAllowedError')) } });
    });
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const path = new URL(route.request().url()).pathname;
        if (path.endsWith('/diagnostics/health')) return route.fulfill({ json: HEALTH_READING });
        if (path.endsWith('/diagnostics/snapshot')) return route.fulfill({ json: {
            generated_at: '2026-12-20T09:41:07Z', app_version: 'fixture', health: {}, connections: null, measured_problems: [], recent_captures: []
        } });
        if (path.endsWith('/diagnostics/captures/recent')) return route.fulfill({ json: { generated_at: new Date().toISOString(), items: [] } });
        if (path.endsWith('/system-telemetry/history')) return route.fulfill({ json: { points: [], accelerators: [], processes: [], host: { memory_total_bytes: 1024, cpu_count: 1 }, window_seconds: 1800 } });
        return route.fulfill({ json: { items: [] } });
    });
    await page.goto('/browser-tests/support.html');
    await page.getByRole('link', { name: 'Open Health', exact: true }).click();
    const panel = page.locator('[data-health-snapshot]');
    await panel.locator('[data-health-snapshot-disclosure] > summary').click();
    await panel.getByRole('button', { name: 'Generate fresh snapshot' }).click();
    await panel.getByRole('button', { name: 'Copy JSON' }).click();
    await expect(panel.locator('[data-health-snapshot-copy-status]')).toHaveText('The browser did not allow copying. Download the file instead, or select the text below and copy it.');
    await expect(panel.getByRole('button', { name: 'Download JSON' })).toBeVisible();
});

test('guests cannot follow the owner support shortcut', async ({ page }) => {
    await page.route(url => url.pathname.startsWith('/api/'), route => route.fulfill({ json: { items: [] } }));
    await page.goto('/browser-tests/support.html');
    await expect(page.getByRole('link', { name: 'Open Health', exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Become guest' }).click();
    await expect(page.getByRole('link', { name: 'Open Health', exact: true })).toHaveCount(0);
});


for (const percent of [null, 0]) {
    test(`GPU measurement ${percent === null ? 'unavailable' : 'idle'} keeps the loaded provider honest`, async ({ page }) => {
        await page.route(url => url.pathname.startsWith('/api/'), async route => {
            const path = new URL(route.request().url()).pathname;
            if (path.endsWith('/system-telemetry/history')) return route.fulfill({ json: {
                points: [{ at: 10, cpu_percent: 25, app_cpu_percent: 8, other_cpu_percent: 17, accelerators: { gpu: percent } }],
                accelerators: [{ id: 'gpu', kind: 'gpu', label: 'Intel GPU', scope: 'app', unreadable: null }],
                processes: [{ pid: 123, role: 'video_worker', label: 'video-0', cpu_percent: 8, rss_bytes: 1024, accelerator: { kind: 'gpu', label: 'Intel GPU' } }],
                host: { memory_total_bytes: 4096, cpu_count: 4 }, window_seconds: 1800
            } });
            if (path.endsWith('/diagnostics/health')) return route.fulfill({ json: HEALTH_READING });
            return route.fulfill({ json: { items: [] } });
        });
        await page.goto('/browser-tests/support.html');
        await page.getByRole('link', { name: 'Open Health', exact: true }).click();
        const now = page.locator('[data-system-health-now]');
        // This reading carries no memory figure, so the memory reading says so in words as well.
        await expect(now.locator('div', { hasText: 'This app in memory' }).getByText('Not measured', { exact: true })).toBeVisible();
        if (percent === null) {
            await expect(now.locator('div', { hasText: 'Intel GPU now' }).getByText('Not measured', { exact: true })).toBeVisible();
            await expect(now.locator('[data-system-health-measurement-gap]')).toContainText('does not establish a CPU fallback');
        } else {
            await expect(now.getByText('0.0%', { exact: true })).toBeVisible();
            await expect(now.locator('[data-system-health-measurement-gap]')).toHaveCount(0);
        }
    });
}

test('Health says an empty list in one plain sentence and lists every sample it read', async ({ page }) => {
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const path = new URL(route.request().url()).pathname;
        if (path.endsWith('/system-telemetry/history')) return route.fulfill({ json: {
            // One sample, just after start-up: the table may show only it, whatever times the axis names.
            points: [{ at: 1_790_000_000, cpu_percent: 25, app_cpu_percent: 8, other_cpu_percent: 17, accelerators: { gpu: null } }],
            accelerators: [{ id: 'gpu', kind: 'gpu', label: 'Intel GPU', scope: 'app', unreadable: null }],
            processes: [], host: { memory_total_bytes: 4096, cpu_count: 4 }, window_seconds: 1800
        } });
        if (path.endsWith('/diagnostics/health')) return route.fulfill({ json: HEALTH_READING });
        if (path.endsWith('/diagnostics/captures/recent')) return route.fulfill({ json: { generated_at: new Date().toISOString(), items: [] } });
        return route.fulfill({ json: { items: [] } });
    });
    await page.goto('/browser-tests/support.html');
    await page.getByRole('link', { name: 'Open Health', exact: true }).click();

    const captures = page.locator('[data-health-recent-captures]');
    const empty = captures.locator('[data-read-state="empty"]');
    await expect(empty).toHaveText('No captures yet. Each new bird or Garden capture is listed here with its log.');
    // Inside a panel the state is a line of text, not a box within the card, and has no filler heading.
    await expect(empty).toHaveCSS('border-top-width', '0px');
    await expect(empty).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
    await expect(captures.getByText('Nothing here yet')).toHaveCount(0);

    // Figures are lining and tabular everywhere, also where a utility such as tabular-nums sets its own
    // spacing: the display face's old-style figures read "o8:oo" and "1oo%".
    const cpuNow = page.locator('[data-system-health-now] dd').first();
    await expect(cpuNow).toHaveCSS('font-variant-numeric', 'lining-nums tabular-nums');
    await expect(page.locator('[data-system-health]').locator('p').first()).toHaveCSS('font-variant-numeric', 'lining-nums tabular-nums');

    await page.getByText('Show the data as a table').click();
    const rows = page.locator('[data-system-health] figure table tbody tr');
    await expect(rows).toHaveCount(1);
    // The first cell names the row (its time), so the figures follow it as data cells.
    await expect(rows.first().locator('th[scope="row"]')).toHaveCount(1);
    await expect(rows.first().locator('td').nth(0)).toHaveText('25.0%');
    await expect(rows.first().locator('td').nth(1)).toHaveText('Not measured');
});

test('Health renders GPU readings and an isolated 0% dot even when CPU counters are unmeasured (#1088)', async ({ page }) => {
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const path = new URL(route.request().url()).pathname;
        if (path.endsWith('/system-telemetry/history')) return route.fulfill({ json: {
            points: [{ at: 1_790_000_000, cpu_percent: null, app_cpu_percent: null, other_cpu_percent: null, accelerators: { gpu: 0 } }],
            accelerators: [{ id: 'gpu', kind: 'gpu', label: 'Intel GPU', scope: 'app', unreadable: null }],
            processes: [], host: { memory_total_bytes: 4096, cpu_count: 4 }, window_seconds: 1800
        } });
        if (path.endsWith('/diagnostics/health')) return route.fulfill({ json: HEALTH_READING });
        return route.fulfill({ json: { items: [] } });
    });
    await page.goto('/browser-tests/support.html');
    await page.getByRole('link', { name: 'Open Health', exact: true }).click();

    await expect(page.locator('[data-system-health-chart]')).toBeVisible();
    await expect(page.locator('[data-system-health-point="gpu"]')).toHaveCount(1);
    await expect(page.locator('[data-system-health-legend]')).toContainText('Intel GPU');
    await expect(page.locator('[data-system-health-cpu-unmeasured]')).toBeVisible();

    await page.getByText('Show the data as a table').click();
    const row = page.locator('[data-system-health] figure table tbody tr').first();
    await expect(row.locator('td').nth(0)).toHaveText('Not measured');
    await expect(row.locator('td').nth(1)).toHaveText('0.0%');
});

test('Health keeps legend, table, and unreadable accelerator notes visible when all samples are null (#1088)', async ({ page }) => {
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const path = new URL(route.request().url()).pathname;
        if (path.endsWith('/system-telemetry/history')) return route.fulfill({ json: {
            points: [{ at: 1_790_000_000, cpu_percent: null, app_cpu_percent: null, other_cpu_percent: null, accelerators: { gpu: null } }],
            accelerators: [
                { id: 'gpu', kind: 'gpu', label: 'Intel GPU', scope: 'app', unreadable: null },
                { id: 'nvidia-0', kind: 'gpu', label: 'NVIDIA GPU', scope: 'device', unreadable: 'nvidia_no_counter' }
            ],
            processes: [], host: { memory_total_bytes: 4096, cpu_count: 4 }, window_seconds: 1800
        } });
        if (path.endsWith('/diagnostics/health')) return route.fulfill({ json: HEALTH_READING });
        return route.fulfill({ json: { items: [] } });
    });
    await page.goto('/browser-tests/support.html');
    await page.getByRole('link', { name: 'Open Health', exact: true }).click();

    await expect(page.locator('[data-system-health-legend]')).toContainText('Intel GPU');
    await expect(page.locator('[data-system-health-unreadable="nvidia-0"]')).toContainText('NVIDIA GPU');
    await page.getByText('Show the data as a table').click();
    const row = page.locator('[data-system-health] figure table tbody tr').first();
    await expect(row.locator('td').nth(0)).toHaveText('Not measured');
    await expect(row.locator('td').nth(1)).toHaveText('Not measured');
});
