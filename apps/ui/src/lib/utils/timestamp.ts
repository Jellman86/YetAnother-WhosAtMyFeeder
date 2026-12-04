export interface ParsedTimestamp {
    date: Date | null;
    ms: number | null;
    hasTime: boolean;
    raw: string;
}

const DATE_ONLY_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;
const LOCAL_DATETIME_PATTERN = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?$/;

/**
 * Parse a timestamp string with one consistent interpretation across sorting and display:
 * offset-less dates and datetimes are treated as browser-local wall-clock time, while
 * timestamps carrying an explicit offset or `Z` are parsed as exact UTC instants.
 */
export function parseTimestampString(value: string | null | undefined): ParsedTimestamp {
    const raw = (value ?? '').trim();
    if (!raw) return { date: null, ms: null, hasTime: false, raw: '' };

    const dateOnly = DATE_ONLY_PATTERN.exec(raw);
    if (dateOnly) {
        const date = new Date(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3]));
        const ms = date.getTime();
        return Number.isFinite(ms)
            ? { date, ms, hasTime: false, raw }
            : { date: null, ms: null, hasTime: false, raw };
    }

    const localDt = LOCAL_DATETIME_PATTERN.exec(raw);
    if (localDt) {
        const frac = localDt[7] ? Number(localDt[7].slice(0, 3).padEnd(3, '0')) : 0;
        const date = new Date(
            Number(localDt[1]),
            Number(localDt[2]) - 1,
            Number(localDt[3]),
            Number(localDt[4]),
            Number(localDt[5]),
            localDt[6] ? Number(localDt[6]) : 0,
            frac
        );
        const ms = date.getTime();
        return Number.isFinite(ms)
            ? { date, ms, hasTime: true, raw }
            : { date: null, ms: null, hasTime: false, raw };
    }

    const date = new Date(raw);
    const ms = date.getTime();
    if (Number.isFinite(ms)) {
        return { date, ms, hasTime: true, raw };
    }
    return { date: null, ms: null, hasTime: false, raw };
}
