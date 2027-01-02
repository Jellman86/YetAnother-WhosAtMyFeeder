/**
 * Values read from an address. An address is untrusted, so anything that is not a value the page
 * itself could have written is ignored.
 */

// Catalogue ids are SQLite integers; anything this large is not one the catalogue gave out.
const MAX_TAXON_ID = 2_147_483_647;

export function oneOf<T extends string>(value: string | null, allowed: readonly T[]): T | null {
    return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : null;
}

export function flag(value: string | null): boolean {
    return value === '1' || value === 'true';
}

export function taxonId(value: string | null): number | null {
    if (!value || !/^\d+$/.test(value)) return null;
    const id = Number(value);
    return id >= 1 && id <= MAX_TAXON_ID ? id : null;
}
