import type { Detection, UpdateDetectionResult } from '../api';

export function applyManualTagResult(detection: Detection, result: UpdateDetectionResult): Detection {
    const identificationChanged = result.status === 'updated';
    return {
        ...detection,
        display_name: result.new_species,
        category_name: result.category_name ?? result.scientific_name ?? result.new_species,
        scientific_name: result.scientific_name !== undefined
            ? result.scientific_name
            : (identificationChanged ? null : detection.scientific_name),
        common_name: result.common_name !== undefined
            ? result.common_name
            : (identificationChanged ? null : detection.common_name),
        taxa_id: result.taxa_id !== undefined
            ? result.taxa_id
            : (identificationChanged ? null : detection.taxa_id),
        manual_tagged: result.manual_tagged,
        held_for_review: result.manual_tagged ? false : detection.held_for_review,
        // Both manual-tag API outcomes replace the current evidence on the server.
        // Keeping the old whole-view evidence here reopens the local review queue.
        classification_input: result.manual_tagged ? { source: 'owner_species_choice' } : detection.classification_input,
        model_id: result.model_id !== undefined
            ? result.model_id
            : (identificationChanged ? null : detection.model_id),
        model_name: result.model_name !== undefined
            ? result.model_name
            : (identificationChanged ? null : detection.model_name),
        model_artifact_id: result.model_artifact_id !== undefined
            ? result.model_artifact_id
            : (identificationChanged ? null : detection.model_artifact_id),
        model_output_index: result.model_output_index !== undefined
            ? result.model_output_index
            : (identificationChanged ? null : detection.model_output_index),
        ai_analysis: identificationChanged ? null : detection.ai_analysis,
        ai_analysis_timestamp: identificationChanged ? null : detection.ai_analysis_timestamp
    };
}
