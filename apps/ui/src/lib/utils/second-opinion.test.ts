import { describe, expect, it } from 'vitest';
import type { InstalledModel, ModelMetadata } from '../api/classifier';
import type { SecondOpinionCandidate } from '../api/events';
import {
    candidateCanBeApplied,
    candidateMatchesDetection,
    candidateRequestSpecies,
    canonicalModelId,
    downloadableSecondOpinionModels,
    eligibleSecondOpinionModels,
    formatSecondOpinionDuration,
    reconcileSavedSecondaryModel,
    secondOpinionModelConfigured,
    secondOpinionProgress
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
        expect(secondOpinionModelConfigured('convnext_large_inat21', null)).toBe('convnext_large_inat21');
        expect(secondOpinionModelConfigured('convnext_large_inat21', undefined)).toBe('convnext_large_inat21');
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

    it('blocks non-species, abstention, non-canonical, and custom unknown labels from offering a Use action', () => {
        const blockedLabels = [
            'Background',
            'Unknown Bird',
            'Unknown',
            'Unclassified',
            'Unidentified bird',
            'No detection',
            'No detections',
            'No bird',
            'Not a bird',
            'N/A',
            'None',
            'Null',
            'Life',
            'Life (Life)',
            'Finches and allies'
        ];
        for (const label of blockedLabels) {
            expect(
                candidateCanBeApplied({
                    label,
                    display_name: label,
                    scientific_name: null,
                    common_name: null,
                    taxa_id: null,
                    score: 0.91
                }),
                `expected "${label}" to be excluded`
            ).toBe(false);
        }
        expect(
            candidateCanBeApplied({
                label: 'Life',
                display_name: 'Life (Life)',
                scientific_name: 'Life',
                common_name: 'Life',
                taxa_id: 48460,
                score: 0.91
            })
        ).toBe(false);
        expect(
            candidateCanBeApplied(
                {
                    label: 'Feeder post',
                    display_name: 'Feeder post',
                    scientific_name: null,
                    common_name: null,
                    taxa_id: null,
                    score: 0.91
                },
                ['Feeder post']
            )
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

    it('never treats unknown, abstention, non-canonical, or custom unknown labels as species agreement', () => {
        const nonSpeciesLabels = [
            'Unknown Bird',
            'Unclassified',
            'Unidentified bird',
            'No detection',
            'Background',
            'Life',
            'Life (Life)',
            'Corvids and allies'
        ];
        for (const label of nonSpeciesLabels) {
            const detection = {
                display_name: label,
                category_name: label,
                scientific_name: null,
                common_name: null,
                taxa_id: null
            };
            const candidate: SecondOpinionCandidate = {
                label,
                display_name: label,
                scientific_name: null,
                common_name: null,
                taxa_id: null,
                score: 0.84
            };
            expect(candidateMatchesDetection(candidate, detection), `expected "${label}" not to match`).toBe(false);
        }

        expect(
            candidateMatchesDetection(
                {
                    label: 'Life',
                    display_name: 'Life (Life)',
                    scientific_name: 'Life',
                    common_name: 'Life',
                    taxa_id: 48460,
                    score: 0.84
                },
                {
                    display_name: 'Life (Life)',
                    category_name: 'Life',
                    scientific_name: 'Life',
                    common_name: 'Life',
                    taxa_id: 48460
                }
            )
        ).toBe(false);

        expect(
            candidateMatchesDetection(
                {
                    label: 'Feeder post',
                    display_name: 'Feeder post',
                    scientific_name: null,
                    common_name: null,
                    taxa_id: null,
                    score: 0.84
                },
                {
                    display_name: 'Feeder post',
                    category_name: 'Feeder post',
                    scientific_name: null,
                    common_name: null,
                    taxa_id: null
                },
                ['Feeder post']
            )
        ).toBe(false);
    });

    it('reconciles a server-cleared secondary model after activating it on Settings', () => {
        // Server cleared secondary_model_id to null after activating convnext_large_inat21; form had not been edited.
        expect(
            reconcileSavedSecondaryModel(null, 'convnext_large_inat21', 'convnext_large_inat21', 'convnext_large_inat21')
        ).toEqual({ saved: null, form: null });

        // User had staged convnext_large_inat21 before activating it; server saved null, so clear the invalid staged value.
        expect(
            reconcileSavedSecondaryModel(null, null, 'convnext_large_inat21', 'convnext_large_inat21')
        ).toEqual({ saved: null, form: null });

        // Bundled model alias matches too.
        expect(
            reconcileSavedSecondaryModel(null, null, 'mobilenet_v2_birds', 'model.tflite')
        ).toEqual({ saved: null, form: null });

        // User staged a different valid model before activating the previously saved secondary model; preserve the staged choice.
        expect(
            reconcileSavedSecondaryModel(null, 'convnext_large_inat21', 'eva02_large_inat21', 'convnext_large_inat21')
        ).toEqual({ saved: null, form: 'eva02_large_inat21' });

        // Pre-existing saved conflict with no server change stays untouched so the Settings warning remains visible.
        expect(
            reconcileSavedSecondaryModel('small_birds', 'small_birds', 'small_birds', 'small_birds')
        ).toBeNull();

        // Unchanged secondary model is a no-op.
        expect(
            reconcileSavedSecondaryModel('convnext_large_inat21', 'convnext_large_inat21', 'convnext_large_inat21', 'small_birds')
        ).toBeNull();
    });

    it('maps second-opinion stages to ordered 3-segment progress states', () => {
        expect(secondOpinionProgress('preparing')).toEqual({ step: 1, segments: [25, 0, 0] });
        expect(secondOpinionProgress('loading_model')).toEqual({ step: 1, segments: [60, 0, 0] });
        expect(secondOpinionProgress('classifying')).toEqual({ step: 2, segments: [100, 60, 0] });
        expect(secondOpinionProgress('comparing')).toEqual({ step: 3, segments: [100, 100, 70] });
    });

    it('formats second-opinion durations in ms under one second and seconds above', () => {
        expect(formatSecondOpinionDuration(0)).toBe('0\u00a0ms');
        expect(formatSecondOpinionDuration(420)).toBe('420\u00a0ms');
        expect(formatSecondOpinionDuration(1450)).toBe('1.5\u00a0s');
        expect(formatSecondOpinionDuration(20_340)).toBe('20.3\u00a0s');
        expect(formatSecondOpinionDuration(65_400)).toBe('65\u00a0s');
    });

    it('filters downloadable second-opinion models to non-active, not-ready classifiers sorted by sort_order', () => {
        const makeMeta = (id: string, overrides: Partial<ModelMetadata> = {}): ModelMetadata => ({
            id,
            name: id,
            description: '',
            architecture: 'test',
            file_size_mb: 100,
            accuracy_tier: 'High',
            inference_speed: 'Medium',
            runtime: 'onnx',
            download_url: '',
            labels_url: '',
            input_size: 224,
            artifact_kind: 'classifier',
            tier: 'medium',
            taxonomy_scope: 'birds_only',
            recommended_for: '',
            ...overrides
        });

        const available: ModelMetadata[] = [
            makeMeta('small_birds', { sort_order: 1 }),
            makeMeta('eva02_large_inat21', { sort_order: 5 }),
            makeMeta('rope_vit_b14_inat21', { sort_order: 2 }),
            makeMeta('convnext_large_inat21', { sort_order: 3 }),
            makeMeta('rfdetr_nano', { artifact_kind: 'crop_detector', sort_order: 0 })
        ];
        const installed: InstalledModel[] = [
            { id: 'small_birds', path: '/a', labels_path: '/a.txt', is_active: true, ready: true },
            { id: 'convnext_large_inat21', path: '/b', labels_path: '/b.txt', is_active: false, ready: true },
            { id: 'eva02_large_inat21', path: '/c', labels_path: '/c.txt', is_active: false, ready: false }
        ];

        const downloadable = downloadableSecondOpinionModels(available, installed, 'small_birds');
        expect(downloadable.map((m) => m.id)).toEqual(['rope_vit_b14_inat21', 'eva02_large_inat21']);
    });
});
