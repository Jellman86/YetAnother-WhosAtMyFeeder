<script lang="ts">
    import { untrack } from 'svelte';
    import { _ } from 'svelte-i18n';
    import {
        requestGardenSecondOpinion,
        type GardenCapture,
        type GardenIdentificationStatus,
        type GardenIdentifyRequest,
        type GardenSecondOpinionResponse,
        type GardenSecondOpinionSource
    } from '../api/garden';
    import { getErrorMessage } from '../utils/error-handling';
    import { SCORE_TEXT, scoreBand } from '../utils/score-tone';
    import MarkdownText from './MarkdownText.svelte';
    import Panel from './ui/Panel.svelte';

    type Provider = NonNullable<GardenIdentifyRequest['provider']>;

    interface Props {
        capture: GardenCapture;
        identification: GardenIdentificationStatus | null;
        provider: Provider;
        busy?: boolean;
        photoReady?: boolean;
        onusecandidate: (speciesId: number, name: string) => Promise<void> | void;
        onsearchcandidate?: (query: string) => void;
    }

    let {
        capture,
        identification,
        provider,
        busy = false,
        photoReady = true,
        onusecandidate,
        onsearchcandidate
    }: Props = $props();

    const installed = $derived(
        (identification?.models ?? []).filter((m) => m.installed).map((m) => m.variant)
    );
    const hasWholeModel = $derived(installed.includes('4.0.3b'));
    const hasCropModel = $derived(
        installed.includes('4.0.3a') && Boolean(capture.motion_source || capture.source_kind === 'frigate_event')
    );
    const hasAi = $derived(Boolean(identification?.llm_ready));
    const hasAnyOption = $derived(hasAi || hasWholeModel || hasCropModel);

    let loadingSource = $state<GardenSecondOpinionSource | null>(null);
    let result = $state.raw<GardenSecondOpinionResponse | null>(null);
    let error = $state<string | null>(null);
    let applyingId = $state<number | null>(null);
    let controller: AbortController | null = null;
    let epoch = 0;

    $effect(() => {
        void capture.id;
        untrack(() => {
            epoch += 1;
            controller?.abort();
            controller = null;
            loadingSource = null;
            result = null;
            error = null;
            applyingId = null;
        });
        return () => {
            controller?.abort();
            controller = null;
        };
    });

    async function ask(source: GardenSecondOpinionSource): Promise<void> {
        if (busy || loadingSource || !photoReady) return;
        const runEpoch = ++epoch;
        controller?.abort();
        const nextController = new AbortController();
        controller = nextController;
        loadingSource = source;
        error = null;
        result = null;
        try {
            const response = await requestGardenSecondOpinion(
                capture.id,
                source === 'ai' ? { source } : { source, provider },
                nextController.signal
            );
            if (runEpoch !== epoch || nextController.signal.aborted) return;
            result = response;
        } catch (failure) {
            if (runEpoch !== epoch || nextController.signal.aborted) return;
            error = getErrorMessage(failure) || $_('garden.second_opinion.failed', { default: 'Could not get a second opinion. Try again.' });
        } finally {
            if (runEpoch === epoch) {
                loadingSource = null;
                if (controller === nextController) controller = null;
            }
        }
    }

    async function applyCandidate(speciesId: number, name: string): Promise<void> {
        if (busy || applyingId !== null) return;
        applyingId = speciesId;
        try {
            await onusecandidate(speciesId, name);
        } finally {
            applyingId = null;
        }
    }
</script>

{#if hasAnyOption}
    <Panel padding="md" class="space-y-3" data-garden-second-opinion>
        <div class="space-y-1">
            <h4 class="text-xs font-semibold text-strong">
                {$_('garden.second_opinion.title', { default: 'Ask another model' })}
            </h4>
            <p class="text-2xs text-muted">
                {$_('garden.second_opinion.help', {
                    default: 'Check this photo with another model without changing the record until you choose a species.'
                })}
            </p>
        </div>

        <div class="flex flex-wrap gap-2">
            {#if hasAi}
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 gap-2 px-3 text-xs"
                    disabled={busy || loadingSource !== null || !photoReady}
                    onclick={() => void ask('ai')}
                    data-garden-second-opinion-ai
                >
                    <svg class="h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z" />
                    </svg>
                    <span>
                        {loadingSource === 'ai'
                            ? $_('garden.second_opinion.asking_ai', { default: 'Asking AI…' })
                            : $_('garden.second_opinion.ask_ai', { default: 'Ask AI' })}
                    </span>
                </button>
            {/if}
            {#if hasWholeModel}
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 px-3 text-xs"
                    disabled={busy || loadingSource !== null || !photoReady || Boolean(identification?.busy)}
                    onclick={() => void ask('speciesnet_4.0.3b')}
                    data-garden-second-opinion-whole
                >
                    {loadingSource === 'speciesnet_4.0.3b'
                        ? $_('garden.second_opinion.checking', { default: 'Checking photo…' })
                        : $_('garden.second_opinion.ask_whole', { default: 'SpeciesNet whole photo' })}
                </button>
            {/if}
            {#if hasCropModel}
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 px-3 text-xs"
                    disabled={busy || loadingSource !== null || !photoReady || Boolean(identification?.busy)}
                    onclick={() => void ask('speciesnet_4.0.3a')}
                    data-garden-second-opinion-crop
                >
                    {loadingSource === 'speciesnet_4.0.3a'
                        ? $_('garden.second_opinion.checking', { default: 'Checking photo…' })
                        : $_('garden.second_opinion.ask_crop', { default: 'SpeciesNet animal crop' })}
                </button>
            {/if}
        </div>

        {#if loadingSource}
            <p class="flex items-center gap-2 text-xs text-muted" role="status" aria-live="polite">
                <span class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-accent-line border-t-transparent motion-reduce:animate-none" aria-hidden="true"></span>
                {$_('garden.second_opinion.running', { default: 'Checking the photo with the selected model…' })}
            </p>
        {/if}

        {#if error}
            <p class="text-xs font-semibold text-status-fail" role="alert" data-garden-second-opinion-error>{error}</p>
        {/if}

        {#if result}
            <div class="space-y-2.5 border-t border-line-soft pt-2.5" data-garden-second-opinion-result>
                <div class="flex flex-wrap items-center justify-between gap-2 text-2xs text-muted">
                    <span class="font-semibold text-ink">{result.model_label}</span>
                    <span class="tabular-nums">{(result.latency_ms / 1000).toFixed(1)}s</span>
                </div>

                {#if result.summary}
                    <div class="ai-markdown ai-markdown-surface text-xs leading-relaxed text-ink" data-garden-second-opinion-summary>
                        <MarkdownText text={result.summary} />
                    </div>
                {/if}

                {#if (result.candidates ?? []).length > 0}
                    <ul class="space-y-1.5" data-garden-second-opinion-candidates>
                        {#each (result.candidates ?? []) as candidate (candidate.species_id ?? candidate.name)}
                            <li class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line-soft bg-surface px-2.5 py-2">
                                <div class="min-w-0 flex-1">
                                    <p class="wrap-break-word text-xs font-semibold text-strong">{candidate.name}</p>
                                    {#if candidate.scientific_name && candidate.scientific_name !== candidate.name}
                                        <p class="wrap-break-word text-2xs italic text-muted">{candidate.scientific_name}</p>
                                    {/if}
                                </div>
                                <div class="flex items-center gap-2">
                                    {#if candidate.score !== null && candidate.score !== undefined}
                                        <span class="text-xs font-bold tabular-nums {SCORE_TEXT[scoreBand(candidate.score)]}">
                                            {Math.round(candidate.score * 100)}%
                                        </span>
                                    {/if}
                                    {#if candidate.species_id !== null && candidate.species_id !== undefined}
                                        <button
                                            type="button"
                                            class="btn btn-primary min-h-11 px-3 text-xs"
                                            disabled={busy || applyingId !== null || !capture.review_token}
                                            onclick={() => void applyCandidate(candidate.species_id!, candidate.name)}
                                            data-garden-second-opinion-apply={candidate.species_id}
                                        >
                                            {applyingId === candidate.species_id
                                                ? $_('garden.working', { default: 'Working…' })
                                                : $_('garden.second_opinion.use_species', {
                                                      values: { name: candidate.name },
                                                      default: 'Use {name}'
                                                  })}
                                        </button>
                                    {:else if onsearchcandidate}
                                        <button
                                            type="button"
                                            class="btn btn-secondary min-h-11 px-3 text-xs"
                                            disabled={busy}
                                            onclick={() => onsearchcandidate?.(candidate.name)}
                                        >
                                            {$_('garden.second_opinion.search_catalogue', { default: 'Search catalogue' })}
                                        </button>
                                    {/if}
                                </div>
                            </li>
                        {/each}
                    </ul>
                {:else if !result.summary}
                    <p class="text-xs text-muted">
                        {$_('garden.second_opinion.no_candidates', { default: 'No animal species could be suggested from this photo.' })}
                    </p>
                {/if}
            </div>
        {/if}
    </Panel>
{/if}
