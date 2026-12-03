import { test, expect, type Page } from '@playwright/test';
import { discardButton, openMoreOptions, openSettings, saveButton, type SettingsHarness } from './settings-page-mock';

// Block this species in Needs your call, its Undo, or another tab can change the blocked list while
// Settings is open. An unedited list follows the change; an edited one keeps the edit, and a save
// says which list it was edited from, so the server applies only this tab's additions and removals.

const robin = { common_name: 'European Robin', scientific_name: 'Erithacus rubecula', taxa_id: 13094 };
const pigeon = { common_name: 'Rock Pigeon', scientific_name: 'Columba livia', taxa_id: 3017 };
const sparrow = { common_name: 'Italian Sparrow', scientific_name: 'Passer italiae', taxa_id: 201233 };

type Entry = { common_name: string | null; scientific_name: string | null; taxa_id: number | null };

async function openBlockedList(page: Page) {
    const harness = await openSettings(page, { blocked_species: [robin], blocked_labels: [] }, {
        route: '/settings/identification',
        respond: (path, _method, request) => {
            if (path === '/api/settings/species-names') {
                const { entries } = request.postDataJSON() as { entries: Entry[] };
                return { json: { names: entries.map((entry) => entry.common_name) } };
            }
            if (path === '/api/settings/blocked-species/leftovers') return { json: { species: [], labels: [] } };
            if (path === '/api/species/search') {
                return { json: [{ id: 'Passer italiae', display_name: 'Italian Sparrow', scientific_name: 'Passer italiae', common_name: 'Italian Sparrow', canonical_common_name: 'Italian Sparrow', taxa_id: 201233 }] };
            }
            return undefined;
        }
    });
    await openMoreOptions(page);
    await expect(chips(page)).toHaveCount(1);
    return harness;
}

const chips = (page: Page) => page.locator('#settings-group-detection-blocked-labels [data-blocked-species-chip]');

/** The saved list changes on the server, and the live stream says so. */
async function blockElsewhere(page: Page, harness: SettingsHarness, blocked: Entry[]): Promise<void> {
    harness.changeSaved({ blocked_species: blocked });
    await page.evaluate(() => (window as unknown as { __announceSettingsChanged: (fields: string[]) => void }).__announceSettingsChanged(['blocked_species']));
}

test('an unedited blocked list shows a block made elsewhere without a reload', async ({ page }) => {
    const harness = await openBlockedList(page);

    await blockElsewhere(page, harness, [robin, pigeon]);

    await expect(chips(page)).toHaveCount(2);
    await expect(chips(page).last()).toContainText('Rock Pigeon');
    expect(harness.writes).toEqual([]);
});

test('an edited blocked list keeps the edit, and its save names the list it was edited from', async ({ page }) => {
    const harness = await openBlockedList(page);
    await page.locator('#settings-group-detection-blocked-labels input').first().fill('Passer');
    await page.getByRole('button', { name: /Italian Sparrow/ }).click();
    await expect(chips(page)).toHaveCount(2);

    await blockElsewhere(page, harness, [robin, pigeon]);
    // The notice is read and set aside: the list on screen is still the one being edited.
    await page.waitForTimeout(300);
    await expect(chips(page)).toHaveCount(2);
    await expect(chips(page).last()).toContainText('Italian Sparrow');

    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0].blocked_species).toEqual([robin, sparrow]);
    expect(harness.writes[0].blocked_species_base).toEqual([robin]);
    // The labels were not edited, so they are not sent.
    expect(harness.writes[0]).not.toHaveProperty('blocked_labels');
});

const rockPigeonResult = { id: 'Columba livia', display_name: 'Rock Pigeon', scientific_name: 'Columba livia', common_name: 'Rock Pigeon', canonical_common_name: 'Rock Pigeon', taxa_id: 3017 };

type Held = { release: () => void; reached: Promise<void> };

/** Opens on a saved older free-text label. Searching for it can be held, as a slow lookup is. */
async function openWithLegacyLabel(page: Page, label: string, results: unknown[]) {
    let hold: { release: () => void; reached: () => void } | null = null;
    const harness = await openSettings(page, { blocked_species: [], blocked_labels: [label], personalized_rerank_enabled: false }, {
        route: '/settings/identification',
        respond: async (path, _method, request) => {
            if (path === '/api/settings/species-names') {
                const { entries } = request.postDataJSON() as { entries: Entry[] };
                return { json: { names: entries.map((entry) => entry.common_name) } };
            }
            if (path === '/api/settings/blocked-species/leftovers') return { json: { species: [], labels: [] } };
            if (path === '/api/species/search') {
                const held = hold;
                if (held) {
                    hold = null;
                    held.reached();
                    await new Promise<void>((resolve) => { held.release = resolve; });
                }
                return { json: results };
            }
            return undefined;
        }
    });
    await openMoreOptions(page);
    const holdNextSearch = (): Held => {
        let reached!: () => void;
        const reachedPromise = new Promise<void>((resolve) => { reached = resolve; });
        const held = { release: () => undefined, reached };
        hold = held;
        return { release: () => held.release(), reached: reachedPromise };
    };
    return { harness, holdNextSearch };
}

const learnFromCorrections = (page: Page) => page.getByRole('switch', { name: /Learn from my corrections/ });

test('saving another setting leaves a blocked list it did not edit alone, even one shown from an older label', async ({ page }) => {
    const { harness } = await openWithLegacyLabel(page, 'Rock Pigeon', [rockPigeonResult]);
    // The older label is offered as the species it names.
    await expect(chips(page)).toHaveCount(1);
    await expect(chips(page).first()).toContainText('Rock Pigeon');
    // Another writer removes the label before this tab hears about it.
    harness.changeSaved({ blocked_labels: [] });

    await learnFromCorrections(page).click();
    await saveButton(page).click();

    await expect.poll(() => harness.writes.length).toBe(1);
    const write = harness.writes[0];
    expect(write.personalized_rerank_enabled).toBe(true);
    for (const field of ['blocked_species', 'blocked_labels', 'blocked_species_base', 'blocked_labels_base']) {
        expect(write).not.toHaveProperty(field);
    }
});

test('removing a species shown from an older label removes that label, and nothing else', async ({ page }) => {
    const { harness } = await openWithLegacyLabel(page, 'Rock Pigeon', [rockPigeonResult]);
    await expect(chips(page)).toHaveCount(1);

    await chips(page).first().getByRole('button').click();
    await expect(chips(page)).toHaveCount(0);
    await saveButton(page).click();

    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0].blocked_labels).toEqual([]);
    expect(harness.writes[0].blocked_labels_base).toEqual(['Rock Pigeon']);
    expect(harness.writes[0]).not.toHaveProperty('blocked_species');
});

test('a block made elsewhere while a save is finishing still reaches the list', async ({ page }) => {
    const { harness, holdNextSearch } = await openWithLegacyLabel(page, 'Mystery finch', []);
    await expect(page.locator('#settings-group-detection-blocked-labels')).toContainText('Mystery finch');
    await expect(chips(page)).toHaveCount(0);

    // The save reads the settings back, and its lookup of the older label is slow.
    const held = holdNextSearch();
    await learnFromCorrections(page).click();
    await saveButton(page).click();
    await held.reached;
    harness.changeSaved({ blocked_species: [robin] });
    await page.evaluate(() => (window as unknown as { __announceSettingsChanged: (fields: string[]) => void }).__announceSettingsChanged(['blocked_species']));
    held.release();

    await expect(chips(page)).toHaveCount(1);
    await expect(chips(page).first()).toContainText('European Robin');
});

test('a change made elsewhere while the list is edited waits, and shows once the edit is discarded', async ({ page }) => {
    const harness = await openBlockedList(page);
    await page.locator('#settings-group-detection-blocked-labels input').first().fill('Passer');
    await page.getByRole('button', { name: /Italian Sparrow/ }).click();
    await expect(chips(page)).toHaveCount(2);

    // Another tab unblocks the robin while this one has the sparrow staged.
    await blockElsewhere(page, harness, []);
    // The staged edit is left as it is.
    await page.waitForTimeout(300);
    await expect(chips(page)).toHaveCount(2);

    await discardButton(page).click();

    await expect(chips(page)).toHaveCount(0);
    expect(harness.writes).toEqual([]);
});
