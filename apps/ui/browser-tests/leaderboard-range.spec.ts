import { expect, test } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';

const storageKey = 'yawamf.leaderboard.span';

test('remembers the range across reloads while links and history keep their own range', async ({ page }) => {
    await replayFeeder(page, 'light');
    await page.goto('/species');
    const range = page.getByRole('group', { name: 'Time span' });
    await expect(range.getByRole('button', { name: 'Last 30 days', pressed: true })).toBeVisible();
    await range.getByRole('button', { name: 'Last 7 days' }).click();
    await page.reload();
    await expect(range.getByRole('button', { name: 'Last 7 days', pressed: true })).toBeVisible();
    await page.goto('/species?span=all');
    await expect(range.getByRole('button', { name: 'All time', pressed: true })).toBeVisible();
    await page.goBack();
    await expect(range.getByRole('button', { name: 'Last 7 days', pressed: true })).toBeVisible();
    await page.goForward();
    await expect(range.getByRole('button', { name: 'All time', pressed: true })).toBeVisible();
    await page.goto('/species');
    await expect(range.getByRole('button', { name: 'Last 7 days', pressed: true })).toBeVisible();
});

test('the mobile range selector also remembers the choice', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await replayFeeder(page, 'light');
    await page.goto('/species');
    const range = page.getByRole('combobox', { name: 'Time span' });
    await range.selectOption('week');
    await page.reload();
    await expect(range).toHaveValue('week');
});

for (const storage of ['invalid', 'blocked'] as const) {
    test(`uses the default when range storage is ${storage}`, async ({ page }) => {
        await replayFeeder(page, 'light');
        await page.addInitScript(({ key, mode }) => {
            if (mode === 'invalid') {
                localStorage.setItem(key, 'obsolete-range');
                return;
            }
            const { getItem, setItem } = Storage.prototype;
            Storage.prototype.getItem = function (name) {
                if (name === key) throw new DOMException('Storage blocked', 'SecurityError');
                return getItem.call(this, name);
            };
            Storage.prototype.setItem = function (name, value) {
                if (name === key) throw new DOMException('Storage blocked', 'SecurityError');
                setItem.call(this, name, value);
            };
        }, { key: storageKey, mode: storage });
        await page.goto('/species');
        const range = page.getByRole('group', { name: 'Time span' });
        await expect(range.getByRole('button', { name: 'Last 30 days', pressed: true })).toBeVisible();
        if (storage === 'blocked') {
            await range.getByRole('button', { name: 'Last 7 days' }).click();
            await expect(range.getByRole('button', { name: 'Last 7 days', pressed: true })).toBeVisible();
            await page.reload();
            await expect(range.getByRole('button', { name: 'Last 30 days', pressed: true })).toBeVisible();
        }
    });
}
