/**
 * What the Explorer's results pane shows. A failed or unfinished read must never look like an
 * empty history (#301), so the decision lives here, once, rather than in each template branch.
 */
type ExplorerResultsState = 'idle' | 'first-load' | 'error' | 'empty' | 'empty-filtered' | 'results';

/** `pending`: no count measured yet. `unavailable`: the last read failed, so no count stands. */
type ExplorerCountState = 'pending' | 'unavailable' | 'measured';

export interface ExplorerPaneInput {
    /** A read is in flight. */
    loading: boolean;
    /** The latest read failed. */
    failed: boolean;
    /** At least one read has finished since the page last cleared its results. */
    measured: boolean;
    /** Entries the pane would list now: visits, captures, heard bands and Garden entries. */
    entries: number;
    /** A filter or day narrows the results, so an empty page describes the filters. */
    filtered: boolean;
}

export interface ExplorerPane {
    state: ExplorerResultsState;
    /** The results on screen answer an earlier request: a newer read is running or has failed. */
    stale: boolean;
    count: ExplorerCountState;
}

export function explorerPane({ loading, failed, measured, entries, filtered }: ExplorerPaneInput): ExplorerPane {
    const count: ExplorerCountState = failed ? 'unavailable' : measured ? 'measured' : 'pending';
    if (entries > 0) return { state: 'results', stale: loading || failed, count };
    if (failed) return { state: 'error', stale: false, count };
    if (loading) return { state: 'first-load', stale: false, count };
    if (!measured) return { state: 'idle', stale: false, count };
    return { state: filtered ? 'empty-filtered' : 'empty', stale: false, count };
}

/** The count line's sentence: an i18n key, its values, and the English the code falls back to. */
export interface ExplorerCountMessage {
    key: string;
    values: Record<string, number>;
    fallback: string;
}

/**
 * The count states visits and captures together (#1152). The unit the results are listed in
 * leads, so it is the figure the pages and the filter counts follow; the other unit of the same
 * results follows it. With no other figure read, or nothing found, the listed one stands alone:
 * "0 visits, from 0 captures" would state a zero the count otherwise leaves out.
 */
export function explorerCountMessage(unit: 'visits' | 'captures', total: number, other: number | null): ExplorerCountMessage {
    const alone = other === null || total === 0;
    if (unit === 'visits') {
        return alone
            ? { key: 'visits.total', values: { count: total }, fallback: '{count, plural, one {# visit} other {# visits}}' }
            : {
                  key: 'visits.total_from_captures',
                  values: { count: total, captures: other },
                  fallback: '{count, plural, one {# visit} other {# visits}}, from {captures, plural, one {# capture} other {# captures}}'
              };
    }
    return alone
        ? { key: 'visits.total_captures', values: { count: total }, fallback: '{count, plural, one {# capture} other {# captures}}' }
        : {
              key: 'visits.total_captures_in_visits',
              values: { count: total, visits: other },
              fallback: '{count, plural, one {# capture} other {# captures}} in {visits, plural, one {# visit} other {# visits}}'
          };
}

/** A count from the server, or null when the response did not carry one. */
export function measuredFigure(value: number | null | undefined): number | null {
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
}
