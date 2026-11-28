import { expect, test, type Page } from '@playwright/test';

/**
 * Explorer's list leaves out a record's readings (#804), so an owner who opens an older visit whose
 * snapshot and video named different birds gets them from the record's own detail read, and the
 * comparison follows a video run that settles while the record is open.
 */
const at = new Date(Date.now() - 3 * 24 * 60 * 60 * 1000).toISOString();
const listRow = {
    frigate_event: 'pigeon', display_name: 'Common Wood-Pigeon', scientific_name: 'Columba palumbus', common_name: 'Common Wood-Pigeon',
    category_name: 'Columba palumbus', camera_name: 'birdcam', detection_time: at, score: 0.99, has_clip: true,
    video_classification_status: 'completed', video_classification_label: 'Pica pica', video_classification_score: 0.67,
    video_classification_timestamp: at
};
const disagreeing = {
    ...listRow,
    reading_agreement: 'disagree',
    snapshot_reading: { label: 'Columba palumbus', scientific_name: 'Columba palumbus', common_name: 'Common Wood-Pigeon', score: 0.99 },
    video_reading: { label: 'Pica pica', scientific_name: 'Pica pica', common_name: 'Eurasian Magpie', score: 0.67 }
};

interface Opening { row?: Record<string, unknown>; hidden?: boolean }

async function openExplorer(page: Page, detail: () => Record<string, unknown>, opening: Opening = {}): Promise<string[]> {
    const row = { ...listRow, ...opening.row };
    const detailReads: string[] = [];
    await page.route('https://fonts.googleapis.com/**', (route) => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', (route) => route.abort());
    await page.route((url) => url.pathname.startsWith('/api/'), (route) => {
        const url = new URL(route.request().url());
        const path = url.pathname;
        if (path === '/api/events' && url.searchParams.get('event_id') === 'pigeon') {
            detailReads.push(`${url.searchParams.get('fields') ?? ''}${url.searchParams.has('include_hidden') ? '+hidden' : ''}`);
            const answer = detail();
            // As the server does, a hidden capture is left out unless the read asks for hidden ones.
            if (answer.is_hidden && url.searchParams.get('include_hidden') !== 'true') return route.fulfill({ json: [] });
            return route.fulfill({ json: [answer] });
        }
        if (path === '/api/events') return route.fulfill({ json: [] });
        if (path === '/api/visits') {
            return route.fulfill({ json: { total: 1, gap_seconds: 60, visits: [{
                visit_id: 'pigeon', start_time: at, end_time: at, capture_count: 1, best_score: 0.99, needs_review: false,
                owner_confirmed: false, audio_confirmed: false, representative: row, latest: row, peak_capture: null
            }] } });
        }
        if (path.startsWith('/api/audio/context/')) return route.fulfill({ json: [] });
        if (path.endsWith('/snapshot/candidates')) return route.fulfill({ json: { candidates: [], birds: [] } });
        if (path.endsWith('/filters')) return route.fulfill({ json: { species: [], cameras: [], camera_counts: {}, totals: { total: 1, favorites: 0, audio_matched: 0 } } });
        if (path.endsWith('.jpg')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="120"><rect width="160" height="120" fill="#4d7c0f"/></svg>' });
        if (path.endsWith('/labels') || path.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: { count: 0 } });
    });
    await page.goto(`/browser-tests/owner-history.html?surface=explorer${opening.hidden ? '&hidden=1' : ''}`);
    await page.locator('[data-explorer-visit="pigeon"] [data-detection-card]').click();
    await expect(page.locator('[data-detection-detail-modal] [data-detection-modal-close]')).toBeVisible({ timeout: 30_000 });
    return detailReads;
}

test('an older disagreement opened from the Explorer list shows both readings', async ({ page }) => {
    const reads = await openExplorer(page, () => disagreeing);
    const panel = page.locator('[data-record-readings]');
    await expect(panel).toHaveAttribute('data-record-readings', 'needs-person');
    await expect(panel.locator('[data-record-reading="video"]')).toContainText('Eurasian Magpie');
    // A visible record never asks for hidden captures.
    expect(reads).toEqual(['detail']);
});

test('a video run that settles while the record is open updates the comparison', async ({ page }) => {
    let answer: Record<string, unknown> = disagreeing;
    const reads = await openExplorer(page, () => answer);
    const panel = page.locator('[data-record-readings]');
    await expect(panel).toBeVisible();

    answer = { ...listRow, video_classification_label: 'Columba palumbus', video_classification_score: 0.95, reading_agreement: 'agree' };
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('fixture-run-settled', { detail: 'pigeon' })));
    await expect(panel).toHaveCount(0);
    // One read for the open and one for the run; taking the new reading may confirm it once more.
    expect(reads.length).toBeGreaterThanOrEqual(2);
    expect(reads.length).toBeLessThanOrEqual(3);
    expect(reads.every((fields) => fields === 'detail')).toBe(true);
});

test('a run that finishes while the record is open shows the comparison and clears the waiting state', async ({ page }) => {
    const running = { ...listRow, video_classification_status: 'processing', video_classification_label: undefined, video_classification_score: undefined };
    let answer: Record<string, unknown> = running;
    await openExplorer(page, () => answer, { row: running });
    const record = page.locator('[data-detection-detail-modal]');
    await expect(record.getByText('Preparing video analysis')).toBeVisible();

    answer = { ...disagreeing, video_classification_timestamp: new Date().toISOString() };
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('fixture-run-settled', { detail: 'pigeon' })));
    await expect(record.locator('[data-record-readings]')).toHaveAttribute('data-record-readings', 'needs-person');
    await expect(record.getByText('Preparing video analysis')).toHaveCount(0);
});

test('a hidden capture opened from the Hidden list shows both readings', async ({ page }) => {
    const hidden = { ...disagreeing, is_hidden: true };
    const reads = await openExplorer(page, () => hidden, { row: { is_hidden: true }, hidden: true });
    await expect(page.locator('[data-record-readings]')).toHaveAttribute('data-record-readings', 'needs-person');
    expect(reads).toEqual(['detail+hidden']);
});
