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

    type Provider = NonNullable<GardenIdentifyRequest['provider']>;

    interface Props {
        capture: GardenCapture;
        identification: GardenIdentificationStatus | null;
        provider: Provider;
        /** The model status is still being read: the panel's place is held, so nothing below it moves. */
        loading?: boolean;
        busy?: boolean;
        photoReady?: boolean;
        onusecandidate: (speciesId: number, name: string) => Promise<void> | void;
        onsearchcandidate?: (query: string) => void;
    }

    let {
        capture,
        identification,
        provider,
        loading = false,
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
    // The configured model's own name, without its provider: "openrouter · google/gemini" reads "gemini".
    const aiModel = $derived(identification?.llm_label?.split('·').at(-1)?.split('/').at(-1)?.trim() ?? '');

    interface Choice {
        source: GardenSecondOpinionSource;
        label: string;
        asking: string;
        model: string;
        hook: Record<`data-${string}`, true>;
    }
    const choices = $derived.by((): Choice[] => {
        const checking = $_('garden.second_opinion.checking', { default: 'Checking photo…' });
        const offered: Choice[] = [];
        if (hasAi) offered.push({
            source: 'ai', model: aiModel, hook: { 'data-garden-second-opinion-ai': true },
            label: $_('garden.second_opinion.ask_ai', { default: 'Ask AI' }),
            asking: $_('garden.second_opinion.asking_ai', { default: 'Asking AI…' })
        });
        if (hasWholeModel) offered.push({
            source: 'speciesnet_4.0.3b', model: 'SpeciesNet', hook: { 'data-garden-second-opinion-whole': true },
            label: $_('garden.second_opinion.ask_whole', { default: 'Whole photo' }), asking: checking
        });
        if (hasCropModel) offered.push({
            source: 'speciesnet_4.0.3a', model: 'SpeciesNet', hook: { 'data-garden-second-opinion-crop': true },
            label: $_('garden.second_opinion.ask_crop', { default: 'Animal crop' }), asking: checking
        });
        return offered;
    });

    let loadingSource = $state<GardenSecondOpinionSource | null>(null);
    let result = $state.raw<GardenSecondOpinionResponse | null>(null);
    let error = $state<string | null>(null);
    const headingId = $props.id();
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

{#if choices.length > 0}
    <section class="space-y-2.5 rounded-xl bg-surface-raised p-3" aria-labelledby={headingId} data-garden-second-opinion>
        <div class="space-y-0.5">
            <h4 id={headingId} class="text-xs font-semibold text-strong">
                {$_('garden.second_opinion.title', { default: 'Ask another model' })}
            </h4>
            <!-- One line that says what asking does, then how it is going, so a check never moves the buttons. -->
            <p class="flex items-center gap-2 text-xs text-muted" role="status">
                {#if loadingSource}
                    <span class="h-3 w-3 shrink-0 animate-spin rounded-full border-2 border-accent-line border-t-transparent motion-reduce:animate-none" aria-hidden="true"></span>
                    {$_('garden.second_opinion.running', { default: 'Checking the photo with the selected model…' })}
                {:else}
                    {$_('garden.second_opinion.help', { default: 'Nothing is saved until you choose a species.' })}
                {/if}
            </p>
        </div>

        <!-- Equal shares of one row, each naming what it reads and the model that reads it. A row breaks
             only where a word would not fit; the model's name never widens its button. -->
        <div class="flex flex-wrap gap-2">
            {#each choices as choice (choice.source)}
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 flex-1 basis-0 flex-col gap-0 px-1 py-1.5 text-xs"
                    disabled={busy || loadingSource !== null || !photoReady}
                    onclick={() => void ask(choice.source)}
                    {...choice.hook}
                >
                    <span>{loadingSource === choice.source ? choice.asking : choice.label}</span>
                    {#if choice.model}
                        <span class="w-0 min-w-full truncate text-3xs font-normal text-muted" title={choice.model}>{choice.model}</span>
                    {/if}
                </button>
            {/each}
        </div>

        {#if error}
            <p class="text-xs font-semibold text-status-fail" role="alert" data-garden-second-opinion-error>{error}</p>
        {/if}

        {#if result}
            <div class="space-y-2.5 border-t border-line pt-2.5" data-garden-second-opinion-result>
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
                    <ul class="divide-y divide-line border-t border-line" data-garden-second-opinion-candidates>
                        {#each (result.candidates ?? []) as candidate (candidate.species_id ?? candidate.name)}
                            <li class="flex flex-wrap items-center justify-between gap-2 py-2 last:pb-0">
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
                                            class="btn btn-secondary min-h-11 px-3 text-xs"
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
    </section>
{:else if loading}
    <div class="space-y-2.5 rounded-xl bg-surface-raised p-3" aria-hidden="true" data-garden-second-opinion-loading>
        <div class="h-3 w-1/3 animate-pulse rounded-sm bg-line motion-reduce:animate-none"></div>
        <div class="h-3 w-2/3 animate-pulse rounded-sm bg-line motion-reduce:animate-none"></div>
        <div class="h-11 w-full animate-pulse rounded-xl bg-line motion-reduce:animate-none"></div>
    </div>
{/if}
