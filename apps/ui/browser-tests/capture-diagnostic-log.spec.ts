import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page, type Route } from '@playwright/test';
import recording from './fixtures/accessibility-api.json' with { type: 'json' };
import { replayFeeder, settled } from './accessibility-mock';

/**
 * The owner's diagnostic log of one capture, over the bird record and over the Garden record. Nothing
 * is read before the button is pressed, Escape and Back close the log alone, and what the server
 * sent is shown as text.
 */
// Set DIAGNOSTIC_SHOTS to a directory to keep review screenshots outside the test output.
const environment = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const shots = environment.DIAGNOSTIC_SHOTS;

// A cold dev server compiles each route on its first request.
const FIRST_PAINT = { timeout: 60_000 };
test.describe.configure({ timeout: 120_000 });

const EVENT = '1794671895.363257-to87lz';
const GARDEN = ['a', 'b'].map((letter) => letter.repeat(32));
const RECORD = ((recording as { responses: Record<string, { json?: unknown }> }).responses['/api/events?limit=50&offset=0'].json as { frigate_event: string }[])
    .find((row) => row.frigate_event === EVENT);
const HOSTILE = '<img src=x onerror="window.__ran = true">';

function log(kind: 'bird' | 'garden', id: string, change: Record<string, unknown> = {}) {
    const step = (name: string, at: string, rest: Record<string, unknown>) => ({ id: name, timestamp: `2026-12-20T08:00:${at}Z`, title: name, status: 'ok', data: {}, ...rest });
    return {
        schema_version: '1', generated_at: '2026-12-20T08:05:00Z', app_version: '2.22.0', capture_kind: kind, capture_id: id,
        trace_source: 'hybrid', trace_truncated: false,
        summary: {
            camera: 'birdcam', observed_at: '2026-12-20T08:00:00Z', outcome: 'saved', display_name: 'Dunnock', scientific_name: 'Prunella modularis',
            score: 0.914, model_id: 'small_birds', provider: 'intel_gpu', source_kind: 'frigate_event', has_snapshot: true, has_clip: false, decision_reason: 'above_threshold'
        },
        steps: [
            step('Classified the crop', '01.400', { stage: 'classification', duration_ms: 42.3, summary: 'Dunnock, 91%', data: { label: 'Dunnock', score: 0.914, top: [{ label: 'Dunnock', score: 0.914 }] } }),
            step('Frigate sent the event', '00.000', { stage: 'trigger', status: 'info' }),
            step('No bird crop found', '00.600', { stage: 'crop', status: 'fallback', duration_ms: 3200, summary: HOSTILE }),
            step('Saved under its name', '01.500', { stage: 'policy', status: 'ok' }),
            step('Alert not sent', '01.600', { stage: 'notification', status: 'error', summary: 'Discord did not answer.' })
        ],
        evidence: { frigate: { id, label: 'bird', box: [1, 2, 3, 4] }, classification: { model: 'small_birds' }, kept_media: {} },
        ...change
    };
}

function gardenCapture(id: string) {
    return {
        id, camera: 'patio', frigate_label: 'cat', observed_at: '2026-12-20T08:00:00Z', status: 'confirmed', reviewed_at: null, snapshot_url: `/api/garden/${id}/snapshot`,
        crop_url: null, source_kind: 'frigate_event', motion_source: null, automatic_check: null, automatic_check_overridden: false, review_token: 'a'.repeat(64),
        owner_identification: null, identification: null
    };
}

interface Feeder { reads: string[]; answer: (route: Route, read: number) => Promise<void> }

async function openRecord(page: Page, kind: 'bird' | 'garden', options: { guest?: boolean; theme?: 'light' | 'dark' } = {}): Promise<Feeder> {
    const feeder: Feeder = {
        reads: [],
        answer: (route) => route.fulfill({ json: log(kind, decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop() ?? '')) })
    };
    await replayFeeder(page, options.theme ?? 'light', {}, (json, url) => {
        if (url.pathname === '/api/auth/status' && options.guest) return { ...(json as object), auth_required: true, is_authenticated: false, public_access_enabled: true };
        if (url.pathname === '/api/events' && url.searchParams.get('event_id') === EVENT) return [RECORD];
        return json;
    });
    const items = GARDEN.map(gardenCapture);
    await page.route((url) => url.pathname.startsWith('/api/garden/captures/'), (route) => route.fulfill({ json: items[0] }));
    await page.route((url) => url.pathname === '/api/garden/timeline', (route) => route.fulfill({ json: { items, total: items.length, limit: 200, offset: 0 } }));
    await page.route((url) => url.pathname.startsWith('/api/diagnostics/captures/'), (route) => {
        feeder.reads.push(new URL(route.request().url()).pathname);
        return feeder.answer(route, feeder.reads.length);
    });
    await page.goto(kind === 'bird' ? `/events?event=${encodeURIComponent(EVENT)}` : `/events?garden_capture=${GARDEN[0]}`);
    await expect(page.locator(UNDER[kind])).toBeVisible(FIRST_PAINT);
    return feeder;
}

const UNDER = { bird: '[data-detection-detail-modal]', garden: '[data-garden-capture-modal]' } as const;
const LOG = '[data-capture-diagnostic-modal]';
const TRIGGER = '[data-capture-diagnostic-trigger]';

for (const kind of ['bird', 'garden'] as const) {
    test(`the ${kind} record reads its log only when asked, and Escape closes the log alone`, async ({ page }) => {
        const feeder = await openRecord(page, kind);
        await settled(page);
        expect(feeder.reads).toEqual([]);
        const trigger = page.locator(TRIGGER);
        await expect(trigger).toHaveAccessibleName('Open the diagnostic log');
        await expect(page.locator(`${UNDER[kind]} [data-dialog-close]`)).toBeFocused();
        const size = await trigger.boundingBox();
        expect(Math.min(size?.width ?? 0, size?.height ?? 0)).toBeGreaterThanOrEqual(44);

        // Opened from the keyboard: WebKit gives a clicked button no focus to return to.
        await trigger.focus();
        await page.keyboard.press('Enter');
        const dialog = page.locator(LOG);
        await expect(dialog).toHaveAccessibleName('Capture diagnostic log');
        await expect(dialog.locator('[data-diagnostic-step]')).toHaveCount(5);
        expect(feeder.reads).toEqual([`/api/diagnostics/captures/${kind}/${kind === 'bird' ? EVENT : GARDEN[0]}`]);
        await expect.poll(() => dialog.evaluate((element) => element.contains(document.activeElement))).toBe(true);

        await page.keyboard.press('Escape');
        await expect(dialog).toHaveCount(0);
        await expect(page.locator(UNDER[kind])).toBeVisible();
        await expect(trigger).toBeFocused();
        // The record has its own Escape back.
        await page.keyboard.press('Escape');
        await expect(page.locator(UNDER[kind])).toHaveCount(0);
    });
}

test('Escape while the log is still being read, and Back, leave the record open', async ({ page }) => {
    const feeder = await openRecord(page, 'bird');
    feeder.answer = () => new Promise(() => {});
    await page.locator(TRIGGER).click();
    await expect(page.locator(`${LOG} [data-read-state="loading"]`)).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator(LOG)).toHaveCount(0);
    await expect(page.locator(UNDER.bird)).toBeVisible();

    await page.locator(TRIGGER).click();
    await expect(page.locator(LOG)).toBeVisible();
    await page.goBack();
    await expect(page.locator(LOG)).toHaveCount(0);
    await expect(page.locator(UNDER.bird)).toBeVisible();
});

test('the timeline is in order, says each outcome in words and shows step data on demand', async ({ page }) => {
    await openRecord(page, 'bird');
    await page.locator(TRIGGER).click();
    const steps = page.locator('[data-diagnostic-step]');
    await expect(steps.getByRole('heading')).toHaveText(['Frigate sent the event', 'No bird crop found', 'Classified the crop', 'Saved under its name', 'Alert not sent']);
    expect(await steps.locator('time').allInnerTexts()).toEqual(['+0.0\u00a0s 08:00:00', '+0.6\u00a0s 08:00:00', '+1.4\u00a0s 08:00:01', '+1.5\u00a0s 08:00:01', '+1.6\u00a0s 08:00:01']);
    await expect(steps.nth(1).locator('[data-status-chip="attention"]')).toHaveText('Fallback used');
    await expect(steps.nth(4).locator('[data-status-chip="fail"]')).toHaveText('Failed');
    await expect(steps.nth(2).locator('[data-diagnostic-duration]')).toContainText('42\u00a0ms');
    await steps.nth(2).locator('summary').click();
    await expect(steps.nth(2).locator('[data-highlighted-json]')).toBeVisible();
    // What the server sent is text, whatever it looks like.
    await expect(steps.nth(1)).toContainText(HOSTILE);
    expect(await page.evaluate(() => (window as unknown as { __ran?: boolean }).__ran)).toBeUndefined();
    expect(await page.locator(`${LOG} img`).count()).toBe(0);
});

test('tabs move with the arrow keys without moving the Garden record under them', async ({ page }) => {
    await openRecord(page, 'garden');
    const captureUnder = () => page.locator('[data-garden-capture-details] [data-record-identifier]').textContent();
    const before = await captureUnder();
    await page.locator(TRIGGER).click();
    const tabs = page.locator(LOG).getByRole('tab');
    await expect(tabs).toHaveCount(2);
    await tabs.first().focus();
    await page.keyboard.press('ArrowRight');
    await expect(tabs.nth(1)).toBeFocused();
    await expect(tabs.nth(1)).toHaveAttribute('aria-selected', 'true');
    const shown = await page.locator(`${LOG} [data-highlighted-json]`).textContent();
    expect(JSON.parse(shown ?? '')).toEqual(log('garden', GARDEN[0]));
    await page.keyboard.press('ArrowRight');
    await expect(tabs.first()).toBeFocused();
    await page.locator('[data-diagnostic-refresh]').focus();
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowLeft');
    expect(await captureUnder()).toBe(before);
});

test('Copy JSON and Download JSON icon buttons export the full log, and copy says so when refused', async ({ page }) => {
    await page.addInitScript(() => {
        const target = window as unknown as { __copied: string[]; __refuse: boolean };
        target.__copied = [];
        target.__refuse = false;
        Object.defineProperty(navigator, 'clipboard', {
            value: { writeText: async (text: string) => { if (target.__refuse) throw new DOMException('refused', 'NotAllowedError'); target.__copied.push(text); } }
        });
    });
    await openRecord(page, 'bird');
    await page.locator(TRIGGER).click();

    for (const selector of ['[data-diagnostic-copy]', '[data-diagnostic-download]', '[data-diagnostic-refresh]']) {
        const box = await page.locator(selector).boundingBox();
        expect(Math.min(box?.width ?? 0, box?.height ?? 0), selector).toBeGreaterThanOrEqual(44);
    }

    const copy = page.locator('[data-diagnostic-copy]');
    await expect(copy).toHaveAccessibleName('Copy JSON');
    await copy.click();
    await expect(copy).toHaveAccessibleName('Copied');
    expect(await page.evaluate(() => (window as unknown as { __copied: string[] }).__copied)).toEqual([JSON.stringify(log('bird', EVENT), null, 2)]);

    const downloadPromise = page.waitForEvent('download');
    const downloadBtn = page.locator('[data-diagnostic-download]');
    await expect(downloadBtn).toHaveAccessibleName('Download JSON');
    await downloadBtn.click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toBe(`yawamf-capture-log-bird-${EVENT}-2026-12-20-08-05-00.json`);

    await page.evaluate(() => { (window as unknown as { __refuse: boolean }).__refuse = true; });
    await copy.click();
    await expect(page.locator('[data-diagnostic-copy-status]')).toContainText('The browser did not allow copying.');
    await expect(copy).toHaveAccessibleName('Copy JSON');
});

test('a read that fails says why and can be tried again, and a failed refresh keeps the log', async ({ page }) => {
    const feeder = await openRecord(page, 'bird');
    const whole = feeder.answer;
    feeder.answer = (route) => route.fulfill({ status: 404, json: { detail: 'raw server words' } });
    await page.locator(TRIGGER).click();
    const failed = page.locator(`${LOG} [data-read-state="failed"]`);
    await expect(failed).toContainText('No log was found for this capture.');
    await expect(failed).not.toContainText('raw server words');
    feeder.answer = whole;
    await failed.getByRole('button', { name: 'Retry' }).click();
    await expect(page.locator('[data-diagnostic-step]')).toHaveCount(5);
    feeder.answer = (route) => route.fulfill({ status: 500, json: {} });
    await page.locator('[data-diagnostic-refresh]').click();
    await expect(page.locator(`${LOG} [data-read-state="stale"]`)).toContainText('This copy was read at 08:05.');
    await expect(page.locator('[data-diagnostic-step]')).toHaveCount(5);
    feeder.answer = (route) => route.fulfill({ json: log('bird', EVENT, { steps: [], evidence: {}, trace_source: 'reconstructed', trace_truncated: true }) });
    await page.locator('[data-diagnostic-refresh]').click();
    await expect(page.locator(`${LOG} [data-read-state="empty"]`)).toContainText('No steps stored');
    await expect(page.locator('[data-diagnostic-truncated]')).toBeVisible();
});

for (const kind of ['bird', 'garden'] as const) {
    test(`a guest is offered no log on the ${kind} record`, async ({ page }) => {
        await openRecord(page, kind, { guest: true });
        await settled(page);
        await expect(page.locator(TRIGGER)).toHaveCount(0);
    });
}

for (const theme of ['light', 'dark'] as const) {
    for (const width of [390, 1280]) {
        test(`every view meets WCAG AA and fits at ${width}px in ${theme}`, async ({ page }) => {
            await page.setViewportSize({ width, height: 844 });
            await openRecord(page, 'bird', { theme });
            if (shots) await page.screenshot({ path: `${shots}/record-${theme}-${width}.png` });
            await page.locator(TRIGGER).click();
            for (const view of ['timeline', 'json']) {
                await page.locator(`[data-diagnostic-view="${view}"]`).click();
                await expect(page.locator(`[data-diagnostic-panel="${view}"]`)).toBeVisible();
                await settled(page);
                const scan = await new AxeBuilder({ page }).include(LOG).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze();
                expect(scan.violations).toEqual([]);
                expect(await page.locator(LOG).evaluate((dialog) => [dialog, ...dialog.querySelectorAll('[role="tabpanel"], [role="tablist"]')].every((element) => element.scrollWidth <= element.clientWidth))).toBe(true);
                if (shots) await page.screenshot({ path: `${shots}/${view}-${theme}-${width}.png` });
            }
        });
    }
}
