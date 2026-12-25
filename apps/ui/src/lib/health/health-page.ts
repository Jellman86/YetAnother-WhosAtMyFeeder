import type { MeasuredHealthProblem, RecentCaptureDiagnostic, ServiceConnections } from '../api/diagnostics';
import { healthVerdict, type HealthProblem } from '../utils/connection-health';

/**
 * Measured problems Health already words from the connections, in the reader's language and with
 * the address that failed. Each is listed once: the worded problem stands, the server's copy goes.
 */
const WORDED_BY_CONNECTION: Readonly<Record<string, readonly HealthProblem[]>> = {
    mqtt_not_configured: ['mqtt_not_configured'],
    mqtt_disconnected: ['mqtt_down', 'mqtt_stopped'],
    frigate_unreachable: ['frigate_down']
};

/** The measured problems not already worded from the connections, failures before warnings. */
export function otherMeasuredProblems(
    measured: readonly MeasuredHealthProblem[] | null | undefined,
    worded: readonly HealthProblem[]
): MeasuredHealthProblem[] {
    const listed = (measured ?? []).filter((problem) => {
        const covers = WORDED_BY_CONNECTION[problem.id];
        return !covers || !covers.some((wordedProblem) => worded.includes(wordedProblem));
    });
    return [...listed.filter((problem) => problem.severity === 'error'), ...listed.filter((problem) => problem.severity !== 'error')];
}

/**
 * The verdict Health shows: never healthy while the broker or Frigate is down or unread, and never
 * healthy beside a problem it lists as measured now.
 */
export function healthPageVerdict(reported: string, connections: ServiceConnections | null, openProblems: number): string {
    const verdict = healthVerdict(reported, connections);
    if (openProblems <= 0) return verdict;
    const value = verdict.toLowerCase();
    return value === 'ok' || value === 'healthy' ? 'degraded' : verdict;
}

export type CaptureFilter = 'all' | RecentCaptureDiagnostic['capture_kind'];

/** Effective capture filter: bird-only when Garden is disabled so Garden rows and copy stay out. */
export function effectiveCaptureFilter(selected: CaptureFilter, gardenEnabled: boolean): CaptureFilter {
    return gardenEnabled ? selected : 'bird';
}

/** Query parameter for `/api/diagnostics/captures/recent`: omitted only when showing both kinds. */
export function captureListQueryKind(
    selected: CaptureFilter,
    gardenEnabled: boolean
): RecentCaptureDiagnostic['capture_kind'] | null {
    const active = effectiveCaptureFilter(selected, gardenEnabled);
    return active === 'all' ? null : active;
}

/** How a capture's handling is known: steps written down as they happened, or worked out afterwards. */
export type TraceReading = { kind: 'recorded'; steps: number } | { kind: 'reconstructed' };

export function traceReading(item: Pick<RecentCaptureDiagnostic, 'has_recorded_steps' | 'recorded_steps_count'>): TraceReading {
    if (!item.has_recorded_steps) return { kind: 'reconstructed' };
    return { kind: 'recorded', steps: Math.max(0, Math.floor(item.recorded_steps_count ?? 0)) };
}

/** The words for each outcome the server sends; one a newer server adds is shown as it was sent. */
export const CAPTURE_OUTCOME_WORDS: Readonly<Record<string, readonly [key: string, fallback: string]>> = {
    identified: ['health.captures.outcome.identified', 'Named'],
    unknown_bird: ['health.captures.outcome.unknown_bird', 'Unknown bird'],
    manual_confirmed: ['health.captures.outcome.manual_confirmed', 'Named by you'],
    hidden: ['health.captures.outcome.hidden', 'Hidden'],
    pending: ['health.captures.outcome.pending', 'Waiting for review'],
    confirmed: ['health.captures.outcome.confirmed', 'Confirmed'],
    dismissed: ['health.captures.outcome.dismissed', 'Dismissed']
};
