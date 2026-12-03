/**
 * The health values a stateful incident is resolved from. The server fingerprints exactly these
 * (`INCIDENT_SIGNAL_PATHS` in backend/app/services/system_status.py, kept equal by a backend test),
 * so whenever one changes every owner page reads the incident workspace again. A predicate below
 * can read only a path on this list.
 */
export const INCIDENT_SIGNAL_PATHS = [
    'video_classifier.circuit_open',
    'ml.bird_finder.active',
    'ml.live_image.recovery_active',
    'ml.background_image.background_throttled',
    'ml.background_image.queued',
    'ml.worker_pools.live.circuit_open',
    'ml.worker_pools.background.circuit_open',
    'mqtt.frigate_availability.status',
    'media_storage.set_aside_pending',
    'media_storage.kept_copies',
    'event_pipeline.snapshot_misses_common',
    'video_classifier.media_misses_common'
] as const;

export type IncidentSignalPath = (typeof INCIDENT_SIGNAL_PATHS)[number];

function child(value: unknown, key: string): unknown {
    return value && typeof value === 'object' ? (value as Record<string, unknown>)[key] : undefined;
}

/** One signal's value in a `/health` reading. Worker pools may also sit at the top level. */
export function readSignal(health: Record<string, unknown> | null, path: IncidentSignalPath): unknown {
    const read = (root: unknown, parts: string[]): unknown => parts.reduce<unknown>(child, root);
    const parts = path.split('.');
    const value = read(health, parts);
    if (value === undefined && parts[0] === 'ml' && parts[1] === 'worker_pools') return read(health, parts.slice(1));
    return value;
}

interface StatefulIncident {
    component: string;
    reasons: readonly string[];
    /** Open, resolved, or null when the reading does not say. */
    isOpen(read: (path: IncidentSignalPath) => unknown): boolean | null;
}

/** Every incident whose state the health reading decides, and how. */
export const STATEFUL_INCIDENTS: readonly StatefulIncident[] = [
    { component: 'video_classifier', reasons: ['circuit_open'], isOpen: (read) => Boolean(read('video_classifier.circuit_open')) },
    {
        component: 'auto_video_classifier',
        reasons: ['video_circuit_open', 'video_circuit_opened'],
        isOpen: (read) => Boolean(read('video_classifier.circuit_open'))
    },
    {
        component: 'bird_finder',
        reasons: ['rfdetr_cpu_fallback'],
        isOpen: (read) => {
            const active = read('ml.bird_finder.active');
            return typeof active === 'boolean' ? active : null;
        }
    },
    { component: 'ml_live_image', reasons: ['recovery_active'], isOpen: (read) => Boolean(read('ml.live_image.recovery_active')) },
    {
        component: 'ml_background_image',
        reasons: ['throttled_by_live_pressure'],
        isOpen: (read) => Boolean(read('ml.background_image.background_throttled')) && Number(read('ml.background_image.queued') ?? 0) > 0
    },
    { component: 'ml_worker_live', reasons: ['circuit_open'], isOpen: (read) => Boolean(read('ml.worker_pools.live.circuit_open')) },
    { component: 'ml_worker_background', reasons: ['circuit_open'], isOpen: (read) => Boolean(read('ml.worker_pools.background.circuit_open')) },
    {
        // A restart blip stays in history as resolved; an outage stays open while Frigate is offline
        // and while its availability is unknown, so an unmeasured Frigate is never called healthy.
        component: 'mqtt_service',
        reasons: ['frigate_went_offline'],
        isOpen: (read) => {
            const availability = read('mqtt.frigate_availability.status');
            if (availability === 'online') return false;
            if (availability === 'offline') return true;
            return null;
        }
    },
    {
        // Photos or videos an interrupted cleanup set aside: open until the last one has gone back,
        // measured from disk on every storage check, so it closes by itself.
        component: 'media_cache',
        reasons: ['media_set_aside_unreturned'],
        isOpen: (read) => {
            const pending = read('media_storage.set_aside_pending');
            return typeof pending === 'number' ? pending > 0 : null;
        }
    },
    {
        // Recovery copies kept beside a newer file at their name: open while any are on disk.
        component: 'media_cache',
        reasons: ['media_kept_copies'],
        isOpen: (read) => {
            const kept = read('media_storage.kept_copies');
            return typeof kept === 'number' ? kept > 0 : null;
        }
    }
];

interface NoticeIncident {
    component: string;
    reasons: readonly string[];
    /** Common enough to need the owner, or null when the reading does not say. */
    isCommon(read: (path: IncidentSignalPath) => unknown): boolean | null;
}

/**
 * Recorded events Health can list without opening an issue. For Frigate snapshot misses and for
 * Frigate missing an event or clip during automatic video analysis, the backend decides whether
 * they are common enough to open an issue. While they are, the issue is live: a dismissal the owner
 * made while it was a notice does not hide it.
 */
export const NOTICE_INCIDENTS: readonly NoticeIncident[] = [
    {
        component: 'event_processor',
        reasons: ['drop_classify_snapshot_unavailable'],
        isCommon: (read) => {
            const common = read('event_pipeline.snapshot_misses_common');
            return typeof common === 'boolean' ? common : null;
        }
    },
    {
        // A bird that only flies past often leaves Frigate no event or clip, and the capture is
        // already saved from its snapshot. Decoding, timeouts and worker faults stay open issues.
        component: 'auto_video_classifier',
        reasons: ['event_not_found', 'clip_not_found', 'clip_not_retained', 'clip_unavailable'],
        isCommon: (read) => {
            const common = read('video_classifier.media_misses_common');
            return typeof common === 'boolean' ? common : null;
        }
    },
    {
        // This records elapsed time alone. An actual save failure has its own diagnostic.
        component: 'event_processor',
        reasons: ['save_slow'],
        isCommon: () => false
    }
];
