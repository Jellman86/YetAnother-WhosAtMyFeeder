<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { DownloadProgress, InstalledModel, ModelMetadata } from '../../api';
    import {
        identificationModelLabel,
        identificationModelName,
        identificationModelShortName,
        modelFactsLine
    } from '../../settings/identification-models';
    import { modelActivityStore } from '../../stores/model_activity.svelte';
    import { settingsStore } from '../../stores/settings.svelte';
    import {
        canonicalModelId,
        downloadableSecondOpinionModels,
        eligibleSecondOpinionModels
    } from '../../utils/second-opinion';

    let {
        secondaryModelId = $bindable<string | null>(null),
        idleUnloadSeconds = $bindable<number>(90),
        activeModelId,
        availableModels,
        installedModels,
        downloadStatuses,
        onDownloadModel,
        onDeleteModel
    }: {
        secondaryModelId?: string | null;
        idleUnloadSeconds?: number;
        activeModelId: string | null;
        availableModels: ModelMetadata[];
        installedModels: InstalledModel[];
        downloadStatuses: Record<string, DownloadProgress>;
        onDownloadModel: (model: ModelMetadata) => Promise<void>;
        onDeleteModel: (model: InstalledModel | ModelMetadata) => Promise<boolean>;
    } = $props();

    const IDLE_UNLOAD_PRESETS = [0, 90, 600, 3600, -1] as const;
    const isCustomIdleUnload = $derived(
        !(IDLE_UNLOAD_PRESETS as readonly number[]).includes(idleUnloadSeconds)
    );
    const idleUnloadSummary = $derived.by(() => {
        if (idleUnloadSeconds < 0) {
            return $_('settings.models.second_opinion_unload_summary_never', {
                default: 'stays loaded after first check until changed or restarted'
            });
        }
        if (idleUnloadSeconds === 0) {
            return $_('settings.models.second_opinion_unload_summary_immediate', {
                default: 'unloads right after each check'
            });
        }
        if (idleUnloadSeconds === 90) {
            return $_('settings.models.second_opinion_unload_summary_90s', {
                default: 'unloads after 90 seconds idle'
            });
        }
        if (idleUnloadSeconds === 600) {
            return $_('settings.models.second_opinion_unload_summary_10m', {
                default: 'unloads after 10 minutes idle'
            });
        }
        if (idleUnloadSeconds === 3600) {
            return $_('settings.models.second_opinion_unload_summary_1h', {
                default: 'unloads after 1 hour idle'
            });
        }
        return $_('settings.models.second_opinion_unload_summary_custom', {
            values: { seconds: idleUnloadSeconds },
            default: 'unloads after {seconds} seconds idle'
        });
    });

    let downloadDisclosureOpen = $state(false);
    let pickedDownloadId = $state('');
    let pendingAutoSelectId = $state<string | null>(null);
    let autoSelectedModelId = $state<string | null>(null);
    let deletingSelected = $state(false);

    const installedOptions = $derived(eligibleSecondOpinionModels(installedModels, activeModelId));
    const downloadableOptions = $derived(
        downloadableSecondOpinionModels(availableModels, installedModels, activeModelId)
    );

    const secondaryCanonical = $derived(canonicalModelId(secondaryModelId));
    const activeCanonical = $derived(canonicalModelId(activeModelId));
    const secondaryMatchesActive = $derived(
        Boolean(secondaryCanonical) && Boolean(activeCanonical) && secondaryCanonical === activeCanonical
    );
    const selectedInstalled = $derived(
        secondaryCanonical && !secondaryMatchesActive
            ? installedOptions.find((model) => canonicalModelId(model.id) === secondaryCanonical) ?? null
            : null
    );
    const secondaryMissingFromInstalled = $derived(
        Boolean(secondaryCanonical) && !secondaryMatchesActive && !selectedInstalled
    );
    const missingCatalogueModel = $derived(
        secondaryMissingFromInstalled
            ? availableModels.find((model) => canonicalModelId(model.id) === secondaryCanonical) ?? null
            : null
    );
    const selectDisabled = $derived(
        installedOptions.length === 0 && !secondaryMatchesActive && !secondaryMissingFromInstalled
    );
    const selectedCatalogueModel = $derived(
        selectedInstalled
            ? availableModels.find((model) => canonicalModelId(model.id) === canonicalModelId(selectedInstalled.id))
                ?? selectedInstalled.metadata
                ?? null
            : null
    );
    const savedSecondaryCanonical = $derived(
        canonicalModelId(settingsStore.settings?.secondary_model_id)
    );
    const autoSelectedModelName = $derived.by(() => {
        if (!autoSelectedModelId || !selectedInstalled) return null;
        const autoCanonical = canonicalModelId(autoSelectedModelId);
        if (canonicalModelId(selectedInstalled.id) !== autoCanonical) return null;
        if (savedSecondaryCanonical === autoCanonical) return null;
        return identificationModelShortName({
            id: selectedInstalled.id,
            name: selectedCatalogueModel?.name ?? selectedInstalled.metadata?.name
        });
    });

    function downloadFor(modelId: string): DownloadProgress | undefined {
        return downloadStatuses[modelId];
    }

    function isDownloading(modelId: string): boolean {
        const status = downloadFor(modelId);
        return (
            status?.status === 'downloading'
            || status?.status === 'pending'
            || modelActivityStore.phase(modelId) === 'downloading'
        );
    }

    function downloadPercent(modelId: string): number {
        const raw = downloadFor(modelId)?.progress ?? 0;
        if (!Number.isFinite(raw)) return 0;
        return Math.max(0, Math.min(100, Math.round(raw)));
    }

    function formatModelSize(megabytes: number): string {
        if (megabytes >= 1000) {
            return $_('settings.models.size_gb', {
                default: '{size}\u00a0GB',
                values: { size: (megabytes / 1000).toFixed(1) }
            });
        }
        return $_('settings.models.size_mb', {
            default: '{size}\u00a0MB',
            values: { size: Math.max(1, Math.round(megabytes)) }
        });
    }

    function downloadOptionLabel(model: ModelMetadata): string {
        const shortName = identificationModelShortName(model);
        const purpose = identificationModelName(model, $_).name;
        const size = formatModelSize(model.file_size_mb ?? 0);
        if (purpose.toLowerCase() === shortName.toLowerCase()) {
            return `${shortName} (${size})`;
        }
        return `${shortName} (${purpose}, ${size})`;
    }

    const effectivePickedDownloadId = $derived.by(() => {
        if (pickedDownloadId && downloadableOptions.some((model) => model.id === pickedDownloadId)) {
            return pickedDownloadId;
        }
        return downloadableOptions[0]?.id ?? '';
    });

    const pickedModel = $derived(
        downloadableOptions.find((model) => model.id === effectivePickedDownloadId) ?? null
    );

    const missingModelDownloading = $derived(
        missingCatalogueModel !== null
            && isDownloading(missingCatalogueModel.id)
            && canonicalModelId(pendingAutoSelectId) !== canonicalModelId(missingCatalogueModel.id)
    );

    const activePanelDownloadModel = $derived.by(() => {
        if (pendingAutoSelectId && isDownloading(pendingAutoSelectId)) {
            return availableModels.find((model) => model.id === pendingAutoSelectId) ?? null;
        }
        if (pickedModel && isDownloading(pickedModel.id)) {
            if (missingModelDownloading && canonicalModelId(pickedModel.id) === canonicalModelId(missingCatalogueModel?.id)) {
                return null;
            }
            return pickedModel;
        }
        return downloadableOptions.find((model) => {
            if (!isDownloading(model.id)) return false;
            if (missingModelDownloading && canonicalModelId(model.id) === canonicalModelId(missingCatalogueModel?.id)) {
                return false;
            }
            return true;
        }) ?? null;
    });

    const downloadPanelForcedOpen = $derived(
        installedOptions.length === 0
            || (pendingAutoSelectId !== null && isDownloading(pendingAutoSelectId))
    );
    const showDownloadPanel = $derived(
        downloadableOptions.length > 0 && (downloadPanelForcedOpen || downloadDisclosureOpen)
    );

    export function notifyDownloadCompleted(modelId: string): void {
        if (!pendingAutoSelectId) return;
        if (canonicalModelId(modelId) !== canonicalModelId(pendingAutoSelectId)) return;
        const readyMatch = installedOptions.find(
            (model) => canonicalModelId(model.id) === canonicalModelId(modelId)
        );
        if (!readyMatch) {
            pendingAutoSelectId = null;
            return;
        }
        secondaryModelId = readyMatch.id;
        autoSelectedModelId = readyMatch.id;
        pendingAutoSelectId = null;
        downloadDisclosureOpen = false;
    }

    export function clearAutoSelectedNotice(deletedModelId?: string): void {
        if (!autoSelectedModelId) return;
        if (!deletedModelId) {
            autoSelectedModelId = null;
            return;
        }
        const autoCanonical = canonicalModelId(autoSelectedModelId);
        const deletedCanonical = canonicalModelId(deletedModelId);
        const deletedBase = canonicalModelId(deletedModelId.split('/')[0]);
        if (autoCanonical === deletedCanonical || autoCanonical === deletedBase) {
            autoSelectedModelId = null;
        }
    }

    async function handleDownloadForSecondOpinion(model: ModelMetadata): Promise<void> {
        autoSelectedModelId = null;
        pendingAutoSelectId = model.id;
        await onDownloadModel(model);
        if (downloadStatuses[model.id]?.status === 'error') {
            pendingAutoSelectId = null;
        }
    }

    async function handleDeleteSelected(): Promise<void> {
        if (!selectedInstalled || deletingSelected) return;
        deletingSelected = true;
        try {
            const deleted = await onDeleteModel(selectedInstalled);
            if (deleted) {
                secondaryModelId = null;
                autoSelectedModelId = null;
            }
        } finally {
            deletingSelected = false;
        }
    }
</script>

<div class="space-y-3" data-second-opinion-setting>
    <div class="space-y-2">
        {#if selectDisabled}
            <select
                id="secondary-model-id"
                class="select-base w-full"
                aria-labelledby="setting-secondary-model"
                aria-describedby="secondary-model-id-note"
                disabled
                value=""
            >
                <option value="">
                    {$_('settings.models.second_opinion_off_need_install', {
                        default: 'Off (install a second model below)'
                    })}
                </option>
            </select>
            <p id="secondary-model-id-note" class="text-xs text-muted">
                {$_('settings.models.second_opinion_install_second', {
                    default: 'Install a second bird model below to enable second opinions.'
                })}
            </p>
        {:else}
            <select
                id="secondary-model-id"
                class="select-base w-full"
                aria-labelledby="setting-secondary-model"
                aria-describedby={secondaryMatchesActive || secondaryMissingFromInstalled ? 'secondary-model-id-note' : undefined}
                value={secondaryModelId ?? ''}
                onchange={(event) => {
                    const next = event.currentTarget.value.trim();
                    secondaryModelId = next || null;
                    autoSelectedModelId = null;
                }}
            >
                <option value="">{$_('settings.models.second_opinion_off', { default: 'Off' })}</option>
                {#if secondaryMatchesActive && secondaryModelId}
                    <option value={secondaryModelId} disabled>
                        {identificationModelLabel({ id: secondaryModelId }, $_)}
                    </option>
                {:else if secondaryMissingFromInstalled && secondaryModelId}
                    <option value={secondaryModelId} disabled>
                        {identificationModelLabel({ id: secondaryModelId, name: missingCatalogueModel?.name }, $_)}
                    </option>
                {/if}
                {#each installedOptions as model (model.id)}
                    <option value={model.id}>
                        {identificationModelLabel({ id: model.id, name: model.metadata?.name }, $_)}
                    </option>
                {/each}
            </select>

            {#if secondaryMatchesActive}
                <p id="secondary-model-id-note" class="text-xs text-muted" role="status">
                    {$_('settings.models.second_opinion_same_as_active', {
                        default: 'This matches your active model. Choose a different installed model or turn second opinions off.'
                    })}
                </p>
            {:else if secondaryMissingFromInstalled}
                <div class="space-y-2">
                    <p id="secondary-model-id-note" class="text-xs text-muted" role="status">
                        {$_('settings.models.second_opinion_not_installed', {
                            default: 'This saved model is not installed. Download it below or pick another model.'
                        })}
                    </p>
                    {#if missingCatalogueModel}
                        {@const missingShortName = identificationModelShortName(missingCatalogueModel)}
                        {@const missingDownload = downloadFor(missingCatalogueModel.id)}
                        {#if missingModelDownloading}
                            {@const pct = downloadPercent(missingCatalogueModel.id)}
                            <div class="space-y-1.5" role="status" data-second-opinion-restore-progress>
                                <div class="flex items-center justify-between gap-2 text-xs">
                                    <span class="font-medium text-status-info">
                                        {$_('settings.models.second_opinion_downloading', {
                                            values: { model: missingShortName },
                                            default: 'Downloading {model}…'
                                        })}
                                    </span>
                                    <span class="font-medium tabular-nums text-muted">{pct}%</span>
                                </div>
                                <div
                                    class="h-2 overflow-hidden rounded-full bg-track"
                                    role="progressbar"
                                    aria-valuemin={0}
                                    aria-valuemax={100}
                                    aria-valuenow={pct}
                                    aria-label={$_('settings.models.second_opinion_downloading', {
                                        values: { model: missingShortName },
                                        default: 'Downloading {model}…'
                                    })}
                                >
                                    <div
                                        class="h-full bg-status-info-line transition-all duration-300 motion-reduce:transition-none"
                                        style="width: {pct}%"
                                    ></div>
                                </div>
                            </div>
                        {:else if !isDownloading(missingCatalogueModel.id)}
                            {#if missingDownload?.status === 'error' && missingDownload.error}
                                <p class="text-xs font-medium text-status-fail" role="alert">
                                    {missingDownload.error}
                                </p>
                            {/if}
                            <button
                                type="button"
                                class="btn btn-secondary min-h-11 px-3.5 text-sm"
                                data-second-opinion-restore-download
                                onclick={() => void onDownloadModel(missingCatalogueModel)}
                            >
                                {$_('settings.models.second_opinion_download_named', {
                                    values: { model: missingShortName },
                                    default: 'Download {model}'
                                })}
                            </button>
                        {/if}
                    {/if}
                </div>
            {/if}
        {/if}
    </div>

    {#if autoSelectedModelName}
        <p class="text-xs font-medium text-status-ok" role="status" data-second-opinion-download-ready>
            {$_('settings.models.second_opinion_download_ready', {
                values: { model: autoSelectedModelName },
                default: '{model} is downloaded and selected above. Save changes to enable second opinions.'
            })}
        </p>
    {/if}

    {#if selectedInstalled}
        {@const selectedModelInfo = {
            id: selectedInstalled.id,
            name: selectedCatalogueModel?.name ?? selectedInstalled.metadata?.name
        }}
        {@const selectedShortName = identificationModelShortName(selectedModelInfo)}
        {@const selectedPurposeName = identificationModelName(selectedModelInfo, $_).name}
        {@const selectedDownload = downloadFor(selectedInstalled.id)}
        {@const selectedDownloading = isDownloading(selectedInstalled.id)}
        <div
            class="rounded-xl border border-line-soft bg-surface-raised p-3 space-y-2.5"
            data-second-opinion-selected-card
        >
            <div class="space-y-0.5">
                <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span class="text-sm font-semibold text-strong">{selectedShortName}</span>
                    {#if selectedPurposeName.toLowerCase() !== selectedShortName.toLowerCase()}
                        <span class="text-xs text-muted">{selectedPurposeName}</span>
                    {/if}
                </div>
                <p class="text-xs text-muted" data-second-opinion-selected-summary>
                    {#if selectedCatalogueModel}
                        {modelFactsLine(
                            selectedCatalogueModel,
                            { installed: true, bundled: selectedInstalled.bundled === true },
                            $_
                        )}{' · '}{idleUnloadSummary}
                    {:else}
                        {idleUnloadSummary}
                    {/if}
                </p>
            </div>

            <div class="space-y-1.5 border-t border-line-soft pt-2.5">
                <label
                    for="secondary-model-idle-unload"
                    class="block text-xs font-medium text-strong"
                >
                    {$_('settings.models.second_opinion_unload_title', {
                        default: 'Unload from memory'
                    })}
                </label>
                <select
                    id="secondary-model-idle-unload"
                    class="select-base w-full"
                    data-second-opinion-unload-select
                    value={String(idleUnloadSeconds)}
                    onchange={(event) => {
                        const parsed = Number.parseInt(event.currentTarget.value, 10);
                        if (Number.isFinite(parsed)) {
                            idleUnloadSeconds = parsed;
                        }
                    }}
                >
                    <option value="0">
                        {$_('settings.models.second_opinion_unload_immediate', {
                            default: 'Right after each check (lowest memory)'
                        })}
                    </option>
                    <option value="90">
                        {$_('settings.models.second_opinion_unload_90s', {
                            default: 'After 90 seconds idle (default)'
                        })}
                    </option>
                    <option value="600">
                        {$_('settings.models.second_opinion_unload_10m', {
                            default: 'After 10 minutes idle'
                        })}
                    </option>
                    <option value="3600">
                        {$_('settings.models.second_opinion_unload_1h', {
                            default: 'After 1 hour idle'
                        })}
                    </option>
                    <option value="-1">
                        {$_('settings.models.second_opinion_unload_never', {
                            default: 'Keep loaded (do not unload)'
                        })}
                    </option>
                    {#if isCustomIdleUnload}
                        <option value={String(idleUnloadSeconds)}>
                            {$_('settings.models.second_opinion_unload_custom', {
                                values: { seconds: idleUnloadSeconds },
                                default: 'After {seconds} seconds idle'
                            })}
                        </option>
                    {/if}
                </select>
                {#if idleUnloadSeconds < 0}
                    <p class="text-xs text-muted" data-second-opinion-unload-note>
                        {$_('settings.models.second_opinion_unload_never_note', {
                            default: 'Keeps the second-opinion worker in memory after the first check so repeat checks stay fast.'
                        })}
                    </p>
                {/if}
            </div>

            {#if selectedDownloading}
                {@const pct = downloadPercent(selectedInstalled.id)}
                <div class="space-y-1.5" role="status" data-second-opinion-selected-progress>
                    <div class="flex items-center justify-between gap-2 text-xs">
                        <span class="font-medium text-status-info">
                            {$_('settings.models.second_opinion_redownloading', {
                                values: { model: selectedShortName },
                                default: 'Re-downloading {model}…'
                            })}
                        </span>
                        <span class="font-medium tabular-nums text-muted">{pct}%</span>
                    </div>
                    <div
                        class="h-2 overflow-hidden rounded-full bg-track"
                        role="progressbar"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={pct}
                        aria-label={$_('settings.models.second_opinion_redownloading', {
                            values: { model: selectedShortName },
                            default: 'Re-downloading {model}…'
                        })}
                    >
                        <div
                            class="h-full bg-status-info-line transition-all duration-300 motion-reduce:transition-none"
                            style="width: {pct}%"
                        ></div>
                    </div>
                </div>
            {:else}
                {#if selectedDownload?.status === 'error' && selectedDownload.error}
                    <p class="text-xs font-medium text-status-fail" role="alert">
                        {selectedDownload.error}
                    </p>
                {/if}
                {#if !selectedInstalled.bundled}
                    <div class="flex flex-wrap items-center gap-2">
                        {#if selectedCatalogueModel}
                            <button
                                type="button"
                                class="btn btn-secondary min-h-11 px-3 text-xs"
                                data-second-opinion-redownload
                                disabled={deletingSelected}
                                onclick={() => void onDownloadModel(selectedCatalogueModel)}
                            >
                                {$_('settings.detection.model_manager_redownload', { default: 'Re-download' })}
                            </button>
                        {/if}
                        <button
                            type="button"
                            class="btn btn-ghost min-h-11 px-3 text-xs text-status-fail"
                            data-second-opinion-delete
                            disabled={deletingSelected}
                            onclick={() => void handleDeleteSelected()}
                        >
                            {deletingSelected
                                ? $_('settings.detection.model_manager_deleting', { default: 'Deleting…' })
                                : $_('settings.detection.model_manager_delete', { default: 'Delete files' })}
                        </button>
                    </div>
                {/if}
            {/if}
        </div>
    {/if}

    <div class="space-y-2.5" data-second-opinion-download-section>
        {#if downloadableOptions.length === 0}
            {#if installedOptions.length > 0}
                <p class="text-xs text-muted">
                    {$_('settings.models.second_opinion_all_installed', {
                        default: 'All other bird models in the catalogue are already installed.'
                    })}
                </p>
            {/if}
        {:else}
            {#if installedOptions.length > 0}
                <button
                    type="button"
                    class="focus-ring inline-flex min-h-11 max-w-full items-center gap-1.5 rounded-md text-left text-sm font-medium text-accent-ink hover:underline"
                    aria-expanded={showDownloadPanel}
                    aria-controls="second-opinion-download-panel"
                    data-second-opinion-download-toggle
                    onclick={() => (downloadDisclosureOpen = !downloadDisclosureOpen)}
                >
                    <span class="min-w-0 wrap-break-word">
                        {$_('settings.models.second_opinion_download_another', {
                            default: 'Download another model for second opinions'
                        })}
                    </span>
                    <svg
                        class="h-4 w-4 shrink-0 transition-transform duration-200 motion-reduce:transition-none {showDownloadPanel ? 'rotate-180' : ''}"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="2"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                        aria-hidden="true"
                    >
                        <polyline points="6 9 12 15 18 9" />
                    </svg>
                </button>
            {/if}

            {#if showDownloadPanel}
                <div
                    id="second-opinion-download-panel"
                    class="rounded-xl border border-line-soft bg-surface-raised p-3 space-y-3"
                >
                    <div class="space-y-1.5">
                        <label
                            for="second-opinion-download-select"
                            class="block text-xs font-medium text-strong"
                        >
                            {$_('settings.models.second_opinion_download_label', {
                                default: 'Download a model for second opinions'
                            })}
                        </label>
                        <select
                            id="second-opinion-download-select"
                            class="select-base w-full"
                            data-second-opinion-download-select
                            disabled={Boolean(activePanelDownloadModel)}
                            value={effectivePickedDownloadId}
                            onchange={(event) => {
                                pickedDownloadId = event.currentTarget.value;
                            }}
                        >
                            {#each downloadableOptions as model (model.id)}
                                <option value={model.id}>{downloadOptionLabel(model)}</option>
                            {/each}
                        </select>
                    </div>

                    {#if pickedModel}
                        <div class="space-y-1 text-xs text-muted">
                            <p>{modelFactsLine(pickedModel, { installed: false }, $_)}</p>
                            <p>
                                {$_('settings.models.second_opinion_keeps_active', {
                                    default: 'Downloading keeps your current identification model active.'
                                })}
                            </p>
                        </div>
                    {/if}

                    {#if activePanelDownloadModel}
                        {@const pct = downloadPercent(activePanelDownloadModel.id)}
                        <div class="space-y-1.5" role="status" data-second-opinion-download-progress>
                            <div class="flex items-center justify-between gap-2 text-xs">
                                <span class="font-medium text-status-info">
                                    {$_('settings.models.second_opinion_downloading', {
                                        values: { model: identificationModelShortName(activePanelDownloadModel) },
                                        default: 'Downloading {model}…'
                                    })}
                                </span>
                                <span class="font-medium tabular-nums text-muted">{pct}%</span>
                            </div>
                            <div
                                class="h-2 overflow-hidden rounded-full bg-track"
                                role="progressbar"
                                aria-valuemin={0}
                                aria-valuemax={100}
                                aria-valuenow={pct}
                                aria-label={$_('settings.models.second_opinion_downloading', {
                                    values: { model: identificationModelShortName(activePanelDownloadModel) },
                                    default: 'Downloading {model}…'
                                })}
                            >
                                <div
                                    class="h-full bg-status-info-line transition-all duration-300 motion-reduce:transition-none"
                                    style="width: {pct}%"
                                ></div>
                            </div>
                        </div>
                    {:else if pickedModel}
                        {@const pickedDownload = downloadFor(pickedModel.id)}
                        {#if pickedDownload?.status === 'error' && pickedDownload.error}
                            <p class="text-xs font-medium text-status-fail" role="alert">
                                {pickedDownload.error}
                            </p>
                        {/if}
                        <div>
                            <button
                                type="button"
                                class="btn btn-secondary min-h-11 px-3.5 text-sm"
                                data-second-opinion-download-button
                                disabled={missingModelDownloading && canonicalModelId(pickedModel.id) === canonicalModelId(missingCatalogueModel?.id)}
                                onclick={() => void handleDownloadForSecondOpinion(pickedModel)}
                            >
                                {pickedDownload?.status === 'error'
                                    ? $_('settings.models.second_opinion_retry_download', {
                                        default: 'Retry download'
                                    })
                                    : $_('settings.models.second_opinion_download_button', {
                                        default: 'Download for second opinion'
                                    })}
                            </button>
                        </div>
                    {/if}
                </div>
            {/if}
        {/if}
    </div>
</div>
