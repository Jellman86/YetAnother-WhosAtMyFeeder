import type { AnalysisStatus, AnalyzeUnknownsResult } from '../api/maintenance';

export interface AnalyseUnknownsMessage {
    tone: 'success' | 'info' | 'warning';
    /** Sentences in reading order; each is its own string so every language can order its words. */
    parts: { key: string; default: string; values?: Record<string, number> }[];
}

const count = (value: number | null | undefined): number => Math.max(0, Math.floor(Number(value) || 0));

/** Visits still waiting for, or in, a batch analysis; the server refuses a second batch until it is 0. */
export function batchAnalysisRemaining(status: AnalysisStatus | null): number {
    return count(status?.pending_maintenance) + count(status?.active_maintenance);
}

/** What the owner is told after asking for every Unknown bird visit to be analysed again. */
export function analyseUnknownsMessage(result: AnalyzeUnknownsResult): AnalyseUnknownsMessage {
    const accepted = count(result.accepted ?? result.count);
    // A refused request reports the work in the way as its count, never as visits queued.
    const refused = result.status === 'in_progress' || (result.status === 'deferred' && count(result.pending_maintenance) + count(result.active_maintenance) > 0);
    if (refused) {
        return {
            tone: 'info',
            parts: [{ key: 'jobs.analyse_unknowns.busy', default: 'Other maintenance work is still running, so nothing was queued. Start the analysis again when it finishes.' }]
        };
    }
    if (accepted > 0) {
        const parts: AnalyseUnknownsMessage['parts'] = [
            {
                key: 'jobs.analyse_unknowns.queued',
                default: '{count, plural, one {# Unknown bird visit queued for video analysis.} other {# Unknown bird visits queued for video analysis.}}',
                values: { count: accepted }
            }
        ];
        if (count(result.remaining_candidates) > 0 || result.scan_truncated) {
            parts.push({ key: 'jobs.analyse_unknowns.more_left', default: 'More are left. Start it again when these finish.' });
        }
        return { tone: 'success', parts };
    }
    if (result.status === 'deferred' || count(result.precheck_errors) > 0) {
        return {
            tone: 'warning',
            parts: [{ key: 'jobs.analyse_unknowns.frigate_unavailable', default: 'Frigate did not answer, so nothing was queued. Check that it is running, then start the analysis again.' }]
        };
    }
    if (count(result.dropped_full) > 0) {
        return {
            tone: 'warning',
            parts: [{ key: 'jobs.analyse_unknowns.queue_full', default: 'The video analysis queue is full, so nothing was queued. Start the analysis again when it has gone down.' }]
        };
    }
    if (count(result.total_candidates) === 0) {
        return { tone: 'info', parts: [{ key: 'jobs.analyse_unknowns.none', default: 'There are no Unknown bird visits to analyse.' }] };
    }
    return {
        tone: 'info',
        parts: [{ key: 'jobs.analyse_unknowns.nothing_new', default: 'Nothing new was queued. These visits are already queued or have no clip left in Frigate.' }]
    };
}
