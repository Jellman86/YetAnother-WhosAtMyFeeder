import type { SearchResult } from '../api';

export interface SpeciesPickerNames {
    primary: string;
    secondary: string | null;
}

/** How a species picker row reads: common name first, scientific name beneath when they differ. */
export function speciesPickerNames(result: SearchResult): SpeciesPickerNames {
    const common = result.common_name?.trim() || null;
    const scientific = result.scientific_name?.trim() || null;
    const fallback = result.display_name || result.id;
    if (common && scientific && common !== scientific) {
        return { primary: common, secondary: scientific };
    }
    return { primary: common || scientific || fallback, secondary: null };
}

interface NamedSpecies {
    display_name?: string | null;
    scientific_name?: string | null;
    common_name?: string | null;
}

/**
 * Leave out the species a record already carries: the picker is for choosing a
 * different one, and confirming the current one has its own button.
 */
export function withoutCurrentSpecies(results: SearchResult[], current: NamedSpecies | null | undefined): SearchResult[] {
    const names = new Set(
        [current?.display_name, current?.scientific_name, current?.common_name]
            .map((name) => name?.trim().toLowerCase())
            .filter((name): name is string => Boolean(name))
    );
    if (names.size === 0) return results;
    return results.filter(
        (result) =>
            ![result.id, result.display_name, result.scientific_name, result.common_name].some((name) =>
                names.has(String(name ?? '').trim().toLowerCase())
            )
    );
}

type Translate = (key: string, options: { default: string }) => string;

/**
 * The heading over a species picker's list. Until something is typed the list holds only the
 * species this feeder has recorded (#1175); typing searches every species.
 */
export function speciesPickerHeading(searching: boolean, translate: Translate): string {
    return searching
        ? translate('dashboard.review_session.all_species', { default: 'All species' })
        : translate('dashboard.review_session.seen_here', { default: 'Seen at this feeder' });
}

interface FeederSpeciesState {
    loading: boolean;
    failed: boolean;
    /** How many species the feeder list held before the capture's own species was left out. */
    recordedCount: number;
}

/** What the opening list says when it has no rows to offer, always pointing at the search. */
export function feederSpeciesEmptyNote(state: FeederSpeciesState, translate: Translate): string {
    if (state.loading) return translate('common.loading', { default: 'Loading…' });
    if (state.failed) {
        return translate('dashboard.review_session.suggestions_unavailable', {
            default: "Couldn't load this feeder's species. Search the full list above."
        });
    }
    return state.recordedCount > 0
        ? translate('dashboard.review_session.no_other_suggestions', {
              default: 'No other species recorded yet. Search the full list above.'
          })
        : translate('dashboard.review_session.no_suggestions', {
              default: 'No species recorded yet. Search the full list above.'
          });
}
