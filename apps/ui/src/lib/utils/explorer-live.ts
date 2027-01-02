import type { Detection } from '../api';
import type { DetectionVisit } from '../api/visits';
import type { RecordChange } from '../stores/detections.svelte';
import { isUnknownBirdLabel } from '../naming';
import { withLiveFields } from './detection-sync';
import { waitsForOwner } from './held-capture';
import type { ExplorerDatePreset, ExplorerWindow } from './explorer-query';
import { capturePlace, comparePlaces, visitPlace, type ListSort } from './rows-in-place';
import { namesAnotherSpecies } from './species-identity';

/**
 * What live activity means for the Explorer's list (#1390).
 *
 * The list on screen answers one read and stays as it is: nothing here ever asks for another.
 * These rules decide whether a capture that arrived, changed or left concerns that list, so the
 * page can say so and let its reader choose when to read it again.
 */

/** The value the species filter holds for birds without a species, beside the name a link gives them. */
const UNKNOWN_BIRD_FILTER = 'alias:unknown_bird';

/** The list's filters, as far as one capture can be judged against them. */
export interface LiveView {
    start: number | null;
    end: number | null;
    species: { taxaId: number | null; names: ReadonlySet<string>; unknown: boolean } | null;
    camera: string;
    favoritesOnly: boolean;
    audioConfirmedOnly: boolean;
    ownerConfirmedOnly: boolean;
    showHidden: boolean;
    /** A filter only the server can apply: a group of species, or several species in one capture. */
    serverDecides: boolean;
}

export function liveView(filters: {
    window: ExplorerWindow;
    datePreset: ExplorerDatePreset;
    speciesFilter: string;
    /** Every name of the chosen species, in lower case; null when none is chosen. */
    speciesNames: ReadonlySet<string> | null;
    taxonFilter: number | null;
    cameraFilter: string;
    favoritesOnly: boolean;
    audioConfirmedOnly: boolean;
    multipleSpeciesOnly: boolean;
    ownerConfirmedOnly: boolean;
    showHidden: boolean;
}): LiveView {
    const taxaId = /^taxa:(\d+)$/.exec(filters.speciesFilter)?.[1];
    return {
        start: filters.window.start?.getTime() ?? null,
        // "Until now" excludes no new capture, not even one stamped by a clock ahead of this one.
        end: filters.datePreset === '24h' ? null : filters.window.end?.getTime() ?? null,
        species: filters.speciesFilter
            ? {
                  taxaId: taxaId === undefined ? null : Number(taxaId),
                  names: filters.speciesNames ?? new Set(),
                  unknown: filters.speciesFilter === UNKNOWN_BIRD_FILTER || isUnknownBirdLabel(filters.speciesFilter)
              }
            : null,
        camera: filters.cameraFilter,
        favoritesOnly: filters.favoritesOnly,
        audioConfirmedOnly: filters.audioConfirmedOnly,
        ownerConfirmedOnly: filters.ownerConfirmedOnly,
        showHidden: filters.showHidden,
        serverDecides: filters.taxonFilter !== null || filters.multipleSpeciesOnly
    };
}

/** Whether the list would hold a capture; `maybe` where only the server can tell. */
export type LiveFit = 'no' | 'maybe' | 'yes';

function isChosenSpecies(capture: Partial<Detection>, chosen: NonNullable<LiveView['species']>): boolean {
    if (chosen.unknown) return isUnknownBirdLabel(capture.display_name);
    if (chosen.taxaId !== null && capture.taxa_id != null) return capture.taxa_id === chosen.taxaId;
    return [capture.scientific_name, capture.common_name, capture.display_name, capture.category_name]
        .some((name) => !!name && chosen.names.has(name.trim().toLocaleLowerCase()));
}

export function liveFit(capture: Partial<Detection>, view: LiveView): LiveFit {
    const at = Date.parse(capture.detection_time ?? '');
    if ((view.start !== null && at < view.start) || (view.end !== null && at > view.end)) return 'no';
    if (view.camera && capture.camera_name !== view.camera) return 'no';
    if (view.showHidden !== Boolean(capture.is_hidden)) return 'no';
    if (waitsForOwner(capture)) return 'no';
    if (view.favoritesOnly && !capture.is_favorite) return 'no';
    if (view.audioConfirmedOnly && !capture.audio_confirmed) return 'no';
    if (view.ownerConfirmedOnly && !capture.manual_tagged) return 'no';
    if (view.species && !isChosenSpecies(capture, view.species)) return 'no';
    return view.serverDecides ? 'maybe' : 'yes';
}

/** What is on screen, and when it was asked for. */
export interface ShownList {
    captures: readonly Detection[];
    /** The visits those captures stand for; empty when the list shows every capture on its own. */
    visits: readonly DetectionVisit[];
    readAt: number;
    /** How the list is ordered, whether this is its first page, and whether its rows fill the page. */
    page: { sort: ListSort; first: boolean; full: boolean };
}

/** What has happened since the list was read. Each entry is numbered, so a read clears only what came before it. */
export interface LiveChanges {
    sequence: number;
    /** Captures the list would hold and does not; `certain` when that is known rather than possible. */
    arrivals: ReadonlyMap<string, { sequence: number; certain: boolean }>;
    /** The last change that may have altered which rows the list holds, or how its visits are grouped. */
    changed: number | null;
    /** Records on screen that were hidden or deleted, or now wait for the owner. */
    left: ReadonlyMap<string, number>;
}

/** One waiting capture is enough to say so; these many are followed in case they are taken back. */
const MAX_ARRIVALS_FOLLOWED = 500;

export const NO_LIVE_CHANGES: LiveChanges = { sequence: 0, arrivals: new Map(), changed: null, left: new Map() };

function withArrival(live: LiveChanges, id: string, fit: LiveFit, sequence: number): LiveChanges {
    const arrivals = new Map(live.arrivals);
    arrivals.delete(id);
    if (fit !== 'no') arrivals.set(id, { sequence, certain: fit === 'yes' });
    if (arrivals.size > MAX_ARRIVALS_FOLLOWED) arrivals.delete(arrivals.keys().next().value ?? id);
    return { ...live, sequence, arrivals };
}

function touchesShownVisit(visits: readonly DetectionVisit[], at: string | null | undefined, camera: string | undefined): boolean {
    const time = Date.parse(at ?? '');
    return visits.some((visit) =>
        time >= Date.parse(visit.start_time) && time <= Date.parse(visit.end_time)
        && (!camera || visit.representative.camera_name === camera));
}

/** Whether a capture belongs among the rows on screen, rather than on a page before or after them. */
function belongsOnPage(capture: Partial<Detection>, { captures, visits, page }: ShownList): boolean {
    const place = capturePlace({ detection_time: capture.detection_time ?? '', score: capture.score ?? 0 }, page.sort);
    const rows = visits.length ? visits.map((visit) => visitPlace(visit, page.sort)) : captures.map((row) => capturePlace(row, page.sort));
    const [first, last] = [rows.at(0), rows.at(-1)];
    return (page.first || !first || comparePlaces(place, first) >= 0) && (!page.full || !last || comparePlaces(place, last) <= 0);
}

/** Whether a visit on screen was read with this capture in it. */
function heldByShownVisit(capture: Partial<Detection>, visits: readonly DetectionVisit[]): boolean {
    return visits.some((visit) =>
        touchesShownVisit([visit], capture.detection_time, capture.camera_name) && !namesAnotherSpecies(visit.representative, capture));
}

/** The news after one record changed; the very same object when the change does not concern this list. */
export function noteRecordChange(live: LiveChanges, change: RecordChange, view: LiveView, shown: ShownList): LiveChanges {
    const sequence = live.sequence + 1;
    const row = shown.captures.find((capture) => capture.frigate_event === change.id);
    const inShownVisit = touchesShownVisit(shown.visits, change.at ?? change.capture?.detection_time ?? change.previous?.detection_time, (change.capture ?? change.previous)?.camera_name);

    // However it is told: the page can show a capture the store did not know, and so called new.
    const waits = change.capture !== null && waitsForOwner(change.capture);
    if ((change.kind === 'left' && !(change.hidden && view.showHidden)) || (row && waits)) {
        if (row) return { ...withArrival(live, change.id, 'no', sequence), changed: sequence, left: new Map(live.left).set(change.id, sequence) };
        if (live.arrivals.has(change.id)) return withArrival(live, change.id, 'no', sequence);
        return inShownVisit ? { ...live, sequence, changed: sequence } : live;
    }
    if (!change.capture) return live;

    const fit = liveFit(change.capture, view);
    if (row) {
        // The page draws the change where the row is. What it cannot do there is move the row.
        const merged = withLiveFields(row, change.capture);
        const leaves = liveFit(row, view) !== 'no' && liveFit(merged, view) === 'no';
        const regroups = shown.visits.length > 0 && namesAnotherSpecies(row, merged);
        // Released where it stood covered, it is shown again if it still belongs.
        if (live.left.has(change.id) && waitsForOwner(row) && liveFit(merged, view) !== 'no') {
            return { ...live, sequence, changed: sequence, left: new Map([...live.left].filter(([id]) => id !== change.id)) };
        }
        return leaves || regroups ? { ...live, sequence, changed: sequence } : live;
    }
    // Hiding a record brings it into the hidden list, the one case `left` reaches here.
    const waiting = live.arrivals.get(change.id);
    if (change.kind !== 'updated' || waiting) {
        // One that was only possibly missing stays that way: another change to it does not make it new.
        const known = change.kind === 'updated' && waiting?.certain === false && fit === 'yes' ? 'maybe' : fit;
        return fit === 'no' && !waiting ? live : withArrival(live, change.id, known, sequence);
    }
    // A capture that is neither on screen nor waiting: news only if this change brought it into the list.
    const before = change.previous ? liveFit(change.previous, view) : null;
    if (fit !== 'no') {
        if (before === null ? Date.parse(change.capture.detection_time ?? '') > shown.readAt : before === 'no') return withArrival(live, change.id, fit, sequence);
        // It was there before the list was read, and this browser never knew it. Had it matched then, it
        // would be on the page it belongs to; missing from this one, it has only now been named into it.
        if (before === null && belongsOnPage(change.capture, shown) && !heldByShownVisit(change.capture, shown.visits)) return withArrival(live, change.id, 'maybe', sequence);
    }
    const leftVisit = inShownVisit && change.previous !== null && (fit === 'no' ? before !== 'no' : namesAnotherSpecies(change.previous, change.capture));
    return leftVisit ? { ...live, sequence, changed: sequence } : live;
}

/** Entries a background read found that the list does not hold yet. */
export function noteNewEntries(live: LiveChanges, ids: readonly string[]): LiveChanges {
    return ids.reduce((noted, id) => withArrival(noted, id, 'yes', noted.sequence + 1), live);
}

/** Something on screen changed and could not be read, so the list is offered to be read again. */
export function noteUnknownChange(live: LiveChanges): LiveChanges {
    const sequence = live.sequence + 1;
    return { ...live, sequence, changed: sequence };
}

/** The filters changed: what matched the old ones is no longer news. */
export function forgetArrivals(live: LiveChanges): LiveChanges {
    return { ...live, arrivals: new Map(), changed: null };
}

/**
 * What is still news once a read has landed. `since` is the sequence when it was asked for, and
 * `shown` the captures it brought. A capture that arrived while it ran may already be counted in
 * it, so it is only possibly missing; new captures stay on the first page whatever page was read.
 */
export function afterRead(live: LiveChanges, read: { since: number; firstPage: boolean; shown: ReadonlySet<string> }): LiveChanges {
    const arrivals = new Map(
        [...live.arrivals]
            .filter(([id, arrival]) => !read.shown.has(id) && (arrival.sequence > read.since || (!read.firstPage && arrival.certain)))
            .map(([id, arrival]) => [id, read.firstPage ? { ...arrival, certain: false } : arrival])
    );
    return {
        sequence: live.sequence,
        arrivals,
        changed: live.changed !== null && live.changed > read.since ? live.changed : null,
        left: new Map([...live.left].filter(([id, sequence]) => sequence > read.since && read.shown.has(id)))
    };
}

/** `new`: captures are known to be waiting. `changed`: the list may no longer be what a read would give. */
export type LiveNotice = 'none' | 'new' | 'changed';

export function liveNotice(live: LiveChanges): LiveNotice {
    if ([...live.arrivals.values()].some((arrival) => arrival.certain)) return 'new';
    return live.arrivals.size > 0 || live.changed !== null ? 'changed' : 'none';
}
