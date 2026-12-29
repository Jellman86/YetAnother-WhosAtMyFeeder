import { expect, test, type Page } from '@playwright/test';

/**
 * What the analysis overlays say while a clip is read and once it is finished: the sampled-frame
 * count (#1319) and the bird in the reader's language (#1321). Messages are the stream's own shape.
 */
const EVENT = 'evt-1';
const GREAT_TIT = {
    label: 'Great tit',
    scientific_name: 'Parus major',
    common_names: { en: 'Great Tit', ru: 'Большая синица' }
};
const UNKNOWN = { label: 'Unknown Bird', scientific_name: null, common_names: {} };
// The reporter's run: 5 frames sampled from a 202-frame clip.
const FRAMES = [
    { score: 0.61, label: 'Unknown', names: UNKNOWN, at: 19 },
    { score: 0.93, label: 'Unknown', names: UNKNOWN, at: 59 },
    { score: 0.91, label: 'Great tit', names: GREAT_TIT, at: 99 },
    { score: 0.92, label: 'Great tit', names: GREAT_TIT, at: 139 },
    { score: 0.27, label: 'Unknown', names: UNKNOWN, at: 179 }
];

async function open(page: Page, language = 'en'): Promise<void> {
    await page.route('https://fonts.googleapis.com/**', (route) => route.fulfill({ body: '' }));
    await page.route('https://fonts.gstatic.com/**', (route) => route.abort());
    await page.route((url) => url.pathname.startsWith('/api/'), (route) => route.fulfill({ json: {} }));
    await page.goto('/browser-tests/analysis-overlay.html');
    await expect(page.locator('[data-fixture="card"]')).toContainText('Great Tit');
    await speak(page, language);
}

async function speak(page: Page, language: string): Promise<void> {
    await page.evaluate((code) => (window as unknown as { speak(code: string): Promise<void> }).speak(code), language);
}

async function stream(page: Page, type: string, data: Record<string, unknown>): Promise<void> {
    await page.evaluate((message) => (window as unknown as { stream(message: unknown): void }).stream(message), {
        type,
        data: { event_id: EVENT, ...data }
    });
}

async function read(page: Page, frames: number, { named = true } = {}): Promise<void> {
    await stream(page, 'reclassification_started', { strategy: 'auto_video', total_frames: FRAMES.length });
    for (const [index, frame] of FRAMES.slice(0, frames).entries()) {
        await stream(page, 'reclassification_progress', {
            current_frame: index + 1,
            total_frames: FRAMES.length,
            frame_score: frame.score,
            top_label: frame.label,
            frame_index: frame.at,
            clip_total: 202,
            ...(named ? { top_label_names: frame.names } : {})
        });
    }
}

const card = (page: Page) => page.locator('[data-fixture="card"] .detection-card-analysis-overlay');
const record = (page: Page) => page.locator('[data-fixture="record"]');

test('the frame chip counts sampled frames, as the percentage and the ribbon do', async ({ page }) => {
    await open(page);
    await read(page, 2);
    for (const surface of [card(page), record(page)]) {
        await expect(surface.getByRole('progressbar', { name: 'Video frames read' })).toHaveAttribute('aria-valuetext', '2 of 5 frames read');
        await expect(surface).not.toContainText('59');
        await expect(surface).not.toContainText('202');
    }
    await expect(card(page).getByText('Frame 2/5', { exact: true })).toBeVisible();
    await expect(card(page).getByText('40%', { exact: true })).toBeVisible();
    await expect(record(page).getByText('2 of 5 frames read', { exact: true })).toBeVisible();
});

test('a Russian run names its birds in Russian, in the frame, the ribbon and the final result', async ({ page }) => {
    await open(page, 'ru');
    await read(page, 2);
    for (const surface of [card(page), record(page)]) {
        await expect(surface.getByText('Неизвестная птица', { exact: true }).first()).toBeVisible();
        await expect(surface).not.toContainText('Unknown');
    }
    await read(page, 5);
    const ribbon = record(page).locator('[data-frame-scan-variant="overlay"]');
    await expect(ribbon).toContainText('Неизвестная птица 93%');
    const bars = ribbon.locator('[title]');
    expect(await bars.evaluateAll((nodes) => nodes.map((node) => node.getAttribute('title')))).toEqual([
        expect.stringContaining('Неизвестная птица 61%'),
        expect.stringContaining('Неизвестная птица 93%'),
        expect.stringContaining('Большая синица 91%'),
        expect.stringContaining('Большая синица 92%'),
        expect.stringContaining('Неизвестная птица 27%')
    ]);

    await stream(page, 'reclassification_completed', {
        outcome: 'success',
        results: [{ label: 'Great tit', score: 0.91, label_names: GREAT_TIT }]
    });
    await expect(record(page).getByText('Итоговый результат', { exact: true }).first()).toBeVisible();
    for (const surface of [card(page), record(page)]) {
        await expect(surface.getByText('Большая синица', { exact: true }).first()).toBeVisible();
        await expect(surface).not.toContainText('Great tit');
        await expect(surface).not.toContainText('Unknown');
    }
    // The browser notification falls back to the same name when the server sent none.
    await expect(page.locator('[data-fixture-notified]')).toContainText('Большая синица');
});

test('the names change with the language in the middle of a run', async ({ page }) => {
    await open(page);
    await read(page, 3);
    await expect(card(page).getByText('Great Tit', { exact: true })).toBeVisible();
    await speak(page, 'ru');
    await expect(card(page).getByText('Большая синица', { exact: true })).toBeVisible();
    await expect(card(page)).not.toContainText('Great Tit');
});

for (const { outcome, words } of [
    { outcome: 'no_result', words: 'Определение не изменилось' },
    { outcome: 'failed', words: 'Не удалось завершить повторное определение' }
]) {
    test(`a run ending ${outcome} says so and drops the last frame's bird`, async ({ page }) => {
        await open(page, 'ru');
        await read(page, 4);
        await expect(card(page).getByText('Большая синица', { exact: true })).toBeVisible();
        await stream(page, 'reclassification_completed', { outcome, results: [], reason: 'video_no_results' });
        await expect(card(page).getByText(words, { exact: true })).toBeVisible();
        await expect(card(page)).not.toContainText('Большая синица');
        await expect(card(page)).not.toContainText('92%');
        await expect(record(page).getByText(words, { exact: true }).first()).toBeVisible();
    });
}

test('a snapshot fallback drops the video\'s bird and bars, which the snapshot has not confirmed', async ({ page }) => {
    await open(page, 'ru');
    await read(page, 4);
    await expect(record(page)).toContainText('Большая синица');
    await stream(page, 'reclassification_strategy_changed', { from: 'video', to: 'snapshot', reason: 'video_no_results' });
    await expect(record(page).getByText('Классификация по снимку', { exact: true })).toBeVisible();
    await expect(record(page)).not.toContainText('Большая синица');
    await expect(record(page).locator('[data-frame-scan-variant]')).toHaveCount(0);
    await stream(page, 'reclassification_completed', { outcome: 'no_result', results: [] });
    await expect(record(page)).not.toContainText('Большая синица');
});

test('a snapshot fallback after all frames are read stays in snapshot mode until completion', async ({ page }) => {
    await open(page, 'ru');
    await read(page, 5);
    await stream(page, 'reclassification_strategy_changed', { from: 'video', to: 'snapshot', reason: 'video_no_results' });
    const scanner = record(page).locator('.snapshot-analysis-scanner');
    await expect(card(page).getByText('Классификация по снимку', { exact: true })).toBeVisible();
    await expect(scanner.locator('.snapshot-analysis-sweep')).toBeVisible();
    await stream(page, 'reclassification_completed', {
        outcome: 'no_result',
        results: [{ label: 'Great tit', score: 0.4, label_names: GREAT_TIT }]
    });
    await expect(scanner.locator('.snapshot-analysis-sweep')).toHaveCount(0);
    await expect(record(page)).not.toContainText('Неизвестная птица');
    await expect(card(page)).not.toContainText('Большая синица');
    await expect(record(page)).not.toContainText('Итоговый результат');
});

test('the completion notification follows the reader language even when display_name is English', async ({ page }) => {
    await open(page, 'ru');
    await read(page, 5);
    await stream(page, 'reclassification_completed', {
        outcome: 'success',
        display_name: 'Great Tit',
        display_name_names: GREAT_TIT,
        results: [{ label: 'Great tit', score: 0.91, label_names: GREAT_TIT }]
    });
    await expect(page.locator('[data-fixture-notified]')).toContainText('Большая синица');
    await expect(page.locator('[data-fixture-notified]')).not.toContainText('Great Tit');
});

test('a server without the names still shows its labels, and never the raw placeholder', async ({ page }) => {
    await open(page, 'ru');
    await read(page, 2, { named: false });
    await expect(card(page).getByText('Неизвестная птица', { exact: true })).toBeVisible();
    await read(page, 3, { named: false });
    await expect(card(page).getByText('Great tit', { exact: true })).toBeVisible();
    await stream(page, 'reclassification_completed', { outcome: 'success', results: [{ label: 'Great tit', score: 0.91 }] });
    await expect(record(page).getByText('Great tit', { exact: true }).first()).toBeVisible();
});

test('a finished run with frames missing says how many it shows, never that all were read', async ({ page }) => {
    await open(page);
    await read(page, 3);
    await stream(page, 'reclassification_completed', {
        outcome: 'success',
        results: [{ label: 'Great tit', score: 0.91, label_names: GREAT_TIT }]
    });
    await expect(record(page).getByText('Finished. 3 of 5 frames shown here', { exact: true })).toBeVisible();
    await expect(record(page)).not.toContainText('All 5 frames read');
    await expect(record(page)).not.toContainText('so far');
    await expect(record(page).getByTitle('Frame 5: no reading reached this page')).toBeVisible();
    await expect(record(page).locator('.frame-scan-playhead')).toHaveCount(0);
});

test('the result is pictured by its clearest frame, not by the last one read', async ({ page }) => {
    await open(page);
    await stream(page, 'reclassification_started', { strategy: 'video' });
    const picture = (name: string) => btoa(name);
    for (const [index, frame] of FRAMES.entries()) {
        await stream(page, 'reclassification_progress', {
            current_frame: index + 1,
            total_frames: FRAMES.length,
            frame_score: frame.score,
            top_label: frame.label,
            top_label_names: frame.names,
            frame_thumb: picture(`frame ${index + 1}`)
        });
    }
    const image = record(page).locator('.snapshot-analysis-scanner img');
    await expect(image).toHaveAttribute('src', `data:image/jpeg;base64,${picture('frame 5')}`);
    await stream(page, 'reclassification_completed', {
        outcome: 'success',
        results: [{ label: 'Great tit', score: 0.91, label_names: GREAT_TIT }]
    });
    await expect(image).toHaveAttribute('src', `data:image/jpeg;base64,${picture('frame 4')}`);
});

for (const { name, width, height, rootFontSize } of [
    { name: 'a desktop record', width: 1152, height: 832, rootFontSize: '100%' },
    { name: 'a short, narrow phone', width: 320, height: 420, rootFontSize: '100%' },
    { name: 'a phone with text at 200%', width: 390, height: 700, rootFontSize: '200%' }
]) {
    test(`nothing on the analysis screen is cut off on ${name}`, async ({ page }) => {
        await page.setViewportSize({ width, height: height + 80 });
        await open(page, 'de');
        await page.evaluate(({ width, height, rootFontSize }) => {
            document.documentElement.style.fontSize = rootFontSize;
            const box = document.querySelector<HTMLElement>('[data-fixture="record"]');
            if (!box) throw new Error('no record');
            Object.assign(box.style, { width: `${width}px`, height: `${height}px`, maxWidth: '100%' });
        }, { width, height, rootFontSize });
        await read(page, 5);
        await stream(page, 'reclassification_completed', {
            outcome: 'success',
            results: [{ label: 'Great tit', score: 0.91, label_names: { ...GREAT_TIT, common_names: { de: 'Nordamerikanische Sumpfschwanzmeise' } } }]
        });
        const screen = record(page).locator('[data-analysis-screen]');
        await expect(screen.getByRole('button', { name: 'Fertig' })).toBeVisible();
        // Every part can be brought fully into view, and none reaches past the sides.
        const cut = await screen.evaluate((node) => {
            const frame = node.getBoundingClientRect();
            const problems: string[] = [];
            if (node.scrollWidth > node.clientWidth) problems.push('scrolls sideways');
            for (const part of node.querySelectorAll<HTMLElement>('p, button, .snapshot-analysis-scanner, .frame-scan-ribbon')) {
                const box = part.getBoundingClientRect();
                const top = box.top - frame.top + node.scrollTop;
                const what = part.textContent?.trim().slice(0, 30) || part.className;
                if (top < 0 || top + box.height > node.scrollHeight + 1) problems.push(`${what}: out of reach`);
                if (box.left < frame.left || box.right > frame.right + 1) problems.push(`${what}: past the side`);
            }
            return problems;
        });
        expect(cut).toEqual([]);
        await screen.getByRole('button', { name: 'Fertig' }).scrollIntoViewIfNeeded();
        await expect(screen.getByRole('button', { name: 'Fertig' })).toBeInViewport({ ratio: 1 });
    });
}
