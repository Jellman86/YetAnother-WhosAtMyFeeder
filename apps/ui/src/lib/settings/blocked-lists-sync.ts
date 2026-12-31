import type { BlockedSpeciesEntry, SettingsUpdate } from '../api/settings';
import { blockedSpeciesKey, mergeBlockedSpeciesEntries } from './blocked-species';

/**
 * The two blocked lists, structured species and older free-text labels, and the species held for
 * review (#1389), which is edited beside them and changed from the species page the same way.
 */
export interface BlockedLists {
    labels: string[];
    species: BlockedSpeciesEntry[];
    held: BlockedSpeciesEntry[];
}

const BLOCKED_LIST_FIELDS = new Set(['blocked_labels', 'blocked_species', 'held_species', 'classification']);

/**
 * Whether a `settings_updated` notice may have changed the blocked lists. Block this species and
 * its Undo name `blocked_species`, and holding a species names `held_species`. Config imports name the whole classification section.
 * A notice that names nothing may have changed anything.
 */
export function blockedListsMayHaveChanged(changedFields: readonly string[] | null): boolean {
    return changedFields === null || changedFields.some((field) => BLOCKED_LIST_FIELDS.has(field));
}

/** Whether the form's lists differ from the ones it was filled with. */
export function blockedListsEdited(form: BlockedLists, filledWith: BlockedLists): boolean {
    return JSON.stringify(form.labels) !== JSON.stringify(filledWith.labels)
        || JSON.stringify(form.species) !== JSON.stringify(filledWith.species)
        || JSON.stringify(form.held) !== JSON.stringify(filledWith.held);
}

/** The blocked lists as the server gave them, and as the editor shows them. */
export interface BlockedListsRead {
    /** What the editor shows: an older label that names exactly one species is offered as it. */
    form: BlockedLists;
    /** As the server gave them; a save says it was edited from these. */
    loaded: BlockedLists;
    /** For a species shown from older labels, by its key: those labels, as saved. */
    labelsBehind: Map<string, string[]>;
}

export function blockedListsRead(
    loaded: BlockedLists,
    migrated: { legacyBlockedLabels: string[]; shownAs: { label: string; entry: BlockedSpeciesEntry }[] }
): BlockedListsRead {
    const labelsBehind = new Map<string, string[]>();
    for (const { label, entry } of migrated.shownAs) {
        const key = blockedSpeciesKey(entry);
        labelsBehind.set(key, [...(labelsBehind.get(key) ?? []), label]);
    }
    return {
        form: {
            labels: [...migrated.legacyBlockedLabels],
            species: mergeBlockedSpeciesEntries([...loaded.species, ...migrated.shownAs.map(({ entry }) => entry)]),
            held: [...loaded.held]
        },
        loaded: { labels: [...loaded.labels], species: [...loaded.species], held: [...loaded.held] },
        labelsBehind
    };
}

type BlockedListsSave = Pick<
    SettingsUpdate,
    'blocked_labels' | 'blocked_species' | 'held_species' | 'blocked_labels_base' | 'blocked_species_base' | 'held_species_base'
>;

/**
 * What a save sends for the blocked lists: only the owner's own additions and removals, applied to
 * the lists as the server gave them, each with that list as its base. The server applies the same
 * changes to the lists saved now, so a change made elsewhere is kept. A list the owner did not edit
 * is not sent at all: the editor offers older labels as species, and sending that view back would
 * re-add a label someone else removed. Removing a species shown from an older label removes that label.
 */
export function blockedListsSave(read: BlockedListsRead, form: BlockedLists): BlockedListsSave {
    const shownKeys = new Set(form.species.map(blockedSpeciesKey));
    const readKeys = new Set(read.form.species.map(blockedSpeciesKey));
    const removedKeys = new Set([...readKeys].filter((key) => !shownKeys.has(key)));
    const addedSpecies = form.species.filter((entry) => !readKeys.has(blockedSpeciesKey(entry)));

    const shownLabels = new Set(form.labels.map((label) => label.trim()));
    const readLabels = new Set(read.form.labels.map((label) => label.trim()));
    const removedLabels = new Set([...readLabels].filter((label) => !shownLabels.has(label)));
    for (const key of removedKeys) {
        for (const label of read.labelsBehind.get(key) ?? []) removedLabels.add(label.trim());
    }
    const addedLabels = form.labels.filter((label) => !readLabels.has(label.trim()));

    const species = [
        ...read.loaded.species.filter((entry) => !removedKeys.has(blockedSpeciesKey(entry))),
        ...addedSpecies
    ];
    const labels = [...read.loaded.labels.filter((label) => !removedLabels.has(label.trim())), ...addedLabels];

    const save: BlockedListsSave = {};
    if (JSON.stringify(labels) !== JSON.stringify(read.loaded.labels)) {
        save.blocked_labels = labels;
        save.blocked_labels_base = [...read.loaded.labels];
    }
    if (JSON.stringify(species) !== JSON.stringify(read.loaded.species)) {
        save.blocked_species = species;
        save.blocked_species_base = [...read.loaded.species];
    }
    if (JSON.stringify(form.held) !== JSON.stringify(read.loaded.held)) {
        save.held_species = [...form.held];
        save.held_species_base = [...read.loaded.held];
    }
    return save;
}

/** A save's fields with the blocked lists replaced by what `blockedListsSave` says to send. */
export function withBlockedListsSave(payload: SettingsUpdate, read: BlockedListsRead, form: BlockedLists): SettingsUpdate {
    const rest: SettingsUpdate = { ...payload };
    delete rest.blocked_labels;
    delete rest.blocked_species;
    delete rest.held_species;
    delete rest.blocked_labels_base;
    delete rest.blocked_species_base;
    delete rest.held_species_base;
    return { ...rest, ...blockedListsSave(read, form) };
}
