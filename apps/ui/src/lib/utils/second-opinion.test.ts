import { describe, expect, it } from 'vitest';
import type { InstalledModel } from '../api/classifier';
import type { SecondOpinionCandidate } from '../api/events';
import {
    candidateCanBeApplied,
    candidateMatchesDetection,
    candidateRequestSpecies,
    canonicalModelId,
    eligibleSecondOpinionModels,
    reconcileSavedSecondaryModel,
    secondOpinionModelConfigured
} from './second-opinion';

function installedModel(overrides: Partial<InstalledModel> & { id: string }): InstalledModel {
    return {
        path: `/data/models/${overrides.id}/model.onnx`,
        labels_path: `/data/models/${overrides.id}/labels.txt`,
        is_active: false,
        ready: true,
        metadata: {
            id: overrides.id,
            name: overrides.id,
            description: '',
            architecture: 'ONNX',
            file_size_mb: 100,
            accuracy_tier: 'High',
            inference_speed: 'Medium',
            download_url: '',
            labels_url: '',
            input_size: 224,
            artifact_kind: 'classifier',
            recommended_for: '',
            taxonomy_scope: 'birds_only',
            tier: 'medium'
        },
        ...overrides
    };
}

describe('second-opinion frontend helpers', () => {
    it('normalizes the bundled model filename to mobilenet_v2_birds', () => {
        expect(canonicalModelId('model.tflite')).toBe('mobilenet_v2_birds');
        expect(canonicalModelId(' convnext_large_inat21 ')).toBe('convnext_large_inat21');
        expect(canonicalModelId(null)).toBe('');
    });

    it('returns the configured secondary model only when it differs from the active model', () => {
        expect(secondOpinionModelConfigured(null, 'small_birds')).toBeNull();
        expect(secondOpinionModelConfigured('', 'small_birds')).toBeNull();
        expect(secondOpinionModelConfigured('small_birds', 'small_birds')).toBeNull();
        expect(secondOpinionModelConfigured('mobilenet_v2_birds', 'model.tflite')).toBeNull();
        expect(secondOpinionModelConfigured('convnext_large_inat21', 'small_birds')).toBe('convnext_large_inat21');
    });

    it('lists only ready installed bird classifiers excluding the active model', () => {
        const installed: InstalledModel[] = [
            installedModel({ id: 'small_birds', is_active: true }),
            installedModel({ id: 'convnext_large_inat21' }),
            installedModel({ id: 'eva02_large_inat21', ready: false }),
            installedModel({
                id: 'bird_crop_detector',
                metadata: {
                    id: 'bird_crop_detector',
                    name: 'Bird Crop Detector',
                    description: '',
                    architecture: 'SSD',
                    file_size_mb: 12,
                    accuracy_tier: 'System',
                    inference_speed: 'Fast',
                    download_url: '',
                    labels_url: '',
                    input_size: 300,
                    artifact_kind: 'crop_detector',
                    recommended_for: '',
                    taxonomy_scope: 'system',
                    tier: 'fast'
                }
            })
        ];

        const eligible = eligibleSecondOpinionModels(installed, 'small_birds');
        expect(eligible.map((item) => item.id)).toEqual(['convnext_large_inat21']);
    });

    it('detects when a candidate matches the record species across taxa, scientific, or common names', () => {
        const detection = {
            display_name: 'House Sparrow',
            category_name: 'House Sparrow',
            scientific_name: 'Passer domesticus',
            common_name: 'Haussperling',
            taxa_id: 13858
        };
        const matchingByTaxa: SecondOpinionCandidate = {
            label: 'Passer domesticus',
            display_name: 'House Sparrow',
            scientific_name: 'Passer domesticus',
            common_name: 'House Sparrow',
            taxa_id: 13858,
            score: 0.92
        };
        const different: SecondOpinionCandidate = {
            label: 'Passer montanus',
            display_name: 'Eurasian Tree Sparrow',
            scientific_name: 'Passer montanus',
            common_name: 'Feldsperling',
            taxa_id: 13859,
            score: 0.87
        };

        expect(candidateMatchesDetection(matchingByTaxa, detection)).toBe(true);
        expect(candidateMatchesDetection(different, detection)).toBe(false);
    });

    it('prefers scientific name then common name when building species update payload', () => {
        expect(
            candidateRequestSpecies({
                label: 'Passer montanus',
                display_name: 'Feldsperling',
                scientific_name: 'Passer montanus',
                common_name: 'Feldsperling',
                taxa_id: 13859,
                score: 0.91
            })
        ).toBe('Passer montanus');

        expect(
            candidateRequestSpecies({
                label: 'Eurasian Blue Tit',
                display_name: 'Eurasian Blue Tit',
                scientific_name: null,
                common_name: 'Eurasian Blue Tit',
                taxa_id: null,
                score: 0.88
            })
        ).toBe('Eurasian Blue Tit');
    });

    it('blocks non-species or unknown-bird candidates from offering a Use action', () => {
        expect(
            candidateCanBeApplied({
                label: 'Background',
                display_name: 'Unknown Bird',
                scientific_name: null,
                common_name: null,
                taxa_id: null,
                score: 0.91
            })
        ).toBe(false);
        expect(
            candidateCanBeApplied({
                label: 'Passer montanus',
                display_name: 'Eurasian Tree Sparrow',
                scientific_name: 'Passer montanus',
                common_name: 'Eurasian Tree Sparrow',
                taxa_id: 13859,
                score: 0.91
            })
        ).toBe(true);
    });

    it('reconciles secondary_model_id in Settings after activating a model without creating false dirty state', () => {
        // Saved secondary promoted to active -> server clears secondary_model_id to null; form adopts null.
        expect(
            reconcileSavedSecondaryModel(null, 'convnext_large_inat21', 'convnext_large_inat21', 'convnext_large_inat21')
        ).toEqual({ saved: null, form: null });

        // Unsaved draft now collides with newly activated model -> form clears to avoid HTTP 422.
        expect(
            reconcileSavedSecondaryModel(null, 'convnext_large_inat21', null, 'convnext_large_inat21')
        ).toEqual({ saved: null, form: null });

        // Unrelated unsaved draft stays intact.
        expect(
            reconcileSavedSecondaryModel(null, 'convnext_large_inat21', null, 'eva02_large_inat21')
        ).toEqual({ saved: null, form: 'eva02_large_inat21' });
    });
});
