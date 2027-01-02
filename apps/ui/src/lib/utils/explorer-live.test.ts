import { describe, expect, it } from 'vitest';
import type { Detection } from '../api';
import type { DetectionVisit } from '../api/visits';
import type { RecordChange } from '../stores/detections.svelte';
import {
    afterRead, forgetArrivals, liveFit, liveNotice, liveView, NO_LIVE_CHANGES, noteNewEntries, noteRecordChange, noteUnknownChange,
    type LiveChanges, type LiveView, type ShownList
} from './explorer-live';

const READ_AT = Date.parse('2026-12-31T12:00:00Z');

function capture(id: string, over: Partial<Detection> = {}): Detection {
    return {
        frigate_event: id, display_name: 'House Finch', scientific_name: 'Haemorhous mexicanus', common_name: 'House Finch',
        taxa_id: 1001, camera_name: 'north', detection_time: '2026-12-31T12:00:05Z', score: 0.9, ...over
    } as Detection;
}

const chickadee = { display_name: 'Black-capped Chickadee', scientific_name: 'Poecile atricapillus', common_name: 'Black-capped Chickadee', taxa_id: 1002 };

function view(over: Partial<Parameters<typeof liveView>[0]> = {}): LiveView {
    return liveView({
        window: { request: {}, start: null, end: null }, datePreset: 'all', speciesFilter: '', speciesNames: null, taxonFilter: null, cameraFilter: '',
        favoritesOnly: false, audioConfirmedOnly: false, multipleSpeciesOnly: false, ownerConfirmedOnly: false, showHidden: false, ...over
    });
}
const finches = view({ speciesFilter: 'taxa:1001', speciesNames: new Set(['taxa:1001', 'house finch', 'haemorhous mexicanus']) });

function visit(representative: Detection, over: Partial<DetectionVisit> = {}): DetectionVisit {
    return { visit_id: representative.frigate_event, start_time: representative.detection_time, end_time: representative.detection_time, capture_count: 1, representative, latest: representative, peak_capture: null, ...over } as DetectionVisit;
}
function shownOf(captures: Detection[], visits = captures.map((row) => visit(row))): ShownList {
    return { captures, visits, readAt: READ_AT, page: { sort: 'newest', first: true, full: true } };
}
function change(kind: RecordChange['kind'], id: string, over: Partial<RecordChange> = {}): RecordChange {
    return { kind, id, capture: null, previous: null, at: null, hidden: false, own: false, ...over };
}
const arrival = (row: Detection) => change('arrived', row.frigate_event, { capture: row });

describe('whether a live capture belongs in the list on screen', () => {
    it('knows a capture of another species, camera or day cannot match', () => {
        expect(liveFit(capture('a', chickadee), finches)).toBe('no');
        expect(liveFit(capture('a'), view({ cameraFilter: 'south' }))).toBe('no');
        const past = view({ datePreset: 'custom', window: { request: {}, start: new Date('2026-12-01T00:00:00Z'), end: new Date('2026-12-02T00:00:00Z') } });
        expect(liveFit(capture('a'), past)).toBe('no');
    });

    it('knows one that does, by its taxon or any of the chosen names', () => {
        expect(liveFit(capture('a'), finches)).toBe('yes');
        expect(liveFit(capture('a', { taxa_id: undefined }), finches)).toBe('yes');
        expect(liveFit(capture('a'), view())).toBe('yes');
    });

    it('matches unknown birds to the unknown bird filter alone', () => {
        const unknown = view({ speciesFilter: 'alias:unknown_bird', speciesNames: new Set(['alias:unknown_bird', 'unknown bird']) });
        const unnamed = capture('a', { display_name: 'Unknown Bird', scientific_name: undefined, common_name: undefined, taxa_id: undefined });
        expect(liveFit(unnamed, unknown)).toBe('yes');
        expect(liveFit(unnamed, finches)).toBe('no');
        expect(liveFit(capture('a'), unknown)).toBe('no');
    });

    it('reads the name a species link carries for unknown birds as the same filter', () => {
        // The Leaderboard names them as they are shown; the option's own value is known only once the options are.
        const linked = view({ speciesFilter: 'Unknown Bird', speciesNames: new Set(['unknown bird']) });
        expect(liveFit(capture('a', { display_name: 'background', scientific_name: undefined, common_name: undefined, taxa_id: undefined }), linked)).toBe('yes');
        expect(liveFit(capture('a'), linked)).toBe('no');
    });

    it('does not guess where only the server can tell', () => {
        expect(liveFit(capture('a'), view({ taxonFilter: 7 }))).toBe('maybe');
        expect(liveFit(capture('a'), view({ multipleSpeciesOnly: true }))).toBe('maybe');
    });

    it('leaves a plain capture out of the favourites, matching call, owner confirmed and hidden lists', () => {
        for (const only of ['favoritesOnly', 'audioConfirmedOnly', 'ownerConfirmedOnly', 'showHidden'] as const) {
            expect(liveFit(capture('a'), view({ [only]: true })), only).toBe('no');
        }
        expect(liveFit(capture('a', { is_favorite: true }), view({ favoritesOnly: true }))).toBe('yes');
        expect(liveFit(capture('a', { is_hidden: true }), view())).toBe('no');
    });

    it('does not lose a capture to a feeder clock that runs ahead of this browser', () => {
        const rolling = view({ datePreset: '24h', window: { request: {}, start: new Date('2026-12-30T12:00:00Z'), end: new Date(READ_AT) } });
        expect(liveFit(capture('a'), rolling)).toBe('yes');
    });
});

describe('what the page tells its reader', () => {
    const shown = shownOf([capture('shown', { detection_time: '2026-12-31T11:58:00Z' })]);
    const note = (row: RecordChange, live: LiveChanges = NO_LIVE_CHANGES, over = finches, list = shown) => noteRecordChange(live, row, over, list);

    it('says nothing of a capture that cannot match', () => {
        expect(liveNotice(note(arrival(capture('new', chickadee))))).toBe('none');
    });

    it('offers new captures only when one is known to match, and a refresh when it cannot tell', () => {
        expect(liveNotice(note(arrival(capture('new'))))).toBe('new');
        expect(liveNotice(note(arrival(capture('new')), NO_LIVE_CHANGES, view({ taxonFilter: 7 })))).toBe('changed');
    });

    it('takes back a new capture the clip check gave another name, was hidden or was deleted', () => {
        const waiting = note(arrival(capture('new')));
        expect(liveNotice(note(change('updated', 'new', { capture: capture('new', chickadee), previous: capture('new') }), waiting))).toBe('none');
        expect(liveNotice(note(change('left', 'new'), waiting))).toBe('none');
    });

    it('offers a capture named into the list after it arrived as something else', () => {
        const named = change('updated', 'new', { capture: capture('new'), previous: capture('new', chickadee) });
        expect(liveNotice(note(named))).toBe('new');
    });

    it('says nothing of a capture that waits in Needs your call until it is released (#1389)', () => {
        const waiting = capture('new', { held_for_review: true });
        expect(liveFit(waiting, view())).toBe('no');
        expect(liveNotice(note(arrival(waiting)))).toBe('none');
        expect(liveNotice(note(change('updated', 'new', { capture: { ...waiting, score: 0.99 }, previous: waiting })))).toBe('none');
        expect(liveNotice(note(change('updated', 'new', { capture: capture('new'), previous: waiting })))).toBe('new');
    });

    it('stays quiet about an update to a match on another page', () => {
        const older = capture('older', { detection_time: '2026-12-30T09:00:00Z' });
        expect(liveNotice(note(change('updated', 'older', { capture: older, previous: older })))).toBe('none');
        expect(liveNotice(note(change('updated', 'older', { capture: older })))).toBe('none');
    });

    it('stays quiet while a capture on screen keeps its place, and says so when it no longer belongs', () => {
        const row = shown.captures[0];
        expect(liveNotice(note(change('updated', 'shown', { capture: { ...row, score: 0.99 }, previous: row })))).toBe('none');
        expect(liveNotice(note(change('updated', 'shown', { capture: { ...row, ...chickadee }, previous: row })))).toBe('changed');
        // Without a filter it still belongs, but its visit may not be the same one.
        expect(liveNotice(note(change('updated', 'shown', { capture: { ...row, ...chickadee }, previous: row }), NO_LIVE_CHANGES, view()))).toBe('changed');
    });

    it('marks a capture on screen as gone, and tells when one of a shown visit’s other captures went', () => {
        const gone = note(change('left', 'shown'));
        expect([...gone.left.keys()]).toEqual(['shown']);
        expect(liveNotice(gone)).toBe('changed');
        const member = note(change('left', 'member', { at: '2026-12-31T11:58:00Z' }));
        expect(member.left.size).toBe(0);
        expect(liveNotice(member)).toBe('changed');
        expect(liveNotice(note(change('left', 'elsewhere', { at: '2026-12-01T08:00:00Z' })))).toBe('none');
    });

    it('covers a capture on screen that starts to wait, however it is told, until it is released (#1389)', () => {
        const row = shown.captures[0];
        const waiting = { ...row, held_for_review: true };
        for (const kind of ['arrived', 'updated', 'left'] as const) {
            const covered = note(change(kind, 'shown', { capture: waiting }));
            expect([...covered.left.keys()], kind).toEqual(['shown']);
            expect(liveNotice(covered)).toBe('changed');
            const heldRow = shownOf([waiting]);
            const released = note(change('updated', 'shown', { capture: { ...row, held_for_review: false, manual_tagged: true }, previous: waiting }), covered, finches, heldRow);
            expect(released.left.size, kind).toBe(0);
            const named = note(change('updated', 'shown', { capture: { ...row, ...chickadee, held_for_review: false }, previous: waiting }), covered, finches, heldRow);
            expect(named.left.size, 'another bird does not belong in this list').toBe(1);
        }
    });

    it('does not call a record hidden while the hidden list shows it', () => {
        const hidden = view({ showHidden: true });
        const row = capture('shown', { is_hidden: true });
        expect(note(change('left', 'shown', { hidden: true, capture: row }), NO_LIVE_CHANGES, hidden, shownOf([row])).left.size).toBe(0);
        expect(liveNotice(note(change('left', 'other', { hidden: true, capture: row }), NO_LIVE_CHANGES, hidden, shownOf([row])))).toBe('new');
    });

    it('offers a refresh when a change could not be read', () => {
        expect(liveNotice(noteUnknownChange(NO_LIVE_CHANGES))).toBe('changed');
    });

    it('offers Garden visits that arrived the same way', () => {
        expect(liveNotice(noteNewEntries(NO_LIVE_CHANGES, []))).toBe('none');
        expect(liveNotice(noteNewEntries(NO_LIVE_CHANGES, ['fox']))).toBe('new');
    });
});

describe('a capture that was there before the list was read, and is named into it afterwards', () => {
    const HOUR = 3_600_000;
    const at = (hoursBefore: number) => new Date(READ_AT - hoursBefore * HOUR).toISOString();
    // A full page of finches, one an hour, from one hour before the read to three.
    const rows = [1, 2, 3].map((hours) => capture(`f${hours}`, { detection_time: at(hours) }));
    const page = (over: Partial<ShownList['page']> = {}, grouped = true): ShownList => ({ ...shownOf(rows, grouped ? undefined : []), page: { sort: 'newest', first: true, full: true, ...over } });
    const named = (hours: number, over: Partial<Detection> = {}) => change('updated', 'late', { capture: capture('late', { detection_time: at(hours), ...over }) });
    const says = (over: RecordChange, shown: ShownList) => liveNotice(noteRecordChange(NO_LIVE_CHANGES, over, finches, shown));

    it('is offered as a refresh when it belongs among the rows on screen', () => {
        expect(says(named(1.5), page())).toBe('changed');
        expect(says(named(1.5), page({}, false))).toBe('changed');
        expect(says(named(0.5), page())).toBe('changed');
    });

    it('stays quiet when it belongs on another page', () => {
        expect(says(named(9), page())).toBe('none');
        expect(says(named(0.5), page({ first: false }))).toBe('none');
        // The last page has room for it.
        expect(says(named(9), page({ full: false }))).toBe('changed');
    });

    it('stays quiet when a visit on screen already holds it', () => {
        const visits = [visit(rows[0], { start_time: at(1.2), end_time: at(1) }), visit(rows[1]), visit(rows[2])];
        expect(says(named(1.1), { ...page(), visits })).toBe('none');
        // Another camera's visit, or another bird's, does not hold it.
        expect(says(named(1.1, { camera_name: 'south' }), { ...page(), visits })).toBe('changed');
        const others = [visit(capture('c', { ...chickadee, detection_time: at(1) }), { start_time: at(1.2), end_time: at(1) }), ...visits.slice(1)];
        expect(liveNotice(noteRecordChange(NO_LIVE_CHANGES, named(1.1), view(), { ...page(), visits: others }))).toBe('changed');
    });

    it('is judged by the order of the list', () => {
        const oldest = { ...shownOf([...rows].reverse()), page: { sort: 'oldest' as const, first: true, full: true } };
        expect(says(named(9), oldest)).toBe('changed');
        expect(says(named(0.5), oldest)).toBe('none');
        const scored = [0.95, 0.9, 0.8].map((score, index) => capture(`s${index}`, { score, detection_time: at(5) }));
        const confidence = { ...shownOf(scored, scored.map((row) => visit(row, { best_score: row.score }))), page: { sort: 'confidence' as const, first: true, full: true } };
        expect(says(named(9, { score: 0.85 }), confidence)).toBe('changed');
        expect(says(named(9, { score: 0.5 }), confidence)).toBe('none');
    });

    it('is taken back when the check changes its mind, and is never called new', () => {
        let live = noteRecordChange(NO_LIVE_CHANGES, named(1.5), finches, page());
        live = noteRecordChange(live, named(1.5, { score: 0.99 }), finches, page());
        expect(liveNotice(live)).toBe('changed');
        live = noteRecordChange(live, change('updated', 'late', { capture: capture('late', { ...chickadee, detection_time: at(1.5) }) }), finches, page());
        expect(liveNotice(live)).toBe('none');
    });
});

describe('what is still news once the reader has read the list again', () => {
    const shown = shownOf([]);
    const waiting = noteRecordChange(NO_LIVE_CHANGES, arrival(capture('before')), finches, shown);

    it('clears what the first page now holds', () => {
        expect(liveNotice(afterRead(waiting, { since: waiting.sequence, firstPage: true, shown: new Set() }))).toBe('none');
    });

    it('keeps new captures waiting while the reader turns other pages', () => {
        expect(liveNotice(afterRead(waiting, { since: waiting.sequence, firstPage: false, shown: new Set() }))).toBe('new');
    });

    it('does not claim a capture that arrived during the read is missing from it', () => {
        const during = noteRecordChange(waiting, arrival(capture('during')), finches, shown);
        const read = { since: waiting.sequence, firstPage: true };
        expect(liveNotice(afterRead(during, { ...read, shown: new Set() }))).toBe('changed');
        expect(liveNotice(afterRead(during, { ...read, shown: new Set(['during']) }))).toBe('none');
    });

    it('keeps a record marked as gone when it left after the read began', () => {
        const row = capture('shown');
        const left = noteRecordChange(NO_LIVE_CHANGES, change('left', 'shown'), finches, shownOf([row]));
        const ids = new Set(['shown']);
        expect(afterRead(left, { since: 0, firstPage: true, shown: ids }).left.size).toBe(1);
        expect(afterRead(left, { since: left.sequence, firstPage: true, shown: ids }).left.size).toBe(0);
    });

    it('forgets what matched the filters before they were changed', () => {
        expect(liveNotice(forgetArrivals(waiting))).toBe('none');
    });
});
