import { validateCustomDateRange, type CustomDateRange } from './custom-date-range';

/** The period a page last had chosen in this browser, and the last custom days, kept even beside a named period. */
interface SavedPeriod<Period extends string> {
    period: Period;
    customRange: CustomDateRange | null;
}

interface PeriodPreference<Period extends string> {
    read(): SavedPeriod<Period>;
    savePeriod(period: Period): void;
    saveCustomRange(range: CustomDateRange): void;
}

/** What this browser holds under `key`, or null when it holds nothing or blocks storage. */
export function readBrowserChoice(key: string): string | null {
    try {
        return localStorage.getItem(key);
    } catch {
        return null;
    }
}

export function saveBrowserChoice(key: string, value: string): void {
    try {
        localStorage.setItem(key, value);
    } catch {
        // The choice still works for the open page when storage is unavailable.
    }
}

function parseCustomRange(saved: string | null): CustomDateRange | null {
    if (!saved) return null;
    try {
        const parsed = JSON.parse(saved) as { start?: unknown; end?: unknown } | null;
        if (!parsed || typeof parsed.start !== 'string' || typeof parsed.end !== 'string') return null;
        const result = validateCustomDateRange(parsed.start, parsed.end);
        return result.status === 'valid' ? result.range : null;
    } catch {
        return null;
    }
}

/**
 * Remembers one page's period in this browser. Saved values are untrusted: a period the page no
 * longer offers, or `custom` without valid days, reads as `fallback`.
 */
export function createPeriodPreference<Period extends string>(options: {
    periodKey: string;
    customRangeKey: string;
    periods: readonly Period[];
    fallback: Period;
}): PeriodPreference<Period> {
    return {
        read() {
            const customRange = parseCustomRange(readBrowserChoice(options.customRangeKey));
            const saved = readBrowserChoice(options.periodKey);
            const period = options.periods.find((candidate) => candidate === saved);
            const usable = period !== undefined && (period !== 'custom' || customRange !== null);
            return { period: usable ? period : options.fallback, customRange };
        },
        savePeriod: (period) => saveBrowserChoice(options.periodKey, period),
        saveCustomRange: (range) => saveBrowserChoice(options.customRangeKey, JSON.stringify(range))
    };
}
