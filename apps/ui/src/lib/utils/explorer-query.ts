import { firstOfLastDays, toLocalYMD } from './date-only';
import type { ExplorerSubjects, GardenReview } from './garden-explorer';

/**
 * The Explorer's filters as an address, so reloading, going back or sharing a link opens the
 * same view.
 *
 * The address is untrusted: anything a link names that is not a value the rail could choose is
 * ignored, never sent on. Owner-only filters are read and written for the owner alone. Keys the
 * Explorer does not own (a shared clip's `event`, `share` and `video`) are left as they are.
 */

export type ExplorerDatePreset = 'all' | '24h' | 'today' | 'week' | 'month' | 'custom';

export interface ExplorerQuery {
    /** Null when the link does not say, so this device's own choice applies. */
    subjects: ExplorerSubjects | null;
    gardenReview: GardenReview;
    datePreset: ExplorerDatePreset;
    customStartDate: string;
    customEndDate: string;
    speciesFilter: string;
    /** A catalogue taxon chosen in the search: species at or beneath it. Never set beside a species. */
    taxonFilter: number | null;
    cameraFilter: string;
    favoritesOnly: boolean;
    audioConfirmedOnly: boolean;
    multipleSpeciesOnly: boolean;
    /** Owner-only: records an owner named a species for. */
    ownerConfirmedOnly: boolean;
    showHidden: boolean;
    /** Visits (one bird's stay) or every capture on its own. */
    groupVisits: boolean;
    page: number;
}

export interface ExplorerQueryAccess {
    owner: boolean;
    /** Whether Garden animals are readable here; until that is known, Garden keys are left alone. */
    gardenAvailable: boolean;
}

const OWNED_KEYS = ['visitors', 'review', 'date', 'start', 'end', 'species', 'taxon', 'camera', 'favorites', 'audio', 'multiple', 'confirmed', 'hidden', 'show', 'page'] as const;
const GARDEN_KEYS = new Set<string>(['visitors', 'review']);
const SUBJECTS: readonly ExplorerSubjects[] = ['birds', 'garden', 'all'];
const REVIEWS: readonly GardenReview[] = ['pending', 'confirmed', 'dismissed'];
export const EXPLORER_DATE_PRESETS: readonly ExplorerDatePreset[] = ['all', '24h', 'today', 'week', 'month', 'custom'];
// The API refuses longer camera names, and no species value comes near this.
const MAX_NAME_LENGTH = 128;
export const MAX_SPECIES_LENGTH = 256;
const MAX_PAGE = 100_000;
// Catalogue ids are SQLite integers; anything this large is not one the catalogue gave out.
const MAX_TAXON_ID = 2_147_483_647;

export function defaultExplorerQuery(): ExplorerQuery {
    return {
        subjects: null,
        gardenReview: 'reviewable',
        datePreset: 'all',
        customStartDate: '',
        customEndDate: '',
        speciesFilter: '',
        taxonFilter: null,
        cameraFilter: '',
        favoritesOnly: false,
        audioConfirmedOnly: false,
        multipleSpeciesOnly: false,
        ownerConfirmedOnly: false,
        showHidden: false,
        groupVisits: true,
        page: 1
    };
}

function oneOf<T extends string>(value: string | null, allowed: readonly T[]): T | null {
    return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : null;
}

function flag(value: string | null): boolean {
    return value === '1' || value === 'true';
}

/** A name as the rail would hold it: printable, trimmed and of a length the API accepts. */
function name(value: string | null, maxLength: number): string {
    const trimmed = value?.trim() ?? '';
    if (!trimmed || trimmed.length > maxLength || /[\u0000-\u001f\u007f]/.test(trimmed)) return '';
    return trimmed;
}

/** A real calendar day written YYYY-MM-DD, as a date input gives it. */
function calendarDay(value: string | null): string {
    if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return '';
    const [year, month, day] = value.split('-').map(Number);
    const date = new Date(Date.UTC(year, month - 1, day));
    return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day ? value : '';
}

function taxonId(value: string | null): number | null {
    if (!value || !/^\d+$/.test(value)) return null;
    const id = Number(value);
    return id >= 1 && id <= MAX_TAXON_ID ? id : null;
}

function pageNumber(value: string | null): number {
    if (!value || !/^\d+$/.test(value)) return 1;
    const page = Number(value);
    return page >= 1 && page <= MAX_PAGE ? page : 1;
}

export function parseExplorerQuery(search: string | URLSearchParams, access: Pick<ExplorerQueryAccess, 'owner'>): ExplorerQuery {
    const params = typeof search === 'string' ? new URLSearchParams(search) : search;
    const query = defaultExplorerQuery();
    query.subjects = oneOf(params.get('visitors'), SUBJECTS);
    // Visitors see confirmed animals only, so a shared review link cannot label their view.
    if (access.owner) query.gardenReview = oneOf(params.get('review'), REVIEWS) ?? 'reviewable';

    let start = calendarDay(params.get('start'));
    let end = calendarDay(params.get('end'));
    // A window that ends before it starts cannot be what was meant.
    if (start && end && start > end) {
        start = '';
        end = '';
    }
    const preset = oneOf(params.get('date'), EXPLORER_DATE_PRESETS);
    query.datePreset = preset ?? (start || end ? 'custom' : 'all');
    if (query.datePreset === 'custom') {
        query.customStartDate = start;
        query.customEndDate = end;
    }

    query.speciesFilter = name(params.get('species'), MAX_SPECIES_LENGTH);
    query.taxonFilter = query.speciesFilter ? null : taxonId(params.get('taxon'));
    query.cameraFilter = name(params.get('camera'), MAX_NAME_LENGTH);
    query.favoritesOnly = flag(params.get('favorites'));
    query.audioConfirmedOnly = flag(params.get('audio'));
    if (access.owner) {
        query.multipleSpeciesOnly = flag(params.get('multiple'));
        query.ownerConfirmedOnly = flag(params.get('confirmed'));
        query.showHidden = flag(params.get('hidden'));
    }
    query.groupVisits = params.get('show') !== 'captures';
    query.page = pageNumber(params.get('page'));
    return query;
}

/**
 * The address search for this view: the keys other features own kept, the Explorer's replaced.
 * Returns the search without its leading `?`, empty when nothing is chosen.
 */
export function writeExplorerQuery(current: string | URLSearchParams, query: ExplorerQuery, access: ExplorerQueryAccess): string {
    const params = new URLSearchParams(current);
    for (const key of OWNED_KEYS) {
        if (GARDEN_KEYS.has(key) && !access.gardenAvailable) continue;
        params.delete(key);
    }
    if (access.gardenAvailable && query.subjects) {
        params.set('visitors', query.subjects);
        if (access.owner && query.subjects === 'garden' && query.gardenReview !== 'reviewable') params.set('review', query.gardenReview);
    }
    if (query.datePreset !== 'all') params.set('date', query.datePreset);
    if (query.datePreset === 'custom') {
        if (query.customStartDate) params.set('start', query.customStartDate);
        if (query.customEndDate) params.set('end', query.customEndDate);
    }
    if (query.speciesFilter) params.set('species', query.speciesFilter);
    else if (query.taxonFilter) params.set('taxon', String(query.taxonFilter));
    if (query.cameraFilter) params.set('camera', query.cameraFilter);
    if (query.favoritesOnly) params.set('favorites', '1');
    if (query.audioConfirmedOnly) params.set('audio', '1');
    if (access.owner && query.multipleSpeciesOnly) params.set('multiple', '1');
    if (access.owner && query.ownerConfirmedOnly) params.set('confirmed', '1');
    if (access.owner && query.showHidden) params.set('hidden', '1');
    if (!query.groupVisits) params.set('show', 'captures');
    if (query.page > 1) params.set('page', String(query.page));
    return params.toString();
}

/**
 * Whether the owner's own change to a record (a new species, a favourite, hiding it) must re-read the
 * page; a change heard over the live stream never does (`explorer-live.ts`).
 * Grouped visits can join or split; a filtered capture list can gain or lose the record, and its
 * count with it. An unfiltered capture list is patched in place, and a selection is left alone.
 */
export function rereadsAfterRecordChange(
    view: Pick<ExplorerQuery, 'groupVisits' | 'speciesFilter' | 'taxonFilter' | 'favoritesOnly' | 'audioConfirmedOnly' | 'multipleSpeciesOnly' | 'ownerConfirmedOnly' | 'showHidden'> & { selectionMode: boolean }
): boolean {
    if (view.selectionMode) return false;
    if (view.groupVisits) return true;
    return Boolean(
        view.speciesFilter || view.taxonFilter !== null || view.favoritesOnly || view.audioConfirmedOnly
            || view.multipleSpeciesOnly || view.ownerConfirmedOnly || view.showHidden
    );
}

const ROLLING_DAY_MS = 24 * 60 * 60 * 1000;

/** The window one Explorer read covers, as the history reads ask for it and as two instants. */
export interface ExplorerWindow {
    /** Calendar days for the day presets; exact instants for the last 24 hours, which no day can state. */
    request: { startDate?: string; endDate?: string; startTime?: string; endTime?: string };
    /** The same window as instants, for the Garden, heard-call and timeline reads; null where open. */
    start: Date | null;
    end: Date | null;
}

/** Local midnight of a day, or its last instant, as a date input's YYYY-MM-DD names it. */
function localDayBound(day: string | undefined, end: boolean): Date | null {
    if (!day) return null;
    const bound = new Date(`${day}T${end ? '23:59:59.999' : '00:00:00'}`);
    return Number.isNaN(bound.getTime()) ? null : bound;
}

/**
 * The window for a preset at `now`. The caller fixes `now` once per read, so the visits, the
 * captures, their count, Garden and the heard calls all share one last 24 hours.
 */
/** How many calendar days each named period holds, today included. */
const PRESET_CALENDAR_DAYS: Readonly<Partial<Record<ExplorerDatePreset, number>>> = { today: 1, week: 7, month: 30 };

/**
 * The calendar days a period names, on the viewer's clock. "Last 7 days" is today and the six
 * before it, as Audio history and the glossary count them; the last 24 hours is a pair of instants
 * (`explorerWindow`), not days.
 */
export function explorerPresetDays(
    preset: ExplorerDatePreset,
    custom: { start: string; end: string },
    today: Date
): { start?: string; end?: string } {
    if (preset === 'custom') return { start: custom.start || undefined, end: custom.end || undefined };
    const days = PRESET_CALENDAR_DAYS[preset];
    if (days === undefined) return { start: undefined, end: undefined };
    return { start: firstOfLastDays(days, today), end: toLocalYMD(today) };
}

export function explorerWindow(preset: ExplorerDatePreset, days: { start?: string; end?: string }, now: Date): ExplorerWindow {
    if (preset === '24h') {
        const start = new Date(now.getTime() - ROLLING_DAY_MS);
        const end = new Date(now.getTime());
        return { request: { startTime: start.toISOString(), endTime: end.toISOString() }, start, end };
    }
    const request: ExplorerWindow['request'] = {};
    if (days.start) request.startDate = days.start;
    if (days.end) request.endDate = days.end;
    return { request, start: localDayBound(days.start, false), end: localDayBound(days.end, true) };
}

/**
 * What one read of the Explorer asks for: its calendar days and its instants, both from the one
 * `now` the read was started at, so reading the same period again after midnight reads the new day.
 */
export function explorerReadWindow(preset: ExplorerDatePreset, custom: { start: string; end: string }, now: Date): ExplorerWindow {
    return explorerWindow(preset, explorerPresetDays(preset, custom, now), now);
}
