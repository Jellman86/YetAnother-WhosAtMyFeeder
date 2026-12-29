import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page, type Request } from '@playwright/test';
import { HEALTHY_CONNECTIONS, replayFeeder, settled, type Theme } from './accessibility-mock';

/**
 * Health reads what is measured now from the server, never a history kept in the browser: the
 * problems open now (counted the same in the sidebar), the newest capture logs, and a system
 * snapshot built only when the owner asks for one. The retired workspace is never read.
 */

const READY = { timeout: 15_000 };

const DISK_FULL = {
    id: 'disk_pressure', component: 'storage', severity: 'error', title: 'The data disk is nearly full',
    summary: 'Only 2% of the data disk is free.', action_hint: 'Free space on the disk that holds /data.'
};

function reading(problems: unknown[] = []): Record<string, unknown> {
    return { generated_at: new Date().toISOString(), health: { status: 'ok' }, connections: HEALTHY_CONNECTIONS, measured_problems: problems };
}

const ago = (minutes: number): string => new Date(Date.now() - minutes * 60_000).toISOString();

const CAPTURES = [
    { capture_kind: 'bird', capture_id: 'evt-bird-1', camera: 'feeder', observed_at: ago(3), outcome: 'identified', display_name: 'Dunnock', has_recorded_steps: true, recorded_steps_count: 7, has_issues: false },
    { capture_kind: 'garden', capture_id: 'a'.repeat(32), camera: 'lawn', observed_at: ago(9), outcome: 'pending', display_name: 'Red Fox', has_recorded_steps: true, recorded_steps_count: 4, has_issues: true },
    { capture_kind: 'bird', capture_id: 'evt-bird-2', camera: 'feeder', observed_at: ago(40), outcome: 'unknown_bird', display_name: null, has_recorded_steps: false, recorded_steps_count: 0, has_issues: false }
];

function captureLog(kind: string, id: string): Record<string, unknown> {
    return {
        schema_version: '1', generated_at: ago(0), app_version: 'fixture', capture_kind: kind, capture_id: id,
        trace_source: 'recorded', trace_truncated: false,
        summary: { camera: 'feeder', observed_at: ago(3), outcome: 'saved', display_name: 'Dunnock', scientific_name: 'Prunella modularis', score: 0.91, decision_reason: 'above_threshold' },
        steps: [{ id: 'trigger', timestamp: ago(3), title: 'Frigate sent the event', status: 'info', stage: 'trigger', data: {} }],
        evidence: {}
    };
}

interface Reads {
    workspace: string[];
    snapshot: number;
    captureLists: string[];
    captureLogs: string[];
}

async function openHealth(
    page: Page,
    options: { theme?: Theme; problems?: unknown[]; guest?: boolean; garden?: boolean; captures?: unknown[]; viewport?: { width: number; height: number } } = {}
): Promise<Reads> {
    const reads: Reads = { workspace: [], snapshot: 0, captureLists: [], captureLogs: [] };
    const health = reading(options.problems ?? []);
    const captureList = options.captures ?? CAPTURES;
    const gardenEnabled = options.garden ?? true;
    const authStatus = options.guest
        ? { auth_required: true, public_access_enabled: true, is_authenticated: false, needs_initial_setup: false, garden_animals_enabled: gardenEnabled }
        : gardenEnabled
            ? undefined
            : { auth_required: false, public_access_enabled: false, is_authenticated: false, needs_initial_setup: false, garden_animals_enabled: false };
    const overrides: Record<string, unknown> = { '/api/diagnostics/health': health };
    if (authStatus) overrides['/api/auth/status'] = authStatus;
    if (!gardenEnabled) {
        overrides['/api/settings'] = {
            cameras: ['feeder', 'birdtable'],
            garden_cameras: [],
            beta_garden_animals: false,
            birdnet_enabled: true,
            auth_enabled: false
        };
    }
    await replayFeeder(page, options.theme ?? 'light', overrides);
    page.on('request', (request: Request) => {
        const path = new URL(request.url()).pathname;
        if (path === '/api/diagnostics/workspace' || path.startsWith('/api/diagnostics/workspace/') || path.startsWith('/api/diagnostics/dismissals')) {
            reads.workspace.push(path);
        }
    });
    // Registered after the replay, so these answer first.
    await page.route((url) => url.pathname === '/api/diagnostics/captures/recent', (route) => {
        const url = new URL(route.request().url());
        reads.captureLists.push(url.search);
        const kind = url.searchParams.get('kind');
        return route.fulfill({ json: { generated_at: ago(0), items: captureList.filter((item) => !kind || (item as { capture_kind: string }).capture_kind === kind) } });
    });
    await page.route((url) => /^\/api\/diagnostics\/captures\/(bird|garden)\//.test(url.pathname), (route) => {
        const path = new URL(route.request().url()).pathname;
        reads.captureLogs.push(path);
        const [, , , , kind, id] = path.split('/');
        return route.fulfill({ json: captureLog(kind, decodeURIComponent(id)) });
    });
    await page.route((url) => url.pathname === '/api/diagnostics/snapshot', (route) => {
        reads.snapshot += 1;
        return route.fulfill({ json: { generated_at: ago(0), app_version: 'fixture', health: {}, connections: HEALTHY_CONNECTIONS, measured_problems: [], recent_captures: captureList } });
    });
    await page.setViewportSize(options.viewport ?? { width: 1440, height: 900 });
    await page.goto('/system-health');
    return reads;
}

test('a problem measured now is listed on Health with what to do, and the sidebar counts the same', async ({ page }) => {
    await openHealth(page, { problems: [DISK_FULL] });
    const item = page.locator('[data-health-measured-problem="disk_pressure"]');
    await expect(item).toContainText('The data disk is nearly full', READY);
    await expect(item.locator('[data-health-problem-action]')).toHaveText('What to do: Free space on the disk that holds /data.');
    await expect(page.locator('[data-health-problems] > li')).toHaveCount(1);
    await expect(page.locator('[data-sidebar-status-link]')).toHaveAccessibleName('Health: 1 issue needs attention');
});

test('the capture logs list the newest captures, filter by kind and open a log, which Escape closes alone', async ({ page }) => {
    const reads = await openHealth(page);
    const list = page.locator('[data-health-captures-list]');
    await expect(list.locator('[data-health-capture]')).toHaveCount(3, READY);
    expect(reads.captureLists[0]).toBe('?limit=25');
    // Each row says its kind, how its log was kept, and whether a step failed or was held back, in words.
    const garden = list.locator('[data-health-capture="garden"]');
    await expect(garden.locator('[data-health-capture-kind]')).toHaveText('Garden');
    await expect(garden).toContainText('Waiting for your call');
    await expect(garden.locator('[data-health-capture-issue]')).toHaveText('A step failed or fell back');
    await expect(garden.locator('[data-health-capture-trace="recorded"]')).toHaveText('4 steps recorded');
    const unknown = list.locator('[data-health-capture-id="evt-bird-2"]');
    await expect(unknown).toContainText('Unknown bird');
    await expect(unknown.locator('[data-health-capture-trace="reconstructed"]')).toHaveText('Reconstructed from what was saved');

    await page.locator('[data-health-captures-filter="garden"]').click();
    await expect(list.locator('[data-health-capture]')).toHaveCount(1);
    await expect(list.locator('[data-health-capture]')).toHaveAttribute('data-health-capture', 'garden');
    expect(reads.captureLists.at(-1)).toBe('?limit=25&kind=garden');
    await page.locator('[data-health-captures-filter="bird"]').click();
    await expect(list.locator('[data-health-capture="bird"]')).toHaveCount(2);
    await expect(list.locator('[data-health-capture="garden"]')).toHaveCount(0);

    expect(reads.captureLogs).toEqual([]);
    const open = list.locator('[data-health-capture-id="evt-bird-1"] [data-health-capture-open]');
    // Its name is the row's own words, after what pressing it does.
    await expect(open).toHaveAccessibleName(/^Open the diagnostic log: Bird Dunnock feeder Named /);
    await open.focus();
    await page.keyboard.press('Enter');
    const dialog = page.locator('[data-capture-diagnostic-modal]');
    await expect(dialog).toHaveAccessibleName('Capture diagnostic log');
    await expect(dialog.locator('[data-diagnostic-step]')).toHaveCount(1);
    expect(reads.captureLogs).toEqual(['/api/diagnostics/captures/bird/evt-bird-1']);
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(page).toHaveURL(/\/system-health$/);
    await expect(open).toBeFocused();
});

test('the system snapshot is read only when the owner generates one', async ({ page }) => {
    const reads = await openHealth(page);
    const panel = page.locator('[data-health-snapshot]');
    await expect(panel).toBeVisible(READY);
    await settled(page);
    await panel.locator('[data-health-snapshot-disclosure] > summary').click();
    await expect(panel.locator('[data-health-snapshot-empty]')).toBeVisible();
    expect(reads.snapshot).toBe(0);
    await panel.getByRole('button', { name: 'Generate fresh snapshot' }).click();
    await expect(panel.getByRole('region', { name: 'Snapshot JSON' })).toContainText('recent_captures');
    await expect(panel.getByRole('button', { name: 'Copy JSON' })).toBeVisible();
    await expect(panel.getByRole('button', { name: 'Download JSON' })).toBeVisible();
    expect(reads.snapshot).toBe(1);
});

test('diagnostics an older version saved in this browser are offered for download and removal, never read into the page', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('yawamf_job_diagnostics_v1', JSON.stringify({ bundles: [{ id: 'old' }], groups: [] })));
    await openHealth(page);
    const legacy = page.locator('[data-health-legacy-diagnostics]');
    await expect(legacy).toBeVisible(READY);
    const download = page.waitForEvent('download');
    await legacy.getByRole('button', { name: 'Download saved diagnostics' }).click();
    expect((await download).suggestedFilename()).toMatch(/^yawamf-saved-diagnostics-\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}\.json$/);
    // Removing it is said to be final, and asked first.
    await legacy.getByRole('button', { name: 'Remove from this browser' }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Remove saved diagnostics' }).click();
    await expect(legacy).toHaveCount(0);
    expect(await page.evaluate(() => localStorage.getItem('yawamf_job_diagnostics_v1'))).toBeNull();
});

test('a guest who opens Health is asked to sign in, and nothing of it is read', async ({ page }) => {
    const reads = await openHealth(page, { guest: true });
    // Health is the owner's: a guest who opens its address is asked to sign in, and nothing of it is read.
    await expect(page.getByRole('heading', { level: 1, name: 'Sign in' })).toBeVisible(READY);
    await settled(page);
    await expect(page.locator('[data-health-status]')).toHaveCount(0);
    await expect(page.locator('[data-health-recent-captures]')).toHaveCount(0);
    expect(reads.captureLists).toEqual([]);
    expect(reads.snapshot).toBe(0);
});

test('no page reads the retired diagnostics workspace or its dismissals', async ({ page }) => {
    const reads = await openHealth(page, { problems: [DISK_FULL] });
    await expect(page.locator('[data-health-status]')).toBeVisible(READY);
    await settled(page);
    for (const path of ['/', '/events', '/notifications', '/settings', '/system-health']) {
        await page.goto(path);
        await settled(page);
    }
    expect(reads.workspace).toEqual([]);
    expect(await page.evaluate(() => localStorage.getItem('yawamf_job_diagnostics_v1'))).toBeNull();
});

for (const width of [320, 390] as const) {
    test(`recent capture logs with an issue chip and reconstructed note wrap inside the card at ${width} px`, async ({ page }) => {
        await openHealth(page, {
            theme: 'dark',
            viewport: { width, height: 844 },
            captures: [
                {
                    capture_kind: 'garden',
                    capture_id: 'b'.repeat(32),
                    camera: 'greenhousecam',
                    observed_at: ago(5),
                    outcome: 'dismissed',
                    display_name: 'animal',
                    has_recorded_steps: false,
                    recorded_steps_count: 0,
                    has_issues: true
                }
            ]
        });
        const panel = page.locator('[data-health-recent-captures]');
        await expect(panel.locator('[data-health-capture-issue]')).toBeVisible(READY);
        await settled(page);

        const overflow = await page.evaluate(() => {
            const card = document.querySelector('[data-health-recent-captures]');
            const button = document.querySelector('[data-health-capture-open]');
            const issue = document.querySelector('[data-health-capture-issue]');
            const trace = document.querySelector('[data-health-capture-trace]');
            if (!card || !button || !issue || !trace) return null;
            const cardRect = card.getBoundingClientRect();
            return {
                pageOverflow: Math.ceil(document.documentElement.scrollWidth - window.innerWidth),
                buttonOverflow: Math.ceil(button.getBoundingClientRect().right - cardRect.right),
                issueOverflow: Math.ceil(issue.getBoundingClientRect().right - cardRect.right),
                traceOverflow: Math.ceil(trace.getBoundingClientRect().right - cardRect.right)
            };
        });
        expect(overflow).toEqual({
            pageOverflow: 0,
            buttonOverflow: expect.any(Number),
            issueOverflow: expect.any(Number),
            traceOverflow: expect.any(Number)
        });
        expect(overflow!.buttonOverflow, 'row button right edge inside card').toBeLessThanOrEqual(0);
        expect(overflow!.issueOverflow, 'issue chip right edge inside card').toBeLessThanOrEqual(0);
        expect(overflow!.traceOverflow, 'trace label right edge inside card').toBeLessThanOrEqual(0);
    });
}

for (const theme of ['light', 'dark'] as const) {
    test(`Health with a problem open and capture logs listed passes axe in the ${theme} theme`, async ({ page }) => {
        await openHealth(page, { theme, problems: [DISK_FULL] });
        await expect(page.locator('[data-health-captures-list]')).toBeVisible(READY);
        await settled(page);
        const results = await new AxeBuilder({ page }).include('main').analyze();
        expect(results.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.target.join(' ')).join(', ')}`)).toEqual([]);
    });
}

test('when Garden is disabled, Health hides the capture kind filter and shows bird-only logs and empty copy', async ({ page }) => {
    const reads = await openHealth(page, { garden: false });
    const panel = page.locator('[data-health-recent-captures]');
    const list = panel.locator('[data-health-captures-list]');
    await expect(list.locator('[data-health-capture]')).toHaveCount(2, READY);
    await expect(panel.locator('[data-health-captures-filter]')).toHaveCount(0);
    await expect(panel.getByText('Captures shown')).toHaveCount(0);
    await expect(list.locator('[data-health-capture="garden"]')).toHaveCount(0);
    expect(reads.captureLists[0]).toBe('?limit=25&kind=bird');

    const emptyReads = await openHealth(page, { garden: false, captures: [] });
    const empty = page.locator('[data-health-captures-empty]');
    await expect(empty).toBeVisible(READY);
    await expect(empty).toContainText('No bird captures yet');
    await expect(empty).not.toContainText('Garden');
    await expect(page.locator('[data-health-captures-filter]')).toHaveCount(0);
    expect(emptyReads.captureLists[0]).toBe('?limit=25&kind=bird');
});

test('disabling Garden while Health is open hides the filter and reloads bird-only captures once', async ({ page }) => {
    let releaseSettings!: () => void;
    const settingsGate = new Promise<void>((resolve) => {
        releaseSettings = resolve;
    });
    const reads: string[] = [];

    // Auth status initially reports Garden enabled; /api/settings settles later with Garden turned off.
    await replayFeeder(page, 'light', { '/api/diagnostics/health': reading() });
    await page.route((url) => url.pathname === '/api/settings', async (route) => {
        await settingsGate;
        return route.fulfill({
            json: {
                cameras: ['feeder', 'birdtable'],
                garden_cameras: [],
                beta_garden_animals: false,
                birdnet_enabled: true,
                auth_enabled: false
            }
        });
    });
    await page.route((url) => url.pathname === '/api/diagnostics/captures/recent', (route) => {
        const url = new URL(route.request().url());
        reads.push(url.search);
        const kind = url.searchParams.get('kind');
        return route.fulfill({
            json: {
                generated_at: ago(0),
                items: CAPTURES.filter((item) => !kind || item.capture_kind === kind)
            }
        });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/system-health');

    const panel = page.locator('[data-health-recent-captures]');
    const list = panel.locator('[data-health-captures-list]');
    await expect(list.locator('[data-health-capture]')).toHaveCount(3, READY);
    await panel.locator('[data-health-captures-filter="garden"]').click();
    await expect(list.locator('[data-health-capture="garden"]')).toHaveCount(1);
    expect(reads).toEqual(['?limit=25', '?limit=25&kind=garden']);

    // Settings settles with Garden disabled while Health is still mounted on the Garden tab.
    releaseSettings();
    await expect(panel.locator('[data-health-captures-filter]')).toHaveCount(0, READY);
    await expect(list.locator('[data-health-capture="bird"]')).toHaveCount(2);
    await expect(list.locator('[data-health-capture="garden"]')).toHaveCount(0);
    await settled(page);
    expect(reads).toEqual(['?limit=25', '?limit=25&kind=garden', '?limit=25&kind=bird']);
});
