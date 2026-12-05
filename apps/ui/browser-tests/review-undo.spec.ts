import { expect, test, type Locator, type Page, type Route } from '@playwright/test';

/**
 * Undo the last decision in Needs your call (#1179). After each decision the dialog's header says
 * what was saved and offers Undo until the next decision is made or the dialog closes.
 */

const at = (minutes: number): string => new Date(Date.now() - minutes * 60000).toISOString();
const start = new Date(Date.now() - 86400000).toISOString();
const noSpeciesChecks = { span: 'day', window_start: start, window_end: new Date().toISOString(), nearby_check: 'checked', species: [] };

const starling = {
    frigate_event: 'review-starling', display_name: "Tristram's Starling", common_name: "Tristram's Starling",
    category_name: 'Onychognathus tristramii', scientific_name: 'Onychognathus tristramii', taxa_id: 123,
    camera_name: 'birdcam', detection_time: at(3), score: 0.52, manual_tagged: false,
    classification_input: { source: 'recording_frame', is_cropped: false }
};
const unknown = {
    frigate_event: 'review-unknown', display_name: 'Unknown Bird', common_name: null, category_name: 'Unknown Bird',
    scientific_name: null, taxa_id: null, camera_name: 'birdcam', detection_time: at(2), score: 0.31, manual_tagged: false,
    classification_input: { source: 'recording_frame', is_cropped: false }
};
const sparrow = { id: 'Passer montanus', common_name: 'Eurasian Tree Sparrow', scientific_name: 'Passer montanus', display_name: 'Eurasian Tree Sparrow' };

interface Fixture {
    undoes: Array<{ id: string; token: string }>;
    /** What the undo answers: the capture restored, or a refusal. */
    undoAnswer: 'restore' | 'changed';
    /** Captures another tab decided or hid, which a full read no longer lists. */
    decidedElsewhere?: Set<string>;
}

async function serve(page: Page, queue: Array<typeof starling | typeof unknown>, fixture: Fixture): Promise<void> {
    const reasons: Record<string, string> = { 'review-starling': 'new_species', 'review-unknown': 'unknown_species' };
    // What the server holds as decided, so a full read lists only what still waits.
    const decided = new Set<string>();
    await page.route(url => url.pathname.startsWith('/api/'), (route: Route) => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        const id = path.split('/')[3] ?? '';
        const original = queue.find(item => item.frigate_event === id);
        if (request.method() === 'PATCH' && original) {
            decided.add(id);
            return route.fulfill({ json: {
                status: 'updated', event_id: id, new_species: 'Eurasian Tree Sparrow', category_name: 'Passer montanus',
                scientific_name: 'Passer montanus', common_name: 'Eurasian Tree Sparrow', manual_tagged: true, undo_token: `token-${id}`
            } });
        }
        if (path.endsWith('/defer-review') && original) return route.fulfill({ json: { event_id: id, deferred: true } });
        if (path.endsWith('/hide') && original) decided.add(id);
        if (path.endsWith('/hide') && original) return route.fulfill({ json: { status: 'updated', event_id: id, is_hidden: true, undo_token: `token-${id}` } });
        if (path.endsWith('/block-species') && original) {
            return route.fulfill({ json: {
                ...original, display_name: 'Unknown Bird', category_name: 'Unknown Bird', common_name: null, scientific_name: null,
                taxa_id: null, score: 0, classification_input: { source: 'owner_species_rejection' }, undo_token: `token-${id}`
            } });
        }
        if (path.endsWith('/undo-decision') && original) {
            fixture.undoes.push({ id, token: request.postDataJSON().undo_token });
            if (fixture.undoAnswer === 'changed') {
                return route.fulfill({ status: 409, json: { detail: { code: 'decision_changed', message: 'This capture changed after your decision, so it was not undone.' } } });
            }
            decided.delete(id);
            return route.fulfill({ json: original });
        }
        if (path === '/api/events') return route.fulfill({ json: queue });
        if (path === '/api/events/review-queue') {
            const waiting = queue.filter(event => !decided.has(event.frigate_event) && !fixture.decidedElsewhere?.has(event.frigate_event));
            return route.fulfill({ json: {
                items: waiting.map(event => ({ event, reason: reasons[event.frigate_event] })), total: waiting.length,
                unresolved_count: waiting.length, additional_new_species_count: 0, window_start: start, window_end: new Date().toISOString()
            } });
        }
        if (path === '/api/settings') return route.fulfill({ json: { classification_threshold: 0.6, birdnet_enabled: false } });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (/\/(?:snapshot|thumbnail)(?:\.jpg)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
        if (path === '/api/species/search') return route.fulfill({ json: [sparrow] });
        if (path === '/api/leaderboard/species') return route.fulfill({ json: noSpeciesChecks });
        return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
    });
}

async function openQueue(page: Page): Promise<Locator> {
    const queueRead = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/review-queue');
    await page.goto('/browser-tests/dashboard-review.html');
    await queueRead;
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();
    return page.locator('[data-review-queue-modal]');
}

const pickSparrow = (modal: Locator) => modal.getByRole('button', { name: /^Eurasian Tree Sparrow .*Identify$/ }).click();

test('a species pick says what was saved, and Undo takes the owner back to the capture as it was', async ({ page }) => {
    const fixture: Fixture = { undoes: [], undoAnswer: 'restore' };
    await serve(page, [starling, unknown], fixture);
    const modal = await openQueue(page);
    const header = modal.locator('#review-session-title').locator('xpath=../..');
    const headerHeight = (await header.boundingBox())?.height;
    await expect(modal.locator('[data-review-decision]')).toHaveCount(0);

    await pickSparrow(modal);

    await expect(modal.locator('[data-review-position]')).toHaveText('2 of 2');
    const line = modal.locator('[data-review-decision]');
    await expect(line).toContainText('Saved as Eurasian Tree Sparrow.');
    await expect(modal.locator('#review-decision-status')).toHaveText('Saved as Eurasian Tree Sparrow.');
    await expect(modal.locator('#review-decision-status')).toHaveAttribute('aria-live', 'polite');
    // On a wide screen the line shares the header's row, so the next capture does not move for it.
    expect((await header.boundingBox())?.height).toBe(headerHeight);

    await line.getByRole('button', { name: 'Undo' }).click();

    await expect.poll(() => fixture.undoes).toEqual([{ id: 'review-starling', token: 'token-review-starling' }]);
    await expect(modal.locator('[data-review-position]')).toHaveText('1 of 2');
    await expect(modal.getByRole('button', { name: "Confirm Tristram's Starling", exact: true })).toBeVisible();
    await expect(line).toContainText('Undone. This capture is back as it was.');
    await expect(line.getByRole('button', { name: 'Undo' })).toHaveCount(0);
    await expect(modal.locator('[data-review-reason]')).toBeFocused();
});

test('Undo is reached from the keyboard with visible focus, and the line stays until the next decision', async ({ page }) => {
    const fixture: Fixture = { undoes: [], undoAnswer: 'restore' };
    await serve(page, [starling, unknown], fixture);
    const modal = await openQueue(page);

    await modal.getByRole('button', { name: 'Not a bird, hide it' }).click();
    await expect(modal.locator('[data-review-decision]')).toContainText('Hidden as not a bird.');
    // No timer takes it away while someone is reading it.
    await page.waitForTimeout(1500);
    await expect(modal.locator('[data-review-decision]')).toContainText('Hidden as not a bird.');

    await modal.getByRole('dialog').focus();
    await page.keyboard.press('Tab');
    const undo = modal.getByRole('button', { name: 'Undo' });
    await expect(undo).toBeFocused();
    expect(await undo.evaluate(element => element.matches(':focus-visible'))).toBe(true);
    await expect(undo).toHaveAttribute('aria-describedby', 'review-decision-status');
    await page.keyboard.press('Enter');

    await expect.poll(() => fixture.undoes.map(undone => undone.id)).toEqual(['review-starling']);
    await expect(modal.locator('[data-review-position]')).toHaveText('1 of 2');

    await modal.getByRole('button', { name: 'Skip for now' }).click();
    await expect(modal.locator('[data-review-decision]')).toContainText('Undone.');
    await pickSparrow(modal);
    await expect(modal.locator('[data-review-decision]')).toContainText('Saved as Eurasian Tree Sparrow.');
});

test('undoing the last decision of the queue reopens it on that capture', async ({ page }) => {
    const fixture: Fixture = { undoes: [], undoAnswer: 'restore' };
    await serve(page, [starling], fixture);
    const modal = await openQueue(page);

    await pickSparrow(modal);
    await expect(modal.getByRole('heading', { name: 'Queue clear' })).toBeVisible();
    await modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' }).click();

    await expect(modal.locator('[data-review-position]')).toHaveText('1 of 1');
    await expect(modal.getByRole('button', { name: "Confirm Tristram's Starling", exact: true })).toBeVisible();
});

test('a block is undone on the capture it was made on', async ({ page }) => {
    const fixture: Fixture = { undoes: [], undoAnswer: 'restore' };
    await serve(page, [starling, unknown], fixture);
    const modal = await openQueue(page);

    await modal.getByRole('button', { name: 'Block this species' }).click();
    await expect(modal.locator('[data-review-decision]')).toContainText("Blocked Tristram's Starling.");
    await modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' }).click();

    await expect.poll(() => fixture.undoes.map(undone => undone.id)).toEqual(['review-starling']);
    await expect(modal.locator('[data-review-position]')).toHaveText('1 of 2');
    await expect(modal.getByRole('button', { name: 'Block this species' })).toBeVisible();
});

test('a capture whose block was undone leaves once another tab decides it', async ({ page }) => {
    const fixture: Fixture = { undoes: [], undoAnswer: 'restore', decidedElsewhere: new Set() };
    await serve(page, [starling, unknown], fixture);
    const modal = await openQueue(page);
    await modal.getByRole('button', { name: 'Block this species' }).click();
    await expect(modal.locator('[data-review-decision]')).toContainText("Blocked Tristram's Starling.");

    // Another tab decides the starling, so the reading taken after the Undo no longer lists it.
    fixture.decidedElsewhere?.add('review-starling');
    await modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' }).click();

    await expect.poll(() => fixture.undoes.map(undone => undone.id)).toEqual(['review-starling']);
    await expect(modal.locator('img[src*="review-unknown"]').first()).toBeVisible();
    await expect(modal.getByRole('button', { name: "Confirm Tristram's Starling", exact: true })).toHaveCount(0);
    await modal.getByRole('button', { name: 'Skip for now' }).click();
    await modal.getByRole('button', { name: 'Skip for now' }).click();
    await expect(modal.locator('[data-review-position]')).toHaveText('0 decided, 1 skipped, 1 no longer waiting');
});

test('an undo refused because the capture changed says so and offers no second try', async ({ page }) => {
    const fixture: Fixture = { undoes: [], undoAnswer: 'changed' };
    await serve(page, [starling, unknown], fixture);
    const modal = await openQueue(page);

    await pickSparrow(modal);
    await modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' }).click();

    await expect(modal.locator('[data-review-decision]')).toContainText('This capture changed after your decision, so it was not undone.');
    await expect(modal.getByRole('button', { name: 'Undo' })).toHaveCount(0);
    await expect(modal.locator('[data-review-position]')).toHaveText('2 of 2');
});

test('on a phone the line keeps one height from the decision through Undo', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const fixture: Fixture = { undoes: [], undoAnswer: 'restore' };
    await serve(page, [starling, unknown], fixture);
    const modal = await openQueue(page);
    await pickSparrow(modal);
    const line = modal.locator('[data-review-decision]');
    const saved = (await line.boundingBox())?.height;

    await line.getByRole('button', { name: 'Undo' }).click();

    await expect(line).toContainText('Undone.');
    expect((await line.boundingBox())?.height).toBe(saved);
});

test('closing the dialog takes the line away', async ({ page }) => {
    const fixture: Fixture = { undoes: [], undoAnswer: 'restore' };
    await serve(page, [starling, unknown], fixture);
    const modal = await openQueue(page);
    await pickSparrow(modal);
    await expect(modal.locator('[data-review-decision]')).toBeVisible();

    await modal.getByRole('button', { name: 'Close', exact: true }).click();
    await page.locator('[data-dashboard-review-queue]').getByRole('button', { name: 'Work through the queue' }).click();

    await expect(page.locator('[data-review-queue-modal]')).toBeVisible();
    await expect(page.locator('[data-review-decision]')).toHaveCount(0);
});
