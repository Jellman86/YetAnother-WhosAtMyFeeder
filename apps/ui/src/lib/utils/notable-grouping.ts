import { countKnownEbirdPlaces, mergeAndGroupEbirdSightings, type EbirdSightingLike } from './ebird-sightings';

/**
 * Fold repeated reports of one species into a single card.
 *
 * eBird returns one observation per checklist, so a rarity seen by four people
 * at the same reserve on the same morning arrives as four identical rows. One
 * card per species says the same thing with room to say how many saw it and
 * where, which is the part a person actually wants to know.
 */
export interface NotableObservationLike extends EbirdSightingLike {
    thumbnail_url?: string | null;
}

export interface NotableSpeciesGroup<T extends NotableObservationLike> {
    key: string;
    /** The most recent report; its names and thumbnail front the card. */
    latest: T;
    reports: number;
    /** Distinct known places (with a location ID, name, or coordinates), matching the species modal count. */
    placeCount: number;
    locations: string[];
    /** Every individual checklist in this group, kept so the species card can show them all. */
    observations: T[];
    thumbnail_url: string | null;
}

function keyFor(observation: NotableObservationLike): string {
    const scientific = (observation.scientific_name ?? '').trim().toLowerCase();
    if (scientific) return `sci:${scientific}`;
    const common = (observation.common_name ?? '').trim().toLowerCase();
    if (common) return `name:${common}`;
    return `code:${(observation.species_code ?? '').trim().toLowerCase()}`;
}

export function groupNotableObservations<T extends NotableObservationLike>(observations: T[]): NotableSpeciesGroup<T>[] {
    const bySpecies = new Map<string, T[]>();
    for (const observation of observations) {
        const key = keyFor(observation);
        const bucket = bySpecies.get(key);
        if (bucket) {
            bucket.push(observation);
        } else {
            bySpecies.set(key, [observation]);
        }
    }

    // First appearance order: eBird already lists the newest species first.
    const groups: NotableSpeciesGroup<T>[] = [];
    for (const [key, speciesObservations] of bySpecies.entries()) {
        // Use the same deduplication, timestamp ordering, and place grouping as the species modal
        // so Dashboard counts ("19 reports · 7 places") never disagree with the card it opens (#1173).
        const locationGroups = mergeAndGroupEbirdSightings(null, speciesObservations);
        const mergedObservations = locationGroups.flatMap((place) => place.checklists);
        const latest = locationGroups[0]?.latest ?? speciesObservations[0];
        const thumbnailUrl =
            speciesObservations.find((obs) => Boolean(obs.thumbnail_url))?.thumbnail_url ?? null;

        // Preserve first-appearance order of named places while matching location IDs strictly before names.
        const locations: string[] = [];
        const seenPlaceKeys = new Set<string>();
        const placeNameByKey = new Map(locationGroups.map((place) => [place.key, place.locationName]));
        for (const obs of speciesObservations) {
            const obsLocId = (obs.location_id ?? '').trim();
            const obsName = (obs.location_name ?? '').trim().toLowerCase();
            let matchedPlace = obsLocId
                ? locationGroups.find((place) => place.key === `loc:${obsLocId}`)
                : undefined;
            if (!matchedPlace && !obsLocId && obsName) {
                matchedPlace = locationGroups.find((place) => place.key === `name:${obsName}`);
                if (!matchedPlace) {
                    const namedMatches = locationGroups.filter(
                        (place) => place.locationName.trim().toLowerCase() === obsName
                    );
                    if (namedMatches.length === 1) {
                        matchedPlace = namedMatches[0];
                    }
                }
            }
            if (!matchedPlace || seenPlaceKeys.has(matchedPlace.key)) continue;
            seenPlaceKeys.add(matchedPlace.key);
            const label = placeNameByKey.get(matchedPlace.key) ?? '';
            if (label) locations.push(label);
        }
        for (const place of locationGroups) {
            if (seenPlaceKeys.has(place.key)) continue;
            seenPlaceKeys.add(place.key);
            if (place.locationName) locations.push(place.locationName);
        }

        groups.push({
            key,
            latest,
            reports: mergedObservations.length,
            placeCount: countKnownEbirdPlaces(locationGroups),
            locations,
            observations: mergedObservations,
            thumbnail_url: thumbnailUrl
        });
    }
    return groups;
}
