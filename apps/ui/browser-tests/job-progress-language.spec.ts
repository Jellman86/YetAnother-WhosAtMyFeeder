import { expect, test, type Page } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';

/**
 * The banner above every page says how far the running work has got. Its unit came from the server
 * as a token and stood in the sentence untranslated: "2 из 5 frames" (#1320).
 */

interface RunningJob { kind: string; unit: string; phase?: string; current: number; total: number }

/** The status the server sends while one job runs, as `summarise_jobs` counts it. */
function statusWith({ kind, unit, phase = 'analyzing', current, total }: RunningJob): Record<string, unknown> {
    const now = new Date().toISOString();
    return {
        revision: 1,
        generated_at: now,
        startup_instance_id: 'fixture',
        version: 'unknown',
        overall: { state: 'ok', cause: 'ok', subsystem: null },
        subsystems: [],
        jobs_summary: { running: 1, queued: 0, progress: { current, total, unit } },
        jobs: {
            captured_at: now,
            items: [{
                id: 'video:1797606776.011398-q310dk', event_id: '1797606776.011398-q310dk', kind, source: 'maintenance',
                status: 'running', phase, current, total, unit, route: null, created_at: now, updated_at: now,
                finished_at: null, error: null, visibility: 'prominent'
            }],
            lanes: [{ kind, queued: 0, running: 1, completed: 0, failed: 0, durable_backlog: 0, state: 'running' }]
        },
        analysis: { pending: 0, active: 0, circuit_open: false },
        model: { state: 'ok', cause: 'ready', revision: 'fixture' },
        connections: null,
        cameras: null,
        telemetry: null,
        diagnostics_revision: 0,
        incident_revision: 'fixture',
        health_revision: 'fixture'
    };
}

async function openWith(page: Page, job: RunningJob, language: string): Promise<void> {
    await page.addInitScript((chosen) => localStorage.setItem('preferred-language', chosen), language);
    await replayFeeder(page, 'light', { '/api/status': statusWith(job) });
    await page.goto('/');
}

test('the progress line names its unit in Russian, agreeing with the number', async ({ page }) => {
    await openWith(page, { kind: 'video_analysis', unit: 'frames', current: 2, total: 5 }, 'ru');
    const strip = page.locator('[data-jobs-strip]');

    await expect(strip.getByText('2 из 5 кадров', { exact: true })).toBeVisible({ timeout: 15000 });
    await expect(strip.getByRole('progressbar')).toHaveAccessibleName('2 из 5 кадров');
    await expect(strip).not.toContainText('frames');
});

test('the progress line of an import counts captures in Russian', async ({ page }) => {
    await openWith(page, { kind: 'backfill', unit: 'detections', phase: 'processing', current: 4, total: 21 }, 'ru');
    const strip = page.locator('[data-jobs-strip]');

    await expect(strip.getByText('Проверено 4 из 21 снимка', { exact: true })).toBeVisible({ timeout: 15000 });
    await expect(strip).not.toContainText(/detections|processing/);
});

test('the progress line changes language with the page', async ({ page }) => {
    await openWith(page, { kind: 'video_analysis', unit: 'frames', phase: 'preparing', current: 2, total: 5 }, 'en');
    const strip = page.locator('[data-jobs-strip]');
    await expect(strip.getByText('2 of 5 frames', { exact: true })).toBeVisible({ timeout: 15000 });
    await expect(strip.locator('[data-global-progress-subline]')).toContainText('Video analysis: getting ready to analyse the clip');

    const menuButton = page.getByRole('button', { name: 'Menu', exact: true });
    if (await menuButton.isVisible()) {
        await menuButton.click();
    }
    await page.getByRole('button', { name: 'English', exact: true }).first().click();
    await page.getByRole('menuitemradio', { name: 'Русский' }).click();

    await expect(strip.getByText('2 из 5 кадров', { exact: true })).toBeVisible();
    await expect(strip.locator('[data-global-progress-subline]')).toContainText('Анализ видео: подготовка к анализу клипа');
    await expect(strip).not.toContainText(/frames|getting ready/);
});

test('the step and the kind of work in the banner are in Russian too', async ({ page }) => {
    await openWith(page, { kind: 'video_analysis', unit: 'frames', phase: 'preparing', current: 0, total: 5 }, 'ru');
    const strip = page.locator('[data-jobs-strip]');

    await expect(strip.locator('[data-global-progress-subline]')).toContainText('Анализ видео: подготовка к анализу клипа', { timeout: 15000 });
    await expect(strip).not.toContainText('preparing');
});
