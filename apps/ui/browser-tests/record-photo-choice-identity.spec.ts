import { expect, test, type Page } from '@playwright/test';

// An earlier photograph keeps the source of the photo it was, here the camera's own snapshot.
// Using it must mark and protect that earlier photograph, and leave the camera's snapshot
// removable (#1131).
test('using an earlier camera photo marks and protects only that photo', async ({ page }) => {
    const earlier = 'A__retained_snapshot__123456789abc';
    const scene = 'A__full_frame__f150__fixture';
    let saved = scene;
    const status = () => ({
        available: true,
        source: saved === earlier ? 'frigate_snapshot' : 'hq_candidate_full_frame',
        original_frigate_snapshot_available: true
    });
    const image = (color: string) => '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="' + color + '"/></svg>';
    await page.route('https://**/*', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const { pathname } = new URL(route.request().url());
        if (pathname.endsWith('/snapshot/apply')) {
            expect(route.request().postDataJSON().candidate_id).toBe(earlier);
            saved = earlier;
            return route.fulfill({ json: { ...status(), status: 'applied', applied_candidate_id: saved } });
        }
        if (pathname.endsWith('/snapshot/status')) return route.fulfill({ json: status() });
        if (pathname.endsWith('/snapshot/candidates')) return route.fulfill({ json: {
            event_id: 'A',
            current_source: status().source,
            current_candidate_id: saved,
            as_recorded_current: false,
            protected_photo_choice_ids: [saved],
            candidates: [
                { candidate_id: earlier, source_mode: 'retained_photo', clip_variant: 'retained_snapshot',
                    frame_index: 0, ranking_score: 0, selected: saved === earlier, snapshot_source: 'frigate_snapshot', image_url: '/api/earlier.svg' },
                { candidate_id: scene, source_mode: 'full_frame', clip_variant: 'event', frame_index: 150,
                    ranking_score: 1, selected: saved === scene, snapshot_source: 'hq_candidate_full_frame', image_url: '/api/scene.svg' }
            ],
            birds: []
        } });
        if (/\.(jpg|svg)$/.test(pathname)) {
            const red = pathname.endsWith('/earlier.svg') || (pathname.endsWith('/A/snapshot.jpg') && saved === earlier);
            return route.fulfill({ contentType: 'image/svg+xml', body: image(red ? '#ff0000' : '#0000ff') });
        }
        if (pathname.startsWith('/api/audio/context/') || pathname.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: {} });
    });
    await page.goto('/browser-tests/snapshot-candidates-race.html');
    const photos = page.locator('[data-frame-strip] button[aria-pressed]');
    const marked = photos.filter({ has: page.locator('[data-frame-strip-chosen]') });
    const remove = page.locator('[data-frame-strip-panel]').getByRole('button', { name: 'Remove photo choice' });
    const preview = page.locator('img[alt="Capture A"]').first();
    const previewRed = () => preview.evaluate((element: HTMLImageElement) => {
        if (!element.complete || !element.naturalWidth) return -1;
        const context = document.createElement('canvas').getContext('2d');
        context?.drawImage(element, 0, 0);
        return context?.getImageData(0, 0, 1, 1).data[0];
    });
    await expect(photos).toHaveCount(3);
    await expect.poll(previewRed).toBe(0);
    await expect(marked).toHaveCount(1);
    await expect(photos.nth(2)).toHaveAttribute('aria-pressed', 'true');

    await photos.nth(1).click();
    await page.getByRole('button', { name: 'Use this photo' }).click();
    await expect.poll(previewRed).toBe(255);

    await expect(photos.nth(1).locator('[data-frame-strip-chosen]')).toHaveCount(1);
    await expect(marked).toHaveCount(1);
    await expect(photos.nth(1)).toHaveAttribute('aria-pressed', 'true');
    await expect(photos.nth(0)).toHaveAttribute('aria-pressed', 'false');
    await photos.nth(1).click();
    await expect(remove).toBeDisabled();
    await photos.nth(0).click();
    await expect(remove).toBeEnabled();
});

type Listing = {
    current_source: string;
    current_candidate_id: string | null;
    as_recorded_current: boolean;
    protected_photo_choice_ids: string[];
    candidates: Record<string, unknown>[];
};

const swatch = (color: string) => '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="' + color + '"/></svg>';

/** Serves capture A's Record with the given photo listing; a removal answers with `afterRemoval`. */
async function serveRecord(page: Page, listing: Listing, afterRemoval?: Listing): Promise<string[]> {
    const removals: string[] = [];
    let shown = listing;
    await page.route('https://**/*', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const request = route.request();
        const { pathname } = new URL(request.url());
        const candidates = () => ({ event_id: 'A', birds: [], ...shown });
        if (request.method() === 'PATCH' && pathname.includes('/snapshot/candidates/')) {
            const id = decodeURIComponent(pathname.split('/').pop() ?? '');
            removals.push([id, ...(request.postDataJSON().companion_candidate_ids ?? [])].join('+'));
            if (afterRemoval) shown = afterRemoval;
            return route.fulfill({ json: { ...candidates(), changed_dismissals: [{ candidate_id: id, content_identity: id }] } });
        }
        if (pathname.endsWith('/snapshot/status')) {
            return route.fulfill({ json: { available: true, source: shown.current_source, original_frigate_snapshot_available: true } });
        }
        if (pathname.endsWith('/snapshot/candidates')) return route.fulfill({ json: candidates() });
        if (/\.(jpg|svg)$/.test(pathname)) {
            const color = pathname.includes('red') || pathname.includes('tracked') ? '#ff0000' : '#0000ff';
            return route.fulfill({ contentType: 'image/svg+xml', body: swatch(color) });
        }
        if (pathname.startsWith('/api/audio/context/') || pathname.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: {} });
    });
    await page.goto('/browser-tests/snapshot-candidates-race.html');
    return removals;
}

function strip(page: Page) {
    const photos = page.locator('[data-frame-strip] button[aria-pressed]');
    const remove = page.locator('[data-frame-strip-panel]').getByRole('button', { name: 'Remove photo choice' });
    const chooseFirst = page.locator('[data-frame-strip-panel]').getByText('Choose another photograph before removing this one.');
    const originalProtected = page.locator('[data-frame-strip-panel]').getByText('The original frame stays with this capture.');
    const protectedChoice = page.locator('[data-frame-strip-panel]').getByText('Kept because this may still be the saved photograph. Choose a photograph for this capture before removing it.');
    return { photos, remove, chooseFirst, originalProtected, protectedChoice, marks: page.locator('[data-frame-strip] [data-frame-strip-chosen]') };
}

const crop = (id: string, frame: number) => ({ candidate_id: id, source_mode: 'model_crop', clip_variant: 'event', frame_index: frame,
    frame_offset_seconds: frame / 10, ranking_score: 0.5, selected: false, snapshot_source: 'hq_candidate_model_crop',
    image_url: `/api/${id}.svg`, thumbnail_url: `/api/${id}.svg` });

test('photos the server cannot tell apart are unmarked and cannot be removed, while the original can', async ({ page }) => {
    await serveRecord(page, {
        current_source: 'hq_candidate_model_crop', current_candidate_id: null, as_recorded_current: false,
        protected_photo_choice_ids: ['A__crop_a', 'A__crop_b'],
        candidates: [crop('A__crop_a', 20), crop('A__crop_b', 40)]
    });
    const { photos, remove, chooseFirst, protectedChoice, marks } = strip(page);
    await expect(photos).toHaveCount(3);
    await expect(marks).toHaveCount(0);
    for (const index of [1, 2]) {
        await photos.nth(index).click();
        await expect(remove).toBeDisabled();
        await expect(protectedChoice).toBeVisible();
        await expect(chooseFirst).toHaveCount(0);
    }
    await photos.nth(0).click();
    await expect(remove).toBeEnabled();
    await expect(chooseFirst).toHaveCount(0);
    await expect(protectedChoice).toHaveCount(0);
});

test('a camera photo that could be the original or an earlier choice marks neither, and a removal reply updates the mark', async ({ page }) => {
    const earlier = { candidate_id: 'A__retained_snapshot__123456789abc', source_mode: 'retained_photo', clip_variant: 'retained_snapshot',
        frame_index: 0, ranking_score: 0, selected: true, snapshot_source: 'frigate_snapshot', image_url: '/api/red-earlier.svg' };
    const scene = { candidate_id: 'A__full_frame__f150__fixture', source_mode: 'full_frame', clip_variant: 'event', frame_index: 150,
        ranking_score: 1, selected: false, snapshot_source: 'hq_candidate_full_frame', image_url: '/api/scene.svg' };
    const removals = await serveRecord(page, {
        current_source: 'frigate_snapshot', current_candidate_id: null, as_recorded_current: false,
        protected_photo_choice_ids: [earlier.candidate_id, 'as-recorded'], candidates: [earlier, scene]
    }, {
        current_source: 'frigate_snapshot', current_candidate_id: null, as_recorded_current: true,
        protected_photo_choice_ids: ['as-recorded'], candidates: [{ ...earlier, selected: false }, { ...scene, photo_hidden: true }]
    });
    const { photos, remove, chooseFirst, originalProtected, protectedChoice, marks } = strip(page);
    await expect(photos).toHaveCount(3);
    await expect(marks).toHaveCount(0);
    await photos.nth(0).click();
    await expect(remove).toBeDisabled();
    await expect(originalProtected).toBeVisible();
    await expect(chooseFirst).toHaveCount(0);
    await photos.nth(1).click();
    await expect(remove).toBeDisabled();
    await expect(protectedChoice).toBeVisible();
    await expect(chooseFirst).toHaveCount(0);
    await photos.nth(2).click();
    await remove.click();
    expect(removals).toEqual([scene.candidate_id]);
    await expect(photos).toHaveCount(2);
    await expect(photos.nth(0).locator('[data-frame-strip-chosen]')).toHaveCount(1);
    await expect(marks).toHaveCount(1);
});

test('a crop the server names is shown over a whole frame that still carries an old selected flag', async ({ page }) => {
    const scene = { candidate_id: 'A__full_frame__f150__fixture', source_mode: 'full_frame', clip_variant: 'event', frame_index: 150,
        frame_offset_seconds: 15, ranking_score: 1, selected: true, snapshot_source: 'hq_candidate_full_frame',
        image_url: '/api/scene.svg', thumbnail_url: '/api/scene.svg' };
    const tracked = { candidate_id: 'A__frigate_hint_crop__f150__fixture', source_mode: 'frigate_hint_crop', clip_variant: 'event',
        frame_index: 150, frame_offset_seconds: 15, ranking_score: 0.8, selected: false, snapshot_source: 'hq_candidate_frigate_hint_crop',
        image_url: '/api/tracked.svg', thumbnail_url: '/api/tracked-thumb.svg' };
    await serveRecord(page, {
        current_source: 'hq_candidate_frigate_hint_crop', current_candidate_id: tracked.candidate_id, as_recorded_current: false,
        protected_photo_choice_ids: [scene.candidate_id, tracked.candidate_id], candidates: [scene, tracked, crop('A__crop_b', 400)]
    });
    const { photos, remove, marks } = strip(page);
    await expect(photos).toHaveCount(3);
    await expect(photos.nth(1).locator('[data-frame-strip-chosen]')).toHaveCount(1);
    await expect(marks).toHaveCount(1);
    await expect(photos.nth(1).locator('img')).toHaveAttribute('src', /tracked-thumb\.svg/);
    await photos.nth(1).click();
    await expect(page.locator('[data-frame-strip-panel] img').first()).toHaveAttribute('src', /tracked\.svg/);
    await expect(remove).toBeDisabled();
});

const earlierPhoto = (event: string, selected: boolean) => ({ candidate_id: `${event}__retained_snapshot__123456789abc`, source_mode: 'retained_photo',
    clip_variant: 'retained_snapshot', frame_index: 0, ranking_score: 0, selected, snapshot_source: 'frigate_snapshot',
    image_url: `/api/${event}-red-earlier.svg` });

test('switching Records offers no removal until the new Record says which photo is in use', async ({ page }) => {
    let releaseB: () => void = () => undefined;
    const heldB = new Promise<void>((resolve) => { releaseB = resolve; });
    let askedB: () => void = () => undefined;
    const bAsked = new Promise<void>((resolve) => { askedB = resolve; });
    const removals: string[] = [];
    const listings: Record<string, Listing> = {
        A: { current_source: 'frigate_snapshot', current_candidate_id: earlierPhoto('A', true).candidate_id, as_recorded_current: false,
            protected_photo_choice_ids: [earlierPhoto('A', true).candidate_id], candidates: [earlierPhoto('A', true)] },
        B: { current_source: 'frigate_snapshot', current_candidate_id: null, as_recorded_current: true,
            protected_photo_choice_ids: ['as-recorded'], candidates: [earlierPhoto('B', false)] }
    };
    await page.route('https://**/*', route => route.abort());
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const request = route.request();
        const { pathname } = new URL(request.url());
        const event = pathname.match(/\/frigate\/([AB])\//)?.[1] ?? 'A';
        if (request.method() === 'PATCH') {
            removals.push(pathname);
            return route.fulfill({ status: 409, json: { detail: 'Choose another photograph before removing this one' } });
        }
        if (pathname.endsWith('/snapshot/status')) {
            return route.fulfill({ json: { available: true, source: 'frigate_snapshot', original_frigate_snapshot_available: true } });
        }
        if (pathname.endsWith('/snapshot/candidates')) {
            if (event === 'B') { askedB(); await heldB; }
            return route.fulfill({ json: { event_id: event, birds: [], ...listings[event] } });
        }
        if (/\.(jpg|svg)$/.test(pathname)) return route.fulfill({ contentType: 'image/svg+xml', body: swatch('#0000ff') });
        if (pathname.startsWith('/api/audio/context/') || pathname.endsWith('/species')) return route.fulfill({ json: [] });
        return route.fulfill({ json: {} });
    });
    await page.goto('/browser-tests/snapshot-candidates-race.html');
    const { photos, remove, marks } = strip(page);
    await expect(photos).toHaveCount(2);
    await expect(photos.nth(1).locator('[data-frame-strip-chosen]')).toHaveCount(1);

    await page.evaluate(() => window.snapshotRace?.setCapture('B'));
    await bAsked;
    // Nothing of A's list, availability or protection stands in for B's while B's list is out.
    await expect(photos).toHaveCount(0);
    await expect(remove).toHaveCount(0);

    releaseB();
    await expect(photos).toHaveCount(2);
    await expect(photos.nth(0).locator('[data-frame-strip-chosen]')).toHaveCount(1);
    await expect(marks).toHaveCount(1);
    await photos.nth(0).click();
    await expect(remove).toBeDisabled();
    expect(removals).toEqual([]);
});

test('the pop-out Remove action reads at 4.5:1 at rest in light and dark, and says when it is unavailable', async ({ page }) => {
    await serveRecord(page, {
        current_source: 'frigate_snapshot', current_candidate_id: earlierPhoto('A', true).candidate_id, as_recorded_current: false,
        protected_photo_choice_ids: [earlierPhoto('A', true).candidate_id], candidates: [earlierPhoto('A', true)]
    });
    const { photos, remove, chooseFirst } = strip(page);
    await expect(photos).toHaveCount(2);
    for (const dark of [false, true]) {
        await page.evaluate((on) => document.documentElement.classList.toggle('dark', on), dark);
        await page.mouse.move(0, 0);
        await photos.nth(0).click();
        await expect(remove).toBeEnabled();
        await expect(chooseFirst).toHaveCount(0);
        const ratio = await remove.evaluate((button) => {
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 1;
            const context = canvas.getContext('2d', { willReadFrequently: true });
            if (!context) return 0;
            const layers: string[] = [];
            for (let node: Element | null = button; node; node = node.parentElement) layers.unshift(getComputedStyle(node).backgroundColor);
            context.fillStyle = '#ffffff';
            context.fillRect(0, 0, 1, 1);
            for (const layer of layers) { context.fillStyle = layer; context.fillRect(0, 0, 1, 1); }
            const [br, bg, bb] = context.getImageData(0, 0, 1, 1).data;
            context.fillStyle = getComputedStyle(button).color;
            context.fillRect(0, 0, 1, 1);
            const [fr, fg, fb] = context.getImageData(0, 0, 1, 1).data;
            const luminance = (r: number, g: number, b: number) => [r, g, b]
                .map((value) => value / 255)
                .map((value) => (value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4))
                .reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
            const [light, darker] = [luminance(fr, fg, fb), luminance(br, bg, bb)].sort((a, b) => b - a);
            return (light + 0.05) / (darker + 0.05);
        });
        expect(ratio, dark ? 'dark' : 'light').toBeGreaterThanOrEqual(4.5);
        await photos.nth(1).click();
        await expect(remove).toBeDisabled();
        await expect(chooseFirst).toBeVisible();
        await page.keyboard.press('Escape');
    }
});
