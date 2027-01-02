import type { Detection } from '../api';
import { namesAnotherSpecies } from './species-identity';

/** The fields a shown detection draws from, so a live update that changes none of them changes nothing. */
function detectionSyncSignature(d: Detection): string {
    const asText = (value: unknown) => (value === null || value === undefined ? '' : String(value));
    const asNumber = (value: unknown) => {
        const parsed = Number(value);
        return Number.isFinite(parsed) ? String(parsed) : '';
    };
    const asFlag = (value: unknown) => (value ? '1' : '0');
    return [
        asText(d.frigate_event),
        asText(d.display_name),
        asText(d.category_name),
        asText(d.scientific_name),
        asText(d.common_name),
        asNumber(d.taxa_id),
        asNumber(d.score),
        asFlag(d.manual_tagged),
        asFlag(d.is_hidden),
        asFlag(d.held_for_review),
        asFlag(d.is_favorite),
        asText(d.video_classification_status),
        asText(d.video_classification_error),
        asText(d.video_classification_label),
        asNumber(d.video_classification_score),
        asText(d.video_classification_timestamp),
        asText(d.classification_input?.source),
        asText(d.reading_agreement),
        JSON.stringify(d.snapshot_reading ?? null),
        JSON.stringify(d.video_reading ?? null),
        asText(d.ai_analysis),
        asText(d.ai_analysis_timestamp),
        JSON.stringify(d.bird_summary ?? null)
    ].join('|');
}

/**
 * Whether `incoming` describes an older video reading than the one `current` shows. A reading with
 * no time cannot prove it is newer than one that has a time, so it counts as older.
 */
export function isOlderVideoReading(current: Detection, incoming: Partial<Detection>): boolean {
    const shown = Date.parse(current.video_classification_timestamp ?? '');
    if (!Number.isFinite(shown)) return false;
    const offered = Date.parse(incoming.video_classification_timestamp ?? '');
    return !Number.isFinite(offered) || offered < shown;
}

/**
 * `current` with the fields a live update defined, or `current` itself when nothing shown changed,
 * so a caller can compare identities and skip a redraw. A row describing an older video reading
 * (the list read before the record read its own detail) keeps its other fields but cannot roll the
 * record's video reading back. A patch without the bird's names or identity leaves the shown ones
 * alone, unless the bird itself changed: nothing of the old bird stands beside the new one.
 */
export function withLiveFields(current: Detection, patch: Partial<Detection> | undefined): Detection {
    if (!patch) return current;
    const olderVideo = isOlderVideoReading(current, patch);
    const defined = Object.fromEntries(
        Object.entries(patch).filter(([key, value]) => value !== undefined && !(olderVideo && key.startsWith('video_classification_')))
    ) as Partial<Detection>;
    const oldBird = namesAnotherSpecies(current, defined) ? { scientific_name: undefined, common_name: undefined, taxa_id: undefined } : {};
    const merged = { ...current, ...oldBird, ...defined } as Detection;
    return detectionSyncSignature(merged) === detectionSyncSignature(current) ? current : merged;
}
