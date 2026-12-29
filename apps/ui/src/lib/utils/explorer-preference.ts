import { validateCustomDateRange } from './custom-date-range';
import { EXPLORER_DATE_PRESETS, parseExplorerQuery, type ExplorerDatePreset, type ExplorerQuery, type ExplorerQueryAccess } from './explorer-query';
import { createPeriodPreference, readBrowserChoice, saveBrowserChoice } from './period-preference';

/**
 * The time range and the Visits or Captures choice the Explorer reopens with, for this browser.
 *
 * Only these two are kept. A species, a camera or another filter left over from last time would
 * make captures look as if they had gone missing.
 */

const SHOW_KEY = 'yawamf.explorer.show';
const OWN_ADDRESS_STATE_KEY = '__yawamfExplorerAddress';

const dates = createPeriodPreference<ExplorerDatePreset>({
    periodKey: 'yawamf.explorer.date',
    customRangeKey: 'yawamf.explorer.custom_range',
    periods: EXPLORER_DATE_PRESETS,
    fallback: 'all'
});

export interface ExplorerOpening {
    query: ExplorerQuery;
    /** The page opens on custom days this browser kept, which a guest may no longer be shown. */
    customDatesRemembered: boolean;
}

function isState(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * The address states only what differs from the defaults, so a view at the defaults has the same
 * empty address as a menu link. An entry whose address the Explorer keeps is marked in its history
 * state, so a reload, Back or Forward returns to that view instead of opening the saved one.
 */
export function markOwnExplorerAddress(state: unknown): Record<string, unknown> {
    return { ...(isState(state) ? state : {}), [OWN_ADDRESS_STATE_KEY]: true };
}

export function isOwnExplorerAddress(state: unknown): boolean {
    return isState(state) && state[OWN_ADDRESS_STATE_KEY] === true;
}

/**
 * The view an address opens. One that carries anything (a filter, a record, a shared clip) opens
 * exactly as it says; the saved choice applies only to an empty address the Explorer
 * did not write itself, and is never mixed in.
 */
export function openingExplorerQuery(search: string, historyState: unknown, access: Pick<ExplorerQueryAccess, 'owner'>): ExplorerOpening {
    const query = parseExplorerQuery(search, access);
    if (search || isOwnExplorerAddress(historyState)) return { query, customDatesRemembered: false };
    const { period, customRange } = dates.read();
    query.datePreset = period;
    if (period === 'custom' && customRange) {
        query.customStartDate = customRange.start;
        query.customEndDate = customRange.end;
    }
    query.groupVisits = readBrowserChoice(SHOW_KEY) !== 'captures';
    return { query, customDatesRemembered: period === 'custom' };
}

/** Saves a range the person chose. Custom days count once both are given and form a valid range. */
export function saveExplorerDates(preset: ExplorerDatePreset, customStart: string, customEnd: string): void {
    if (preset === 'custom') {
        const check = validateCustomDateRange(customStart, customEnd);
        if (check.status !== 'valid') return;
        dates.saveCustomRange(check.range);
    }
    dates.savePeriod(preset);
}

export function saveExplorerGrouping(groupVisits: boolean): void {
    saveBrowserChoice(SHOW_KEY, groupVisits ? 'visits' : 'captures');
}
