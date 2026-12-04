export interface ParsedTimestamp {
    date: Date | null;
    ms: number | null;
    hasTime: boolean;
    raw: string;
}

const DATE_ONLY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;
const SPACE_DATETIME_PATTERN = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;

/**
 * Parse eBird's offset-less dates at local midnight, with the native parser
 * deciding the time of day for datetimes that carry one.
 */
export function parseTimestampString(value: string | null | undefined): ParsedTimestamp {
    const raw = (value ?? '').trim();
    if (!raw) return { date: null, ms: null, hasTime: false, raw: '' };

    const hasTime = !DATE_ONLY_PATTERN.test(raw);
    let date = new Date(hasTime ? raw : `${raw}T00:00:00`);
    if (Number.isNaN(date.getTime()) && SPACE_DATETIME_PATTERN.test(raw)) {
        // eBird emits a space where ISO datetimes use T.
        date = new Date(raw.replace(' ', 'T'));
    }
    const ms = date.getTime();
    return Number.isFinite(ms)
        ? { date, ms, hasTime, raw }
        : { date: null, ms: null, hasTime: false, raw };
}
