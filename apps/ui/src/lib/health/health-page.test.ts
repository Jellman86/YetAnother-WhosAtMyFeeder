import { describe, expect, it } from 'vitest';
import type { MeasuredHealthProblem, ServiceConnections } from '../api/diagnostics';
import { captureListQueryKind, effectiveCaptureFilter, healthPageVerdict, otherMeasuredProblems, traceReading } from './health-page';

const problem = (id: string, severity: MeasuredHealthProblem['severity'] = 'warning'): MeasuredHealthProblem => ({
    id,
    component: 'test',
    severity,
    title: id,
    summary: `${id} summary`
});

const connected = {
    mqtt: { state: 'connected', server: 'mqtt', port: 1883 },
    frigate: { state: 'reachable', url: 'http://frigate:5000', availability: 'online' },
    generated_at: '2026-12-20T00:00:00Z'
} as ServiceConnections;

describe('the measured problems Health lists', () => {
    it('lists a connection problem once, in the words Health already has for it', () => {
        const measured = [problem('mqtt_disconnected', 'error'), problem('frigate_unreachable', 'error'), problem('disk_pressure')];
        expect(otherMeasuredProblems(measured, ['mqtt_down', 'frigate_down']).map((item) => item.id)).toEqual(['disk_pressure']);
    });

    it('keeps the server copy when Health has not worded the connection, so nothing measured is hidden', () => {
        expect(otherMeasuredProblems([problem('mqtt_disconnected', 'error')], []).map((item) => item.id)).toEqual(['mqtt_disconnected']);
    });

    it('puts failures before warnings and keeps the server order within each', () => {
        const measured = [problem('a'), problem('b', 'error'), problem('c'), problem('d', 'error')];
        expect(otherMeasuredProblems(measured, []).map((item) => item.id)).toEqual(['b', 'd', 'a', 'c']);
        expect(otherMeasuredProblems(null, [])).toEqual([]);
    });
});

describe('the Health verdict', () => {
    it('is never healthy beside a problem measured now', () => {
        expect(healthPageVerdict('ok', connected, 0)).toBe('ok');
        expect(healthPageVerdict('ok', connected, 1)).toBe('degraded');
        expect(healthPageVerdict('error', connected, 2)).toBe('error');
    });

    it('claims nothing about connections that were not read', () => {
        expect(healthPageVerdict('ok', null, 0)).toBe('unknown');
    });
});

describe('how a capture is known', () => {
    it('counts the steps written down as they happened', () => {
        expect(traceReading({ has_recorded_steps: true, recorded_steps_count: 7 })).toEqual({ kind: 'recorded', steps: 7 });
    });

    it('says a capture with no written steps was reconstructed', () => {
        expect(traceReading({ has_recorded_steps: false, recorded_steps_count: 0 })).toEqual({ kind: 'reconstructed' });
    });
});

describe('the Health recent capture filter', () => {
    it('narrows to bird captures whenever Garden is disabled', () => {
        expect(effectiveCaptureFilter('all', false)).toBe('bird');
        expect(effectiveCaptureFilter('bird', false)).toBe('bird');
        expect(effectiveCaptureFilter('garden', false)).toBe('bird');
        expect(captureListQueryKind('all', false)).toBe('bird');
        expect(captureListQueryKind('garden', false)).toBe('bird');
    });

    it('keeps all, bird, and garden filters when Garden is enabled', () => {
        expect(effectiveCaptureFilter('all', true)).toBe('all');
        expect(effectiveCaptureFilter('bird', true)).toBe('bird');
        expect(effectiveCaptureFilter('garden', true)).toBe('garden');
        expect(captureListQueryKind('all', true)).toBeNull();
        expect(captureListQueryKind('bird', true)).toBe('bird');
        expect(captureListQueryKind('garden', true)).toBe('garden');
    });
});
