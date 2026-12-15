import type { InstalledModel, ModelMetadata } from '../api/classifier';
import type { SecondOpinionCandidate } from '../api/events';
import type { Detection } from '../api/types';
import { isUnknownBirdLabel } from './count-scene';

export type SecondOpinionStage = 'preparing' | 'loading_model' | 'classifying' | 'comparing';

export interface SecondOpinionProgressState {
    step: 1 | 2 | 3;
    segments: readonly [number, number, number];
}

const BUNDLED_MODEL_ID = 'mobilenet_v2_birds';

const NON_CANONICAL_EXACT_LABELS = new Set([
    'background',
    'life',
    'life (life)'
]);
const NON_CANONICAL_SUBSTRINGS = [' and allies'] as const;

export function canonicalModelId(modelId: string | null | undefined): string {
    const trimmed = (modelId ?? '').trim();
    if (!trimmed) return '';
    return trimmed.toLowerCase() === 'model.tflite' ? BUNDLED_MODEL_ID : trimmed;
}

export function secondOpinionModelConfigured(
    secondaryModelId: string | null | undefined,
    activeModelId: string | null | undefined
): string | null {
    const secondary = canonicalModelId(secondaryModelId);
    if (!secondary) return null;
    const active = canonicalModelId(activeModelId);
    if (active && secondary === active) return null;
    return secondary;
}

export function eligibleSecondOpinionModels(
    installed: readonly InstalledModel[],
    activeModelId: string | null | undefined
): InstalledModel[] {
    const active = canonicalModelId(activeModelId);
    return installed.filter((model) => {
        const artifactKind = (model.metadata?.artifact_kind ?? 'classifier').toLowerCase();
        if (artifactKind !== 'classifier') return false;
        if (model.ready === false) return false;
        if (model.is_active) return false;
        const id = canonicalModelId(model.id);
        return Boolean(id) && id !== active;
    });
}

/**
 * Classifier models from the catalogue that can be downloaded for second opinions without
 * duplicating the active model or models already installed and ready on disk.
 */
export function downloadableSecondOpinionModels(
    available: readonly ModelMetadata[],
    installed: readonly InstalledModel[],
    activeModelId: string | null | undefined
): ModelMetadata[] {
    const active = canonicalModelId(activeModelId);
    const readyIds = new Set(
        installed
            .filter((model) => model.ready !== false)
            .map((model) => canonicalModelId(model.id))
            .filter(Boolean)
    );
    return available
        .filter((model) => {
            const artifactKind = (model.artifact_kind ?? 'classifier').toLowerCase();
            if (artifactKind !== 'classifier') return false;
            const id = canonicalModelId(model.id);
            if (!id || id === active) return false;
            return !readyIds.has(id);
        })
        .sort((a, b) => (a.sort_order ?? 999) - (b.sort_order ?? 999));
}

export function secondOpinionProgress(stage: SecondOpinionStage): SecondOpinionProgressState {
    switch (stage) {
        case 'preparing':
            return { step: 1, segments: [25, 0, 0] };
        case 'loading_model':
            return { step: 1, segments: [60, 0, 0] };
        case 'classifying':
            return { step: 2, segments: [100, 60, 0] };
        case 'comparing':
            return { step: 3, segments: [100, 100, 70] };
    }
}

export function formatSecondOpinionDuration(latencyMs: number): string {
    if (!Number.isFinite(latencyMs) || latencyMs <= 0) return '0\u00a0ms';
    if (latencyMs < 1000) return `${Math.round(latencyMs)}\u00a0ms`;
    const seconds = latencyMs / 1000;
    if (seconds >= 60) return `${Math.round(seconds)}\u00a0s`;
    return `${(Math.round(latencyMs / 100) / 10).toFixed(1)}\u00a0s`;
}

function normalizeSecondaryModel(value: string | null | undefined): string | null {
    const trimmed = (value ?? '').trim();
    return trimmed || null;
}

/**
 * Reconciles the open settings form with a server-side change to `secondary_model_id`
 * (for example, when activating that model as the primary classifier clears it to null).
 * Follows the server value when the form still shows the loaded value or when the staged
 * draft matches the newly active model while the server has cleared it to null.
 */
export function reconcileSavedSecondaryModel(
    reportedSecondary: string | null | undefined,
    loadedSecondary: string | null | undefined,
    formSecondary: string | null | undefined,
    activeModelId?: string | null
): { saved: string | null; form: string | null } | null {
    const saved = normalizeSecondaryModel(reportedSecondary);
    const loaded = normalizeSecondaryModel(loadedSecondary);
    const form = normalizeSecondaryModel(formSecondary);
    const active = canonicalModelId(activeModelId);
    const formMatchesActive = Boolean(active) && Boolean(form) && canonicalModelId(form) === active;

    if (saved === loaded) {
        if (saved === null && formMatchesActive) {
            return { saved: null, form: null };
        }
        return null;
    }

    const nextForm = form === loaded || (saved === null && formMatchesActive) ? saved : form;
    return { saved, form: nextForm };
}

function normalizeName(value: string | null | undefined): string {
    return (value ?? '').trim().replace(/\s+/g, ' ').toLowerCase();
}

function isHiddenSpeciesLabel(
    value: string | null | undefined,
    extraUnknownLabels?: readonly string[]
): boolean {
    const normalized = normalizeName(value);
    if (!normalized) return true;
    if (isUnknownBirdLabel(normalized)) return true;
    if (NON_CANONICAL_EXACT_LABELS.has(normalized)) return true;
    if (NON_CANONICAL_SUBSTRINGS.some((fragment) => normalized.includes(fragment))) return true;
    if (extraUnknownLabels?.some((label) => normalizeName(label) === normalized)) return true;
    return false;
}

export function candidateMatchesDetection(
    candidate: SecondOpinionCandidate,
    detection: Pick<Detection, 'display_name' | 'category_name' | 'scientific_name' | 'common_name' | 'taxa_id'>,
    extraUnknownLabels?: readonly string[]
): boolean {
    const candidatePresentNames = [
        candidate.scientific_name,
        candidate.common_name,
        candidate.display_name,
        candidate.label
    ]
        .map((name) => (name ?? '').trim())
        .filter(Boolean);
    const detectionPresentNames = [
        detection.scientific_name,
        detection.common_name,
        detection.display_name,
        detection.category_name
    ]
        .map((name) => (name ?? '').trim())
        .filter(Boolean);

    const candidateUsableNames = candidatePresentNames
        .filter((name) => !isHiddenSpeciesLabel(name, extraUnknownLabels))
        .map(normalizeName);
    const detectionUsableNames = detectionPresentNames
        .filter((name) => !isHiddenSpeciesLabel(name, extraUnknownLabels))
        .map(normalizeName);

    const candidateOnlyHidden = candidatePresentNames.length > 0 && candidateUsableNames.length === 0;
    const detectionOnlyHidden = detectionPresentNames.length > 0 && detectionUsableNames.length === 0;
    if (candidateOnlyHidden || detectionOnlyHidden) {
        return false;
    }

    const candidateHasIdentity = candidate.taxa_id != null || candidateUsableNames.length > 0;
    const detectionHasIdentity = detection.taxa_id != null || detectionUsableNames.length > 0;
    if (!candidateHasIdentity || !detectionHasIdentity) {
        return false;
    }

    if (candidate.taxa_id != null && detection.taxa_id != null) {
        return candidate.taxa_id === detection.taxa_id;
    }

    const candidateSci = !isHiddenSpeciesLabel(candidate.scientific_name, extraUnknownLabels)
        ? normalizeName(candidate.scientific_name)
        : '';
    const detectionSci = !isHiddenSpeciesLabel(detection.scientific_name, extraUnknownLabels)
        ? normalizeName(detection.scientific_name)
        : '';
    if (candidateSci && detectionSci) {
        return candidateSci === detectionSci;
    }

    const detectionNames = new Set(detectionUsableNames);
    return candidateUsableNames.some((name) => detectionNames.has(name));
}

export function candidateCanBeApplied(
    candidate: SecondOpinionCandidate,
    extraUnknownLabels?: readonly string[]
): boolean {
    const names = [candidate.scientific_name, candidate.common_name, candidate.display_name, candidate.label]
        .map((value) => (value ?? '').trim())
        .filter(Boolean);
    if (names.some((name) => isHiddenSpeciesLabel(name, extraUnknownLabels))) {
        return false;
    }
    if (candidate.taxa_id != null || !isHiddenSpeciesLabel(candidate.scientific_name, extraUnknownLabels)) {
        return true;
    }
    return names.length > 0;
}

export function candidateRequestSpecies(candidate: SecondOpinionCandidate): string {
    return (
        candidate.scientific_name?.trim() ||
        candidate.common_name?.trim() ||
        candidate.display_name.trim() ||
        candidate.label.trim()
    );
}
