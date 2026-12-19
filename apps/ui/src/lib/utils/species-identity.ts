import type { Detection } from '../api';

type SpeciesIdentity = Pick<Partial<Detection>, 'taxa_id' | 'scientific_name' | 'category_name'>;

function token(value: string | null | undefined): string {
    return typeof value === 'string' ? value.trim().toLowerCase() : '';
}

/** Whether two readings name one species, by the strongest identity both carry; null when they share none. */
function compareSpecies(left: SpeciesIdentity | undefined, right: SpeciesIdentity): boolean | null {
    if (!left) return null;
    if (left.taxa_id != null && right.taxa_id != null) return left.taxa_id === right.taxa_id;
    for (const field of ['scientific_name', 'category_name'] as const) {
        const [a, b] = [token(left[field]), token(right[field])];
        if (a && b) return a === b;
    }
    return null;
}

export function isSameSpecies(left: SpeciesIdentity | undefined, right: SpeciesIdentity): boolean {
    return compareSpecies(left, right) === true;
}

/** True only when both name a species and it differs; an edit that says nothing about the bird does not. */
export function namesAnotherSpecies(left: SpeciesIdentity | undefined, right: SpeciesIdentity): boolean {
    return compareSpecies(left, right) === false;
}
