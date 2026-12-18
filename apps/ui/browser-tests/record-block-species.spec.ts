import { expect, test, type Locator, type Page, type Route } from '@playwright/test';
import recording from './fixtures/accessibility-api.json' with { type: 'json' };
import { replayFeeder, settled } from './accessibility-mock';

/**
 * Block this species from the full record (#1309): the same decision, wording and Undo as in Needs
 * your call, wherever the record opens. The stand-in server holds one capture and answers as
 * `POST /api/events/{id}/block-species` and `/undo-decision` do, refusals included.
 */
const READY = { timeout: 15_000 };
// A cold dev server compiles each route on its first request.
const FIRST_PAINT = { timeout: 60_000 };
test.describe.configure({ timeout: 120_000 });
test.use({ actionTimeout: 10_000 });
const EVENT = '1794671895.363257-to87lz';

type Json = Record<string, unknown>;
const RESPONSES = (recording as { responses: Record<string, { json?: unknown }> }).responses;
const RECORD = (RESPONSES['/api/events?limit=50&offset=0'].json as Json[]).find((row) => row.frigate_event === EVENT) as Json;
const VISIT = (RESPONSES['/api/visits?limit=24&offset=0&sort=newest'].json as { visits: Json[] }).visits
    .find((visit) => JSON.stringify(visit).includes(EVENT)) as Json;

const DUNNOCK: Json = {
    display_name: 'Dunnock', common_name: 'Dunnock', category_name: 'Prunella modularis', scientific_name: 'Prunella modularis', taxa_id: 13988, manual_tagged: true
};
const BLOCKED: Json = {
    display_name: 'Unknown Bird', category_name: 'Unknown Bird', common_name: null, scientific_name: null, taxa_id: null,
    score: 0, classification_input: { source: 'owner_species_rejection' }
};

interface Feeder {
    /** What the server holds about the capture now, over the recorded row. */
    now: Json;
    guest?: boolean;
    blocks: unknown[];
    undoes: unknown[];
    block: 'accept' | 'changed' | 'fail';
    undo: 'accept' | 'changed' | 'gone' | 'fail';
}

function feeder(changes: Partial<Feeder> = {}): Feeder {
    return { now: {}, blocks: [], undoes: [], block: 'accept', undo: 'accept', ...changes };
}

async function serve(page: Page, server: Feeder): Promise<void> {
    const capture = (): Json => ({ ...RECORD, ...server.now });
    await replayFeeder(page, 'light', {}, (json, url) => {
        if (url.pathname === '/api/auth/status' && server.guest) {
            return { ...(json as Json), auth_required: true, is_authenticated: false, public_access_enabled: true };
        }
        if (url.pathname === '/api/about/portrait') {
            const { detection_time, display_name, scientific_name } = capture();
            return { ...(json as Json), latest_visit: {
                frigate_event: EVENT, detection_time, display_name, scientific_name, image_url: `/api/frigate/${EVENT}/snapshot.jpg`, film_url: null
            } };
        }
        if (url.pathname === '/api/events') {
            if (url.searchParams.get('event_id') === EVENT) return [capture()];
            return (json as Json[]).map((row) => (row.frigate_event === EVENT ? capture() : row));
        }
        if (url.pathname === '/api/visits') {
            return { ...(json as Json), visits: [{ ...VISIT, representative: capture(), latest: capture() }], total: 1 };
        }
        return json;
    });
    if (server.guest) {
        await page.route((url) => url.pathname === '/api/settings', (route) => route.fulfill({ status: 401, json: { detail: 'Not authenticated' } }));
    }
    // The clip never finishes arriving, which leaves the player open on its controls.
    await page.route((url) => /\/api\/frigate\/[^/]+\/(?:recording-)?clip\.mp4$/.test(url.pathname), async (route) => {
        if (route.request().method() === 'HEAD') return route.fulfill({ status: 200 });
        await new Promise(() => {});
    });
    await page.route((url) => url.pathname === '/api/species/House%20Sparrow/info', (route) => route.fulfill({ json: {
        title: 'House sparrow', extract: 'A small bird of towns and farms.', source: 'Wikipedia', scientific_name: 'Passer domesticus',
        thumbnail_url: "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='48' height='48'/%3E"
    } }));
    await page.route((url) => url.pathname === `/api/events/${EVENT}/block-species`, (route: Route) => {
        server.blocks.push(route.request().postDataJSON());
        if (server.block === 'fail') return route.fulfill({ status: 503, json: { detail: 'The database is busy.' } });
        if (server.block === 'changed') {
            server.now = DUNNOCK;
            const { display_name, category_name, scientific_name, common_name, manual_tagged } = server.now;
            return route.fulfill({ status: 409, json: { detail: {
                code: 'identification_changed', message: 'This visit was changed elsewhere. It now reads Dunnock.',
                current: { display_name, category_name, scientific_name, common_name, manual_tagged }
            } } });
        }
        server.now = { ...BLOCKED };
        return route.fulfill({ json: { ...capture(), undo_token: 'token-block' } });
    });
    await page.route((url) => url.pathname === `/api/events/${EVENT}/undo-decision`, (route: Route) => {
        server.undoes.push(route.request().postDataJSON());
        if (server.undo === 'fail') return route.fulfill({ status: 503, json: { detail: 'The database is busy.' } });
        if (server.undo === 'changed') {
            server.now = DUNNOCK;
            return route.fulfill({ status: 409, json: { detail: { code: 'decision_changed', message: 'This capture changed after your decision, so it was not undone.' } } });
        }
        if (server.undo === 'gone') {
            // Another tab used it first, so the capture is already back as it was.
            server.now = {};
            return route.fulfill({ status: 410, json: { detail: { code: 'undo_unavailable', message: 'This decision can no longer be undone. Correct the capture by deciding again.' } } });
        }
        server.now = {};
        return route.fulfill({ json: capture() });
    });
}

const record = (page: Page): Locator => page.locator('[data-detection-detail-modal]');
const name = (page: Page): Locator => record(page).locator('#detection-modal-title');
const more = (page: Page): Locator => record(page).locator('[data-detection-more-actions]');
const blockAction = (page: Page): Locator => record(page).getByRole('button', { name: 'Block this species' });
const decision = (page: Page): Locator => record(page).locator('[data-detection-block-decision]');

async function recordOpen(page: Page): Promise<void> {
    await expect(record(page).locator('[data-detection-modal-close]')).toBeVisible(FIRST_PAINT);
    await settled(page);
}

const openers: Record<string, { open: (page: Page) => Promise<void>; behind: (page: Page) => Locator }> = {
    Explorer: {
        open: async (page) => {
            await page.goto('/events');
            const card = page.locator('[data-detection-card]').first();
            await expect(card).toBeVisible(FIRST_PAINT);
            await settled(page);
            await page.goto(`/events?event=${encodeURIComponent(EVENT)}`);
        },
        behind: (page) => page.locator('[data-detection-card]').first()
    },
    Dashboard: {
        open: async (page) => {
            await page.goto('/');
            await expect(page.locator('[data-field-log-row]').first()).toBeVisible(FIRST_PAINT);
            await page.locator('[data-field-log-row] [data-field-log-action]').first().click();
        },
        behind: (page) => page.locator('[data-field-log-row]').first()
    },
    About: {
        open: async (page) => {
            await page.goto('/about');
            await expect(page.locator('[data-feeder-portrait-visit]')).toBeVisible(FIRST_PAINT);
            await page.locator('[data-feeder-portrait-visit]').click();
        },
        behind: (page) => page.locator('[data-feeder-portrait-visit]')
    }
};

async function openRecord(page: Page, from: keyof typeof openers = 'Explorer'): Promise<void> {
    await openers[from].open(page);
    await recordOpen(page);
}

for (const [from, { behind }] of Object.entries(openers)) {
    test(`a species is blocked and the block undone in the record opened from ${from}, and the page behind follows`, async ({ page }) => {
        const server = feeder();
        await serve(page, server);
        await openRecord(page, from);
        await expect(name(page)).toHaveText('House Sparrow');
        await expect(behind(page)).toContainText('House Sparrow');
        const portrait = record(page).getByRole('img', { name: 'Reference photograph of House Sparrow' });
        await expect(portrait).toBeVisible(READY);

        await more(page).click();
        await blockAction(page).click();

        await expect(name(page)).toHaveText('Unknown bird', { ignoreCase: true });
        await expect(decision(page)).toContainText('Blocked House Sparrow.');
        // The photograph of the rejected species does not stand beside an unknown bird.
        await expect(record(page).locator('[data-detection-species-reference], [data-detection-species-reference-placeholder]')).toHaveCount(0);
        expect(server.blocks).toEqual([{ expected_category_name: 'Passer domesticus (House Sparrow)' }]);
        await expect(behind(page)).toContainText('Unknown bird', { ignoreCase: true, timeout: 5_000 });
        await expect(behind(page)).not.toContainText('House Sparrow');

        await decision(page).getByRole('button', { name: 'Undo' }).click();

        await expect(name(page)).toHaveText('House Sparrow');
        await expect(decision(page)).toContainText('Undone. This capture is back as it was.');
        await expect(decision(page).getByRole('button', { name: 'Undo' })).toHaveCount(0);
        await expect(portrait).toBeVisible(READY);
        expect(server.undoes).toEqual([{ undo_token: 'token-block' }]);
        await expect(behind(page)).toContainText('House Sparrow', { timeout: 5_000 });
        // It can be blocked again: nothing about the first block lingers.
        await more(page).click();
        await expect(blockAction(page)).toBeVisible();
    });
}

test('the action says what it will do before it is chosen, and is worked from the keyboard', async ({ page, browserName }) => {
    await serve(page, feeder());
    await openRecord(page);
    await more(page).focus();
    await page.keyboard.press('Enter');
    const action = blockAction(page);
    await expect(action).toHaveAccessibleDescription(
        'This capture becomes Unknown bird and House Sparrow goes on your blocked list, so new captures will not get that name. Captures already saved keep theirs.'
    );
    await expect(record(page).locator('#detection-block-effect')).toBeVisible();
    expect((await action.boundingBox())?.height).toBeGreaterThanOrEqual(44);

    await action.focus();
    await page.keyboard.press('Enter');

    // The row has gone with the species it named; the name it changed takes the focus.
    await expect(name(page)).toHaveText('Unknown bird', { ignoreCase: true });
    await expect(name(page)).toBeFocused();
    const status = record(page).getByRole('status').filter({ hasText: 'Blocked House Sparrow.' });
    await expect(status).toHaveAttribute('aria-live', 'polite');

    const undo = decision(page).getByRole('button', { name: 'Undo' });
    for (let step = 0; step < 4 && !(await undo.evaluate((element) => element === document.activeElement)); step += 1) {
        // Safari's plain Tab passes over buttons.
        await page.keyboard.press(browserName === 'webkit' ? 'Alt+Tab' : 'Tab');
    }
    await expect(undo).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(name(page)).toHaveText('House Sparrow');
    await expect(name(page)).toBeFocused();
});

for (const [why, now] of Object.entries({
    'an Unknown bird': BLOCKED,
    'a hidden capture': { is_hidden: true },
    'a capture a person named': { manual_tagged: true }
})) {
    test(`is not offered on ${why}`, async ({ page }) => {
        await serve(page, feeder({ now }));
        await openRecord(page);
        await more(page).click();
        await expect(record(page).locator('[data-detection-delete]')).toBeVisible(READY);
        await expect(blockAction(page)).toHaveCount(0);
    });
}

test('is never offered to a guest', async ({ page }) => {
    await serve(page, feeder({ guest: true }));
    await openRecord(page);
    await expect(name(page)).toHaveText('House Sparrow');
    await expect(more(page)).toHaveCount(0);
    await expect(blockAction(page)).toHaveCount(0);
});

test('a block refused because the name changed elsewhere says so and shows the name it has now', async ({ page }) => {
    const server = feeder({ block: 'changed' });
    await serve(page, server);
    await openRecord(page);
    await more(page).click();
    await blockAction(page).click();

    await expect(page.locator('[data-toast-container]')).toContainText('This visit was changed elsewhere. It now reads Dunnock.');
    await expect(name(page)).toHaveText('Dunnock');
    // A person named it, so there is nothing left here to block, and nothing to undo.
    await expect(blockAction(page)).toHaveCount(0);
    await expect(decision(page)).toHaveCount(0);
    await expect(name(page)).toBeFocused();
});

test('a block refused because the capture was hidden elsewhere stops offering it', async ({ page }) => {
    const server = feeder();
    await serve(page, server);
    await page.route((url) => url.pathname === `/api/events/${EVENT}/block-species`, (route) => {
        server.now = { is_hidden: true };
        return route.fulfill({ status: 409, json: { detail: {
            code: 'identification_changed', message: 'This visit was changed elsewhere. It now reads House Sparrow.',
            current: { display_name: 'House Sparrow', category_name: RECORD.category_name, scientific_name: 'Passer domesticus', common_name: 'House Sparrow', manual_tagged: false }
        } } });
    });
    await openRecord(page);
    await more(page).click();
    await blockAction(page).click();

    await expect(page.locator('[data-toast-container]')).toContainText('This visit was changed elsewhere.');
    await expect(blockAction(page)).toHaveCount(0);
    // Nothing is left to block, so More actions closed and the name has the focus.
    await expect(name(page)).toBeFocused();
    await more(page).click();
    await expect(record(page).locator('[data-detection-hide]')).toHaveText('Unhide');
});

test('a block that failed changes nothing and can be tried again from where it was', async ({ page }) => {
    const server = feeder({ block: 'fail' });
    await serve(page, server);
    await openRecord(page);
    await more(page).click();
    await blockAction(page).click();

    await expect(page.locator('[data-toast-container]')).toContainText('The database is busy.');
    await expect(name(page)).toHaveText('House Sparrow');
    await expect(decision(page)).toHaveCount(0);
    await expect(blockAction(page)).toBeFocused();
    server.block = 'accept';
    await page.keyboard.press('Enter');
    await expect(decision(page)).toContainText('Blocked House Sparrow.');
});

for (const [undo, message, nowReads] of [
    ['changed', 'This capture changed after your decision, so it was not undone.', 'Dunnock'],
    ['gone', 'This decision can no longer be undone. Correct the capture by deciding again.', 'House Sparrow']
] as const) {
    test(`an undo the server refuses (${undo}) gives the reason, the name it has now and no second try`, async ({ page }) => {
        await serve(page, feeder({ undo }));
        await openRecord(page);
        await more(page).click();
        await blockAction(page).click();
        await decision(page).getByRole('button', { name: 'Undo' }).click();

        await expect(decision(page)).toContainText(message);
        await expect(decision(page).getByRole('button', { name: 'Undo' })).toHaveCount(0);
        await expect(name(page)).toHaveText(nowReads);
        await expect(name(page)).toBeFocused();
    });
}

test('an undo that did not arrive keeps its Undo', async ({ page }) => {
    const server = feeder({ undo: 'fail' });
    await serve(page, server);
    await openRecord(page);
    await more(page).click();
    await blockAction(page).click();
    const undo = decision(page).getByRole('button', { name: 'Undo' });
    await undo.click();

    await expect(decision(page)).toContainText("Couldn't undo. Check the connection and try again.");
    await expect(undo).toBeFocused();
    server.undo = 'accept';
    await undo.click();
    await expect(name(page)).toHaveText('House Sparrow');
});

test('Undo is still there after the video is watched, and leaves once another name is saved', async ({ page }) => {
    // The clip plays at once: this is about the record the player gives back, not the loading of a clip.
    await page.addInitScript(() => { HTMLMediaElement.prototype.play = () => Promise.resolve(); });
    const server = feeder();
    await serve(page, server);
    await page.route((url) => url.pathname === `/api/events/${EVENT}`, (route) => {
        if (route.request().method() !== 'PATCH') return route.fallback();
        server.now = { display_name: 'Dunnock', common_name: 'Dunnock', category_name: 'Prunella modularis', scientific_name: 'Prunella modularis', manual_tagged: true };
        return route.fulfill({ json: { status: 'updated', event_id: EVENT, new_species: 'Dunnock', ...server.now } });
    });
    await page.route((url) => url.pathname === '/api/species/search', (route) => route.fulfill({ json: [
        { id: 'Prunella modularis', display_name: 'Dunnock', common_name: 'Dunnock', scientific_name: 'Prunella modularis' }
    ] }));
    await openRecord(page);
    await more(page).click();
    await blockAction(page).click();
    await expect(decision(page)).toContainText('Blocked House Sparrow.');

    await record(page).getByRole('button', { name: /^Play (?:video of |this capture's full clip, )/ }).click();
    await expect(page.locator('#video-player-title')).toBeVisible(READY);
    await page.getByRole('button', { name: 'Close video' }).click();
    await expect(decision(page).getByRole('button', { name: 'Undo' })).toBeVisible(READY);

    await record(page).locator('[data-detection-pick]').click();
    await page.getByRole('dialog', { name: 'Pick a different species' }).getByRole('button', { name: /^Dunnock/ }).click();
    await expect(name(page)).toHaveText('Dunnock');
    await expect(decision(page)).toHaveCount(0);
});

for (const decided of ['block', 'undo'] as const) {
    test(`a record closed before its ${decided} is answered closes quietly, and holds no Undo when opened again`, async ({ page }) => {
        const faults: string[] = [];
        page.on('pageerror', (error) => faults.push(error.message));
        const server = feeder();
        await serve(page, server);
        let answer = (): void => {};
        const held = new Promise<void>((resolve) => { answer = resolve; });
        const path = decided === 'block' ? 'block-species' : 'undo-decision';
        await page.route((url) => url.pathname === `/api/events/${EVENT}/${path}`, async (route) => {
            await held;
            return route.fallback();
        });
        await openRecord(page, 'Dashboard');
        await more(page).click();
        await blockAction(page).click();
        if (decided === 'undo') await decision(page).getByRole('button', { name: 'Undo' }).click();

        await record(page).locator('[data-detection-modal-close]').click();
        await expect(record(page)).toHaveCount(0);
        const answered = page.waitForResponse((response) => response.url().endsWith(path));
        answer();
        await answered;

        const row = openers.Dashboard.behind(page);
        await expect(row).toContainText(decided === 'block' ? 'Unknown bird' : 'House Sparrow', { ignoreCase: true, timeout: 5_000 });
        expect(faults).toEqual([]);
        await page.locator('[data-field-log-row] [data-field-log-action]').first().click();
        await recordOpen(page);
        await expect(decision(page)).toHaveCount(0);
    });
}

test('an undo answered while the video plays is in the record the video gives back', async ({ page }) => {
    await page.addInitScript(() => { HTMLMediaElement.prototype.play = () => Promise.resolve(); });
    const server = feeder();
    await serve(page, server);
    // Older than the recent history, so no list read brings the capture's name back to the record.
    await page.route((url) => url.pathname === '/api/events' && !url.searchParams.has('event_id'), (route) => route.fulfill({
        json: (RESPONSES['/api/events?limit=50&offset=0'].json as Json[]).filter((row) => row.frigate_event !== EVENT)
    }));
    let answer = (): void => {};
    const held = new Promise<void>((resolve) => { answer = resolve; });
    await page.route((url) => url.pathname === `/api/events/${EVENT}/undo-decision`, async (route) => { await held; return route.fallback(); });
    await openRecord(page);
    await more(page).click();
    await blockAction(page).click();
    await decision(page).getByRole('button', { name: 'Undo' }).click();
    await record(page).getByRole('button', { name: /^Play (?:video of |this capture's full clip, )/ }).click();
    await expect(page.locator('#video-player-title')).toBeVisible(READY);
    const recentRead = page.waitForResponse((response) => {
        const url = new URL(response.url());
        return url.pathname === '/api/events' && !url.searchParams.has('event_id');
    });
    answer();
    await recentRead;
    await page.getByRole('button', { name: 'Close video' }).click();

    await expect(decision(page)).toContainText('Undone. This capture is back as it was.');
    await expect(name(page)).toHaveText('House Sparrow');
});

test('an Undo still unanswered when the video closes cannot be sent twice', async ({ page }) => {
    await page.addInitScript(() => { HTMLMediaElement.prototype.play = () => Promise.resolve(); });
    const server = feeder();
    await serve(page, server);
    let answer = (): void => {};
    const held = new Promise<void>((resolve) => { answer = resolve; });
    let sent = 0;
    await page.route((url) => url.pathname === `/api/events/${EVENT}/undo-decision`, async (route) => { sent += 1; await held; return route.fallback(); });
    await openRecord(page);
    await more(page).click();
    await blockAction(page).click();
    await decision(page).getByRole('button', { name: 'Undo' }).click();
    await record(page).getByRole('button', { name: /^Play (?:video of |this capture's full clip, )/ }).click();
    await expect(page.locator('#video-player-title')).toBeVisible(READY);
    await page.getByRole('button', { name: 'Close video' }).click();

    await expect(decision(page).getByRole('button', { name: 'Undo' })).toBeDisabled();
    answer();
    await expect(decision(page)).toContainText('Undone. This capture is back as it was.');
    await expect(name(page)).toHaveText('House Sparrow');
    expect(sent).toBe(1);
});

test('a block still unanswered is not sent again after another capture is blocked meanwhile', async ({ page }) => {
    const other = (RESPONSES['/api/events?limit=50&offset=0'].json as Json[])
        .find((row) => row.frigate_event !== EVENT && !row.manual_tagged && row.display_name !== 'Unknown Bird') as Json;
    const server = feeder();
    await serve(page, server);
    let answer = (): void => {};
    const held = new Promise<void>((resolve) => { answer = resolve; });
    let sent = 0;
    await page.route((url) => url.pathname === `/api/events/${EVENT}/block-species`, async (route) => { sent += 1; await held; return route.fallback(); });
    await page.route((url) => url.pathname === '/api/events' && url.searchParams.get('event_id') === other.frigate_event, (route) => route.fulfill({ json: [other] }));
    await page.route((url) => url.pathname === `/api/events/${String(other.frigate_event)}/block-species`, (route) =>
        route.fulfill({ json: { ...other, ...BLOCKED, undo_token: 'token-other' } }));
    await page.route((url) => url.pathname === '/api/visits', (route) => route.fulfill({ json: {
        ...(RESPONSES['/api/visits?limit=24&offset=0&sort=newest'].json as Json), total: 2,
        visits: [{ ...RECORD, ...server.now }, other].map((capture) => ({ ...VISIT, representative: capture, latest: capture }))
    } }));
    await page.goto('/events');
    const cards = page.locator('[data-detection-card]');
    await expect(cards).toHaveCount(2, FIRST_PAINT);
    const openCard = async (index: number): Promise<void> => {
        await cards.nth(index).getByRole('button').first().click();
        await recordOpen(page);
        await more(page).click();
    };
    const close = async (): Promise<void> => {
        await record(page).locator('[data-detection-modal-close]').click();
        await expect(record(page)).toHaveCount(0);
    };
    await openCard(0);
    await blockAction(page).click();
    await close();
    await openCard(1);
    await blockAction(page).click();
    await expect(decision(page)).toContainText('Blocked ');
    await close();

    await openCard(0);
    await expect(blockAction(page)).toBeDisabled();
    expect(sent).toBe(1);
    answer();
});
