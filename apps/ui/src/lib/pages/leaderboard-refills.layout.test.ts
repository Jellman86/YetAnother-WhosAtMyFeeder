import { describe, expect, it } from 'vitest';

import leaderboardSource from './Species.svelte?raw';
import dialogSource from '../components/RecordRefillDialog.svelte?raw';

// Feeder refills on the Leaderboard timeline (#946).
describe('refills on the Leaderboard', () => {
    it('are the owner’s alone: drawn, listed and recorded only with owner access', () => {
        expect(leaderboardSource).toContain('const canRecordRefills = $derived(authStore.hasOwnerAccess);');
        expect(leaderboardSource).toContain('canRecordRefills && timeline ? refillsShown(timeline.refills');
        expect(leaderboardSource).toContain('{#if canRecordRefills && timeline}');
        expect(leaderboardSource).toContain('{#if recordingRefill && canRecordRefills}');
    });

    it('mark each refill by shape as well as colour, with a key that says so in words', () => {
        expect(leaderboardSource).toContain("id: 'leaderboardRefills'");
        expect(leaderboardSource).toContain('ctx.setLineDash([4, 3]);');
        expect(leaderboardSource).toContain('data-leaderboard-refill-key');
        expect(leaderboardSource).toContain("$_('leaderboard.refill.key'");
        // The marker is ink, not amber: nothing about a refill needs a person.
        expect(leaderboardSource).toContain("getPropertyValue('--ink-strong')");
    });

    it('carry their exact times in the chart table, beside the bucket they are drawn on', () => {
        expect(leaderboardSource).toContain('const perBucket = refillsPerBucket(refillMarkers, table.rows.length);');
        expect(leaderboardSource).toContain("$_('leaderboard.refill.table_column', { default: 'Refills' })");
    });

    it('are deleted only after a question that says the delete is permanent', () => {
        expect(leaderboardSource).toContain("tone: 'danger'");
        expect(leaderboardSource).toContain("'The refill at {when} is removed for good and leaves the chart. Record it again if you need it back.'");
    });

    it('are recorded through a dialog built from the shared kit', () => {
        for (const piece of ['use:portal', 'trapFocus(dialog)', 'lockDocumentScroll()', '<DialogHeader', 'aria-modal="true"', 'class="select-base', 'class="input-base', 'class="btn btn-primary']) {
            expect(dialogSource).toContain(piece);
        }
        // Every field is labelled and explained, and a refusal is announced.
        for (const id of ['record-refill-when', 'record-refill-camera', 'record-refill-note']) {
            expect(dialogSource).toContain(`for="${id}"`);
            expect(dialogSource).toContain(`aria-describedby="${id}-help"`);
        }
        expect(dialogSource).toContain('role="alert"');
        expect(dialogSource).toContain("source: 'manual'");
    });
});
