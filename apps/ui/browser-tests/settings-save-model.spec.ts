import { expect, test, type Page } from '@playwright/test';
import { discardButton, openMoreOptions, openSaveDetails, openSettings, saveBar, saveButton, saveDetails } from './settings-page-mock';

// Settings keeps one draft with one Save. The save bar must be honest about it: present only while
// a saved value would change, naming where the changes are, able to throw them away, and putting a
// refused value back on its own field in plain words.

const tabLink = (page: Page, name: string) => page.locator('[data-settings-navigation]').getByRole('link', { name, exact: true });

test('Integrations opens with nothing unsaved, even when the place lookup names a saved location differently', async ({ page }) => {
    let lookups = 0;
    await openSettings(page, {
        location_latitude: 51.5,
        location_longitude: -0.12,
        location_automatic: false,
        location_state: '',
        location_country: '',
        inaturalist_enabled: true,
        inaturalist_default_latitude: null,
        inaturalist_default_longitude: null,
        inaturalist_default_place_guess: null
    }, {
        respond: (path) => {
            if (!path.endsWith('/location/reverse-geocode')) return undefined;
            lookups += 1;
            return { json: { place_guess: 'Westminster, England', state: 'England', country: 'United Kingdom' } };
        }
    });
    await tabLink(page, 'Cameras & connection').click();
    await expect(page.locator('#location-lat')).toBeVisible();
    await expect.poll(() => lookups).toBeGreaterThan(0);
    // Give a late effect the chance to write into the draft before asserting nothing did.
    await page.waitForTimeout(300);
    await expect(saveBar(page)).toHaveCount(0);

    // Moving the pin is an edit: the looked-up region now belongs to the draft.
    await page.locator('#location-lat').fill('52.2');
    await expect(saveBar(page)).toBeVisible();
    await openSaveDetails(page);
    await expect(saveDetails(page)).toContainText('Cameras & connection');
});

test('the save bar counts the changes, names their sections, and Discard restores every saved value', async ({ page }) => {
    const harness = await openSettings(page, {
        mqtt_auth: true,
        mqtt_username: 'feeder',
        mqtt_password: '***REDACTED***',
        llm_enabled: true,
        llm_provider: 'gemini',
        llm_api_key: '***REDACTED***',
        llm_model: 'gemini-3.1-pro-preview'
    });
    await expect(saveBar(page)).toHaveCount(0);

    await page.locator('#mqtt-server').fill('broker.lan');
    await page.locator('#frigate-url').fill('http://frigate.lan:5000');
    await tabLink(page, 'Integrations').click();
    await openMoreOptions(page);
    await page.getByRole('combobox', { name: /^Provider/ }).selectOption({ label: 'Claude' });
    await expect(page.locator('#llm-model')).toHaveValue('claude-opus-4-8');

    // Frigate URL and MQTT broker in Cameras & connection; provider and the model it brings in
    // Integrations.
    await expect(saveBar(page)).toContainText('4 unsaved changes');
    await openSaveDetails(page);
    await expect(saveDetails(page).getByRole('button', { name: 'Cameras & connection', exact: true })).toBeVisible();
    await expect(saveDetails(page).getByRole('button', { name: 'Integrations', exact: true })).toBeVisible();

    await saveDetails(page).getByRole('button', { name: 'Cameras & connection', exact: true }).click();
    await expect(page.locator('#mqtt-server')).toHaveValue('broker.lan');

    await discardButton(page).click();
    await expect(saveBar(page)).toHaveCount(0);
    await expect(page.locator('#mqtt-server')).toHaveValue('mqtt');
    await expect(page.locator('#frigate-url')).toHaveValue('http://frigate:5000');
    await tabLink(page, 'Integrations').click();
    await expect(page.locator('#llm-model')).toHaveValue('gemini-3.1-pro-preview');
    expect(harness.writes).toEqual([]);

    // A save after Discard sends the new edit alone: none of the discarded ones, and no secret.
    await tabLink(page, 'Cameras & connection').click();
    await page.locator('#mqtt-server').fill('broker.lan');
    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0]).toEqual({ mqtt_server: 'broker.lan' });
});

test('a save keeps what another tab saved since this one was opened', async ({ page }) => {
    const harness = await openSettings(page, { retention_days: 30, mqtt_username: 'feeder' });
    harness.changeSaved({ retention_days: 365, frigate_url: 'http://frigate.elsewhere:5000' });

    await page.locator('#mqtt-server').fill('broker.lan');
    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0]).toEqual({ mqtt_server: 'broker.lan' });

    // The form then shows both: this save and the one made elsewhere.
    await expect(page.locator('#frigate-url')).toHaveValue('http://frigate.elsewhere:5000');
    await expect(page.locator('#mqtt-server')).toHaveValue('broker.lan');
    await expect(saveBar(page)).toHaveCount(0);
});

test('an edit made while a save is on its way stays in the form, still waiting to be saved', async ({ page }) => {
    let finishSave: () => void = () => undefined;
    let held = true;
    const harness = await openSettings(page, { mqtt_auth: true, mqtt_username: 'feeder', mqtt_password: '***REDACTED***' }, {
        refuseWrite: () => held ? new Promise<undefined>((resolve) => { finishSave = () => resolve(undefined); }) : undefined
    });
    await page.locator('#mqtt-server').fill('broker.lan');
    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(1);
    await page.locator('#frigate-url').fill('http://frigate.lan:5000');
    held = false;
    finishSave();

    await expect(page.locator('[data-toast]').filter({ hasText: 'Settings saved' })).toBeVisible();
    await expect(page.locator('#frigate-url')).toHaveValue('http://frigate.lan:5000');
    await expect(saveBar(page)).toContainText('1 unsaved change');

    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(2);
    expect(harness.writes[1]).toEqual({ frigate_url: 'http://frigate.lan:5000' });
    await expect(saveBar(page)).toHaveCount(0);
});

test('checking the iNaturalist connection keeps edits that are not saved yet', async ({ page }) => {
    const harness = await openSettings(page, { inaturalist_enabled: true, inaturalist_connected_user: null });
    await page.locator('#mqtt-server').fill('broker.lan');
    await tabLink(page, 'Integrations').click();
    await openMoreOptions(page);
    harness.changeSaved({ inaturalist_connected_user: 'wren' });
    await page.getByRole('button', { name: 'Refresh iNaturalist connection', exact: true }).click();

    await expect(page.getByText('Connected as wren')).toBeVisible();
    await expect(saveBar(page)).toContainText('1 unsaved change');
    await tabLink(page, 'Cameras & connection').click();
    await expect(page.locator('#mqtt-server')).toHaveValue('broker.lan');
});

test('a refused save puts each reason on its own field, in plain words, until the field is corrected', async ({ page }) => {
    await openSettings(page, {}, {
        refuseWrite: () => ({
            status: 422,
            json: { detail: [
                { type: 'value_error', loc: ['body', 'frigate_url'], msg: 'Value error, frigate_url must start with http:// or https://' },
                { type: 'less_than_equal', loc: ['body', 'mqtt_port'], msg: 'Input should be less than or equal to 65535', ctx: { le: 65535 } }
            ] }
        })
    });
    await page.locator('#frigate-url').fill('frigate.lan');
    await saveButton(page).click();

    const url = page.locator('#frigate-url');
    await expect(url).toHaveAttribute('aria-invalid', 'true');
    const describedBy = await url.getAttribute('aria-describedby');
    expect(describedBy).toBeTruthy();
    const reason = page.locator(`[id="${(describedBy ?? '').split(' ').at(-1)}"]`);
    await expect(reason).toHaveText('Start the address with http:// or https://, for example http://frigate:5000.');

    // The bar says nothing was saved and lists each refused field by its label, with its tab.
    await expect(saveBar(page)).toContainText('Not saved');
    await expect(saveDetails(page)).toContainText('Nothing was saved');
    await expect(saveDetails(page).getByRole('button', { name: 'Server URL (Cameras & connection)', exact: true })).toBeVisible();
    await expect(saveDetails(page).getByRole('button', { name: 'Port (Cameras & connection)', exact: true })).toBeVisible();
    // No backend field key or validator wording reaches the screen, and the reason is shown once.
    await expect(page.locator('body')).not.toContainText('frigate_url');
    await expect(page.locator('body')).not.toContainText('Input should be');
    await expect(page.locator('[data-toast]')).toHaveCount(0);

    // Both refused fields are on the section's first screen, so its More options stays closed.
    await saveDetails(page).getByRole('button', { name: 'Port (Cameras & connection)', exact: true }).click();
    await expect(page.locator('#mqtt-port')).toBeFocused();
    await expect(page.locator('[data-settings-more-body]')).toHaveCount(0);

    await url.fill('http://frigate.lan:5000');
    await expect(url).not.toHaveAttribute('aria-invalid', 'true');
    await expect(saveDetails(page).getByRole('button', { name: 'Server URL (Cameras & connection)', exact: true })).toHaveCount(0);
});

test('a save that fails on the server says nothing was saved and what to try, once', async ({ page }) => {
    await openSettings(page, {}, { refuseWrite: () => ({ status: 500, json: { detail: 'Internal Server Error' } }) });
    await page.locator('#mqtt-server').fill('broker.lan');
    await saveButton(page).click();
    await expect(saveBar(page)).toContainText('Not saved');
    await expect(saveDetails(page)).toContainText('Nothing was saved');
    await expect(saveDetails(page)).toContainText('try Save changes again');
    await expect(page.getByText('Internal Server Error')).toHaveCount(0);
    await expect(page.locator('[data-toast]')).toHaveCount(0);
});

test('while a refusal holds the details open, the bar goes to them rather than claiming to close them', async ({ page }) => {
    await openSettings(page, {}, { refuseWrite: () => ({ status: 500, json: { detail: 'Internal Server Error' } }) });
    await page.locator('#mqtt-server').fill('broker.lan');
    await saveBar(page).getByRole('button', { name: 'Details', exact: true }).click();
    await expect(saveDetails(page)).toBeVisible();
    await saveButton(page).click();
    const goTo = saveBar(page).getByRole('button', { name: 'Go to details', exact: true });
    await expect(goTo).not.toHaveAttribute('aria-expanded');
    await page.locator('#mqtt-server').focus();
    await goTo.click();
    await expect(saveDetails(page)).toBeVisible();
    await expect(saveDetails(page)).toBeFocused();
    await goTo.click();
    await expect(saveDetails(page)).toBeVisible();
});

test('a successful save is reported once', async ({ page }) => {
    await openSettings(page);
    await page.locator('#mqtt-server').fill('broker.lan');
    await saveButton(page).click();
    await expect(page.locator('[data-toast]').filter({ hasText: 'Settings saved' })).toHaveCount(1);
    await expect(page.getByText('Settings saved')).toHaveCount(1);
    await expect(saveBar(page)).toHaveCount(0);
});

for (const viewport of [{ width: 390, height: 844 }, { width: 1440, height: 900 }]) {
    test(`at ${viewport.width}px the save bar never covers the end of the page`, async ({ page }) => {
        await page.setViewportSize(viewport);
        await openSettings(page);
        await page.locator('#mqtt-server').fill('broker.lan');
        await expect(saveBar(page)).toBeVisible();
        await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
        const content = await page.locator('[data-settings-content]').boundingBox();
        const bar = await saveBar(page).boundingBox();
        expect(content).not.toBeNull();
        expect(bar).not.toBeNull();
        expect((content?.y ?? 0) + (content?.height ?? 0)).toBeLessThanOrEqual((bar?.y ?? 0) + 1);
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        expect(overflow).toBeLessThanOrEqual(1);
    });
}

// The Garden thresholds are sliders and cannot leave their range, so the server does the refusing.
test('a value refused here opens its tab and puts focus on it, wherever Save was pressed', async ({ page }) => {
    await openSettings(page, {}, {
        refuseWrite: () => ({
            status: 422,
            json: { detail: [{ type: 'less_than_equal', loc: ['body', 'garden_naming_threshold'], msg: 'Input should be less than or equal to 0.95', ctx: { le: 0.95 } }] }
        })
    });
    await tabLink(page, 'Identifying birds').click();
    // Garden's switch is under More options; its naming threshold then joins the naming card.
    await openMoreOptions(page);
    await page.getByRole('switch', { name: 'Garden animals' }).click();
    const naming = page.locator('[data-naming-garden]').getByRole('slider', { name: 'Name an animal when this sure which one it is' });
    await naming.fill('0.97');
    await tabLink(page, 'Cameras & connection').click();
    await expect(page.locator('#mqtt-server')).toBeVisible();

    await saveButton(page).click();
    await expect(tabLink(page, 'Identifying birds')).toHaveAttribute('aria-current', 'page');
    await expect(naming).toBeFocused();
    await expect(naming).toHaveAttribute('aria-invalid', 'true');
});

test('a value the server refuses opens its tab and puts focus on it', async ({ page }) => {
    await openSettings(page, {}, {
        refuseWrite: () => ({
            status: 422,
            json: { detail: [{ type: 'value_error', loc: ['body', 'frigate_url'], msg: 'Value error, frigate_url must start with http:// or https://' }] }
        })
    });
    await page.locator('#frigate-url').fill('frigate.lan');
    await tabLink(page, 'Integrations').click();
    await saveButton(page).click();
    await expect(tabLink(page, 'Cameras & connection')).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('#frigate-url')).toBeFocused();
    await expect(page.locator('#frigate-url')).toHaveAttribute('aria-invalid', 'true');
});

test('the save summary and a save problem are announced by separate regions, never one inside the other', async ({ page }) => {
    await openSettings(page, {}, { refuseWrite: () => ({ status: 500, json: { detail: 'Internal Server Error' } }) });
    await page.locator('#mqtt-server').fill('broker.lan');
    await saveButton(page).click();
    // The problem opens the details by itself; the running count stays in the bar.
    const problem = saveDetails(page).locator('[data-save-problem]');
    await expect(problem).toHaveAttribute('role', 'alert');
    const nested = await problem.evaluate((element) => Boolean(element.parentElement?.closest('[aria-live], [role="alert"], [role="status"]')));
    expect(nested).toBe(false);
    const summary = saveBar(page).locator('[data-save-summary]');
    await expect(summary).toHaveAttribute('aria-live', 'polite');
    expect(await summary.evaluate((element) => element.contains(document.querySelector('[data-save-problem]')))).toBe(false);
});

test('a stored secret still shows as stored after its field is typed in and cleared, and stays stored on save', async ({ page }) => {
    const harness = await openSettings(page, { mqtt_auth: true, mqtt_username: 'feeder', mqtt_password: '***REDACTED***' });
    const password = page.locator('#mqtt-password');
    await expect(password).toHaveAttribute('placeholder', '***REDACTED***');
    await password.fill('new-secret');
    await expect(saveBar(page)).toBeVisible();
    await password.fill('');
    await expect(password).toHaveAttribute('placeholder', '***REDACTED***');
    await expect(saveBar(page)).toHaveCount(0);

    await page.locator('#mqtt-server').fill('broker.lan');
    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0]).toEqual({ mqtt_server: 'broker.lan' });
});

test('a refused value inside a collapsed section opens that section and focuses the value', async ({ page }) => {
    await openSettings(page, {}, {
        refuseWrite: () => ({
            status: 422,
            json: { detail: [{ type: 'less_than_equal', loc: ['body', 'garden_motion_confidence'], msg: 'Input should be less than or equal to 0.95', ctx: { le: 0.95 } }] }
        })
    });
    await tabLink(page, 'Identifying birds').click();
    await openMoreOptions(page);
    await page.getByRole('switch', { name: 'Garden animals' }).click();
    const proposal = page.getByRole('slider', { name: 'Suggest a motion photo when this sure it shows an animal' });
    await proposal.fill('0.9');
    const section = page.locator('#garden-section-cameras-toggle');
    await expect(section).toHaveAttribute('aria-expanded', 'true');
    await section.click();
    await expect(section).toHaveAttribute('aria-expanded', 'false');
    // More options closed too: the save opens both, outermost first.
    const more = page.locator('[data-settings-more] > h3 > button');
    await more.click();
    await expect(more).toHaveAttribute('aria-expanded', 'false');

    await saveButton(page).click();
    await expect(more).toHaveAttribute('aria-expanded', 'true');
    await expect(section).toHaveAttribute('aria-expanded', 'true');
    await expect(proposal).toBeFocused();
    await expect(proposal).toHaveAttribute('aria-invalid', 'true');
});

test('a refused eBird value opens Integrations and eBird\'s advanced options, and focuses it', async ({ page }) => {
    await openSettings(page, { ebird_enabled: true, ebird_api_key: '***REDACTED***', ebird_max_results: 25 }, {
        refuseWrite: () => ({
            status: 422,
            json: { detail: [{ type: 'less_than_equal', loc: ['body', 'ebird_max_results'], msg: 'Input should be less than or equal to 200', ctx: { le: 200 } }] }
        })
    });
    await page.locator('#mqtt-server').fill('broker.lan');
    await saveButton(page).click();

    await expect(tabLink(page, 'Integrations')).toHaveAttribute('aria-current', 'page');
    // eBird is on the section's first screen, so its More options stays closed.
    await expect(page.locator('[data-settings-more] > h3 > button')).toHaveAttribute('aria-expanded', 'false');
    const maxResults = page.locator('#ebird-max-results');
    await expect(maxResults).toBeFocused();
    await expect(maxResults).toHaveAttribute('aria-invalid', 'true');
});

test('a refused value inside a collapsed Advanced section on another tab opens it and focuses the value', async ({ page }) => {
    await openSettings(page, { recording_clip_enabled: true }, {
        respond: (path) => path.endsWith('/frigate/recording-clip-capability')
            ? { json: { supported: true, recordings_enabled: true, retention_days: 7, eligible_cameras: ['patio'], ineligible_cameras: {} } }
            : undefined,
        refuseWrite: () => ({
            status: 422,
            json: { detail: [{ type: 'less_than_equal', loc: ['body', 'recording_clip_before_seconds'], msg: 'Input should be less than or equal to 3600', ctx: { le: 3600 } }] }
        })
    });
    await page.locator('#mqtt-server').fill('broker.lan');
    await tabLink(page, 'Integrations').click();
    await saveButton(page).click();
    await expect(tabLink(page, 'Cameras & connection')).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('#recording-clip-before')).toBeFocused();
});

test('Settings says which saved values the container environment undoes at a restart', async ({ page }) => {
    await openSettings(page, { undone_at_restart: ['FRIGATE__MQTT_SERVER'] });
    await expect(page.locator('[data-undone-at-restart]')).toContainText('FRIGATE__MQTT_SERVER');
});

test('Settings warns of nothing while its values match the container environment', async ({ page }) => {
    await openSettings(page, { undone_at_restart: [] });
    await expect(page.locator('[data-undone-at-restart]')).toHaveCount(0);
});
