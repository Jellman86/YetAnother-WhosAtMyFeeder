export interface VideoClassifierCardState {
    status: string;
    pending: number;
    active: number;
    failureCount: number;
    /** Paused by repeated failures (the backend's circuit breaker is open). */
    paused: boolean;
    /** When a pause ends, as the backend sent it; null when not paused or not stated. */
    pausedUntil: string | null;
    /** Counts of automatically cleared video jobs grouped by backend reason code. */
    settledByReason: Array<{ reason: string; count: number }>;
}

function asNumber(value: unknown): number {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? Math.max(0, Math.floor(parsed)) : 0;
}

function asText(value: unknown, fallback = ''): string {
    if (typeof value !== 'string') return fallback;
    const trimmed = value.trim();
    return trimmed.length > 0 ? trimmed : fallback;
}

function normalizeStatus(value: unknown): string {
    const normalized = asText(value).toLowerCase();
    return normalized;
}

function asRecord(value: unknown): Record<string, unknown> {
    return value && typeof value === 'object' ? value as Record<string, unknown> : {};
}

function parseSettledByReason(value: unknown): Array<{ reason: string; count: number }> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return [];
    const entries: Array<{ reason: string; count: number }> = [];
    for (const [reason, raw] of Object.entries(value as Record<string, unknown>)) {
        const key = reason.trim();
        if (!key || typeof raw !== 'number' || !Number.isFinite(raw) || !Number.isInteger(raw) || raw <= 0) {
            continue;
        }
        entries.push({ reason: key, count: raw });
    }
    entries.sort((a, b) => b.count - a.count || a.reason.localeCompare(b.reason));
    return entries;
}

export interface FrigateMediaAdvisory {
    /** True when Frigate media unavailability is common enough to warrant showing guidance. */
    elevated: boolean;
    /** Fraction (0..1) of started events dropped because Frigate had no snapshot/media. */
    rate: number;
    /** Count of events dropped for snapshot/media unavailability. */
    dropped: number;
    /** Number of events the pipeline has started (the sample size). */
    started: number;
}

// The ingest-pipeline drop reasons that mean "Frigate had no snapshot/media when we needed it".
// These are the transient-object / retention cases the Event-Not-Found guide addresses — not
// config-driven filter drops (which are informational and expected).
const FRIGATE_MEDIA_DROP_REASONS = ['classify_snapshot_unavailable', 'classify_snapshot_timeout'];

/**
 * Use the backend's snapshot-miss judgement for guidance. Keep the original advisory thresholds
 * for older backends that do not send the flag, so the advice stays available during upgrades.
 */
export function getFrigateMediaAdvisory(
    health: Record<string, unknown> | null | undefined
): FrigateMediaAdvisory {
    const pipeline = asRecord(health?.event_pipeline);
    const dropReasons = asRecord(pipeline.drop_reasons);
    const dropped = FRIGATE_MEDIA_DROP_REASONS.reduce((sum, reason) => sum + asNumber(dropReasons[reason]), 0);
    const started = asNumber(pipeline.started_events);
    const rate = started > 0 ? dropped / started : 0;
    const common = pipeline.snapshot_misses_common;
    const elevated = typeof common === 'boolean' ? common : started >= 20 && dropped >= 5 && rate >= 0.15;
    return { elevated, rate, dropped, started };
}

export interface VideoMediaMissRate {
    misses: number;
    attempts: number;
    percent: number;
}

/**
 * Measured share of recent automatic video runs that found no event or clip in Frigate, returned
 * only when the backend judges misses common and supplies real counts.
 */
export function getVideoMediaMissRate(
    health: Record<string, unknown> | null | undefined
): VideoMediaMissRate | null {
    const video = asRecord(health?.video_classifier);
    if (video.media_misses_common !== true) return null;
    const attempts = asNumber(video.media_attempts);
    const misses = Math.min(attempts, asNumber(video.media_miss_count));
    if (attempts <= 0 || misses <= 0) return null;
    return {
        misses,
        attempts,
        percent: Math.round((misses / attempts) * 100)
    };
}

export function getVideoClassifierCardState(
    health: Record<string, unknown> | null | undefined
): VideoClassifierCardState {
    const video = asRecord(health?.video_classifier);
    const pending = asNumber(video.pending);
    const active = asNumber(video.active);
    const failureCount = asNumber(video.failure_count);
    const circuitOpen = Boolean(video.circuit_open);
    const explicitStatus = normalizeStatus(video.status);

    let status = explicitStatus;
    if (circuitOpen) {
        status = 'open';
    } else if (!status || status === 'unknown') {
        if (active > 0) {
            status = 'processing';
        } else if (pending > 0) {
            status = 'queued';
        } else {
            status = 'idle';
        }
    }

    const until = typeof video.open_until === 'string' ? video.open_until.trim() : '';

    return {
        status,
        pending,
        active,
        failureCount,
        paused: circuitOpen,
        pausedUntil: circuitOpen && until ? until : null,
        settledByReason: parseSettledByReason(video.settled_jobs_by_reason),
    };
}
