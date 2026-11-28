import { expect, test } from '@playwright/test';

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
