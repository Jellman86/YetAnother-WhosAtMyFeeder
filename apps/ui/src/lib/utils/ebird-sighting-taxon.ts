/**
 * Decide when eBird recent-sighting rows need to name the taxon each report was entered under (#1173).
 *
 * A subspecies group card (such as "Fox Sparrow (Red)", code `foxsp1`) queries eBird at the parent
 * species level (`foxspa`), so the answer can mix group reports with species-level or other group
 * reports. Naming each report's taxon when any returned report differs from the card keeps plain
 * single-species cards quiet while preventing species-level reports from posing as the group.
 */
export interface EbirdReportTaxon {
    species_code?: string | null;
    common_name?: string | null;
    scientific_name?: string | null;
}

export interface EbirdTaxonContext {
    /** The eBird code the card asked for (e.g. `foxsp1`), when opened from an eBird report. */
    requestedCode?: string | null;
    /** The eBird species code the backend actually searched (e.g. `foxspa` via `reportAs`). */
    searchedCode?: string | null;
    /** The scientific name shown on the card, when known. */
    cardScientificName?: string | null;
    /** True when the backend fell back to general nearby sightings because no species code matched. */
    generalFallback?: boolean;
}

function normalize(value?: string | null): string {
    return (value ?? '').trim().toLowerCase();
}

export function ebirdReportTaxonName(
    observation: EbirdReportTaxon,
    showCommon: boolean,
    preferSci: boolean
): string | null {
    const common = observation.common_name?.trim() || null;
    const scientific = observation.scientific_name?.trim() || null;
    if (!showCommon || preferSci) return scientific || common;
    return common || scientific;
}

export function shouldShowEbirdReportTaxa(
    observations: readonly EbirdReportTaxon[],
    context: EbirdTaxonContext
): boolean {
    if (observations.length === 0) return false;
    const hasNamedObservation = observations.some((obs) => Boolean(obs.common_name?.trim() || obs.scientific_name?.trim()));
    if (!hasNamedObservation) return false;
    if (context.generalFallback) return true;

    const requestedCode = normalize(context.requestedCode);
    const searchedCode = normalize(context.searchedCode);
    const broadenedSearch = Boolean(requestedCode && searchedCode && requestedCode !== searchedCode);
    const cardScientificName = normalize(context.cardScientificName);
    const distinctCodes = new Set<string>();

    for (const obs of observations) {
        const obsCode = normalize(obs.species_code);
        if (obsCode) distinctCodes.add(obsCode);

        if (requestedCode && obsCode) {
            if (obsCode !== requestedCode) return true;
            continue;
        }

        if (broadenedSearch && !obsCode) {
            return true;
        }

        const obsScientificName = normalize(obs.scientific_name);
        if (cardScientificName && obsScientificName && obsScientificName !== cardScientificName) {
            return true;
        }
    }

    return distinctCodes.size > 1;
}
