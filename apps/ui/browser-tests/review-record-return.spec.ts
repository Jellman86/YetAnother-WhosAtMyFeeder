import { expect, test, type Locator, type Page, type Route } from '@playwright/test';

/**
 * Watching a capture's video from the walkthrough must not lose the person's place (#1241): closing
 * the video returns to the record it was played from, and closing that record returns to the
 * walkthrough at the same capture, with the same position.
 */

const at = (minutes: number): string => new Date(Date.now() - minutes * 60000).toISOString();
const start = new Date(Date.now() - 86400000).toISOString();
const noSpeciesChecks = { span: 'day', window_start: start, window_end: new Date().toISOString(), nearby_check: 'checked', species: [] };

const capture = (id: string, minutes: number) => ({
    frigate_event: id, display_name: 'Unknown Bird', common_name: null, category_name: 'Unknown Bird',
    scientific_name: null, taxa_id: null, camera_name: 'birdcam', detection_time: at(minutes), score: 0.31, manual_tagged: false,
    has_clip: true, classification_input: { source: 'recording_frame', is_cropped: false }
});

async function serve(page: Page, queue: Array<ReturnType<typeof capture>>): Promise<void> {
    await page.route(url => url.pathname.startsWith('/api/'), async (route: Route) => {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;
        if (path === '/api/events') {
            const eventId = url.searchParams.get('event_id');
            return route.fulfill({ json: eventId ? queue.filter(item => item.frigate_event === eventId) : queue });
        }
        if (path === '/api/events/review-queue') {
            const limit = Number(url.searchParams.get('limit'));
            return route.fulfill({ json: {
                items: queue.slice(0, limit).map(event => ({ event, reason: 'unknown_species' })), total: queue.length,
                unresolved_count: queue.length, additional_new_species_count: 0, window_start: start, window_end: new Date().toISOString()
            } });
        }
        if (path === '/api/settings') return route.fulfill({ json: { classification_threshold: 0.6, birdnet_enabled: false } });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (/\/(?:snapshot|thumbnail)(?:\.jpg)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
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

const position = (modal: Locator) => modal.locator('[data-review-position]');

test('closing a video played from the walkthrough returns to the record, then to the same capture (#1241)', async ({ page }) => {
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20), capture('cap-charlie', 10)]);
    const modal = await openQueue(page);
    await modal.getByRole('button', { name: 'Skip for now' }).click();
    await expect(position(modal)).toHaveText('2 of 3');
    await expect(modal.locator('img[src*="cap-bravo"]').first()).toBeVisible();

    await modal.getByRole('button', { name: 'Open full record' }).click();
    const record = page.locator('[data-detection-detail-modal]');
    await expect(record).toBeVisible();
    await expect(modal).toBeHidden();

    await record.getByRole('button', { name: /^Play video of / }).click();
    const player = page.getByRole('dialog').filter({ has: page.getByRole('button', { name: 'Close video' }) });
    await expect(player).toBeVisible();
    await player.getByRole('button', { name: 'Close video' }).click();

    await expect(player).toBeHidden();
    await expect(record).toBeVisible();
    await expect(record.locator('img[src*="cap-bravo"]').first()).toBeVisible();

    await record.locator('[data-detection-modal-close]').click();

    await expect(record).toBeHidden();
    await expect(modal).toBeVisible();
    await expect(position(modal)).toHaveText('2 of 3');
    await expect(modal.locator('img[src*="cap-bravo"]').first()).toBeVisible();
    await expect(modal.getByRole('button', { name: 'Open full record' })).toBeFocused();
});

test('closing the walkthrough from a record it opened does not bring it back', async ({ page }) => {
    await serve(page, [capture('cap-alpha', 30), capture('cap-bravo', 20)]);
    const modal = await openQueue(page);
    await modal.getByRole('button', { name: 'Open full record' }).click();
    const record = page.locator('[data-detection-detail-modal]');
    await expect(record).toBeVisible();
    await record.locator('[data-detection-modal-close]').click();
    await expect(record).toBeHidden();
    await expect(modal).toBeVisible();

    await modal.getByRole('button', { name: 'Close', exact: true }).click();
    await expect(modal).toBeHidden();
    await expect(page.locator('[data-detection-detail-modal]')).toHaveCount(0);
});

test('a species blocked in the record opened from the walkthrough is blocked there too, with its Undo (#1309)', async ({ page }) => {
    const starling = {
        ...capture('cap-alpha', 60 * 30), display_name: "Tristram's Starling", common_name: "Tristram's Starling",
        category_name: 'Onychognathus tristramii', scientific_name: 'Onychognathus tristramii'
    };
    const rejected = { ...capture('cap-alpha', 60 * 30), score: 0, classification_input: { source: 'owner_species_rejection' } };
    const waiting = capture('cap-bravo', 20);
    let blocked = false;
    await page.route(url => url.pathname.startsWith('/api/'), (route: Route) => {
        const path = new URL(route.request().url()).pathname;
        if (path === '/api/events/cap-alpha/block-species') {
            blocked = true;
            return route.fulfill({ json: { ...rejected, undo_token: 'token-alpha' } });
        }
        if (path === '/api/events/cap-alpha/undo-decision') {
            expect(route.request().postDataJSON()).toEqual({ undo_token: 'token-alpha' });
            blocked = false;
            return route.fulfill({ json: starling });
        }
        if (path === '/api/events') {
            const eventId = new URL(route.request().url()).searchParams.get('event_id');
            return route.fulfill({ json: [blocked ? rejected : starling, waiting].filter(item => !eventId || item.frigate_event === eventId) });
        }
        if (path === '/api/events/review-queue') {
            // Older than the window, so once it is unnamed the queue no longer lists it.
            const items = [...(blocked ? [] : [{ event: starling, reason: 'new_species' }]), { event: waiting, reason: 'unknown_species' }];
            return route.fulfill({ json: {
                items, total: items.length, unresolved_count: 1, additional_new_species_count: blocked ? 0 : 1, window_start: start, window_end: new Date().toISOString()
            } });
        }
        if (path === '/api/settings') return route.fulfill({ json: { classification_threshold: 0.6, birdnet_enabled: false } });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (/\/(?:snapshot|thumbnail)(?:\.jpg)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
        if (path === '/api/leaderboard/species') return route.fulfill({ json: noSpeciesChecks });
        return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
    });
    const modal = await openQueue(page);
    const record = page.locator('[data-detection-detail-modal]');
    const openRecord = async (): Promise<void> => {
        await modal.getByRole('button', { name: 'Open full record' }).click();
        await expect(record).toBeVisible();
    };
    await openRecord();
    await record.locator('[data-detection-more-actions]').click();
    const reread = page.waitForResponse(response => new URL(response.url()).pathname === '/api/events/review-queue' && new URL(response.url()).searchParams.get('limit') === '500');
    await record.getByRole('button', { name: 'Block this species' }).click();
    await expect(record.locator('[data-detection-block-decision]')).toContainText("Blocked Tristram's Starling.");
    await reread;
    await record.locator('[data-detection-modal-close]').click();

    await expect(modal).toBeVisible();
    await expect(position(modal)).toHaveText('1 of 2');
    await expect(modal.locator('[data-review-reason]')).toContainText('Species blocked. This capture is now an Unknown bird.');
    await expect(modal.getByRole('button', { name: "Confirm Tristram's Starling", exact: true })).toHaveCount(0);
    await modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' }).click();
    await expect(modal.getByRole('button', { name: "Confirm Tristram's Starling", exact: true })).toBeVisible();

    // Undone in the record, it is undone in the walkthrough as well.
    await openRecord();
    await record.locator('[data-detection-more-actions]').click();
    await record.getByRole('button', { name: 'Block this species' }).click();
    await record.locator('[data-detection-block-decision]').getByRole('button', { name: 'Undo' }).click();
    await expect(record.locator('#detection-modal-title')).toHaveText("Tristram's Starling");
    await record.locator('[data-detection-modal-close]').click();
    await expect(modal.getByRole('button', { name: "Confirm Tristram's Starling", exact: true })).toBeVisible();
    await expect(modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' })).toHaveCount(0);
});

test('an Undo the record is still waiting for cannot be sent again from the walkthrough', async ({ page }) => {
    const sparrow = { ...capture('cap-alpha', 30), display_name: 'House Sparrow', common_name: 'House Sparrow', category_name: 'Passer domesticus', scientific_name: 'Passer domesticus' };
    const waiting = capture('cap-bravo', 20);
    const unnamed = { ...capture('cap-alpha', 30), score: 0, classification_input: { source: 'owner_species_rejection' } };
    let reads: Record<string, unknown> = sparrow;
    let blocks = 0;
    let undoes = 0;
    let answerBlock = (): void => {};
    let answerUndo = (): void => {};
    const blockHeld = new Promise<void>((resolve) => { answerBlock = resolve; });
    const undoHeld = new Promise<void>((resolve) => { answerUndo = resolve; });
    await page.route(url => url.pathname.startsWith('/api/'), async (route: Route) => {
        const url = new URL(route.request().url());
        const path = url.pathname;
        if (path === '/api/events/cap-alpha/block-species') {
            blocks += 1;
            await blockHeld;
            reads = unnamed;
            return route.fulfill({ json: { ...reads, undo_token: 'token-alpha' } });
        }
        if (path === '/api/events/cap-alpha/undo-decision') {
            undoes += 1;
            await undoHeld;
            reads = sparrow;
            return route.fulfill({ json: reads });
        }
        if (path === '/api/events') {
            const eventId = url.searchParams.get('event_id');
            return route.fulfill({ json: [reads, waiting].filter(item => !eventId || item.frigate_event === eventId) });
        }
        if (path === '/api/events/review-queue') {
            const items = [{ event: reads, reason: 'new_species' }, { event: waiting, reason: 'unknown_species' }];
            return route.fulfill({ json: { items, total: 2, unresolved_count: 2, additional_new_species_count: 0, window_start: start, window_end: new Date().toISOString() } });
        }
        if (path === '/api/settings') return route.fulfill({ json: { classification_threshold: 0.6, birdnet_enabled: false } });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (/\/(?:snapshot|thumbnail)(?:\.jpg)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
        if (path === '/api/leaderboard/species') return route.fulfill({ json: noSpeciesChecks });
        return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
    });
    const modal = await openQueue(page);
    const record = page.locator('[data-detection-detail-modal]');
    const undo = modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' });
    const confirm = modal.getByRole('button', { name: 'Confirm House Sparrow', exact: true });
    await modal.getByRole('button', { name: 'Open full record' }).click();
    await record.locator('[data-detection-more-actions]').click();
    await record.getByRole('button', { name: 'Block this species' }).click();
    await record.locator('[data-detection-modal-close]').click();
    // The block is not answered yet, so nothing else may be decided about the capture.
    await expect(confirm).toBeDisabled();
    answerBlock();
    await expect(undo).toBeEnabled();

    await undo.click();
    await expect(undo).toBeDisabled();
    answerUndo();
    await expect(confirm).toBeEnabled();
    expect([blocks, undoes]).toEqual([1, 1]);
});

test('an Undo pressed in the record is not offered again by the walkthrough while it is unanswered', async ({ page }) => {
    const sparrow = { ...capture('cap-alpha', 30), display_name: 'House Sparrow', common_name: 'House Sparrow', category_name: 'Passer domesticus', scientific_name: 'Passer domesticus' };
    const waiting = capture('cap-bravo', 20);
    let reads: Record<string, unknown> = sparrow;
    let answer = (): void => {};
    const held = new Promise<void>((resolve) => { answer = resolve; });
    await page.route(url => url.pathname.startsWith('/api/'), async (route: Route) => {
        const url = new URL(route.request().url());
        const path = url.pathname;
        if (path === '/api/events/cap-alpha/block-species') {
            reads = { ...capture('cap-alpha', 30), score: 0, classification_input: { source: 'owner_species_rejection' } };
            return route.fulfill({ json: { ...reads, undo_token: 'token-alpha' } });
        }
        if (path === '/api/events/cap-alpha/undo-decision') {
            await held;
            reads = sparrow;
            return route.fulfill({ json: reads });
        }
        if (path === '/api/events') {
            const eventId = url.searchParams.get('event_id');
            return route.fulfill({ json: [reads, waiting].filter(item => !eventId || item.frigate_event === eventId) });
        }
        if (path === '/api/events/review-queue') {
            const items = [{ event: reads, reason: 'new_species' }, { event: waiting, reason: 'unknown_species' }];
            return route.fulfill({ json: { items, total: 2, unresolved_count: 2, additional_new_species_count: 0, window_start: start, window_end: new Date().toISOString() } });
        }
        if (path === '/api/settings') return route.fulfill({ json: { classification_threshold: 0.6, birdnet_enabled: false } });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (/\/(?:snapshot|thumbnail)(?:\.jpg)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
        if (path === '/api/leaderboard/species') return route.fulfill({ json: noSpeciesChecks });
        return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
    });
    const modal = await openQueue(page);
    const record = page.locator('[data-detection-detail-modal]');
    await modal.getByRole('button', { name: 'Open full record' }).click();
    await record.locator('[data-detection-more-actions]').click();
    await record.getByRole('button', { name: 'Block this species' }).click();
    await record.locator('[data-detection-block-decision]').getByRole('button', { name: 'Undo' }).click();
    await record.locator('[data-detection-modal-close]').click();

    const undo = modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' });
    await expect(undo).toBeDisabled();
    answer();
    await expect(undo).toHaveCount(0);
    await expect(modal.getByRole('button', { name: 'Confirm House Sparrow', exact: true })).toBeEnabled();
});

for (const settled of ['undo refused', 'undo already done', 'another name saved'] as const) {
    test(`a block made in the record and settled there (${settled}) leaves no Undo behind in the walkthrough`, async ({ page }) => {
        const sparrow = { ...capture('cap-alpha', 30), display_name: 'House Sparrow', common_name: 'House Sparrow', category_name: 'Passer domesticus', scientific_name: 'Passer domesticus' };
        const dunnock = { ...sparrow, display_name: 'Dunnock', common_name: 'Dunnock', category_name: 'Prunella modularis', scientific_name: 'Prunella modularis', manual_tagged: true };
        const waiting = capture('cap-bravo', 20);
        let reads: Record<string, unknown> = sparrow;
        // Set while a test holds back what a record reads again after its Undo was refused.
        let rereadHeld: Promise<void> | undefined;
        let releaseReread = (): void => {};
        await page.route(url => url.pathname.startsWith('/api/'), async (route: Route) => {
            const url = new URL(route.request().url());
            const path = url.pathname;
            if (path === '/api/events/cap-alpha/block-species') {
                reads = { ...capture('cap-alpha', 30), score: 0, classification_input: { source: 'owner_species_rejection' } };
                return route.fulfill({ json: { ...reads, undo_token: 'token-alpha' } });
            }
            if (path === '/api/events/cap-alpha/undo-decision') {
                if (settled === 'undo already done') {
                    // The first answer was lost: the token is spent, and the species is back and still waits.
                    reads = sparrow;
                    return route.fulfill({ status: 410, json: { detail: { code: 'undo_unavailable', message: 'This decision can no longer be undone.' } } });
                }
                reads = dunnock;
                return route.fulfill({ status: 409, json: { detail: { code: 'decision_changed', message: 'This capture changed after your decision, so it was not undone.' } } });
            }
            if (path === '/api/events/cap-alpha' && route.request().method() === 'PATCH') {
                reads = dunnock;
                return route.fulfill({ json: { status: 'updated', event_id: 'cap-alpha', new_species: 'Dunnock', ...dunnock } });
            }
            if (path === '/api/species/search') return route.fulfill({ json: [{ id: 'Prunella modularis', display_name: 'Dunnock', common_name: 'Dunnock', scientific_name: 'Prunella modularis' }] });
            if (path === '/api/events') {
                const eventId = url.searchParams.get('event_id');
                if (eventId) await rereadHeld;
                return route.fulfill({ json: [reads, waiting].filter(item => !eventId || item.frigate_event === eventId) });
            }
            if (path === '/api/events/review-queue') {
                const items = [...(reads === dunnock ? [] : [{ event: reads, reason: 'new_species' }]), { event: waiting, reason: 'unknown_species' }];
                return route.fulfill({ json: { items, total: items.length, unresolved_count: items.length, additional_new_species_count: 0, window_start: start, window_end: new Date().toISOString() } });
            }
            if (path === '/api/settings') return route.fulfill({ json: { classification_threshold: 0.6, birdnet_enabled: false } });
            if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
            if (/\/(?:snapshot|thumbnail)(?:\.jpg)?$/.test(path)) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>' });
            if (path === '/api/leaderboard/species') return route.fulfill({ json: noSpeciesChecks });
            return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
        });
        const modal = await openQueue(page);
        const record = page.locator('[data-detection-detail-modal]');
        await modal.getByRole('button', { name: 'Open full record' }).click();
        await record.locator('[data-detection-more-actions]').click();
        await record.getByRole('button', { name: 'Block this species' }).click();
        const line = record.locator('[data-detection-block-decision]');
        await expect(line).toContainText('Blocked House Sparrow.');
        if (settled !== 'another name saved') {
            rereadHeld = new Promise((resolve) => { releaseReread = resolve; });
            await line.getByRole('button', { name: 'Undo' }).click();
            await expect(line).toContainText(settled === 'undo refused'
                ? 'This capture changed after your decision, so it was not undone.' : 'This decision can no longer be undone.');
            // The Undo is spent from the refusal on, before the capture has been read again.
            await expect(modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo', includeHidden: true })).toHaveCount(0);
            releaseReread();
            await expect(record.locator('#detection-modal-title')).toHaveText(settled === 'undo refused' ? 'Dunnock' : 'House Sparrow');
        } else {
            await record.locator('[data-detection-pick]').click();
            await page.getByRole('dialog', { name: 'Pick a different species' }).getByRole('button', { name: /^Dunnock/ }).click();
            await expect(record.locator('#detection-modal-title')).toHaveText('Dunnock');
        }
        await record.locator('[data-detection-modal-close]').click();

        await expect(modal).toBeVisible();
        await expect(modal.locator('[data-review-decision]').getByRole('button', { name: 'Undo' })).toHaveCount(0);
        await expect(modal.locator('[data-review-reason]')).not.toContainText('Species blocked.');
        if (settled === 'undo already done') {
            await expect(modal.getByRole('button', { name: 'Confirm House Sparrow', exact: true })).toBeVisible();
        } else {
            // Named by someone, it no longer waits: the walkthrough is on the capture that does.
            await expect(position(modal)).toHaveText(/^(?:1 of 1|2 of 2)$/);
        }
    });
}
