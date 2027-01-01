import type { SubsystemKey, SubsystemVerdict } from '../api/status';
import type { Tone } from '../components/ui/tone';

/**
 * Causes whose own words say more than the state's: a model that is not on this install is not
 * merely "not working", a finder that is not downloaded is not "under strain", and audio that hears
 * calls no camera is linked to is not simply "working".
 */
const CAUSES_WITH_WORDS: ReadonlySet<string> = new Set(['classifier.model_missing', 'finder.not_downloaded', 'audio.hearing_unlinked']);

const STATE_TONE: Readonly<Record<SubsystemVerdict['state'], Tone>> = {
    ok: 'ok',
    degraded: 'attention',
    error: 'fail',
    off: 'neutral',
    unknown: 'neutral'
};

function hasOwnWords(key: SubsystemKey, cause: string): boolean {
    return CAUSES_WITH_WORDS.has(`${key}.${cause}`);
}

/** The colour of a status chip. Green says "working" and nothing more, so a part that works with something left out is neutral. */
export function statusTone(key: SubsystemKey, verdict: Pick<SubsystemVerdict, 'state' | 'cause'> | null): Tone {
    if (!verdict) return 'neutral';
    return verdict.state === 'ok' && hasOwnWords(key, verdict.cause) ? 'neutral' : STATE_TONE[verdict.state];
}

/** The i18n key that words a status chip's state: the cause's own words when it has them. */
export function statusStateKey(key: SubsystemKey, verdict: Pick<SubsystemVerdict, 'state' | 'cause'> | null): string {
    if (verdict && hasOwnWords(key, verdict.cause)) return `settings.status.cause.${key}.${verdict.cause}`;
    return `settings.status.state.${verdict?.state ?? 'unknown'}`;
}

/**
 * Every cause a verdict can carry, as `backend/tests/fixtures/status_causes.json` lists them; the
 * backend is held to that list, and so is this one.
 */
const STATUS_CAUSES: Readonly<Record<SubsystemKey, readonly string[]>> = {
    mqtt: ['connected', 'connecting', 'disconnected', 'not_configured', 'stopped', 'pressure_high', 'pressure_critical', 'backlog', 'frigate_topic_silent'],
    frigate: ['reachable', 'unreachable', 'unchecked', 'cameras_offline'],
    classifier: ['ready', 'model_missing', 'unmeasured', 'model_not_loaded', 'runtime_failed', 'recovering', 'live_degraded', 'degraded'],
    finder: ['ready', 'unmeasured', 'cpu_fallback', 'none_selected', 'not_downloaded'],
    audio: ['hearing', 'hearing_unlinked', 'nothing_heard', 'broker_down', 'disabled'],
    storage: ['writable', 'not_writable'],
    notifications: ['ready', 'none_enabled', 'dropped']
};

/** The causes, for a test to hold the list and every locale's words to it. */
export function statusCauses(): Readonly<Record<SubsystemKey, readonly string[]>> {
    return STATUS_CAUSES;
}

/**
 * The i18n key for a cause in words, or null for a cause this version cannot word: the chip's state
 * then stands alone, and the raw code is never shown.
 */
export function statusCauseKey(key: SubsystemKey, cause: string | null | undefined): string | null {
    return cause && STATUS_CAUSES[key]?.includes(cause) ? `settings.status.why.${key}.${cause}` : null;
}

/**
 * Whether the column words a verdict's cause. Never from a stale reading: the causes speak in the
 * present tense, and the column already says the reading is out of date. Above the settings on a
 * phone, only for a part that needs a look or whose chip says more than "working".
 */
export function showsCause(
    key: SubsystemKey,
    verdict: Pick<SubsystemVerdict, 'state' | 'cause'>,
    place: { detailed: boolean; stale: boolean }
): boolean {
    if (place.stale) return false;
    return place.detailed || verdict.state !== 'ok' || hasOwnWords(key, verdict.cause);
}
