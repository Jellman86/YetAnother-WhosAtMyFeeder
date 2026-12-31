import { expect, test, type Locator, type Page } from '@playwright/test';
import recording from './fixtures/accessibility-api.json' with { type: 'json' };
import { replayFeeder, settled } from './accessibility-mock';

const READY = { timeout: 15_000 };

interface RecordedBird { species: string; scientific_name: string }
interface RecordedCapture { display_name: string; scientific_name: string; detection_time: string; score: number }
const RESPONSES = (recording as { responses: Record<string, { json?: unknown }> }).responses;
const CAPTURES = RESPONSES['/api/events?limit=50&offset=0'].json as RecordedCapture[];
const BIRDS: RecordedBird[] = [
    ...(RESPONSES['/api/leaderboard/species?span=month'].json as { species: RecordedBird[] }).species,
    ...CAPTURES.map((capture) => ({ species: capture.display_name, scientific_name: capture.scientific_name }))
];

function recordedBird(name: string): RecordedBird {
    const bird = BIRDS.find((entry) => entry.scientific_name === name || entry.species === name);
    if (!bird) throw new Error(`The recording holds no bird named ${name}`);
    return bird;
}

/** The recording holds no species stats, so a bird's dialog is filled from its captures, or another bird's renamed. */
function recordedStats(name: string): Record<string, unknown> {
    const bird = recordedBird(name);
    const captures = CAPTURES.slice(0, 5).map((capture) => ({ ...capture, display_name: bird.species, scientific_name: bird.scientific_name }));
    const empty = (length: number) => Array.from({ length }, () => 0);
    return {
        species_name: bird.species,
        scientific_name: bird.scientific_name,
        common_name: bird.species,
        taxa_id: null,
        total_sightings: captures.length,
        first_seen: captures[captures.length - 1].detection_time,
        last_seen: captures[0].detection_time,
        cameras: [{ camera_name: 'birdtable', count: captures.length, percentage: 100 }],
        hourly_distribution: empty(24),
        daily_distribution: empty(7),
        monthly_distribution: empty(12),
        avg_confidence: 0.9,
        max_confidence: 0.95,
        min_confidence: 0.85,
        recent_sightings: captures
    };
}

function recordedInfo(name: string): Record<string, unknown> {
    const bird = recordedBird(name);
    const info = RESPONSES['/api/species/Great%20Tit/info'].json as Record<string, unknown>;
    return { ...info, title: bird.species, scientific_name: bird.scientific_name };
}

async function mockSpeciesStatsAndExplorer(
    page: Page,
    options: {
        speciesStats?: Record<string, unknown | null>;
        customSpecies?: {
            species: string;
            scientific_name: string | null;
            common_name: string | null;
        };
    } = {}
): Promise<URL[]> {
    const visitsRequests: URL[] = [];

    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        const url = new URL(route.request().url());
        const span = url.searchParams.get('span');
        const start = url.searchParams.get('start_date');
        const end = url.searchParams.get('end_date');

        if (url.pathname === '/api/visits') {
            visitsRequests.push(url);
            return route.fallback();
        }

        if (url.pathname.startsWith('/api/species/') && url.pathname.endsWith('/stats')) {
            const rawName = decodeURIComponent(
                url.pathname.slice('/api/species/'.length, -'/stats'.length)
            );
            if (options.speciesStats && rawName in options.speciesStats) {
                const payload = options.speciesStats[rawName];
                if (payload === null) {
                    return route.fulfill({ status: 404, json: { detail: 'Not found' } });
                }
                return route.fulfill({ json: payload });
            }
            return route.fulfill({ json: recordedStats(rawName) });
        }

        if (url.pathname.startsWith('/api/species/') && url.pathname.endsWith('/info')) {
            const rawName = decodeURIComponent(url.pathname.slice('/api/species/'.length, -'/info'.length));
            return route.fulfill({ json: recordedInfo(rawName) });
        }

        if (
            span === 'custom' &&
            start &&
            end &&
            [
                '/api/leaderboard/species',
                '/api/audio/species',
                '/api/leaderboard/portraits',
                '/api/stats/detections/timeline',
                '/api/stats/detections/activity-heatmap'
            ].includes(url.pathname)
        ) {
            const bird = options.customSpecies ?? {
                species: 'Eurasian Blue Tit',
                scientific_name: 'Cyanistes caeruleus',
                common_name: 'Eurasian Blue Tit'
            };
            const windowStart = `${start}T00:00:00Z`;
            const windowEnd = `${end}T23:59:59Z`;

            if (url.pathname === '/api/leaderboard/species') {
                return route.fulfill({
                    json: {
                        span: 'custom',
                        window_start: windowStart,
                        window_end: windowEnd,
                        window_shortened: false,
                        previous_window_complete: true,
                        previous_window_mismatch: null,
                        history_start: '2026-01-01T00:00:00Z',
                        nearby_check: 'off',
                        nearby_radius_km: null,
                        nearby_days_back: null,
                        species: [
                            {
                                species: bird.species,
                                scientific_name: bird.scientific_name,
                                common_name: bird.common_name,
                                taxa_id: 144854,
                                window_count: 6,
                                window_prev_count: 3,
                                window_delta: 3,
                                window_percent: 100,
                                window_first_seen: windowStart,
                                window_last_seen: windowEnd,
                                window_avg_confidence: 0.94,
                                window_camera_count: 1,
                                window_confirmed_count: 1,
                                window_audio_confirmed_count: 0,
                                window_visit_count: 5,
                                window_prev_visit_count: 2,
                                reported_nearby: null
                            }
                        ]
                    }
                });
            }
            if (url.pathname === '/api/audio/species') {
                return route.fulfill({
                    json: {
                        span: 'custom',
                        window_start: windowStart,
                        window_end: windowEnd,
                        window_shortened: false,
                        previous_window_complete: true,
                        previous_window_mismatch: null,
                        history_start: '2026-01-01T00:00:00Z',
                        species: []
                    }
                });
            }
            if (url.pathname === '/api/leaderboard/portraits') {
                return route.fulfill({ json: { span: 'custom', window_start: windowStart, portraits: [] } });
            }
            if (url.pathname === '/api/stats/detections/timeline') {
                return route.fulfill({
                    json: {
                        span: 'custom',
                        bucket: start === end ? 'hour' : 'day',
                        window_start: windowStart,
                        window_end: windowEnd,
                        total_count: 6,
                        points: [
                            {
                                bucket_start: windowStart,
                                label: start,
                                count: 6,
                                unique_species: 1,
                                avg_confidence: 0.94
                            }
                        ],
                        compare_series: [],
                        weather: null,
                        refills: [],
                        latest_refill: null
                    }
                });
            }
            return route.fulfill({
                json: {
                    span: 'custom',
                    window_start: windowStart,
                    window_end: windowEnd,
                    total_count: 6,
                    max_cell_count: 6,
                    species: null,
                    cells: [{ day_of_week: 1, hour: 8, count: 6 }]
                }
            });
        }

        return route.fallback();
    });

    return visitsRequests;
}

/** The scientific name of the bird a species dialog is headed with. */
async function birdNamedBy(dialog: Locator): Promise<string> {
    return recordedBird((await dialog.getByRole('heading').first().innerText()).trim()).scientific_name;
}

/** Explorer's species list with this bird chosen; the address may restate it as a taxon id once the list is read. */
function chosenSpecies(page: Page, scientificName: string): Locator {
    return page.getByRole('button', { pressed: true }).filter({ hasText: scientificName });
}

async function openFirstRankedSpecies(page: Page): Promise<Locator> {
    const rankings = page.locator('[data-leaderboard-rankings]');
    await expect(rankings).toBeVisible(READY);
    const firstRowButton = rankings
        .locator('[data-leaderboard-table-rankings] tbody button, [data-leaderboard-stacked-rankings] > button')
        .first();
    await expect(firstRowButton).toBeVisible(READY);
    await firstRowButton.click();
    const dialog = page.locator('[role="dialog"][aria-modal="true"]').first();
    await expect(dialog).toBeVisible(READY);
    await expect(dialog.locator('[data-species-recent-sightings]')).toBeVisible(READY);
    return dialog;
}

test('Leaderboard species modal links straight to Explorer with species and active time window across all spans, and Back returns cleanly', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await replayFeeder(page, 'light');
    const visitsRequests = await mockSpeciesStatsAndExplorer(page);

    // Pre-seed Explorer subject preference to Garden-only to prove the link forces visitors=birds.
    await page.addInitScript(() => {
        localStorage.setItem('yawamf:explorer-subjects', 'garden');
    });

    await page.goto('/species');
    const spanGroup = page.getByRole('group', { name: 'Time span' });
    await expect(spanGroup.getByRole('button', { name: 'Today' })).toBeVisible(READY);

    // 1. Today -> click Explorer link -> lands on /events with species + date=today + visitors=birds -> Back returns to /species.
    await spanGroup.getByRole('button', { name: 'Today' }).click();
    await settled(page);
    let dialog = await openFirstRankedSpecies(page);
    let link = dialog.locator('[data-species-view-in-explorer]');
    await expect(link).toBeVisible(READY);
    const todaysBird = await birdNamedBy(dialog);
    await expect(link).toHaveText("View today's visits in Explorer");
    const todayHref = await link.getAttribute('href');
    expect(todayHref).toContain('/events?');
    expect(todayHref).toContain('visitors=birds');
    expect(todayHref).toContain('date=today');
    expect(new URLSearchParams(todayHref?.split('?')[1]).get('species')).toBe(todaysBird);

    visitsRequests.length = 0;
    await link.click();
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/events');
    const todayUrl = new URL(page.url());
    expect(todayUrl.searchParams.get('date')).toBe('today');
    expect(todayUrl.searchParams.get('visitors')).toBe('birds');
    await expect(chosenSpecies(page, todaysBird)).toBeVisible(READY);

    await expect(page.locator('[data-explorer-date-facet]').getByRole('button', { name: 'Today', exact: true })).toHaveAttribute('aria-pressed', 'true', READY);
    await expect.poll(() => visitsRequests.some((req) => req.searchParams.get('species') !== null && req.searchParams.get('start_date') !== null), READY).toBe(true);

    // Single Back returns cleanly to /species with no orphaned modal.
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/species');
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);

    // 2. Last 24 hours, Last 7 days, Last 30 days, All time labels and hrefs match their spans.
    const spanChecks: Array<[string, string, string | null]> = [
        ['Last 24 hours', 'View visits from the last 24 hours in Explorer', '24h'],
        ['Last 7 days', 'View visits from the last 7 days in Explorer', 'week'],
        ['Last 30 days', 'View visits from the last 30 days in Explorer', 'month'],
        ['All time', 'View visits in Explorer', null]
    ];

    for (const [buttonLabel, expectedLinkText, expectedDate] of spanChecks) {
        await spanGroup.getByRole('button', { name: buttonLabel }).click();
        await settled(page);
        dialog = await openFirstRankedSpecies(page);
        link = dialog.locator('[data-species-view-in-explorer]');
        await expect(link).toHaveText(expectedLinkText);
        const href = await link.getAttribute('href');
        const params = new URLSearchParams((href ?? '').split('?')[1] ?? '');
        expect(params.get('date')).toBe(expectedDate);
        expect(params.get('visitors')).toBe('birds');
        expect(params.get('species')).toBe(await birdNamedBy(dialog));
        await dialog.getByRole('button', { name: 'Close', exact: true }).click();
        await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    }

    // 3. Custom single-day and multi-day ranges format accurately and open Explorer on exact custom dates.
    await spanGroup.getByRole('button', { name: 'Custom' }).click();
    const startInput = page.locator('[data-leaderboard-custom-start]');
    const endInput = page.locator('[data-leaderboard-custom-end]');
    await startInput.fill('2026-10-15');
    await endInput.fill('2026-10-15');
    await settled(page);

    dialog = await openFirstRankedSpecies(page);
    link = dialog.locator('[data-species-view-in-explorer]');
    await expect(link).toContainText(/View visits on .* in Explorer/);
    await expect(link).not.toContainText(' to ');
    const singleHref = new URLSearchParams(((await link.getAttribute('href')) ?? '').split('?')[1] ?? '');
    expect(singleHref.get('date')).toBe('custom');
    expect(singleHref.get('start')).toBe('2026-10-15');
    expect(singleHref.get('end')).toBe('2026-10-15');
    await dialog.getByRole('button', { name: 'Close', exact: true }).click();
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);

    await startInput.fill('2026-10-10');
    await endInput.fill('2026-10-12');
    await settled(page);
    dialog = await openFirstRankedSpecies(page);
    link = dialog.locator('[data-species-view-in-explorer]');
    await expect(link).toContainText(' to ');

    visitsRequests.length = 0;
    // Activate via keyboard Enter to verify keyboard accessibility.
    await link.focus();
    await expect(link).toBeFocused();
    await page.keyboard.press('Enter');
    await expect.poll(() => new URL(page.url()).pathname, READY).toBe('/events');
    const customUrl = new URL(page.url());
    expect(customUrl.searchParams.get('date')).toBe('custom');
    expect(customUrl.searchParams.get('start')).toBe('2026-10-10');
    expect(customUrl.searchParams.get('end')).toBe('2026-10-12');
    await expect(page.getByLabel('From', { exact: true })).toHaveValue('2026-10-10', READY);
    await expect(page.getByLabel('To', { exact: true })).toHaveValue('2026-10-12', READY);
    await expect.poll(
        () =>
            visitsRequests.some(
                (req) =>
                    req.searchParams.get('start_date') === '2026-10-10' &&
                    req.searchParams.get('end_date') === '2026-10-12' &&
                    req.searchParams.get('species') !== null
            ),
        READY
    ).toBe(true);
});

test('a click meant for a new tab leaves the dialog and the Leaderboard as they are', async ({ page, context }) => {
    await replayFeeder(page, 'light');
    await mockSpeciesStatsAndExplorer(page);
    await page.goto('/species');
    const dialog = await openFirstRankedSpecies(page);
    const opened = context.waitForEvent('page');
    await dialog.locator('[data-species-view-in-explorer]').click({ modifiers: ['ControlOrMeta'] });
    const tab = await opened;
    expect(new URL(tab.url()).pathname).toBe('/events');
    await tab.close();
    await expect(dialog).toBeVisible();
    expect(new URL(page.url()).pathname).toBe('/species');
});

for (const kept of ['garden', null] as const) {
    test(`the link shows birds without changing a browser kept on ${kept ?? 'both'}`, async ({ page }) => {
        await replayFeeder(page, 'light');
        await mockSpeciesStatsAndExplorer(page);
        await page.addInitScript((choice) => {
            if (choice) localStorage.setItem('yawamf:explorer-subjects', choice);
        }, kept);
        await page.goto('/species');
        const dialog = await openFirstRankedSpecies(page);
        const species = await birdNamedBy(dialog);
        await dialog.locator('[data-species-view-in-explorer]').click();
        await expect(chosenSpecies(page, species)).toBeVisible(READY);
        expect(await page.evaluate(() => localStorage.getItem('yawamf:explorer-subjects'))).toBe(kept);

        // Explorer opened from the menu, with no filter in its address, is back on that choice.
        await page.getByRole('button', { name: 'Dashboard', exact: true }).first().click();
        await page.getByRole('button', { name: 'Explorer', exact: true }).first().click();
        const name = kept === 'garden' ? 'Garden animals' : 'Both';
        await expect(page.getByRole('button', { name, exact: true, pressed: true })).toBeVisible(READY);
    });
}

test('omits the Explorer link for a species with no visits here', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await replayFeeder(page, 'light');
    await mockSpeciesStatsAndExplorer(page, {
        speciesStats: {
            'Cyanistes caeruleus': null
        }
    });

    // Species with no local stats (404) shows no_local_visits and no Explorer link.
    await page.goto('/species');
    const rankings = page.locator('[data-leaderboard-rankings]');
    await expect(rankings).toBeVisible(READY);
    await rankings.locator('[data-leaderboard-table-rankings] tbody button').first().click();
    const noLocalDialog = page.locator('[role="dialog"][aria-modal="true"]').first();
    await expect(noLocalDialog.locator('[data-species-no-local-visits]')).toBeVisible(READY);
    await expect(noLocalDialog.locator('[data-species-view-in-explorer]')).toHaveCount(0);
    await noLocalDialog.getByRole('button', { name: 'Close', exact: true }).click();
});

test('species details opened from Explorer list every visit of that species in place', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await replayFeeder(page, 'light');
    const visitsRequests = await mockSpeciesStatsAndExplorer(page);
    await page.goto('/events?date=today');

    const firstCard = page.locator('main [data-detection-card]').first();
    await expect(firstCard).toBeVisible(READY);
    await firstCard.getByRole('button').first().click();
    const speciesDetails = page.locator('[data-detection-species-details]');
    await expect(speciesDetails).toBeVisible(READY);
    await speciesDetails.click();

    const link = page.locator('[data-species-view-in-explorer]');
    await expect(link).toHaveText('View visits in Explorer', READY);
    const species = new URLSearchParams(((await link.getAttribute('href')) ?? '').split('?')[1] ?? '').get('species');
    if (!species) throw new Error('The link names no species');

    visitsRequests.length = 0;
    await link.click();
    await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0, READY);
    await expect(chosenSpecies(page, species)).toBeVisible(READY);
    // The day the list was narrowed to is dropped, on screen as well as in the address.
    expect(new URL(page.url()).searchParams.get('date')).toBeNull();
    await expect(page.locator('[data-explorer-date-facet]').getByRole('button', { name: 'All time', exact: true })).toHaveAttribute('aria-pressed', 'true', READY);
    await expect.poll(() => visitsRequests.some((request) => request.searchParams.get('species') !== null && request.searchParams.get('start_date') === null), READY).toBe(true);
});

for (const theme of ['light', 'dark'] as const) {
    for (const width of [375, 1024, 1440, 1920]) {
        test(`Explorer link inside species modal fits cleanly with >=44px target and zero overflow (${theme}, ${width}px)`, async ({ page }) => {
            await page.setViewportSize({ width, height: 900 });
            await replayFeeder(page, theme);
            await mockSpeciesStatsAndExplorer(page);
            await page.goto('/species');
            const dialog = await openFirstRankedSpecies(page);
            const link = dialog.locator('[data-species-view-in-explorer]');
            await expect(link).toBeVisible(READY);

            const box = await link.boundingBox();
            expect(box, 'link bounding box').not.toBeNull();
            expect(box!.height).toBeGreaterThanOrEqual(44);

            const dialogBox = await dialog.boundingBox();
            expect(dialogBox).not.toBeNull();
            expect(box!.x).toBeGreaterThanOrEqual(dialogBox!.x - 1);
            expect(box!.x + box!.width).toBeLessThanOrEqual(dialogBox!.x + dialogBox!.width + 1);

            const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
            expect(overflow).toBeLessThanOrEqual(0);
        });
    }
}
