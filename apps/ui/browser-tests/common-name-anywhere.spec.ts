import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Locator, type Page } from '@playwright/test';
import { replayFeeder, settled } from './accessibility-mock';

/**
 * An owner names a species from any place that opens its details, not only from a record (#1326):
 * Notable nearby, the Leaderboard's heard birds and Audio history, where the bird may never have
 * been photographed. The stand-in server keeps the names it is given and, like the real one, gives
 * them back wherever the species is named, so a page shows a new name only if it read it again.
 */

const HEARD_SPECIES: Record<string, string> = {
    Dunnock: 'Prunella modularis',
    'Eurasian Blue Tit': 'Cyanistes caeruleus',
    'Eurasian Jay': 'Garrulus glandarius',
    'Song Thrush': 'Turdus philomelos',
    'Long-tailed Tit': 'Aegithalos caudatus'
};

const EBIRD_ON = {
    ebird_enabled: true,
    enrichment_mode: 'per_enrichment',
    enrichment_rarity_source: 'ebird',
    enrichment_sightings_source: 'ebird'
};

const NOTABLE = [
    { species_code: 'snogoo', common_name: 'Snow Goose', scientific_name: 'Anser caerulescens', location_name: 'Mill Lake', observed_at: '2026-11-13 13:43', how_many: 1, lat: 43.1, lng: -85.5, obs_valid: true, obs_reviewed: true, thumbnail_url: null },
    { species_code: 'mystery', common_name: 'Unlisted bird', scientific_name: null, location_name: 'Mill Lake', observed_at: '2026-11-12 10:00', how_many: 1, lat: 43.1, lng: -85.5, obs_valid: true, obs_reviewed: true, thumbnail_url: null }
];

interface Server {
    /** The owner's names, by scientific name. */
    names: Map<string, string>;
    /** Every read or change of a name, as `METHOD scientific name`. */
    nameRequests: string[];
    /** Answers the next change of a name with this instead of making it. */
    refuseNextChange: { status: number } | null;
    /** Answers reads of a name with this status until cleared. */
    refuseReads: number | null;
    /** Holds changes of a name until released. */
    hold: Promise<void> | null;
}

function renamed(json: unknown, names: Map<string, string>, audio: boolean): unknown {
    if (Array.isArray(json)) return json.map((item) => renamed(item, names, audio));
    if (!json || typeof json !== 'object') return json;
    const item = Object.fromEntries(Object.entries(json).map(([key, value]) => [key, renamed(value, names, audio)]));
    if (audio && typeof item.species === 'string') {
        const scientific = (item.scientific_name as string | undefined) ?? HEARD_SPECIES[item.species] ?? null;
        return { ...item, scientific_name: scientific, species: names.get(scientific ?? '') ?? item.species };
    }
    const own = typeof item.scientific_name === 'string' ? names.get(item.scientific_name) : undefined;
    return own && 'common_name' in item ? { ...item, common_name: own } : item;
}

async function feeder(page: Page, path: string, options: { guest?: boolean; width?: number; theme?: 'light' | 'dark' } = {}): Promise<Server> {
    const server: Server = { names: new Map(), nameRequests: [], refuseNextChange: null, refuseReads: null, hold: null };
    await replayFeeder(page, options.theme ?? 'light', {}, (json, url) => {
        if (url.pathname === '/api/auth/status') {
            const guest = options.guest ? { auth_required: true, is_authenticated: false, public_access_enabled: true } : {};
            return { ...(json as object), ...EBIRD_ON, ...guest };
        }
        if (url.pathname === '/api/settings') return { ...(json as object), ...EBIRD_ON };
        return renamed(json, server.names, url.pathname.startsWith('/api/audio/'));
    });
    const ebird = (results: unknown[]) => ({ status: 'ok', species_code: null, warning: null, results: renamed(results, server.names, false) });
    await page.route((url) => url.pathname === '/api/ebird/notable', (route) => route.fulfill({ json: ebird(NOTABLE) }));
    await page.route((url) => url.pathname === '/api/ebird/nearby', (route) => route.fulfill({ json: ebird([]) }));
    await page.route((url) => url.pathname === '/api/species/common-name-override', async (route) => {
        const request = route.request();
        const method = request.method();
        const body = method === 'PUT' ? (request.postDataJSON() as { scientific_name: string; common_name: string }) : null;
        const scientific = body?.scientific_name ?? new URL(request.url()).searchParams.get('scientific_name') ?? '';
        server.nameRequests.push(`${method} ${scientific}`);
        if (method === 'GET' && server.refuseReads) return route.fulfill({ status: server.refuseReads, json: { detail: 'No' } });
        if (method !== 'GET') {
            if (server.hold) await server.hold;
            if (server.refuseNextChange) {
                const { status } = server.refuseNextChange;
                server.refuseNextChange = null;
                return route.fulfill({ status, json: { detail: 'No' } });
            }
            if (body) server.names.set(scientific, body.common_name);
            else server.names.delete(scientific);
        }
        const original = Object.entries(HEARD_SPECIES).find(([, name]) => name === scientific)?.[0]
            // The name sources disagree on spelling: the app's own lists, not eBird's, answer for a bird never heard.
            ?? NOTABLE.find((item) => item.scientific_name === scientific)?.common_name.toLowerCase() ?? null;
        const manual = server.names.get(scientific) ?? null;
        return route.fulfill({ json: {
            status: 'ok', scientific_name: scientific, provider_common_name: original, original_common_name: original,
            manual_common_name: manual, effective_common_name: manual ?? original
        } });
    });
    // A record exists only for the birds the camera saw; the others answer 404, as the fixture does.
    await page.route((url) => ['/api/species/Eurasian Blue Tit/stats', '/api/species/Cyanistes caeruleus/stats'].includes(decodeURIComponent(url.pathname)), (route) => route.fulfill({ json: {
        species_name: 'Eurasian Blue Tit', scientific_name: 'Cyanistes caeruleus', common_name: 'Eurasian Blue Tit', taxa_id: 144849,
        total_sightings: 161, first_seen: '2026-10-18T07:08:46Z', last_seen: '2026-11-14T09:13:56Z',
        avg_confidence: 0.9, min_confidence: 0.7, max_confidence: 0.99, cameras: [], recent_sightings: [],
        hourly_distribution: Array(24).fill(0), daily_distribution: Array(7).fill(0), monthly_distribution: Array(12).fill(0)
    } }));
    await page.setViewportSize({ width: options.width ?? 1440, height: options.width ? 740 : 950 });
    await page.goto(path);
    return server;
}

const details = (page: Page): Locator => page.getByRole('dialog').filter({ has: page.locator('#modal-title') });
const renameButton = (scope: Locator): Locator => scope.getByRole('button', { name: 'Change the common name' });
const nameInput = (scope: Locator): Locator => scope.getByRole('textbox', { name: 'Common name' });

async function rename(page: Page, to: string): Promise<void> {
    await renameButton(details(page)).click();
    await expect(nameInput(details(page))).toBeFocused();
    await nameInput(details(page)).fill(to);
    await details(page).getByRole('button', { name: 'Save', exact: true }).click();
    await expect(details(page).getByRole('heading', { name: to, exact: true, level: 2 })).toBeVisible();
}

async function reset(page: Page, original: string): Promise<void> {
    await renameButton(details(page)).click();
    await details(page).getByRole('button', { name: `Go back to ${original}` }).click();
    await expect(details(page).getByRole('heading', { name: original, exact: true, level: 2 })).toBeVisible();
}

async function markPage(page: Page): Promise<void> {
    await page.evaluate(() => { (window as { stillThisPage?: boolean }).stillThisPage = true; });
}

async function expectSamePage(page: Page): Promise<void> {
    expect(await page.evaluate(() => (window as { stillThisPage?: boolean }).stillThisPage)).toBe(true);
}

test('a Notable nearby bird takes a new name where it stands, and gives it back', async ({ page }) => {
    const server = await feeder(page, '/');
    const notable = page.locator('[data-dashboard-notable-nearby]');
    const card = notable.getByRole('button', { name: /Snow Goose/ });
    await expect(card).toBeVisible({ timeout: 15000 });
    await markPage(page);
    await card.click();

    await rename(page, 'Our goose');
    expect([...server.names]).toEqual([['Anser caerulescens', 'Our goose']]);
    await expect(notable.getByText('Our goose', { exact: true })).toBeVisible();
    await expect(notable.getByText('Snow Goose', { exact: true })).toHaveCount(0);

    await reset(page, 'Snow Goose');
    expect(server.names.size).toBe(0);
    await expect(notable.getByText('Snow Goose', { exact: true })).toBeVisible();
    await expect(notable.getByText('Our goose', { exact: true })).toHaveCount(0);

    // The card kept its place while its name changed, so closing returns to it.
    await page.keyboard.press('Escape');
    await expect(details(page)).toHaveCount(0);
    await expect(notable.getByRole('button', { name: /Snow Goose/ })).toBeFocused();
    await expectSamePage(page);
});

test('a bird only ever heard takes a new name from the Leaderboard', async ({ page }) => {
    await feeder(page, '/species');
    const rankings = page.locator('[data-leaderboard-rankings]');
    await expect(rankings.getByText('Great Tit', { exact: true }).first()).toBeVisible({ timeout: 15000 });
    await page.getByRole('button', { name: 'Heard', exact: true }).click();
    const row = rankings.getByRole('button', { name: /Song Thrush/ });
    await expect(row).toBeVisible();
    await markPage(page);
    await row.click();

    await rename(page, 'Our thrush');
    await expect(rankings.getByText('Our thrush', { exact: true })).toBeVisible();
    await expect(rankings.getByText('Song Thrush', { exact: true })).toHaveCount(0);

    await page.keyboard.press('Escape');
    await expect(rankings.getByRole('button', { name: /Our thrush/ })).toBeFocused();
    await rankings.getByRole('button', { name: /Our thrush/ }).click();
    await reset(page, 'Song Thrush');
    await expect(rankings.getByText('Song Thrush', { exact: true })).toBeVisible();
    await expectSamePage(page);
});

test('a name given to a bird in view keeps the figure its row showed', async ({ page }) => {
    await feeder(page, '/species');
    const rankings = page.locator('[data-leaderboard-rankings]');
    const row = rankings.getByRole('button', { name: /Eurasian Blue Tit/ });
    await expect(row).toBeVisible({ timeout: 15000 });
    await row.click();
    await expect(renameButton(details(page))).toBeVisible();
    const figure = details(page).locator('[data-species-row-figure]');
    await expect(figure).toHaveCount(1);
    const shown = await figure.textContent();
    await rename(page, 'Our blue tit');
    await expect(rankings.getByText('Our blue tit', { exact: true })).toBeVisible();
    expect(await figure.textContent()).toBe(shown);
});

test('two birds given one name keep their own details and are renamed apart', async ({ page }) => {
    const server = await feeder(page, '/audio');
    server.names.set('Prunella modularis', 'Little brown bird');
    server.names.set('Cyanistes caeruleus', 'Little brown bird');
    // Asked by that name, the server can only answer for one of them.
    await page.route((url) => decodeURIComponent(url.pathname) === '/api/species/Little brown bird/stats', (route) => route.fulfill({ json: {
        species_name: 'Dunnock', scientific_name: 'Prunella modularis', common_name: 'Little brown bird', total_sightings: 5,
        first_seen: null, last_seen: null, avg_confidence: 0.9, min_confidence: 0.7, max_confidence: 0.99, cameras: [], recent_sightings: [],
        hourly_distribution: Array(24).fill(0), daily_distribution: Array(7).fill(0), monthly_distribution: Array(12).fill(0)
    } }));
    await page.route((url) => decodeURIComponent(url.pathname) === '/api/species/Little brown bird/info', (route) => route.fulfill({ json: {
        title: 'Little brown bird', description: null, extract: null, thumbnail_url: null, scientific_name: null
    } }));
    await page.reload();
    const log = page.locator('[data-audio-history-log]');
    // The newest call in the recording is a Eurasian Blue Tit.
    await log.locator('[data-audio-call-species]').first().click({ timeout: 15000 });
    await expect(details(page).getByText('Cyanistes caeruleus', { exact: true }).first()).toBeVisible();
    await expect(details(page).locator('[data-species-record-summary]')).toContainText('161');
    await rename(page, 'Little blue bird');
    expect(server.names.get('Cyanistes caeruleus')).toBe('Little blue bird');
    expect(server.names.get('Prunella modularis')).toBe('Little brown bird');
});

test('the record renames the whole species with the same editor', async ({ page }) => {
    const server = await feeder(page, '/events');
    const cards = page.locator('main').getByText('House Sparrow', { exact: true });
    await expect(cards.first()).toBeVisible({ timeout: 15000 });
    await settled(page);
    const shown = await cards.count();
    await markPage(page);
    await page.locator('[data-detection-card]').filter({ hasText: 'House Sparrow' }).first().getByRole('button').first().click();
    const record = page.locator('[data-detection-detail-modal]');
    await record.locator('[data-detection-more-actions]').click({ timeout: 15000 });
    await renameButton(record).click();
    await nameInput(record).fill('Our sparrow');
    await page.keyboard.press('Enter');
    await expect(record.getByRole('heading', { name: 'Our sparrow', exact: true })).toBeVisible();
    expect([...server.names]).toEqual([['Passer domesticus', 'Our sparrow']]);
    await page.keyboard.press('Escape');
    await expect(record).toHaveCount(0);
    await expect(page.locator('main').getByText('Our sparrow', { exact: true })).toHaveCount(shown);
    await expect(cards).toHaveCount(0);
    await expectSamePage(page);
});

test('a call in Audio history opens its species, which can be named there', async ({ page }) => {
    await feeder(page, '/audio');
    const log = page.locator('[data-audio-history-log]');
    const call = log.getByRole('button', { name: 'Eurasian Blue Tit', exact: true }).first();
    await expect(call).toBeVisible({ timeout: 15000 });
    await markPage(page);
    await call.click();

    await rename(page, 'Our blue tit');
    await expect(log.getByText('Our blue tit', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('Eurasian Blue Tit', { exact: true })).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(log.getByRole('button', { name: 'Our blue tit', exact: true }).first()).toBeFocused();

    await page.locator('[data-audio-top-species-button]').filter({ hasText: 'Dunnock' }).click();
    await rename(page, 'Our dunnock');
    await expect(page.locator('[data-audio-top-species-button]').filter({ hasText: 'Our dunnock' })).toBeVisible();
    await reset(page, 'Dunnock');
    await expect(page.locator('[data-audio-top-species-button]').filter({ hasText: 'Our dunnock' })).toHaveCount(0);
    await expectSamePage(page);
});

test('the editor works from the keyboard and says when there is nothing to save', async ({ page }) => {
    const server = await feeder(page, '/');
    await page.locator('[data-dashboard-notable-nearby]').getByRole('button', { name: /Snow Goose/ }).click({ timeout: 15000 });
    const dialog = details(page);
    await renameButton(dialog).focus();
    await page.keyboard.press('Enter');
    const input = nameInput(dialog);
    await expect(input).toBeFocused();
    await expect(input).toHaveValue('Snow Goose');
    await expect(dialog.getByRole('button', { name: /Go back to/ })).toHaveCount(0);

    // Emptied, it says what is missing instead of offering a Save that does nothing.
    await input.fill('   ');
    await expect(dialog.getByText('Type a name to save it.')).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
    await page.keyboard.press('Enter');

    // Escape leaves the editor, not the species, and drops what was typed.
    await page.keyboard.press('Escape');
    await expect(input).toHaveCount(0);
    await expect(dialog).toBeVisible();
    await expect(renameButton(dialog)).toBeFocused();

    // Saving the name it already has asks for nothing.
    await page.keyboard.press('Enter');
    await expect(input).toHaveValue('Snow Goose');
    await page.keyboard.press('Enter');
    await expect(input).toHaveCount(0);
    expect(server.nameRequests.filter((request) => !request.startsWith('GET'))).toEqual([]);

    await page.keyboard.press('Enter');
    await expect(input).toBeFocused();
    await input.fill('Our goose');
    await page.keyboard.press('Enter');
    await expect(dialog.getByRole('heading', { name: 'Our goose', level: 2 })).toBeVisible();
    await expect(renameButton(dialog)).toBeFocused();
});

test('a name being saved says so, and one that fails keeps what was typed', async ({ page }) => {
    const server = await feeder(page, '/');
    await page.locator('[data-dashboard-notable-nearby]').getByRole('button', { name: /Snow Goose/ }).click({ timeout: 15000 });
    const dialog = details(page);
    let release: () => void = () => {};
    server.hold = new Promise((resolve) => { release = resolve; });
    server.refuseNextChange = { status: 500 };
    await renameButton(dialog).click();
    await nameInput(dialog).fill('Our goose');
    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(dialog.getByRole('button', { name: 'Saving…', exact: true })).toBeDisabled();
    release();
    server.hold = null;

    await expect(dialog.locator('[data-common-name-editor]').getByRole('alert')).toContainText('The new name was not saved, so the old one still stands.');
    await expect(nameInput(dialog)).toHaveValue('Our goose');
    await expect(dialog.getByRole('heading', { name: 'Snow Goose', level: 2 })).toBeVisible();

    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(dialog.getByRole('heading', { name: 'Our goose', level: 2 })).toBeVisible();

    server.refuseReads = 500;
    await renameButton(dialog).click();
    await expect(dialog.getByText('The saved name could not be read, so it cannot be changed yet.')).toBeVisible();
    // Escape while open on a read failure closes only the editor, not the species dialog.
    await page.keyboard.press('Escape');
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText('The saved name could not be read, so it cannot be changed yet.')).toHaveCount(0);
    await renameButton(dialog).click();
    await expect(dialog.getByText('The saved name could not be read, so it cannot be changed yet.')).toBeVisible();
    server.refuseReads = null;
    await dialog.locator('[data-common-name-editor]').getByRole('button', { name: 'Retry' }).click();
    await expect(nameInput(dialog)).toHaveValue('Our goose');
});

test('two heard birds sharing one custom name both stay visible on Leaderboard > Heard and query info by scientific name', async ({ page }) => {
    const server = await feeder(page, '/species');
    server.names.set('Erithacus rubecula', 'Garden Bird');
    server.names.set('Prunella modularis', 'Garden Bird');
    const infoQueries: string[] = [];
    await page.route((url) => url.pathname.includes('/api/species/') && url.pathname.endsWith('/info'), (route) => {
        infoQueries.push(route.request().url());
        return route.fulfill({
            json: { title: 'Dunnock', description: null, extract: null, thumbnail_url: null, scientific_name: 'Prunella modularis' }
        });
    });
    await page.reload();
    await page.getByRole('button', { name: 'Heard', exact: true }).click({ timeout: 15000 });
    const rankings = page.locator('[data-leaderboard-rankings]');
    const sharedRows = rankings.getByRole('button', { name: /Garden Bird/ });
    await expect(sharedRows).toHaveCount(2, { timeout: 15000 });
    // Click the Dunnock row specifically (scientific_name Prunella modularis).
    await rankings.getByRole('button', { name: /Prunella modularis/ }).click();
    await expect(details(page).getByText('Prunella modularis', { exact: true }).first()).toBeVisible();
    await expect.poll(() => infoQueries.some((url) => url.includes('scientific_name=Prunella+modularis') || url.includes('scientific_name=Prunella%20modularis'))).toBe(true);
});

test('a bird without a scientific name says why it cannot be renamed', async ({ page }) => {
    const server = await feeder(page, '/');
    await page.locator('[data-dashboard-notable-nearby]').getByRole('button', { name: /Unlisted bird/ }).click({ timeout: 15000 });
    await expect(details(page).getByText('This bird has no scientific name here, so its common name cannot be changed.')).toBeVisible();
    await expect(renameButton(details(page))).toHaveCount(0);
    expect(server.nameRequests).toEqual([]);
});

test('a guest sees the species without a way to rename it', async ({ page }) => {
    const server = await feeder(page, '/audio', { guest: true });
    await page.locator('[data-audio-top-species-button]').filter({ hasText: 'Dunnock' }).click({ timeout: 15000 });
    await expect(details(page).getByRole('heading', { name: 'Dunnock', level: 2 })).toBeVisible();
    await settled(page);
    await expect(renameButton(details(page))).toHaveCount(0);
    await expect(details(page).locator('[data-common-name-editor]')).toHaveCount(0);
    expect(server.nameRequests).toEqual([]);
});

for (const theme of ['light', 'dark'] as const) {
    test(`the editor fits a narrow ${theme} screen and passes the accessibility check`, async ({ page }) => {
        await feeder(page, '/audio', { width: 320, theme });
        await page.locator('[data-audio-top-species-button]').filter({ hasText: 'Dunnock' }).click({ timeout: 15000 });
        await rename(page, 'A name long enough to need a second line on a phone');
        await renameButton(details(page)).click();
        const editor = details(page).locator('[data-common-name-editor]');
        await expect(nameInput(editor)).toBeFocused();
        for (const control of await editor.getByRole('button').all()) {
            const box = await control.boundingBox();
            expect(box!.height).toBeGreaterThanOrEqual(44);
            expect(box!.x + box!.width).toBeLessThanOrEqual(320);
        }
        expect(await editor.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
        await settled(page);
        const scan = await new AxeBuilder({ page }).include('[data-common-name-editor]').withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze();
        expect(scan.violations).toEqual([]);
    });
}
