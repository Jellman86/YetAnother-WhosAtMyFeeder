import type { CustomDateRange } from '../utils/custom-date-range';

/** The Leaderboard's time spans, as its span bar names them. */
export type RowSpan = 'today' | 'day' | 'week' | 'month' | 'all' | 'custom';

/** The figure a ranking row showed for a species: its unit, and the window it covers. */
export interface RowFigure {
    unit: 'visits' | 'detections';
    count: number;
    span: RowSpan;
    /** Inclusive YYYY-MM-DD bounds when opened from a custom range. */
    customRange?: CustomDateRange;
}

interface RankedRow {
    species: string;
    scientific_name?: string | null;
    count: number;
    audio_only?: boolean;
}

/**
 * What the row a species dialog was opened from said. Null when no row names the species or the
 * row was only heard, so the dialog never repeats a figure the reader was not shown. The scientific
 * name, where there is one, finds the row again after an owner renames the species in the dialog.
 */
export function rowFigureFor(
    rows: readonly RankedRow[],
    species: string | null,
    view: { countsAreVisits: boolean; span: RowSpan | undefined; customRange?: CustomDateRange | null },
    scientificName: string | null = null
): RowFigure | null {
    const row = species === null
        ? undefined
        : (scientificName ? rows.find((entry) => entry.scientific_name === scientificName) : undefined)
            ?? rows.find((entry) => entry.species === species);
    // Without a span the figure has no window to name, so it is not repeated.
    if (!row || row.audio_only || !Number.isFinite(row.count) || view.span === undefined) return null;
    const figure: RowFigure = { unit: view.countsAreVisits ? 'visits' : 'detections', count: row.count, span: view.span };
    if (view.span === 'custom' && view.customRange) {
        figure.customRange = view.customRange;
    }
    return figure;
}

/**
 * The species dialog's first figure. Opened from a row that counted visits, it leads with those
 * visits in the row's window, so the dialog and the row agree; its all-time detections follow.
 */
export function speciesStatLead(openedFrom: RowFigure | null | undefined): 'row_visits' | 'detections' {
    return openedFrom?.unit === 'visits' ? 'row_visits' : 'detections';
}
