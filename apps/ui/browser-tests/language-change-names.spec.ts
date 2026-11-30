import { expect, test, type Page, type Request, type Route } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';
import recording from './fixtures/accessibility-api.json' with { type: 'json' };

/**
 * Bird names come from the server in the language each read asks for (issue #1132). Choosing
 * another language reads the names on screen again in it, without a reload, once per view, and
 * shows the new words and the new names together.
 */

const RUSSIAN: Record<string, string> = {
    'Great Tit': 'Большая синица',
    Dunnock: 'Лесная завирушка'
};

function language(request: Request): string {
    return request.headers()['accept-language'] ?? '';
}

/**
 * The server's answer in the language asked for, translating what the API translates: common names,
 * and the heard species BirdNET-Go reports, which have no other name field.
 */
function inLanguage(json: unknown, asked: string, translated: readonly string[] = ['common_name']): unknown {
    if (asked !== 'ru') return json;
    if (Array.isArray(json)) return json.map((item) => inLanguage(item, asked, translated));
    if (json && typeof json === 'object') {
        return Object.fromEntries(Object.entries(json).map(([key, value]) => [
            key,
            translated.includes(key) && typeof value === 'string' && RUSSIAN[value] ? RUSSIAN[value] : inLanguage(value, asked, translated)
        ]));
    }
    return json;
}

interface Read { path: string; query: string; language: string }

/** Every API read the page makes, with the language it asked in. */
function recordReads(page: Page): Read[] {
    const reads: Read[] = [];
    page.on('request', (request) => {
        const url = new URL(request.url());
        if (request.method() === 'GET' && url.pathname.startsWith('/api/')) {
            reads.push({ path: url.pathname, query: url.search, language: language(request) });
        }
    });
    return reads;
}

async function replayInLanguage(page: Page): Promise<void> {
    await replayFeeder(page, 'light', {}, (json, url, request) => inLanguage(
        json,
        language(request),
        url.pathname.startsWith('/api/audio/') ? ['common_name', 'species'] : ['common_name']
    ));
    await page.setViewportSize({ width: 1440, height: 950 });
}

async function openFeeder(page: Page, path: string): Promise<void> {
    await replayInLanguage(page);
    await page.goto(path);
}

/** Chooses Russian in the sidebar, marking the document first so a reload would be caught. */
async function chooseRussian(page: Page): Promise<void> {
    await page.evaluate(() => { (window as { stillThisPage?: boolean }).stillThisPage = true; });
    await page.getByRole('button', { name: 'English', exact: true }).first().click();
    await page.getByRole('menuitemradio', { name: 'Русский' }).click();
    await expect(page.locator('html')).toHaveAttribute('lang', 'ru');
}

async function expectSamePage(page: Page): Promise<void> {
    expect(await page.evaluate(() => (window as { stillThisPage?: boolean }).stillThisPage)).toBe(true);
}

/** Reads in Russian of one path, once the page has had time to ask for any more. */
async function russianReads(page: Page, reads: Read[], path: string): Promise<number> {
    await page.waitForTimeout(1500);
    return reads.filter((read) => read.path === path && read.language === 'ru').length;
}

/**
 * The change costs one read of each answer on screen: nothing is asked twice. The live stream and
 * the incident workspace keep their own schedules and are left out.
 */
function expectNothingReadTwice(reads: Read[]): void {
    const counts = new Map<string, number>();
    for (const read of reads) {
        if (read.language !== 'ru' || read.path === '/api/sse' || read.path.startsWith('/api/diagnostics/')) continue;
        const key = `${read.path}${read.query}`;
        counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    expect([...counts].filter(([, count]) => count > 1)).toEqual([]);
}

test('the open Leaderboard names its birds in the language just chosen', async ({ page }) => {
    const reads = recordReads(page);
    await openFeeder(page, '/species');
    const rankings = page.locator('[data-leaderboard-rankings]');
    await expect(rankings.getByText('Great Tit', { exact: true }).first()).toBeVisible({ timeout: 15000 });

    await chooseRussian(page);

    await expect(page.getByRole('heading', { name: 'Рейтинг', exact: true })).toBeVisible();
    await expect(rankings.getByText('Большая синица', { exact: true }).first()).toBeVisible();
    await expect(rankings.getByText('Great Tit', { exact: true })).toHaveCount(0);
    await expectSamePage(page);
    // One read of the rankings for the change, not one per name or per effect.
    expect(await russianReads(page, reads, '/api/leaderboard/species')).toBe(1);
    expectNothingReadTwice(reads);
});

test('the Dashboard reads its shared history again in the language just chosen', async ({ page }) => {
    const reads = recordReads(page);
    await openFeeder(page, '/');
    await expect(page.getByText('Great Tit', { exact: true }).first()).toBeVisible({ timeout: 15000 });

    await chooseRussian(page);

    await expect(page.getByText('Большая синица', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('Great Tit', { exact: true })).toHaveCount(0);
    await expectSamePage(page);
    expect(await russianReads(page, reads, '/api/events')).toBe(1);
    expect(await russianReads(page, reads, '/api/stats/daily-summary')).toBe(1);
    expectNothingReadTwice(reads);
});

test('the Explorer reads its results and species filter again, keeping its filters', async ({ page }) => {
    const reads = recordReads(page);
    await openFeeder(page, '/events?camera=birdtable');
    await expect(page.getByText('Great Tit', { exact: true }).first()).toBeVisible({ timeout: 15000 });

    await chooseRussian(page);

    await expect(page.getByText('Большая синица', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('Great Tit', { exact: true })).toHaveCount(0);
    await expect(page).toHaveURL(/[?&]camera=birdtable/);
    await expectSamePage(page);
    expect(await russianReads(page, reads, '/api/events/filters')).toBe(1);
    expectNothingReadTwice(reads);
});

test('Audio history names its calls in the language just chosen', async ({ page }) => {
    const reads = recordReads(page);
    await openFeeder(page, '/audio');
    await expect(page.getByText('Dunnock', { exact: true }).first()).toBeVisible({ timeout: 15000 });

    await chooseRussian(page);

    await expect(page.getByText('Лесная завирушка', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('Dunnock', { exact: true })).toHaveCount(0);
    await expectSamePage(page);
    expect(await russianReads(page, reads, '/api/audio/summary')).toBe(1);
    expectNothingReadTwice(reads);
});

test('an English answer that arrives after the change never replaces the Russian names', async ({ page }) => {
    const fixture = recording.responses['/api/leaderboard/species?span=month'].json;
    let releaseEnglish: () => void = () => {};
    const englishHeld = new Promise<void>((resolve) => { releaseEnglish = resolve; });
    let firstRead = true;
    await replayInLanguage(page);
    await page.route((url) => url.pathname === '/api/leaderboard/species', async (route) => {
        const asked = language(route.request());
        if (firstRead) {
            firstRead = false;
            await englishHeld;
        }
        await route.fulfill({ json: inLanguage(fixture, asked) }).catch(() => {});
    });
    await page.goto('/species');
    await expect(page.getByRole('button', { name: 'English', exact: true }).first()).toBeVisible({ timeout: 15000 });

    await chooseRussian(page);
    const rankings = page.locator('[data-leaderboard-rankings]');
    await expect(rankings.getByText('Большая синица', { exact: true }).first()).toBeVisible({ timeout: 15000 });
    releaseEnglish();

    await page.waitForTimeout(1000);
    await expect(rankings.getByText('Большая синица', { exact: true }).first()).toBeVisible();
    await expect(rankings.getByText('Great Tit', { exact: true })).toHaveCount(0);
});

test('names follow the language when the browser will not store the choice', async ({ page }) => {
    await page.addInitScript(() => {
        const setItem = Storage.prototype.setItem;
        const getItem = Storage.prototype.getItem;
        Storage.prototype.setItem = function (key: string, value: string) {
            if (key === 'preferred-language') throw new DOMException('Storage is full', 'QuotaExceededError');
            return setItem.call(this, key, value);
        };
        Storage.prototype.getItem = function (key: string) {
            return key === 'preferred-language' ? null : getItem.call(this, key);
        };
    });
    const reads = recordReads(page);
    await openFeeder(page, '/species');
    const rankings = page.locator('[data-leaderboard-rankings]');
    await expect(rankings.getByText('Great Tit', { exact: true }).first()).toBeVisible({ timeout: 15000 });

    await chooseRussian(page);

    await expect(rankings.getByText('Большая синица', { exact: true }).first()).toBeVisible();
    expect(await russianReads(page, reads, '/api/leaderboard/species')).toBe(1);
});

test('a reference picture that cannot be read is not asked for again in a loop', async ({ page }) => {
    const reads = recordReads(page);
    // Every species the camera alone reported, and nobody nearby: each is flagged for a check and
    // stands on its reference picture, which the server cannot give.
    await replayFeeder(page, 'light', {}, (json, url, request) => {
        const answer = inLanguage(json, language(request));
        if (url.pathname !== '/api/leaderboard/species' || !answer || typeof answer !== 'object') return answer;
        const rows = (answer as { species?: Record<string, unknown>[] }).species ?? [];
        return {
            ...answer,
            species: rows.map((row) => ({ ...row, reported_nearby: false, window_confirmed_count: 0, window_audio_confirmed_count: 0 }))
        };
    });
    await page.route((url) => /^\/api\/species\/[^/]+\/info$/.test(url.pathname), (route) => route.fulfill({ status: 503, json: { detail: 'Unavailable' } }));
    await page.setViewportSize({ width: 1440, height: 950 });
    await page.goto('/species');
    await expect(page.locator('[data-leaderboard-rankings]').getByText('Great Tit', { exact: true }).first()).toBeVisible({ timeout: 15000 });
    await page.waitForTimeout(2000);
    await chooseRussian(page);
    await page.waitForTimeout(2000);

    const pictureReads = new Map<string, number>();
    for (const read of reads) {
        if (!/^\/api\/species\/[^/]+\/info$/.test(read.path)) continue;
        const key = `${read.language} ${read.path}${read.query}`;
        pictureReads.set(key, (pictureReads.get(key) ?? 0) + 1);
    }
    expect(pictureReads.size).toBeGreaterThan(0);
    // English: once, when the rankings landed. Russian: when the language changed and again when the
    // Russian rankings landed. A loop asks hundreds of times a second.
    const asked = (prefix: string) => [...pictureReads].filter(([key]) => key.startsWith(prefix));
    expect(asked('en ').filter(([, count]) => count > 1)).toEqual([]);
    expect(asked('ru ').filter(([, count]) => count > 2)).toEqual([]);
});

interface Frame { russianHeading: boolean; englishHeading: boolean; russianName: boolean; englishName: boolean }

/**
 * What every painted frame of the Leaderboard showed from now on: the heading's language and the
 * Great Tit's, sampled once per animation frame.
 */
async function watchLeaderboardFrames(page: Page): Promise<() => Promise<Frame[]>> {
    await page.evaluate(() => {
        const frames: Frame[] = [];
        (window as { leaderboardFrames?: Frame[] }).leaderboardFrames = frames;
        const sample = () => {
            const headings = [...document.querySelectorAll('h1')].map((heading) => heading.textContent?.trim());
            const rankings = document.querySelector('[data-leaderboard-rankings]')?.textContent ?? '';
            frames.push({
                russianHeading: headings.includes('Рейтинг'),
                englishHeading: headings.includes('Leaderboard'),
                russianName: rankings.includes('Большая синица'),
                englishName: rankings.includes('Great Tit')
            });
            requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
    });
    return () => page.evaluate(() => (window as { leaderboardFrames?: Frame[] }).leaderboardFrames ?? []);
}

/** Replays the feeder with each Russian read of the rankings answered by `answerRussian`. */
async function openLeaderboardWithRussianRankings(page: Page, answerRussian: (route: Route, json: unknown) => Promise<void>): Promise<void> {
    const fixture = recording.responses['/api/leaderboard/species?span=month'].json;
    await replayInLanguage(page);
    await page.route((url) => url.pathname === '/api/leaderboard/species', async (route) => {
        if (language(route.request()) === 'ru') return answerRussian(route, inLanguage(fixture, 'ru'));
        await route.fulfill({ json: fixture }).catch(() => {});
    });
    await page.goto('/species');
    await expect(page.locator('[data-leaderboard-rankings]').getByText('Great Tit', { exact: true }).first()).toBeVisible({ timeout: 15000 });
}

test('the labels and the bird names change in the same frame when the names are slow to read', async ({ page }) => {
    await openLeaderboardWithRussianRankings(page, async (route, json) => {
        await new Promise((resolve) => setTimeout(resolve, 900));
        await route.fulfill({ json }).catch(() => {});
    });
    const frames = await watchLeaderboardFrames(page);

    await chooseRussian(page);
    const rankings = page.locator('[data-leaderboard-rankings]');
    await expect(rankings.getByText('Большая синица', { exact: true }).first()).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Рейтинг', exact: true })).toBeVisible();

    const painted = await frames();
    expect(painted.length).toBeGreaterThan(10);
    // Every frame is all English or all Russian, and the rankings never empty out on the way.
    expect(painted.filter((frame) => frame.russianHeading !== frame.russianName)).toEqual([]);
    expect(painted.filter((frame) => frame.russianName === frame.englishName)).toEqual([]);
    expect(painted.some((frame) => frame.englishHeading && frame.englishName)).toBe(true);
    await expectSamePage(page);
});

test('the Explorer species filter changes language in the same frame as its labels', async ({ page }) => {
    await replayInLanguage(page);
    // Every Russian read is slow, as on a busy server, so a read that waits for another lands late.
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        if (language(route.request()) === 'ru') await new Promise((resolve) => setTimeout(resolve, 600));
        await route.fallback().catch(() => {});
    });
    await page.goto('/events');
    const facet = page.locator('[data-explorer-species-facet]');
    await expect(facet.getByText('Great Tit', { exact: true }).first()).toBeVisible({ timeout: 15000 });
    await page.evaluate(() => {
        const frames: Frame[] = [];
        (window as { facetFrames?: Frame[] }).facetFrames = frames;
        const sample = () => {
            const rail = document.querySelector('[data-explorer-species-facet]')?.textContent ?? '';
            frames.push({
                russianHeading: rail.includes('Все виды'),
                englishHeading: rail.includes('All species'),
                russianName: rail.includes('Большая синица'),
                englishName: rail.includes('Great Tit')
            });
            requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
    });

    await chooseRussian(page);
    await expect(facet.getByText('Большая синица', { exact: true }).first()).toBeVisible();
    await page.waitForTimeout(300);

    const painted = await page.evaluate(() => (window as { facetFrames?: Frame[] }).facetFrames ?? []);
    expect(painted.some((frame) => frame.englishHeading && frame.englishName)).toBe(true);
    expect(painted.filter((frame) => frame.russianHeading !== frame.russianName)).toEqual([]);
});

test('the Dashboard keeps its top visitors\' pictures while the new language is read', async ({ page }) => {
    await replayInLanguage(page);
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        if (language(route.request()) === 'ru') await new Promise((resolve) => setTimeout(resolve, 600));
        await route.fallback().catch(() => {});
    });
    await page.goto('/');
    const pictures = page.locator('[data-dashboard-species-portrait] img');
    await expect(pictures).toHaveCount(5, { timeout: 15000 });
    await page.evaluate(() => {
        const frames: { language: string; pictures: number }[] = [];
        (window as { pictureFrames?: typeof frames }).pictureFrames = frames;
        const sample = () => {
            frames.push({
                language: document.documentElement.lang,
                pictures: document.querySelectorAll('[data-dashboard-species-portrait] img').length
            });
            requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
    });

    await chooseRussian(page);

    const painted = await page.evaluate(() => (window as { pictureFrames?: { language: string; pictures: number }[] }).pictureFrames ?? []);
    expect(painted.filter((frame) => frame.language === 'en').length).toBeGreaterThan(10);
    // Until the words change, the page is the English one it was, pictures and all.
    expect(painted.filter((frame) => frame.language === 'en' && frame.pictures !== 5)).toEqual([]);
});

test('the change is shown where the language was chosen while the names are read', async ({ page }) => {
    let releaseRussian: () => void = () => {};
    const russianHeld = new Promise<void>((resolve) => { releaseRussian = resolve; });
    await openLeaderboardWithRussianRankings(page, async (route, json) => {
        await russianHeld;
        await route.fulfill({ json }).catch(() => {});
    });

    await page.getByRole('button', { name: 'English', exact: true }).first().click();
    const russian = page.getByRole('menuitemradio', { name: 'Русский' });
    await russian.click();

    await expect(page.getByRole('status').filter({ hasText: 'Русский' })).toBeVisible();
    await expect(russian).toBeFocused();
    await expect(page.getByRole('heading', { name: 'Leaderboard', exact: true })).toBeVisible();
    releaseRussian();
    await expect(page.locator('html')).toHaveAttribute('lang', 'ru');
    await expect(page.getByRole('status').filter({ hasText: 'Русский' })).toHaveCount(0);
});

test('the language still changes within about two seconds when the names cannot be read', async ({ page }) => {
    await openLeaderboardWithRussianRankings(page, async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 6000));
        await route.fulfill({ status: 503, json: { detail: 'Unavailable' } }).catch(() => {});
    });

    await page.getByRole('button', { name: 'English', exact: true }).first().click();
    const chosenAt = Date.now();
    await page.getByRole('menuitemradio', { name: 'Русский' }).click();

    await expect(page.getByRole('heading', { name: 'Рейтинг', exact: true })).toBeVisible({ timeout: 5000 });
    expect(Date.now() - chosenAt).toBeLessThan(3500);
});
