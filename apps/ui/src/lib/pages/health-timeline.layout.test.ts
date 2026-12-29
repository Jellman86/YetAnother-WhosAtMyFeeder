import { describe, expect, it } from 'vitest';
import appSource from '../../App.svelte?raw';

import healthSource from './Health.svelte?raw';
import activitySource from '../components/health/HealthActivity.svelte?raw';
import statusSource from '../components/health/HealthSystemStatus.svelte?raw';
import subsystemSource from '../components/health/HealthSubsystemDetail.svelte?raw';
import timelineSource from '../components/HealthActivityTimeline.svelte?raw';
import filteredPreviewSource from '../components/FilteredFramePreview.svelte?raw';

/**
 * Structural intent for the Health page timeline, per layout-patterns §7.
 * These assert the decisions that are easy to undo by accident, not the markup.
 */

describe('health page timeline', () => {
    it('uses an operational activity timeline rather than duplicating the Dashboard field log', () => {
        expect(activitySource).toContain("import HealthActivityTimeline from '../HealthActivityTimeline.svelte'");
        expect(activitySource).toContain('data-health-timeline');
        expect(activitySource).toMatch(/<HealthActivityTimeline\s+\{rows\}/);
        // Folded away, and the visits are read only while it is open.
        expect(activitySource).toContain('if (!open || !startedAt) return;');
        expect(timelineSource).toContain('data-health-activity-timeline');
        expect(timelineSource).toContain("jobs.errors_activity_recorded");
        expect(timelineSource).toContain("jobs.errors_activity_filtered");
        expect(timelineSource).toContain("jobs.errors_activity_fault");
    });

    it('routes View record through the app navigator instead of writing a dead hash URL', () => {
        expect(healthSource).toContain('onNavigate?: (path: string) => void');
        expect(healthSource).toContain("onNavigate?.(`/events?event=${encodeURIComponent(eventId)}`)");
        expect(healthSource).toContain('onselect={goToRecord}');
        expect(activitySource).not.toContain('window.location.hash');
        expect(appSource).toContain('loader={loadHealthPage}');
        expect(appSource).toContain('props={{ onNavigate: navigate }}');
        expect(timelineSource).toContain("jobs.errors_activity_view_record");
    });

    it('windows visits to the same slice of time the counters describe', () => {
        // §1.1: a header saying one thing while cards count another is broken.
        expect(activitySource).toContain('instanceWindowMs');
        expect(activitySource).toContain('const window = { startTime: started, endTime: new Date().toISOString() }');
        expect(activitySource).toContain('errors_activity_no_window');
    });

    it('groups frames into visits before showing them', () => {
        // §1.2: users see birds, not frames.
        expect(activitySource).toContain('fromServerVisit(visit, window)');
        expect(activitySource).toContain('fetchVisits');
    });

    it('keeps subsystem detail available rather than deleting it', () => {
        expect(subsystemSource).toContain('data-subsystem-detail');
        expect(subsystemSource).toContain('errors_subsystems_title');
    });

    it('states the remainder from the pipeline total, not from the rows shown', () => {
        expect(activitySource).toContain('representedEventCount');
        expect(activitySource).toContain('hiddenEventCount');
    });
});

describe('the health verdict', () => {
    it('colours the whole card, not just a pill on a neutral ground', () => {
        expect(statusSource).toMatch(/<div class="[^"]*rounded-2xl border px-4 py-4 sm:px-5 \{STATUS_SURFACE\[statusTone\(verdict\)\]\}">/);
        // The verdict opens the System card rather than sitting in a second card of its own.
        expect(healthSource.indexOf('{#snippet status()}')).toBeLessThan(healthSource.indexOf('<HealthSystemStatus'));
    });

    it('takes every tone from the one status helper, so running work is never amber', () => {
        // NT-04: running work was amber here while Notifications says a job in flight needs
        // nobody, and healthy was emerald in the verdict but brand on the cards. The mapping
        // itself is unit-tested in utils/status-tone.test.ts.
        expect(statusSource).toContain("from '../../utils/status-tone'");
        expect(statusSource).toContain('STATUS_SURFACE[statusTone(verdict)]');
        expect(statusSource).toContain('STATUS_TONE[statusTone(verdict)]');
        for (const source of [healthSource, statusSource, subsystemSource, activitySource]) {
            expect(source).not.toMatch(/emerald-|amber-|accent-/);
        }
    });

    it('prints statuses in translated sentence case, keeping the raw word in a title', () => {
        expect(statusSource).toContain('statusLabelKey(value)');
        // The verdict is the reported status corrected by the measured connections.
        expect(statusSource).toContain('label={statusLabel(verdict)}');
        expect(statusSource).toContain('title={verdict}');
        for (const source of [statusSource, subsystemSource]) {
            expect(source).not.toMatch(/text-xs font-bold uppercase tracking-(widest|wider|\[0\.2em\])[^"`]*"?>?\s*\{(overallStatus|verdict|problem\.severity)/);
            expect(source).not.toContain('tracking-[0.18em]');
            // English fallbacks no longer leak into other languages.
            expect(source).not.toContain("fallback = 'Unknown'");
            expect(source).not.toContain("last_reconnect_reason, 'None')");
        }
    });

    it('keeps export plumbing out of the health reading', () => {
        for (const source of [healthSource, statusSource, subsystemSource]) {
            expect(source).not.toContain("errors_health_snapshots', { default: 'Health Snapshots' }");
            expect(source).not.toContain('fetchSupportSnapshot');
        }
    });
});

describe('filtered rows', () => {
    it('are rendered by the health timeline as their own kind', () => {
        expect(timelineSource).toContain("data-row-kind={isFault ? 'fault' : isHeldBack ? 'held-back' : 'filtered'}");
    });

    it('never borrow the amber that means a person is needed', () => {
        // §1.3: amber is reserved for outstanding work. A rejected frame wants nothing.
        expect(timelineSource).toContain("'border-l-status-neutral-line bg-surface-raised'");
        expect(timelineSource).not.toContain('data-needs-review="true"');
    });

    it('state their reason in words rather than by colour alone', () => {
        expect(timelineSource).toContain('jobs.errors_drop_reason_row.');
    });

    it('keeps fault drops visible and distinct from expected filtering', () => {
        expect(timelineSource).toContain("row.kind === 'fault'");
        expect(timelineSource).toContain("data-row-kind={isFault ? 'fault' : isHeldBack ? 'held-back' : 'filtered'}");
        expect(timelineSource).toContain('border-l-status-fail-line');
    });

    it('keeps work skipped on purpose on the record, in words, without calling it a fault', () => {
        expect(activitySource).toContain('heldBack: recentHeldBackDetections(health?.event_pipeline, 25)');
        expect(subsystemSource).toContain('data-health-held-back');
        expect(timelineSource).toContain("row.kind === 'held_back'");
        expect(timelineSource).toContain('jobs.errors_activity_held_back');
        expect(timelineSource).toContain('jobs.diagnostic_words.${diagnosticWordsKey(reason)}.title');
    });

    it('states each outcome once instead of repeating status at the end of the row', () => {
        expect(timelineSource).not.toContain("jobs.errors_activity_recorded_short");
        expect(timelineSource).not.toContain("jobs.errors_activity_no_record");
        expect(timelineSource).not.toContain("jobs.errors_activity_not_saved");
    });
});

describe('filtered frame preview', () => {
    it('honours the hover pop-out contract', () => {
        // §4: hover alone fails WCAG 2.2 AA.
        expect(filteredPreviewSource).toContain('onpointerenter');
        expect(filteredPreviewSource).toContain('onfocusin');
        expect(filteredPreviewSource).toContain('CLOSE_GRACE_MS = 120');
        expect(filteredPreviewSource).toContain("event.key === 'Escape'");
        expect(filteredPreviewSource).toContain('aria-expanded');
        expect(filteredPreviewSource).toContain('focus-ring');
        expect(filteredPreviewSource).toContain('motion-reduce:animate-none');
        expect(filteredPreviewSource).toContain('show();');
    });

    it('portals the panel out of the clipped timeline card and keeps it on screen', () => {
        expect(filteredPreviewSource).toContain("import { portal } from '../utils/portal'");
        expect(filteredPreviewSource).toContain('use:portal');
        expect(filteredPreviewSource).toContain("class=\"fixed z-70");
        expect(filteredPreviewSource).toContain('getBoundingClientRect()');
        expect(filteredPreviewSource).toContain("window.addEventListener('scroll', follow, true)");
        expect(filteredPreviewSource).toContain('max-w-[calc(100vw-16px)]');
    });

    it('degrades a rotated-away frame to a placeholder of the same size', () => {
        // §1.5: media must never leave a hole that shifts the row.
        expect(filteredPreviewSource).toContain('onerror');
        expect(filteredPreviewSource).toContain('errors_filtered_frame_gone');
        expect(filteredPreviewSource).toMatch(/failed[\s\S]*?h-9 w-9/);
    });

    it('meets the touch target floor', () => {
        expect(filteredPreviewSource).toContain('min-h-11');
    });
});
