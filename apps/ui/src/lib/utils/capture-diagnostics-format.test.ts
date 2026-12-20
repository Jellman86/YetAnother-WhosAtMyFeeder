import { describe, expect, it } from 'vitest';
import type { CaptureDiagnosticStep } from '../api/capture-diagnostics';
import { ApiRequestError } from '../api/core';
import {
    diagnosticFailure,
    diagnosticJson,
    durationReading,
    isKeyStep,
    orderSteps,
    splitDiagnosticData,
    stepOffsetMs,
    stepTone,
    tokenizeJson,
    type JsonTokenKind
} from './capture-diagnostics-format';

function kinds(text: string): Array<[JsonTokenKind, string]> {
    return tokenizeJson(text)
        .filter((token) => token.kind !== 'space')
        .map((token) => [token.kind, token.text]);
}

function step(id: string, timestamp: string, change: Partial<CaptureDiagnosticStep> = {}): CaptureDiagnosticStep {
    return { id, timestamp, stage: 'trigger', title: id, status: 'ok', data: {}, ...change };
}

describe('tokenizeJson', () => {
    it('tells keys, strings, numbers, booleans and null apart', () => {
        expect(kinds('{"a": "x", "n": -1.5e-3, "t": true, "f": false, "z": null}')).toEqual([
            ['punctuation', '{'],
            ['key', '"a"'], ['punctuation', ':'], ['string', '"x"'], ['punctuation', ','],
            ['key', '"n"'], ['punctuation', ':'], ['number', '-1.5e-3'], ['punctuation', ','],
            ['key', '"t"'], ['punctuation', ':'], ['boolean', 'true'], ['punctuation', ','],
            ['key', '"f"'], ['punctuation', ':'], ['boolean', 'false'], ['punctuation', ','],
            ['key', '"z"'], ['punctuation', ':'], ['null', 'null'],
            ['punctuation', '}']
        ]);
    });

    it('keeps an escaped quote, a trailing backslash and JSON inside a string in one token', () => {
        for (const value of ['say "hi"', 'C:\\', '{"a": true, "b": [1, null]}', 'a: b, c', 'line\nbreak', '\u0007é🐦', '']) {
            const text = JSON.stringify({ value });
            expect(kinds(text)[3]).toEqual(['string', JSON.stringify(value)]);
            expect(kinds(text)).toHaveLength(5);
        }
    });

    it('reads a key that holds a quote or a colon as a key', () => {
        expect(kinds(JSON.stringify({ 'a":b': 1 }))[1]).toEqual(['key', '"a\\":b"']);
    });

    it('walks nested objects and arrays, and a string inside an array is not a key', () => {
        const found = kinds(JSON.stringify({ box: [0.1, 2], birds: [{ name: 'Dunnock' }, 'x'] }, null, 2));
        expect(found.filter(([kind]) => kind === 'key').map(([, text]) => text)).toEqual(['"box"', '"birds"', '"name"']);
        expect(found.filter(([kind]) => kind === 'string').map(([, text]) => text)).toEqual(['"Dunnock"', '"x"']);
        expect(found.filter(([kind]) => kind === 'number').map(([, text]) => text)).toEqual(['0.1', '2']);
    });

    it('gives back every character it was given, so nothing is lost, added or turned into markup', () => {
        const hostile = { '<img src=x onerror=alert(1)>': '</span><script>alert("x")</script>&amp;', list: [[], {}, [null]] };
        const text = JSON.stringify(hostile, null, 2);
        const tokens = tokenizeJson(text);
        expect(tokens.map((token) => token.text).join('')).toBe(text);
        expect(tokens.find((token) => token.text.includes('<script>'))?.kind).toBe('string');
        // Text that is not JSON still comes back whole rather than throwing or looping.
        for (const broken of ['', '{"open', 'undefined {', '\\']) {
            expect(tokenizeJson(broken).map((token) => token.text).join('')).toBe(broken);
        }
    });

    it('handles a long log without backtracking', () => {
        const text = JSON.stringify(Array.from({ length: 20_000 }, (_, id) => ({ id, note: '\\"'.repeat(10) })));
        const started = Date.now();
        expect(tokenizeJson(text).length).toBeGreaterThan(100_000);
        expect(Date.now() - started).toBeLessThan(2_000);
    });
});

describe('diagnosticJson', () => {
    it('is the pretty-printed JSON that copy, paste and the highlighted view share', () => {
        const log = { capture_id: 'a"b', steps: [], evidence: { frigate: { score: 0.5 } } };
        expect(diagnosticJson(log)).toBe(JSON.stringify(log, null, 2));
        expect(JSON.parse(diagnosticJson(log))).toEqual(log);
    });

    it('writes a missing value as null rather than nothing', () => {
        expect(diagnosticJson(undefined)).toBe('null');
    });
});

describe('durationReading', () => {
    it('picks the unit a person reads it in', () => {
        expect(durationReading(0, 'en')).toEqual({ unit: 'ms', value: '0' });
        expect(durationReading(0.42, 'en')).toEqual({ unit: 'ms', value: '0.4' });
        expect(durationReading(42.3, 'en')).toEqual({ unit: 'ms', value: '42' });
        expect(durationReading(3200, 'en')).toEqual({ unit: 's', value: '3.2' });
        expect(durationReading(90_000, 'en')).toEqual({ unit: 'min', value: '1.5' });
    });

    it('never rounds up to 1,000 ms or 60.0 s', () => {
        expect(durationReading(999.7, 'en')).toEqual({ unit: 's', value: '1.0' });
        expect(durationReading(59_980, 'en')).toEqual({ unit: 'min', value: '1.0' });
    });

    it('can keep offsets in seconds from the first step on', () => {
        expect(durationReading(0, 'en', 's')).toEqual({ unit: 's', value: '0.0' });
        expect(durationReading(400, 'en', 's')).toEqual({ unit: 's', value: '0.4' });
        expect(durationReading(90_000, 'en', 's')).toEqual({ unit: 'min', value: '1.5' });
    });

    it('uses the decimal mark of the language on screen', () => {
        expect(durationReading(3200, 'de')?.value).toBe('3,2');
    });

    it('says nothing for a time that was not measured', () => {
        for (const value of [null, undefined, NaN, Infinity, -5]) expect(durationReading(value, 'en')).toBeNull();
    });
});

describe('step order and offsets', () => {
    const late = step('late', '2026-12-20T08:00:01.400Z');
    const early = step('early', '2026-12-20T08:00:00Z');

    it('puts steps in the order they happened and keeps equal times as they came', () => {
        const twin = step('twin', '2026-12-20T08:00:00.000Z');
        expect(orderSteps([late, early, twin]).map(({ id }) => id)).toEqual(['early', 'twin', 'late']);
    });

    it('compares instants across time zones', () => {
        const zoned = step('zoned', '2026-12-20T09:00:00.500+01:00');
        expect(orderSteps([late, zoned, early]).map(({ id }) => id)).toEqual(['early', 'zoned', 'late']);
    });

    it('keeps the order it was given when a time cannot be read, and does not change its input', () => {
        const given = [late, step('undated', 'not a time'), early];
        expect(orderSteps(given).map(({ id }) => id)).toEqual(['late', 'undated', 'early']);
        const readable = [late, early];
        orderSteps(readable);
        expect(readable[0]).toBe(late);
    });

    it('measures each step from the first one', () => {
        expect(stepOffsetMs(early, early)).toBe(0);
        expect(stepOffsetMs(late, early)).toBe(1400);
        expect(stepOffsetMs(step('undated', ''), early)).toBeNull();
        expect(stepOffsetMs(early, undefined)).toBeNull();
    });
});

describe('step meaning', () => {
    it('maps each status to a tone, and an unknown one to neutral', () => {
        expect(['ok', 'fallback', 'veto', 'error', 'skipped', 'info', 'new_word'].map(stepTone)).toEqual([
            'ok', 'attention', 'attention', 'fail', 'neutral', 'neutral', 'neutral'
        ]);
    });

    it('counts trouble and decisions as key steps', () => {
        expect(isKeyStep(step('a', '', { status: 'fallback' }))).toBe(true);
        expect(isKeyStep(step('a', '', { status: 'veto' }))).toBe(true);
        expect(isKeyStep(step('a', '', { status: 'error' }))).toBe(true);
        expect(isKeyStep(step('a', '', { stage: 'policy' }))).toBe(true);
        expect(isKeyStep(step('a', '', { stage: 'owner_action', status: 'info' }))).toBe(true);
        expect(isKeyStep(step('a', '', { stage: 'classification' }))).toBe(false);
        expect(isKeyStep(step('a', '', { status: 'skipped' }))).toBe(false);
    });
});

describe('splitDiagnosticData', () => {
    it('lists single values as facts and keeps structures whole', () => {
        expect(splitDiagnosticData({ label: 'bird', score: 0.91, kept: false, gone: null, region: { x: 1 }, top: [{ x: 1 }] })).toEqual({
            facts: [['label', 'bird'], ['score', '0.91'], ['kept', 'false'], ['gone', 'null']],
            nested: { region: { x: 1 }, top: [{ x: 1 }] }
        });
    });

    it('keeps a list of single values, such as a box, on its own line', () => {
        expect(splitDiagnosticData({ box: [0.1, 2], devices: ['cpu'], none: [] })).toEqual({
            facts: [['box', '[0.1,2]'], ['devices', '["cpu"]'], ['none', '[]']],
            nested: null
        });
    });

    it('has no structure when there is none, and accepts a value that is not an object', () => {
        expect(splitDiagnosticData({ a: 1 }).nested).toBeNull();
        expect(splitDiagnosticData({})).toEqual({ facts: [], nested: null });
        expect(splitDiagnosticData(null)).toEqual({ facts: [], nested: null });
        expect(splitDiagnosticData([1, 2])).toEqual({ facts: [], nested: [1, 2] });
        expect(splitDiagnosticData('text')).toEqual({ facts: [], nested: 'text' });
    });
});

describe('diagnosticFailure', () => {
    it('tells a capture that is gone and a lapsed sign-in from a read that failed', () => {
        expect(diagnosticFailure(new ApiRequestError('gone', 404))).toBe('missing');
        expect(diagnosticFailure(new ApiRequestError('no', 401))).toBe('signed_out');
        expect(diagnosticFailure(new ApiRequestError('no', 403))).toBe('signed_out');
        expect(diagnosticFailure(new ApiRequestError('broken', 500))).toBe('unread');
        expect(diagnosticFailure(new TypeError('Failed to fetch'))).toBe('unread');
    });
});
