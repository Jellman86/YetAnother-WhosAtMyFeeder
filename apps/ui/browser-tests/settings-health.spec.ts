import { expect, test, type Page } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';

// Health is a page of its own under Manage, at /system-health (the backend answers /health). Its
// verdict and its list of open problems come from one reading of what is measured now, so the two
// always agree, and nothing recorded earlier is listed beside them.

async function openHealth(page: Page, healthReading: unknown): Promise<void> {
    await replayFeeder(page, 'light', { '/api/diagnostics/health': healthReading });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/system-health');
    await expect(page.getByRole('heading', { level: 1, name: 'Health' })).toBeVisible({ timeout: 15_000 });
}

test('Health is a page under Manage, reached from the sidebar and from its old Settings address', async ({ page }) => {
    await replayFeeder(page, 'light');
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/settings/health');
    await expect.poll(() => new URL(page.url()).pathname).toBe('/system-health');
    await expect(page.getByRole('heading', { level: 1, name: 'Health' })).toBeVisible({ timeout: 15_000 });
    await expect(page.locator('[data-health-timeline]')).toBeVisible();
    await expect(page.locator('[data-settings-navigation]')).toHaveCount(0);
    await page.locator('#app-sidebar').getByRole('button', { name: 'Settings', exact: true }).click();
    await expect(page.locator('[data-settings-navigation]').getByRole('link', { name: 'Health' })).toHaveCount(0);
    await page.locator('#app-sidebar').getByRole('button', { name: 'Health', exact: true }).click();
    await expect.poll(() => new URL(page.url()).pathname).toBe('/system-health');
});


type Problem = { id: string; component: string; severity: 'warning' | 'error'; title: string; summary: string; action_hint?: string | null };

function reading(connections: Record<string, unknown>, measured: Problem[] = []) {
    return {
        generated_at: '2026-11-13T18:20:00Z',
        // Everything inside the app reports fine unless a case says otherwise.
        health: { status: 'ok', mqtt: { pressure_level: 'normal', in_flight: 0, in_flight_capacity: 200 }, event_pipeline: { status: 'ok' } } as Record<string, unknown>,
        connections,
        measured_problems: measured
    };
}

const CONNECTED = {
    mqtt: { state: 'connected', server: 'mqtt', port: 1883, connected_since: '2026-11-13T17:00:00Z' },
    frigate: { state: 'reachable', url: 'http://frigate:5000', checked_at: '2026-11-13T18:19:00Z', availability: 'online' },
    generated_at: '2026-11-13T18:20:00Z'
};

test('Health never reads healthy while the broker and Frigate are down, and lists each once as an open problem', async ({ page }) => {
    await openHealth(page, reading({
        mqtt: { state: 'disconnected', server: 'mqtt.invalid', port: 1883, last_attempt_at: '2026-11-13T18:18:00Z', last_error: '[Errno -2] Name or service not known', last_error_cause: 'host_not_found' },
        frigate: { state: 'unreachable', url: 'http://frigate.invalid:5000', checked_at: '2026-11-13T18:19:00Z', last_failure: 'connection', availability: 'unknown' },
        generated_at: '2026-11-13T18:20:00Z'
    }, [
        // The server measures the same two failures; they are worded once, from the connections.
        { id: 'mqtt_disconnected', component: 'mqtt', severity: 'error', title: 'MQTT is disconnected', summary: 'No new events can arrive.' },
        { id: 'frigate_unreachable', component: 'frigate', severity: 'error', title: 'Frigate is unreachable', summary: 'Snapshots cannot be fetched.' }
    ]));

    const status = page.locator('[data-health-status]');
    await expect(status.locator('[data-health-status-pill]')).toHaveText('Degraded');
    // One short item per failed connection, each with what to do, in the app's own path style.
    await expect(status.locator('[data-health-problems] > li')).toHaveCount(2);
    await expect(status.locator('[data-health-measured-problem]')).toHaveCount(0);
    await expect(status.locator('[data-health-problem="mqtt_down"]')).toContainText('The MQTT broker at mqtt.invalid:1883 is not connected, so no new visits can be recorded.');
    await expect(status.locator('[data-health-problem="mqtt_down"]')).toContainText('Check its address in Settings → Cameras & connection and that the broker is running.');
    await expect(status.locator('[data-health-problem="frigate_down"]')).toContainText('Frigate at http://frigate.invalid:5000 is not answering');
    await expect(status).not.toContainText('Settings, Connection');
    await expect(page.getByText('Everything YA-WAMF checks is working.')).toHaveCount(0);
    // Nothing recorded and over is kept beside the verdict, so there is nothing to clear or dismiss.
    await expect(page.locator('main')).not.toContainText('0 open');
    await expect(page.locator('[data-health-earlier-incidents]')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Clear error history' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Dismiss', exact: true })).toHaveCount(0);

    // The connections are shown with the verdict, not folded away.
    const mqtt = page.locator('[data-health-card="mqtt"]');
    await expect(mqtt).toBeVisible();
    await expect(mqtt).toHaveAttribute('data-health-card-status', 'disconnected');
    await expect(mqtt).toContainText('Not connected');
    await expect(mqtt).toContainText('Not connected to mqtt.invalid:1883.');
    // The cause is worded from its code; the resolver's errno text is only a technical detail.
    await expect(mqtt.locator('[data-health-mqtt-cause]')).toHaveText('MQTT broker: the host name in mqtt.invalid:1883 was not found. Check the address.');
    await expect(mqtt.locator('[data-health-mqtt-cause]')).not.toContainText('Errno');
    await expect(mqtt).toContainText('Name or service not known');
    await expect(mqtt).not.toContainText('flowing normally');
    const frigate = page.locator('[data-health-card="frigate"]');
    await expect(frigate).toHaveAttribute('data-health-card-status', 'unreachable');
    await expect(frigate).toContainText('the address could not be reached');
});

test('Health is healthy only with both connections measured up', async ({ page }) => {
    await openHealth(page, reading(CONNECTED));
    await expect(page.locator('[data-health-status-pill]')).toHaveText('Healthy');
    await expect(page.locator('[data-health-problems]')).toHaveCount(0);
    await expect(page.locator('[data-health-card="mqtt"]')).toContainText('Connected to mqtt:1883 since');
    await expect(page.locator('[data-health-card="frigate"]')).toContainText('Frigate announces itself online over MQTT.');
});

test('a problem the server measures is listed with what to do, and clears the moment it is no longer measured', async ({ page }) => {
    let problems: Problem[] = [{
        id: 'disk_pressure', component: 'storage', severity: 'error', title: 'The data disk is nearly full',
        summary: 'Only 2% of the data disk is free.', action_hint: 'Free space on the disk that holds /data.'
    }];
    // The pushed status measures both connections up; only Health's own reading carries the problem.
    await replayFeeder(page, 'light', { '/api/diagnostics/connections': CONNECTED });
    await page.route((url) => url.pathname === '/api/diagnostics/health', (route) => route.fulfill({ json: reading(CONNECTED, problems) }));
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/system-health');

    const item = page.locator('[data-health-measured-problem="disk_pressure"]');
    await expect(item).toContainText('The data disk is nearly full');
    await expect(item).toContainText('Only 2% of the data disk is free.');
    await expect(item.locator('[data-health-problem-action]')).toHaveText('What to do: Free space on the disk that holds /data.');
    // The severity is said in words beside the title, never by colour alone.
    await expect(item.locator('[data-status-chip]')).toHaveText('Error');
    await expect(page.locator('[data-health-status-pill]')).not.toHaveText('Healthy');

    problems = [];
    await page.locator('[data-health-refresh]').click();
    await expect(item).toHaveCount(0);
    await expect(page.locator('[data-health-status-pill]')).toHaveText('Healthy');
});

test('a retry paused on purpose leaves Health healthy and stays listed under the pipeline in words', async ({ page }) => {
    const payload = reading(CONNECTED);
    // What the backend records for the owner's patiocam visit: a filtered first frame, two paused
    // retries graded as information, then the visit saved.
    payload.health.event_pipeline = {
        status: 'ok', started_events: 4, completed_events: 1, dropped_events: 3, fault_drops: 0, expected_drops: 3,
        expected_drop_reasons: { filter_below_threshold: 1, update_recovery_cooldown: 2 }, fault_drop_reasons: {},
        recent_outcomes: [
            { event_id: 'evt-patio', outcome: 'dropped', reason: 'filter_below_threshold', severity: 'info', label: 'Columba palumbus', score: 0.22, timestamp: '2026-11-13T18:18:00Z' },
            { event_id: 'evt-patio', outcome: 'dropped', reason: 'update_recovery_cooldown', severity: 'info', camera: 'patiocam', timestamp: '2026-11-13T18:18:02Z' }
        ]
    };
    await openHealth(page, payload);

    await expect(page.locator('[data-health-status-pill]')).toHaveText('Healthy');
    await expect(page.locator('#app-sidebar')).not.toContainText('needs attention');
    await page.locator('[data-subsystem-detail] > summary').click();
    const heldBack = page.locator('[data-health-held-back]');
    await expect(heldBack).toContainText('Retrying a Frigate update was paused briefly to avoid repeating work.');
    await expect(heldBack).toContainText('YA-WAMF will try again when the visit ends.');
    // The filter counts only what the identification settings rejected.
    await expect(page.locator('[data-health-subsystem="filtered"]')).toContainText('1 Frigate event did not pass your identification settings.');
});

test('a failed reading is said in words; its raw text, paths and addresses stay under Technical details', async ({ page }) => {
    await replayFeeder(page, 'light');
    await page.route((url) => url.pathname === '/api/diagnostics/health', (route) => route.fulfill({
        status: 500,
        json: { detail: "[Errno 2] No such file or directory: '/data/models/bird.onnx' via http://frigate:5000/api" }
    }));
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/system-health');

    await expect(page.locator('[data-health-read-failed]')).toHaveText('The health reading could not be loaded, so this page claims no state.', { timeout: 15_000 });
    // Nothing was measured, so no verdict is claimed and no problem is counted.
    await expect(page.locator('[data-health-status-pill]')).toHaveCount(0);
    await expect(page.locator('[data-health-problems]')).toHaveCount(0);
    // Nothing raw is on screen until Technical details is opened; the whole page is checked, verdict included.
    const visible = await page.locator('main').innerText();
    for (const raw of ['/data/models', 'http://frigate:5000/api', 'Errno']) expect(visible).not.toContain(raw);
});

test('on a phone, System status puts its pill in the header row so open problems use the full card width', async ({ page }) => {
    await replayFeeder(page, 'dark', { '/api/diagnostics/health': reading(CONNECTED, [{
        id: 'notifications_dropped', component: 'notifications', severity: 'warning', title: 'Some notifications were dropped',
        summary: '3 notifications could not be sent in the last hour.', action_hint: 'Check the notification settings.'
    }]) });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/system-health');
    await expect(page.getByRole('heading', { level: 1, name: 'Health' })).toBeVisible({ timeout: 15_000 });

    const statusCard = page.locator('[data-health-status] > div').first();
    const item = page.locator('[data-health-measured-problem]').first();
    await expect(item).toBeVisible();

    const cardBox = await statusCard.boundingBox();
    const itemBox = await item.boundingBox();
    expect(cardBox && itemBox).toBeTruthy();
    // Open problems span the full inner width of the card rather than sitting beside the verdict pill.
    expect(itemBox?.width ?? 0).toBeGreaterThan((cardBox?.width ?? 0) - 48);
});

function snapshotMisses(started: number, misses: number, common: boolean) {
    const payload = reading(CONNECTED, common ? [{
        id: 'frigate_snapshot_misses_high', component: 'event_pipeline', severity: 'warning',
        title: 'Frigate often has no snapshot for an event', summary: `${misses} of ${started} recent events had no snapshot.`
    }] : []);
    payload.health.event_pipeline = {
        status: 'ok', started_events: started, completed_events: started - misses, dropped_events: misses,
        fault_drops: misses, expected_drops: 0, drop_reasons: { classify_snapshot_unavailable: misses },
        fault_drop_reasons: { classify_snapshot_unavailable: misses }, expected_drop_reasons: {},
        snapshot_misses_common: common
    };
    return payload;
}

test('one Frigate snapshot miss in many events leaves Health healthy and lists no problem', async ({ page }) => {
    await openHealth(page, snapshotMisses(247, 1, false));

    await expect(page.locator('[data-health-status-pill]')).toHaveText('Healthy');
    await expect(page.locator('#app-sidebar')).not.toContainText('needs attention');
    await expect(page.locator('[data-health-problems]')).toHaveCount(0);
    await expect(page.getByText('Frigate often has no snapshot for an event')).toHaveCount(0);
    await page.locator('[data-subsystem-detail] > summary').click();
    await expect(page.locator('[data-health-subsystem="pipeline"]')).toContainText('1 Frigate event was dropped because Frigate had no snapshot for it. This is often normal for birds that fly past briefly.');
});

test('Frigate snapshot misses in 6 of 30 events mark Health Degraded with the existing advice', async ({ page }) => {
    await openHealth(page, snapshotMisses(30, 6, true));

    await expect(page.locator('[data-health-status-pill]')).toHaveText('Degraded');
    await expect(page.locator('[data-health-open-heading]')).toHaveText('Open issue');
    await expect(page.locator('[data-health-measured-problem="frigate_snapshot_misses_high"]')).toHaveCount(1);
    await expect(page.locator('#app-sidebar')).toContainText('needs attention');
    await expect(page.getByRole('heading', { name: 'Frigate often has no snapshot for an event' })).toBeVisible();
    await page.locator('[data-subsystem-detail] > summary').click();
    await expect(page.locator('[data-health-subsystem="pipeline"]')).toContainText('6 Frigate events were dropped by a fault.');
});

function videoMediaMisses(misses: number, attempts: number, common: boolean) {
    const payload = reading(CONNECTED, common ? [{
        id: 'frigate_video_media_misses_high', component: 'video_classifier', severity: 'warning',
        title: 'Frigate is missing clips for video analysis', summary: `${misses} of ${attempts} video runs had no clip.`
    }] : []);
    payload.health.video_classifier = {
        status: 'idle', pending: 0, active: 0, circuit_open: false, failure_count: 0,
        media_misses_common: common, media_miss_count: misses, media_attempts: attempts
    };
    return payload;
}

test('Frigate missing a few clips for video analysis leaves Health healthy and lists no problem (#1191)', async ({ page }) => {
    await openHealth(page, videoMediaMisses(2, 50, false));

    await expect(page.locator('[data-health-status-pill]')).toHaveText('Healthy');
    await expect(page.locator('#app-sidebar')).not.toContainText('needs attention');
    await expect(page.locator('[data-health-problems]')).toHaveCount(0);
});

test('Frigate missing clips for a quarter of recent video runs is an open problem in the reader\'s words, with how to reduce it (#1191)', async ({ page }) => {
    await openHealth(page, videoMediaMisses(13, 50, true));

    await expect(page.locator('[data-health-open-heading]')).toHaveText('Open issue');
    const item = page.locator('[data-health-measured-problem="frigate_video_media_misses_high"]');
    await expect(item).toHaveCount(1);
    await expect(item).toContainText("Frigate had no event or clip for a visit's video analysis.");
    await expect(item).toContainText('13 of the last 50 automatic video runs (26%) had no event or clip in Frigate.');
    await expect(item).toContainText('The captures are still kept from their snapshots.');
    await expect(item.getByRole('link', { name: /How to reduce this/ })).toHaveAttribute(
        'href',
        /frigate-event-not-found\.md#when-health-calls-it-an-open-issue$/
    );
    // A measured problem is never dismissed; it clears by itself once misses are rare again.
    await expect(item.getByRole('button', { name: 'Dismiss' })).toHaveCount(0);
    await expect(page.locator('[data-health-status]')).toContainText('clears by itself once its check passes');
});
