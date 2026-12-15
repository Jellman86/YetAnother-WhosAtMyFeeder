import { expect, test, type Locator, type Page, type Route } from '@playwright/test';

/**
 * Skip for now advances past a capture in the walkthrough (#1234) and defers it on the server
 * (#1183), so the next reading, on any device, lists it after the captures nobody has looked at.
 */

const at = (minutes: number): string => new Date(Date.now() - minutes * 60000).toISOString();
const start = new Date(Date.now() - 86400000).toISOString();
const noSpeciesChecks = { span: 'day', window_start: start, window_end: new Date().toISOString(), nearby_check: 'checked', species: [] };

const capture = (id: string, minutes: number) => ({
    frigate_event: id, display_name: 'Unknown Bird', common_name: null, category_name: 'Unknown Bird',
    scientific_name: null, taxa_id: null, camera_name: 'birdcam', detection_time: at(minutes), score: 0.31, manual_tagged: false,
    classification_input: { source: 'recording_frame', is_cropped: false }
});
const sparrow = { id: 'Passer montanus', common_name: 'Eurasian Tree Sparrow', scientific_name: 'Passer montanus', display_name: 'Eurasian Tree Sparrow' };

interface Server {
    hideBeforeSave?: Promise<void>;
    beforeBirdPatchReply?: (body: unknown) => Promise<void>;
    beforeFullReadReply?: (ids: string[]) => Promise<number | void>;
    externallyDecided?: Set<string>;
    externallyRestored?: Set<string>;
    /** Every Skip the server saved, in the order it saved them. */
    deferred: string[];
    /** What a skip answers unless `answers` says otherwise: saved, or the connection failing. */
    deferAnswer: 'saved' | 'unavailable';
    undoes: string[];
    /** Every Skip request as it reached the server, before any answer. */
    started?: string[];
    /** Per capture: saved, unavailable, or already decided elsewhere (`deferred: false`). */
    answers?: Record<string, 'saved' | 'unavailable' | 'decided'>;
    /** Skip requests held open until the test lets them through. */
    holds?: Map<string, Promise<void>>;
    /** A decision the server has saved but whose reply is held until the test lets it through. */
    decisionHolds?: Map<string, Promise<void>>;
    refusalHold?: Promise<void>;
    decisionBeforeSave?: Promise<void>;
    decisionsStarted?: string[];
    undoHold?: Promise<void>;
    refusals?: string[];
    failOnAttempt?: number;
    /** Every "Not a bird" request with the body it sent. */
    hides?: Array<{ id: string; body: string | null }>;
}

function gate(): { promise: Promise<void>; release: () => void } {
    let release: () => void = () => undefined;
    const promise = new Promise<void>(resolve => { release = resolve; });
    return { promise, release };
}

async function serve(page: Page, queue: Array<ReturnType<typeof capture>>, server: Server): Promise<void> {
    const decided = new Set<string>();
    await page.route(url => url.pathname.startsWith('/api/'), async (route: Route) => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        const id = path.split('/')[3] ?? '';
        const original = queue.find(item => item.frigate_event === id);
        if (path.endsWith('/defer-review') && original) {
            server.started?.push(id);
            await server.holds?.get(id);
            const answer = server.answers?.[id] ?? server.deferAnswer;
            if (answer === 'unavailable' || (server.failOnAttempt !== undefined && server.started?.length === server.failOnAttempt)) return route.fulfill({ status: 503, json: { detail: 'Service unavailable' } });
            // A capture already decided, here or elsewhere, is left alone.
            if (decided.has(id)) {
                server.refusals?.push(id);
                await server.refusalHold;
                return route.fulfill({ json: { event_id: id, deferred: false } });
            }
            if (answer === 'decided') {
                // Decided in another tab while the skip was on its way: the server leaves it alone.
                decided.add(id);
                return route.fulfill({ json: { event_id: id, deferred: false } });
            }
            server.deferred.push(id);
            return route.fulfill({ json: { event_id: id, deferred: true } });
        }
        if (path === '/api/frigate/cap-alpha/birds/1' && request.method() === 'PATCH' && server.beforeBirdPatchReply) {
            await server.beforeBirdPatchReply(request.postDataJSON());
            return route.fulfill({ json: { id: 1, species: sparrow.id, manual_species: true, is_hidden: false, is_unknown: false } });
        }
        if (request.method() === 'PATCH' && original) {
            server.decisionsStarted?.push(id);
            await server.decisionBeforeSave;
            decided.add(id);
            await server.decisionHolds?.get(id);
            return route.fulfill({ json: {
                status: 'updated', event_id: id, new_species: 'Eurasian Tree Sparrow', category_name: 'Passer montanus',
                scientific_name: 'Passer montanus', common_name: 'Eurasian Tree Sparrow', manual_tagged: true, undo_token: `token-${id}`
            } });
        }
        if (path.endsWith('/hide') && original) {
            server.hides?.push({ id, body: request.postData() });
            await server.hideBeforeSave;
            decided.add(id);
            return route.fulfill({ json: { status: 'updated', event_id: id, is_hidden: true, undo_token: `token-${id}` } });
        }
        if (path.endsWith('/undo-decision') && original) {
            server.undoes.push(id);
            await server.undoHold;
            decided.delete(id);
            return route.fulfill({ json: original });
        }
        if (path === '/api/events') return route.fulfill({ json: queue });
        if (path === '/api/events/review-queue') {
            // As the server orders them: nobody's skips first, then the skipped ones in the order they were skipped.
            const waiting = queue.filter(item => (!decided.has(item.frigate_event) || server.externallyRestored?.has(item.frigate_event)) && !server.externallyDecided?.has(item.frigate_event));
            const lastSkip = (item: ReturnType<typeof capture>): number => server.deferred.lastIndexOf(item.frigate_event);
            const ordered = [
                ...waiting.filter(item => lastSkip(item) === -1),
                ...waiting.filter(item => lastSkip(item) !== -1).sort((a, b) => lastSkip(a) - lastSkip(b))
            ];
            const limit = Number(new URL(request.url()).searchParams.get('limit'));
            const listed = ordered.slice(0, limit);
            if (limit === 500) {
                const status = await server.beforeFullReadReply?.(listed.map(item => item.frigate_event));
                if (status) return route.fulfill({ status, json: { detail: 'Review queue unavailable' } });
            }
            return route.fulfill({ json: {
                items: listed.map(event => ({ event, reason: 'unknown_species' })), total: ordered.length,
                unresolved_count: ordered.length, additional_new_species_count: 0, window_start: start, window_end: new Date().toISOString()
            } });
        }
        if (path === '/api/settings') return route.fulfill({ json: { classification_threshold: 0.6, birdnet_enabled: false } });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: {
            candidates: [], birds: id === 'cap-alpha' && server.beforeBirdPatchReply ? [{
                id: 1, bird_index: 0, candidate_id: 'cap-alpha__observed__0', clip_variant: 'recording', frame_index: 192,
                crop_box: [900, 500, 990, 590], detector_confidence: 0.88, species: 'Unknown Bird',
                classifier_label: sparrow.id, classifier_common_name: sparrow.common_name, classifier_score: 0.31,
                identity_source: 'crop', identity_score: 0.31, tracked: false,
                manual_species: false, is_hidden: false, is_unknown: true
            }, {
                id: 2, bird_index: 1, candidate_id: 'cap-alpha__observed__1', clip_variant: 'recording', frame_index: 192,
                crop_box: [1500, 900, 1720, 1140], detector_confidence: 0.94, species: 'Corvus monedula',
                common_name: 'Western Jackdaw', scientific_name: 'Coloeus monedula', classifier_label: 'Corvus monedula',
                classifier_score: 0.81, identity_source: 'crop', identity_score: 0.81, tracked: false,
                manual_species: false, is_hidden: false, is_unknown: false
            }] : []
        } });
        if (/\/(?:snapshot|thumbnail)(?:\.jpg)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
        if (path === '/api/species/search') return route.fulfill({ json: [sparrow] });
        if (path === '/api/leaderboard/species') return route.fulfill({ json: noSpeciesChecks });
        return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
    });
}

async function openDashboard(page: Page): Promise<Locator> {
    const queueRead = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/review-queue');
    await page.goto('/browser-tests/dashboard-review.html');
    await queueRead;
    return page.locator('[data-dashboard-review-queue]');
}

async function openQueue(page: Page): Promise<Locator> {
    const card = await openDashboard(page);
    await card.getByRole('button', { name: 'Work through the queue' }).click();
    return page.locator('[data-review-queue-modal]');
}

const position = (modal: Locator) => modal.locator('[data-review-position]');
const skip = (modal: Locator) => modal.getByRole('button', { name: 'Skip for now' }).click();
const pickSparrow = (modal: Locator) => modal.getByRole('button', { name: /^Eurasian Tree Sparrow .*Identify$/ }).click();
const showing = (modal: Locator, id: string) => expect(modal.locator(`img[src*="${id}"]`).first()).toBeVisible();

test('a skipped capture leaves the walkthrough without inflating the total and is deferred for next time (#1234)', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20)], server);
    const modal = await openQueue(page);
    await expect(position(modal)).toHaveText('1 of 2');
    await showing(modal, 'cap-alpha');

    await skip(modal);

    await expect(position(modal)).toHaveText('2 of 2');
    await showing(modal, 'cap-bravo');
    await expect.poll(() => server.deferred).toEqual(['cap-alpha']);
    await pickSparrow(modal);

    await expect(position(modal)).toHaveText('1 decided, 1 skipped');
    await expect(modal.locator('[data-review-skipped-note]')).toHaveText(
        '1 left for later. It stays in the queue. It comes after the others next time.'
    );
    await expect.poll(() => server.deferred).toEqual(['cap-alpha']);
});

test('the card lists a skipped capture after the others once the server has it', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20), capture('cap-charlie', 10)], server);
    const card = await openDashboard(page);
    const rows = card.locator('ul li img');
    await expect(rows).toHaveCount(3);
    await expect(rows.first()).toHaveAttribute('src', /cap-alpha/);

    await card.getByRole('button', { name: 'Work through the queue' }).click();
    const modal = page.locator('[data-review-queue-modal]');
    await skip(modal);
    await expect.poll(() => server.deferred).toEqual(['cap-alpha']);
    await modal.getByRole('button', { name: 'Close', exact: true }).click();

    await expect(rows.first()).toHaveAttribute('src', /cap-bravo/);
    await expect(rows.last()).toHaveAttribute('src', /cap-alpha/);
    await expect(card.locator('[data-review-queue-count]')).toHaveText('3');
});

test('a skip the server could not save says so, and the walkthrough still moves on', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'unavailable', undoes: [] };
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20)], server);
    const modal = await openQueue(page);

    await skip(modal);

    await expect(position(modal)).toHaveText('2 of 2');
    await expect(page.locator('[data-toast-container]')).toContainText(
        "Couldn't save the skip, so this capture may come first again next time."
    );
    expect(server.deferred).toEqual([]);
});

test('Undo after skipping goes back to the decided capture, and the skips made since come round again', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20), capture('cap-charlie', 10)], server);
    const modal = await openQueue(page);

    await pickSparrow(modal);
    await expect(position(modal)).toHaveText('2 of 3');
    await skip(modal);
    await expect(position(modal)).toHaveText('3 of 3');
    await expect(modal.locator('[data-review-decision]')).toContainText('Saved as Eurasian Tree Sparrow.');

    await modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' }).click();

    await expect.poll(() => server.undoes).toEqual(['cap-alpha']);
    await expect(position(modal)).toHaveText('1 of 3');
    await showing(modal, 'cap-alpha');
    await skip(modal);
    await skip(modal);
    await skip(modal);
    // Skipping every capture once ends the walkthrough cleanly.
    await expect(position(modal)).toHaveText('0 decided, 3 skipped');
});

const queueOfThree = () => [capture('cap-alpha', 30), capture('cap-bravo', 20), capture('cap-charlie', 10)];
const close = (modal: Locator) => modal.getByRole('button', { name: 'Close', exact: true }).click();

test('a skip still being saved goes to the back when the queue is closed and opened again', async ({ page }) => {
    const alpha = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], started: [], holds: new Map([['cap-alpha', alpha.promise]]) };
    await serve(page, queueOfThree(), server);
    let modal = await openQueue(page);
    await skip(modal);
    await showing(modal, 'cap-bravo');
    await expect.poll(() => server.started).toEqual(['cap-alpha']);

    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    modal = page.locator('[data-review-queue-modal]');

    await expect(position(modal)).toHaveText('1 of 3');
    await showing(modal, 'cap-bravo');
    alpha.release();
    await expect.poll(() => server.deferred).toEqual(['cap-alpha']);
    await showing(modal, 'cap-bravo');
    await skip(modal);
    await showing(modal, 'cap-charlie');
    await skip(modal);
    // Alpha comes up only after the captures nobody has put off.
    await showing(modal, 'cap-alpha');
});

test('skips reach the server one at a time, in the order they were clicked, and decisions still work meanwhile', async ({ page }) => {
    const alpha = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], started: [], holds: new Map([['cap-alpha', alpha.promise]]) };
    await serve(page, queueOfThree(), server);
    const modal = await openQueue(page);

    await skip(modal);
    await skip(modal);
    await showing(modal, 'cap-charlie');
    await page.waitForTimeout(300);
    expect(server.started).toEqual(['cap-alpha']);
    await pickSparrow(modal);
    await expect(modal.locator('[data-review-decision]')).toContainText('Saved as Eurasian Tree Sparrow.');

    alpha.release();

    await expect.poll(() => server.deferred).toEqual(['cap-alpha', 'cap-bravo']);
    expect(server.started).toEqual(['cap-alpha', 'cap-bravo']);
});

test('a skip that was not saved does not hold up the next one, and the summary does not claim it was', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], started: [], answers: { 'cap-alpha': 'unavailable' } };
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20)], server);
    const modal = await openQueue(page);

    for (let step = 0; step < 2; step += 1) await skip(modal);

    await expect(position(modal)).toHaveText('0 decided, 2 skipped');
    // Each skip is sent in click order; Alpha's failure does not stop Bravo's.
    await expect.poll(() => server.started).toEqual(['cap-alpha', 'cap-bravo']);
    expect(server.deferred).toEqual(['cap-bravo']);
    const note = modal.locator('[data-review-skipped-note]');
    await expect(note).toContainText('2 left for later. They stay in the queue.');
    await expect(note).toContainText('1 skip was not saved, so that capture may come first again next time.');
    await expect(note).not.toContainText('come after the others next time');
    await expect(page.locator('[data-toast-container]')).toContainText("Couldn't save the skip");
});

test('the summary says where skipped captures go only once every skip is saved', async ({ page }) => {
    const bravo = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], started: [], holds: new Map([['cap-bravo', bravo.promise]]) };
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20)], server);
    const modal = await openQueue(page);

    for (let step = 0; step < 2; step += 1) await skip(modal);

    const note = modal.locator('[data-review-skipped-note]');
    await expect(note).toContainText('Saving the skips.');
    await expect(note).not.toContainText('come after the others next time');
    bravo.release();
    await expect(note).toContainText('They come after the others next time.');
});

test('a capture decided elsewhere leaves the walkthrough when its skip comes back, even after moving on', async ({ page }) => {
    const alpha = gate();
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], started: [],
        answers: { 'cap-alpha': 'decided' }, holds: new Map([['cap-alpha', alpha.promise]])
    };
    await serve(page, queueOfThree(), server);
    const modal = await openQueue(page);
    await skip(modal);
    await showing(modal, 'cap-bravo');

    alpha.release();
    await expect(position(modal)).toHaveText('1 of 2');
    await skip(modal);
    await skip(modal);

    await expect(modal.locator('img[src*="cap-alpha"]')).toHaveCount(0);
    await expect(position(modal)).toHaveText('0 decided, 2 skipped, 1 no longer waiting');
});

test('a capture decided elsewhere leaves while it is on screen, taking its decision buttons with it', async ({ page }) => {
    const alpha = gate();
    const externallyDecided = new Set<string>();
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], started: [], externallyDecided,
        answers: { 'cap-alpha': 'decided' }, holds: new Map([['cap-alpha', alpha.promise]])
    };
    await serve(page, queueOfThree(), server);
    const modal = await openQueue(page);
    await skip(modal);
    await showing(modal, 'cap-bravo');

    // Bravo is decided elsewhere while it is on screen; Alpha's refused skip triggers the full read.
    externallyDecided.add('cap-bravo');
    alpha.release();

    await showing(modal, 'cap-charlie');
    await expect(modal.locator('img[src*="cap-bravo"]')).toHaveCount(0);
    await skip(modal);
    await expect(position(modal)).toHaveText('0 decided, 1 skipped, 2 no longer waiting');
});

test('a capture decided elsewhere also leaves a walkthrough opened again before its skip came back', async ({ page }) => {
    const alpha = gate();
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], started: [],
        answers: { 'cap-alpha': 'decided' }, holds: new Map([['cap-alpha', alpha.promise]])
    };
    await serve(page, queueOfThree(), server);
    let modal = await openQueue(page);
    await skip(modal);
    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    modal = page.locator('[data-review-queue-modal]');
    await showing(modal, 'cap-bravo');

    alpha.release();
    await expect.poll(() => server.started).toEqual(['cap-alpha']);
    await skip(modal);
    await skip(modal);

    await expect(modal.locator('img[src*="cap-alpha"]')).toHaveCount(0);
    await expect(position(modal)).toHaveText('0 decided, 2 skipped, 1 no longer waiting');
});

for (const order of ['the skip', 'the decision'] as const) {
    test(`Undo of a decision made while its earlier skip was still on its way works when ${order} answers first`, async ({ page }) => {
        const alphaSkip = gate();
        const alphaDecision = gate();
        const server: Server = {
            deferred: [], deferAnswer: 'saved', undoes: [], started: [],
            holds: new Map([['cap-alpha', alphaSkip.promise]]), decisionHolds: new Map([['cap-alpha', alphaDecision.promise]])
        };
        await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20)], server);
        let modal = await openQueue(page);
        await skip(modal);
        await close(modal);
        await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
        modal = page.locator('[data-review-queue-modal]');
        await showing(modal, 'cap-bravo');
        await skip(modal);
        await showing(modal, 'cap-alpha');
        // The server saves the pick before it reaches Alpha's skip, so that skip is refused.
        await pickSparrow(modal);

        if (order === 'the skip') {
            alphaSkip.release();
            await expect.poll(() => server.started).toEqual(['cap-alpha', 'cap-bravo']);
            alphaDecision.release();
        } else {
            alphaDecision.release();
            await expect(modal.locator('[data-review-decision]')).toContainText('Saved as Eurasian Tree Sparrow.');
            alphaSkip.release();
            await expect.poll(() => server.started).toEqual(['cap-alpha', 'cap-bravo']);
        }
        await expect(modal.locator('[data-review-decision]')).toContainText('Saved as Eurasian Tree Sparrow.');
        await expect(position(modal)).toHaveText('1 decided, 1 skipped');

        await modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' }).click();

        await expect.poll(() => server.undoes).toEqual(['cap-alpha']);
        await expect(modal.locator('[data-review-decision]')).toContainText('Undone. This capture is back as it was.');
        await showing(modal, 'cap-alpha');
        await expect(modal.locator('img[src*="cap-bravo"]')).toHaveCount(0);
        // Alpha waits again: skipping it now is saved, and both come round after the others next time.
        await skip(modal);
        await expect(position(modal)).toHaveText('0 decided, 2 skipped');
        await expect.poll(() => server.deferred).toEqual(['cap-bravo', 'cap-alpha']);
        await expect(modal.locator('[data-review-skipped-note]')).toContainText('They come after the others next time.');
    });
}

test('a walkthrough whose only capture was hidden elsewhere says so, and never that every visit has a species', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], started: [], answers: { 'cap-alpha': 'decided' } };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);

    await skip(modal);

    await expect(position(modal)).toHaveText('0 decided, 0 skipped, 1 no longer waiting');
    await expect(modal).toContainText('1 capture no longer needs your call. It was decided or hidden elsewhere, or fell outside the Dashboard window.');
    await expect(modal).not.toContainText('Every visit has a species');
});

// Review round 3: the server decides whether a capture still waits.
const undo = (modal: Locator) => modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo', exact: true }).click();
const saved = (modal: Locator) => expect(modal.locator('[data-review-decision]')).toContainText('Saved as Eurasian Tree Sparrow.');
const undone = (modal: Locator) => expect(modal.locator('[data-review-decision]')).toContainText('Undone. This capture is back as it was.');
const queueOfTwo = () => [capture('cap-alpha', 30), capture('cap-bravo', 20)];

test('a same-decision refusal delivered after Undo cannot overtake a new skip', async ({ page }) => {
    const beforeEvaluation = gate();
    const beforeReply = gate();
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], started: [], refusals: [],
        holds: new Map([['cap-alpha', beforeEvaluation.promise]]), refusalHold: beforeReply.promise
    };
    await serve(page, [capture('cap-alpha', 30)], server);
    let modal = await openQueue(page);
    await skip(modal);
    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    modal = page.locator('[data-review-queue-modal]');
    await pickSparrow(modal);
    await saved(modal);
    beforeEvaluation.release();
    await expect.poll(() => server.refusals).toEqual(['cap-alpha']);
    await undo(modal);
    await undone(modal);
    await showing(modal, 'cap-alpha');
    await skip(modal);
    beforeReply.release();
    await expect.poll(() => server.deferred).toEqual(['cap-alpha']);
    await expect(position(modal)).toHaveText('0 decided, 1 skipped');
    await expect(modal.locator('[data-review-skipped-note]')).toContainText('It comes after the others next time.');
});

test('a pre-Undo skip processed after a new external decision still retires the capture', async ({ page }) => {
    const skipEvaluation = gate();
    const answers: NonNullable<Server['answers']> = {};
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], started: [], answers,
        holds: new Map([['cap-alpha', skipEvaluation.promise]])
    };
    await serve(page, queueOfTwo(), server);
    let modal = await openQueue(page);
    await skip(modal);
    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    modal = page.locator('[data-review-queue-modal]');
    await showing(modal, 'cap-bravo');
    await skip(modal);
    await showing(modal, 'cap-alpha');
    await pickSparrow(modal);
    await saved(modal);
    await undo(modal);
    await undone(modal);
    await showing(modal, 'cap-alpha');

    // Another tab decides Alpha after Undo. The old skip is only now evaluated.
    answers['cap-alpha'] = 'decided';
    const refused = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/cap-alpha/defer-review');
    skipEvaluation.release();
    expect(await (await refused).json()).toEqual({ event_id: 'cap-alpha', deferred: false });
    await expect.poll(() => server.deferred).toEqual(['cap-bravo']);
    await expect(position(modal)).toHaveText('0 decided, 1 skipped, 1 no longer waiting');
});

test('a first skip refusal still retires a capture when its queued second skip cannot be saved', async ({ page }) => {
    const skipEvaluation = gate();
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], started: [], answers: { 'cap-alpha': 'decided' },
        holds: new Map([['cap-alpha', skipEvaluation.promise]]), failOnAttempt: 2
    };
    await serve(page, [capture('cap-alpha', 30)], server);
    let modal = await openQueue(page);
    await skip(modal);
    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    modal = page.locator('[data-review-queue-modal]');
    await skip(modal);
    const firstRefusal = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/cap-alpha/defer-review' && response.ok());
    skipEvaluation.release();
    expect(await (await firstRefusal).json()).toEqual({ event_id: 'cap-alpha', deferred: false });
    await expect.poll(() => server.started).toEqual(['cap-alpha', 'cap-alpha']);
    await expect(position(modal)).toHaveText('0 decided, 0 skipped, 1 no longer waiting');
});

test('a walkthrough reopened during Undo includes the restored capture', async ({ page }) => {
    const undoEvaluation = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], undoHold: undoEvaluation.promise };
    await serve(page, queueOfTwo(), server);
    const modal = await openQueue(page);
    await pickSparrow(modal);
    await saved(modal);
    await showing(modal, 'cap-bravo');
    await undo(modal);
    await expect.poll(() => server.undoes).toEqual(['cap-alpha']);
    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    await showing(modal, 'cap-bravo');

    const restored = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/cap-alpha/undo-decision');
    undoEvaluation.release();
    expect((await restored).ok()).toBe(true);
    await pickSparrow(modal);
    await saved(modal);
    await expect(modal).not.toContainText('Every visit has a species.');
});

test('actual species assignment on the only capture can finish with the species completion note', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);
    await pickSparrow(modal);
    await saved(modal);
    await expect(modal).toContainText('Every visit has a species.');
});

test('a same-decision refusal arriving after Undo leaves the capture visible before any new skip', async ({ page }) => {
    const beforeEvaluation = gate();
    const beforeReply = gate();
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], started: [], refusals: [],
        holds: new Map([['cap-alpha', beforeEvaluation.promise]]), refusalHold: beforeReply.promise
    };
    await serve(page, queueOfTwo(), server);
    let modal = await openQueue(page);
    await skip(modal);
    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    modal = page.locator('[data-review-queue-modal]');
    await showing(modal, 'cap-bravo');
    await skip(modal);
    await pickSparrow(modal);
    await saved(modal);
    beforeEvaluation.release();
    await expect.poll(() => server.refusals).toEqual(['cap-alpha']);
    await undo(modal);
    await undone(modal);

    const nextSkip = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/cap-bravo/defer-review');
    beforeReply.release();
    expect((await nextSkip).ok()).toBe(true);
    await showing(modal, 'cap-alpha');
    await expect(modal.getByRole('button', { name: 'Skip for now' })).toBeEnabled();
    await skip(modal);
    await expect.poll(() => server.deferred).toEqual(['cap-bravo', 'cap-alpha']);
});

test('a walkthrough reopened during a decision removes the newly decided capture', async ({ page }) => {
    const decision = gate();
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], decisionsStarted: [],
        decisionBeforeSave: decision.promise
    };
    await serve(page, queueOfTwo(), server);
    let modal = await openQueue(page);
    await skip(modal);
    await skip(modal);
    await expect.poll(() => server.deferred).toEqual(['cap-alpha', 'cap-bravo']);
    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    modal = page.locator('[data-review-queue-modal]');
    await showing(modal, 'cap-alpha');
    await pickSparrow(modal);
    await expect.poll(() => server.decisionsStarted).toEqual(['cap-alpha']);
    await close(modal);
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    await showing(modal, 'cap-alpha');

    const freshCard = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/review-queue');
    decision.release();
    expect((await (await freshCard).json()).total).toBe(1);
    await showing(modal, 'cap-bravo');
});

test('"Not a bird, hide it" asks the server to hide the capture outright, never to flip it', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], hides: [] };
    await serve(page, queueOfTwo(), server);
    const modal = await openQueue(page);

    await modal.getByRole('button', { name: 'Not a bird, hide it' }).click();

    await expect.poll(() => server.hides).toEqual([{ id: 'cap-alpha', body: '{"hidden":true}' }]);
    await showing(modal, 'cap-bravo');
});

// Review round 4: one server reading, the writes in flight, and one full read at a time.
const isQueueRead = (url: string, limit: number) => {
    const u = new URL(url);
    return u.pathname === '/api/events/review-queue' && Number(u.searchParams.get('limit')) === limit;
};
const workQueue = (page: Page) => page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' });

test('opening discards a queue snapshot if a decision finishes before that snapshot arrives', async ({ page }) => {
    const decision = gate();
    const openingRead = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], decisionsStarted: [], decisionBeforeSave: decision.promise };
    await serve(page, queueOfTwo(), server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    await pickSparrow(modal);
    await expect.poll(() => server.decisionsStarted).toEqual(['cap-alpha']);
    await modal.getByRole('button', { name: 'Close', exact: true }).click();
    let snapshot: string[] = [];
    server.beforeFullReadReply = async ids => {
        if (snapshot.length) return;
        snapshot = ids;
        await openingRead.promise;
    };
    await workQueue(page).click();
    await expect.poll(() => snapshot).toEqual(['cap-alpha', 'cap-bravo']);
    const freshCard = page.waitForResponse(r => isQueueRead(r.url(), 8));
    decision.release();
    expect((await (await freshCard).json()).total).toBe(1);
    openingRead.release();

    await expect(modal).toBeVisible();
    await expect(modal.getByRole('button', { name: 'Not a bird, hide it' })).toBeEnabled();
    await showing(modal, 'cap-bravo');
});

test('opening discards a queue snapshot if a hide finishes before that snapshot arrives', async ({ page }) => {
    const decision = gate();
    const openingRead = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], hides: [], hideBeforeSave: decision.promise };
    await serve(page, queueOfTwo(), server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    await modal.getByRole('button', { name: 'Not a bird, hide it' }).click();
    await expect.poll(() => server.hides?.map(hide => hide.id)).toEqual(['cap-alpha']);
    await modal.getByRole('button', { name: 'Close', exact: true }).click();
    let snapshot: string[] = [];
    server.beforeFullReadReply = async ids => {
        if (snapshot.length) return;
        snapshot = ids;
        await openingRead.promise;
    };
    await workQueue(page).click();
    await expect.poll(() => snapshot).toEqual(['cap-alpha', 'cap-bravo']);
    const freshCard = page.waitForResponse(r => isQueueRead(r.url(), 8));
    decision.release();
    expect((await (await freshCard).json()).total).toBe(1);
    openingRead.release();

    await expect(modal).toBeVisible();
    await expect(modal.getByRole('button', { name: 'Not a bird, hide it' })).toBeEnabled();
    await showing(modal, 'cap-bravo');
});

test('deciding the next capture keeps a known-absent capture retired and counts the save', async ({ page }) => {
    const firstSkip = gate();
    const decision = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], started: [], decisionsStarted: [],
        holds: new Map([['cap-alpha', firstSkip.promise]]), answers: { 'cap-alpha': 'decided' }, decisionBeforeSave: decision.promise };
    await serve(page, queueOfTwo(), server);
    const modal = await openQueue(page);
    await skip(modal);
    await showing(modal, 'cap-bravo');
    firstSkip.release();
    await expect(position(modal)).toHaveText('1 of 1');
    await showing(modal, 'cap-bravo');
    await pickSparrow(modal);
    await expect.poll(() => server.decisionsStarted).toEqual(['cap-bravo']);
    const pictureWhileSaving = await modal.locator('img[src*="cap-alpha"]').count();
    decision.release();
    await saved(modal);
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible();
    expect.soft(pictureWhileSaving).toBe(0);
    await expect(position(modal)).toHaveText('1 decided, 0 skipped, 1 no longer waiting');
});

test('the last decision needs a post-walkthrough read and coalesces simultaneous full reads', async ({ page }) => {
    const read = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], decisionsStarted: [] };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    const fullReads: string[][] = [];
    server.beforeFullReadReply = async ids => { fullReads.push(ids); await read.promise; };
    await pickSparrow(modal);
    await saved(modal);
    await expect(modal.getByText('Checking what is still waiting.')).toBeVisible();
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toHaveCount(0);
    await expect.poll(() => fullReads.length).toBeGreaterThanOrEqual(1);
    const overlapping = fullReads.length;
    read.release();
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible();
    expect(overlapping).toBe(1);
});

test('when the completion read fails it stops saying it is checking', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    let fullReads = 0;
    server.beforeFullReadReply = async () => { fullReads += 1; return 503; };
    const unavailable = page.waitForResponse(r => isQueueRead(r.url(), 500) && r.status() === 503);
    await pickSparrow(modal);
    await saved(modal);
    await unavailable;
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toHaveCount(0);
    await expect(modal.getByText('Checking what is still waiting.')).toHaveCount(0);
    expect(fullReads).toBeLessThanOrEqual(2);
});

test('a capture shown again in Explorer is still waiting even if this walkthrough already hid it', async ({ page }) => {
    const externallyRestored = new Set<string>();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], externallyRestored };
    await serve(page, queueOfTwo(), server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    const afterHideRead = page.waitForResponse(r => isQueueRead(r.url(), 500));
    await modal.getByRole('button', { name: 'Not a bird, hide it' }).click();
    await showing(modal, 'cap-bravo');
    const afterHide = await (await afterHideRead).json();
    expect(afterHide.items[0].event.frigate_event).toBe('cap-bravo');

    externallyRestored.add('cap-alpha');
    const read = page.waitForResponse(r => isQueueRead(r.url(), 500));
    await pickSparrow(modal);
    await saved(modal);
    const result = await (await read).json();
    expect(result.total).toBe(1);
    expect(result.items[0].event.frigate_event).toBe('cap-alpha');
    await expect(modal.getByText('Checking what is still waiting.')).toHaveCount(0);
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toHaveCount(0);
    await expect(modal.locator('[data-review-more-waiting]')).toContainText('1 more is waiting');
});

test('a late reconciliation from before a decision cannot supersede a newer reading', async ({ page }) => {
    const first = gate();
    const mutation = gate();
    const externallyDecided = new Set<string>();
    const server: Server = {
        deferred: [], deferAnswer: 'saved', undoes: [], decisionsStarted: [],
        answers: { 'cap-alpha': 'decided' }, decisionBeforeSave: mutation.promise, externallyDecided
    };
    await serve(page, [...queueOfTwo(), capture('cap-charlie', 10)], server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    const started: string[][] = [];
    server.beforeFullReadReply = async ids => {
        started.push(ids);
        if (started.length === 1) await first.promise;
    };
    await skip(modal);
    await expect.poll(() => started[0]).toEqual(['cap-bravo', 'cap-charlie']);
    await showing(modal, 'cap-bravo');
    await pickSparrow(modal);
    await expect.poll(() => server.decisionsStarted).toEqual(['cap-bravo']);
    externallyDecided.add('cap-charlie');
    mutation.release();
    await saved(modal);
    // One full read at a time: the read that would show Charlie decided waits behind the older one,
    // so Charlie stays on screen until both have answered.
    await showing(modal, 'cap-charlie');
    const superseded = page.waitForResponse(async response => isQueueRead(response.url(), 500)
        && (await response.json()).total === 2);
    first.release();
    await superseded;
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible();
    await expect(position(modal)).toHaveText('1 decided, 0 skipped, 2 no longer waiting');
});

test('multiple straightforward saves keep no more than one full queue request in flight', async ({ page }) => {
    const hold = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, Array.from({ length: 4 }, (_, i) => capture('cap-' + i, 20 - i)), server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-0');
    const requests: string[][] = [];
    server.beforeFullReadReply = async ids => { requests.push(ids); await hold.promise; };
    for (let index = 0; index < 4; index++) {
        await showing(modal, 'cap-' + index);
        await pickSparrow(modal);
    }
    await expect(modal.getByText('Checking what is still waiting.')).toBeVisible();
    const overlapping = requests.length;
    hold.release();
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible();
    expect(overlapping).toBe(1);
});

// Review round 5: a decision is in flight until all of it has settled, and no full read waits for ever.
test('a saved identification with a counted-bird update still goes into the decided tally', async ({ page }) => {
    const birdReply = gate();
    let birdWrite: unknown;
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], beforeBirdPatchReply: async body => {
        birdWrite = body;
        await birdReply.promise;
    } };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);
    await expect(modal.locator('[data-counted-bird-row="1"]')).toBeVisible();
    await pickSparrow(modal);
    await expect.poll(() => birdWrite).toEqual({ species: sparrow.id, undo_token: 'token-cap-alpha' });
    // The capture's own save is done and the queue no longer lists it, but the decision is not:
    // nothing may count it as gone, or finish the walkthrough, until the bird's reply too.
    let finishedWhileUpdatingBird = false;
    try {
        await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible({ timeout: 1500 });
        finishedWhileUpdatingBird = true;
    } catch {
        // Remaining on the current capture until the action resolves is also valid.
    }
    birdReply.release();
    await saved(modal);
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible();
    expect(finishedWhileUpdatingBird).toBe(false);
    await expect(position(modal)).toHaveText('1 decided, 0 skipped');
    await expect(modal.locator('[data-review-left-elsewhere]')).toHaveCount(0);
    await modal.getByRole('button', { name: 'Undo', exact: true }).click();
    await showing(modal, 'cap-alpha');
    expect(server.undoes).toEqual(['cap-alpha']);
});

test('Retry confirms the queue without replaying the saved decision', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], decisionsStarted: [] };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    server.beforeFullReadReply = async () => 503;
    await pickSparrow(modal);
    await saved(modal);
    const retry = modal.getByRole('button', { name: 'Retry', exact: true });
    await expect(retry).toBeVisible();
    await expect(modal.locator('[data-review-check-failed]')).toContainText("Couldn't check what is still waiting");
    await expect(modal.getByText('Checking what is still waiting.')).toHaveCount(0);
    server.beforeFullReadReply = async () => undefined;
    await retry.click();
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible();
    await expect(retry).toHaveCount(0);
    expect(server.decisionsStarted).toEqual(['cap-alpha']);
});

test('a full read that never answers gives way at its time limit to the read after the walkthrough', async ({ page }) => {
    await page.clock.install();
    const stalled = gate();
    const reads: string[][] = [];
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    server.beforeFullReadReply = async ids => {
        reads.push(ids);
        if (reads.length === 1) await stalled.promise;
    };
    await pickSparrow(modal);
    await saved(modal);
    await expect.poll(() => reads.length).toBe(1);
    await expect(modal.locator('[data-review-checking]')).toBeVisible();

    await page.clock.fastForward(31_000);

    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible();
    expect(reads.length).toBe(2);
    stalled.release();
});

test('a final read that never answers ends in Retry, not in checking for ever', async ({ page }) => {
    await page.clock.install();
    const stalled = gate();
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);
    await showing(modal, 'cap-alpha');
    server.beforeFullReadReply = async () => { await stalled.promise; };
    await pickSparrow(modal);
    await saved(modal);
    await expect(modal.locator('[data-review-checking]')).toBeVisible();

    await page.clock.fastForward(31_000);
    await page.clock.fastForward(31_000);

    await expect(modal.getByRole('button', { name: 'Retry', exact: true })).toBeVisible();
    await expect(modal.locator('[data-review-checking]')).toHaveCount(0);
    stalled.release();
});

test('a refused skip of a capture that still waits says it was not saved, never that it is saving', async ({ page }) => {
    const answers: NonNullable<Server['answers']> = { 'cap-alpha': 'decided' };
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [], started: [], answers, externallyRestored: new Set(['cap-alpha']) };
    await serve(page, [capture('cap-alpha', 30)], server);
    const modal = await openQueue(page);

    // Hidden in another tab, so the server refuses the skip, then shown again before the queue is read.
    const refused = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/cap-alpha/defer-review');
    await skip(modal);
    expect(await (await refused).json()).toEqual({ event_id: 'cap-alpha', deferred: false });

    await expect(position(modal)).toHaveText('0 decided, 1 skipped');
    const note = modal.locator('[data-review-skipped-note]');
    await expect(note).toContainText('1 skip was not saved, so that capture may come first again next time.');
    await expect(note).not.toContainText('Saving the skip');
});
