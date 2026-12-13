import { expect, test, type Locator, type Page } from '@playwright/test';
import { replayFeeder, settled } from './accessibility-mock';

/**
 * Browser back navigation (including Android PWA edge-swipe gestures) closes open modals,
 * nested dialogs, sheets, and mobile drawers in LIFO order before leaving the current page,
 * and programmatic closes (X button or Escape) unwind their pushed history entries so Back
 * never hits phantom duplicates (#1172).
 */
const MOBILE = { width: 390, height: 844 };
const READY = { timeout: 15_000 };

async function openMobileApp(page: Page, path = '/'): Promise<void> {
    await page.setViewportSize(MOBILE);
    await replayFeeder(page, 'light');
    await page.goto(path);
    await expect(page.locator('main h1').first()).toBeVisible(READY);
    await expect(page.locator('main [data-route-loading]')).toHaveCount(0, READY);
    await settled(page);
}

async function openMobileDrawer(page: Page): Promise<void> {
    const toggle = page.locator('button[aria-controls="app-sidebar"]');
    await expect(toggle).toBeVisible(READY);
    await toggle.click();
    await expect(page.locator('#app-sidebar')).toHaveAttribute('data-sidebar-drawer', 'open');
}

async function navigateToExplorerViaDrawer(page: Page): Promise<void> {
    await openMobileDrawer(page);
    await page.locator('#app-sidebar nav [data-nav-path="/events"]').click();
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/events');
    await expect(page.locator('#app-sidebar')).toHaveAttribute('data-sidebar-drawer', 'closed');
    await expect(page.locator('main [data-route-loading]')).toHaveCount(0, READY);
    await settled(page);
}

async function openFirstDetectionModal(page: Page): Promise<Locator> {
    // Explorer groups visits or lists captures; click the first card/capture button that opens a detection record.
    const opener = page.locator('main [data-detection-card], main [data-visit-card]').first();
    await expect(opener).toBeVisible(READY);
    await opener.click();
    const dialog = page.locator('[role="dialog"][aria-modal="true"]').first();
    await expect(dialog).toBeVisible(READY);
    return dialog;
}

test('back navigation closes a detection modal on mobile while staying on the page, then navigates back normally', async ({ page }) => {
    await openMobileApp(page, '/');
    await navigateToExplorerViaDrawer(page);

    const dialog = await openFirstDetectionModal(page);
    await expect(dialog).toBeVisible();
    expect(new URL(page.url()).pathname).toBe('/events');

    // First Back closes the modal without leaving /events.
    await page.goBack();
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    expect(new URL(page.url()).pathname).toBe('/events');

    // Second Back leaves /events and returns directly to / (proving drawer navigation left no duplicate entry).
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/');
});

test('back navigation closes nested dialogs (inner species picker then outer detection modal) in LIFO order', async ({ page }) => {
    await openMobileApp(page, '/');
    await navigateToExplorerViaDrawer(page);

    const outerDialog = await openFirstDetectionModal(page);
    const pickSpeciesButton = outerDialog.getByRole('button', { name: /Pick a different species|Change species|Reassign/i }).first();
    await expect(pickSpeciesButton).toBeVisible(READY);
    await pickSpeciesButton.click();

    const innerPicker = page.locator('[data-manual-tag-dialog]');
    await expect(innerPicker).toBeVisible(READY);

    // First Back closes the inner species picker; the detection modal stays open.
    await page.goBack();
    await expect(innerPicker).toHaveCount(0, READY);
    await expect(outerDialog).toBeVisible();
    expect(new URL(page.url()).pathname).toBe('/events');

    // Second Back closes the outer detection modal; stays on /events.
    await page.goBack();
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    expect(new URL(page.url()).pathname).toBe('/events');

    // Third Back returns to /.
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/');
});

test('back navigation cancels a nested ConfirmDialog before closing the underlying modal', async ({ page }) => {
    await openMobileApp(page, '/');
    await navigateToExplorerViaDrawer(page);

    const outerDialog = await openFirstDetectionModal(page);
    const moreActionsButton = outerDialog.getByRole('button', { name: /More actions|More/i }).first();
    if (await moreActionsButton.isVisible().catch(() => false)) {
        await moreActionsButton.click();
    }
    const deleteButton = outerDialog.getByRole('button', { name: /Delete/i }).first();
    await expect(deleteButton).toBeVisible(READY);
    await deleteButton.click();

    const confirmDialog = page.locator('[role="alertdialog"][aria-modal="true"]');
    await expect(confirmDialog).toBeVisible(READY);

    // First Back dismisses the confirmation dialog without deleting or closing the detection modal.
    await page.goBack();
    await expect(confirmDialog).toHaveCount(0, READY);
    await expect(outerDialog).toBeVisible();
    expect(new URL(page.url()).pathname).toBe('/events');

    // Second Back closes the detection modal.
    await page.goBack();
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    expect(new URL(page.url()).pathname).toBe('/events');
});

test('closing a modal with the close button or Escape leaves no phantom history entries', async ({ page }) => {
    await openMobileApp(page, '/');
    await navigateToExplorerViaDrawer(page);

    // Open and close via the close (X) button.
    const dialog1 = await openFirstDetectionModal(page);
    await dialog1.getByRole('button', { name: /Close/i }).first().click();
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    // Allow the deferred history unwind to settle.
    await settled(page);

    // A single Back navigates immediately to /.
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/');

    // Go back to /events, open a modal, close with Escape, then verify Back goes straight to /.
    await navigateToExplorerViaDrawer(page);
    const dialog2 = await openFirstDetectionModal(page);
    await expect(dialog2.getByRole('button', { name: 'Close', exact: true })).toBeFocused(READY);
    await page.keyboard.press('Escape');
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    await settled(page);

    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/');
});

test('back navigation closes the mobile sidebar drawer without leaving the current page', async ({ page }) => {
    await openMobileApp(page, '/');
    await navigateToExplorerViaDrawer(page);

    await openMobileDrawer(page);
    await page.goBack();
    await expect(page.locator('#app-sidebar')).toHaveAttribute('data-sidebar-drawer', 'closed', READY);
    expect(new URL(page.url()).pathname).toBe('/events');

    // Next Back navigates to /.
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/');
});

test('closing the mobile Explorer filter sheet with Back preserves filters applied inside it', async ({ page }) => {
    await openMobileApp(page, '/');
    await navigateToExplorerViaDrawer(page);

    const filterTrigger = page.getByRole('button', { name: /Filter/i }).first();
    await expect(filterTrigger).toBeVisible(READY);
    await filterTrigger.click();

    const sheet = page.locator('[role="dialog"][aria-modal="true"]').first();
    await expect(sheet).toBeVisible(READY);

    // Choose a filter inside the sheet that updates the Explorer query string.
    const last7Days = sheet.getByRole('button', { name: 'Last 7 days', exact: true });
    await expect(last7Days).toBeVisible(READY);
    await last7Days.click();
    await expect.poll(() => new URL(page.url()).search, READY).toContain('date=week');

    // Back closes the filter sheet while keeping the updated query string intact.
    await page.goBack();
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    expect(new URL(page.url()).pathname).toBe('/events');
    expect(new URL(page.url()).search).toContain('date=week');
});

test('navigating via keyboard while the header CameraStatus viewer is open closes the viewer and preserves clean Back history', async ({ page }) => {
    await openMobileApp(page, '/');
    await navigateToExplorerViaDrawer(page);

    const cameraButton = page.locator('button[aria-controls="camera-status-viewer"]');
    await expect(cameraButton).toBeVisible(READY);
    await cameraButton.click();

    const viewer = page.locator('#camera-status-viewer');
    await expect(viewer).toBeVisible(READY);

    // Trigger Settings via keyboard so pointerdown outside-click does not mask route-change cleanup.
    const settingsButton = page.locator('main').getByRole('button', { name: 'Settings', exact: true });
    await expect(settingsButton).toBeVisible(READY);
    await settingsButton.focus();
    await page.keyboard.press('Enter');

    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/settings');
    await expect(viewer).toHaveCount(0, READY);
    await expect(page.locator('main [data-route-loading]')).toHaveCount(0, READY);
    await settled(page);

    // A single Back returns directly to /events (no orphaned modal slot on /settings).
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/events');
});
