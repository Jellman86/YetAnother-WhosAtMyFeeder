import { API_BASE, apiFetch, apiFetchJson, fetchWithAbort, handleResponse, mapGuarded, requestScope, type Guarded } from './core';
import type { components, paths } from './generated/openapi';
import type { Detection } from './types';
import { subscribeSettingsUpdates } from './settings';
import { createSharedRead, STATUS_SHARE_MS } from './shared-read';

export type ClassifierStatus = components['schemas']['ClassifierStatusResponse'];

/** Timed out after 10 s, body included, so Settings › Models is never left waiting on a stalled read. */
function requestClassifierStatus(signal?: AbortSignal): Guarded<ClassifierStatus> {
    return apiFetchJson<ClassifierStatus>(`${API_BASE}/classifier/status`, { timeoutMs: 10_000, signal });
}

// The Dashboard's accelerator warning and About's summary and pipeline each show this reading.
const sharedClassifierStatus = createSharedRead(() => requestClassifierStatus(), { shareForMs: STATUS_SHARE_MS, scope: () => requestScope() });

/**
 * A fresh reading, for a view that has just changed the model or must not show an older one. It
 * also becomes the shared reading, so a view opened straight after shows the same.
 */
export function fetchClassifierStatus(signal?: AbortSignal): Guarded<ClassifierStatus> {
    const direct = sharedClassifierStatus.begin();
    return mapGuarded(requestClassifierStatus(signal), (status) => {
        direct.settle(status);
        return status;
    });
}

/** The model or the runtime may have changed (a model action, a settings save): read it again. */
export function invalidateClassifierStatus(): void {
    sharedClassifierStatus.invalidate();
}

// A save from this tab can change the model or the runtime; another tab's arrives as `settings_updated`.
subscribeSettingsUpdates(() => invalidateClassifierStatus());

/** Runs a model action and drops the shared reading after it, whatever the outcome. */
async function changingModels<T>(action: () => Promise<T>): Promise<T> {
    try {
        return await action();
    } finally {
        invalidateClassifierStatus();
    }
}

/** What names birds right now, for a view that shows it; views mounting together share one request. */
export function readClassifierStatus(): Promise<ClassifierStatus> {
    return sharedClassifierStatus.read();
}

/** The small CPU model: it runs on any machine, so it is where setup starts on a Raspberry Pi. */
const RECOMMENDED_SETUP_MODEL_ID = 'mobilenet_v2_birds';

/** Every model the setup step can offer: the catalogue, then installed models it does not list. */
export function setupModelOptions(available: ModelMetadata[], installed: InstalledModel[]): ModelMetadata[] {
    const listed = new Set(available.map((model) => model.id));
    const unlisted = installed.flatMap((model) => (model.metadata && !listed.has(model.id) ? [model.metadata] : []));
    return [...available, ...unlisted];
}

/**
 * The model the setup step opens on. It is always one the list can show: an id with no option
 * would leave the select blank and Continue disabled with nothing to explain it.
 */
export function selectSetupModelId(
    status: ClassifierStatus,
    available: ModelMetadata[],
    installed: InstalledModel[]
): string {
    const options = setupModelOptions(available, installed);
    const selectable = new Set(options.map((model) => model.id));
    const usable = installed.filter((model) => selectable.has(model.id));
    const candidates = [
        usable.find((model) => model.id === (status.effective_model_id ?? ''))?.id,
        usable.find((model) => model.is_active && model.ready !== false)?.id,
        status.image_flavor === 'rpi' ? usable.find((model) => model.id === RECOMMENDED_SETUP_MODEL_ID)?.id : undefined,
        usable.find((model) => model.ready !== false)?.id,
        status.image_flavor === 'rpi' ? RECOMMENDED_SETUP_MODEL_ID : undefined,
        status.active_model_id ?? undefined,
        RECOMMENDED_SETUP_MODEL_ID,
        options[0]?.id
    ];
    return candidates.find((id): id is string => Boolean(id) && selectable.has(id as string)) ?? '';
}

export type DownloadModelResult = paths['/api/classifier/download']['post']['response'];

export async function downloadDefaultModel(): Promise<DownloadModelResult> {
    return changingModels(async () => {
        const response = await apiFetch(`${API_BASE}/classifier/download`, {
            method: 'POST',
        });
        return handleResponse<DownloadModelResult>(response);
    });
}

export type ReclassifyResult = paths['/api/events/{event_id}/reclassify']['post']['response'];

export type UpdateDetectionResult = paths['/api/events/{event_id}']['patch']['response'];

export type BulkUpdateDetectionResult = paths['/api/events/bulk/manual-tag']['patch']['response'];

export type ClassifierLabelsResponse = paths['/api/classifier/labels']['get']['response'];

export async function fetchClassifierLabels(): Promise<ClassifierLabelsResponse> {
    const response = await apiFetch(`${API_BASE}/classifier/labels`);
    return handleResponse<ClassifierLabelsResponse>(response);
}

export async function reclassifyDetection(eventId: string, strategy: 'snapshot' | 'video' = 'snapshot'): Promise<ReclassifyResult> {
    const params = new URLSearchParams({ strategy });
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(eventId)}/reclassify?${params.toString()}`, {
        method: 'POST',
    });
    return handleResponse<ReclassifyResult>(response);
}

/** What a detection reads now, when a decision was taken on an identification that has since changed. */
export type CurrentIdentification = components['schemas']['CurrentIdentification'];
/** The 409 body of PATCH /api/events/{event_id}, as the API declares it. */
type IdentificationChangedResponse = components['schemas']['IdentificationChangedResponse'];

/** The server refused a decision because the visit was changed elsewhere after it was shown. */
export class IdentificationChangedError extends Error {
    readonly status = 409;
    readonly current: CurrentIdentification;

    constructor(message: string, current: CurrentIdentification) {
        super(message);
        this.name = 'IdentificationChangedError';
        this.current = current;
    }
}

function isIdentificationChanged(payload: unknown): payload is IdentificationChangedResponse {
    if (typeof payload !== 'object' || payload === null || !('detail' in payload)) return false;
    const detail = (payload as { detail: unknown }).detail;
    return typeof detail === 'object' && detail !== null && (detail as { code?: unknown }).code === 'identification_changed';
}

async function handleIdentificationResponse<T>(response: Response): Promise<T> {
    if (response.status === 409) {
        const payload: unknown = await response.clone().json().catch(() => null);
        if (isIdentificationChanged(payload)) throw new IdentificationChangedError(payload.detail.message, payload.detail.current);
    }
    return handleResponse<T>(response);
}

/** A capture after Block this species, and the token that undoes the block (null when it cannot be undone). */
export interface BlockedCapture {
    capture: Detection;
    undoToken: string | null;
}

export async function blockSuggestedSpecies(eventId: string, shownCategoryName: string): Promise<BlockedCapture> {
    const body: components['schemas']['BlockSuggestedSpeciesRequest'] = { expected_category_name: shownCategoryName };
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(eventId)}/block-species`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    });
    const { undo_token: undoToken, ...capture } =
        await handleIdentificationResponse<paths['/api/events/{event_id}/block-species']['post']['response']>(response);
    return { capture: capture as unknown as Detection, undoToken: undoToken ?? null };
}

/** The 409 or 410 body of POST /api/events/{event_id}/undo-decision, as the API declares it. */
type UndoRefusedResponse = components['schemas']['UndoRefusedResponse'];
export type UndoRefusedReason = UndoRefusedResponse['detail']['code'];

/** The server wrote nothing: the capture changed after the decision, or its undo is gone. */
export class UndoRefusedError extends Error {
    readonly reason: UndoRefusedReason;

    constructor(message: string, reason: UndoRefusedReason) {
        super(message);
        this.name = 'UndoRefusedError';
        this.reason = reason;
    }
}

function isUndoRefused(payload: unknown): payload is UndoRefusedResponse {
    if (typeof payload !== 'object' || payload === null || !('detail' in payload)) return false;
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail !== 'object' || detail === null) return false;
    const code = (detail as { code?: unknown }).code;
    return code === 'decision_changed' || code === 'undo_unavailable';
}

/** Puts a capture back as it was before a Needs your call decision, and returns it as it reads now (#1179). */
export async function undoReviewDecision(eventId: string, undoToken: string): Promise<Detection> {
    const body: components['schemas']['UndoDecisionRequest'] = { undo_token: undoToken };
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(eventId)}/undo-decision`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    });
    if (response.status === 409 || response.status === 410) {
        const payload: unknown = await response.clone().json().catch(() => null);
        if (isUndoRefused(payload)) throw new UndoRefusedError(payload.detail.message, payload.detail.code);
    }
    const capture = await handleResponse<paths['/api/events/{event_id}/undo-decision']['post']['response']>(response);
    return capture as unknown as Detection;
}

/**
 * Sets a detection's species. `shownCategoryName` is the identification the owner was looking at:
 * given, the server applies the change only while the detection still carries it, and otherwise
 * refuses with what it says now (IdentificationChangedError). `modelId`, when set (for example,
 * when applying a second-opinion result), records that model as the capture's provenance.
 */
export async function updateDetectionSpecies(
    eventId: string,
    displayName: string,
    shownCategoryName?: string | null,
    modelId?: string | null
): Promise<UpdateDetectionResult> {
    const body: components['schemas']['UpdateDetectionRequest'] = { display_name: displayName };
    if (shownCategoryName) body.expected_category_name = shownCategoryName;
    const normalizedModelId = typeof modelId === 'string' ? modelId.trim() : '';
    if (normalizedModelId) body.model_id = normalizedModelId;
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(eventId)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });
    return handleIdentificationResponse<UpdateDetectionResult>(response);
}

export async function bulkUpdateDetectionSpecies(eventIds: string[], displayName: string): Promise<BulkUpdateDetectionResult> {
    const response = await apiFetch(`${API_BASE}/events/bulk/manual-tag`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ event_ids: eventIds, display_name: displayName }),
    });
    return handleResponse<BulkUpdateDetectionResult>(response);
}

export type ModelMetadata = components['schemas']['ModelMetadata'];


const MODEL_TIER_PRIORITY: Record<string, number> = {
    cpu_only: 0,
    small: 1,
    medium: 2,
    large: 3,
    advanced: 4,
};

function compareTieredModelMetadata(a: ModelMetadata, b: ModelMetadata): number {
    return (
        (MODEL_TIER_PRIORITY[a.tier] ?? 99) - (MODEL_TIER_PRIORITY[b.tier] ?? 99) ||
        (a.sort_order ?? 0) - (b.sort_order ?? 0) ||
        a.name.localeCompare(b.name)
    );
}

export function getVisibleTieredModelLineup(
    models: ModelMetadata[],
    showAdvanced: boolean = false,
    selectedOrActiveModelId?: string | null
): ModelMetadata[] {
    return [...models]
        .sort(compareTieredModelMetadata)
        .filter((model) => (model.artifact_kind || 'classifier') === 'classifier')
        .filter((model) => showAdvanced || !model.advanced_only || model.id === selectedOrActiveModelId);
}

// ---------------------------------------------------------------------------
// Model categorization for the Model Manager UI.
//
// Splits the tiered lineup into groups that match how a user actually picks
// a model: "what is small and quick?" / "what is fastest on my hardware?" /
// "what is most accurate if I don't mind waiting?". Whether a model ships
// with the app is a fact about this install (InstalledModel.bundled), never
// a group name, so no group claims a model is built in.
// ---------------------------------------------------------------------------

export type ModelCategory =
    | 'compact'
    | 'igpu_recommended'
    | 'cpu_high_accuracy'
    | 'cpu_standard'
    | 'cpu_alternative';

/** Each group's heading, as an i18n key with its English text. */
export const MODEL_CATEGORY_LABEL: Record<ModelCategory, { key: string; fallback: string }> = {
    compact: { key: 'settings.models.group.compact', fallback: 'Small and quick' },
    cpu_standard: { key: 'settings.models.group.cpu_standard', fallback: 'Balanced' },
    igpu_recommended: { key: 'settings.models.group.igpu_recommended', fallback: 'Fast on Intel graphics' },
    cpu_high_accuracy: { key: 'settings.models.group.cpu_high_accuracy', fallback: 'Most accurate' },
    cpu_alternative: { key: 'settings.models.group.cpu_alternative', fallback: 'Experimental' },
};

const CATEGORY_DISPLAY_ORDER: ModelCategory[] = [
    'compact',
    'cpu_standard',
    'igpu_recommended',
    'cpu_high_accuracy',
    'cpu_alternative',
];

export function categorizeModel(model: ModelMetadata): ModelCategory {
    const providers = (model.supported_inference_providers || []).map((p) => p.toLowerCase());
    const tier = (model.tier || '').toLowerCase();
    const accuracy = (model.accuracy_tier || '').toLowerCase();
    const runtime = (model.runtime || '').toLowerCase();

    // The small TFLite model that runs on any CPU.
    if (tier === 'cpu_only' || runtime === 'tflite') return 'compact';

    // Registry declares intel_gpu support → harness-validated for iGPU.
    if (providers.includes('intel_gpu')) return 'igpu_recommended';

    // Heavy iNat21-class CPU classifiers (top accuracy, much slower).
    if (accuracy.includes('elite') || accuracy.includes('very high')) {
        return 'cpu_high_accuracy';
    }

    // Experimental / advanced-only options grouped together as
    // architectural alternatives users opt into for comparison.
    if (model.advanced_only) return 'cpu_alternative';

    return 'cpu_standard';
}

export interface ModelCategoryGroup {
    category: ModelCategory;
    models: ModelMetadata[];
}

/**
 * Group classifier models for the Model Manager UI by recommended-use category.
 * Order within each group preserves compareTieredModelMetadata. Empty groups
 * are dropped so the UI doesn't render headers with no entries.
 */
export function groupTieredModelLineup(
    models: ModelMetadata[],
    showAdvanced: boolean = false,
    selectedOrActiveModelId?: string | null,
): ModelCategoryGroup[] {
    const visible = getVisibleTieredModelLineup(models, showAdvanced, selectedOrActiveModelId);
    const buckets = new Map<ModelCategory, ModelMetadata[]>();
    for (const cat of CATEGORY_DISPLAY_ORDER) buckets.set(cat, []);
    for (const m of visible) {
        const cat = categorizeModel(m);
        buckets.get(cat)?.push(m);
    }
    return CATEGORY_DISPLAY_ORDER
        .map((category) => ({
            category,
            models: buckets.get(category) || [],
        }))
        .filter((group) => group.models.length > 0);
}

export type InstalledModel = components['schemas']['InstalledModel'];

export type DownloadProgress = components['schemas']['DownloadProgress'];

export async function fetchAvailableModels(): Promise<ModelMetadata[]> {
    const response = await apiFetch(`${API_BASE}/models/available`);
    return handleResponse<ModelMetadata[]>(response);
}

export type ResolvedModelFamilies = paths['/api/models/families/resolved']['get']['response'];

/** Which region each regional model family runs for, given the saved settings. Owner only. */
export async function fetchResolvedModelFamilies(): Promise<ResolvedModelFamilies> {
    const response = await apiFetch(`${API_BASE}/models/families/resolved`);
    return handleResponse<ResolvedModelFamilies>(response);
}

export async function fetchInstalledModels(): Promise<InstalledModel[]> {
    const response = await apiFetch(`${API_BASE}/models/installed`);
    return handleResponse<InstalledModel[]>(response);
}

export type ModelActionResult = paths['/api/models/{model_id}/download']['post']['response'];

export async function downloadModel(modelId: string): Promise<ModelActionResult> {
    return changingModels(async () => {
        const response = await apiFetch(`${API_BASE}/models/${modelId}/download`, {
            method: 'POST',
        });
        return handleResponse<ModelActionResult>(response);
    });
}

export type ModelActivity = components['schemas']['ModelActivityResponse']['activity'];

/** Downloads and hardware checks the server has in progress, whichever page or tab started them. */
export async function fetchModelActivity(): Promise<ModelActivity> {
    const response = await apiFetch(`${API_BASE}/models/activity`, { timeoutMs: 10_000 });
    // Read as untrusted: an older server, or a proxy's error page, has no `activity` to give.
    const body: unknown = await handleResponse<unknown>(response);
    const activity = body && typeof body === 'object' && 'activity' in body ? body.activity : null;
    return activity && typeof activity === 'object' ? (activity as ModelActivity) : {};
}

export async function fetchDownloadStatus(modelId: string): Promise<DownloadProgress | null> {
    const response = await apiFetch(`${API_BASE}/models/download-status/${encodeURIComponent(modelId)}`, {
        timeoutMs: 10_000
    });
    return handleResponse<DownloadProgress | null>(response);
}

export async function activateModel(modelId: string): Promise<ModelActionResult> {
    return changingModels(async () => {
        const response = await apiFetch(`${API_BASE}/models/${modelId}/activate`, {
            method: 'POST',
        });
        return handleResponse<ModelActionResult>(response);
    });
}

export type ModelDeleteResult = components['schemas']['ModelDeleteResponse'];

export async function deleteModel(modelId: string): Promise<ModelDeleteResult> {
    return changingModels(async () => {
        // Region variants are addressed as `family/region`, so each segment is
        // encoded separately and the separating slash is preserved.
        const path = modelId.split('/').map(encodeURIComponent).join('/');
        const response = await apiFetch(`${API_BASE}/models/${path}`, {
            method: 'DELETE',
        });
        return handleResponse<ModelDeleteResult>(response);
    });
}

export type ModelValidateResult = components['schemas']['ModelValidateResponse'];

/** A proxy in front of the server stopped waiting for its answer; the check itself carries on. */
const PROXY_STOPPED_WAITING: ReadonlySet<number> = new Set([504, 524]);
const CHECK_POLL_MS = 3000;
/** Reads in a row that may fail before the server counts as gone: about a minute. */
const CHECK_POLL_FAILURES = 20;

/**
 * Validate an installed model on this host. The backend trial-activates it and
 * isolates every provider in the running image/host/model intersection, requiring
 * finite CPU-baseline-consistent output before recording eligibility and restoring
 * the previously active model.
 *
 * A large model on a small machine can take longer than a proxy will wait, so a
 * proxy's timeout is not taken for the check's own failure.
 */
export async function validateModel(modelId: string): Promise<ModelValidateResult> {
    return changingModels(async () => {
        const response = await apiFetch(`${API_BASE}/models/${encodeURIComponent(modelId)}/validate`, {
            method: 'POST',
        });
        if (PROXY_STOPPED_WAITING.has(response.status)) return checkResultOnceFinished(modelId);
        return handleResponse<ModelValidateResult>(response);
    });
}

async function checkResultOnceFinished(modelId: string): Promise<ModelValidateResult> {
    let failures = 0;
    for (;;) {
        await new Promise((resolve) => setTimeout(resolve, CHECK_POLL_MS));
        try {
            if ((await fetchModelActivity())[modelId] !== 'validating') break;
            failures = 0;
        } catch (error) {
            failures += 1;
            if (failures >= CHECK_POLL_FAILURES) throw error;
        }
    }
    const model = (await fetchInstalledModels()).find((installed) => installed.id === modelId);
    const provider = model?.preferred_inference_provider ?? null;
    return {
        model_id: modelId,
        ok: model?.validated ?? false,
        provider: provider ?? 'cpu',
        best_provider: provider,
        reason: model?.validation_reason ?? '',
    };
}

/** Several model calls of up to 30 s each on the server, with room to spare. */
const ANALYSIS_TIMEOUT_MS = 180_000;

export async function analyzeDetection(
    eventId: string,
    force: boolean = false,
): Promise<{ analysis: string; analysis_timestamp: string }> {
    const url = force
        ? `${API_BASE}/events/${encodeURIComponent(eventId)}/analyze?force=true`
        : `${API_BASE}/events/${encodeURIComponent(eventId)}/analyze`;
    return fetchWithAbort<{ analysis: string; analysis_timestamp: string }>(
        `analyze-${eventId}`,
        url,
        // The model can take a while, but not for ever: a stalled answer gives way to a retry.
        { method: 'POST', timeoutMs: ANALYSIS_TIMEOUT_MS }
    );
}

export interface ConversationTurn {
    role: 'user' | 'assistant';
    content: string;
    created_at: string;
}

export async function fetchDetectionConversation(eventId: string): Promise<ConversationTurn[]> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(eventId)}/conversation`);
    return handleResponse<ConversationTurn[]>(response);
}

export async function sendDetectionConversationMessage(eventId: string, message: string): Promise<ConversationTurn[]> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(eventId)}/conversation`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message })
    });
    return handleResponse<ConversationTurn[]>(response);
}
