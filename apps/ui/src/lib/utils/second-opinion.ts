import type { InstalledModel } from '../api/classifier';
import type { SecondOpinionCandidate } from '../api/events';
import type { Detection } from '../api/types';

const BUNDLED_MODEL_ID = 'mobilenet_v2_birds';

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

function normalizeName(value: string | null | undefined): string {
    return (value ?? '').trim().replace(/\s+/g, ' ').toLowerCase();
}

export function candidateMatchesDetection(
    candidate: SecondOpinionCandidate,
    detection: Pick<Detection, 'display_name' | 'category_name' | 'scientific_name' | 'common_name' | 'taxa_id'>
): boolean {
    if (candidate.taxa_id != null && detection.taxa_id != null) {
        return candidate.taxa_id === detection.taxa_id;
    }
    const candidateSci = normalizeName(candidate.scientific_name);
    const detectionSci = normalizeName(detection.scientific_name);
    if (candidateSci && detectionSci) {
        return candidateSci === detectionSci;
    }
    const detectionNames = new Set(
        [detection.scientific_name, detection.common_name, detection.display_name, detection.category_name]
            .map(normalizeName)
            .filter((name) => Boolean(name) && name !== 'unknown bird' && name !== 'unknown')
    );
    const candidateNames = [candidate.scientific_name, candidate.common_name, candidate.display_name, candidate.label]
        .map(normalizeName)
        .filter((name) => Boolean(name) && name !== 'unknown bird' && name !== 'unknown');
    return candidateNames.some((name) => detectionNames.has(name));
}

const NON_SPECIES_CANDIDATE_LABELS = new Set([
    'unknown',
    'unknown bird',
    'background',
    'not a bird',
    'no bird',
    'life'
]);

export function candidateCanBeApplied(candidate: SecondOpinionCandidate): boolean {
    if (candidate.taxa_id != null || normalizeName(candidate.scientific_name)) {
        return true;
    }
    const labels = [candidate.display_name, candidate.common_name, candidate.label]
        .map(normalizeName)
        .filter(Boolean);
    return labels.length > 0 && labels.every((label) => !NON_SPECIES_CANDIDATE_LABELS.has(label));
}

export function candidateRequestSpecies(candidate: SecondOpinionCandidate): string {
    return (
        candidate.scientific_name?.trim() ||
        candidate.common_name?.trim() ||
        candidate.display_name.trim() ||
        candidate.label.trim()
    );
}

/**
 * Reconciles the Settings form's `secondary_model_id` after an out-of-band model activation
 * clears or updates it on the server. Adopts the saved server value when the owner has not
 * edited the selector (or when an unsaved draft now collides with the newly active model),
 * while preserving unrelated unsaved edits.
 */
export function reconcileSavedSecondaryModel(
    reportedSaved: string | null | undefined,
    activeModelId: string | null | undefined,
    loadedInForm: string | null,
    currentInForm: string | null
): { saved: string | null; form: string | null } {
    const saved = canonicalModelId(reportedSaved) || null;
    const active = canonicalModelId(activeModelId) || null;
    const current = canonicalModelId(currentInForm) || null;
    const loaded = canonicalModelId(loadedInForm) || null;

    if (current === loaded) {
        return { saved, form: saved };
    }
    if (active && current === active) {
        return { saved, form: saved };
    }
    return { saved, form: currentInForm };
}
