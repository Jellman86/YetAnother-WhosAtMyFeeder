import { expect, test } from '@playwright/test';

const NOTE = "Model 'small_birds' is not installed on this host. Keeping active model 'mobilenet_v2_birds'.";

// The whole app: restoring a full backup on a new machine changes the sign-in, so the page that
// asked for the import is gone before its notes could be read.
test('what an import could not carry over is still there after signing in with the imported account', async ({ page }) => {
    let imported = false;
    let signedIn = false;
    await page.route(url => url.pathname.startsWith('/api/') || url.pathname === '/health', route => {
        const path = new URL(route.request().url()).pathname;
        if (path === '/health') return route.fulfill({ json: { status: 'healthy' } });
        if (path === '/api/auth/status') {
            return route.fulfill({ json: { auth_required: imported, public_access_enabled: false, is_authenticated: !imported || signedIn, needs_initial_setup: false, username: signedIn ? 'admin' : null } });
        }
        if (path === '/api/auth/login') {
            signedIn = true;
            return route.fulfill({ json: { access_token: 'fixture', token_type: 'bearer', username: 'admin', expires_in_hours: 1 } });
        }
        if (imported && !signedIn) return route.fulfill({ status: 401, json: { detail: 'Sign in' } });
        if (path === '/api/settings/import') {
            imported = true;
            return route.fulfill({ json: { status: 'imported', reauth_required: true, changed_fields: ['auth'], warnings: [NOTE], restart_required_fields: [], env_overridden_fields: [] } });
        }
        if (path === '/api/settings') {
            return route.fulfill({ json: { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883, cameras: [], classification_threshold: 0.7, trusted_proxy_hosts: ['*'] } });
        }
        return route.fulfill({ status: 503, json: { detail: 'Unavailable in this fixture' } });
    });
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto('/settings/storage');

    await page.getByLabel('Select YA-WAMF settings backup JSON').setInputFiles('browser-tests/fixtures/settings-backup.json');
    await page.getByRole('button', { name: 'Replace settings', exact: true }).click();

    await expect(page.getByRole('heading', { level: 1, name: 'Sign in' })).toBeVisible();
    await expect(page.getByText('Sign in with the imported account, then read the import notes in Settings, under Storage & upkeep.')).toBeVisible();
    await page.getByLabel('Username').fill('admin');
    await page.getByLabel('Password').fill('imported');
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();

    await page.getByRole('navigation', { name: 'Primary navigation' }).getByRole('button', { name: 'Settings', exact: true }).click();
    await page.locator('[data-settings-navigation]').getByText('Storage & upkeep').first().click();
    await expect(page.locator('[data-config-backup-import-notes]')).toContainText(NOTE);
});
