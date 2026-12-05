import type { LeaderboardPortrait } from '../api';
import type { SourceMode } from './source-metrics';
import { countForMode } from './source-metrics';
import { isUnknownBirdSpecies } from './species-palette';
import { distinctSeriesLabels } from '../utils/distinct-series-labels';

/** One species at the top of the leaderboard: what it is, how it stands, and what to show for it. */
export interface ShowcaseRow {
    key: string;
    /** Its place in the rankings table, so the reel and the table never disagree. */
    rank: number;
    displayName: string;
    subName: string | null;
    count: number;
    /** This feeder's own crop, a path served by the reel's image route. */
    photo: string | null;
    /** The visit that crop is from, so a small slot can ask the reel's route for the tile size. */
    photoEvent: string | null;
    /** The species' scientific name and taxon, so a capture is matched to it whatever the naming mode. */
    scientificName: string | null;
    taxaId: number | null;
    /** The species' reference image from the taxonomy cache, and where it came from. */
    reference: string | null;
    /** Probably a misidentification: only the camera backs it and nobody reported it nearby. */
    flagged: boolean;
}

/** The subset of a leaderboard table row the showcase needs. */
export interface ShowcaseSource {
    species: string;
    scientific_name?: string | null;
    taxa_id?: number | null;
    displayName: string;
    subName: string | null;
}

export interface ReferenceImage {
    url: string | null;
    source: string | null;
}

/** How many species the share bar names before it sums the rest. */
const SPOTLIGHT_LIST = 6;

/** Every ranking row shows this feeder's own crop where there is one: as many as the portraits route gives (its maximum). */
export const RANKING_PORTRAITS = 24;

/**
 * Match a species' own photograph to its row. The taxon is the identity when both sides
 * carry one; otherwise the names, which the leaderboard writes the same way on both routes.
 */
export function portraitFor(row: ShowcaseSource, portraits: LeaderboardPortrait[]): LeaderboardPortrait | null {
    const byTaxon = row.taxa_id ? portraits.find((portrait) => portrait.taxa_id === row.taxa_id) : undefined;
    if (byTaxon) return byTaxon;
    const names = new Set(
        [row.species, row.scientific_name, row.displayName, row.subName]
            .filter((name): name is string => typeof name === 'string' && name.trim() !== '')
            .map((name) => name.trim().toLowerCase())
    );
    const byName = portraits.find(
        (portrait) =>
            names.has(portrait.species.trim().toLowerCase()) ||
            (portrait.scientific_name ? names.has(portrait.scientific_name.trim().toLowerCase()) : false)
    );
    return byName ?? null;
}

export function buildShowcaseRows<T extends ShowcaseSource>(
    rows: T[],
    options: {
        sourceMode: SourceMode;
        portraits: LeaderboardPortrait[];
        referenceFor: (species: string) => ReferenceImage;
        isFlagged?: (row: T) => boolean;
        limit?: number;
    }
): ShowcaseRow[] {
    const limit = options.limit ?? rows.length;
    const ranked = rows.slice(0, limit);
    const labels = distinctSeriesLabels(ranked.map((row) => ({ name: row.displayName, qualifier: row.scientific_name })));
    const nameUses = new Map<string, number>();
    for (const row of ranked) nameUses.set(row.species, (nameUses.get(row.species) ?? 0) + 1);
    return ranked.map((row, index) => {
        // The row's name is translated, so two taxa can share it. Only the scientific name then says which.
        const key = (nameUses.get(row.species) ?? 0) > 1 ? row.scientific_name || row.species : row.species;
        const reference = options.referenceFor(key);
        const portrait = portraitFor(row, options.portraits);
        const metricRow = row as unknown as Parameters<typeof countForMode>[0];
        return {
            key,
            rank: index + 1,
            displayName: labels[index],
            // A label that now carries the scientific name need not repeat it underneath.
            subName: labels[index] !== row.displayName && row.subName === row.scientific_name ? null : row.subName,
            count: countForMode(metricRow, options.sourceMode),
            photo: portrait?.image_url ?? null,
            photoEvent: portrait?.frigate_event ?? null,
            scientificName: row.scientific_name ?? null,
            taxaId: row.taxa_id ?? null,
            reference: reference.url,
            flagged: options.isFlagged?.(row) ?? false
        };
    });
}

/**
 * The ranked rows split the way the spotlight shows them. Flagged species (probably
 * misidentifications) never take a place in the tour or the list; they are named apart so
 * they can be checked. Unknown Bird is not a species and never takes a named slot; when
 * included it gets its own segment. Every other named species past the list is summed, not dropped.
 */
export function spotlightGroups(rows: ShowcaseRow[], listSize = SPOTLIGHT_LIST) {
    const trusted = rows.filter((row) => !row.flagged);
    const named = trusted.filter((row) => !isUnknownBirdSpecies(row.key));
    const unknown = trusted.find((row) => isUnknownBirdSpecies(row.key)) ?? null;
    const list = named.slice(0, listSize);
    const others = named.slice(listSize);
    return {
        list,
        unknown,
        others: { species: others.length, count: others.reduce((sum, row) => sum + row.count, 0), members: others.map((row) => row.key) },
        checks: rows.filter((row) => row.flagged)
    };
}

export interface ShareSegment {
    key: string;
    kind: 'species' | 'others' | 'checks';
    count: number;
    percent: number;
}

/**
 * The share bar: one segment per listed species, then Unknown Bird when included, then everyone
 * else, then the species that need a check. Percentages are of every ranked count, so the segments
 * fill the bar exactly and nothing is quietly left out.
 */
export function shareSegments(rows: ShowcaseRow[], listSize = SPOTLIGHT_LIST): ShareSegment[] {
    const total = rows.reduce((sum, row) => sum + row.count, 0);
    if (total <= 0) return [];
    const { list, unknown, others, checks } = spotlightGroups(rows, listSize);
    const share = (count: number) => (count / total) * 100;
    const segments: ShareSegment[] = list.map((row) => ({
        key: row.key,
        kind: 'species',
        count: row.count,
        percent: share(row.count)
    }));
    if (unknown && unknown.count > 0) {
        segments.push({ key: unknown.key, kind: 'species', count: unknown.count, percent: share(unknown.count) });
    }
    if (others.count > 0) segments.push({ key: 'others', kind: 'others', count: others.count, percent: share(others.count) });
    const checkCount = checks.reduce((sum, row) => sum + row.count, 0);
    if (checkCount > 0) segments.push({ key: 'checks', kind: 'checks', count: checkCount, percent: share(checkCount) });
    return segments;
}
