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
    ['location_automatic', 'location_latitude', 'location_longitude', 'location_state', 'location_country'],
    // One row per camera on the page, spread over these lists.
    ['cameras', 'camera_roles', 'garden_cameras', 'garden_motion_cameras'],
    ['llm_provider', 'llm_model'],
    // One choice of three on the page.
    ['display_common_names', 'scientific_name_primary'],
    // A finder is checked on the device beside it, not on the one chosen in another tab.
    ['bird_crop_accurate_detector', 'bird_crop_inference_provider'],
    ['public_access_historical_days_mode', 'public_access_historical_days'],
    ['public_access_media_days_mode', 'public_access_media_historical_days'],
    ['garden_notifications_use_bird_channels', 'garden_notification_channels'],
    ['notifications_mode', 'notifications_notify_on_insert', 'notifications_notify_on_update', 'notifications_delay_until_video'],
    ['inaturalist_default_latitude', 'inaturalist_default_longitude', 'inaturalist_default_place_guess'],
    [
        'notifications_filter_species_mode',
        'notifications_filter_species_whitelist',
        'notifications_filter_species_whitelist_structured',
        'notifications_filter_species_blacklist_structured'
    ]
];

/** `edits` with the rest of every group it touches, as `form` shows them. */
export function withCompanions(edits: Fields, form: Fields): Record<string, unknown> {
    const complete: Record<string, unknown> = { ...edits };
    for (const group of SENT_TOGETHER) {
        if (!group.some((field) => field in edits)) continue;
        for (const field of group) if (form[field] !== undefined) complete[field] = form[field];
    }
    return complete;
}

/**
 * The filled form after something other than its own Save saved `saved` and it was taken in.
 * A field with an edit waiting is measured against the new saved value from now on; any other is
 * whatever the form now shows. Left at its old value, setting a field back would send nothing.
 */
export function filledAfterAdopting(filled: Fields, before: Fields, after: Fields, saved: Fields): Record<string, unknown> {
    const waiting = changedSince(before, filled);
    return { ...filled, ...Object.fromEntries(Object.entries(saved).map(([field, value]) => [field, field in waiting ? value : after[field]])) };
}

/**
 * What a save sends: the fields edited since the form was filled. Sending the whole form would
 * put this page's older copy of every other setting back over a change made in another tab.
 *
 * A field that already equals the saved copy is left out too, because something other than this
 * form saved it and put it there (activating a model, the setup guide, connecting iNaturalist).
 */
export function editedFields(form: Fields, filled: Fields, saved: Fields): Record<string, unknown> {
    const edited = Object.fromEntries(Object.entries(changedSince(form, filled)).filter(([field, value]) => !same(value, saved[field])));
    return withCompanions(edited, form);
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
        species: replay<BlockedSpeciesEntry>(blockedSpeciesKey, before.species, now.species, onto.species),
        held: replay<BlockedSpeciesEntry>(blockedSpeciesKey, before.held, now.held, onto.held)
    };
}
