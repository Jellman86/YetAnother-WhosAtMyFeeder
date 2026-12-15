import { describe, expect, it } from 'vitest';
import detectionModalSource from './DetectionModal.svelte?raw';

describe('DetectionModal video promotion gating', () => {
    it('uses the shared identity-aware gated-promotion helper', () => {
        expect(detectionModalSource).toContain("from '../video-promotion-gate'");
        expect(detectionModalSource).toContain('isVideoPromotionGated(detection)');
    });

    it('hides the favorite action while video reclassification owns the modal', () => {
        expect(detectionModalSource).toContain('let canShowFavoriteAction = $derived(');
        expect(detectionModalSource).toContain('!reclassifyProgress');
        expect(detectionModalSource).toContain('{#if canShowFavoriteAction}');
    });

    it('does not expose the gated reclassify action to guests', () => {
        expect(detectionModalSource).toContain(
            '{#if videoPromotionGated && hasOwnerDetectionActions && onReclassify && !readings}'
        );
        // The disagreement panel that takes its place is read only with owner access.
        expect(detectionModalSource).toContain('const readings = $derived(authStore.hasOwnerAccess ? readingDisagreement(detection) : null);');
        expect(detectionModalSource).not.toContain(
            '{#if videoPromotionGated && !readOnly && onReclassify}'
        );
    });

    it('formats the Video analysis card label with the shared localized videoReadingDisplayName helper', () => {
        expect(detectionModalSource).toContain('videoReadingDisplayName');
        expect(detectionModalSource).toContain('videoReadingDisplayName(');
    });
});
