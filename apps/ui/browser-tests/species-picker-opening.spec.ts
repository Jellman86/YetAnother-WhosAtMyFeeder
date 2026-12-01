import { test, expect, type Locator, type Page } from '@playwright/test';

// Both "which species is it?" pickers open on the species this feeder has recorded and nothing
// else (#1175): "Needs your call" and "Pick a different species" on the full record.

type Species = { id: string; display_name: string; scientific_name: string; common_name: string };
const species = (common: string, scientific: string): Species => ({ id: scientific, display_name: scientific, scientific_name: scientific, common_name: common });
const dunnock = species('Dunnock', 'Prunella modularis');
const robin = species('European Robin', 'Erithacus rubecula');
const blueTit = species('Eurasian Blue Tit', 'Cyanistes caeruleus');
const goldcrest = species('Goldcrest', 'Regulus regulus');
// What the model knows but this feeder has never recorded. The opening list must never offer it.
const modelOnly = ['Aaa model label', 'Abbott\'s Babbler'];

type Opening = { status?: number; results: Species[]; typedDelayMs?: number };

async function serve(page: Page, opening: Opening): Promise<void> {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const url = new URL(route.request().url());
        const path = url.pathname;
        if (path === '/api/species/search') {
            const query = url.searchParams.get('q') ?? '';
            if (!query) return route.fulfill({ status: opening.status ?? 200, json: opening.results });
            if (opening.typedDelayMs) await new Promise(resolve => setTimeout(resolve, opening.typedDelayMs));
            return route.fulfill({ json: /gold|regulus/i.test(query) ? [goldcrest] : [] }).catch(() => undefined);
        }
        // The raw label list stands in only for a failed typed search, never for the opening list.
        if (path === '/api/classifier/labels') return route.fulfill({ json: { labels: modelOnly } });
        if (path.endsWith('.jpg')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240"><rect width="320" height="240" fill="#334155"/></svg>' });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (path.startsWith('/api/audio/context/') || path.includes('/conversation')) return route.fulfill({ json: [] });
        if (path.endsWith('/classifier/status')) return route.fulfill({ json: { ready: true } });
        return route.fulfill({ json: {} });
    });
}

async function openQueue(page: Page, opening: Opening): Promise<Locator> {
    await serve(page, opening);
    await page.goto('/browser-tests/review-media.html?surface=queue', { waitUntil: 'domcontentloaded' });
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('searchbox', { name: 'Search species' })).toBeVisible();
    return dialog;
}

async function openRecordPicker(page: Page, opening: Opening): Promise<Locator> {
    await serve(page, opening);
    await page.goto('/browser-tests/review-media.html?surface=record', { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: 'Pick a different species', exact: true }).click();
    const picker = page.getByRole('dialog', { name: 'Pick a different species' });
    await expect(picker).toBeVisible();
    return picker;
}

test.describe('Needs your call', () => {
    test('opens on this feeder\'s species only, then searches every species', async ({ page }) => {
        const dialog = await openQueue(page, { results: [dunnock, robin, blueTit] });
        await expect(dialog.getByText('Seen at this feeder', { exact: true })).toBeVisible();
        const choices = dialog.getByRole('list', { name: 'Seen at this feeder' }).getByRole('button');
        // The queue's own species (a Eurasian Blue Tit) is left out: confirming it has its own button.
        await expect(choices).toHaveText([/^Dunnock\s*Prunella modularis\s*Identify$/, /^European Robin\s*Erithacus rubecula\s*Identify$/]);
        for (const label of modelOnly) await expect(dialog).not.toContainText(label);

        await dialog.getByRole('searchbox', { name: 'Search species' }).fill('Goldcrest');
        await expect(dialog.getByText('All species', { exact: true })).toBeVisible();
        await expect(dialog.getByRole('button', { name: 'Goldcrest Regulus regulus Identify', exact: true })).toBeVisible();
    });

    test('with no history says nothing is recorded yet and points at the search', async ({ page }) => {
        const dialog = await openQueue(page, { results: [] });
        await expect(dialog).toContainText('No species recorded yet. Search the full list above.');
    });

    test('when the only species recorded is the capture\'s own, says no other species', async ({ page }) => {
        const dialog = await openQueue(page, { results: [blueTit] });
        await expect(dialog).toContainText('No other species recorded yet. Search the full list above.');
        await expect(dialog).not.toContainText('No species recorded yet.');
    });
});

test.describe('Pick a different species', () => {
    test('opens on this feeder\'s species only, then searches every species', async ({ page }) => {
        const picker = await openRecordPicker(page, { results: [dunnock, robin, blueTit] });
        await expect(picker.getByText('Seen at this feeder', { exact: true })).toBeVisible();
        await expect(picker.getByRole('button', { name: /^Dunnock Prunella modularis$/ })).toBeVisible();
        await expect(picker.getByRole('button', { name: /^European Robin Erithacus rubecula$/ })).toBeVisible();
        // The record's own species (a Eurasian Blue Tit) is left out: the picker is for a different one.
        await expect(picker).not.toContainText('Eurasian Blue Tit');
        for (const label of modelOnly) await expect(picker).not.toContainText(label);

        await picker.getByRole('textbox', { name: 'Search species…' }).fill('Goldcrest');
        await expect(picker.getByText('All species', { exact: true })).toBeVisible();
        await expect(picker.getByRole('button', { name: /^Goldcrest Regulus regulus$/ })).toBeVisible();
    });

    test('with no history says nothing is recorded yet and points at the search', async ({ page }) => {
        const picker = await openRecordPicker(page, { results: [] });
        await expect(picker).toContainText('No species recorded yet. Search the full list above.');
        await expect(picker).not.toContainText('No matching species found');
    });

    test('when the only species recorded is the record\'s own, says no other species', async ({ page }) => {
        const picker = await openRecordPicker(page, { results: [blueTit] });
        await expect(picker).toContainText('No other species recorded yet. Search the full list above.');
        await expect(picker.getByRole('button', { name: /^Eurasian Blue Tit/ })).toHaveCount(0);
    });

    test('a typed search that answers after the field is cleared does not land under Seen at this feeder', async ({ page }) => {
        const picker = await openRecordPicker(page, { results: [dunnock, robin, blueTit], typedDelayMs: 1500 });
        await expect(picker.getByRole('button', { name: /^Dunnock Prunella modularis$/ })).toBeVisible();
        const search = picker.getByRole('textbox', { name: 'Search species…' });
        const typedAnswer = page.waitForResponse(response => new URL(response.url()).searchParams.get('q') === 'Goldcrest');
        await search.fill('Goldcrest');
        await page.waitForRequest(request => new URL(request.url()).searchParams.get('q') === 'Goldcrest');
        await search.fill('');
        await expect(picker.getByRole('button', { name: /^Dunnock Prunella modularis$/ })).toBeVisible();
        await typedAnswer;
        // Let the late answer be read and rendered before checking it was dropped.
        await page.evaluate(() => new Promise(resolve => setTimeout(() => requestAnimationFrame(() => resolve(null)), 200)));
        await expect(picker.getByText('Seen at this feeder', { exact: true })).toBeVisible();
        await expect(picker.getByRole('button', { name: /^Goldcrest/ })).toHaveCount(0);
        await expect(picker.getByRole('button', { name: /^European Robin Erithacus rubecula$/ })).toBeVisible();
    });

    test('when this feeder\'s species cannot load, says so instead of offering model labels', async ({ page }) => {
        const picker = await openRecordPicker(page, { status: 503, results: [] });
        await expect(picker).toContainText("Couldn't load this feeder's species. Search the full list above.");
        for (const label of modelOnly) await expect(picker).not.toContainText(label);
    });
});
