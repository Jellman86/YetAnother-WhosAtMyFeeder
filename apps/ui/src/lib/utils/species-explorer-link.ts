import type { LeaderboardSpan } from '../api';
import { validateCustomDateRange, type CustomDateRange } from './custom-date-range';
import { defaultExplorerQuery, MAX_SPECIES_LENGTH, writeExplorerQuery } from './explorer-query';

/** Canonical Explorer filter alias for unidentified bird detections. */
const UNKNOWN_BIRD_FILTER = 'Unknown Bird';

export interface SpeciesExplorerIdentity {
    isUnknownBird: boolean;
    /** Scientific name from the feeder's local stats record. */
    statsScientificName?: string | null;
    /** Scientific name supplied by the surface that opened the modal. */
    openedScientificName?: string | null;
    /** Stored species name from local stats (fallback for unmapped custom labels). */
    statsSpeciesName?: string | null;
}

/** The Leaderboard time window that opened a species detail modal. */
export interface SpeciesExplorerWindow {
    span: NonNullable<LeaderboardSpan>;
    /** Inclusive YYYY-MM-DD bounds when `span` is `'custom'`. */
    customRange?: CustomDateRange | null;
}

export interface SpeciesExplorerTarget {
    speciesFilter: string;
    window?: SpeciesExplorerWindow | null;
}

type SpeciesExplorerLinkWindow =
    | { kind: 'all' }
    | { kind: 'today' }
    | { kind: '24h' }
    | { kind: 'week' }
    | { kind: 'month' }
    | { kind: 'custom'; start: string; end: string };

export interface SpeciesExplorerLink {
    /** App-relative Explorer path (`/events?...`) ready for `toAppPath` or `onNavigate`. */
    path: string;
    /** The exact window encoded in `path`, keeping the visible label honest with the URL. */
    window: SpeciesExplorerLinkWindow;
}

function sanitizeSpeciesFilter(value: string | null | undefined): string | null {
    const trimmed = value?.trim() ?? '';
    if (!trimmed || trimmed.length > MAX_SPECIES_LENGTH || /[\u0000-\u001f\u007f]/.test(trimmed)) {
        return null;
    }
    return trimmed;
}

/**
 * Picks a language-independent, unambiguous Explorer `species` filter value.
 *
 * Scientific names come first so localized UI languages and shared owner custom names resolve
 * cleanly to the exact species; unmapped local labels fall back to the stored `species_name`.
 */
export function resolveSpeciesExplorerFilter(identity: SpeciesExplorerIdentity): string | null {
    if (identity.isUnknownBird) return UNKNOWN_BIRD_FILTER;
    for (const candidate of [
        identity.statsScientificName,
        identity.openedScientificName,
        identity.statsSpeciesName
    ]) {
        const clean = sanitizeSpeciesFilter(candidate);
        if (clean) return clean;
    }
    return null;
}

function mapLeaderboardWindow(window: SpeciesExplorerWindow | null | undefined): SpeciesExplorerLinkWindow {
    if (!window || window.span === 'all') return { kind: 'all' };
    if (window.span === 'today') return { kind: 'today' };
    if (window.span === 'day') return { kind: '24h' };
    if (window.span === 'week') return { kind: 'week' };
    if (window.span === 'month') return { kind: 'month' };
    if (window.span === 'custom' && window.customRange) {
        const check = validateCustomDateRange(window.customRange.start, window.customRange.end);
        if (check.status === 'valid') {
            return { kind: 'custom', start: check.range.start, end: check.range.end };
        }
    }
    return { kind: 'all' };
}

/**
 * Builds an Explorer link filtered to one bird species and an optional Leaderboard time window.
 *
 * Always names `visitors=birds` so a browser that previously left Explorer on Garden animals
 * still opens bird visits instead of ignoring the species filter, and never writes owner-only keys.
 */
export function buildSpeciesExplorerLink(target: SpeciesExplorerTarget): SpeciesExplorerLink | null {
    const cleanSpecies = sanitizeSpeciesFilter(target.speciesFilter);
    if (!cleanSpecies) return null;

    const mapped = mapLeaderboardWindow(target.window);
    const query = {
        ...defaultExplorerQuery(),
        subjects: 'birds' as const,
        speciesFilter: cleanSpecies,
        datePreset: mapped.kind,
        customStartDate: mapped.kind === 'custom' ? mapped.start : '',
        customEndDate: mapped.kind === 'custom' ? mapped.end : ''
    };
    const search = writeExplorerQuery('', query, { owner: false, gardenAvailable: true });
    return {
        path: `/events?${search}`,
        window: mapped
    };
}
