import { expect, test, type Page } from '@playwright/test';
import { openMoreOptions, saveButton } from './settings-page-mock';

// Settings → Cameras & connection → More options → Feeder refills from an automation (#946): an
// opt-in MQTT topic, empty by default, saved with the rest of the page and refused on its own field.

type Settings = Record<string, unknown>;

async function openConnection(page: Page, refuse = false): Promise<Settings[]> {
    const writes: Settings[] = [];
    let settings: Settings = {
        frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883, mqtt_auth: false,
        cameras: ['birdcam'], camera_roles: {}, garden_cameras: [], garden_motion_cameras: [],
        classification_threshold: 0.7, refill_topic: ''
    };
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        if (path === '/api/settings') {
            if (request.method() === 'POST') {
                const payload = request.postDataJSON() as Settings;
                writes.push(payload);
                if (refuse) {
                    return route.fulfill({ status: 422, json: { detail: [{ type: 'value_error', loc: ['body', 'refill_topic'], msg: 'The refill topic must be one exact topic, without the wildcards # or +.' }] } });
                }
                settings = { ...settings, ...payload };
                return route.fulfill({ json: { status: 'ok' } });
            }
            return route.fulfill({ json: settings });
        }
        if (path.endsWith('/frigate/config')) return route.fulfill({ json: { cameras: { birdcam: {} } } });
        if (path.endsWith('/audio/sources')) return route.fulfill({ json: [] });
        if (path.endsWith('/backfill/status')) return route.fulfill({ json: null });
        return route.fulfill({ json: {} });
    });
    await page.goto('/browser-tests/settings-backfill.html');
    await expect(page.locator('[data-camera-list]')).toBeVisible();
    await openMoreOptions(page);
    return writes;
}

test('the refill topic is empty until the owner names one, and is saved trimmed', async ({ page }) => {
    const writes = await openConnection(page);
    const card = page.locator('#settings-group-refill-topic');
    await expect(card).toContainText('Feeder refills from an automation');
    const field = page.getByRole('textbox', { name: 'Refill topic' });
    await expect(field).toHaveValue('');
    await expect(field).toHaveAccessibleDescription(/Leave it empty to keep this off/);

    await field.fill('  yawamf/refill ');
    await saveButton(page).click();
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0]).toMatchObject({ refill_topic: 'yawamf/refill' });
});

test('a refused refill topic is marked on its own field in plain words', async ({ page }) => {
    await openConnection(page, true);
    const field = page.getByRole('textbox', { name: 'Refill topic' });
    await field.fill('yawamf/#');
    await saveButton(page).click();
    await expect(field).toHaveAttribute('aria-invalid', 'true');
    await expect(field).toHaveAccessibleDescription(/Use one exact topic without # or \+/);
    await expect(page.locator('body')).not.toContainText('wildcards');
});
