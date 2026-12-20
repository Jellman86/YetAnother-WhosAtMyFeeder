import { expect, test, type Page } from '@playwright/test';
import { HEALTHY_CONNECTIONS, replayFeeder } from './accessibility-mock';

/**
 * The banner above every page and the entry in Notifications describe one analysis queue, so they
 * say the same depth and the same progress (#1328). The banner used to say "Queue depth not
 * reported", with no bar, beside an entry reading "Pending: 23 • Active: 1, 411 / 435".
 */

interface ServerState {
    pending: number;
    active: number;
    paused?: boolean;
    /** Waiting in the database, behind the queue in memory. */
    waiting?: number;
    /** An import of missed visits running at the same time. */
    importing?: boolean;
}

const CLIP = '1797756394.619225-z3s4jw';
let revision = 0;

/** The status as the live server sent it while new visits queued for automatic analysis. */
function statusFor({ pending, active, paused = false, waiting = 0, importing = false }: ServerState): Record<string, unknown> {
    const now = new Date().toISOString();
    revision += 1;
    const clips = Array.from({ length: active + pending }, (_, index) => ({
        id: `video:${index === 0 ? CLIP : `clip-${index}`}`, event_id: index === 0 ? CLIP : `clip-${index}`, kind: 'auto_video', source: 'live',
        status: index < active ? 'running' : 'queued', phase: index < active ? 'analyzing' : 'waiting', current: 0, total: 30,
        unit: 'frames', route: null, created_at: now, updated_at: now, finished_at: null, error: null, visibility: 'routine'
    }));
    const imports = importing ? [{
        id: 'backfill:detections:one', event_id: null, kind: 'backfill', source: 'owner', status: 'running', phase: 'processing',
        current: 40, total: 100, unit: 'detections', route: null, created_at: now, updated_at: now, finished_at: null, error: null,
        visibility: 'prominent'
    }] : [];
    const lane = (kind: string, queued: number, running: number, backlog = 0) => ({
        kind, queued, running, completed: 0, failed: 0, durable_backlog: backlog, durable_backlog_counted_at: now, state: 'running'
    });
    return {
        revision,
        generated_at: now,
        startup_instance_id: 'fixture',
        version: 'unknown',
        overall: { state: 'ok', cause: 'ok', subsystem: null },
        subsystems: [],
        jobs_summary: {
            running: importing ? 1 : 0,
            queued: 0,
            progress: importing ? { current: 40, total: 100, unit: 'detections' } : null
        },
        jobs: {
            captured_at: now,
            items: [...imports, ...clips],
            lanes: [
                ...(clips.length > 0 || waiting > 0 ? [lane('auto_video', pending, active, waiting)] : []),
                ...(importing ? [lane('backfill', 0, 1)] : [])
            ]
        },
        analysis: {
            pending, active, circuit_open: paused, durable_backlog: waiting, durable_backlog_counted_at: now, queue_limit: 50, scan_limit: 200
        },
        model: { state: 'ok', cause: 'ready', revision: 'fixture' },
        connections: HEALTHY_CONNECTIONS,
        cameras: null,
        telemetry: null,
        diagnostics_revision: 0,
        incident_revision: 'fixture',
        health_revision: 'fixture'
    };
}

async function openDashboard(page: Page, state: ServerState, overrides: Record<string, unknown> = {}): Promise<void> {
    await page.addInitScript(() => {
        const streams: FakeEventSource[] = [];
        class FakeEventSource extends EventTarget {
            onopen: ((event: Event) => void) | null = null;
            onmessage: ((event: MessageEvent) => void) | null = null;
            onerror: ((event: Event) => void) | null = null;
            readyState = 1;
            constructor() {
                super();
                streams.push(this);
                setTimeout(() => this.onopen?.(new Event('open')), 0);
            }
            close(): void { this.readyState = 2; }
        }
        Object.assign(window, {
            EventSource: FakeEventSource,
            emitStream: (payload: unknown) => {
                const open = streams.filter((stream) => stream.readyState === 1 && stream.onmessage);
                for (const stream of open) stream.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
                return open.length;
            }
        });
    });
    await replayFeeder(page, 'light', {
        '/api/status': statusFor(state),
        '/api/auth/stream-ticket': { ticket: 'fixture', expires_in_seconds: 60 },
        ...overrides
    });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Dashboard', level: 1 })).toBeVisible({ timeout: 15_000 });
}

async function emit(page: Page, payload: unknown): Promise<void> {
    await expect.poll(() => page.evaluate((sent) =>
        (Reflect.get(window, 'emitStream') as (value: unknown) => number)(sent), payload)).toBeGreaterThan(0);
}

const push = (page: Page, state: ServerState): Promise<void> => emit(page, { type: 'status', data: statusFor(state) });

const banner = (page: Page) => page.locator('[data-jobs-strip]');
const bar = (page: Page) => banner(page).getByRole('progressbar');

async function expectBanner(page: Page, expected: { headline: string; subline: string; progress: string | null; percent: number | null }): Promise<void> {
    await expect(banner(page).locator('[data-global-progress-headline]')).toHaveText(expected.headline, { timeout: 15_000 });
    await expect(banner(page).locator('[data-global-progress-subline]')).toHaveText(expected.subline);
    if (expected.progress === null) {
        await expect(bar(page)).toHaveCount(0);
    } else {
        await expect(bar(page)).toHaveAccessibleName(expected.progress);
        await expect(bar(page)).toHaveAttribute('aria-valuenow', String(expected.percent));
    }
}

/** The same page, without a reload: what the owner sees on pressing "See all work". */
async function batchEntry(page: Page) {
    await banner(page).getByRole('button', { name: 'See all work' }).click();
    return page.locator('[data-notification-row]').filter({ hasText: 'Batch analysis' });
}

test('the banner says the depth and the progress Notifications says', async ({ page }) => {
    await openDashboard(page, { pending: 5, active: 1 });
    await expectBanner(page, { headline: 'Batch analysis: running', subline: '1 running · 5 queued', progress: '0 of 6 captures checked', percent: 0 });

    await push(page, { pending: 2, active: 1 });
    await expectBanner(page, { headline: 'Batch analysis: running', subline: '1 running · 2 queued', progress: '3 of 6 captures checked', percent: 50 });
    await expect(banner(page)).not.toContainText('not reported');

    const entry = await batchEntry(page);
    await expect(entry).toHaveCount(1);
    await expect(entry).toContainText('Pending: 2 • Active: 1');
    await expect(entry).toContainText('3 / 6');
    await expect(entry).toContainText('50%');
});

test('frames arriving for the clip being analysed do not replace the queue in the banner', async ({ page }) => {
    await openDashboard(page, { pending: 3, active: 1 });
    await expectBanner(page, { headline: 'Batch analysis: running', subline: '1 running · 3 queued', progress: '0 of 4 captures checked', percent: 0 });

    // The page opened after this clip started, so nothing said it is part of the queue.
    await emit(page, { type: 'reclassification_progress', data: { event_id: CLIP, current_frame: 13, total_frames: 30, frame_score: 0.5, top_label: 'Robin' } });
    await push(page, { pending: 3, active: 1 });
    await expectBanner(page, { headline: 'Batch analysis: running', subline: '1 running · 3 queued', progress: '0 of 4 captures checked', percent: 0 });

    await emit(page, { type: 'reclassification_completed', data: { event_id: CLIP, results: [{ label: 'Robin', score: 0.9 }] } });
    await expect(await batchEntry(page)).toContainText('Pending: 3 • Active: 1');
});

test('work that waits, runs alone or is paused is said as it is', async ({ page }) => {
    await openDashboard(page, { pending: 4, active: 0 });
    await expectBanner(page, { headline: 'Batch analysis: queued', subline: '0 running · 4 queued', progress: '0 of 4 captures checked', percent: 0 });

    await push(page, { pending: 0, active: 1 });
    await expectBanner(page, { headline: 'Batch analysis: running', subline: '1 running · 0 queued', progress: '3 of 4 captures checked', percent: 75 });

    await push(page, { pending: 3, active: 0, paused: true });
    await expectBanner(page, {
        headline: 'Batch analysis: paused',
        subline: '0 running · 3 queued · Repeated failures paused the analysis',
        progress: '3 of 6 captures checked',
        percent: 50
    });
    const entry = await batchEntry(page);
    await expect(entry).toContainText('Pending: 3 • Active: 0');
    await expect(entry).toContainText('3 / 6');
});

test('beside an import, the counts are of both and neither bar is drawn over the other', async ({ page }) => {
    await openDashboard(page, { pending: 5, active: 1, importing: true });
    await expectBanner(page, { headline: '7 jobs: 2 running, 5 queued', subline: 'Batch analysis: 1 running · 5 queued', progress: null, percent: null });

    await banner(page).locator('[data-global-progress-headline]').click();
    const details = page.locator('#global-progress-details');
    await expect(details).toContainText('1 running · 5 queued');
    await expect(details).toContainText('0 of 6 captures checked');
    await expect(details).not.toContainText('not reported');

    await push(page, { pending: 0, active: 0, importing: true });
    await expectBanner(page, { headline: '1 job running', subline: 'Import of missed visits: processing work', progress: '40 of 100 captures checked', percent: 40 });
});

test('a batch that ends leaves the banner, and the next one starts its own count', async ({ page }) => {
    await openDashboard(page, { pending: 2, active: 1 });
    await push(page, { pending: 0, active: 0 });
    await expect(banner(page).locator('[data-global-progress-headline]')).toHaveCount(0);

    await push(page, { pending: 4, active: 1 });
    await expectBanner(page, { headline: 'Batch analysis: running', subline: '1 running · 4 queued', progress: '0 of 5 captures checked', percent: 0 });
    const entry = await batchEntry(page);
    await expect(entry).toContainText('Pending: 4 • Active: 1');
    await expect(entry).toContainText('0 / 5');
});

test('work still in the database is counted as waiting in both places, with no bar over an unknown total', async ({ page }) => {
    await openDashboard(page, { pending: 3, active: 1, waiting: 17 });
    await expectBanner(page, { headline: '1 running · 3 queued · 17 waiting to enter the queue', subline: 'Batch analysis', progress: null, percent: null });
    const entry = await batchEntry(page);
    await expect(entry).toContainText('Pending: 3 • Active: 1 • 17 waiting to enter the queue');
    await expect(entry).not.toContainText('%');
});

test('a visitor sees no background work', async ({ page }) => {
    await openDashboard(page, { pending: 5, active: 1 }, {
        '/api/auth/status': { auth_required: true, public_access_enabled: true, is_authenticated: false, needs_initial_setup: false }
    });
    await emit(page, { type: 'status', data: statusFor({ pending: 5, active: 1 }) });
    await expect(banner(page)).toHaveCount(0);
    // Notifications asks a visitor to sign in, and says nothing of the work there either.
    await page.goto('/notifications');
    await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible({ timeout: 15_000 });
    await expect(page.locator('body')).not.toContainText('Batch analysis');
});
