import type { BlockedSpeciesEntry } from '../api/settings';
import type { BlockedLists } from './blocked-lists-sync';
import { blockedSpeciesKey } from './blocked-species';

type Fields = Readonly<Record<string, unknown>>;

const same = (a: unknown, b: unknown): boolean => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** The fields of `now` that differ from `before`, both named as a save sends them. */
export function changedSince(now: Fields, before: Fields): Record<string, unknown> {
    return Object.fromEntries(Object.entries(now).filter(([field, value]) => value !== undefined && !same(value, before[field])));
}

/** Settings that only make sense together: editing one sends them all, never half of each page's. */
const SENT_TOGETHER: readonly (readonly string[])[] = [
    ['location_latitude', 'location_longitude', 'location_state', 'location_country'],
    ['llm_provider', 'llm_model'],
    ['inaturalist_default_latitude', 'inaturalist_default_longitude', 'inaturalist_default_place_guess'],
    [
        'notifications_filter_species_mode',
        'notifications_filter_species_whitelist',
        'notifications_filter_species_whitelist_structured',
        'notifications_filter_species_blacklist_structured'
    ]
];

/**
 * What a save sends: the fields edited since the form was filled. Sending the whole form would
 * put this page's older copy of every other setting back over a change made in another tab.
 *
 * A field that already equals the saved copy is left out too, because something other than this
 * form saved it and put it there (activating a model, the setup guide, connecting iNaturalist).
 */
export function editedFields(form: Fields, filled: Fields, saved: Fields): Record<string, unknown> {
    const edited = Object.fromEntries(Object.entries(changedSince(form, filled)).filter(([field, value]) => !same(value, saved[field])));
    for (const group of SENT_TOGETHER) {
        if (!group.some((field) => field in edited)) continue;
        for (const field of group) if (form[field] !== undefined) edited[field] = form[field];
    }
    return edited;
}

/** `onto`, with the additions and removals that turned `before` into `now`. */
export function replayListEdits(before: BlockedLists, now: BlockedLists, onto: BlockedLists): BlockedLists {
    const replay = <T>(key: (entry: T) => string, from: T[], to: T[], target: T[]): T[] => {
        const fromKeys = new Set(from.map(key));
        const toKeys = new Set(to.map(key));
        const kept = target.filter((entry) => !fromKeys.has(key(entry)) || toKeys.has(key(entry)));
        const keptKeys = new Set(kept.map(key));
        return [...kept, ...to.filter((entry) => !fromKeys.has(key(entry)) && !keptKeys.has(key(entry)))];
    };
    return {
        labels: replay((label: string) => label.trim(), before.labels, now.labels, onto.labels),
        species: replay<BlockedSpeciesEntry>(blockedSpeciesKey, before.species, now.species, onto.species)
    };
}
