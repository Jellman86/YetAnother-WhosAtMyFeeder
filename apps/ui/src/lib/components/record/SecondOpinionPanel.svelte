<script lang="ts">
    import { _ } from 'svelte-i18n';
    import { untrack } from 'svelte';
    import {
        ApiRequestError,
        requestSecondOpinion,
        type Detection,
        type SecondOpinionCandidate,
        type SecondOpinionResponse,
        type SecondOpinionStage
    } from '../../api';
    import { authStore } from '../../stores/auth.svelte';
    import { settingsStore } from '../../stores/settings.svelte';
    import { birdNames } from '../../naming';
    import { getDetectionClassificationSource } from '../../detection-classification-source';
    import { identificationModelShortName } from '../../settings/identification-models';
    import { deviceName } from '../../utils/instance-facts';
    import {
        candidateCanBeApplied,
        candidateMatchesDetection,
        formatSecondOpinionDuration,
        secondOpinionModelConfigured,
        secondOpinionProgress
    } from '../../utils/second-opinion';
    import Panel from '../ui/Panel.svelte';
    import StatusChip from '../ui/StatusChip.svelte';

    type Props = {
        detection: Detection;
        busy?: boolean;
        compact?: boolean;
        onusecandidate: (
            candidate: SecondOpinionCandidate,
            displayName: string,
            modelId?: string | null
        ) => Promise<void> | void;
    };

    let {
        detection,
        busy = false,
        compact = false,
        onusecandidate
    }: Props = $props();

    const headingId = $props.id();

    const secondaryModelId = $derived(
        secondOpinionModelConfigured(
            settingsStore.settings?.secondary_model_id,
            settingsStore.settings?.active_model_id ?? null
        )
    );
    const configuredModelName = $derived(
        secondaryModelId ? identificationModelShortName({ id: secondaryModelId }) : ''
    );
    const showCommon = $derived(settingsStore.displayCommonNames);
    const preferSci = $derived(settingsStore.scientificNamePrimary);

    let loading = $state(false);
    let stage = $state<SecondOpinionStage>('preparing');
    let result = $state.raw<SecondOpinionResponse | null>(null);
    let errorKind = $state<'unavailable' | 'not_installed' | 'config' | 'failed' | null>(null);
    let applyingLabel = $state<string | null>(null);
    let activeController: AbortController | null = null;
    let requestEpoch = 0;

    // Elapsed time is a clock outside Svelte, so a timer drives it while a check is running.
    let startedAt = $state(0);
    let now = $state(Date.now());
    $effect(() => {
        if (!loading) return;
        const start = Date.now();
        startedAt = start;
        now = start;
        const tick = setInterval(() => {
            now = Date.now();
        }, 1000);
        return () => clearInterval(tick);
    });
    const elapsedSeconds = $derived(loading ? Math.max(0, Math.floor((now - startedAt) / 1000)) : 0);

    $effect(() => {
        // Reset whenever the capture or configured model changes so stale readings never bleed across captures.
        void detection.frigate_event;
        void secondaryModelId;
        untrack(() => {
            requestEpoch += 1;
            activeController?.abort();
            activeController = null;
            loading = false;
            stage = 'preparing';
            result = null;
            errorKind = null;
            applyingLabel = null;
        });
        return () => {
            activeController?.abort();
            activeController = null;
        };
    });

    const resultModelName = $derived(
        result
            ? identificationModelShortName({ id: result.model_id, name: result.model_name })
            : configuredModelName
    );
    const currentSource = $derived(getDetectionClassificationSource(detection));
    const currentModelName = $derived(
        detection.model_id
            ? identificationModelShortName({
                  id: detection.model_id,
                  name: detection.model_name
              })
            : null
    );
    const usedVideoAnalysis = $derived(currentSource === 'video');
    const resultDevice = $derived(deviceName(result?.provider));
    const idleUnloadSeconds = $derived(settingsStore.settings?.secondary_model_idle_unload_seconds ?? 90);
    const coldStartHint = $derived.by(() => {
        if (idleUnloadSeconds === 0) {
            return $_('detection.second_opinion.cold_start_hint_immediate', {
                default: 'Loads on demand and unloads right after this check to free memory.'
            });
        }
        if (idleUnloadSeconds < 0) {
            return $_('detection.second_opinion.cold_start_hint_keep', {
                default: 'Loads on demand and stays loaded for faster follow-up checks.'
            });
        }
        return $_('detection.second_opinion.cold_start_hint', {
            default: 'The first check loads the model on demand. Following checks are faster.'
        });
    });
    const currentNaming = $derived(
        $birdNames(
            {
                display_name: detection.display_name,
                scientific_name: detection.scientific_name ?? null,
                common_name: detection.common_name ?? null
            },
            showCommon,
            preferSci
        )
    );
    const currentScore = $derived(currentSource === 'manual' ? '' : formatScore(detection.score));
    const topCandidates = $derived(result ? result.candidates.slice(0, 3) : []);
    const topAgreesNow = $derived(
        result && result.candidates.length > 0
            ? candidateMatchesDetection(result.candidates[0], detection)
            : Boolean(result?.agrees)
    );
    const progress = $derived(secondOpinionProgress(stage));
    const stepLabels = $derived([
        $_('detection.second_opinion.step_load', { default: 'Load model' }),
        $_('detection.second_opinion.step_check', { default: 'Check photo' }),
        $_('detection.second_opinion.step_compare', { default: 'Compare' })
    ]);
    const stageText = $derived.by(() => {
        if (stage === 'loading_model') {
            return $_('detection.second_opinion.stage_loading_model', {
                values: { model: configuredModelName },
                default: 'Starting {model} in a temporary worker…'
            });
        }
        if (stage === 'classifying') {
            return $_('detection.second_opinion.stage_classifying', {
                values: { model: configuredModelName },
                default: 'Checking this photograph with {model}…'
            });
        }
        if (stage === 'comparing') {
            return $_('detection.second_opinion.stage_comparing', {
                default: 'Comparing species and scores…'
            });
        }
        return $_('detection.second_opinion.stage_preparing', {
            default: "Reading this capture's photograph…"
        });
    });
    const timingText = $derived.by(() => {
        if (!result) return '';
        const duration = formatSecondOpinionDuration(result.latency_ms);
        return result.cold_start
            ? $_('detection.second_opinion.loaded_and_checked_in', {
                  values: { duration },
                  default: 'Loaded and checked in {duration}'
              })
            : $_('detection.second_opinion.checked_in', {
                  values: { duration },
                  default: 'Checked in {duration}'
              });
    });

    function scorePercent(score: number): number {
        if (!Number.isFinite(score)) return 0;
        return Math.round(Math.max(0, Math.min(1, score)) * 100);
    }

    function formatScore(score: number): string {
        if (!Number.isFinite(score)) return '';
        return `${scorePercent(score)}%`;
    }

    function formatElapsedClock(totalSeconds: number): string {
        const minutes = Math.floor(totalSeconds / 60);
        const seconds = totalSeconds % 60;
        return `${minutes}:${String(seconds).padStart(2, '0')}`;
    }

    function candidateNaming(candidate: SecondOpinionCandidate): { primary: string; secondary: string | null } {
        return $birdNames(
            {
                display_name: candidate.display_name,
                scientific_name: candidate.scientific_name ?? null,
                common_name: candidate.common_name ?? null
            },
            showCommon,
            preferSci
        );
    }

    async function runCheck(): Promise<void> {
        if (!secondaryModelId || loading || !authStore.hasOwnerAccess) return;
        const epoch = ++requestEpoch;
        activeController?.abort();
        const controller = new AbortController();
        activeController = controller;
        loading = true;
        stage = 'preparing';
        errorKind = null;

        try {
            const response = await requestSecondOpinion(detection.frigate_event, {
                modelId: secondaryModelId,
                signal: controller.signal,
                onStage: (nextStage) => {
                    if (epoch === requestEpoch && !controller.signal.aborted) {
                        stage = nextStage;
                    }
                }
            });
            if (epoch !== requestEpoch || controller.signal.aborted) return;
            result = response;
        } catch (err) {
            if (epoch !== requestEpoch || controller.signal.aborted) return;
            result = null;
            if (err instanceof ApiRequestError) {
                if (err.status === 409) {
                    errorKind = 'not_installed';
                } else if (err.status === 400) {
                    errorKind = 'config';
                } else if (err.status === 502 || err.status === 503) {
                    errorKind = 'unavailable';
                } else {
                    errorKind = 'failed';
                }
            } else {
                errorKind = 'failed';
            }
        } finally {
            if (epoch === requestEpoch) {
                loading = false;
                activeController = null;
            }
        }
    }

    function cancelCheck(): void {
        if (!loading) return;
        requestEpoch += 1;
        activeController?.abort();
        activeController = null;
        loading = false;
        stage = 'preparing';
    }

    function closeResult(): void {
        result = null;
        errorKind = null;
    }

    function dismissError(): void {
        errorKind = null;
    }

    async function handleUseCandidate(candidate: SecondOpinionCandidate): Promise<void> {
        if (busy || loading || applyingLabel !== null) return;
        const names = candidateNaming(candidate);
        applyingLabel = candidate.label;
        try {
            await onusecandidate(candidate, names.primary, result?.model_id ?? secondaryModelId ?? null);
        } finally {
            applyingLabel = null;
        }
    }

    const errorCopy = $derived.by(() => {
        if (errorKind === 'not_installed') {
            return $_('detection.second_opinion.error_not_installed', {
                values: { model: configuredModelName },
                default: '{model} is not installed on this device. Install it in Settings → Identifying birds, then try again.'
            });
        }
        if (errorKind === 'config') {
            return $_('detection.second_opinion.error_config', {
                default: 'The second-opinion model matches your active model or is turned off. Pick another installed model in Settings → Identifying birds.'
            });
        }
        if (errorKind === 'unavailable') {
            return $_('detection.second_opinion.error_unavailable', {
                values: { model: configuredModelName },
                default: '{model} could not finish checking this photograph. Try again in a moment.'
            });
        }
        return $_('detection.second_opinion.error_failed', {
            values: { model: configuredModelName },
            default: 'Could not run {model} on this photograph. Check that the snapshot is available and try again.'
        });
    });
</script>

{#if authStore.hasOwnerAccess && secondaryModelId}
    <div class={compact ? 'space-y-2' : 'space-y-2.5'} data-second-opinion-section>
        {#if !loading && !result && !errorKind}
            <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 rounded-xl bg-surface-raised px-3 py-2">
                <p class="min-w-0 flex-1 basis-56 text-xs leading-relaxed text-muted">
                    {compact
                        ? $_('detection.second_opinion.idle_hint_compact', {
                              values: { model: configuredModelName },
                              default: 'Compare this photograph with {model}.'
                          })
                        : $_('detection.second_opinion.idle_hint', {
                              values: { model: configuredModelName },
                              default: 'Compare this photograph using {model}. Loads only when you ask.'
                          })}
                </p>
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 max-w-full shrink-0 px-3.5 text-sm"
                    disabled={busy}
                    onclick={runCheck}
                    data-second-opinion-trigger
                >
                    <span class="min-w-0 wrap-anywhere">
                        {$_('detection.second_opinion.check_with', {
                            values: { model: configuredModelName },
                            default: 'Check with {model}'
                        })}
                    </span>
                </button>
            </div>
        {/if}

        {#if loading}
            <Panel as="div" data-second-opinion-loading>
                <section aria-labelledby={headingId} class="space-y-3">
                    <div class="flex flex-wrap items-start justify-between gap-2">
                        <div class="min-w-0">
                            <h4 id={headingId} class="text-xs font-semibold text-muted">
                                {$_('detection.second_opinion.heading', { default: 'Second opinion' })}
                            </h4>
                            <p class="mt-0.5 text-sm font-semibold text-strong wrap-break-word">
                                {configuredModelName}
                            </p>
                        </div>
                        <button
                            type="button"
                            class="btn btn-ghost min-h-11 shrink-0 px-3 text-xs"
                            onclick={cancelCheck}
                            data-second-opinion-cancel
                        >
                            {$_('common.cancel', { default: 'Cancel' })}
                        </button>
                    </div>

                    <div role="status" aria-live="polite" data-second-opinion-stage={stage} class="space-y-1">
                        <p class="text-sm text-ink">{stageText}</p>
                        {#if stage === 'loading_model'}
                            <p class="text-xs leading-relaxed text-muted">
                                {coldStartHint}
                            </p>
                        {/if}
                    </div>

                    <!-- Outside the live region so screen readers announce each stage once rather than every second. -->
                    <div class="flex items-start gap-3">
                        <div
                            class="grid flex-1 grid-cols-3 gap-1.5"
                            role="progressbar"
                            aria-label={$_('detection.second_opinion.progress_label', { default: 'Second opinion progress' })}
                            aria-valuemin={0}
                            aria-valuemax={300}
                            aria-valuenow={progress.segments.reduce((sum, part) => sum + part, 0)}
                            aria-valuetext={stageText}
                        >
                            {#each progress.segments as part, index (index)}
                                {@const current = progress.step === index + 1}
                                <span class="min-w-0">
                                    <span class="relative block h-1.5 overflow-hidden rounded-full bg-track">
                                        {#if part > 0}
                                            <span
                                                class="absolute inset-y-0 left-0 rounded-full bg-status-info-line transition-all duration-500 motion-reduce:transition-none"
                                                style="width: {part}%"
                                            ></span>
                                        {/if}
                                    </span>
                                    <span
                                        class="mt-1 block truncate text-2xs {current ? 'font-medium text-ink' : 'text-muted'}"
                                        aria-hidden="true"
                                    >
                                        {stepLabels[index]}
                                    </span>
                                </span>
                            {/each}
                        </div>
                        <span class="shrink-0 pt-px text-2xs font-medium tabular-nums text-muted" aria-hidden="true">
                            {formatElapsedClock(elapsedSeconds)}
                        </span>
                    </div>
                </section>
            </Panel>
        {/if}

        {#if errorKind && !loading}
            <div
                class="space-y-2 rounded-xl border border-status-fail-line bg-status-fail-soft p-3 text-xs text-status-fail"
                role="alert"
                data-second-opinion-error
            >
                <p class="leading-relaxed">{errorCopy}</p>
                <div class="flex flex-wrap items-center gap-2">
                    <button
                        type="button"
                        class="btn btn-secondary min-h-11 px-3 text-xs"
                        disabled={busy}
                        onclick={runCheck}
                        data-second-opinion-retry
                    >
                        {$_('detection.second_opinion.try_again', { default: 'Try again' })}
                    </button>
                    <button
                        type="button"
                        class="btn btn-ghost min-h-11 px-3 text-xs"
                        onclick={dismissError}
                    >
                        {$_('detection.second_opinion.dismiss', { default: 'Dismiss' })}
                    </button>
                </div>
            </div>
        {/if}

        {#if result && !loading}
            <Panel as="div" data-second-opinion-result={topAgreesNow ? 'agrees' : 'differs'}>
                <section aria-labelledby={headingId} class="space-y-3">
                    <div class="flex flex-wrap items-start justify-between gap-2">
                        <div class="min-w-0">
                            <h4 id={headingId} class="text-xs font-semibold text-muted">
                                {$_('detection.second_opinion.heading', { default: 'Second opinion' })}
                            </h4>
                            <p class="mt-0.5 text-sm font-semibold text-strong wrap-break-word" data-second-opinion-model>
                                {resultModelName}
                            </p>
                        </div>
                        <StatusChip
                            tone={topAgreesNow ? 'ok' : 'info'}
                            label={topAgreesNow
                                ? $_('detection.second_opinion.agrees', {
                                      values: { model: resultModelName },
                                      default: '{model} agrees'
                                  })
                                : $_('detection.second_opinion.suggests_different', {
                                      values: { model: resultModelName },
                                      default: '{model} suggests a different species'
                                  })}
                        />
                    </div>

                    {#if topCandidates.length === 0}
                        <p class="text-sm text-muted" data-second-opinion-empty>
                            {$_('detection.second_opinion.no_candidates', {
                                default: 'This model did not return a species match for this photograph.'
                            })}
                        </p>
                    {:else}
                        {@const topCandidate = topCandidates[0]}
                        {@const topNaming = candidateNaming(topCandidate)}
                        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2" data-second-opinion-comparison>
                            <div class="flex flex-col justify-between gap-2 rounded-lg border border-line-soft bg-surface-raised p-2.5">
                                <div class="min-w-0">
                                    <div class="flex flex-wrap items-center justify-between gap-1 text-2xs text-muted">
                                        <span class="font-semibold">
                                            {$_('detection.second_opinion.current_record', { default: 'Current record' })}
                                        </span>
                                        <span>
                                            {currentSource === 'manual'
                                                ? $_('detection.identified_by_you', { default: 'Identified by you' })
                                                : usedVideoAnalysis
                                                    ? $_('detection.second_opinion.source_video', { default: 'Video analysis' })
                                                    : $_('detection.second_opinion.source_snapshot', { default: 'Snapshot' })}
                                        </span>
                                    </div>
                                    <p class="mt-1 text-sm font-semibold text-strong wrap-break-word">
                                        {currentNaming.primary}
                                    </p>
                                    {#if currentNaming.secondary}
                                        <p class="text-xs italic text-muted wrap-break-word">
                                            {currentNaming.secondary}
                                        </p>
                                    {/if}
                                </div>
                                {#if currentModelName || currentScore}
                                    <div class="flex items-center justify-between gap-2 text-xs text-muted">
                                        <span class="min-w-0 truncate">{currentModelName ?? ''}</span>
                                        {#if currentScore}
                                            <span class="shrink-0 font-semibold tabular-nums text-ink">{currentScore}</span>
                                        {/if}
                                    </div>
                                {/if}
                            </div>

                            <div class="flex flex-col justify-between gap-2 rounded-lg border border-line-soft bg-surface-raised p-2.5">
                                <div class="min-w-0">
                                    <div class="flex flex-wrap items-center justify-between gap-1 text-2xs text-muted">
                                        <span class="font-semibold">{resultModelName}</span>
                                        <span>
                                            {$_('detection.second_opinion.source_snapshot', { default: 'Snapshot' })}{resultDevice ? ` · ${resultDevice}` : ''}
                                        </span>
                                    </div>
                                    <p class="mt-1 text-sm font-semibold text-strong wrap-break-word">
                                        {topNaming.primary}
                                    </p>
                                    {#if topNaming.secondary}
                                        <p class="text-xs italic text-muted wrap-break-word">
                                            {topNaming.secondary}
                                        </p>
                                    {/if}
                                </div>
                                <div class="flex items-center justify-end gap-2 text-xs text-muted">
                                    <span class="shrink-0 font-semibold tabular-nums text-ink">
                                        {formatScore(topCandidate.score)}
                                    </span>
                                </div>
                            </div>
                        </div>

                        {#if usedVideoAnalysis}
                            <p class="text-xs leading-relaxed text-muted">
                                {$_('detection.second_opinion.scope_note_video', {
                                    default: 'Second opinion checked this photograph. The current record used video analysis.'
                                })}
                            </p>
                        {/if}

                        <ul class="divide-y divide-line-soft border-y border-line-soft" data-second-opinion-candidates>
                            {#each topCandidates as candidate (candidate.label)}
                                {@const names = candidateNaming(candidate)}
                                {@const matchesCurrent = candidateMatchesDetection(candidate, detection)}
                                {@const pct = scorePercent(candidate.score)}
                                <li
                                    class="space-y-1.5 py-2.5"
                                    data-second-opinion-candidate={candidate.label}
                                >
                                    <div class="flex flex-wrap items-center justify-between gap-2">
                                        <div class="min-w-0 flex-1">
                                            <p class="text-sm font-semibold text-strong wrap-break-word">
                                                {names.primary}
                                            </p>
                                            {#if names.secondary}
                                                <p class="text-xs italic text-muted wrap-break-word">
                                                    {names.secondary}
                                                </p>
                                            {/if}
                                        </div>
                                        <div class="flex max-w-full shrink-0 flex-wrap items-center gap-2">
                                            <span class="text-xs font-semibold tabular-nums text-ink">
                                                {formatScore(candidate.score)}
                                            </span>
                                            {#if !matchesCurrent && candidateCanBeApplied(candidate)}
                                                <button
                                                    type="button"
                                                    class="btn btn-secondary min-h-11 max-w-full px-3 text-xs"
                                                    disabled={busy || applyingLabel !== null}
                                                    onclick={() => void handleUseCandidate(candidate)}
                                                    data-second-opinion-use={candidate.label}
                                                >
                                                    <span class="min-w-0 wrap-anywhere">
                                                        {applyingLabel === candidate.label
                                                            ? $_('common.saving')
                                                            : $_('detection.second_opinion.use_species', {
                                                                  values: { species: names.primary },
                                                                  default: 'Use {species}'
                                                              })}
                                                    </span>
                                                </button>
                                            {/if}
                                        </div>
                                    </div>
                                    <div class="h-1.5 overflow-hidden rounded-full bg-track" aria-hidden="true">
                                        <div
                                            class="h-full rounded-full transition-all duration-300 motion-reduce:transition-none {matchesCurrent ? 'bg-status-ok-line' : 'bg-status-info-line'}"
                                            style="width: {pct}%"
                                        ></div>
                                    </div>
                                </li>
                            {/each}
                        </ul>
                    {/if}

                    <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                        <span class="min-w-0 tabular-nums">
                            {timingText}{resultDevice ? ` · ${resultDevice}` : ''}
                        </span>
                        <div class="flex shrink-0 items-center gap-1">
                            <button
                                type="button"
                                class="btn btn-ghost min-h-11 px-2.5 text-xs"
                                disabled={loading || busy}
                                onclick={runCheck}
                                data-second-opinion-recheck
                            >
                                {$_('detection.second_opinion.check_again', { default: 'Check again' })}
                            </button>
                            <button
                                type="button"
                                class="btn btn-ghost min-h-11 px-2.5 text-xs"
                                disabled={busy}
                                onclick={closeResult}
                                data-second-opinion-close
                            >
                                {$_('common.close', { default: 'Close' })}
                            </button>
                        </div>
                    </div>
                </section>
            </Panel>
        {/if}
    </div>
{/if}
