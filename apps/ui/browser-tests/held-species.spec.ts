import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Locator, type Page } from '@playwright/test';
import { replayFeeder, settled, type Theme } from './accessibility-mock';
import { openMoreOptions, saveButton } from './settings-page-mock';

/**
 * "Always hold for review" in the real app (#1389), on a feeder with a month of visits. The stand-in
 * server keeps the list it is given and, like the real one, holds a new Purple Finch back from every
 * list and count until the owner decides.
 */

const environment = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
// Where the review screenshots go; unset in CI, which then runs no screenshot step.
const shots = environment.HELD_SPECIES_SHOTS;
const READY = { timeout: 15_000 };

const FINCH_ID = '1794650000.123456-finch1';
const finchNames = { common_name: 'Purple Finch', scientific_name: 'Haemorhous purpureus', taxa_id: 199841 };
const finchResult = { id: 'Haemorhous purpureus', display_name: 'Purple Finch', canonical_common_name: 'Purple Finch', ...finchNames };

type Json = Record<string, unknown>;
type Entry = typeof finchNames;

interface Server {
    held: Entry[];
    settingsWrites: Json[];
    holdWrites: { species: string; held: boolean }[];
    /** Answers the next change on the species view with this instead of making it. */
    refuseNextHold: boolean;
    /** Extra settings the server answers with. */
    settings: Json;
    /** A finch arrived and, while the list held it, waits. */
    waiting: boolean;
    confirmed: boolean;
}

/** A capture of the recording, turned into the finch, so its times move with the rest of the replay. */
const asFinch = (capture: Json, held: boolean): Json => ({
    ...capture, ...finchNames, id: 9001, frigate_event: FINCH_ID, display_name: 'Purple Finch', category_name: 'Haemorhous purpureus',
    camera_name: 'feeder', score: 0.94, is_favorite: false, archive_state: null, manual_tagged: !held, held_for_review: held
});

async function feeder(page: Page, { theme = 'light', width = 1440, guest = false }: { theme?: Theme; width?: number; guest?: boolean } = {}): Promise<Server> {
    const server: Server = { held: [], settingsWrites: [], holdWrites: [], refuseNextHold: false, settings: {}, waiting: false, confirmed: false };
    await page.addInitScript(() => {
        const streams: { onmessage: ((event: MessageEvent) => void) | null }[] = [];
        class FakeEventSource extends EventTarget {
            onopen: ((event: Event) => void) | null = null;
            onmessage: ((event: MessageEvent) => void) | null = null;
            onerror: ((event: Event) => void) | null = null;
            readyState = 1;
            constructor(readonly url: string) {
                super();
                streams.push(this);
                setTimeout(() => this.onopen?.(new Event('open')), 0);
            }
            close(): void {
                this.readyState = 2;
            }
        }
        Object.assign(window, {
            EventSource: FakeEventSource,
            __emitStream: (payload: unknown) => {
                for (const stream of streams) stream.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
                return streams.length;
            }
        });
    });
    await replayFeeder(page, theme, {}, (json, url) => {
        const answer = json as Json;
        if (guest && url.pathname === '/api/auth/status') return { ...answer, auth_required: true, public_access_enabled: true };
        if (url.pathname === '/api/settings') return { ...answer, held_species: server.held, notify_on_held_species: false, ...server.settings };
        if (url.pathname === '/api/events/review-queue') {
            const items = answer.items as { event: Json }[];
            const finch = { event: asFinch(items[0].event, true), reason: 'always_review' };
            return server.waiting ? { ...answer, items: [finch, ...items], total: (answer.total as number) + 1 } : answer;
        }
        if (url.pathname === '/api/visits' && server.confirmed) {
            const visits = answer.visits as Json[];
            const capture = asFinch(visits[0].representative as Json, false);
            const visit = { ...visits[0], visit_id: FINCH_ID, capture_count: 1, owner_confirmed: true, representative: capture, latest: capture, peak_capture: null };
            return { ...answer, visits: [visit, ...visits], total: (answer.total as number) + 1 };
        }
        if (url.pathname === '/api/events' && url.searchParams.get('event_id') === FINCH_ID) {
            return server.waiting || server.confirmed ? [asFinch((answer as unknown as Json[])[0], server.waiting)] : [];
        }
        return json;
    });
    await page.route((url) => url.pathname === '/api/settings', (route) => {
        if (route.request().method() !== 'POST') return route.fallback();
        const body = route.request().postDataJSON() as Json;
        server.settingsWrites.push(body);
        if (Array.isArray(body.held_species)) server.held = body.held_species as Entry[];
        return route.fulfill({ json: { status: 'updated' } });
    });
    await page.route((url) => url.pathname === '/api/settings/species-names', (route) => {
        const { entries } = route.request().postDataJSON() as { entries: Entry[] };
        return route.fulfill({ json: { names: entries.map((entry) => entry.common_name) } });
    });
    await page.route((url) => url.pathname === '/api/species/search', (route) => route.fulfill({
        json: new URL(route.request().url()).searchParams.get('q') === 'finch' ? [finchResult] : []
    }));
    await page.route((url) => url.pathname.endsWith('/hold-for-review'), (route) => {
        const species = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-2) ?? '');
        if (route.request().method() === 'PUT') {
            if (server.refuseNextHold) {
                server.refuseNextHold = false;
                return route.fulfill({ status: 503, json: { detail: 'No' } });
            }
            const { held_for_review: held } = route.request().postDataJSON() as { held_for_review: boolean };
            server.holdWrites.push({ species, held });
        }
        return route.fulfill({ json: { held_for_review: server.holdWrites.at(-1)?.held ?? false } });
    });
    await page.route((url) => url.pathname === `/api/events/${FINCH_ID}`, (route) => {
        if (route.request().method() !== 'PATCH') return route.fallback();
        server.waiting = false;
        server.confirmed = true;
        return route.fulfill({ json: {
            status: 'unchanged', event_id: FINCH_ID, old_species: 'Purple Finch', new_species: 'Purple Finch', category_name: 'Haemorhous purpureus',
            ...finchNames, manual_tagged: true, undo_token: 'token'
        } });
    });
    await page.setViewportSize({ width, height: width < 600 ? 844 : 950 });
    return server;
}

/** The camera sees a finch: the server stores it, holds it, and tells open pages of the owner. */
async function finchArrives(page: Page, server: Server): Promise<void> {
    server.waiting = server.held.length > 0;
    const payload = {
        type: 'detection',
        data: {
            frigate_event: FINCH_ID, display_name: 'Purple Finch', category_name: 'Haemorhous purpureus', ...finchNames, score: 0.94,
            timestamp: new Date().toISOString(), camera: 'feeder', is_hidden: false, manual_tagged: false, held_for_review: server.waiting
        }
    };
    await expect.poll(() => page.evaluate((message) => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream(message), { type: 'heartbeat' })).toBeGreaterThan(0);
    await page.evaluate((message) => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream(message), payload);
}

const heldCard = (page: Page): Locator => page.locator('#settings-group-detection-held-species');
const queue = (page: Page): Locator => page.locator('[data-dashboard-review-queue]');
const fieldLog = (page: Page): Locator => page.locator('[data-dashboard-field-log-column]');

async function holdFinchInSettings(page: Page): Promise<void> {
    await page.goto('/settings/identification');
    await expect(page.locator('[data-settings-content]')).toBeVisible(READY);
    await openMoreOptions(page);
    await heldCard(page).getByRole('textbox').fill('finch');
    await heldCard(page).getByRole('button', { name: /Purple Finch/ }).click();
    await expect(heldCard(page).locator('[data-held-species-chip]')).toHaveText(/Purple Finch \(Haemorhous purpureus\)/);
}

test('a species marked in Settings is seen only in Needs your call until the owner confirms it', async ({ page }) => {
    test.setTimeout(60_000);
    const server = await feeder(page);
    await holdFinchInSettings(page);
    // The button just pressed has gone, so the keyboard continues from the search.
    await expect(heldCard(page).getByRole('textbox')).toBeFocused();
    await expect(heldCard(page)).toContainText('Captures already in your history stay there.');
    await saveButton(page).click();
    await expect.poll(() => server.settingsWrites.length).toBe(1);
    expect(server.settingsWrites[0]).toEqual({ held_species: [finchNames], held_species_base: [] });

    await page.goto('/');
    await expect(fieldLog(page).locator('[data-field-log-row]').first()).toBeVisible(READY);
    const count = queue(page).locator('[data-review-queue-count]');
    await expect(count).toBeVisible();
    await settled(page);
    const before = Number(await count.textContent());

    await finchArrives(page, server);
    // The Dashboard reads the queue again at most every 15 seconds after a live update.
    await expect(count).toHaveText(String(before + 1), { timeout: 20_000 });
    await expect(queue(page)).toContainText('Purple Finch');
    await expect(queue(page)).toContainText('You asked to check this species');
    // Everything else on the page has read again by now, and still knows nothing of it.
    await settled(page);
    await expect(page.locator('main').getByText('Purple Finch')).toHaveCount(await queue(page).getByText('Purple Finch').count());

    await queue(page).getByRole('button', { name: 'Work through the queue' }).click();
    const modal = page.locator('[data-review-queue-modal]');
    await expect(modal.locator('[data-review-reason]')).toHaveText(
        'You asked to check every Purple Finch. This capture stays out of your history until you confirm it or pick another species.'
    );
    await modal.getByRole('button', { name: 'Confirm Purple Finch', exact: true }).click();
    await expect(modal.getByRole('button', { name: 'Undo' })).toBeVisible();
    await modal.getByRole('button', { name: 'Close', exact: true }).click();

    await expect(fieldLog(page).getByText('Purple Finch').first()).toBeVisible(READY);
    await expect(count).toHaveText(String(before));
    await expect(queue(page)).not.toContainText('Purple Finch');
    // Confirming one capture leaves the species on the list, so the next one waits as well.
    expect(server.held).toEqual([finchNames]);
});

test('the species view marks a bird at once, says what the next click does, and says when it was not saved', async ({ page }) => {
    const server = await feeder(page);
    await page.goto('/species');
    const rankings = page.locator('[data-leaderboard-rankings]');
    await rankings.getByRole('button', { name: /Great Tit/ }).first().click(READY);
    const hold = page.getByRole('dialog').getByRole('switch', { name: 'Always hold for review' });
    await expect(hold).not.toBeChecked(READY);
    await expect(hold).toHaveAccessibleDescription(/^If you turn this on, each new capture waits in Needs your call/);

    server.refuseNextHold = true;
    await hold.press('Space');
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText('Nothing changed: the choice was not saved.');
    await expect(hold).not.toBeChecked();

    await hold.press('Space');
    await expect(hold).toBeChecked();
    await expect(hold).toHaveAccessibleDescription(/captures already waiting still need your decision\.$/);
    expect(server.holdWrites).toEqual([{ species: 'Parus major', held: true }]);
    await expect(page.getByRole('dialog').getByRole('alert')).toHaveCount(0);
});

test('a visitor is offered no way to hold a species', async ({ page }) => {
    await feeder(page, { guest: true });
    const holdReads: string[] = [];
    page.on('request', (request) => { if (request.url().endsWith('/hold-for-review')) holdReads.push(request.url()); });
    await page.goto('/species');
    await page.locator('[data-leaderboard-rankings]').getByRole('button', { name: /Great Tit/ }).first().click(READY);
    await expect(page.locator('#modal-title')).toBeVisible(READY);
    await settled(page);
    await expect(page.locator('[data-species-hold]')).toHaveCount(0);
    expect(holdReads).toEqual([]);
});

test('a waiting capture opened by its link says it is not in the history yet, until it is confirmed there', async ({ page }) => {
    const server = await feeder(page);
    server.waiting = true;
    server.settings = { inaturalist_enabled: true, inaturalist_connected_user: 'birder' };
    await page.goto(`/events?event=${FINCH_ID}`);
    const record = page.getByRole('dialog');
    await expect(record.locator('[data-record-waiting]')).toContainText('This capture stays out of your history until you confirm it', READY);
    // An undecided name is not one to publish, so iNaturalist waits for the decision too.
    await expect(record.locator('[data-record-inaturalist-waiting]')).toHaveText('To submit this capture to iNaturalist, confirm it or pick another species first.');
    await expect(record.getByRole('button', { name: 'Open iNaturalist submission' })).toHaveCount(0);
    await record.getByRole('button', { name: 'Confirm Purple Finch', exact: true }).click();
    await expect(record.locator('[data-record-waiting]')).toHaveCount(0);
    await expect(record.locator('[data-record-inaturalist-waiting]')).toHaveCount(0);
    await expect(record.getByRole('button', { name: 'Open iNaturalist submission' })).toBeVisible();
});

for (const show of ['captures', 'visits']) {
    test(`a waiting capture confirmed over a list of ${show} joins the list beneath it`, async ({ page }) => {
        const server = await feeder(page);
        server.waiting = true;
        await page.goto(`/events?show=${show}&event=${FINCH_ID}`);
        const record = page.getByRole('dialog');
        await expect(record.locator('[data-record-waiting]')).toBeVisible(READY);
        const reads: string[] = [];
        page.on('request', (request) => {
            // The page's own list is read 24 at a time; the shared recent history also reads events.
            const url = new URL(request.url());
            if (url.pathname === (show === 'visits' ? '/api/visits' : '/api/events') && url.searchParams.get('limit') === '24') reads.push(url.search);
        });
        await record.getByRole('button', { name: 'Confirm Purple Finch', exact: true }).click();
        await expect.poll(() => reads.length, { timeout: 5000 }).toBeGreaterThan(0);
    });
}

test('a species saved twice in the list is shown once and leaves with one click', async ({ page }) => {
    const server = await feeder(page);
    server.held = [finchNames, finchNames];
    await page.goto('/settings/identification');
    await openMoreOptions(page);
    const chips = heldCard(page).locator('[data-held-species-chip]');
    await expect(chips).toHaveCount(1, READY);
    await heldCard(page).getByRole('button', { name: 'Stop holding Purple Finch' }).click();
    await expect(chips).toHaveCount(0);
    await saveButton(page).click();
    await expect.poll(() => server.held).toEqual([]);
});

test('a capture listed in Explorer gives way to a note when the clip check finds a held species', async ({ page }) => {
    await feeder(page);
    const reads: string[] = [];
    page.on('request', (request) => {
        if (/\/api\/(events|visits)(\?|$)/.test(request.url())) reads.push(request.url());
    });
    await page.goto('/events?show=captures');
    const first = page.locator('[data-detection-card]').first();
    await expect(first).toBeVisible(READY);
    const listed = await page.evaluate(async () => {
        const [capture] = (await (await fetch('/api/events?limit=24&offset=0')).json()) as Record<string, unknown>[];
        return capture;
    });
    const cards = page.locator(`[data-detection-card="${String(listed.frigate_event)}"], [data-detection-card]:has([src*="${String(listed.frigate_event)}"])`);
    await expect(cards).toHaveCount(1);
    const cardsBefore = await page.locator('[data-detection-card]').count();
    const place = await first.boundingBox();
    reads.length = 0;
    await page.evaluate((capture) => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream({
        type: 'detection_updated',
        data: { ...capture, timestamp: capture.detection_time, camera: capture.camera_name, display_name: 'Purple Finch', held_for_review: true }
    }), listed);
    const note = page.locator('[data-explorer-departed]');
    await expect(note).toHaveText('This capture now waits in Needs your call.');
    await expect(cards).toBeHidden();
    await expect(page.getByRole('button', { name: 'Refresh list' })).toBeVisible();
    // The other cards stay where they are, and the list is not read again until it is asked for.
    expect(await note.boundingBox()).toEqual(place);
    await page.waitForTimeout(1000);
    expect(await page.locator('[data-detection-card]').count()).toBe(cardsBefore);
    expect(reads).toEqual([]);
    // Confirmed in another tab, it is back where it was, under the name the owner gave it.
    await page.evaluate((capture) => (window as unknown as { __emitStream: (payload: unknown) => number }).__emitStream({
        type: 'detection_updated',
        data: { ...capture, timestamp: capture.detection_time, camera: capture.camera_name, display_name: 'Purple Finch', held_for_review: false, manual_tagged: true }
    }), listed);
    await expect(note).toHaveCount(0);
    await expect(first).toBeVisible();
    await expect(first).toContainText('Purple Finch');
});

for (const theme of ['light', 'dark'] as const) {
    for (const width of [1440, 390]) {
        test(`the held species list, the queue and the species view are readable in ${theme} at ${width}px`, async ({ page }) => {
            const server = await feeder(page, { theme, width });
            const check = async (name: string, scope: Locator): Promise<void> => {
                await settled(page);
                if (shots) await page.screenshot({ path: `${shots}/${name}-${theme}-${width}.png` });
                expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
                const serious = (await new AxeBuilder({ page }).analyze()).violations.filter(({ impact }) => impact === 'serious' || impact === 'critical');
                expect(serious.map(({ id, nodes }) => `${id}: ${nodes[0]?.target.join(' ')}`)).toEqual([]);
                await expect(scope).toBeVisible();
            };

            await holdFinchInSettings(page);
            await heldCard(page).getByRole('textbox').fill('finch');
            await expect(heldCard(page).locator('[data-held-species-results]')).toBeVisible();
            await heldCard(page).evaluate((card) => card.scrollIntoView({ block: 'start' }));
            await check('settings', heldCard(page));
            await saveButton(page).click();
            await expect.poll(() => server.settingsWrites.length).toBe(1);

            server.waiting = true;
            await page.goto('/');
            await expect(queue(page)).toContainText('You asked to check this species', READY);
            await queue(page).getByText('You asked to check this species').first().evaluate((reason) => reason.scrollIntoView({ block: 'center' }));
            await check('queue', queue(page));
            await queue(page).getByRole('button', { name: 'Work through the queue' }).click();
            await expect(page.locator('[data-review-reason]')).toContainText('You asked to check every Purple Finch.', READY);
            await check('review', page.locator('[data-review-queue-modal]'));

            await page.goto(`/events?event=${FINCH_ID}`);
            await expect(page.locator('[data-record-waiting]')).toBeVisible(READY);
            await page.locator('[data-record-waiting]').evaluate((line) => line.scrollIntoView({ block: 'center' }));
            await check('record', page.getByRole('dialog'));

            await page.goto('/species');
            await page.locator('[data-leaderboard-rankings]').getByRole('button', { name: /Great Tit/ }).first().click(READY);
            await expect(page.locator('[data-species-hold]').getByRole('switch')).toBeVisible(READY);
            await check('species', page.locator('[data-species-hold]'));
        });
    }
}
