/**
 * The parts of the server's health reading that Health shows. The server sends more; anything not
 * named here is left for the System snapshot, and every field is optional because an older or
 * newer server may leave one out.
 */
interface MetricGroup extends Record<string, unknown> {
    status?: unknown;
    pressure_level?: unknown;
    started_events?: unknown;
    completed_events?: unknown;
    dropped_events?: unknown;
    critical_failures?: unknown;
    critical_failure_active?: unknown;
    in_flight?: unknown;
    in_flight_capacity?: unknown;
    topic_liveness_reconnects?: unknown;
    last_reconnect_reason?: unknown;
    queued?: unknown;
    max_concurrent?: unknown;
    abandoned?: unknown;
    background_throttled?: unknown;
    recovery_active?: unknown;
    dropped_jobs?: unknown;
    queue_size?: unknown;
    queue_max?: unknown;
    acquire_wait_max_ms?: unknown;
    acquire_timeouts?: unknown;
}

interface ModelHealth {
    loaded?: boolean;
    error?: string | null;
    /** Whether the label file still matches the checksum it was published with. */
    labels?: { verdict?: string; label_count?: number };
}

interface CatalogSource {
    id?: string | null;
    version?: string | null;
    licence?: string | null;
    citation?: string | null;
    url?: string | null;
}

interface CatalogArtifactHealth {
    registry_id?: string;
    output_width?: number;
    rows_present?: number;
    mapped_outputs?: number;
    declared_non_species?: number;
    unresolved_outputs?: number;
    structural_ready?: boolean;
    activation_verdict?: string;
    taxonomy_complete?: boolean;
    complete?: boolean;
}

interface NamingHealth {
    species_reference?: { available?: boolean; taxon_count?: number; source?: string | null };
    localized_names?: { available?: boolean; locales?: Record<string, number> };
    species_catalog?: {
        available?: boolean;
        species_count?: number;
        artifacts?: CatalogArtifactHealth[];
        active_release?: {
            id?: number;
            generated_at?: string | null;
            activated_at?: string | null;
            content_sha256?: string | null;
            sources?: CatalogSource[];
        } | null;
        release_offer?: {
            status?: string;
            release_id?: number | null;
            detail?: string;
        } | null;
    };
}

export interface HealthTree extends Record<string, unknown> {
    status?: unknown;
    startup_started_at?: unknown;
    startup_warnings?: unknown;
    event_pipeline?: MetricGroup;
    mqtt?: MetricGroup;
    ml?: {
        live_image?: MetricGroup;
        background_image?: MetricGroup;
        models?: Record<string, ModelHealth>;
    };
    naming?: NamingHealth;
    notification_dispatcher?: MetricGroup;
    db_pool?: MetricGroup;
}

/** A server reading as the tree Health reads; anything that is not an object reads as nothing. */
export function asHealthTree(value: unknown): HealthTree | null {
    return value && typeof value === 'object' && !Array.isArray(value) ? (value as HealthTree) : null;
}

export function asNumber(value: unknown): number {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : 0;
}

export function asText(value: unknown, fallback: string): string {
    if (typeof value !== 'string') return fallback;
    const trimmed = value.trim();
    return trimmed.length > 0 ? trimmed : fallback;
}

/** The start-up warnings as the server listed them; anything else reads as none. */
export function startupWarnings(health: HealthTree | null): Array<Record<string, unknown>> {
    const warnings = health?.startup_warnings;
    if (!Array.isArray(warnings)) return [];
    return warnings.filter((warning): warning is Record<string, unknown> => Boolean(warning) && typeof warning === 'object');
}
