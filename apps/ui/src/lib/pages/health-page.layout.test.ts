import { describe, expect, it } from 'vitest';
import settingsSource from './Settings.svelte?raw';
import appSource from '../../App.svelte?raw';
import tabsSource from '../components/settings/SettingsTabs.svelte?raw';
import panelSource from '../components/settings/SystemHealthPanel.svelte?raw';
import healthSource from './Health.svelte?raw';
import statusSource from '../components/health/HealthSystemStatus.svelte?raw';
import connectionsSource from '../components/health/HealthConnections.svelte?raw';
import subsystemSource from '../components/health/HealthSubsystemDetail.svelte?raw';
import capturesSource from '../components/health/HealthRecentCaptures.svelte?raw';
import activitySource from '../components/health/HealthActivity.svelte?raw';
import snapshotSource from '../components/health/HealthSnapshot.svelte?raw';
import readingSource from '../health/health-reading.svelte.ts?raw';
import sidebarSource from '../components/Sidebar.svelte?raw';
import enSettings from '../i18n/locales/en/settings.json';
import enStatus from '../i18n/locales/en/status.json';
import { SETTINGS_PART_ORDER, SETTINGS_SECTION_ORDER } from '../settings/settings-route';

const en = { settings: enSettings, status: enStatus };

const healthParts = [healthSource, statusSource, connectionsSource, subsystemSource, capturesSource, activitySource, snapshotSource];

describe('Health page', () => {
    it('is a page of its own under Manage, not a Settings section, and old addresses land on it', () => {
        expect(SETTINGS_SECTION_ORDER).not.toContain('health');
        expect(SETTINGS_PART_ORDER).not.toContain('health');
        expect(tabsSource).not.toContain('settings.tabs.health');
        expect(settingsSource).not.toContain("activeSection === 'health'");
        expect(settingsSource).not.toContain('Health.svelte');
        expect(appSource).toContain("routeId === 'health'");
        expect(appSource).toContain("import('./lib/pages/Health.svelte')");
        // Bookmarks to the tab and to the older errors page both open the page.
        expect(appSource).toContain("path === '/settings/health'");
        expect(appSource).toContain("path === '/settings/errors'");
        expect(sidebarSource).toContain("path: '/system-health'");
    });

    it('opens on what the host is doing, with this app named and the rest an honest remainder', () => {
        // The health page builds the System card, so its verdict and detail live inside it.
        expect(settingsSource).not.toContain('<SystemHealthPanel');
        expect(healthSource).toContain("<SystemHealthPanel statusRead={reading.freshness !== 'reading'}>");
        expect(healthSource).toContain('{#snippet status()}');
        expect(healthSource).toContain('{#snippet details()}');
        expect(healthSource.indexOf('</SystemHealthPanel>')).toBeLessThan(healthSource.indexOf('<HealthRecentCaptures'));
        // The chart fills its column and its markers stay round.
        expect(panelSource).toContain('preserveAspectRatio="none"');
        expect(panelSource).not.toContain('<circle');
        expect(panelSource).toContain('fetchSystemTelemetryHistory(signal)');
        // One axis, a named line per readable device with a legend, a crosshair tooltip,
        // and a text summary for the window.
        expect(panelSource).toContain('chartSeries(history, cpuLabel)');
        expect(panelSource).toContain('seriesSegments(points, line.load, windowSeconds)');
        expect(panelSource).toContain('data-system-health-tooltip');
        expect(panelSource).toContain('data-system-health-summary');
        // Every line says what its number covers: a GPU inside a container is this app's work only.
        expect(panelSource).toContain('scopeNote(line.scope)');
        expect(en.settings.system_health.scope_app).toBe('this app only');
        expect(en.settings.system_health.app_scope_note).toContain('not visible here');
        // A device that is present but unmeasurable is named rather than silently missing.
        expect(panelSource).toContain('unreadableAccelerators(history)');
        expect(en.settings.system_health.unreadable_nvidia).toContain('no utilisation counter');
        // A host whose counters cannot be read says so, in words, instead of drawing nothing.
        expect(panelSource).toContain('data-system-health-cpu-unmeasured');
        expect(panelSource).toContain('data-system-health-no-accelerator');
        expect(en.settings.system_health.cpu_unmeasured).toContain('cannot be measured');
        // Dense resource headers remain separated at phone widths without introducing
        // a nested horizontal scroller.
        expect(panelSource).toContain('<thead class="text-xs font-semibold text-ink">');
        expect(panelSource).not.toContain('data-system-health-table-container');
        // The keyboard's crosshair is a real range control, not a focusable picture, and it
        // stays out of sight until focused so it is not a handle attached to nothing.
        expect(panelSource).toContain('data-system-health-scrub');
        expect(panelSource).toContain('type="range"');
        expect(panelSource).toContain('.system-health-scrub:focus-visible');
        expect(panelSource).toContain('aria-valuetext={inspectedSpoken}');
        // The inspected sample is marked on each line, so the crosshair belongs to something.
        expect(panelSource).toContain('data-system-health-marker');
        // The remainder is a row of its own, hatched as well as grey, and says why it has no name.
        expect(panelSource).toContain("other_host: 'system-health-hatched'");
        expect(en.settings.system_health.role_other_host_note).toContain('Cannot be named');
        expect(sidebarSource).toContain("navigateAndClose('/system-health')");
        // Only the owner gets the link; its name is the words it shows, not a label over the whole card.
        expect(sidebarSource).toMatch(/\{#if authStore\.showSettings\}\s*<a\s+href="\/system-health"/);
        expect(sidebarSource).not.toMatch(/data-sidebar-status-link[\s\S]{0,200}aria-label|aria-label[^\n]*\n\s*data-sidebar-status-link/);
        // One name for the page: the sidebar item, this link and the notifications link all say Health.
        expect(en.status.open_health).toBe('Health');
    });

    it('lists only what is measured wrong now, and lets the verdict and the list agree', () => {
        // The connection problems and the server's measured problems are one list under the verdict.
        expect(healthSource).toContain('healthProblems(connections, pushedStatus)');
        expect(healthSource).toContain('otherMeasuredProblems(detail?.measured_problems, problems)');
        expect(healthSource).toContain('healthPageVerdict(overallStatus, connections, problems.length + others.length)');
        expect(statusSource).toContain('data-health-problems');
        expect(statusSource).toContain('data-health-measured-problem={problem.id}');
        // Nothing recorded and gone is kept: no history to dismiss, restore or clear.
        for (const source of healthParts) {
            expect(source).not.toContain('incidentWorkspaceStore');
            expect(source).not.toContain('jobDiagnosticsStore');
            expect(source).not.toContain('data-health-earlier-incidents');
            expect(source).not.toContain('data-health-clear');
            expect(source).not.toMatch(/dismiss(Incident|Item)|restore(Incident|Item)/);
        }
        // One time line under the verdict; no second "Updated just now" beside it.
        expect(statusSource).not.toContain('refreshedAgoText()');
    });

    it('names each chart line once and lets a keyboard reach the table when it scrolls', () => {
        // The scope note follows the line's name, so the name itself does not repeat it.
        expect(en.settings.system_health.legend_cpu).toBe('CPU');
        expect(panelSource).toMatch(/overflow-x-auto[^>]*tabindex="0"/);
        expect(panelSource).toContain('data-system-health-table-region');
    });

    it('shows subsystems as one ruled list in opaque ink, with the state only in a worded chip', () => {
        expect(subsystemSource).toContain('<ul class="mt-2 divide-y divide-line-soft" data-health-subsystems>');
        // No tinted cards and no dimmed text: those failed contrast on 64 nodes.
        for (const source of healthParts) {
            expect(source).not.toMatch(/<article class="rounded-2xl border p-5 shadow-xs \{toneClass/);
            expect(source).not.toMatch(/class="[^"]*\bopacity-(60|70|80)\b/);
            // Labels wrap rather than cut off at large text.
            expect(source).not.toMatch(/<dt class="[^"]*truncate/);
        }
        expect(subsystemSource).toContain('<StatusChip tone={STATUS_TONE[statusTone(tone)]} label={chip} title={rawStatus}');
    });

    it('says what a subsystem is doing in plain words, not breaker and queue jargon', () => {
        expect(subsystemSource).not.toContain('errors_metric_open_until');
        expect(subsystemSource).not.toContain("'jobs.errors_metric_in_flight'");
        expect(subsystemSource).not.toContain("'jobs.errors_metric_capacity'");
        expect(subsystemSource).toContain('videoSummary()');
        expect(subsystemSource).toContain('videoCard.settledByReason.length > 0');
        expect(subsystemSource).toContain('data-health-video-settled');
        // A quiet pipeline with the broker down is unmeasured, not healthy.
        expect(subsystemSource).toContain('pipelineCardStatus(eventPipelineVerdict(');
        // The broker's errno text is worded from its cause code and kept under Technical details.
        expect(connectionsSource).toContain("connectionCauseMessage(link.last_error_cause, 'mqtt'");
        expect(connectionsSource).not.toContain('jobs.errors_mqtt_last_error');
        // Known backend reason codes are said in the reader's language; the raw message is a detail.
        expect(subsystemSource).toContain('diagnosticWords(entry.reason)');
    });

    it('keeps reading, read, stale and failed apart, and claims nothing it did not measure', () => {
        // Freshness changes only when a read settles, so every reader of it agrees.
        expect(readingSource).toContain('readFreshness(');
        expect(statusSource).toContain('data-health-read-failed');
        expect(statusSource).toContain('data-health-stale');
        // The verdict is not a problem count when nothing was read, and its space is held while reading.
        expect(healthSource).toContain(": 'unknown');");
        expect(statusSource).toContain('min-h-28');
        // The read failure is the page's own sentence; the server's words are a detail.
        expect(statusSource).toContain('{@render technicalDetails([readError])}');
        // The line under the verdict says when it was read, not the pill's word again.
        expect(statusSource).toContain("'jobs.errors_read_at'");
        // Refresh says what it does.
        expect(statusSource).toContain('aria-describedby="health-refresh-effect"');
    });

    it('stacks each process on a phone so no column is cut off', () => {
        expect(panelSource).toContain('data-system-health-stacked');
        expect(panelSource).toContain('sm:hidden');
        expect(panelSource).toContain('hidden overflow-x-auto rounded-lg focus-ring sm:block');
    });

    it('stacks the capture logs, the timeline and the snapshot in one column under the System card', () => {
        const captures = healthSource.indexOf('<HealthRecentCaptures');
        const activity = healthSource.indexOf('<HealthActivity');
        const snapshot = healthSource.indexOf('<HealthSnapshot');
        expect(captures).toBeGreaterThan(healthSource.indexOf('</SystemHealthPanel>'));
        expect(activity).toBeGreaterThan(captures);
        expect(snapshot).toBeGreaterThan(activity);
        expect(healthSource).toContain('<div class="space-y-6">');
        expect(healthSource).not.toContain('data-health-side');
    });

    it('opens a capture log from its row and gives Escape to the log, not the page behind it', () => {
        expect(capturesSource).toContain('fetchRecentCaptureDiagnostics(');
        expect(capturesSource).toContain('loadCaptureDiagnosticModal');
        expect(capturesSource).toContain('data-health-capture-open');
        expect(capturesSource).toContain('{#if gardenEnabled}');
        expect(capturesSource).toContain("optionAttribute=\"data-health-captures-filter\"");
        // Every row says how its log was kept: recorded as it happened, or rebuilt from what was saved.
        expect(capturesSource).toContain('data-health-capture-trace={trace.kind}');
    });

    it('reads the system snapshot only when asked, and the legacy browser diagnostics never', () => {
        // The one read is inside the button's handler; opening the page reads nothing.
        const generate = snapshotSource.indexOf('function generate(): void {');
        expect(generate).toBeGreaterThan(-1);
        expect(snapshotSource.match(/fetchSupportSnapshot\(/g)?.length).toBe(1);
        expect(snapshotSource.indexOf('fetchSupportSnapshot(')).toBeGreaterThan(generate);
        expect(snapshotSource).not.toContain('$effect(');
        expect(snapshotSource).toContain('data-health-snapshot-generate');
        expect(snapshotSource).toContain('<HighlightedJson');
        // Saved browser diagnostics are offered for download and removal, and never read into the page.
        expect(snapshotSource).toContain('readLegacyBrowserDiagnostics(');
        expect(snapshotSource).toContain('data-health-legacy-remove');
        expect(snapshotSource).toContain("tone: 'danger'");
    });
});
