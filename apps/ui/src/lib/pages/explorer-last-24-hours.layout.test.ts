import { describe, expect, it } from 'vitest';

import eventsSource from './Events.svelte?raw';
import dashboardSource from './Dashboard.svelte?raw';
import filtersSource from '../components/ExplorerFilters.svelte?raw';
import fieldLogSource from '../components/FieldLog.svelte?raw';

/** The opening tag of the element carrying `marker`, attributes included. */
function tagWith(source: string, marker: string): string {
    const at = source.indexOf(marker);
    expect(at).toBeGreaterThan(-1);
    const start = source.lastIndexOf('<', at);
    return source.slice(start, source.indexOf('>', at) + 1);
}

describe('the Explorer reads the last 24 hours as one window (#1098)', () => {
    it('offers Last 24 hours beside the calendar presets', () => {
        expect(filtersSource).toContain("const datePresets: DatePreset[] = ['all', '24h', 'today', 'week', 'month', 'custom'];");
        expect(filtersSource).toContain("'24h': { key: 'last_24_hours', fallback: 'Last 24 hours' }");
    });

    it('fixes one pair of instants for each read and keeps it local until the read succeeds', () => {
        // Calendar days and instants both come from the read's own clock, so a read after midnight is the new day.
        expect(eventsSource).toContain('const readAt = new Date();');
        expect(eventsSource).toContain('const range = explorerReadWindow(datePreset, { start: customStartDate, end: customEndDate }, readAt);');
        expect(eventsSource).not.toContain('let dateRange');
        expect(eventsSource).not.toContain('windowNow');
        expect(eventsSource).not.toContain('timeWindow');
        // The window is published with the visits or Garden page it read, after the stale-read guard.
        const published = [...eventsSource.matchAll(/shownWindow\.publish\(range\);/g)].map((match) => match.index ?? -1);
        expect(published).toHaveLength(2);
        expect(published[0]).toBeGreaterThan(eventsSource.indexOf('if (!load.isCurrent() || gardenGeneration !== gardenLoadGeneration) return;'));
        expect(published[1]).toBeLessThan(eventsSource.indexOf('            events = newEvents;'));
        expect(published[1]).toBeGreaterThan(eventsSource.indexOf('            const firstPage = events.length === 0;'));
    });

    it('sends that window to the visits, the captures and their count', () => {
        // fetchVisits, fetchEvents and fetchEventsCount each spread the same request window, and the
        // page's own read of what is on screen spreads the window it opens for itself.
        expect(eventsSource.match(/\.\.\.range\.request,/g)).toHaveLength(4);
        expect(eventsSource).not.toMatch(/startDate: range\.start/);
    });

    it('reads a visit\'s captures, Garden and the heard calls in the window on screen', () => {
        expect(eventsSource).toContain('const captureWindow = $derived({ ...shownWindow.current.request, onlyHidden: showHidden });');
        // The heard calls: the window just published with the visits, at the read's own instant, or
        // the window on screen when they are read on their own.
        expect(eventsSource).toContain('pageHeardWindow(nextVisits, nextPrevious, nextTotal, range, readAt)');
        expect(eventsSource).toContain('pageHeardWindow(pageVisits, previousVisit, totalCount, shownWindow.current, new Date())');
        // Garden rows are expanded in the window their own read published, not the birds'.
        expect(eventsSource).toContain('start: shownGardenWindow.current.start?.toISOString() ?? null,');
        expect(eventsSource).not.toContain('start: shownWindow.current.start?.toISOString() ?? null,');
        expect(eventsSource).toContain("{ kind: 'page', page: timeline, window: page.window }");
        const applied = eventsSource.slice(eventsSource.indexOf('function applyGarden('), eventsSource.indexOf('function holdGarden('));
        expect(applied.indexOf('shownGardenWindow.publish(read.window);')).toBeGreaterThan(-1);
        expect(applied.indexOf('shownGardenWindow.publish(read.window);')).toBeLessThan(applied.indexOf('serverGardenVisits = read.page.visits;'));
        expect(eventsSource.match(/shownGardenWindow\.publish\(/g)).toHaveLength(2);
        // The first page's Garden read waits on the in-flight read's own window, not the one on screen.
        expect(eventsSource).toContain('readGarden({ visits: nextVisits, previous: nextPrevious, total: nextTotal, window: range })');
        expect(eventsSource).toContain('rangeStart: page.window.start,');
        expect(eventsSource).toContain('start: range.start?.toISOString() ?? null,');
        // No read works the window out from the calendar days on its own any more.
        expect(eventsSource).not.toContain('localDayBound(dateRange');
    });
});

describe('an open Garden record pages in the window it was opened in (#1098)', () => {
    /** The source from `from` up to the first `to` after it. */
    function between(from: string, to: string): string {
        const start = eventsSource.indexOf(from);
        expect(start).toBeGreaterThan(-1);
        const end = eventsSource.indexOf(to, start + from.length);
        expect(end).toBeGreaterThan(start);
        return eventsSource.slice(start, end);
    }

    it('pins the scope when the record opens and pages with it, not with the rows on screen', () => {
        const open = between('function openGardenCapture(', 'function setSubjects(');
        expect(open).toContain('openedGardenScope = openedGardenGroup ? gardenCaptureScope() : null;');
        const paging = between('async function loadGardenCapturePage(', 'function openGardenCapture(');
        expect(paging).toContain('const scope = openedGardenScope ?? gardenCaptureScope();');
        expect(paging).toContain('fetchGardenVisitCaptures(group.id, scope, offset)');
        expect(paging).not.toContain('fetchGardenVisitCaptures(group.id, gardenCaptureScope()');
    });

    it('moves the group id and its scope together when a Garden refresh rebinds the open record', () => {
        const rebind = 'openedGardenGroup = { ...openedGardenGroup, id: refreshed.id, captureCount: refreshed.capture_count };\n            openedGardenScope = gardenCaptureScope();';
        expect(eventsSource).toContain(rebind);
        expect(eventsSource).toContain('openedGardenScope = current ? gardenCaptureScope() : null;');
        // Closing or dismissing the record lets go of its scope.
        expect(between('function closeGardenRecord(', '/**')).toContain('openedGardenScope = null;');
        expect(between('function gardenGroupDismissed(', "const message = $_('garden.batch_dismissed'")).toContain('openedGardenScope = null;');
    });
});

describe('the field log links to the whole history and to its own window separately (#1098)', () => {
    it('keeps the header link on the whole history', () => {
        expect(fieldLogSource).toMatch(/<button\s+onclick=\{\(\) => onseeall\?\.\(\)\}/);
        expect(dashboardSource).toContain("onseeall={() => onnavigate?.(gardenVisits.length > 0 ? '/events?visitors=all' : '/events')}");
    });

    it('opens the truncation line on the Dashboard\'s window with the visitors named', () => {
        expect(tagWith(fieldLogSource, 'data-field-log-more')).toContain('onclick={() => onseewindow?.()}');
        expect(dashboardSource).toContain('onseewindow={() => onnavigate?.(fieldLogWindowLink(gardenAvailable, deskKind))}');
    });
});
