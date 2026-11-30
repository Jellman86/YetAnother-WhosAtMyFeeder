import type { BlockedSpeciesEntry, BlockedSpeciesLeftovers } from '../api/settings';
import { defaultExplorerQuery, writeExplorerQuery } from '../utils/explorer-query';
import { blockedSpeciesKey, formatBlockedSpeciesLabel } from './blocked-species';

/** One blocked entry that saved captures are still named as. */
export interface BlockedNameLeftoverLine {
    name: string;
    captureCount: number;
    /** The Explorer species filter value that lists those captures. */
    explorerSpecies: string;
}

/**
 * The lines for the list as it stands on the page. The report describes the saved list, so an
 * entry the owner has just removed says nothing, and one just added says nothing until it is saved.
 */
export function blockedNameLeftoverLines(
    blockedSpecies: BlockedSpeciesEntry[],
    blockedLabels: string[],
    report: BlockedSpeciesLeftovers
): BlockedNameLeftoverLine[] {
    const lines: BlockedNameLeftoverLine[] = [];
    for (const entry of blockedSpecies) {
        const key = blockedSpeciesKey(entry);
        const found = report.species.find((item) => blockedSpeciesKey(item) === key);
        if (found) lines.push({ name: formatBlockedSpeciesLabel(entry), captureCount: found.capture_count, explorerSpecies: found.explorer_species });
    }
    for (const label of blockedLabels) {
        const found = report.labels.find((item) => item.label === label);
        if (found) lines.push({ name: label, captureCount: found.capture_count, explorerSpecies: found.explorer_species });
    }
    return lines;
}

/** The Explorer filtered to one species, each capture on its own card. */
export function blockedNameReviewPath(explorerSpecies: string): string {
    const query = { ...defaultExplorerQuery(), speciesFilter: explorerSpecies, groupVisits: false };
    return `/events?${writeExplorerQuery('', query, { owner: true, gardenAvailable: false })}`;
}
