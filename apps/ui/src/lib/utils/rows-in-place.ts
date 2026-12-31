import type { Detection } from '../api';
import type { DetectionVisit } from '../api/visits';
import type { ExplorerWindow } from './explorer-query';

/**
 * Reading the rows on screen again where they are (#1390).
 *
 * The answer is a part of a list that has moved on, so a row it does not hold has either gone or
 * lies outside that part. These rules tell the two apart, and say so when they cannot.
 */

export type ListSort = 'newest' | 'oldest' | 'confidence';

/** Where a row stands in its list: compared number by number, the lower first. */
export type Place = readonly number[];

function placeAt(time: number, score: number, sort: ListSort): Place {
    if (sort === 'confidence') return [-score, -time];
    return [sort === 'oldest' ? time : -time];
}

export function capturePlace(capture: Pick<Detection, 'detection_time' | 'score'>, sort: ListSort): Place {
    return placeAt(Date.parse(capture.detection_time), capture.score, sort);
}

/** A visit is listed by its last capture, and by its first where the oldest come first. */
export function visitPlace(visit: Pick<DetectionVisit, 'start_time' | 'latest' | 'best_score'>, sort: ListSort): Place {
    return placeAt(Date.parse(sort === 'oldest' ? visit.start_time : visit.latest.detection_time), visit.best_score, sort);
}

export function gardenVisitPlace(visit: { end_time: string }, sort: ListSort): Place {
    return placeAt(Date.parse(visit.end_time), 0, sort === 'oldest' ? 'oldest' : 'newest');
}

export function comparePlaces(a: Place, b: Place): number {
    const differing = a.findIndex((value, index) => value !== b[index]);
    return differing < 0 ? 0 : a[differing] - b[differing];
}

/** One part of the list, as the server gave it. */
export interface RowsPart<T> {
    rows: T[];
    /** How many rows the whole list holds, where the server says. */
    total?: number;
}

export interface RowsRequest {
    offset: number;
    limit: number;
}

export interface RowsOnScreen<T> {
    shown: readonly T[];
    id: (row: T) => string;
    place: (row: T) => Place;
    /** The page they are on: where it starts in the list, and how many rows fill it. */
    page: { start: number; size: number };
    /** The most rows one read brings. */
    limit: number;
}

export interface RowsInPlace<T, Part extends RowsPart<T>> {
    /** The rows on screen that are still in the list, in the order they are shown. */
    kept: T[];
    /** Rows of this page that are not on screen, for the reader to bring in. */
    added: T[];
    /** Every row that was read. */
    read: T[];
    /** The last answer about the list itself. */
    answer: Part;
}

/** Whether a row on screen is still in the list could not be told, neither way. */
export class PlacesUnknown extends Error {
    constructor() {
        super('The rows on screen could not all be found again');
        this.name = 'PlacesUnknown';
    }
}

/** Rows read beyond the page at first, to find those that new ones have pushed off it. */
const SPARE_ROWS = 24;
/** Reads one refresh may make. A list that moved further than they reach is read afresh instead. */
const MOST_READS = 3;

/**
 * Finds the rows on screen in the list as it is now. A row counts as gone only once the part read
 * reaches past its place on both sides without it; until then the neighbouring part is read too, each
 * joined to the last by a row they share. When that takes more than `MOST_READS`, or the parts do
 * not join because the list moved between them, nothing is concluded: it throws `PlacesUnknown`.
 */
export async function findRowsAgain<T, Part extends RowsPart<T>>(
    { shown, id, place, page, limit }: RowsOnScreen<T>,
    read: (request: RowsRequest) => Promise<Part>
): Promise<RowsInPlace<T, Part>> {
    let from = page.start;
    let answer = await read({ offset: from, limit: Math.min(limit, shown.length + SPARE_ROWS) });
    let rows: T[] = answer.rows;
    const reachesEnd = (offset: number, part: RowsPart<T>): boolean => part.total !== undefined && offset + part.rows.length >= part.total;
    let atEnd = rows.length === 0 || reachesEnd(from, answer);

    for (let reads = 1; ; reads += 1) {
        const found = new Set(rows.map(id));
        const missing = shown.filter((row) => !found.has(id(row)));
        const first = rows.at(0);
        const last = rows.at(-1);
        const after = !atEnd && last !== undefined && missing.some((row) => comparePlaces(place(row), place(last)) >= 0);
        const before = from > 0 && missing.some((row) => first === undefined || comparePlaces(place(row), place(first)) <= 0);
        if (!after && !before) break;
        if (reads === MOST_READS) throw new PlacesUnknown();
        if (after) {
            const offset = from + rows.length - 1;
            answer = await read({ offset, limit });
            const shared = answer.rows.findIndex((row) => id(row) === id(last));
            if (shared < 0) throw new PlacesUnknown();
            atEnd = shared === answer.rows.length - 1 || reachesEnd(offset, answer);
            rows = [...rows, ...answer.rows.slice(shared + 1)];
        } else {
            const until = first === undefined ? from : from + 1;
            const offset = Math.max(0, until - limit);
            answer = await read({ offset, limit: until - offset });
            const shared = first === undefined ? answer.rows.length : answer.rows.findLastIndex((row) => id(row) === id(first));
            if (shared < 0) throw new PlacesUnknown();
            rows = [...answer.rows.slice(0, shared), ...rows];
            from = offset;
        }
    }

    const fresh = new Map(rows.map((row) => [id(row), row]));
    const places = new Set(shown.map(id));
    const lastShown = rows.findLastIndex((row) => places.has(id(row)));
    // On a full page only what is listed before its last row is new: the rest are older rows, read as slack.
    const ofThisPage = rows.slice(Math.max(0, page.start - from), shown.length < page.size ? undefined : lastShown + 1);
    return {
        kept: shown.flatMap((row) => fresh.get(id(row)) ?? []),
        added: ofThisPage.filter((row) => !places.has(id(row))),
        read: rows,
        answer
    };
}

/**
 * The window of a list as it stood when it was read, which ends where it was read. Read over it, the
 * list does not move however many captures have come since. `newest` keeps the last row shown inside
 * it when the feeder's clock runs ahead of this browser's.
 */
export function windowAsRead(window: ExplorerWindow, readAt: number, newest: number): ExplorerWindow & { end: Date } {
    const end = new Date(Math.max(readAt, newest + 1));
    if (window.end && window.end <= end) return { ...window, end: window.end };
    if (window.start && window.start > end) return { ...window, end };
    const { endDate: _day, ...request } = window.request;
    return { ...window, request: { ...request, endTime: end.toISOString() }, end };
}

/** What the window holds now that came after `end`; null when nothing can have. */
export function windowSince(end: Date, now: ExplorerWindow): ExplorerWindow['request'] | null {
    const since = new Date(end.getTime() + 1);
    if (now.end && now.end <= since) return null;
    if (now.start && now.start >= since) return now.request;
    const { startDate: _day, ...request } = now.request;
    return { ...request, startTime: since.toISOString() };
}

/** What came after the list on screen was read: its first row, or none. */
export async function cameSince<T>(
    end: Date,
    now: ExplorerWindow,
    newestAt: (row: T) => number,
    read: (window: ExplorerWindow['request'], request: RowsRequest) => Promise<RowsPart<T>>
): Promise<T[]> {
    const since = windowSince(end, now);
    if (!since) return [];
    const later = await read(since, { offset: 0, limit: 1 });
    return later.rows.filter((row) => newestAt(row) > end.getTime());
}
