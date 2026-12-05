import { beforeEach, describe, expect, it, vi } from 'vitest';

const settingsState: { settings: Record<string, unknown> | null } = { settings: null };
const authState: { dateFormat: string; timeFormat: string } = { dateFormat: 'locale', timeFormat: 'locale' };

vi.mock('../stores/settings.svelte', () => ({ settingsStore: settingsState }));
vi.mock('../stores/auth.svelte', () => ({ authStore: authState }));

const { formatCalendarDay, formatDay, formatHour, formatShortDay, formatTime, formatDateTime, normalizeDateFormat, normalizeTimeFormat } = await import('./datetime');

// 13:45 local, so the two clocks are unambiguous.
const AFTERNOON = new Date(2026, 7, 22, 13, 45, 0);

describe('time format follows the owner setting, not the browser locale', () => {
    beforeEach(() => {
        settingsState.settings = null;
        authState.dateFormat = 'locale';
        authState.timeFormat = 'locale';
    });

    it('renders a 24 hour clock when the owner asks for one', () => {
        settingsState.settings = { time_format: '24h' };
        expect(formatTime(AFTERNOON)).toBe('13:45');
    });

    it('renders a 12 hour clock when the owner asks for one', () => {
        settingsState.settings = { time_format: '12h' };
        expect(formatTime(AFTERNOON)).toMatch(/^01:45\s?(PM|pm)$/);
    });

    it('pairs a pinned date format with the pinned clock in one string', () => {
        settingsState.settings = { date_format: 'dmy', time_format: '24h' };
        expect(formatDateTime(AFTERNOON)).toBe('22/08/2026 13:45');
    });

    it('states a time to the minute, the same as every other time in the app', () => {
        // `formatTime` asks for hour and minute; `formatDateTime` asked for
        // neither and got the locale default, which carries seconds. So a
        // detection read 07:38 in one place and 07:38:00 in another, and an
        // eBird sighting claimed a precision the observation never had.
        settingsState.settings = { date_format: 'dmy', time_format: '24h' };
        expect(formatDateTime(AFTERNOON)).not.toMatch(/:\d{2}:\d{2}/);
    });

    it('drops the seconds under the browser locale too', () => {
        // The locale branch had the same problem by a different route.
        expect(formatDateTime(AFTERNOON)).not.toMatch(/:\d{2}:\d{2}/);
    });

    it('falls back to the auth payload before the settings store has loaded', () => {
        authState.timeFormat = '24h';
        expect(formatTime(AFTERNOON)).toBe('13:45');
    });

    it('defers to the browser locale when nothing is pinned', () => {
        const expected = AFTERNOON.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        expect(formatTime(AFTERNOON)).toBe(expected);
    });

    it('ignores an unrecognised value rather than guessing', () => {
        settingsState.settings = { time_format: 'nonsense' };
        const expected = AFTERNOON.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        expect(formatTime(AFTERNOON)).toBe(expected);
    });

    it('preserves native parsing for offset-less datetimes, including early years and invalid clocks', () => {
        settingsState.settings = { date_format: 'ymd', time_format: '24h' };
        const historical = '0099-12-01T02:15:00';
        const invalid = '2026-12-01T27:15:00';
        expect(formatDateTime(historical)).toBe(formatDateTime(new Date(historical)));
        expect(formatDateTime(invalid)).toBe(invalid);
    });

    it('keeps offset-less date-only and space-separated timestamps on the local clock in every timezone', () => {
        settingsState.settings = { date_format: 'ymd', time_format: '24h' };
        expect(formatDateTime('2026-12-01')).toBe('2026-12-01 00:00');
        expect(formatDateTime('2026-12-01 09:00')).toBe('2026-12-01 09:00');
        expect(formatDateTime('2026-12-01T08:00:00')).toBe('2026-12-01 08:00');
    });
});


describe('display preference normalization', () => {
    it.each(['locale', 'mdy', 'dmy', 'ymd'])('preserves the accepted date choice %s', value => {
        expect(normalizeDateFormat(value)).toBe(value);
    });
    it.each(['locale', '12h', '24h'])('preserves the accepted clock choice %s independently of the date', value => {
        expect(normalizeTimeFormat(value)).toBe(value);
        expect(normalizeDateFormat('locale')).toBe('locale');
    });
    it.each([undefined, null, '', 'unknown', 24])('falls back to the browser language for invalid preferences %s', value => {
        expect(normalizeDateFormat(value)).toBe('locale');
        expect(normalizeTimeFormat(value)).toBe('locale');
    });
});

describe('a calendar day, as a date filter names it', () => {
    const NOW = new Date(2026, 9, 31, 9, 0, 0);

    beforeEach(() => {
        settingsState.settings = null;
        authState.dateFormat = 'locale';
    });

    it('reads a day and short month in the locale, without the year when it is this year', () => {
        const expected = new Date(2026, 9, 1).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
        expect(formatCalendarDay('2026-10-01', NOW)).toBe(expected);
    });

    it('adds the year for a day in another year', () => {
        const expected = new Date(2025, 9, 1).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
        expect(formatCalendarDay('2025-10-01', NOW)).toBe(expected);
    });

    it('keeps the day the input names in every time zone, rather than reading it as UTC midnight', () => {
        settingsState.settings = { date_format: 'ymd' };
        expect(formatCalendarDay('2026-10-01', NOW)).toBe('2026-10-01');
    });

    it('follows a pinned date format', () => {
        settingsState.settings = { date_format: 'dmy' };
        expect(formatCalendarDay('2026-10-01', NOW)).toBe('01/10/2026');
    });

    it('returns an unreadable value as it is', () => {
        expect(formatCalendarDay('not-a-day', NOW)).toBe('not-a-day');
    });
});

describe('a day in a record names its year, so a span across years reads plainly', () => {
    beforeEach(() => {
        settingsState.settings = null;
        authState.dateFormat = 'locale';
    });

    it('reads as day, short month and year under the locale format', () => {
        const day = new Date(2025, 2, 14, 7, 12);
        expect(formatDay(day)).toBe(day.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }));
    });

    it('follows a pinned date format, and leaves an unreadable value empty', () => {
        settingsState.settings = { date_format: 'dmy' };
        expect(formatDay(new Date(2026, 10, 2, 8, 41))).toBe('02/11/2026');
        expect(formatDay(null)).toBe('');
    });
});

describe('formatting reuses one formatter per format', () => {
    beforeEach(() => {
        settingsState.settings = null;
        authState.dateFormat = 'locale';
        authState.timeFormat = 'locale';
    });

    it.each(['locale', '12h', '24h'])('says exactly what the browser\'s own methods say with the %s clock', (timeFormat) => {
        settingsState.settings = { time_format: timeFormat };
        const hour12 = timeFormat === '24h' ? { hour12: false } : timeFormat === '12h' ? { hour12: true } : {};
        for (const date of [AFTERNOON, new Date(2026, 0, 1, 0, 5, 9), new Date(2026, 11, 31, 23, 59, 59)]) {
            expect(formatTime(date)).toBe(date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', ...hour12 }));
            expect(formatTime(date, { hour: '2-digit', minute: '2-digit', second: '2-digit' }))
                .toBe(date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', ...hour12 }));
            expect(formatDateTime(date)).toBe(`${date.toLocaleDateString()} ${date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', ...hour12 })}`);
        }
    });

    it('builds a formatter once for many dates in the same format instead of one per date', () => {
        // `toLocale*String` with options builds a new formatter on every call; a wall of photographs
        // or a long list formats dozens of times on one load.
        settingsState.settings = { time_format: '24h' };
        const built = vi.spyOn(Intl, 'DateTimeFormat');
        const perCallTime = vi.spyOn(Date.prototype, 'toLocaleTimeString');
        const perCallDate = vi.spyOn(Date.prototype, 'toLocaleDateString');
        for (let minute = 0; minute < 50; minute += 1) formatDateTime(new Date(2026, 7, 22, 13, minute));
        expect(perCallTime).not.toHaveBeenCalled();
        expect(perCallDate).not.toHaveBeenCalled();
        expect(built.mock.calls.length).toBeLessThanOrEqual(2);
        built.mockRestore();
        perCallTime.mockRestore();
        perCallDate.mockRestore();
    });

    it('keeps a time format given without a clock field to the browser\'s own default', () => {
        expect(formatTime(AFTERNOON, { weekday: 'long' })).toBe(AFTERNOON.toLocaleTimeString([], { weekday: 'long' }));
    });
});

describe('a whole hour, on a chart axis or in a sentence, follows the same clock as every other time', () => {
    beforeEach(() => {
        settingsState.settings = null;
        authState.timeFormat = 'locale';
    });

    it('reads on the 24 hour clock when the owner asks for one', () => {
        settingsState.settings = { time_format: '24h' };
        expect(formatHour(7)).toBe('07:00');
        expect(formatHour(17)).toBe('17:00');
        expect([0, 6, 12, 18, 23].map((hour) => formatHour(hour, 'axis'))).toEqual(['00', '06', '12', '18', '23']);
    });

    it('reads on the 12 hour clock when the owner asks for one, with no space an axis could break at', () => {
        settingsState.settings = { time_format: '12h' };
        expect(formatHour(17)).toMatch(/^0?5:00\s?(PM|pm)$/);
        expect(formatHour(0, 'axis')).toMatch(/^12\u00a0?(AM|am)$/);
        expect(formatHour(17, 'axis')).not.toMatch(/ /);
    });

    it('never prints an hour outside the day', () => {
        settingsState.settings = { time_format: '24h' };
        expect(formatHour(-3)).toBe('00:00');
        expect(formatHour(40)).toBe('23:00');
    });
});

describe('a short day, as a chart or a strip of days labels it', () => {
    const NOW = new Date(2026, 9, 31, 9, 0, 0);

    beforeEach(() => {
        settingsState.settings = null;
        authState.dateFormat = 'locale';
    });

    it('is a day and short month under the locale format', () => {
        const expected = new Date(2026, 9, 1).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
        expect(formatShortDay(new Date(2026, 9, 1, 15, 30), NOW)).toBe(expected);
    });

    it('follows a pinned date format, and leaves an unreadable value empty', () => {
        settingsState.settings = { date_format: 'ymd' };
        expect(formatShortDay(new Date(2026, 9, 1, 15, 30), NOW)).toBe('2026-10-01');
        expect(formatShortDay('not a date', NOW)).toBe('');
    });
});
