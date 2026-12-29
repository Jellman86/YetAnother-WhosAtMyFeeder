<script lang="ts">
    import { fade } from 'svelte/transition';
    import { _ } from 'svelte-i18n';
    import { getThumbnailUrl } from '../api';
    import type { VideoClassificationSourceEvidence } from '../api';
    import type { ReclassificationProgress } from '../stores/detections.svelte';
    import SnapshotAnalysisScanner from './SnapshotAnalysisScanner.svelte';
    import FrameScanRibbon from './FrameScanRibbon.svelte';
    import StatusChip from './ui/StatusChip.svelte';

    import { finalResult, liveLabelNames } from '../live-label-names';
    import { detectionsStore } from '../stores/detections.svelte';
    import { settingsStore } from '../stores/settings.svelte';
    import { formatSnapshotFallbackReason } from '../utils/snapshot-fallback-reason';

    /**
     * The record while its bird is being read again: the picture the model is looking at, the bird it
     * sees there, and how far it has come. Once the run ends the same place holds the result.
     */
    let { progress }: { progress: ReclassificationProgress } = $props();

    type FrameResult = ReclassificationProgress['frameResults'][number];
    function hasFrameResult(frame: FrameResult | undefined): frame is FrameResult {
        return Boolean(frame);
    }

    function isSourceEvidence(value: unknown): value is VideoClassificationSourceEvidence {
        if (typeof value !== 'object' || value === null) return false;
        const candidate = value as Partial<VideoClassificationSourceEvidence>;
        return Number.isFinite(candidate.evaluated_frames)
            && Number.isFinite(candidate.confident_frames)
            && Number.isFinite(candidate.required_supporting_frames);
    }

    let latestFrame = $derived(progress.frameResults.findLast(hasFrameResult));
    let isComplete = $derived(progress.status === 'completed');
    let isNoResult = $derived(isComplete && progress.outcome === 'no_result');
    let isFailed = $derived(isComplete && progress.outcome === 'failed');
    let finalTopResult = $derived(isNoResult || isFailed ? null : finalResult(progress.results));
    let isSnapshot = $derived(
        (progress.strategy ?? '').toLowerCase() === 'snapshot' || (progress.fallbackFrom ?? '').toLowerCase() === 'video'
    );
    let hasFallenBackToSnapshot = $derived((progress.fallbackFrom ?? '').toLowerCase() === 'video');
    let isAutoVideoReclassification = $derived((progress.strategy ?? '').toLowerCase() === 'auto_video');
    // The frame just read while the run goes on, then only its result: a run that ended without one names no bird.
    let shownReading = $derived(isComplete ? finalTopResult : isSnapshot ? null : latestFrame);
    let displayLabel = $derived(
        shownReading
            ? $liveLabelNames(shownReading.label, shownReading.names, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary)
            : ''
    );
    let displayScorePercent = $derived(
        typeof shownReading?.score === 'number' ? Math.round(shownReading.score * 100) : null
    );
    // A result is shown with its clearest frame, not with whichever frame happened to come last.
    let pictureFrame = $derived.by(() => {
        if (!finalTopResult) return latestFrame;
        const agreeing = progress.frameResults.filter((frame) => hasFrameResult(frame) && frame.label === finalTopResult.label && frame.thumb);
        return agreeing.reduce((best, frame) => (frame.score > best.score ? frame : best), agreeing[0]) ?? latestFrame;
    });
    let pictureUrl = $derived(
        !isSnapshot && pictureFrame?.thumb
            ? `data:image/jpeg;base64,${pictureFrame.thumb}`
            : progress.eventId ? getThumbnailUrl(progress.eventId) : null
    );
    let strongestEvidence = $derived.by(() => {
        const diagnostics = progress.diagnostics;
        if (!diagnostics) return null;
        const sources = Object.values(diagnostics.sources).filter(isSourceEvidence);
        return sources.sort((left, right) => {
            const leftWinner = left.top_candidates?.[0]?.supporting_frames ?? 0;
            const rightWinner = right.top_candidates?.[0]?.supporting_frames ?? 0;
            const leftProgress = left.required_supporting_frames > 0
                ? leftWinner / left.required_supporting_frames
                : 0;
            const rightProgress = right.required_supporting_frames > 0
                ? rightWinner / right.required_supporting_frames
                : 0;
            return (rightProgress - leftProgress) || (right.confident_frames - left.confident_frames);
        })[0] ?? null;
    });

    function formatTerminalReason(code: string | null | undefined): string {
        if (progress.diagnostics?.reason === 'no_source_consensus') {
            return $_('detection.reclassification.unchanged_reason_no_source_consensus', {
                default: 'The sampled frames did not agree on one species strongly enough.'
            });
        }
        if (code === 'non_bird') {
            return $_('detection.reclassification.unchanged_reason_non_bird', {
                default: 'The model identified a non-bird, so the existing identification was kept.'
            });
        }
        if (code === 'out_of_range') {
            return $_('detection.reclassification.unchanged_reason_out_of_range', {
                default: 'The model named a species eBird has never recorded in your region, so the existing identification was kept.'
            });
        }
        if (progress.outcome === 'no_result') {
            return $_('detection.reclassification.unchanged_description', {
                default: 'No result cleared the confidence rules, so the existing identification was kept.'
            });
        }
        if (!code) {
            return $_('detection.reclassification.unchanged_description', {
                default: 'No result cleared the confidence rules, so the existing identification was kept.'
            });
        }
        return $_('detection.reclassification.failed_description', {
            default: 'The analysis ended before a usable result was produced. Technical reason: {reason}.',
            values: { reason: code.replaceAll('_', ' ') }
        });
    }
    function formatFallbackReason(code: string | null | undefined): string {
        return formatSnapshotFallbackReason(code, $_);
    }
    let autoDismissSecondsRemaining = $state<number | null>(null);
    const AUTO_DISMISS_MS = 30_000;

    function handleDismiss() {
        detectionsStore.dismissReclassification(progress.eventId);
    }

    $effect(() => {
        if (!isComplete || typeof window === 'undefined') return;
        autoDismissSecondsRemaining = Math.ceil(AUTO_DISMISS_MS / 1000);
        const deadline = Date.now() + AUTO_DISMISS_MS;
        const timer = window.setTimeout(() => {
            autoDismissSecondsRemaining = 0;
            handleDismiss();
        }, AUTO_DISMISS_MS);
        const interval = window.setInterval(() => {
            autoDismissSecondsRemaining = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
        }, 1000);
        return () => {
            window.clearTimeout(timer);
            window.clearInterval(interval);
        };
    });

    $effect(() => {
        if (!isComplete) {
            autoDismissSecondsRemaining = null;
        }
    });

</script>

<div
    class="absolute inset-0 z-20 overflow-y-auto overflow-x-hidden bg-surface"
    data-analysis-screen
    transition:fade={{ duration: 200 }}
>
    <div class="mx-auto flex min-h-full w-full max-w-2xl flex-col justify-center gap-6 p-5 sm:p-8">
        <div class="flex flex-col gap-5 sm:flex-row sm:items-center sm:gap-6">
            <div class="aspect-4/3 w-full shrink-0 sm:w-72">
                <SnapshotAnalysisScanner imageUrl={pictureUrl} scanning={isSnapshot && !isComplete} />
            </div>

            <div class="min-h-32 min-w-0 flex-1 space-y-2 sm:min-h-0">
                {#if isNoResult}
                    <div class="space-y-2" role="status">
                        <p class="font-display text-2xl font-bold text-strong wrap-break-word">
                            {$_('detection.reclassification.unchanged_title', { default: 'Identification unchanged' })}
                        </p>
                        <p class="text-sm text-ink">{formatTerminalReason(progress.reason)}</p>
                        {#if strongestEvidence}
                            <p class="text-sm text-muted">
                                {$_('detection.reclassification.unchanged_evidence', {
                                    default: 'Best evidence: {confident} of {independent} independent moments could vote; the leading species matched {supporting} and needed {required}.',
                                    values: {
                                        confident: strongestEvidence.confident_frames,
                                        independent: strongestEvidence.independent_frames ?? strongestEvidence.evaluated_frames,
                                        supporting: strongestEvidence.top_candidates?.[0]?.supporting_frames ?? 0,
                                        required: strongestEvidence.required_supporting_frames
                                    }
                                })}
                            </p>
                        {/if}
                    </div>
                {:else if isFailed}
                    <div class="space-y-2" role="alert">
                        <p class="font-display text-2xl font-bold text-strong wrap-break-word">
                            {$_('detection.reclassification.failed_title', { default: 'Reclassification could not finish' })}
                        </p>
                        <p class="text-sm text-ink">{formatTerminalReason(progress.reason)}</p>
                    </div>
                {:else}
                    {#if isComplete && finalTopResult}
                        <StatusChip tone="ok" label={$_('detection.reclassification.final_result', { default: 'Final result' })} />
                    {:else}
                        <p class="text-sm font-semibold text-muted">
                            {$_('detection.card_analysis.title', { default: 'Analysing this capture' })}
                        </p>
                    {/if}

                    {#if displayLabel}
                        <p class="font-display text-3xl font-bold leading-tight text-strong line-clamp-2 wrap-break-word">{displayLabel}</p>
                    {:else if isSnapshot && !isComplete}
                        <div class="space-y-2" role="status">
                            <p class="font-display text-2xl font-bold text-strong wrap-break-word">
                                {$_('detection.reclassification.snapshot_fallback_title', { default: 'Classifying from snapshot' })}
                            </p>
                            {#if hasFallenBackToSnapshot}
                                <p class="text-sm text-ink">{formatFallbackReason(progress.fallbackReason)}</p>
                            {/if}
                        </div>
                    {/if}
                    {#if displayScorePercent !== null}
                        <p class="text-sm text-muted">
                            {$_('detection.fact_species_match', { default: 'Species match' })}
                            <span class="font-semibold text-strong">{displayScorePercent}%</span>
                        </p>
                    {/if}
                {/if}

                {#if progress.modelName}
                    <p class="text-xs text-muted wrap-break-word">
                        {$_('detection.reclassification.model', { values: { name: progress.modelName } })}
                    </p>
                {/if}
                {#if isAutoVideoReclassification}
                    <p class="text-xs text-muted" title={$_('detection.reclassification.auto_video_source_hint', { default: 'Automatic video reclassification queue (including Analyze Unknowns).' })}>
                        {$_('detection.reclassification.auto_video_source', { default: 'Auto Video' })}
                    </p>
                {/if}
            </div>
        </div>

        {#if !isSnapshot}
            <FrameScanRibbon {progress} variant="overlay" />
        {/if}

        {#if isComplete}
            <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
                <button type="button" onclick={handleDismiss} class="btn btn-primary min-w-32">
                    {$_('detection.reclassification.done')}
                </button>
                {#if autoDismissSecondsRemaining !== null}
                    <p class="text-sm text-muted">
                        {$_('detection.reclassification.auto_close_in', { default: 'Auto closes in {seconds}s', values: { seconds: autoDismissSecondsRemaining } })}
                    </p>
                {/if}
            </div>
        {/if}
    </div>
</div>
