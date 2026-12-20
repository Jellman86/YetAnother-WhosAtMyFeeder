import type { CaptureDiagnosticLog, CaptureDiagnosticStage, CaptureDiagnosticStepStatus } from '../../api/capture-diagnostics';
import { durationReading, type DiagnosticFailure } from '../../utils/capture-diagnostics-format';

/** svelte-i18n's `$_`, as a component passes it. */
type Translate = (key: string, options?: { values?: Record<string, string | number>; default?: string }) => string;
/** A locale key and its English fallback. */
type Words = readonly [key: string, fallback: string];

const STAGES: Readonly<Record<CaptureDiagnosticStage, Words>> = {
    trigger: ['capture_diagnostics.stage.trigger', 'Trigger'],
    frigate: ['capture_diagnostics.stage.frigate', 'Frigate'],
    media: ['capture_diagnostics.stage.media', 'Photo and clip'],
    crop: ['capture_diagnostics.stage.crop', 'Crop'],
    classification: ['capture_diagnostics.stage.classification', 'Identification'],
    audio: ['capture_diagnostics.stage.audio', 'Calls heard'],
    video: ['capture_diagnostics.stage.video', 'Video analysis'],
    policy: ['capture_diagnostics.stage.policy', 'Rules'],
    storage: ['capture_diagnostics.stage.storage', 'Saving'],
    notification: ['capture_diagnostics.stage.notification', 'Notification'],
    owner_action: ['capture_diagnostics.stage.owner_action', 'Owner action'],
    second_opinion: ['capture_diagnostics.stage.second_opinion', 'Second opinion']
};

const STATUSES: Readonly<Record<CaptureDiagnosticStepStatus, Words>> = {
    ok: ['capture_diagnostics.status.ok', 'Done'],
    info: ['capture_diagnostics.status.info', 'Noted'],
    skipped: ['capture_diagnostics.status.skipped', 'Skipped'],
    fallback: ['capture_diagnostics.status.fallback', 'Fallback used'],
    veto: ['capture_diagnostics.status.veto', 'Held back'],
    error: ['capture_diagnostics.status.error', 'Failed']
};

const EVIDENCE: Readonly<Record<string, Words>> = {
    frigate: ['capture_diagnostics.stage.frigate', 'Frigate'],
    classification: ['capture_diagnostics.stage.classification', 'Identification'],
    video: ['capture_diagnostics.stage.video', 'Video analysis'],
    video_analysis: ['capture_diagnostics.stage.video', 'Video analysis'],
    audio: ['capture_diagnostics.stage.audio', 'Calls heard'],
    media: ['capture_diagnostics.stage.media', 'Photo and clip'],
    crop: ['capture_diagnostics.stage.crop', 'Crop'],
    automatic_check: ['capture_diagnostics.evidence.automatic_check', 'Automatic check'],
    kept_media: ['capture_diagnostics.evidence.kept_media', 'Kept photo and clip']
};

const SOURCES: Readonly<Record<CaptureDiagnosticLog['trace_source'], { label: Words; hint: Words }>> = {
    recorded: {
        label: ['capture_diagnostics.trace.recorded', 'Recorded'],
        hint: ['capture_diagnostics.trace.recorded_hint', 'Each step was written down as it happened.']
    },
    reconstructed: {
        label: ['capture_diagnostics.trace.reconstructed', 'Reconstructed'],
        hint: ['capture_diagnostics.trace.reconstructed_hint', 'No steps were written down at the time. These are worked out from what was saved.']
    },
    hybrid: {
        label: ['capture_diagnostics.trace.hybrid', 'Recorded + saved facts'],
        hint: ['capture_diagnostics.trace.hybrid_hint', 'Some steps were written down as they happened. The others are worked out from what was saved.']
    }
};

const UNITS = {
    ms: ['capture_diagnostics.unit.ms', '{value}\u00a0ms'],
    s: ['capture_diagnostics.unit.s', '{value}\u00a0s'],
    min: ['capture_diagnostics.unit.min', '{value}\u00a0min']
} as const satisfies Record<string, Words>;

const FAILURES: Readonly<Record<DiagnosticFailure, Words>> = {
    missing: ['capture_diagnostics.failure.missing', 'No log was found for this capture. It may have been deleted since you opened it.'],
    signed_out: ['capture_diagnostics.failure.signed_out', 'Only the owner can read this log. Sign in again, then try again.'],
    unread: ['capture_diagnostics.failure.unread', 'The diagnostic log could not be read. Check the connection, then try again.']
};

/** The words for a value the server sent; one a newer server added is shown as it was sent. */
function say(words: Readonly<Partial<Record<string, Words>>>, value: string, translate: Translate): string {
    const found = Object.hasOwn(words, value) ? words[value] : undefined;
    return found ? translate(found[0], { default: found[1] }) : value;
}

export const stageWords = (stage: string, translate: Translate): string => say(STAGES, stage, translate);
export const statusWords = (status: string, translate: Translate): string => say(STATUSES, status, translate);
export const evidenceWords = (subsystem: string, translate: Translate): string => say(EVIDENCE, subsystem, translate);
export const failureWords = (failure: DiagnosticFailure, translate: Translate): string => say(FAILURES, failure, translate);

export function traceWords(source: CaptureDiagnosticLog['trace_source'], translate: Translate): { label: string; hint: string | undefined } {
    const found = Object.hasOwn(SOURCES, source) ? SOURCES[source] : undefined;
    return found
        ? { label: translate(found.label[0], { default: found.label[1] }), hint: translate(found.hint[0], { default: found.hint[1] }) }
        : { label: source, hint: undefined };
}

/** "42 ms", "3.2 s", "1.5 min"; null when the time was not measured. */
export function durationWords(ms: number | null | undefined, language: string | null | undefined, translate: Translate, smallest?: 'ms' | 's'): string | null {
    const reading = durationReading(ms, language, smallest);
    if (!reading) return null;
    const [key, fallback] = UNITS[reading.unit];
    return translate(key, { values: { value: reading.value }, default: fallback });
}
