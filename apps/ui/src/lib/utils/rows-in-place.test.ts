import { describe, expect, it } from 'vitest';
import type { ExplorerWindow } from './explorer-query';
import {
    cameSince, capturePlace, comparePlaces, findRowsAgain, gardenVisitPlace, PlacesUnknown, visitPlace, windowAsRead, windowSince,
    type RowsOnScreen, type RowsRequest
} from './rows-in-place';

interface Row { id: string; at: number; text?: string }
/** What the server gives a visitor at most, whatever is asked for. */
const GUEST_CAP = 50;

const older = (count: number): Row[] => Array.from({ length: count }, (_, index) => ({ id: `old-${index}`, at: 1_000 - index }));
const newer = (count: number): Row[] => Array.from({ length: count }, (_, index) => ({ id: `new-${index}`, at: 2_000 + count - index }));

/** A list the server reads newest first, `cap` rows at a time; `rows` may change between reads. */
function server(rows: Row[], { cap = GUEST_CAP, total = true, afterRead = () => undefined as void } = {}) {
    const list = { rows };
    const asked: RowsRequest[] = [];
    return {
        list,
        asked,
        read: async (request: RowsRequest) => {
            asked.push(request);
            const answer = { rows: list.rows.slice(request.offset, request.offset + Math.min(request.limit, cap)), ...(total ? { total: list.rows.length } : {}) };
            afterRead();
            return answer;
        }
    };
}

const onScreen = (shown: Row[], over: Partial<RowsOnScreen<Row>> = {}): RowsOnScreen<Row> => ({
    shown, id: (row) => row.id, place: (row) => [-row.at], page: { start: 0, size: shown.length }, limit: GUEST_CAP, ...over
});
const ids = (rows: readonly Row[]) => rows.map((row) => row.id);

describe('rows found again in a list that has moved on', () => {
    for (const size of [24, 48]) {
        for (const arrived of [0, 3, 30, 40, 47, 60, 90]) {
            it(`keeps every row of a page of ${size} after ${arrived} new ones`, async () => {
                const shown = older(size);
                const { read, asked } = server([...newer(arrived), ...older(200)]);
                const { kept, added } = await findRowsAgain(onScreen(shown), read);
                expect(ids(kept)).toEqual(ids(shown));
                expect(added).toHaveLength(arrived);
                expect(asked.length).toBeLessThanOrEqual(3);
            });
        }
    }

    it('brings fresh content to each row, drops one that is gone and holds back the new', async () => {
        const shown = older(4);
        const now = [...newer(1), { ...shown[0], text: 'renamed' }, shown[2], shown[3], ...older(40).slice(4)];
        const { kept, added } = await findRowsAgain(onScreen(shown), server(now).read);
        expect(kept).toEqual([{ ...shown[0], text: 'renamed' }, shown[2], shown[3]]);
        // Older rows read as slack are not news on a full page.
        expect(ids(added)).toEqual(['new-0']);
    });

    it('drops a row wherever it was, once the answer has passed its place', async () => {
        const shown = older(24);
        for (const gone of [0, 11, 23]) {
            const { kept } = await findRowsAgain(onScreen(shown), server([...newer(60), ...older(200).filter((_, index) => index !== gone)]).read);
            expect(ids(kept)).toEqual(ids(shown.filter((_, index) => index !== gone)));
        }
    });

    it('drops the last rows of a list that ends before them, with or without a total', async () => {
        for (const total of [true, false]) {
            const { read } = server([...newer(60), ...older(20)], { total });
            const { kept } = await findRowsAgain(onScreen(older(24)), read);
            expect(ids(kept)).toEqual(ids(older(20)));
        }
        expect((await findRowsAgain(onScreen(older(3)), server([]).read)).kept).toEqual([]);
    });

    it('offers every row that is not shown on a page with room to spare', async () => {
        const { added } = await findRowsAgain(onScreen(older(2), { page: { start: 0, size: 24 } }), server([...newer(1), ...older(4)]).read);
        expect(ids(added)).toEqual(['new-0', 'old-2', 'old-3']);
    });

    it('finds the rows of a later page that moved up when earlier ones left', async () => {
        const shown = older(48).slice(24);
        const { read, asked } = server(older(200).slice(5));
        const { kept, added } = await findRowsAgain(onScreen(shown, { page: { start: 24, size: 24 } }), read);
        expect(ids(kept)).toEqual(ids(shown));
        expect(added).toEqual([]);
        expect(asked).toEqual([{ offset: 24, limit: 48 }, { offset: 0, limit: 25 }]);
    });

    it('finds the rows of a later page in a list now shorter than that page', async () => {
        const shown = older(26).slice(24);
        const { kept } = await findRowsAgain(onScreen(shown, { page: { start: 24, size: 24 } }), server(older(26).slice(10)).read);
        expect(ids(kept)).toEqual(ids(shown));
    });

    it('reads on past rows it cannot tell apart by their place', async () => {
        const same = Array.from({ length: 120 }, (_, index) => ({ id: `same-${index}`, at: 1_000 }));
        const shown = same.slice(90, 95);
        expect(ids((await findRowsAgain(onScreen(shown), server(same).read)).kept)).toEqual(ids(shown));
    });

    it('concludes nothing when the rows are further away than it may read', async () => {
        const { read, asked } = server([...newer(400), ...older(200)]);
        await expect(findRowsAgain(onScreen(older(24)), read)).rejects.toBeInstanceOf(PlacesUnknown);
        expect(asked).toHaveLength(3);
    });

    it('concludes nothing when the list moved between two reads and they no longer join', async () => {
        const source = server([...newer(60), ...older(200)], { afterRead: () => { source.list.rows = source.list.rows.slice(5); } });
        await expect(findRowsAgain(onScreen(older(24)), source.read)).rejects.toBeInstanceOf(PlacesUnknown);
    });
});

describe('where a row stands in its list', () => {
    const at = (minutes: number) => new Date(Date.parse('2026-12-31T12:00:00Z') + minutes * 60_000).toISOString();
    const visit = (start: number, end: number, best_score = 0.9) => ({ start_time: at(start), latest: { detection_time: at(end) } as never, best_score });

    it('follows the order the server lists visits, captures and Garden visits in', () => {
        expect(comparePlaces(visitPlace(visit(0, 5), 'newest'), visitPlace(visit(1, 4), 'newest'))).toBeLessThan(0);
        expect(comparePlaces(visitPlace(visit(0, 5), 'oldest'), visitPlace(visit(1, 4), 'oldest'))).toBeLessThan(0);
        expect(comparePlaces(visitPlace(visit(0, 5, 0.8), 'confidence'), visitPlace(visit(1, 4), 'confidence'))).toBeGreaterThan(0);
        expect(comparePlaces(visitPlace(visit(0, 5), 'confidence'), visitPlace(visit(1, 4), 'confidence'))).toBeLessThan(0);
        expect(comparePlaces(capturePlace({ detection_time: at(1), score: 0.5 }, 'newest'), capturePlace({ detection_time: at(1), score: 0.9 }, 'newest'))).toBe(0);
        expect(comparePlaces(gardenVisitPlace({ end_time: at(1) }, 'oldest'), gardenVisitPlace({ end_time: at(2) }, 'oldest'))).toBeLessThan(0);
        // Garden animals have no confidence order: they are listed newest first.
        expect(comparePlaces(gardenVisitPlace({ end_time: at(1) }, 'confidence'), gardenVisitPlace({ end_time: at(2) }, 'confidence'))).toBeGreaterThan(0);
    });
});

describe('the list as it was read', () => {
    const readAt = Date.parse('2026-12-31T12:00:00Z');
    const window = (request: ExplorerWindow['request'], start: string | null, end: string | null): ExplorerWindow => ({
        request, start: start === null ? null : new Date(start), end: end === null ? null : new Date(end)
    });
    const today = window({ startDate: '2026-12-31', endDate: '2026-12-31' }, '2026-12-31T00:00:00Z', '2026-12-31T23:59:59.999Z');

    it('ends where it was read, unless its own dates end before that', () => {
        expect(windowAsRead(window({}, null, null), readAt, 0).request).toEqual({ endTime: '2026-12-31T12:00:00.000Z' });
        expect(windowAsRead(today, readAt, 0).request).toEqual({ startDate: '2026-12-31', endTime: '2026-12-31T12:00:00.000Z' });
        const past = window({ startDate: '2026-12-01', endDate: '2026-12-02' }, '2026-12-01T00:00:00Z', '2026-12-02T23:59:59.999Z');
        expect(windowAsRead(past, readAt, 0)).toEqual(past);
    });

    it('keeps a row on screen that a feeder clock running ahead dated later', () => {
        const ahead = Date.parse('2026-12-31T12:03:00.500Z');
        expect(windowAsRead(window({}, null, null), readAt, ahead).request.endTime).toBe('2026-12-31T12:03:00.501Z');
    });

    it('leaves a window that has not begun as it is, rather than asking for one that ends before it starts', () => {
        const coming = window({ startDate: '2027-01-05' }, '2027-01-05T00:00:00Z', null);
        expect(windowAsRead(coming, readAt, 0).request).toEqual({ startDate: '2027-01-05' });
    });

    it('knows what can have come since', () => {
        const end = new Date(readAt);
        expect(windowSince(end, window({}, null, null))).toEqual({ startTime: '2026-12-31T12:00:00.001Z' });
        expect(windowSince(end, today)).toEqual({ endDate: '2026-12-31', startTime: '2026-12-31T12:00:00.001Z' });
        expect(windowSince(end, window({ endDate: '2026-12-02' }, null, '2026-12-02T23:59:59.999Z'))).toBeNull();
        // The day turned while the page was open: the new day is all of what came since.
        const tomorrow = window({ startDate: '2027-01-01', endDate: '2027-01-01' }, '2027-01-01T00:00:00Z', '2027-01-01T23:59:59.999Z');
        expect(windowSince(end, tomorrow)).toEqual(tomorrow.request);
    });

    /** Rows a minute apart up to the moment they were read, and `later` ones since. */
    function feeder(later: number) {
        const shown: Row[] = Array.from({ length: 24 }, (_, index) => ({ id: `old-${index}`, at: readAt - (index + 1) * 60_000 }));
        const since: Row[] = Array.from({ length: later }, (_, index) => ({ id: `new-${index}`, at: readAt + (later - index) * 1_000 }));
        const asked: (ExplorerWindow['request'] & RowsRequest)[] = [];
        const read = async (over: ExplorerWindow['request'], request: RowsRequest) => {
            asked.push({ ...over, ...request });
            const rows = [...since, ...shown].filter((row) => row.at <= Date.parse(over.endTime ?? '9999-01-01') && row.at >= Date.parse(over.startTime ?? '1970-01-01'));
            return { rows: rows.slice(request.offset, request.offset + request.limit), total: rows.length };
        };
        return { read, asked, shown, asRead: windowAsRead(open, readAt, shown[0].at) };
    }
    const open = window({}, null, null);
    const newestAt = (row: Row) => row.at;

    it('is found in one read however much has come since, and one more says that something has', async () => {
        const { read, asked, shown, asRead } = feeder(5_000);
        const { kept, added } = await findRowsAgain(onScreen(shown), (part) => read(asRead.request, part));
        expect([ids(kept), added]).toEqual([ids(shown), []]);
        expect(asked).toHaveLength(1);
        expect(ids(await cameSince(asRead.end, open, newestAt, read))).toEqual(['new-0']);
        expect(asked.at(-1)).toMatchObject({ offset: 0, limit: 1 });
    });

    it('claims nothing new when nothing came, whatever the answer holds', async () => {
        const { read, asked, asRead } = feeder(0);
        expect(await cameSince(asRead.end, open, newestAt, read)).toEqual([]);
        // An answer that ignored the window still brings no row that was there before it.
        expect(await cameSince(asRead.end, open, newestAt, (_over, request) => read({}, request))).toEqual([]);
        // Dates already over can have gained nothing, so nothing is asked.
        const reads = asked.length;
        expect(await cameSince(asRead.end, window({ endDate: '2026-12-02' }, null, '2026-12-02T23:59:59.999Z'), newestAt, read)).toEqual([]);
        expect(asked).toHaveLength(reads);
    });
});
