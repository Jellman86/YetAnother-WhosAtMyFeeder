import { expect, test, type Page } from '@playwright/test';
import { replayFeeder, settled } from './accessibility-mock';

/**
 * Health uses the width it is given. The System card, with its chart and table, keeps the page's
 * full width, and the capture logs, what happened and the system snapshot follow it in one column of
 * the same width, so a row of the capture list never wraps into a column narrower than its words. At
 * no width does the page scroll sideways.
 */
async function open(page: Page, size: { width: number; height: number }): Promise<void> {
    await page.setViewportSize(size);
    await replayFeeder(page, 'light');
    await page.goto('/system-health');
    await expect(page.locator('[data-health-captures-list]')).toBeVisible({ timeout: 15_000 });
    await settled(page);
}

for (const size of [{ width: 390, height: 844 }, { width: 768, height: 1024 }, { width: 1024, height: 768 }, { width: 1440, height: 900 }, { width: 1920, height: 1080 }]) {
    test(`Health does not scroll sideways at ${size.width} px`, async ({ page }) => {
        await open(page, size);
        expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    });
}

for (const width of [390, 1440]) {
    test(`at ${width} px every section below the System card is as wide as it, one under the next`, async ({ page }) => {
        await open(page, { width, height: 900 });
        const system = await page.locator('main section').first().boundingBox();
        const boxes = await Promise.all(['[data-health-recent-captures]', '[data-health-timeline]', '[data-health-snapshot]']
            .map((selector) => page.locator(selector).boundingBox()));
        let previousBottom = (system?.y ?? 0) + (system?.height ?? 0);
        for (const box of boxes) {
            expect(box).not.toBeNull();
            expect(Math.abs((box?.x ?? 0) - (system?.x ?? 0))).toBeLessThan(2);
            expect(Math.abs((box?.width ?? 0) - (system?.width ?? 0))).toBeLessThan(2);
            expect(box?.y ?? 0).toBeGreaterThanOrEqual(previousBottom - 1);
            previousBottom = (box?.y ?? 0) + (box?.height ?? 0);
        }
    });
}
