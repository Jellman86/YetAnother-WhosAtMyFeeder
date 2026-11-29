/**
 * Reading the event-pipeline section of `/health`.
 *
 * The backend counts every dropped event in one total, but only some drops are
 * faults. A detection rejected by the confidence threshold or a blocklist is the
 * pipeline working as configured, so it must not be presented as degradation:
 * on a working feeder that counter only ever climbs. The backend also grades
 * work it held back on purpose (a retry paused to avoid repeating work, a nest
 * mode repeat) as expected, and that is told apart from the filter here because
 * it has nothing to do with the identification settings.
 */

export interface EventPipelineHealth {
    status?: unknown;
    started_events?: unknown;
    recent_outcomes?: unknown;
    critical_failure_active?: unknown;
    critical_failures?: unknown;
    dropped_events?: unknown;
    expected_drops?: unknown;
    fault_drops?: unknown;
    expected_drop_reasons?: unknown;
    fault_drop_reasons?: unknown;
    snapshot_misses_common?: unknown;
}

export interface DropReasonCount {
    reason: string;
    count: number;
}

function toCount(value: unknown): number {
    const parsed = Number(value);
    return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
}

function toReasonCounts(value: unknown): DropReasonCount[] {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return [];
    return Object.entries(value as Record<string, unknown>)
        .map(([reason, count]) => ({ reason, count: toCount(count) }))
        .filter(entry => entry.count > 0)
        .sort((a, b) => b.count - a.count || a.reason.localeCompare(b.reason));
}

const FILTER_PREFIX = 'filter_';

export function faultDropCount(pipeline: EventPipelineHealth | null | undefined): number {
    return toCount(pipeline?.fault_drops);
}

/** Dropped because Frigate had no snapshot: often a bird that only flew past, not a fault of ours. */
const SNAPSHOT_MISS_REASON = 'classify_snapshot_unavailable';

/** Snapshot misses the backend measured as rare; a reading that does not say counts none. */
function rareSnapshotMissCount(pipeline: EventPipelineHealth | null | undefined): number {
    if (pipeline?.snapshot_misses_common !== false) return 0;
    const reasons = pipeline.fault_drop_reasons;
    if (!reasons || typeof reasons !== 'object' || Array.isArray(reasons)) return 0;
    return toCount((reasons as Record<string, unknown>)[SNAPSHOT_MISS_REASON]);
}

/** Fault drops that make the pipeline Degraded: every one but a rare snapshot miss. */
export function degradingFaultDropCount(pipeline: EventPipelineHealth | null | undefined): number {
    return Math.max(0, faultDropCount(pipeline) - rareSnapshotMissCount(pipeline));
}

/** Expected drops the identification settings made: the low-confidence, blocked and out-of-range frames. */
export function filteredDropReasons(pipeline: EventPipelineHealth | null | undefined): DropReasonCount[] {
    return toReasonCounts(pipeline?.expected_drop_reasons).filter(entry => entry.reason.startsWith(FILTER_PREFIX));
}

export function filteredDropCount(pipeline: EventPipelineHealth | null | undefined): number {
    return filteredDropReasons(pipeline).reduce((total, entry) => total + entry.count, 0);
}

/** Expected drops that were work held back on purpose rather than the filter. */
export function heldBackDropReasons(pipeline: EventPipelineHealth | null | undefined): DropReasonCount[] {
    return toReasonCounts(pipeline?.expected_drop_reasons).filter(entry => !entry.reason.startsWith(FILTER_PREFIX));
}

export function faultDropReasons(pipeline: EventPipelineHealth | null | undefined): DropReasonCount[] {
    return toReasonCounts(pipeline?.fault_drop_reasons);
}

/**
 * The verdict shown on the Event Pipeline card. `fallback` is used only when the
 * backend sent no status of its own, so the page never invents a healthier or
 * worse state than the API reported.
 */
export function eventPipelineVerdict(
    pipeline: EventPipelineHealth | null | undefined,
    fallback: string
): string {
    if (pipeline?.critical_failure_active === true) return 'critical';
    if (degradingFaultDropCount(pipeline) > 0) return 'degraded';
    const reported = pipeline?.status;
    const verdict = typeof reported === 'string' && reported.trim().length > 0 ? reported.trim() : fallback;
    // Nothing has reached the pipeline yet, so there is no work to call healthy.
    if (pipeline?.started_events === 0 && ['ok', 'healthy'].includes(verdict.toLowerCase())) return 'idle';
    return verdict;
}

export interface FilteredDetection {
    eventId: string;
    reason: string;
    label: string | null;
    score: number | null;
    timestamp: string | null;
}

export type FaultDetection = FilteredDetection;
/**
 * Work held back on purpose carries no score, and usually no species: a paused retry or a
 * follow-up to a withdrawn Frigate event says only which camera it came from. Nest mode records
 * the species it already saved as `species`.
 */
export interface HeldBackDetection extends FilteredDetection {
    camera: string | null;
}

/**
 * An event can have several pipeline attempts. Give each attempt a stable key,
 * retaining even indistinguishable records instead of silently hiding history.
 * Count duplicates from the oldest end so a new attempt does not rename older rows.
 */
export function keyedPipelineDetections<T extends FilteredDetection>(
    detections: readonly T[]
): { key: string; entry: T }[] {
    const occurrences = new Map<string, number>();
    const keyed: { key: string; entry: T }[] = [];
    for (let index = detections.length - 1; index >= 0; index--) {
        const entry = detections[index];
        const identity = JSON.stringify([
            entry.eventId, entry.timestamp, entry.reason, entry.label, entry.score
        ]);
        const occurrence = occurrences.get(identity) ?? 0;
        occurrences.set(identity, occurrence + 1);
        keyed.push({ key: `${identity}:${occurrence}`, entry });
    }
    return keyed.reverse();
}

function toText(value: unknown): string | null {
    if (typeof value !== 'string') return null;
    const trimmed = value.trim();
    return trimmed.length > 0 ? trimmed : null;
}

function toScore(value: unknown): number | null {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
}

type DropKind = 'filtered' | 'held_back' | 'fault';

/**
 * Which list a dropped outcome belongs on. The backend states its severity on each one; a
 * drop from an older backend that does not is graded as it was then, so it is never hidden.
 */
function dropKind(record: Record<string, unknown>, reason: string): DropKind {
    if (reason.startsWith(FILTER_PREFIX)) return 'filtered';
    return toText(record.severity)?.toLowerCase() === 'info' ? 'held_back' : 'fault';
}

/**
 * The most recent dropped outcomes of one kind, newest first, each read by `read`. Entries without
 * an event id are skipped: an unidentifiable row helps nobody diagnose anything.
 */
function recentDrops<T>(
    pipeline: EventPipelineHealth | null | undefined,
    kind: DropKind,
    limit: number,
    read: (record: Record<string, unknown>, drop: FilteredDetection) => T
): T[] {
    const outcomes = pipeline?.recent_outcomes;
    if (!Array.isArray(outcomes)) return [];
    const drops: T[] = [];
    for (const entry of outcomes) {
        if (!entry || typeof entry !== 'object') continue;
        const record = entry as Record<string, unknown>;
        if (record.outcome !== 'dropped') continue;
        const reason = toText(record.reason);
        if (!reason || dropKind(record, reason) !== kind) continue;
        const eventId = toText(record.event_id);
        if (!eventId) continue;
        drops.push(read(record, {
            eventId,
            reason,
            label: toText(record.label),
            score: toScore(record.score),
            timestamp: toText(record.timestamp)
        }));
    }
    return drops.reverse().slice(0, Math.max(0, limit));
}

function asDetection(_record: Record<string, unknown>, drop: FilteredDetection): FilteredDetection {
    return drop;
}

/**
 * The most recently filtered detections, newest first, read from `recent_outcomes` so the card
 * can say what was rejected and how confident the model was, rather than only how many.
 */
export function recentFilteredDetections(
    pipeline: EventPipelineHealth | null | undefined,
    limit = 5
): FilteredDetection[] {
    return recentDrops(pipeline, 'filtered', limit, asDetection);
}

/**
 * The most recent detections lost to a pipeline fault.
 *
 * These belong in the operational history beside expected filtering, but must
 * keep a separate state: a confidence gate is policy working as configured,
 * while an unavailable snapshot or timeout cost the owner a detection.
 */
export function recentFaultDetections(
    pipeline: EventPipelineHealth | null | undefined,
    limit = 5
): FaultDetection[] {
    return recentDrops(pipeline, 'fault', limit, asDetection);
}

/**
 * The most recent work held back on purpose, such as a retry paused to avoid repeating work.
 * It stays on the record so the owner can see it happened, without being called a fault.
 */
export function recentHeldBackDetections(
    pipeline: EventPipelineHealth | null | undefined,
    limit = 5
): HeldBackDetection[] {
    return recentDrops(pipeline, 'held_back', limit, (record, drop) => ({
        ...drop,
        label: drop.label ?? toText(record.species),
        camera: toText(record.camera)
    }));
}

/**
 * Backend diagnostics worth showing under a heading that promises warnings and
 * errors. Expected filtering is recorded at `info` so it stays out of this list
 * and cannot bury a real failure.
 */
export function faultDiagnostics<T extends { severity?: unknown }>(events: readonly T[] | null | undefined): T[] {
    if (!Array.isArray(events)) return [];
    return events.filter(event => String(event?.severity ?? 'warning').toLowerCase() !== 'info');
}
