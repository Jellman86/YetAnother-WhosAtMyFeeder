import { test, expect, type Page } from '@playwright/test';
import { openMoreOptions, openSettings, saveButton, type SettingsHarness } from './settings-page-mock';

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
    expect(harness.writes[0].blocked_labels_base).toEqual([]);
});
