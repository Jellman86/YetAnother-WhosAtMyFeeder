import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Locator, type Page } from '@playwright/test';
import type { GardenCapture } from '../src/lib/api/garden';
import { liveVisitors } from '../src/lib/test-support/live-visitors';
import { settled } from './accessibility-mock';
import { NUTCRACKER, openFamilyTree, taxonId, type FamilyTreeOptions, type FamilyTreeRequests } from './family-tree-mock';

/**
 * The family tree page in the real app, on a feeder shaped like a live one: what it draws from one
 * read, choosing and comparing, search, the switches, its address, guests and failures, and the
 * ways in and back. What is drawn, lit and said is decided in `src/lib/taxonomy` and tested there.
 */
const READY = { timeout: 15_000 };
const ROBIN = taxonId('Erithacus rubecula');
const DUNNOCK = taxonId('Prunella modularis');
const FOX = taxonId('Vulpes vulpes');
const SWIFT = taxonId('Apus apus');
const DEER = taxonId('Cervidae');
const SPARROW = taxonId('Passer domesticus');

/** A fox as the Garden API returns it, identified and confirmed. Its links carry the server's hex id. */
const SEEN_AT = new Date(Date.now() - 3_600_000).toISOString();
const GARDEN_FOX: GardenCapture = {
    id: 'f0'.padEnd(32, '0'), camera: 'garden', frigate_label: 'fox', observed_at: SEEN_AT, status: 'confirmed', reviewed_at: null,
    scientific_name: 'Vulpes vulpes', snapshot_url: null, crop_url: null, source_kind: 'frigate_event', motion_source: null,
    automatic_check: null, automatic_check_overridden: false, review_token: 'a'.repeat(64), owner_identification: null,
    identification: {
        outcome: 'suggestion', reason: 'confident', review: 'accepted', automatic: false, name: 'Red Fox', rank: 'species', score: 0.93,
        species_id: FOX, country: 'GBR', variant: '4.0.3b', provider: 'cpu', devices: ['cpu'], output_index: 1, input_kind: 'whole_image',
        box_xywh: null, frame_size: [160, 120], identified_at: SEEN_AT, image_sha256: 'a'.repeat(64), model_sha256: 'b'.repeat(64), package_sha256: 'c'.repeat(64)
    }
};

type Mode = 'tree' | 'fan' | 'outline';
interface Opened extends FamilyTreeOptions {
    mode?: Mode;
    language?: string;
    width?: number;
    height?: number;
}

async function open(page: Page, path = '/family-tree', { mode = 'tree', language, width = 1440, height = 1000, ...options }: Opened = {}): Promise<FamilyTreeRequests> {
    await page.setViewportSize({ width, height });
    await page.addInitScript(([layout, chosen]) => {
        if (!localStorage.getItem('yawamf_family_tree_mode')) localStorage.setItem('yawamf_family_tree_mode', layout as string);
        if (chosen) localStorage.setItem('preferred-language', chosen);
    }, [mode, language ?? null] as const);
    const requests = await openFamilyTree(page, path, options);
    await expect(page.locator('[data-family-tree-page]')).toBeVisible(READY);
    return requests;
}

const nodeOf = (page: Page, id: number): Locator => page.locator(`[data-tree-node="taxon:${id}"]`);
const panelOf = (page: Page): Locator => page.locator('[data-tree-panel]');
const address = (page: Page): string => new URL(page.url()).pathname + new URL(page.url()).search;
const search = (page: Page): Locator => page.locator('[data-family-tree-search-input]');
const focusedNode = (page: Page): Promise<string | null> => page.evaluate(() => document.activeElement?.getAttribute('data-tree-node') ?? null);
const sideways = (page: Page): Promise<number> => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test('everything seen here is drawn from one read, and no taxon is asked about twice', async ({ page }) => {
    const requests = await open(page);
    await expect(nodeOf(page, ROBIN)).toBeVisible(READY);
    await settled(page);

    for (const taxon of liveVisitors().taxa.filter((entry) => entry.rank === 'species')) {
        await expect(nodeOf(page, taxon.taxon_id), taxon.scientific_name).toHaveCount(taxon.visits > 0 ? 1 : 0);
    }
    await expect(nodeOf(page, DEER)).toContainText('5 visits');
    await expect(nodeOf(page, DEER)).toContainText('species not known');
    await expect(page.locator('[data-tree-summary]')).toContainText('29 kinds of animal seen here: 22 birds and 7 others.');
    await expect(page.locator('[data-tree-summary]')).toContainText('Newest: Grey Heron');
    // A group shows its count only when the count says something.
    await expect(nodeOf(page, taxonId('Passeriformes'))).toContainText('species');
    await expect(nodeOf(page, taxonId('Phasianidae'))).not.toContainText('species');
    // A genus that does not fork says nothing its bird does not.
    await expect(nodeOf(page, taxonId('Corvus'))).toBeVisible();
    await expect(nodeOf(page, taxonId('Erithacus'))).toHaveCount(0);

    expect(requests.visitors).toBe(1);
    expect(requests.other).toEqual([]);
    const asked = requests.facts.flat();
    expect(new Set(asked).size).toBe(asked.length);
    expect(Math.max(...requests.facts.map((ids) => ids.length))).toBeLessThanOrEqual(50);
});

test('each animal is shown in its own photograph, and one that cannot load leaves a mark and not a gap', async ({ page }) => {
    await open(page);
    await expect(nodeOf(page, ROBIN).locator('[data-tree-photo] img')).toHaveAttribute('src', new RegExp(`tree-${ROBIN}\\.jpg`), READY);
    await page.route(`**/api/about/showcase/tree-${DUNNOCK}.jpg`, (route) => route.abort());
    await page.reload();
    await expect(nodeOf(page, ROBIN).locator('[data-tree-photo] img')).toBeVisible(READY);
    await expect(nodeOf(page, DUNNOCK).locator('[data-tree-photo] img')).toHaveCount(0);
    const broken = await nodeOf(page, DUNNOCK).locator('[data-tree-photo]').boundingBox();
    const whole = await nodeOf(page, ROBIN).locator('[data-tree-photo]').boundingBox();
    expect(broken?.width).toBe(whole?.width);
    expect(broken?.height).toBe(whole?.height);

    // A rodent nobody could name is not pictured as the rat that was.
    await expect(nodeOf(page, DEER).locator('[data-tree-photo] img')).toBeVisible();
    await expect(page.locator(`[data-tree-node="stopped:${taxonId('Rodentia')}"]`)).toContainText('species not known');
    await expect(page.locator(`[data-tree-node="stopped:${taxonId('Rodentia')}"] img`)).toHaveCount(0);
});

test('choosing an animal lights its branch and describes it; a second is compared with it; a third takes the second one’s place', async ({ page }) => {
    await open(page);
    await expect(page.locator('[data-tree-overview]')).toContainText('Choose an animal', READY);

    await nodeOf(page, ROBIN).click();
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'first');
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('aria-selected', 'true');
    await expect(nodeOf(page, taxonId('Muscicapidae'))).not.toHaveAttribute('data-tree-state', 'dimmed');
    await expect(nodeOf(page, FOX)).toHaveAttribute('data-tree-state', 'dimmed');
    const profile = panelOf(page).locator(`[data-tree-profile="${ROBIN}"]`);
    await expect(profile).toContainText('European Robin');
    await expect(profile).toContainText('176');
    await expect(profile.locator('[data-tree-above]')).toContainText('Chats, Old World Flycatchers');
    await expect(profile.locator('[data-tree-captures]')).toHaveAttribute('href', `/events?taxon=${ROBIN}&visitors=birds`);
    await expect.poll(() => address(page)).toBe(`/family-tree?taxon=${ROBIN}`);

    await nodeOf(page, DUNNOCK).click();
    const sentence = 'European Robin and Dunnock are both Perching Birds. They belong to different families: Chats, Old World Flycatchers, and Accentors.';
    await expect(panelOf(page).locator('[data-tree-sentence]')).toHaveText(sentence);
    await expect(page.locator('[data-tree-live]')).toHaveText(sentence);
    await expect(nodeOf(page, taxonId('Passeriformes'))).toHaveAttribute('data-tree-shared', 'true');
    await expect(page.locator('[data-tree-branch="second"]').first()).toBeAttached();
    await expect(panelOf(page).locator('[data-tree-compare-rank="order"]')).toContainText('the same');
    await expect(panelOf(page).locator('[data-tree-compare-rank="family"]')).not.toContainText('the same');
    await expect.poll(() => address(page)).toBe(`/family-tree?taxon=${ROBIN}&with=${DUNNOCK}`);

    await nodeOf(page, FOX).click();
    await expect(panelOf(page).locator('[data-tree-sentence]')).toContainText('European Robin and Red Fox');
    await expect(nodeOf(page, DUNNOCK)).toHaveAttribute('data-tree-state', 'dimmed');

    // Letting go of the first leaves the second chosen on its own.
    await panelOf(page).locator(`[data-tree-let-go="${ROBIN}"]`).click();
    await expect(panelOf(page).locator(`[data-tree-profile="${FOX}"]`)).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('[data-tree-overview]')).toBeVisible();
    await expect.poll(() => address(page)).toBe('/family-tree');
});

test('a group is described by what was seen of it, and opens to every species it holds', async ({ page }) => {
    const requests = await open(page);
    const crows = taxonId('Corvidae');
    await nodeOf(page, crows).click();
    const profile = panelOf(page).locator(`[data-tree-profile="${crows}"]`);
    await expect(profile.locator('[data-tree-group-seen]')).toHaveText('4 species seen here, of 139 in the world');
    await expect(profile).toContainText('Seen most');
    await expect(nodeOf(page, NUTCRACKER.taxon_id)).toHaveCount(0);

    await profile.locator('[data-tree-open-group]').click();
    await expect(nodeOf(page, NUTCRACKER.taxon_id)).toContainText('Northern Nutcracker');
    await expect(nodeOf(page, NUTCRACKER.taxon_id)).toHaveAttribute('aria-label', /Not recorded here/);
    expect(requests.other).toContain(`/api/taxonomy/${crows}/beneath`);
    await profile.locator('[data-tree-close-group]').click();
    await expect(nodeOf(page, NUTCRACKER.taxon_id)).toHaveCount(0);

    // A kind of visit that was identified no further than its family is an animal here, and says so.
    await nodeOf(page, DEER).click();
    await expect(panelOf(page).locator('[data-tree-stopped]')).toHaveText('5 visits were identified as this group and no further.');
    await expect(panelOf(page)).toContainText('species not known');
});

test('search finds any bird or animal by either name, recorded here or not, and shows it on the tree', async ({ page }) => {
    await open(page);
    await expect(nodeOf(page, ROBIN)).toBeVisible(READY);

    await search(page).fill('erithacus rub');
    await expect(page.locator(`[data-family-tree-search-option="${ROBIN}"]`)).toContainText('Seen here');
    await page.keyboard.press('Enter');
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'first');
    await expect.poll(() => focusedNode(page)).toBe(`taxon:${ROBIN}`);

    await search(page).fill('nutcracker');
    await page.locator(`[data-family-tree-search-option="${NUTCRACKER.taxon_id}"]`).click();
    await expect(nodeOf(page, NUTCRACKER.taxon_id)).toBeVisible();
    await expect(panelOf(page).locator('[data-tree-sentence]')).toContainText('European Robin and Northern Nutcracker are both Perching Birds.');
    await expect(page.locator('[data-tree-summary]')).toContainText('29 kinds of animal');

    // It is drawn only while it is chosen.
    await page.locator('[data-tree-clear]').click();
    await expect(nodeOf(page, NUTCRACKER.taxon_id)).toHaveCount(0);

    await search(page).fill('zzz');
    await expect(page.locator('[data-family-tree-search-empty]')).toHaveText('The catalogue holds no bird or animal by that name.');
});

test('Enter while a second search is still loading does not choose the first one’s result', async ({ page }) => {
    await open(page);
    await expect(nodeOf(page, ROBIN)).toBeVisible(READY);
    await search(page).fill('robin');
    await expect(page.locator(`[data-family-tree-search-option="${ROBIN}"]`)).toBeVisible();
    await page.route((url) => url.pathname === '/api/taxonomy/search' && url.searchParams.get('q') === 'dunnock', async (route) => {
        await new Promise((done) => setTimeout(done, 700));
        await route.fallback();
    });
    await search(page).fill('dunnock');
    await page.keyboard.press('Enter');
    await expect(page.locator('[data-tree-overview]')).toBeVisible();
    await expect(page.locator(`[data-family-tree-search-option="${DUNNOCK}"]`)).toBeVisible();
    await page.keyboard.press('Enter');
    await expect(nodeOf(page, DUNNOCK)).toHaveAttribute('data-tree-state', 'first');
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'dimmed');
});

test('the arrow keys keep the marked result in view, and Escape closes the results before it clears the choice', async ({ page }) => {
    await open(page, `/family-tree?taxon=${ROBIN}`, { height: 620 });
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'first', READY);
    await search(page).fill('a');
    const options = page.locator('[data-family-tree-search-option]');
    await expect(options).toHaveCount(15);
    for (let step = 0; step < 14; step += 1) await page.keyboard.press('ArrowDown');
    await expect(options.nth(14)).toHaveAttribute('aria-selected', 'true');
    const inView = await page.locator('[data-family-tree-search-results]').evaluate((list) => {
        const marked = list.querySelector('[aria-selected="true"]')?.getBoundingClientRect();
        const frame = list.getBoundingClientRect();
        return Boolean(marked) && (marked as DOMRect).top >= frame.top - 1 && (marked as DOMRect).bottom <= frame.bottom + 1;
    });
    expect(inView).toBe(true);
    await page.keyboard.press('Escape');
    await expect(options).toHaveCount(0);
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'first');
});

test('the switches are in the address, and a reload opens the same view', async ({ page }) => {
    await open(page);
    await expect(nodeOf(page, SWIFT)).toHaveCount(0);
    await page.locator('[data-tree-heard]').check();
    await expect(nodeOf(page, SWIFT)).toContainText('heard only');
    await page.locator('[data-tree-fresh]').check();
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'dimmed');
    await expect(nodeOf(page, taxonId('Ardea cinerea'))).not.toHaveAttribute('data-tree-state', 'dimmed');
    await page.locator('[data-tree-show="birds"]').click();
    await expect(nodeOf(page, FOX)).toHaveCount(0);
    await expect.poll(() => address(page)).toBe('/family-tree?show=birds&new=1&heard=1');

    await page.reload();
    await expect(nodeOf(page, SWIFT)).toBeVisible(READY);
    await expect(nodeOf(page, FOX)).toHaveCount(0);
    await expect(page.locator('[data-tree-fresh]')).toBeChecked();

    // A switch never hides what is chosen: the choice goes with the animals it hid.
    await page.locator('[data-tree-show="all"]').click();
    await nodeOf(page, FOX).click();
    await page.locator('[data-tree-show="birds"]').click();
    await expect(page.locator('[data-tree-overview]')).toBeVisible();
});

test('an address opens its animals, and what it cannot mean is left out of it', async ({ page }) => {
    await open(page, `/family-tree?taxon=${FOX}&with=${ROBIN}&show=birds`);
    await expect(panelOf(page).locator('[data-tree-sentence]')).toContainText('Red Fox and European Robin', READY);
    await expect.poll(() => address(page)).toBe(`/family-tree?taxon=${FOX}&with=${ROBIN}`);

    await page.goto('/family-tree?taxon=123456789&heard=banana');
    await expect(page.locator('[data-tree-overview]')).toBeVisible(READY);
    await expect.poll(() => address(page)).toBe('/family-tree');

    await page.goto(`/family-tree?taxon=${NUTCRACKER.taxon_id}`);
    await expect(panelOf(page).locator('[data-tree-not-recorded]')).toHaveText('Not recorded here', READY);
    await expect(nodeOf(page, NUTCRACKER.taxon_id)).toBeVisible();
});

test('See captures opens the Explorer on that animal, and Back returns to the same view of the tree', async ({ page }) => {
    await open(page, `/family-tree?taxon=${ROBIN}`);
    await panelOf(page).locator('[data-tree-captures]').click();
    await expect(page).toHaveURL(new RegExp(`/events\\?.*taxon=${ROBIN}`));
    await page.goBack();
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'first', READY);
    await expect.poll(() => address(page)).toBe(`/family-tree?taxon=${ROBIN}`);

    await panelOf(page).locator('[data-tree-details]').click();
    await expect(page.getByRole('dialog')).toContainText('European Robin', READY);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'first');
});

test('a record in the Explorer opens the tree at its bird, and Back opens the record again', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await openFamilyTree(page, '/events?visitors=birds');
    await page.locator('[data-detection-card], [data-detection-row]').first().click(READY);
    const link = page.getByRole('dialog').locator('[data-family-tree-link]');
    await expect(link).toHaveAttribute('href', `/family-tree?taxon=${SPARROW}`, READY);
    await link.click();
    await expect(nodeOf(page, SPARROW)).toHaveAttribute('data-tree-state', 'first', READY);
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect.poll(() => address(page)).toBe(`/family-tree?taxon=${SPARROW}`);

    await page.goBack();
    await expect(page.getByRole('dialog').locator('[data-family-tree-link]')).toHaveAttribute('href', `/family-tree?taxon=${SPARROW}`, READY);
    // Closing it leaves the list it was opened from, under the same filters.
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.locator('[data-detection-card], [data-detection-row]').first()).toBeVisible();
    expect(address(page)).toContain('visitors=birds');
});

test('a Garden record opens the tree at its animal, and Back opens the record again', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await openFamilyTree(page, '/events?visitors=garden', { overrides: { [`/api/garden/captures/${GARDEN_FOX.id}`]: GARDEN_FOX } });
    await page.route((url) => url.pathname === '/api/garden/visits', (route) =>
        route.fulfill({ json: { total: 1, visits: [{ id: GARDEN_FOX.id, kind: 'visit', start_time: GARDEN_FOX.observed_at, end_time: GARDEN_FOX.observed_at, capture_count: 1, representative: GARDEN_FOX }] } }));
    await page.reload();
    await page.getByRole('button', { name: /Open Garden capture: Red Fox/i }).first().click(READY);
    const link = page.getByRole('dialog').locator('[data-family-tree-link]');
    await expect(link).toHaveAttribute('href', `/family-tree?taxon=${FOX}`, READY);
    await link.click();
    await expect(nodeOf(page, FOX)).toHaveAttribute('data-tree-state', 'first', READY);
    await page.goBack();
    await expect(page.getByRole('dialog').locator('[data-family-tree-link]')).toHaveAttribute('href', `/family-tree?taxon=${FOX}`, READY);
});

for (const mode of ['tree', 'fan', 'outline'] as const) {
    test(`the ${mode === 'outline' ? 'list' : mode} is one tab stop that the arrow keys move through, and Enter chooses`, async ({ page }) => {
        await open(page, '/family-tree', { mode });
        const nodes = page.locator('[data-tree-node]');
        await expect(nodes.first()).toBeVisible(READY);
        await expect(page.locator('[role="tree"]')).toHaveCount(1);
        await expect(page.locator('[data-tree-node][tabindex="0"]')).toHaveCount(1);

        const first = await nodes.first().getAttribute('data-tree-node');
        await page.locator('[data-tree-node][tabindex="0"]').focus();
        await page.keyboard.press('End');
        const last = await focusedNode(page);
        expect(last).not.toBe(first);
        await page.keyboard.press('Home');
        expect(await focusedNode(page)).toBe(first);
        await page.keyboard.press('ArrowRight');
        const child = await focusedNode(page);
        expect(child).not.toBe(first);
        await page.keyboard.press('ArrowLeft');
        expect(await focusedNode(page)).toBe(first);
        await page.keyboard.press('ArrowDown');
        await page.keyboard.press('ArrowUp');
        expect(await focusedNode(page)).toBe(first);

        await page.keyboard.press('End');
        await page.keyboard.press('Enter');
        await expect(page.locator(`[data-tree-node="${last}"]`)).toHaveAttribute('data-tree-state', 'first');
        await expect(page.locator('[data-tree-node][tabindex="0"]')).toHaveAttribute('data-tree-node', last as string);
        await page.keyboard.press('Escape');
        await expect(page.locator('[data-tree-overview]')).toBeVisible();
    });
}

/** Nodes whose boxes lie over each other, or are under 44px tall, in the drawing that is open. */
async function crowded(page: Page): Promise<string[]> {
    return page.evaluate(() => {
        const boxes = [...document.querySelectorAll('[data-tree-node]')].map((node) => ({ name: node.getAttribute('aria-label') ?? '', box: node.getBoundingClientRect() }));
        const found = boxes.filter(({ box }) => box.height < 43.5).map(({ name, box }) => `${name} is ${Math.round(box.height)}px tall`);
        for (const [index, a] of boxes.entries()) {
            for (const b of boxes.slice(index + 1)) {
                const across = Math.min(a.box.right, b.box.right) - Math.max(a.box.left, b.box.left);
                const down = Math.min(a.box.bottom, b.box.bottom) - Math.max(a.box.top, b.box.top);
                if (across > 1 && down > 1) found.push(`${a.name} over ${b.name}`);
            }
        }
        return found;
    });
}

for (const language of ['en', 'de', 'ru', 'ja']) {
    test(`in ${language} every name in the tree has its own 44px place, and the page never scrolls sideways`, async ({ page }) => {
        await open(page, '/family-tree?heard=1', { language });
        await expect(nodeOf(page, ROBIN)).toBeVisible(READY);
        await settled(page);
        expect(await crowded(page)).toEqual([]);
        expect(await sideways(page)).toBe(0);
        await page.locator('[data-tree-mode="outline"]').click();
        await expect(page.locator('[data-family-tree-drawing="outline"]')).toBeVisible();
        expect(await crowded(page)).toEqual([]);
    });
}

test('only a genus and the ranks beneath it are set in italics, never a common name', async ({ page }) => {
    await open(page, `/family-tree?taxon=${ROBIN}`);
    await expect(panelOf(page).locator('[data-tree-above]')).toBeVisible(READY);
    const italics = await page.evaluate(() =>
        [...document.querySelectorAll('[data-family-tree-page] *')]
            .filter((element) => [...element.childNodes].some((child) => child.nodeType === Node.TEXT_NODE && child.textContent?.trim()))
            .filter((element) => getComputedStyle(element).fontStyle === 'italic')
            .map((element) => element.textContent?.trim() ?? '')
    );
    const scientific = new Set(liveVisitors().taxa.filter((taxon) => taxon.rank === 'genus' || taxon.rank === 'species').map((taxon) => taxon.scientific_name));
    expect(italics.length).toBeGreaterThan(0);
    expect(italics.filter((text) => !scientific.has(text))).toEqual([]);
});

test('on a phone the page opens as a list that fits, and what is chosen waits at its foot', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 700 });
    await openFamilyTree(page);
    await expect(page.locator('[data-family-tree-drawing="outline"]')).toBeVisible(READY);
    await settled(page);
    expect(await sideways(page)).toBe(0);
    expect(await crowded(page)).toEqual([]);

    await nodeOf(page, ROBIN).click();
    const foot = page.locator('[data-tree-foot-bar]');
    await expect(foot).toContainText('European Robin');
    await nodeOf(page, DUNNOCK).click();
    await expect(foot).toContainText('European Robin and Dunnock are both Perching Birds.');
    expect(await sideways(page)).toBe(0);

    await foot.locator('[data-tree-open-sheet]').click();
    const sheet = page.locator('[data-tree-sheet]');
    await expect(sheet.locator('[data-tree-comparison]')).toBeVisible();
    await expect(sheet.getByRole('button', { name: 'Close' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(sheet).toHaveCount(0);
    await expect(foot).toBeVisible();

    await search(page).fill('hedgehog');
    await expect(page.locator('[data-family-tree-search-option]').first()).toBeVisible();
    expect(await sideways(page)).toBe(0);
    await page.keyboard.press('Escape');
    await foot.locator('[data-tree-clear]').click();
    await expect(foot).toHaveCount(0);
});

test('a guest is told the window that is shared, and is never told of calls when audio is not', async ({ page }) => {
    await open(page, '/family-tree', { visitors: { ...liveVisitors({ audioShared: false }), scope: 'shared', shared_days: 7 } });
    await expect(nodeOf(page, ROBIN)).toBeVisible(READY);
    await expect(page.locator('[data-tree-heard]')).toHaveCount(0);
    // The first visit of a shared week is not a bird's first visit, so nothing is called new or newest.
    await expect(page.locator('[data-tree-fresh]')).toHaveCount(0);
    await expect(page.locator('[data-tree-summary]')).toHaveText('29 kinds of animal seen here: 22 birds and 7 others.');
    await expect(page.locator('[data-tree-overview]')).not.toContainText('Newest');
    await nodeOf(page, ROBIN).click();
    await expect(panelOf(page).locator('[data-tree-scope]')).toContainText('7 days');
    await expect(panelOf(page)).not.toContainText('heard');
});

test('a feeder that keeps its history to itself says so, and a failed read can be tried again', async ({ page }) => {
    const failure: { status: number | null } = { status: 403 };
    const requests = await open(page, `/family-tree?taxon=${ROBIN}`, { failure });
    await expect(page.locator('[data-family-tree-page="refused"]')).toContainText('does not share its history with guests', READY);
    await expect(search(page)).toHaveCount(0);

    failure.status = 500;
    await page.reload();
    await expect(page.locator('[data-family-tree-page="failed"]')).toContainText('The family tree could not be loaded.', READY);
    failure.status = null;
    await page.getByRole('button', { name: 'Try again' }).click();
    await expect(nodeOf(page, ROBIN)).toHaveAttribute('data-tree-state', 'first');
    expect(requests.visitors).toBe(3);

    // A refresh that fails keeps the tree and says how old it is.
    failure.status = 500;
    await page.getByRole('button', { name: 'Refresh', exact: true }).click();
    await expect(page.getByText('The tree could not be refreshed.', { exact: false })).toBeVisible();
    await expect(nodeOf(page, ROBIN)).toBeVisible();
});

test('a feeder with nothing recorded yet can still search, and a missing catalogue is named as the cause', async ({ page }) => {
    await open(page, '/family-tree', { visitors: { ...liveVisitors(), taxa: [] } });
    await expect(page.locator('[data-family-tree-page]')).toContainText('The tree fills in as birds and other animals visit.', READY);
    await search(page).fill('nutcracker');
    await expect(page.locator('[data-family-tree-search-option]').first()).toContainText('Not recorded here');
});

test('a missing catalogue is named as the cause, with what to do', async ({ page }) => {
    await open(page, '/family-tree', { visitors: { ...liveVisitors(), taxa: [], catalogue_ready: false } });
    await expect(page.locator('[data-family-tree-page]')).toContainText('The species catalogue is missing', READY);
    await expect(page.locator('[data-family-tree-page]')).toContainText('Restart YA-WAMF');
});

for (const theme of ['light', 'dark'] as const) {
    for (const [name, width, mode] of [['desktop tree', 1440, 'tree'], ['desktop fan', 1440, 'fan'], ['desktop list', 1440, 'outline'], ['phone list', 390, 'outline']] as const) {
        test(`the ${name} in the ${theme} theme breaks no accessibility rule, chosen or not`, async ({ page }) => {
            await open(page, '/family-tree?heard=1', { theme, width, mode, height: 900 });
            await expect(page.locator('[data-tree-node]').first()).toBeVisible(READY);
            await settled(page);
            const broken = async (): Promise<string[]> =>
                (await new AxeBuilder({ page }).analyze()).violations.flatMap((violation) => violation.nodes.map((node) => `${violation.id}: ${node.target.join(' ')} ${node.failureSummary ?? ''}`));
            expect(await broken()).toEqual([]);
            await nodeOf(page, ROBIN).click();
            await nodeOf(page, DUNNOCK).click();
            await settled(page);
            expect(await broken()).toEqual([]);
        });
    }
}
