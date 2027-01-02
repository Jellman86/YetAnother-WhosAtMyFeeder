import { expect, test, type Page } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';
import { openSettings, saveButton } from './settings-page-mock';

/** The reset form as a person meets it: from the emailed link, signed out. */

const FULL_CODE = 'aVeryLongResetCode_0123456789';

async function openResetLink(page: Page, code: string, confirmed: unknown[] = []): Promise<void> {
    await replayFeeder(page, 'light', {
        '/api/auth/status': { auth_required: true, public_access_enabled: false, is_authenticated: false, needs_initial_setup: false }
    });
    await page.route((url) => url.pathname === '/api/auth/password-reset/confirm', (route) => {
        confirmed.push(route.request().postDataJSON());
        return route.fulfill({
            status: 422,
            json: { detail: [{ type: 'string_too_short', loc: ['body', 'token'], msg: 'String should have at least 16 characters' }] }
        });
    });
    await page.goto(`/#reset_token=${code}`);
    await expect(page.locator('[data-password-reset-confirm]')).toBeVisible({ timeout: 15_000 });
}

async function choosePassword(page: Page, password: string, again = password): Promise<void> {
    await page.locator('#reset-new-password').fill(password);
    await page.locator('#reset-confirm-password').fill(again);
    await page.getByRole('button', { name: 'Update password' }).click();
}

test('a cut-off reset link names the code, not the password, and asks the server nothing', async ({ page }) => {
    const confirmed: unknown[] = [];
    await openResetLink(page, 'short', confirmed);

    await choosePassword(page, 'GoodPassword1');

    await expect(page.locator('[data-password-reset-confirm]').getByRole('alert')).toContainText('That reset code is incomplete or invalid.');
    expect(confirmed).toEqual([]);
});

test('a code the server refuses is named as the code', async ({ page }) => {
    await openResetLink(page, FULL_CODE);

    await choosePassword(page, 'GoodPassword1');

    await expect(page.locator('[data-password-reset-confirm]').getByRole('alert')).toContainText('That reset code is incomplete or invalid.');
});

test('two passwords that differ put the cursor in the field to correct', async ({ page }) => {
    await openResetLink(page, FULL_CODE);

    await choosePassword(page, 'GoodPassword1', 'GoodPassword2');

    await expect(page.locator('#reset-confirm-password')).toBeFocused();
    await expect(page.locator('#reset-confirm-password')).toHaveAttribute('aria-invalid', 'true');
});

test('turning sign-in off also turns off its providers in the same save', async ({ page }) => {
    const providers = ['auth_sso_google_enabled', 'auth_sso_github_enabled', 'auth_sso_oidc_enabled'];
    const settings = await openSettings(page, {
        auth_enabled: true, auth_username: 'owner', auth_has_password: true, notifications_instance_url: 'https://feeder.example.com',
        ...Object.fromEntries(providers.map((field) => [field, true]))
    }, { route: '/settings/security' });

    await page.getByRole('switch', { name: 'Sign-in', exact: true }).click();
    await saveButton(page).click();

    await expect.poll(() => settings.writes.length).toBe(1);
    expect(settings.writes[0]).toMatchObject({ auth_enabled: false, ...Object.fromEntries(providers.map((field) => [field, false])) });
});
