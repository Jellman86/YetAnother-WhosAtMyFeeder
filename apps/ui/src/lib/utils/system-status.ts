import type { ServiceConnections } from '../api/diagnostics';
import { healthProblems, type SubsystemReading } from './connection-health';
import type { LiveFeedState } from './live-feed-state';

/**
 * The words the sidebar's System status list shows for each measured state. Green is a thing
 * measured working, amber is work for a person, and neutral is off by choice or not yet known.
 * The tone is never the only cue: every state is a word, and each tone has its own dot shape.
 */
export type StatusTone = 'ok' | 'attention' | 'neutral';

export interface StatusText {
    key: string;
    fallback: string;
}

export interface StatusRow {
    id: 'feed' | 'audio' | 'alerts';
    tone: StatusTone;
    label: StatusText;
    state: StatusText;
    /** The full sentence, for the tooltip and the collapsed rail's accessible name. */
    detail: StatusText;
}

const text = (key: string, fallback: string): StatusText => ({ key: `status.${key}`, fallback });

const FEED_LABEL = text('row_feed', 'Frigate events');
const AUDIO_LABEL = text('row_audio', 'Audio');
const ALERTS_LABEL = text('row_alerts', 'Notifications');

const FEED_STATES: Record<LiveFeedState, Pick<StatusRow, 'tone' | 'state' | 'detail'>> = {
    live: {
        tone: 'ok',
        state: text('state_live', 'Live'),
        detail: text('feed_live', 'Receiving camera events')
    },
    connecting: {
        tone: 'neutral',
        state: text('state_waiting', 'Waiting for events'),
        detail: text('feed_connecting', 'Connecting to the MQTT broker')
    },
    broker_down: {
        tone: 'attention',
        state: text('state_not_connected', 'Not connected'),
        detail: text('feed_broker_down', 'Not receiving camera events. The MQTT broker is not connected.')
    },
    frigate_down: {
        tone: 'attention',
        state: text('state_frigate_down', 'Frigate not answering'),
        detail: text('feed_frigate_down', 'Frigate is not answering, so new visits cannot be saved')
    },
    app_only: {
        tone: 'neutral',
        state: text('state_connected', 'Connected'),
        detail: text('feed_app_only', 'Connected to YA-WAMF')
    },
    reconnecting: {
        tone: 'neutral',
        state: text('state_reconnecting', 'Reconnecting'),
        detail: text('feed_reconnecting', 'Reconnecting to YA-WAMF')
    }
};

export function feedRow(feed: LiveFeedState): StatusRow {
    return { id: 'feed', label: FEED_LABEL, ...FEED_STATES[feed] };
}

/**
 * Audio detections arrive through the broker, so only a measured broker session is "Listening".
 * `unlinked` is the owner's measured status saying calls arrive but no camera has a microphone.
 */
export function audioRow(enabled: boolean, feed: LiveFeedState, unlinked = false): StatusRow {
    if (!enabled) {
        return {
            id: 'audio',
            label: AUDIO_LABEL,
            tone: 'neutral',
            state: text('state_off', 'Off'),
            detail: text('audio_off', 'Audio analysis is off')
        };
    }
    if ((feed === 'live' || feed === 'frigate_down') && unlinked) {
        return {
            id: 'audio',
            label: AUDIO_LABEL,
            tone: 'neutral',
            state: text('state_no_camera_linked', 'No camera linked'),
            detail: text('audio_no_camera_linked', 'Calls arrive from BirdNET-Go, but no camera is linked to a microphone, so they cannot confirm a visit')
        };
    }
    if (feed === 'live' || feed === 'frigate_down') {
        return {
            id: 'audio',
            label: AUDIO_LABEL,
            tone: 'ok',
            state: text('state_listening', 'Listening'),
            detail: text('audio_listening', 'Listening for calls from BirdNET-Go')
        };
    }
    if (feed === 'app_only') {
        return {
            id: 'audio',
            label: AUDIO_LABEL,
            tone: 'neutral',
            state: text('state_on', 'On'),
            detail: text('audio_on', 'Audio analysis is on')
        };
    }
    return {
        id: 'audio',
        label: AUDIO_LABEL,
        tone: 'neutral',
        state: text('state_not_listening', 'Not listening'),
        detail: text('audio_not_listening', 'Audio analysis is on, but the MQTT broker is not connected')
    };
}

/** Null when the setting was not read, as for a guest: the row is left out rather than guessed. */
export function alertsRow(active: boolean | null): StatusRow | null {
    if (active === null) return null;
    return {
        id: 'alerts',
        label: ALERTS_LABEL,
        tone: active ? 'ok' : 'neutral',
        state: active ? text('state_on', 'On') : text('state_off', 'Off'),
        detail: active
            ? text('alerts_on', 'Notifications are on')
            : text('alerts_off', 'Notifications are off')
    };
}

export interface HealthAttention {
    needsAttention: boolean;
    count: number;
}

/** What the one-line status summary is asked to say: the owner's open issues, or null for a guest. */
export interface SummaryRequest {
    attention: HealthAttention | null;
    /** The compact form, where the room holds only a 24 px target. */
    compact?: boolean;
}

/**
 * The Health place's name where it carries the status because the sidebar has no room to show it:
 * the open issues, as the status link says them, with "Health" first. Otherwise just its name.
 */
export function healthPlaceName(label: string, issues: string | null): string {
    return issues ? `${label}: ${issues}` : label;
}

export type StatusSummary = { kind: 'issues'; count: number } | { kind: 'row'; row: StatusRow };

/**
 * The one line that stands in for the status card where the card does not fit. For the owner it
 * leads with the issues the Health link counts. Otherwise it is the most important measured row, in
 * its own words: one that needs a person, or else `feed`, the Frigate events row, which says plainly
 * when it is reconnecting or not yet measured, and is always there to fall back on. Never a blanket "all fine": the line names what it measured,
 * and audio or alerts that are off by choice are not worth the only line there is.
 */
export function statusSummary(feed: StatusRow, rows: readonly StatusRow[], attention: HealthAttention | null): StatusSummary {
    if (attention?.needsAttention) return { kind: 'issues', count: attention.count };
    return { kind: 'row', row: rows.find((candidate) => candidate.tone === 'attention') ?? feed };
}

/** The link asks for attention only for issues the Health page lists as open. */
export function healthAttention(openIssues: number | null): HealthAttention {
    const count = typeof openIssues === 'number' && Number.isFinite(openIssues) ? Math.max(0, Math.floor(openIssues)) : 0;
    return { needsAttention: count > 0, count };
}

/** A part the live status reading measured, as far as the sidebar's count needs it. */
interface MeasuredSubsystem {
    key: string;
    state?: string;
    cause: string;
}

/**
 * A verdict a person should look at that the connection problems do not already name: a part the
 * live status measured as failing or degraded. Unmeasured and switched-off parts are not counted,
 * and the broker, Frigate and a missing model are counted once, as the problems Health words.
 */
function uncoveredMeasuredConditions(problems: readonly string[], subsystems: readonly MeasuredSubsystem[]): number {
    return subsystems.filter((verdict) => {
        if (verdict.state !== 'error' && verdict.state !== 'degraded') return false;
        if (verdict.key === 'mqtt' && problems.some((problem) => problem.startsWith('mqtt_'))) return false;
        if (verdict.key === 'frigate' && problems.includes('frigate_down')) return false;
        if (verdict.key === 'classifier' && verdict.cause === 'model_missing') return false;
        return true;
    }).length;
}

/**
 * What needs the owner now, counted only from live measurements: the failed connections and a
 * missing identification model, then every other part the pushed status measured as failing or
 * degraded. Recorded history never counts, so the link clears as soon as the measurement does.
 */
export function openHealthItems(
    connections: ServiceConnections | null,
    status: { subsystems: ReadonlyArray<MeasuredSubsystem> } | null
): number {
    const problems = healthProblems(connections, status);
    return problems.length + uncoveredMeasuredConditions(problems, status?.subsystems ?? []);
}
