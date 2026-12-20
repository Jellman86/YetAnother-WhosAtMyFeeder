import { expect, test, type Page } from '@playwright/test';

// Exercises the real Dashboard Notable nearby -> species card -> eBird recent sightings flow (#1173):
// 1. A subspecies group report (Fox Sparrow (Red), official eBird code foxsp1) passes its code to
//    /api/ebird/nearby, shows species-level reports returned under foxspa, and names each report's
//    own taxon so plain Fox Sparrow reports do not pose as Fox Sparrow (Red).
// 2. Successive opens (another notable code, a code-less notable row, and a name-only card opened
//    from a visit record) never inherit a stale species_code.
// 3. Guests follow the same path without /api/settings or coordinate overrides.

const SHARED_EBIRD_STATUS = {
    birdnet_enabled: false,
    ebird_enabled: true,
    ebird_default_radius_km: 50,
    enrichment_mode: 'per_enrichment',
    enrichment_summary_source: 'wikipedia',
    enrichment_sightings_source: 'ebird',
    enrichment_seasonality_source: 'disabled',
    enrichment_rarity_source: 'ebird',
    enrichment_links_sources: ['wikipedia', 'inaturalist'],
    display_common_names: true,
    scientific_name_primary: false
};

const OWNER_STATUS = {
    auth_required: false,
    is_authenticated: true,
    needs_initial_setup: false,
    ...SHARED_EBIRD_STATUS
};

const GUEST_STATUS = {
    auth_required: true,
    is_authenticated: false,
    public_access_enabled: true,
    needs_initial_setup: false,
    public_access_rate_limit_per_minute: 30,
    ...SHARED_EBIRD_STATUS
};

const SNAPSHOT_SVG =
    '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240"><rect width="320" height="240" fill="#3f6212"/></svg>';

const NOTABLE_RESULTS = [
    {
        species_code: 'foxsp1',
        common_name: 'Fox Sparrow (Red)',
        scientific_name: 'Passerella iliaca',
        location_name: 'Cascade Hills Country Club',
        observed_at: '2026-12-02 15:45',
        how_many: 8,
        lat: 42.948,
        lng: -85.578,
        obs_valid: false,
        obs_reviewed: false,
        thumbnail_url: null
    },
    {
        species_code: 'foxspa',
        common_name: 'Fox Sparrow',
        scientific_name: 'Passerella iliaca',
        location_name: 'Millennium Park',
        observed_at: '2026-12-01 12:27',
        how_many: 1,
        lat: 42.94,
        lng: -85.74,
        obs_valid: false,
        obs_reviewed: false,
        thumbnail_url: null
    },
    {
        species_code: 'rehwoo',
        common_name: 'Red-headed Woodpecker',
        scientific_name: 'Melanerpes erythrocephalus',
        location_name: 'Lowell North Riverfront Park',
        observed_at: '2026-12-02 14:51',
        how_many: 2,
        lat: 42.93,
        lng: -85.34,
        obs_valid: false,
        obs_reviewed: false,
        thumbnail_url: null
    },
    {
        species_code: null,
        common_name: 'Snow Goose',
        scientific_name: 'Anser caerulescens',
        location_name: 'Myers Lake Park',
        observed_at: '2026-12-01 13:43',
        how_many: 1,
        lat: 43.13,
        lng: -85.51,
        obs_valid: true,
        obs_reviewed: true,
        thumbnail_url: null
    }
];

const FOX_SPARROW_NEARBY = [
    {
        species_code: 'foxsp1',
        common_name: 'Fox Sparrow (Red)',
        scientific_name: 'Passerella iliaca iliaca/zaboria',
        location_name: 'Cascade Hills Country Club',
        observed_at: '2026-12-02 15:45',
        how_many: 8,
        lat: 42.948,
        lng: -85.578,
        obs_valid: false,
        obs_reviewed: false
    },
    {
        species_code: 'foxspa',
        common_name: 'Fox Sparrow',
        scientific_name: 'Passerella iliaca',
        location_name: 'Millennium Park',
        observed_at: '2026-12-01 12:27',
        how_many: 1,
        lat: 42.94,
        lng: -85.74,
        obs_valid: false,
        obs_reviewed: false
    }
];

const WOODPECKER_NEARBY = [
    {
        species_code: 'rehwoo',
        common_name: 'Red-headed Woodpecker',
        scientific_name: 'Melanerpes erythrocephalus',
        location_name: 'Lowell North Riverfront Park',
        observed_at: '2026-12-02 14:51',
        how_many: 2,
        lat: 42.93,
        lng: -85.34,
        obs_valid: false,
        obs_reviewed: false
    }
];

const SNOW_GOOSE_NEARBY = [
    {
        species_code: 'snogoo',
        common_name: 'Snow Goose',
        scientific_name: 'Anser caerulescens',
        location_name: 'Myers Lake Park',
        observed_at: '2026-12-01 13:43',
        how_many: 1,
        lat: 43.13,
        lng: -85.51,
        obs_valid: true,
        obs_reviewed: true
    }
];

const BLACKBIRD_NEARBY = [
    {
        species_code: 'eurbla',
        common_name: 'Eurasian Blackbird',
        scientific_name: 'Turdus merula',
        location_name: 'Mill Meadow Reserve',
        location_id: 'L999001',
        checklist_id: 'S414118999',
        observed_at: '2026-12-02 09:15',
        how_many: 3,
        lat: 42.91,
        lng: -85.78,
        obs_valid: true,
        obs_reviewed: true
    }
];

const SPECIES_INFO: Record<string, { title: string; scientific_name: string; extract: string }> = {
    'Fox Sparrow (Red)': {
        title: 'Fox Sparrow (Red)',
        scientific_name: 'Passerella iliaca iliaca/zaboria',
        extract: 'The fox sparrow (Passerella iliaca) is a large American sparrow.'
    },
    'Red-headed Woodpecker': {
        title: 'Red-headed Woodpecker',
        scientific_name: 'Melanerpes erythrocephalus',
        extract: 'A medium-sized woodpecker with an entirely crimson head.'
    },
    'Snow Goose': {
        title: 'Snow Goose',
        scientific_name: 'Anser caerulescens',
        extract: 'A North American goose breeding in the Arctic tundra.'
    },
    'Eurasian Blackbird': {
        title: 'Eurasian Blackbird',
        scientific_name: 'Turdus merula',
        extract: 'A widespread garden thrush.'
    }
};

function buildVisitData() {
    const at = new Date(Date.now() - 25 * 60_000).toISOString();
    const start = new Date(Date.now() - 27 * 60_000).toISOString();
    const rep = {
        frigate_event: 'visit-blackbird-1',
        display_name: 'Eurasian Blackbird',
        category_name: 'Eurasian Blackbird',
        common_name: 'Eurasian Blackbird',
        scientific_name: 'Turdus merula',
        camera_name: 'birdcam',
        detection_time: at,
        score: 0.94,
        has_clip: false,
        manual_tagged: false,
        is_hidden: false
    };
    const hourly = Array.from({ length: 24 }, (_, hour) => (hour === 9 ? 1 : 0));
    return {
        rep,
        visits: {
            total: 1,
            gap_seconds: 60,
            visits: [
                {
                    visit_id: rep.frigate_event,
                    start_time: start,
                    end_time: at,
                    capture_count: 1,
                    best_score: rep.score,
                    needs_review: false,
                    audio_confirmed: false,
                    representative: rep,
                    latest: rep,
                    peak_capture: null
                }
            ]
        },
        summary: {
            audio_confirmations: 0,
            counted_birds: 1,
            counted_captures: 1,
            hourly_distribution: hourly,
            hourly_visits: hourly,
            latest_detection: rep,
            total_count: 1,
            visit_count: 1,
            capture_count: 1,
            species_count: 1,
            unknown_visit_count: 0,
            unresolved_count: 0,
            camera_visits: [{ camera: 'birdcam', visits: 1, last_seen: at }],
            top_species: [
                {
                    species: 'Eurasian Blackbird',
                    common_name: 'Eurasian Blackbird',
                    scientific_name: 'Turdus merula',
                    count: 1,
                    visit_count: 1,
                    latest_event: rep.frigate_event
                }
            ]
        }
    };
}

async function openDashboardWithNotable(page: Page, mode: 'owner' | 'guest'): Promise<URL[]> {
    const nearbyRequests: URL[] = [];
    const data = buildVisitData();
    const isGuest = mode === 'guest';

    // Keep every external tile, font and third-party asset offline.
    await page.route(/^https?:\/\/(?!127\.0\.0\.1)/, (route) => {
        const type = route.request().resourceType();
        if (type === 'stylesheet') return route.fulfill({ contentType: 'text/css', body: '' });
        if (type === 'image') return route.fulfill({ contentType: 'image/svg+xml', body: SNAPSHOT_SVG });
        return route.abort();
    });
    await page.route('**/health', (route) => route.fulfill({ json: { status: 'healthy' } }));
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        const url = new URL(route.request().url());
        const path = url.pathname;

        if (path === '/api/sse') return route.abort();
        if (path.endsWith('.jpg') || path.endsWith('/snapshot') || path.endsWith('/thumbnail')) {
            return route.fulfill({ contentType: 'image/svg+xml', body: SNAPSHOT_SVG });
        }
        if (path === '/api/auth/status') {
            return route.fulfill({ json: isGuest ? GUEST_STATUS : OWNER_STATUS });
        }
        if (path === '/api/settings') {
            if (isGuest) return route.fulfill({ status: 401, json: { detail: 'Authentication required' } });
            return route.fulfill({
                json: {
                    ...SHARED_EBIRD_STATUS,
                    ebird_default_days_back: 14,
                    classification_threshold: 0.6,
                    cameras: ['birdcam'],
                    media_cache_high_quality_event_snapshots: false,
                    clips_enabled: false,
                    beta_garden_animals: false
                }
            });
        }
        if (path === '/api/settings/public') {
            return route.fulfill({
                json: {
                    classification_threshold: 0.6,
                    ebird_default_days_back: 14,
                    clips_enabled: false,
                    recording_clip_enabled: false,
                    bird_counting_enabled: false
                }
            });
        }
        if (path === '/api/ebird/notable') {
            return route.fulfill({ json: { status: 'ok', results: NOTABLE_RESULTS } });
        }
        if (path === '/api/ebird/nearby') {
            nearbyRequests.push(url);
            const code = url.searchParams.get('species_code');
            const name = url.searchParams.get('species_name');
            if (code === 'foxsp1' || (!code && name === 'Fox Sparrow (Red)')) {
                return route.fulfill({
                    json: {
                        status: 'ok',
                        species_name: name,
                        species_code: 'foxspa',
                        warning: null,
                        results: FOX_SPARROW_NEARBY
                    }
                });
            }
            if (code === 'rehwoo') {
                return route.fulfill({
                    json: {
                        status: 'ok',
                        species_name: name,
                        species_code: 'rehwoo',
                        warning: null,
                        results: WOODPECKER_NEARBY
                    }
                });
            }
            if (!code && name === 'Snow Goose') {
                return route.fulfill({
                    json: {
                        status: 'ok',
                        species_name: name,
                        species_code: 'snogoo',
                        warning: null,
                        results: SNOW_GOOSE_NEARBY
                    }
                });
            }
            if (!code && name === 'Eurasian Blackbird') {
                return route.fulfill({
                    json: {
                        status: 'ok',
                        species_name: name,
                        species_code: 'eurbla',
                        warning: null,
                        results: BLACKBIRD_NEARBY
                    }
                });
            }
            return route.fulfill({
                json: { status: 'ok', species_name: name, species_code: code, warning: null, results: [] }
            });
        }

        const statsMatch = /^\/api\/species\/([^/]+)\/stats$/.exec(path);
        if (statsMatch) {
            const species = decodeURIComponent(statsMatch[1]);
            if (species === 'Eurasian Blackbird') {
                return route.fulfill({
                    json: {
                        species_name: 'Eurasian Blackbird',
                        scientific_name: 'Turdus merula',
                        common_name: 'Eurasian Blackbird',
                        total_sightings: 1,
                        first_seen: data.rep.detection_time,
                        last_seen: data.rep.detection_time,
                        cameras: [{ camera_name: 'birdcam', count: 1, percentage: 100 }],
                        hourly_distribution: Array(24).fill(0),
                        daily_distribution: Array(7).fill(0),
                        monthly_distribution: Array(12).fill(0),
                        avg_confidence: 0.94,
                        max_confidence: 0.94,
                        min_confidence: 0.94,
                        recent_sightings: [data.rep]
                    }
                });
            }
            return route.fulfill({ status: 404, json: { detail: 'Species not seen at feeder' } });
        }

        const infoMatch = /^\/api\/species\/([^/]+)\/info$/.exec(path);
        if (infoMatch) {
            const species = decodeURIComponent(infoMatch[1]);
            const entry = SPECIES_INFO[species] ?? {
                title: species,
                scientific_name: null,
                extract: null
            };
            return route.fulfill({
                json: {
                    title: entry.title,
                    scientific_name: entry.scientific_name,
                    source: 'Wikipedia',
                    summary_source: 'Wikipedia',
                    extract: entry.extract
                }
            });
        }

        if (/^\/api\/species\/[^/]+\/range$/.test(path)) {
            return route.fulfill({ json: { status: 'unavailable', message: 'Range map unavailable' } });
        }
        if (path === '/api/taxonomy/lineage') return route.fulfill({ json: { lineage: [] } });
        if (path === '/api/taxonomy/facts') return route.fulfill({ json: { scope: 'all', shared_days: null, facts: [] } });
        if (path.endsWith('/snapshot/candidates')) {
            return route.fulfill({ json: { candidates: [], birds: [], current_source: 'frigate_snapshot' } });
        }
        if (path.endsWith('/snapshot/status')) {
            return route.fulfill({ json: { available: true, high_quality_bird_crop_enabled: false, source: 'frigate_snapshot' } });
        }
        if (path.startsWith('/api/audio/context/') || path === '/api/audio/recent' || path.includes('/conversation')) {
            return route.fulfill({ json: [] });
        }

        const nowIso = new Date().toISOString();
        const responses: Record<string, unknown> = {
            '/api/status': {
                revision: 1,
                generated_at: nowIso,
                startup_instance_id: 'fixture',
                version: 'unknown',
                overall: { state: 'ok', cause: 'ready', subsystem: null },
                subsystems: [],
                jobs_summary: { running: 0, queued: 0, progress: null },
                jobs: { captured_at: nowIso, items: [], lanes: [] },
                analysis: { pending: 0, active: 0, circuit_open: false },
                model: { state: 'ok', cause: 'ready', revision: 'fixture' },
                connections: {
                    mqtt: { state: 'connected' },
                    frigate: { state: 'connected' }
                },
                cameras: null,
                telemetry: null,
                diagnostics_revision: 0,
                incident_revision: 'fixture',
                health_revision: 'fixture'
            },
            '/api/stats/daily-summary': data.summary,
            '/api/visits': data.visits,
            '/api/events': [data.rep],
            '/api/events/count': { count: 1 },
            '/api/events/review-queue': { items: [], total: 0, window_start: '', window_end: '' },
            '/api/leaderboard/species': { span: '24h', window_start: '', window_end: '', species: [], nearby_check: 'off' },
            '/api/audio/species': { span: '24h', window_start: '', window_end: '', species: [] },
            '/api/garden/visits': { visits: [], total: 0, capture_total: 0, limit: 24, offset: 0 },
            '/api/update-status': { update_available: false },
            '/api/classifier/status': { ready: true }
        };
        if (path in responses) return route.fulfill({ json: responses[path] });
        return route.fulfill({ json: {} });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.locator('[data-dashboard-notable-nearby]')).toContainText('Fox Sparrow (Red)', {
        timeout: 15_000
    });
    return nearbyRequests;
}

test('Dashboard Notable nearby passes foxsp1, names report taxa under a group heading, and never leaks a stale code to later cards (#1173)', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));

    const nearbyRequests = await openDashboardWithNotable(page, 'owner');
    const notable = page.locator('[data-dashboard-notable-nearby]');

    // 1. Open subspecies group report "Fox Sparrow (Red)" carrying official code foxsp1.
    await notable.getByRole('button', { name: /Fox Sparrow \(Red\)/ }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('#modal-title')).toHaveText('Fox Sparrow (Red)');

    const rows = dialog.locator('[data-ebird-nearby-row]');
    await expect(rows).toHaveCount(2, { timeout: 15_000 });
    await expect(rows.nth(0)).toContainText('Cascade Hills Country Club');
    await expect(rows.nth(0).locator('[data-ebird-report-taxon]')).toHaveText('Fox Sparrow (Red)');
    await expect(rows.nth(1)).toContainText('Millennium Park');
    // The species-level report is explicitly named as Fox Sparrow rather than posing as Fox Sparrow (Red).
    await expect(rows.nth(1).locator('[data-ebird-report-taxon]')).toHaveText('Fox Sparrow');
    await dialog.locator('.leaflet-marker-icon[title="Cascade Hills Country Club"]').dispatchEvent('click');
    const foxPopup = dialog.locator('.leaflet-popup-content', { hasText: 'Cascade Hills Country Club' });
    await expect(foxPopup).toHaveCount(1);
    await expect(foxPopup.locator('[data-ebird-report-taxon]')).toHaveText('Fox Sparrow (Red)');
    await expect(dialog.locator('[data-ebird-pending-note]')).toBeVisible();

    expect(nearbyRequests).toHaveLength(1);
    expect(nearbyRequests[0].searchParams.get('species_code')).toBe('foxsp1');
    expect(nearbyRequests[0].searchParams.get('species_name')).toBe('Fox Sparrow (Red)');

    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // 2. Successive open of another Notable nearby bird sends its own code (rehwoo), not stale foxsp1,
    //    and keeps single-species rows free of redundant taxon labels.
    await notable.getByRole('button', { name: /Red-headed Woodpecker/ }).click();
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('#modal-title')).toHaveText('Red-headed Woodpecker');
    await expect(dialog.locator('[data-ebird-nearby-row]')).toHaveCount(1, { timeout: 15_000 });
    await expect(dialog.locator('[data-ebird-nearby-row]').first()).toContainText('Lowell North Riverfront Park');
    await expect(dialog.locator('[data-ebird-report-taxon]')).toHaveCount(0);

    expect(nearbyRequests).toHaveLength(2);
    expect(nearbyRequests[1].searchParams.get('species_code')).toBe('rehwoo');
    expect(nearbyRequests[1].searchParams.get('species_name')).toBe('Red-headed Woodpecker');

    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // 3. A Notable nearby row with no species_code opens name-only and sends no stale code.
    await notable.getByRole('button', { name: /Snow Goose/ }).click();
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('#modal-title')).toHaveText('Snow Goose');
    await expect(dialog.locator('[data-ebird-nearby-row]')).toHaveCount(1, { timeout: 15_000 });
    await expect(dialog.locator('[data-ebird-nearby-row]').first()).toContainText('Myers Lake Park');
    await expect(dialog.locator('[data-ebird-report-taxon]')).toHaveCount(0);

    expect(nearbyRequests).toHaveLength(3);
    expect(nearbyRequests[2].searchParams.has('species_code')).toBe(false);
    expect(nearbyRequests[2].searchParams.get('species_name')).toBe('Snow Goose');

    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // 4. Opening a name-only species card from a Field Log visit record (via onViewSpecies) carries no stale code.
    await page.locator('[data-field-log-row] [data-field-log-action]').first().click();
    const recordDialog = page.locator('[data-detection-detail-modal]');
    await expect(recordDialog).toBeVisible({ timeout: 15_000 });
    await expect(recordDialog.locator('[data-detection-reference-sightings] [data-ebird-bird-count]').first()).toHaveText('3 birds');
    await expect(recordDialog.locator('[data-detection-reference-sightings] [data-ebird-checklist-link]').first()).toHaveAttribute(
        'href',
        'https://ebird.org/checklist/S414118999'
    );
    await recordDialog.locator('[data-detection-species-details]').click();

    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('#modal-title')).toHaveText('Eurasian Blackbird');
    await expect(dialog.locator('[data-ebird-nearby-row]')).toHaveCount(1, { timeout: 15_000 });
    await expect(dialog.locator('[data-ebird-nearby-row]').first()).toContainText('Mill Meadow Reserve');

    // DetectionModal's reference section + SpeciesDetailModal both read /api/ebird/nearby without species_code.
    const blackbirdReads = nearbyRequests.slice(3);
    expect(blackbirdReads.length).toBeGreaterThanOrEqual(1);
    for (const read of blackbirdReads) {
        expect(read.searchParams.has('species_code')).toBe(false);
        expect(read.searchParams.get('species_name')).toBe('Eurasian Blackbird');
    }

    expect(pageErrors).toEqual([]);
});

test('Guest Dashboard Notable nearby opens Fox Sparrow (Red) with foxsp1 and no coordinate overrides, then opens a name-only card cleanly (#1173)', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));

    const nearbyRequests = await openDashboardWithNotable(page, 'guest');
    const notable = page.locator('[data-dashboard-notable-nearby]');

    await notable.getByRole('button', { name: /Fox Sparrow \(Red\)/ }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('#modal-title')).toHaveText('Fox Sparrow (Red)');

    const rows = dialog.locator('[data-ebird-nearby-row]');
    await expect(rows).toHaveCount(2, { timeout: 15_000 });
    await expect(rows.nth(0).locator('[data-ebird-report-taxon]')).toHaveText('Fox Sparrow (Red)');
    await expect(rows.nth(1).locator('[data-ebird-report-taxon]')).toHaveText('Fox Sparrow');
    await expect(dialog.locator('[data-ebird-pending-note]')).toBeVisible();

    expect(nearbyRequests).toHaveLength(1);
    expect(nearbyRequests[0].searchParams.get('species_code')).toBe('foxsp1');
    expect(nearbyRequests[0].searchParams.has('lat')).toBe(false);
    expect(nearbyRequests[0].searchParams.has('lng')).toBe(false);

    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // Follow up with the code-less Notable nearby card to prove no stale foxsp1 survives for guests either.
    await notable.getByRole('button', { name: /Snow Goose/ }).click();
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('#modal-title')).toHaveText('Snow Goose');
    await expect(dialog.locator('[data-ebird-nearby-row]')).toHaveCount(1, { timeout: 15_000 });
    await expect(dialog.locator('[data-ebird-nearby-row]').first()).toContainText('Myers Lake Park');

    expect(nearbyRequests).toHaveLength(2);
    expect(nearbyRequests[1].searchParams.has('species_code')).toBe(false);
    expect(nearbyRequests[1].searchParams.get('species_name')).toBe('Snow Goose');

    expect(pageErrors).toEqual([]);
});

test('Multi-checklist Notable nearby bird shows bird counts, expandable checklists, direct eBird links, map popup links, and all places (#1173)', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));

    await openDashboardWithNotable(page, 'owner');

    // Override the two eBird endpoints with a realistic multi-checklist, 8-place Snow Goose payload.
    const notableSnowGeese = [
        {
            species_code: 'snogoo',
            common_name: 'Snow Goose',
            scientific_name: 'Anser caerulescens',
            location_name: 'Muskegon Wastewater System',
            location_id: 'L100',
            checklist_id: 'S414118369',
            observed_at: '2026-12-03 14:15',
            how_many: null,
            lat: 43.23,
            lng: -86.06,
            obs_valid: true,
            obs_reviewed: true,
            thumbnail_url: null
        },
        {
            species_code: 'snogoo',
            common_name: 'Snow Goose',
            scientific_name: 'Anser caerulescens',
            location_name: 'Muskegon Wastewater System',
            location_id: 'L100',
            checklist_id: 'S414118310',
            observed_at: '2026-12-03 10:00',
            how_many: 5,
            lat: 43.23,
            lng: -86.06,
            obs_valid: false,
            obs_reviewed: false,
            thumbnail_url: null
        },
        {
            species_code: 'snogoo',
            common_name: 'Snow Goose',
            scientific_name: 'Anser caerulescens',
            location_name: 'Muskegon Wastewater System',
            location_id: 'L100',
            checklist_id: 'S414118201',
            observed_at: '2026-12-02 16:40',
            how_many: 1,
            lat: 43.23,
            lng: -86.06,
            obs_valid: true,
            obs_reviewed: true,
            thumbnail_url: null
        },
        ...['Myers Lake Park', 'Millennium Park', 'Grand Ravines', 'Reeds Lake', 'Aman Park', 'Riverside Park'].map((place, index) => ({
            species_code: 'snogoo',
            common_name: 'Snow Goose',
            scientific_name: 'Anser caerulescens',
            location_name: place,
            location_id: `L20${index}`,
            checklist_id: `S41411000${index}`,
            observed_at: `2026-12-01 1${6 - index}:00`,
            how_many: index === 0 ? 1 : index + 2,
            lat: 42.9 + index * 0.03,
            lng: -85.7 + index * 0.02,
            obs_valid: true,
            obs_reviewed: true,
            thumbnail_url: null
        }))
    ];
    const nearbySnowGeese = [
        notableSnowGeese[0],
        {
            species_code: 'snogoo',
            common_name: 'Snow Goose',
            scientific_name: 'Anser caerulescens',
            location_name: 'Spring Lake',
            location_id: 'L300',
            checklist_id: 'S414100001',
            observed_at: '2026-11-30 09:00',
            how_many: 2,
            lat: 43.08,
            lng: -86.19,
            obs_valid: true,
            obs_reviewed: true
        }
    ];

    await page.route('**/api/ebird/notable*', (route) => route.fulfill({ json: { status: 'ok', results: notableSnowGeese } }));
    await page.route('**/api/ebird/nearby*', (route) => route.fulfill({
        json: { status: 'ok', species_name: 'Snow Goose', species_code: 'snogoo', warning: null, results: nearbySnowGeese }
    }));

    await page.reload();
    const notable = page.locator('[data-dashboard-notable-nearby]');
    await expect(notable).toContainText('9 reports', { timeout: 15_000 });
    await expect(notable).toContainText('7 places');

    await notable.getByRole('button', { name: /Snow Goose/ }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible({ timeout: 15_000 });

    // 9 notable + 1 additional nearby place = 10 reports across 8 places, with 6 places shown initially.
    await expect(dialog.locator('[data-ebird-nearby-summary]')).toContainText('10 reports · 9 notable · 8 places');
    const rows = dialog.locator('[data-ebird-nearby-row]');
    await expect(rows).toHaveCount(6, { timeout: 15_000 });

    // Bird counts read honestly: "Present" for null how_many, "1 bird" for 1, never "x1".
    await expect(rows.nth(0).locator('[data-ebird-bird-count]').first()).toHaveText('Present');
    await expect(rows.nth(1).locator('[data-ebird-bird-count]').first()).toHaveText('1 bird');
    await expect(rows.nth(1).locator('[data-ebird-checklist-link]')).toHaveAttribute('href', 'https://ebird.org/checklist/S414110000');
    await expect(rows.nth(1).locator('[data-ebird-checklist-link]')).toHaveAttribute('target', '_blank');
    await expect(rows.nth(1).locator('[data-ebird-checklist-link]')).toHaveAttribute('rel', 'noopener noreferrer');

    // Expand Muskegon Wastewater System to inspect all 3 individual checklists and their links.
    const toggle = rows.nth(0).locator('[data-ebird-location-toggle]');
    await expect(toggle).toContainText('3 checklists');
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');

    const checklistLinks = rows.nth(0).locator('[data-ebird-location-checklists] [data-ebird-checklist-link]');
    await expect(checklistLinks).toHaveCount(3);
    await expect(checklistLinks.nth(0)).toHaveAttribute('href', 'https://ebird.org/checklist/S414118369');
    await expect(checklistLinks.nth(1)).toHaveAttribute('href', 'https://ebird.org/checklist/S414118310');
    await expect(checklistLinks.nth(2)).toHaveAttribute('href', 'https://ebird.org/checklist/S414118201');
    await expect(rows.nth(0).locator('[data-ebird-location-checklists]')).toContainText('5 birds');
    await expect(rows.nth(0).locator('[data-ebird-location-checklists]')).toContainText('1 bird');
    // Expanding revealed the pending checklist S414118310, so the pending note appears.
    await expect(dialog.locator('[data-ebird-pending-note]')).toBeVisible();

    // Map popup shows bird count, checklist count, and a safe clickable eBird checklist link.
    await dialog.locator('.leaflet-marker-icon[title="Muskegon Wastewater System"]').dispatchEvent('click');
    const popup = dialog.locator('.leaflet-popup-content', { hasText: 'Muskegon Wastewater System' });
    await expect(popup).toHaveCount(1);
    await expect(popup).toContainText('Present');
    await expect(popup).toContainText('3 checklists');
    await expect(popup.locator('a')).toHaveAttribute('href', 'https://ebird.org/checklist/S414118369');
    await expect(popup.locator('a')).toHaveAttribute('target', '_blank');

    // Reveal the remaining 2 places beyond the initial 6 via keyboard and verify visible focus handoff.
    const showAll = dialog.locator('[data-ebird-show-all-locations]');
    await expect(showAll).toHaveAttribute('aria-expanded', 'false');
    await expect(showAll).toHaveText('Show all 8 places');
    await showAll.focus();
    await page.keyboard.press('Enter');
    await expect(showAll).toHaveAttribute('aria-expanded', 'true');
    await expect(rows).toHaveCount(8);
    await expect(rows.nth(6)).toBeFocused();
    const revealedFocus = await rows.nth(6).evaluate((el) => ({
        focusVisible: el.matches(':focus-visible'),
        boxShadow: getComputedStyle(el).boxShadow
    }));
    expect(revealedFocus.focusVisible).toBe(true);
    expect(revealedFocus.boxShadow).not.toBe('none');
    await expect(rows.nth(7)).toContainText('Spring Lake');
    await expect(showAll).toHaveText('Show fewer places');

    expect(pageErrors).toEqual([]);
});

test('Shared checklist with two taxa expands cleanly, fresh nearby review flags win, and rarity-only config still shows Notable reports (#1173)', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));

    await openDashboardWithNotable(page, 'owner');

    // 1. Two taxa reported on the exact same checklist S500 at one location, with Notable carrying stale pending flags
    //    while fresh /nearby carries confirmed flags.
    const sharedChecklistNotable = [
        {
            species_code: 'foxsp1',
            common_name: 'Fox Sparrow (Red)',
            scientific_name: 'Passerella iliaca',
            location_name: 'Cascade Hills Country Club',
            location_id: 'L500',
            checklist_id: 'S500',
            observed_at: '2026-12-03 10:00',
            how_many: 2,
            lat: 42.948,
            lng: -85.578,
            obs_valid: false,
            obs_reviewed: false,
            thumbnail_url: null
        },
        {
            species_code: 'foxspa',
            common_name: 'Fox Sparrow',
            scientific_name: 'Passerella iliaca',
            location_name: 'Cascade Hills Country Club',
            location_id: 'L500',
            checklist_id: 'S500',
            observed_at: '2026-12-03 10:00',
            how_many: 1,
            lat: 42.948,
            lng: -85.578,
            obs_valid: false,
            obs_reviewed: false,
            thumbnail_url: null
        }
    ];
    const sharedChecklistFreshNearby = sharedChecklistNotable.map((obs) => ({
        ...obs,
        obs_valid: true,
        obs_reviewed: true
    }));

    await page.route('**/api/ebird/notable*', (route) => route.fulfill({ json: { status: 'ok', results: sharedChecklistNotable } }));
    await page.route('**/api/ebird/nearby*', (route) => route.fulfill({
        json: { status: 'ok', species_name: 'Fox Sparrow (Red)', species_code: 'foxspa', warning: null, results: sharedChecklistFreshNearby }
    }));

    await page.reload();
    const notable = page.locator('[data-dashboard-notable-nearby]');
    await expect(notable).toContainText('Fox Sparrow (Red)', { timeout: 15_000 });
    await notable.getByRole('button', { name: /Fox Sparrow \(Red\)/ }).click();

    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    const row = dialog.locator('[data-ebird-nearby-row]').first();
    // Both taxa share one checklist S500, so label says "2 reports" (never "2 checklists") and expands with zero crash.
    const toggle = row.locator('[data-ebird-location-toggle]');
    await expect(toggle).toContainText('2 reports');
    await toggle.click();
    await expect(row.locator('[data-ebird-location-checklists] [data-ebird-report-taxon]')).toHaveText([
        'Fox Sparrow (Red)',
        'Fox Sparrow'
    ]);
    // Fresh /nearby confirmed flags override the older Notable pending flags, so no pending note appears.
    await expect(dialog.locator('[data-ebird-pending-note]')).toHaveCount(0);

    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // 2. When eBird is enabled only for rarity (sightings disabled), opening a Notable bird still shows the Notable reports.
    let rarityOnlyNearbyCalls = 0;
    await page.route('**/api/auth/status', (route) => route.fulfill({
        json: { ...OWNER_STATUS, enrichment_sightings_source: 'disabled', enrichment_rarity_source: 'ebird' }
    }));
    await page.route('**/api/settings', (route) => route.fulfill({
        json: {
            ...SHARED_EBIRD_STATUS,
            enrichment_sightings_source: 'disabled',
            enrichment_rarity_source: 'ebird',
            ebird_default_days_back: 14,
            classification_threshold: 0.6,
            cameras: ['birdcam'],
            media_cache_high_quality_event_snapshots: false,
            clips_enabled: false,
            beta_garden_animals: false
        }
    }));
    await page.route('**/api/ebird/nearby*', (route) => {
        rarityOnlyNearbyCalls += 1;
        return route.fulfill({ json: { status: 'ok', results: [] } });
    });

    await page.reload();
    await expect(notable).toContainText('Fox Sparrow (Red)', { timeout: 15_000 });
    await notable.getByRole('button', { name: /Fox Sparrow \(Red\)/ }).click();
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog).toContainText('eBird · Notable nearby');
    await expect(dialog.locator('[data-ebird-nearby-row]')).toHaveCount(1);
    await expect(dialog.locator('[data-ebird-nearby-row]').first()).toContainText('Cascade Hills Country Club');
    expect(rarityOnlyNearbyCalls).toBe(0);

    expect(pageErrors).toEqual([]);
});

test('Unnamed places keep Dashboard and modal counts aligned, warnings match listed rows, and map popups tag report taxa (#1173)', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));

    await openDashboardWithNotable(page, 'owner');

    // 1. Two places where the second has a valid location_id and no name, plus two ID-less reports at the first place.
    const notableMissingMeta = [
        {
            species_code: 'snogoo',
            common_name: 'Snow Goose',
            scientific_name: 'Anser caerulescens',
            location_name: 'Myers Lake Park',
            location_id: 'L100',
            checklist_id: null,
            observed_at: '2026-12-03 14:15',
            how_many: 1,
            lat: 43.13,
            lng: -85.51,
            obs_valid: true,
            obs_reviewed: true,
            thumbnail_url: null
        },
        {
            species_code: 'snogoo',
            common_name: 'Snow Goose',
            scientific_name: 'Anser caerulescens',
            location_name: 'Myers Lake Park',
            location_id: 'L100',
            checklist_id: null,
            observed_at: '2026-12-03 12:00',
            how_many: 2,
            lat: 43.13,
            lng: -85.51,
            obs_valid: true,
            obs_reviewed: true,
            thumbnail_url: null
        },
        {
            species_code: 'snogoo',
            common_name: 'Snow Goose',
            scientific_name: 'Anser caerulescens',
            location_name: null,
            location_id: 'L200',
            checklist_id: 'S414118900',
            observed_at: '2026-12-02 10:00',
            how_many: 1,
            lat: 43.2,
            lng: -85.6,
            obs_valid: true,
            obs_reviewed: true,
            thumbnail_url: null
        }
    ];

    await page.route('**/api/ebird/notable*', (route) => route.fulfill({ json: { status: 'ok', results: notableMissingMeta } }));
    await page.route('**/api/ebird/nearby*', (route) => {
        const url = new URL(route.request().url());
        const name = url.searchParams.get('species_name');
        if (name === 'Snow Goose') {
            return route.fulfill({
                json: {
                    status: 'ok',
                    species_name: 'Snow Goose',
                    species_code: null,
                    warning: 'Species code not found for provided name(s); returning general nearby sightings',
                    results: [
                        {
                            species_code: 'mallar3',
                            common_name: 'Mallard',
                            scientific_name: 'Anas platyrhynchos',
                            location_name: 'Unrelated Pond',
                            location_id: 'L999',
                            checklist_id: 'S999',
                            observed_at: '2026-12-03 16:00',
                            how_many: 4,
                            lat: 43.0,
                            lng: -85.0,
                            obs_valid: true,
                            obs_reviewed: true
                        }
                    ]
                }
            });
        }
        return route.fulfill({
            json: {
                status: 'ok',
                species_name: name,
                species_code: null,
                warning: 'Species code not found for provided name(s); returning general nearby sightings',
                results: []
            }
        });
    });

    await page.reload();
    const notable = page.locator('[data-dashboard-notable-nearby]');
    await expect(notable).toContainText('3 reports', { timeout: 15_000 });
    // Second place has location_id L200 and no name, so Dashboard counts both places just like the modal.
    await expect(notable).toContainText('2 places');

    await notable.getByRole('button', { name: /Snow Goose/ }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('[data-ebird-nearby-summary]')).toContainText('3 reports · 3 notable · 2 places');

    // Modal warning matches what is listed (Notable reports only), never claiming general sightings are returned.
    const notice = dialog.locator('[data-ebird-nearby-notice]');
    await expect(notice).toBeVisible();
    await expect(notice).toContainText('Could not match this species on eBird; showing Notable nearby reports only.');
    await expect(notice).not.toContainText('returning general nearby sightings');
    await expect(dialog.locator('[data-ebird-nearby-list]')).not.toContainText('Unrelated Pond');

    // Two ID-less reports at Myers Lake Park are labelled "2 reports", never "2 checklists".
    const firstRow = dialog.locator('[data-ebird-nearby-row]').first();
    await expect(firstRow.locator('[data-ebird-location-toggle]')).toContainText('2 reports');

    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // 2. On the bird record, a fallback warning with zero rows is still shown instead of hidden.
    await page.locator('[data-field-log-row] [data-field-log-action]').first().click();
    const recordDialog = page.locator('[data-detection-detail-modal]');
    await expect(recordDialog).toBeVisible({ timeout: 15_000 });
    await expect(recordDialog.locator('[data-detection-reference-sightings] [data-ebird-warning]')).toContainText(
        'Species code not found for provided name(s); returning general nearby sightings'
    );
    await expect(recordDialog.locator('[data-detection-reference-sightings]')).toContainText('No recent sightings nearby.');

    await page.keyboard.press('Escape');
    await expect(recordDialog).toHaveCount(0);

    // 3. On the bird record, when general fallback returns rows, the map popup tags its taxon with data-ebird-report-taxon
    //    and keyboard expansion of >5 places focuses the newly revealed row with a visible focus ring.
    await page.route('**/api/ebird/nearby*', (route) => route.fulfill({
        json: {
            status: 'ok',
            species_name: 'Eurasian Blackbird',
            species_code: null,
            warning: 'Species code not found for provided name(s); returning general nearby sightings',
            results: [
                {
                    species_code: 'foxsp1',
                    common_name: 'Fox Sparrow (Red)',
                    scientific_name: 'Passerella iliaca',
                    location_name: 'Cascade Hills Country Club',
                    location_id: 'L501',
                    checklist_id: 'S414118501',
                    observed_at: '2026-12-03 15:00',
                    how_many: 2,
                    lat: 42.948,
                    lng: -85.578,
                    obs_valid: true,
                    obs_reviewed: true
                },
                ...['Place Two', 'Place Three', 'Place Four', 'Place Five', 'Place Six'].map((place, index) => ({
                    species_code: 'foxspa',
                    common_name: 'Fox Sparrow',
                    scientific_name: 'Passerella iliaca',
                    location_name: place,
                    location_id: `L51${index}`,
                    checklist_id: `S41411860${index}`,
                    observed_at: `2026-12-02 1${5 - index}:00`,
                    how_many: 1,
                    lat: 42.95 + index * 0.01,
                    lng: -85.58 - index * 0.01,
                    obs_valid: true,
                    obs_reviewed: true
                }))
            ]
        }
    }));

    await page.locator('[data-field-log-row] [data-field-log-action]').first().click();
    await expect(recordDialog).toBeVisible({ timeout: 15_000 });
    await expect(recordDialog.locator('[data-detection-reference-sightings] [data-ebird-report-taxon]').first()).toHaveText('Fox Sparrow (Red)');
    await recordDialog.locator('[data-detection-reference-sightings] .leaflet-marker-icon[title="Cascade Hills Country Club"]').dispatchEvent('click');
    const recordPopup = recordDialog.locator('[data-detection-reference-sightings] .leaflet-popup-content', { hasText: 'Cascade Hills Country Club' });
    await expect(recordPopup).toHaveCount(1);
    await expect(recordPopup.locator('[data-ebird-report-taxon]')).toHaveText('Fox Sparrow (Red)');

    const recordShowAll = recordDialog.locator('[data-detection-reference-sightings] [data-ebird-show-all-locations]');
    await recordShowAll.focus();
    await page.keyboard.press('Enter');
    const revealedRecordRow = recordDialog.locator('[data-detection-reference-sightings] > ul > li').nth(5);
    await expect(revealedRecordRow).toBeFocused();
    const recordFocus = await revealedRecordRow.evaluate((el) => ({
        focusVisible: el.matches(':focus-visible'),
        boxShadow: getComputedStyle(el).boxShadow
    }));
    expect(recordFocus.focusVisible).toBe(true);
    expect(recordFocus.boxShadow).not.toBe('none');

    expect(pageErrors).toEqual([]);
});

test('late range and seasonality responses cannot replace the current species in an open card', async ({ page }) => {
    await openDashboardWithNotable(page, 'owner');
    await page.route('**/api/settings', (route) => route.fulfill({
        json: { ...SHARED_EBIRD_STATUS, enrichment_seasonality_source: 'inaturalist' }
    }));
    await page.route(/\/api\/species\/[^/]+\/info(?:\?|$)/, (route) => {
        const species = decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3]);
        return route.fulfill({ json: { title: species, taxa_id: species === 'Snow Goose' ? 2 : 1 } });
    });

    const releasePrevious = Promise.withResolvers<void>();
    const previousRange = Promise.withResolvers<void>();
    const previousSeasonality = Promise.withResolvers<void>();
    await page.route(/\/api\/species\/[^/]+\/range(?:\?|$)/, async (route) => {
        const previous = !route.request().url().includes('Snow%20Goose');
        if (previous) {
            previousRange.resolve();
            await releasePrevious.promise;
        }
        await route.fulfill({ json: { status: 'unavailable', message: previous ? 'Fox Sparrow range' : 'Snow Goose range' } });
    });
    await page.route('**/api/inaturalist/seasonality?*', async (route) => {
        const previous = new URL(route.request().url()).searchParams.get('taxon_id') === '1';
        if (previous) {
            previousSeasonality.resolve();
            await releasePrevious.promise;
        }
        await route.fulfill({ json: { local: previous, month_counts: Array(12).fill(previous ? 1 : 2), total_observations: previous ? 12 : 24 } });
    });

    await page.reload();
    const notable = page.locator('[data-dashboard-notable-nearby]');
    await notable.getByRole('button', { name: /Fox Sparrow \(Red\)/ }).click();
    await Promise.all([previousRange.promise, previousSeasonality.promise]);

    const dialog = page.getByRole('dialog');
    // Change the Dashboard selection without dismissing or remounting the open card.
    await notable.getByRole('button', { name: /Snow Goose/ }).evaluate((button: HTMLButtonElement) => button.click());
    await expect(dialog.getByText('Snow Goose range')).toBeVisible();
    const globalSeasonality = dialog.getByRole('heading', { name: 'Global seasonality', exact: true });
    await expect(globalSeasonality).toBeVisible();

    const oldResponses = Promise.all([
        page.waitForResponse((response) => response.url().includes('Fox%20Sparrow') && response.url().includes('/range')),
        page.waitForResponse((response) => response.url().includes('/seasonality?taxon_id=1'))
    ]);
    releasePrevious.resolve();
    for (const response of await oldResponses) await response.finished();
    await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));

    await expect.soft(dialog.getByText('Snow Goose range')).toBeVisible();
    await expect.soft(globalSeasonality).toBeVisible();
});

test('Species card marks notable reports in list, expanded checklists, map popups, and summary, while unknown status claims nothing (#1173)', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));

    await openDashboardWithNotable(page, 'owner');

    const swampNotable = [
        {
            species_code: 'swaspa',
            common_name: 'Swamp Sparrow',
            scientific_name: 'Melospiza georgiana',
            location_name: 'Muskegon State Game Area',
            location_id: 'L701',
            checklist_id: 'S701001',
            observed_at: '2026-12-03 15:00',
            how_many: 1,
            lat: 43.26,
            lng: -86.11,
            obs_valid: false,
            obs_reviewed: false,
            thumbnail_url: null
        },
        {
            species_code: 'swaspa',
            common_name: 'Swamp Sparrow',
            scientific_name: 'Melospiza georgiana',
            location_name: 'Myers Lake Park',
            location_id: 'L702',
            checklist_id: 'S702002',
            observed_at: '2026-12-02 09:00',
            how_many: 2,
            lat: 43.13,
            lng: -85.49,
            obs_valid: true,
            obs_reviewed: true,
            thumbnail_url: null
        }
    ];

    const swampNearby = [
        // Fresh version of notable S701001 with confirmed flags.
        {
            ...swampNotable[0],
            obs_valid: true,
            obs_reviewed: true
        },
        // Newer ordinary checklist at Myers Lake Park above older notable S702002.
        {
            species_code: 'swaspa',
            common_name: 'Swamp Sparrow',
            scientific_name: 'Melospiza georgiana',
            location_name: 'Myers Lake Park',
            location_id: 'L702',
            checklist_id: 'S702001',
            observed_at: '2026-12-03 12:00',
            how_many: 1,
            lat: 43.13,
            lng: -85.49,
            obs_valid: true,
            obs_reviewed: true
        },
        {
            species_code: 'swaspa',
            common_name: 'Swamp Sparrow',
            scientific_name: 'Melospiza georgiana',
            location_name: 'Millennium Park',
            location_id: 'L703',
            checklist_id: 'S703001',
            observed_at: '2026-12-02 14:00',
            how_many: 3,
            lat: 42.94,
            lng: -85.74,
            obs_valid: true,
            obs_reviewed: true
        },
        {
            species_code: 'swaspa',
            common_name: 'Swamp Sparrow',
            scientific_name: 'Melospiza georgiana',
            location_name: 'Grand Ravines',
            location_id: 'L704',
            checklist_id: 'S704001',
            observed_at: '2026-12-01 11:00',
            how_many: 1,
            lat: 42.99,
            lng: -85.85,
            obs_valid: true,
            obs_reviewed: true
        },
        {
            species_code: 'swaspa',
            common_name: 'Swamp Sparrow',
            scientific_name: 'Melospiza georgiana',
            location_name: 'Reeds Lake',
            location_id: 'L705',
            checklist_id: 'S705001',
            observed_at: '2026-11-30 08:30',
            how_many: 2,
            lat: 42.95,
            lng: -85.61,
            obs_valid: true,
            obs_reviewed: true
        }
    ];

    await page.route('**/api/ebird/notable*', (route) => route.fulfill({ json: { status: 'ok', results: swampNotable } }));
    await page.route('**/api/ebird/nearby*', (route) => {
        const url = new URL(route.request().url());
        const name = url.searchParams.get('species_name');
        if (name === 'Eurasian Blackbird') {
            return route.fulfill({
                json: { status: 'ok', species_name: name, species_code: 'eurbla', warning: null, results: BLACKBIRD_NEARBY }
            });
        }
        return route.fulfill({
            json: { status: 'ok', species_name: 'Swamp Sparrow', species_code: 'swaspa', warning: null, results: swampNearby }
        });
    });

    await page.reload();
    const notable = page.locator('[data-dashboard-notable-nearby]');
    await expect(notable).toContainText('Swamp Sparrow', { timeout: 15_000 });
    await expect(notable).toContainText('2 reports');
    await expect(notable).toContainText('2 places');

    await notable.getByRole('button', { name: /Swamp Sparrow/ }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible({ timeout: 15_000 });

    // Summary names total reports, notable count matching Dashboard ("2 reports" -> "2 notable"), and places.
    await expect(dialog.locator('[data-ebird-nearby-summary]')).toContainText('6 reports · 2 notable · 5 places');

    const rows = dialog.locator('[data-ebird-nearby-row]');
    await expect(rows).toHaveCount(5, { timeout: 15_000 });

    // 1. Single notable place shows the Notable chip.
    await expect(rows.nth(0)).toContainText('Muskegon State Game Area');
    await expect(rows.nth(0).locator('[data-ebird-notable]')).toHaveCount(1);
    await expect(rows.nth(0).locator('[data-ebird-notable]')).toHaveText('Notable');

    // 2. Multi-checklist place where latest is ordinary and older is notable surfaces "1 notable" beside the toggle
    //    without mislabelling the latest timestamp, and marks only the notable entry when expanded.
    await expect(rows.nth(1)).toContainText('Myers Lake Park');
    await expect(rows.nth(1).locator('[data-ebird-notable]')).toHaveCount(1);
    await expect(rows.nth(1).locator('[data-ebird-notable]')).toHaveText('1 notable');
    await rows.nth(1).locator('[data-ebird-location-toggle]').click();
    const expandedEntries = rows.nth(1).locator('[data-ebird-location-checklists] > li');
    await expect(expandedEntries).toHaveCount(2);
    await expect(expandedEntries.nth(0).locator('[data-ebird-notable]')).toHaveCount(0);
    await expect(expandedEntries.nth(1).locator('[data-ebird-notable]')).toHaveText('Notable');

    // 3. Non-notable places carry no Notable chip.
    for (const index of [2, 3, 4]) {
        await expect(rows.nth(index).locator('[data-ebird-notable]')).toHaveCount(0);
    }

    // 4. Map popups mark notable places and leave ordinary places unmarked.
    await dialog.locator('.leaflet-marker-icon[title="Muskegon State Game Area"]').dispatchEvent('click');
    const notablePopup = dialog.locator('.leaflet-popup-content', { hasText: 'Muskegon State Game Area' });
    await expect(notablePopup.locator('[data-ebird-notable]')).toHaveText('Notable');

    await dialog.locator('.leaflet-marker-icon[title="Myers Lake Park"]').dispatchEvent('click');
    const mixedPopup = dialog.locator('.leaflet-popup-content', { hasText: 'Myers Lake Park' });
    await expect(mixedPopup.locator('[data-ebird-notable]')).toHaveText('1 notable');

    await dialog.locator('.leaflet-marker-icon[title="Millennium Park"]').dispatchEvent('click');
    const regularPopup = dialog.locator('.leaflet-popup-content', { hasText: 'Millennium Park' });
    await expect(regularPopup.locator('[data-ebird-notable]')).toHaveCount(0);
    await expect(regularPopup).not.toContainText('Notable');

    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // 5. Opening a species card NOT from Notable nearby (from Field Log -> record -> species details)
    //    has unknown notable status, so neither the record nor the card claims notable.
    await page.locator('[data-field-log-row] [data-field-log-action]').first().click();
    const recordDialog = page.locator('[data-detection-detail-modal]');
    await expect(recordDialog).toBeVisible({ timeout: 15_000 });
    await expect(recordDialog.locator('[data-detection-reference-sightings] [data-ebird-notable]')).toHaveCount(0);
    await expect(recordDialog.locator('[data-detection-reference-sightings] [data-ebird-nearby-summary]')).not.toContainText('notable');
    await recordDialog.locator('[data-detection-species-details]').click();

    await expect(dialog).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('#modal-title')).toHaveText('Eurasian Blackbird');
    await expect(dialog.locator('[data-ebird-nearby-row]')).toHaveCount(1, { timeout: 15_000 });
    await expect(dialog.locator('[data-ebird-nearby-summary]')).toContainText('1 report · 1 place');
    await expect(dialog.locator('[data-ebird-nearby-summary]')).not.toContainText('notable');
    await expect(dialog.locator('[data-ebird-notable]')).toHaveCount(0);

    await dialog.locator('.leaflet-marker-icon[title="Mill Meadow Reserve"]').dispatchEvent('click');
    const unknownPopup = dialog.locator('.leaflet-popup-content', { hasText: 'Mill Meadow Reserve' });
    await expect(unknownPopup.locator('[data-ebird-notable]')).toHaveCount(0);
    await expect(unknownPopup).not.toContainText('Notable');

    expect(pageErrors).toEqual([]);
});
