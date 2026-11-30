import { isCorroborated, type SpeciesEvidence } from './evidence';

/** The leaderboard's placeholder for visits the model could not name. */
const UNKNOWN_BIRD_ROW = 'Unknown Bird';

export interface StandingSpecies {
    /** The named species in the window. */
    count: number;
    /** Of those, the ones more than the camera stands behind. */
    corroborated: number;
    /** Every named species' evidence was read, so the rest are known to be the camera alone. */
    evidenceKnown: boolean;
}

/**
 * The Species figures beside the rankings. An Unknown bird is not a species: its row shows in the
 * table when Include Unknown bird is ticked, but it is never counted as one, so Species means the
 * same here as on the Dashboard (#1146).
 */
export function standingSpecies<Row extends { species: string }>(
    rows: readonly Row[],
    evidenceOf: (row: Row) => SpeciesEvidence
): StandingSpecies {
    const evidence = rows.filter((row) => row.species !== UNKNOWN_BIRD_ROW).map(evidenceOf);
    return {
        count: evidence.length,
        corroborated: evidence.filter(isCorroborated).length,
        evidenceKnown: evidence.length > 0 && evidence.every((item) => item !== 'unknown')
    };
}
