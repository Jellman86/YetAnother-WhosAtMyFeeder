import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { openSettings, saveButton } from './settings-page-mock';

test('camera connection alerts default off, show options and no-channel hint when enabled, save settings, and pass axe in light and dark modes', async ({ page }) => {
    const harness = await openSettings(page, {}, { route: '/settings/notifications' });

    const toggle = page.locator('#camera-offline-enabled');
    await expect(toggle).toBeVisible();
    await expect(toggle).toHaveAttribute('aria-checked', 'false');
    await expect(page.locator('[data-camera-offline-options]')).toHaveCount(0);

    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-checked', 'true');

    const options = page.locator('[data-camera-offline-options]');
    await expect(options).toBeVisible();

    const graceSelect = page.locator('#camera-offline-grace-seconds');
    await expect(graceSelect).toHaveValue('120');

    const recoverySwitch = page.locator('#camera-offline-notify-recovery');
    await expect(recoverySwitch).toHaveAttribute('aria-checked', 'true');

    const noChannelsHint = page.locator('[data-camera-offline-no-channels]');
    await expect(noChannelsHint).toBeVisible();
    await expect(noChannelsHint).toContainText('Turn on at least one notification channel below');

    const row = page.locator('[data-settings-row]', { has: page.locator('#setting-camera-offline-alerts') });
    await expect(row).toBeVisible();

    // Axe accessibility check in light mode on the camera-offline row
    const lightAxe = await new AxeBuilder({ page })
        .include('[data-settings-row]:has(#setting-camera-offline-alerts)')
        .analyze();
    expect(lightAxe.violations).toEqual([]);

    // Axe accessibility check in dark mode on the camera-offline row
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'dark' });
    await page.evaluate(() => document.documentElement.classList.add('dark'));
    const darkAxe = await new AxeBuilder({ page })
        .include('[data-settings-row]:has(#setting-camera-offline-alerts)')
        .analyze();
    expect(darkAxe.violations).toEqual([]);

    // Reset to light mode before finishing the save assertions
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    await page.evaluate(() => document.documentElement.classList.remove('dark'));

    await graceSelect.selectOption('300');
    await expect(graceSelect).toHaveValue('300');

    await recoverySwitch.click();
    await expect(recoverySwitch).toHaveAttribute('aria-checked', 'false');

    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0].notifications_camera_offline_enabled).toBe(true);
    expect(harness.writes[0].notifications_camera_offline_grace_seconds).toBe(300);
    expect(harness.writes[0].notifications_camera_offline_notify_recovery).toBe(false);
});

test('camera connection alerts keep no-channel hint when enabled channel is unconfigured, hide it when configured, and preserve custom grace period', async ({ page }) => {
    await openSettings(
        page,
        {
            notifications_discord_enabled: true,
            notifications_discord_webhook_url: '',
            notifications_camera_offline_enabled: true,
            notifications_camera_offline_grace_seconds: 180,
            notifications_camera_offline_notify_recovery: true
        },
        { route: '/settings/notifications' }
    );

    const toggle = page.locator('#camera-offline-enabled');
    await expect(toggle).toHaveAttribute('aria-checked', 'true');

    const graceSelect = page.locator('#camera-offline-grace-seconds');
    await expect(graceSelect).toHaveValue('180');
    await expect(graceSelect.locator('option[value="180"]')).toContainText('180 seconds');

    // Discord is enabled without a webhook URL, so alerts cannot deliver yet.
    await expect(page.locator('[data-camera-offline-no-channels]')).toBeVisible();

    await openSettings(
        page,
        {
            notifications_discord_enabled: true,
            notifications_discord_webhook_url: '***REDACTED***',
            notifications_camera_offline_enabled: true,
            notifications_camera_offline_grace_seconds: 180,
            notifications_camera_offline_notify_recovery: true
        },
        { route: '/settings/notifications' }
    );

    await expect(page.locator('#camera-offline-grace-seconds')).toHaveValue('180');
    await expect(page.locator('[data-camera-offline-no-channels]')).toHaveCount(0);
});

test('settings search finds offline camera alerts and focuses its switch', async ({ page }) => {
    await openSettings(page);

    const searchInput = page.locator('[data-settings-search-input]');
    await searchInput.fill('Offline camera alerts');

    const option = page.locator('[data-settings-search-option="setting-camera-offline-alerts"]');
    await expect(option).toBeVisible();
    await option.click();

    await expect(page.locator('#camera-offline-enabled')).toBeFocused();
});
