import { expect, test, type Locator, type Page, type Route } from '@playwright/test';

/**
 * Skip for now sends a capture to the back of Needs your call (#1183). In the walkthrough it comes
 * round once more at the end; a second skip leaves it for next time. The server remembers the skip,
 * so the next reading, on any device, lists it after the captures nobody has looked at.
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
    /** Every Skip the server was told about, in order. */
    deferred: string[];
    /** What a skip answers: saved, or the connection failing. */
    deferAnswer: 'saved' | 'unavailable';
    undoes: string[];
}

async function serve(page: Page, queue: Array<ReturnType<typeof capture>>, server: Server): Promise<void> {
    const decided = new Set<string>();
    await page.route(url => url.pathname.startsWith('/api/'), (route: Route) => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        const id = path.split('/')[3] ?? '';
        const original = queue.find(item => item.frigate_event === id);
        if (path.endsWith('/defer-review') && original) {
            if (server.deferAnswer === 'unavailable') return route.fulfill({ status: 503, json: { detail: 'Service unavailable' } });
            server.deferred.push(id);
            return route.fulfill({ json: { event_id: id, deferred: true } });
        }
        if (request.method() === 'PATCH' && original) {
            decided.add(id);
            return route.fulfill({ json: {
                status: 'updated', event_id: id, new_species: 'Eurasian Tree Sparrow', category_name: 'Passer montanus',
                scientific_name: 'Passer montanus', common_name: 'Eurasian Tree Sparrow', manual_tagged: true, undo_token: `token-${id}`
            } });
        }
        if (path.endsWith('/undo-decision') && original) {
            decided.delete(id);
            server.undoes.push(id);
            return route.fulfill({ json: original });
        }
        if (path === '/api/events') return route.fulfill({ json: queue });
        if (path === '/api/events/review-queue') {
            // As the server orders them: nobody's skips first, then the skipped ones in the order they were skipped.
            const waiting = queue.filter(item => !decided.has(item.frigate_event));
            const lastSkip = (item: ReturnType<typeof capture>): number => server.deferred.lastIndexOf(item.frigate_event);
            const ordered = [
                ...waiting.filter(item => lastSkip(item) === -1),
                ...waiting.filter(item => lastSkip(item) !== -1).sort((a, b) => lastSkip(a) - lastSkip(b))
            ];
            return route.fulfill({ json: {
                items: ordered.map(event => ({ event, reason: 'unknown_species' })), total: ordered.length,
                unresolved_count: ordered.length, additional_new_species_count: 0, window_start: start, window_end: new Date().toISOString()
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

test('a skipped capture comes round once more at the end, and a second skip leaves it for next time', async ({ page }) => {
    const server: Server = { deferred: [], deferAnswer: 'saved', undoes: [] };
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20)], server);
    const modal = await openQueue(page);
    await expect(position(modal)).toHaveText('1 of 2');
    await showing(modal, 'cap-alpha');

    await skip(modal);

    await expect(position(modal)).toHaveText('2 of 3');
    await showing(modal, 'cap-bravo');
    await expect.poll(() => server.deferred).toEqual(['cap-alpha']);
    await pickSparrow(modal);
    // Back to the skipped capture, after the one nobody had looked at.
    await expect(position(modal)).toHaveText('3 of 3');
    await showing(modal, 'cap-alpha');

    await skip(modal);

    await expect(position(modal)).toHaveText('1 decided, 1 skipped');
    await expect(modal).toContainText('1 left for later. It stays in the queue and comes after the others next time.');
    await expect.poll(() => server.deferred).toEqual(['cap-alpha', 'cap-alpha']);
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

    await expect(position(modal)).toHaveText('2 of 3');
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
    await expect(position(modal)).toHaveText('3 of 4');
    await expect(modal.locator('[data-review-decision]')).toContainText('Saved as Eurasian Tree Sparrow.');

    await modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' }).click();

    await expect.poll(() => server.undoes).toEqual(['cap-alpha']);
    await expect(position(modal)).toHaveText('1 of 3');
    await showing(modal, 'cap-alpha');
    await skip(modal);
    await skip(modal);
    await skip(modal);
    // Each capture comes round once more, then the walkthrough ends.
    await expect(position(modal)).toHaveText('4 of 6');
});
