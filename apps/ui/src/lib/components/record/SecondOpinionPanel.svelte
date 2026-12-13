<script lang="ts">
    import { _ } from 'svelte-i18n';
    import { untrack } from 'svelte';
    import {
        ApiRequestError,
        requestSecondOpinion,
        type Detection,
        type SecondOpinionCandidate,
        type SecondOpinionResponse
    } from '../../api';
    import { authStore } from '../../stores/auth.svelte';
    import { settingsStore } from '../../stores/settings.svelte';
    import { birdNames } from '../../naming';
    import { identificationModelName } from '../../settings/identification-models';
    import {
        candidateCanBeApplied,
        candidateMatchesDetection,
        secondOpinionModelConfigured
    } from '../../utils/second-opinion';
    import Panel from '../ui/Panel.svelte';
    import StatusChip from '../ui/StatusChip.svelte';

    type Props = {
        detection: Detection;
        busy?: boolean;
        compact?: boolean;
        onusecandidate: (candidate: SecondOpinionCandidate, displayName: string) => Promise<void> | void;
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
            settingsStore.settings?.active_model_id ?? detection.model_id ?? null
        )
    );
    const configuredModelName = $derived(
        secondaryModelId ? identificationModelName({ id: secondaryModelId }, $_).name : ''
    );
    const showCommon = $derived(settingsStore.displayCommonNames);
    const preferSci = $derived(settingsStore.scientificNamePrimary);

    let loading = $state(false);
    let result = $state.raw<SecondOpinionResponse | null>(null);
    let errorKind = $state<'unavailable' | 'not_installed' | 'config' | 'failed' | null>(null);
    let applyingLabel = $state<string | null>(null);
    let activeController: AbortController | null = null;
    let requestEpoch = 0;

    $effect(() => {
        // Reset whenever the capture or configured model changes so stale readings never bleed across captures.
        void detection.frigate_event;
        void secondaryModelId;
        untrack(() => {
            requestEpoch += 1;
            activeController?.abort();
            activeController = null;
            loading = false;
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
            ? identificationModelName({ id: result.model_id, name: result.model_name }, $_).name
            : configuredModelName
    );
    const topAgreesNow = $derived(
        result && result.candidates.length > 0
            ? candidateMatchesDetection(result.candidates[0], detection)
            : Boolean(result?.agrees)
    );

    function formatScore(score: number): string {
        if (!Number.isFinite(score)) return '';
        return `${Math.round(Math.max(0, Math.min(1, score)) * 100)}%`;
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
        errorKind = null;

        try {
            const response = await requestSecondOpinion(detection.frigate_event, {
                modelId: secondaryModelId,
                signal: controller.signal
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

    async function handleUseCandidate(candidate: SecondOpinionCandidate): Promise<void> {
        if (busy || loading || applyingLabel !== null) return;
        const names = candidateNaming(candidate);
        applyingLabel = candidate.label;
        try {
            await onusecandidate(candidate, names.primary);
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
        {#if !result}
            <div class="flex flex-wrap items-center gap-2">
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 px-3.5 text-sm"
                    disabled={loading || busy}
                    aria-busy={loading}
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
            <p
                class="rounded-xl border border-line bg-surface-raised px-3 py-2.5 text-xs text-muted"
                role="status"
                aria-live="polite"
                data-second-opinion-loading
            >
                {$_('detection.second_opinion.loading', {
                    values: { model: configuredModelName },
                    default: 'Loading {model} and checking photograph…'
                })}
            </p>
        {/if}

        {#if errorKind && !loading}
            <div
                class="space-y-2 rounded-xl border border-status-fail-line bg-status-fail-soft p-3 text-xs text-status-fail"
                role="alert"
                data-second-opinion-error
            >
                <p class="leading-relaxed">{errorCopy}</p>
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 px-3 text-xs"
                    disabled={busy}
                    onclick={runCheck}
                    data-second-opinion-retry
                >
                    {$_('detection.second_opinion.try_again', { default: 'Try again' })}
                </button>
            </div>
        {/if}

        {#if result && !loading}
            <Panel as="div" data-second-opinion-result={topAgreesNow ? 'agrees' : 'differs'}>
                <section aria-labelledby={headingId} class="space-y-3">
                    <div class="flex flex-wrap items-center justify-between gap-2">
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

                    {#if result.candidates.length === 0}
                        <p class="text-sm text-muted" data-second-opinion-empty>
                            {$_('detection.second_opinion.no_candidates', {
                                default: 'This model did not return a species match for this photograph.'
                            })}
                        </p>
                    {:else}
                        <ul class="divide-y divide-line-soft border-y border-line-soft" data-second-opinion-candidates>
                            {#each result.candidates as candidate (candidate.label)}
                                {@const names = candidateNaming(candidate)}
                                {@const matchesCurrent = candidateMatchesDetection(candidate, detection)}
                                <li
                                    class="flex flex-wrap items-center justify-between gap-2 py-2"
                                    data-second-opinion-candidate={candidate.label}
                                >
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
                                    <div class="flex shrink-0 items-center gap-2">
                                        <span class="text-xs font-semibold tabular-nums text-ink">
                                            {formatScore(candidate.score)}
                                        </span>
                                        {#if !matchesCurrent && candidateCanBeApplied(candidate)}
                                            <button
                                                type="button"
                                                class="btn btn-secondary min-h-11 px-3 text-xs"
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
                                </li>
                            {/each}
                        </ul>
                    {/if}

                    <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                        <span class="tabular-nums">
                            {$_('detection.second_opinion.checked_in', {
                                values: { ms: result.latency_ms },
                                default: 'Checked in {ms}\u00a0ms'
                            })}
                        </span>
                        <button
                            type="button"
                            class="btn btn-ghost min-h-11 px-2.5 text-xs"
                            disabled={loading || busy}
                            onclick={runCheck}
                            data-second-opinion-recheck
                        >
                            {$_('detection.second_opinion.check_again', { default: 'Check again' })}
                        </button>
                    </div>
                </section>
            </Panel>
        {/if}
    </div>
{/if}
