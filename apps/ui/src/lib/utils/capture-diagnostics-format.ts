import type { CaptureDiagnosticKind, CaptureDiagnosticStep, CaptureDiagnosticStepStatus } from '../api/capture-diagnostics';
import { ApiRequestError } from '../api/core';
import type { Tone } from '../components/ui/tone';
import { parseTimestampString } from './timestamp';

/** The parts of JSON text that are told apart on screen. `space` is whitespace, and anything that is not JSON. */
export type JsonTokenKind = 'key' | 'string' | 'number' | 'boolean' | 'null' | 'punctuation' | 'space';

interface JsonToken {
    kind: JsonTokenKind;
    text: string;
}

// A string is followed by its colon only when it is a key. The last branch takes what nothing else did,
// so every character of the input lands in exactly one token.
const JSON_PART = /("(?:[^"\\]|\\.)*")(?=(\s*:)?)|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|(true|false)|(null)|([{}[\],:])|(\s+|[^])/g;

/**
 * Splits JSON text into typed pieces for a highlighted view. The pieces are plain text that the view
 * renders as text, so nothing in a log can become markup; joined together they are the input again.
 */
export function tokenizeJson(text: string): JsonToken[] {
    return [...text.matchAll(JSON_PART)].map((match): JsonToken => {
        const [part, string, colon, number, boolean, nothing, punctuation] = match;
        if (string !== undefined) return { kind: colon === undefined ? 'string' : 'key', text: part };
        if (number !== undefined) return { kind: 'number', text: part };
        if (boolean !== undefined) return { kind: 'boolean', text: part };
        if (nothing !== undefined) return { kind: 'null', text: part };
        return { kind: punctuation === undefined ? 'space' : 'punctuation', text: part };
    });
}

/** The one text form of a log: what the JSON view shows is what Copy JSON and Download JSON produce. */
export function diagnosticJson(value: unknown): string {
    return JSON.stringify(value ?? null, null, 2);
}

/** A safe, sortable filename for a downloaded capture diagnostic log. */
export function captureLogFilename(kind: CaptureDiagnosticKind, captureId: string, generatedAt: string): string {
    const safeId = captureId.replace(/[^a-zA-Z0-9._-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64) || 'capture';
    const parsed = Date.parse(generatedAt);
    const stamp = Number.isFinite(parsed) ? new Date(parsed).toISOString() : new Date(0).toISOString();
    return `yawamf-capture-log-${kind}-${safeId}-${stamp.slice(0, 19).replace(/[:T]/g, '-')}.json`;
}

interface DurationReading {
    unit: 'ms' | 's' | 'min';
    value: string;
}

/**
 * A length of time in the unit a person reads it in, its number in the given language; null when it
 * was not measured. With `smallest` at seconds, a column of offsets keeps one unit from the first on.
 */
export function durationReading(ms: number | null | undefined, language: string | null | undefined, smallest: 'ms' | 's' = 'ms'): DurationReading | null {
    if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return null;
    const write = (value: number, decimals: number): string =>
        new Intl.NumberFormat(language ?? undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }).format(value);
    // Each limit is where the rounded figure would reach the next unit.
    if (smallest === 'ms' && ms < 999.5) return { unit: 'ms', value: write(ms, ms > 0 && ms < 1 ? 1 : 0) };
    if (ms < 59_950) return { unit: 's', value: write(ms / 1000, 1) };
    return { unit: 'min', value: write(ms / 60_000, 1) };
}

/** The steps as they happened. When any time cannot be read, the server's own order stands. */
export function orderSteps(steps: readonly CaptureDiagnosticStep[]): CaptureDiagnosticStep[] {
    const timed = steps.map((step) => ({ step, at: parseTimestampString(step.timestamp).ms }));
    if (timed.every((entry): entry is { step: CaptureDiagnosticStep; at: number } => entry.at !== null)) {
        timed.sort((a, b) => a.at - b.at);
    }
    return timed.map(({ step }) => step);
}

/** How long after the first step this one happened; null when either time cannot be read. */
export function stepOffsetMs(step: CaptureDiagnosticStep, first: CaptureDiagnosticStep | undefined): number | null {
    const at = parseTimestampString(step.timestamp).ms;
    const start = parseTimestampString(first?.timestamp).ms;
    return at === null || start === null ? null : at - start;
}

const TONE_BY_STATUS: Readonly<Record<CaptureDiagnosticStepStatus, Tone>> = {
    ok: 'ok',
    fallback: 'attention',
    veto: 'neutral',
    error: 'fail',
    skipped: 'neutral',
    info: 'neutral'
};

/** The tone of a step's status. A word a newer server may send is neutral, never rounded up to healthy. */
export function stepTone(status: string): Tone {
    return (TONE_BY_STATUS as Readonly<Partial<Record<string, Tone>>>)[status] ?? 'neutral';
}

interface DiagnosticData {
    /** Single values and lists of them, as name and text. */
    facts: Array<[string, string]>;
    /** Whatever holds more values inside it, kept whole for the JSON view; null when there is none. */
    nested: unknown;
}

const isSingle = (value: unknown): boolean => typeof value !== 'object' || value === null;

/** Splits a step's or a subsystem's data into a short list of facts and the structures beside them. */
export function splitDiagnosticData(data: unknown): DiagnosticData {
    if (data === null || data === undefined) return { facts: [], nested: null };
    if (typeof data !== 'object' || Array.isArray(data)) return { facts: [], nested: data };
    const facts: DiagnosticData['facts'] = [];
    const nested: Array<[string, unknown]> = [];
    for (const [key, value] of Object.entries(data)) {
        if (isSingle(value)) facts.push([key, String(value)]);
        else if (Array.isArray(value) && value.every(isSingle)) facts.push([key, JSON.stringify(value)]);
        else nested.push([key, value]);
    }
    return { facts, nested: nested.length > 0 ? Object.fromEntries(nested) : null };
}

export type DiagnosticFailure = 'missing' | 'signed_out' | 'unread';

/** Why a log could not be read, as far as it changes what the owner can do next. */
export function diagnosticFailure(error: unknown): DiagnosticFailure {
    if (error instanceof ApiRequestError) {
        if (error.status === 404) return 'missing';
        if (error.status === 401 || error.status === 403) return 'signed_out';
    }
    return 'unread';
}
