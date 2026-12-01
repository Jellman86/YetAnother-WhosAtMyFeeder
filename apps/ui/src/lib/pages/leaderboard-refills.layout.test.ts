import { describe, expect, it } from 'vitest';

import leaderboardSource from './Species.svelte?raw';
import dialogSource from '../components/RecordRefillDialog.svelte?raw';

// Feeder refills on the Leaderboard timeline (#946).
describe('refills on the Leaderboard', () => {
    it('are shown only when the server answered as to the owner, with a refills array', () => {
        expect(leaderboardSource).toContain('const showRefills = $derived(authStore.hasOwnerAccess && Array.isArray(timeline?.refills));');
        expect(leaderboardSource).toContain('{#if showRefills}');
        expect(leaderboardSource).toContain('{#if showRefills && refillMarkers.length > 0}');
        expect(leaderboardSource).toContain('{#if recordingRefill && showRefills}');
        expect(leaderboardSource).not.toContain('canRecordRefills');
    });

    it('are offered on an empty window too, beside its honest empty state (#1174)', () => {
        const empty = leaderboardSource.slice(leaderboardSource.indexOf("{:else if leaderboardRows.length === 0}"), leaderboardSource.indexOf('data-leaderboard-layout'));
        expect(empty).toContain("$_('leaderboard.today_empty_title'");
        expect(empty).toContain('{#if showRefills}');
        expect(empty).toContain('{@render timelineFigure()}');
        expect(empty).toContain('{@render refillPanel()}');
    });

    it('ask the server which cameras a refill may name, never the settings list', () => {
        expect(leaderboardSource).not.toContain('settingsStore.settings?.cameras');
        expect(dialogSource).toContain('fetchRefillCameras(cameraRequest.signal)');
        expect(dialogSource).toContain('data-record-refill-camera-help');
    });

    it('come only from the timeline read again after each write, never from the page’s own reckoning', () => {
        expect(leaderboardSource).toContain('async function readRefillsAgain(): Promise<boolean>');
        expect(leaderboardSource).toContain('if (generation !== refillReadGeneration || session !== authStore.sessionGeneration) return false;');
        expect(leaderboardSource).toContain("const shownRefills = $derived<TimelineRefill[]>(showRefills && !refillsUnread ? (timeline?.refills ?? []) : []);");
        expect(leaderboardSource).not.toContain('refillEdits');
        // Every write holds the refill actions until that read lands.
        expect(leaderboardSource.match(/disabled=\{refillBusy\}/g)?.length).toBeGreaterThanOrEqual(3);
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
