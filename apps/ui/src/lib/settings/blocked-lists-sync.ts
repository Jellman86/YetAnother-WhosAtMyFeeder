import type { BlockedSpeciesEntry } from '../api/settings';

/** The two blocked lists: structured species and older free-text labels. */
export interface BlockedLists {
    labels: string[];
    species: BlockedSpeciesEntry[];
}

const BLOCKED_LIST_FIELDS = new Set(['blocked_labels', 'blocked_species', 'classification']);

/**
 * Whether a `settings_updated` notice may have changed the blocked lists. Block this species and
 * its Undo name `blocked_species`. Config imports name the whole classification section.
 * A notice that names nothing may have changed anything.
 */
export function blockedListsMayHaveChanged(changedFields: readonly string[] | null): boolean {
    return changedFields === null || changedFields.some((field) => BLOCKED_LIST_FIELDS.has(field));
}

/** Whether the form's lists differ from the ones it was filled with. */
export function blockedListsEdited(form: BlockedLists, filledWith: BlockedLists): boolean {
    return JSON.stringify(form.labels) !== JSON.stringify(filledWith.labels)
        || JSON.stringify(form.species) !== JSON.stringify(filledWith.species);
}

/**
 * What a save says its lists were edited from: the lists as the server gave them. The server then
 * applies only this form's additions and removals, so a change made elsewhere meanwhile is kept.
 */
export function blockedListBases(loaded: BlockedLists): {
    blocked_labels_base: string[];
    blocked_species_base: BlockedSpeciesEntry[];
} {
    return { blocked_labels_base: [...loaded.labels], blocked_species_base: [...loaded.species] };
}
