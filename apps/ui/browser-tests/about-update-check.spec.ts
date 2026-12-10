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
