import { describe, expect, it } from 'vitest';
import { publishedLocales } from './authored-locales';


type LocaleRoot = Record<string, unknown>;

function pick(obj: LocaleRoot, path: string): unknown {
    return path.split('.').reduce<unknown>((current, segment) => {
        if (!current || typeof current !== 'object') return undefined;
        return (current as Record<string, unknown>)[segment];
    }, obj);
}

const REQUIRED_KEYS = [
    'settings.detection.personalized_rerank',
    'settings.detection.personalized_rerank_desc',
    'settings.detection.video_frames',
    'settings.detection.inference_provider',
    'settings.detection.inference_provider_desc',
    'settings.detection.provider_auto',
    'settings.detection.provider_cpu',
    'settings.detection.provider_cuda',
    'settings.detection.provider_intel_gpu',
    'settings.detection.provider_intel_cpu',
    'settings.detection.execution_mode',
    'settings.detection.execution_mode_desc',
    'settings.detection.mode_subprocess',
    'settings.detection.mode_in_process',
    'settings.detection.gpu_setup_docs',
    'settings.detection.cuda_runtime_only',
    'settings.detection.openvino_status',
    'settings.detection.intel_gpu_status',
    'settings.detection.auto_detected',
    'settings.detection.auto_detected_verified',
    'settings.detection.auto_detected_unverified',
    'settings.detection.selected_provider_label',
    'settings.detection.active_provider_label',
    'settings.detection.inference_backend_label',
    'settings.detection.image_flavor_label',
    'settings.detection.packaged_providers_label',
    'settings.detection.image_flavor_mismatch',
    'settings.detection.personalization_status_label',
    'settings.detection.personalization_active_pairs',
    'settings.detection.personalization_owner_tags',
    'settings.detection.personalization_video_tags',
    'settings.detection.personalization_sources_summary',
    'settings.detection.personalization_feedback_rows',
    'settings.detection.personalization_min_tags',
    'settings.danger.clear_feedback_button',
    'settings.danger.clear_owner_feedback_button',
    'settings.danger.clear_video_feedback_button',
    'settings.danger.clear_feedback_confirm',
    'settings.danger.clear_owner_feedback_confirm',
    'settings.danger.clear_video_feedback_confirm',
    'settings.danger.feedback_cleared',
    'settings.danger.feedback_cleared_count',
    'settings.danger.owner_feedback_cleared',
    'settings.danger.video_feedback_cleared',
    'settings.danger.clear_feedback_error',
    'settings.detection.provider_fallback_reason',
    'settings.detection.openvino_compile_failure',
    'settings.detection.openvino_compile_failure_detail',
    'settings.detection.openvino_diagnostics',
    'settings.detection.model_manager_refresh',
    'settings.detection.model_manager_in_use',
    'settings.detection.model_manager_architecture',
    'settings.detection.model_manager_accuracy',
    'settings.detection.model_manager_runtime',
    'settings.detection.model_manager_provider_pills',
    'settings.detection.model_manager_downloading',
    'settings.detection.model_manager_redownloading',
    'settings.detection.model_manager_activating',
    'settings.detection.model_manager_activate',
    'settings.detection.model_manager_redownload',
    'settings.detection.model_manager_activate_error',
    'settings.detection.model_manager_load_error',
    'settings.detection.model_manager_status_unavailable',
    'settings.detection.model_manager_status_refresh_failed',
    'settings.detection.model_manager_start_failed',
    'settings.detection.model_manager_provider_active_suffix',
    'settings.detection.model_manager_provider_fallback_suffix',
    'settings.detection.model_manager_provider_cpu',
    'settings.detection.model_manager_provider_cuda',
    'settings.detection.model_manager_provider_intel_cpu',
    'settings.detection.model_manager_provider_intel_gpu',
    'settings.detection.model_manager_repair_needed',
    'settings.detection.model_manager_location_title',
    'settings.detection.model_manager_location_desc',
    'settings.detection.model_manager_location_link',
    'jobs.model_download_title',
    'jobs.model_download_preparing',
    'jobs.model_download_running',
    'jobs.model_download_failed',
    'jobs.model_download_complete'
];

const LOCALES: Array<[string, LocaleRoot]> = publishedLocales();

describe('locale coverage for model picker and detection settings strings', () => {
    for (const [localeName, locale] of LOCALES) {
        it(`${localeName} has required keys`, () => {
            for (const key of REQUIRED_KEYS) {
                const value = pick(locale, key);
                expect(typeof value).toBe('string');
                expect(String(value).length).toBeGreaterThan(0);
            }
        });
    }
});
