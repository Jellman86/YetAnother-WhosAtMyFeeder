import { test, expect, type Page, type Request } from '@playwright/test';
import { openMoreOptions, openSettings, saveBar, saveButton } from './settings-page-mock';

// A blocked species keeps the name it was saved with, because blocking matches on it. The chips show
// each species in the language on screen, read from the server, and follow a change of language
// without a reload (#1165). An entry with no identity shows the name it was saved with.

const titmouse = { common_name: 'Американская гренадерка', scientific_name: 'Baeolophus bicolor', taxa_id: 13632 };
const martin = { common_name: 'Eurasian Crag Martin', scientific_name: 'Ptyonoprogne rupestris', taxa_id: null };
const starling = { common_name: 'Tristrams starling', scientific_name: null, taxa_id: null };
const NAMES = '/api/settings/species-names';

const SHOWN: Record<string, Record<string, string>> = {
    en: { 'Baeolophus bicolor': 'Tufted Titmouse', 'Ptyonoprogne rupestris': 'Eurasian Crag Martin', 'Passer italiae': 'Italian Sparrow' },
    it: { 'Baeolophus bicolor': 'Cincia bicolore', 'Ptyonoprogne rupestris': 'Rondine montana', 'Passer italiae': "Passera d'Italia" }
};

type Entry = { common_name: string | null; scientific_name: string | null; taxa_id: number | null };

function namesFor(request: Request): { json: { names: (string | null)[] } } {
    const language = (request.headers()['accept-language'] ?? 'en').slice(0, 2);
    const { entries } = request.postDataJSON() as { entries: Entry[] };
    return { json: { names: entries.map((entry) => SHOWN[language]?.[entry.scientific_name ?? ''] ?? null) } };
}

async function openBlockedList(page: Page, asked: string[] = []) {
    page.on('request', (request) => {
        if (new URL(request.url()).pathname === NAMES) asked.push(request.headers()['accept-language'] ?? '');
    });
    const harness = await openSettings(page, { blocked_species: [titmouse, martin, starling], blocked_labels: [] }, {
        route: '/settings/identification',
        respond: (path, _method, request) => {
            if (path === NAMES) return namesFor(request);
            if (path === '/api/settings/blocked-species/leftovers') return { json: { species: [], labels: [] } };
            if (path === '/api/species/search') {
                return { json: [{ id: 'Passer italiae', display_name: 'Passer italiae', scientific_name: 'Passer italiae', common_name: "Passera d'Italia", canonical_common_name: 'Italian Sparrow', taxa_id: 201233 }] };
            }
            return undefined;
        }
    });
    await openMoreOptions(page);
    await expect(page.locator('#settings-group-detection-blocked-labels')).toBeVisible();
    return harness;
}

const chips = (page: Page) => page.locator('#settings-group-detection-blocked-labels [data-blocked-species-chip]');

async function chooseLanguage(page: Page, language: string): Promise<void> {
    await page.evaluate((value) => (window as unknown as { __setAppLocale: (value: string) => Promise<boolean> }).__setAppLocale(value), language);
    await expect(page.locator('html')).toHaveAttribute('lang', language);
}

async function chooseItalian(page: Page): Promise<void> {
    await page.evaluate(() => { (window as { stillThisPage?: boolean }).stillThisPage = true; });
    await chooseLanguage(page, 'it');
}

test('each blocked species is shown in the language on screen, and one with no identity under its saved name', async ({ page }) => {
    await openBlockedList(page);

    await expect(chips(page)).toHaveText([
        'Tufted Titmouse (Baeolophus bicolor)',
        'Eurasian Crag Martin (Ptyonoprogne rupestris)',
        'Tristrams starling'
    ]);
});

test('changing the language renames the chips without a reload, and leaves the saved list unchanged', async ({ page }) => {
    const asked: string[] = [];
    const harness = await openBlockedList(page, asked);
    await expect(chips(page).first()).toHaveText('Tufted Titmouse (Baeolophus bicolor)');

    await chooseItalian(page);

    await expect(chips(page)).toHaveText([
        'Cincia bicolore (Baeolophus bicolor)',
        'Rondine montana (Ptyonoprogne rupestris)',
        'Tristrams starling'
    ]);
    expect(await page.evaluate(() => (window as { stillThisPage?: boolean }).stillThisPage)).toBe(true);
    expect(asked.filter((language) => language.startsWith('it'))).toHaveLength(1);
    // Showing a name is not an edit: nothing waits to be saved, and nothing was written.
    await expect(saveBar(page)).toHaveCount(0);
    expect(harness.writes).toEqual([]);
    // The remove button is named as its chip is shown.
    await expect(page.getByRole('button', { name: /Cincia bicolore \(Baeolophus bicolor\)/ })).toBeVisible();
});

test('a species blocked in Italian is saved under the name it has in every language', async ({ page }) => {
    const harness = await openBlockedList(page);
    await chooseItalian(page);

    await page.locator('#settings-group-detection-blocked-labels input').first().fill('Passer');
    await page.getByRole('button', { name: /Passera d'Italia/ }).click();

    await expect(chips(page).last()).toHaveText("Passera d'Italia (Passer italiae)");
    await chooseLanguage(page, 'en');
    await expect(chips(page).last()).toHaveText('Italian Sparrow (Passer italiae)');
    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(1);
    const saved = harness.writes[0].blocked_species as Entry[];
    expect(saved.at(-1)).toEqual({ common_name: 'Italian Sparrow', scientific_name: 'Passer italiae', taxa_id: 201233 });
    // The entries already saved keep the names they were saved with.
    expect(saved.slice(0, 3)).toEqual([titmouse, martin, starling]);
});
