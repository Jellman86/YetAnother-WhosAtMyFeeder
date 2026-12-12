import { expect, test } from '@playwright/test';
import { replayFeeder, settled } from './accessibility-mock';

/** About says when the update check failed rather than "Up to date" (#1248). */
const READY = { timeout: 15_000 };
const STATUS = {
    current_version: '2.26.4-dev+e88144c',
    channel: 'dev',
    latest_version: null,
    update_available: false,
    release_url: 'https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/latest',
    checked_at: null,
    enabled: true,
    error: null
};

for (const { name, status, chip, words, absent } of [
    {
        name: 'a check that never succeeded',
        status: { ...STATUS, error: 'fetch_failed' },
        chip: 'failed',
        words: /Could not check for updates/,
        absent: /Up to date|checked/
    },
    {
        name: 'a failed check after an earlier success',
        status: { ...STATUS, error: 'fetch_failed', checked_at: '2026-12-09T08:00:00Z' },
        chip: 'failed',
        words: /Could not check for updates\s*last checked/,
        absent: /Up to date/
    },
    {
        name: 'a check that succeeded',
        status: { ...STATUS, checked_at: new Date().toISOString() },
        chip: 'current',
        words: /Up to date\s*checked/,
        absent: /Could not/
    }
]) {
    test(`About reports ${name} as it is`, async ({ page }, testInfo) => {
        await replayFeeder(page, 'light', { '/api/update-status': status });
        await page.goto('/about');
        const shown = page.locator('[data-instance-update]');
        await expect(shown).toBeVisible(READY);
        await settled(page);
        await expect(shown).toHaveAttribute('data-instance-update', chip);
        await expect(shown).toHaveText(words);
        await expect(shown).not.toHaveText(absent);
        await page.locator('[data-about-instance]').screenshot({ path: testInfo.outputPath('update-check.png') });
    });
}

test('a public guest never requests update status or sees the owner update banner (#1257)', async ({ page }) => {
    let updateStatusCalls = 0;
    await replayFeeder(page, 'light', {
        '/api/auth/status': {
            auth_required: true,
            is_authenticated: false,
            public_access_enabled: true,
            needs_initial_setup: false
        },
        '/api/update-status': {
            ...STATUS,
            latest_version: '2.26.5-dev+abcdef0',
            update_available: true,
            checked_at: new Date().toISOString()
        }
    });
    page.on('request', (request) => {
        if (new URL(request.url()).pathname === '/api/update-status') updateStatusCalls += 1;
    });

    await page.goto('/');
    await settled(page);
    await expect(page.getByText(/Pull the new image from your container manager/i)).toHaveCount(0);
    await expect(page.locator('[data-update-indicator]')).toHaveCount(0);

    await page.goto('/about');
    await settled(page);
    await expect(page.locator('[data-instance-update]')).toHaveCount(0);
    expect(updateStatusCalls).toBe(0);
});

test('About measures the Database pipeline step for owners and marks it Owner only for guests (#1252)', async ({ page }) => {
    await replayFeeder(page, 'light', {
        '/api/debug/system': {
            platform: 'Linux',
            python: '3.13.0',
            disk_usage: [100_000_000_000, 40_000_000_000, 60_000_000_000],
            db: { ok: true, latency_ms: 1.2, error: null }
        }
    });
    await page.goto('/about');
    await settled(page);
    const storeStep = page.locator('[data-pipeline-step="store"]');
    await expect(storeStep).toContainText('Connected');
    await expect(storeStep).not.toContainText('Not checked');

    await replayFeeder(page, 'light', {
        '/api/debug/system': {
            platform: 'Linux',
            python: '3.13.0',
            disk_usage: [100_000_000_000, 40_000_000_000, 60_000_000_000],
            db: { ok: false, latency_ms: null, error: 'timeout' }
        }
    });
    await page.goto('/about');
    await settled(page);
    await expect(page.locator('[data-pipeline-step="store"]')).toContainText('Check');

    let debugSystemCalls = 0;
    await replayFeeder(page, 'light', {
        '/api/auth/status': {
            auth_required: true,
            is_authenticated: false,
            public_access_enabled: true,
            needs_initial_setup: false
        }
    });
    page.on('request', (request) => {
        if (new URL(request.url()).pathname === '/api/debug/system') debugSystemCalls += 1;
    });
    await page.goto('/about');
    await settled(page);
    await expect(page.locator('[data-pipeline-step="store"]')).toContainText('Owner only');
    expect(debugSystemCalls).toBe(0);
});
