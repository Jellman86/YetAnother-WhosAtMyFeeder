import { describe, expect, it } from 'vitest';
import overlaySource from './ReclassificationOverlay.svelte?raw';
import scannerSource from './SnapshotAnalysisScanner.svelte?raw';

describe('ReclassificationOverlay snapshot analysis presentation', () => {
    it('sweeps the picture while a snapshot is read, and draws frame bars only for a video', () => {
        expect(overlaySource).toContain('scanning={isSnapshot && !isComplete}');
        expect(overlaySource).toMatch(/\{#if !isSnapshot\}\s*<FrameScanRibbon/);
        expect(overlaySource).toContain('{#if hasFallenBackToSnapshot}');
    });

    it('stops the sweep for a reader who asked for less motion', () => {
        expect(scannerSource).toContain('snapshot-analysis-sweep');
        expect(scannerSource).toContain('motion-reduce:animate-none');
    });
});
