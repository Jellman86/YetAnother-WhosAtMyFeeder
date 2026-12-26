import { describe, expect, it } from 'vitest';
import type { AnalysisStatus, AnalyzeUnknownsResult } from '../api/maintenance';
import { analyseUnknownsMessage, batchAnalysisRemaining } from './analyse-unknowns';

const result = (fields: Partial<AnalyzeUnknownsResult>): AnalyzeUnknownsResult => ({ status: 'queued', count: 0, accepted: 0, message: 'raw server text', ...fields });
const keys = (fields: Partial<AnalyzeUnknownsResult>): string[] => analyseUnknownsMessage(result(fields)).parts.map((part) => part.key.replace('jobs.analyse_unknowns.', ''));

describe('what the owner is told after analysing all unknowns', () => {
    it('says how many visits were queued', () => {
        const message = analyseUnknownsMessage(result({ count: 3, accepted: 3, total_candidates: 3 }));
        expect(message.tone).toBe('success');
        expect(message.parts).toHaveLength(1);
        expect(message.parts[0]).toMatchObject({ key: 'jobs.analyse_unknowns.queued', values: { count: 3 } });
    });

    it('says when one run could not take them all', () => {
        expect(keys({ accepted: 50, remaining_candidates: 12 })).toEqual(['queued', 'more_left']);
        expect(keys({ accepted: 50, scan_truncated: true })).toEqual(['queued', 'more_left']);
    });

    it('never reports the work in the way as visits queued', () => {
        expect(keys({ status: 'deferred', count: 7, pending_maintenance: 7 })).toEqual(['busy']);
        expect(keys({ status: 'in_progress', count: 1 })).toEqual(['busy']);
    });

    it('blames Frigate only when Frigate did not answer', () => {
        expect(keys({ status: 'deferred', pending_maintenance: 0, active_maintenance: 0 })).toEqual(['frigate_unavailable']);
        expect(keys({ precheck_errors: 2, total_candidates: 2 })).toEqual(['frigate_unavailable']);
    });

    it('tells an empty history, a full queue and nothing usable apart', () => {
        expect(keys({ total_candidates: 0 })).toEqual(['none']);
        expect(keys({ total_candidates: 4, dropped_full: 1 })).toEqual(['queue_full']);
        expect(keys({ total_candidates: 4, skipped_no_clip: 4 })).toEqual(['nothing_new']);
    });
});

describe('batchAnalysisRemaining', () => {
    it('counts batch work only, not automatic analysis of new visits', () => {
        const status = { pending: 9, active: 1, circuit_open: false, pending_maintenance: 4, active_maintenance: 1 } as AnalysisStatus;
        expect(batchAnalysisRemaining(status)).toBe(5);
        expect(batchAnalysisRemaining({ ...status, pending_maintenance: null, active_maintenance: null })).toBe(0);
        expect(batchAnalysisRemaining(null)).toBe(0);
    });
});
