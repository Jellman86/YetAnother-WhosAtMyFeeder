<script lang="ts">
    import { onMount } from 'svelte';
    import { slide } from 'svelte/transition';
    import { _ } from 'svelte-i18n';
    import { jobProgressStore } from '../stores/job_progress.svelte';
    import { ANALYSIS_QUEUE_JOB_ID, foldAnalysisQueue } from '../jobs/analysis-queue';
    import { buildJobsPipelineModel } from '../jobs/pipeline';
    import { buildGlobalProgressSummary, presentWorkLane, type JobsTranslateFn } from '../jobs/presenter';
    import { analysisQueueStatusStore } from '../stores/analysis_queue_status.svelte';
    import { backfillStatusStore } from '../stores/backfill_status.svelte';
    import { toAppPath } from '../app/url-base';
    import { serverJobsStore } from '../stores/server_jobs.svelte';
    import { systemStatusStore } from '../stores/system_status.svelte';
    let { onNavigate }: { onNavigate?: (path: string) => void } = $props();

    let nowTs = $state(Date.now());
    let showDetails = $state(false);
    let container = $state<HTMLElement | null>(null);
    const detailLimit = 4;
    onMount(() => {
        const tick = setInterval(() => {
            nowTs = Date.now();
        }, 1000);
        const closeOnEscape = (event: KeyboardEvent) => {
            if (event.key === 'Escape') showDetails = false;
        };
        const closeOnOutsidePress = (event: PointerEvent) => {
            if (showDetails && container && event.target instanceof Node && !container.contains(event.target)) {
                showDetails = false;
            }
        };
        window.addEventListener('keydown', closeOnEscape);
        window.addEventListener('pointerdown', closeOnOutsidePress);

        return () => {
            window.removeEventListener('keydown', closeOnEscape);
            window.removeEventListener('pointerdown', closeOnOutsidePress);
            clearInterval(tick);
        };
    });

    let mergedJobs = $derived(serverJobsStore.mergeActive(jobProgressStore.activeJobs, true));
    let announcedQueues = $derived.by(() => {
        if (!serverJobsStore.snapshot) return analysisQueueStatusStore.queueByKind;
        const prominentKinds = new Set(
            serverJobsStore.activeJobs.filter((job) => job.visibility === 'prominent').map((job) => job.kind)
        );
        return Object.fromEntries(Object.entries(serverJobsStore.queueByKind)
            .filter(([kind, lane]) => prominentKinds.has(kind) || (lane.durableBacklog ?? 0) > 0));
    });
    // The server's counts are its own lane totals, the same numbers the lane detail shows; the
    // banner adds only the work this browser follows that the server does not report.
    let announcedCounts = $derived.by(() => {
        const summary = systemStatusStore.snapshot?.jobs_summary;
        if (!summary) return undefined;
        const browserOnly = serverJobsStore.browserOnlyActive(jobProgressStore.activeJobs)
            .filter((job) => job.status !== 'completed' && job.status !== 'failed');
        // Include the automatic lane's queue when its waiting work is visible in the banner.
        const automatic = announcedQueues.auto_video;
        return {
            running: summary.running + (automatic?.running ?? 0),
            queued: summary.queued + (automatic?.queued ?? 0),
            progress: summary.progress ?? null,
            browserOnly
        };
    });
    // One queue, one row: its clips are counted there, in the numbers Notifications shows.
    let work = $derived(foldAnalysisQueue({
        activeJobs: mergedJobs,
        queueByKind: announcedQueues,
        server: announcedCounts,
        serverLanes: serverJobsStore.queueByKind,
        serverEventIds: new Set((serverJobsStore.snapshot?.items ?? []).flatMap((job) => job.event_id ? [job.event_id] : [])),
        telemetry: analysisQueueStatusStore.queueByKind.reclassify
    }));
    let activeJobs = $derived(work.activeJobs);
    let queueByKind = $derived(work.queueByKind);
    let serverCounts = $derived(work.server);
    let hasRunningBackfill = $derived(activeJobs.some((item) =>
        item.status === 'running' && (item.kind === 'backfill' || item.kind === 'weather_backfill')
    ));
    let analysisStatus = $derived(analysisQueueStatusStore.analysisStatus);
    let pipeline = $derived(buildJobsPipelineModel(activeJobs, [], queueByKind));
    let rowsByKind = $derived.by(() => new Map(pipeline.kinds.map((row) => [row.kind, row])));
    const t: JobsTranslateFn = (key, values, fallback) => $_(key, { values, default: fallback });
    let detailLanes = $derived(pipeline.kinds.slice(0, detailLimit).map((row) => ({
        row,
        presentation: presentWorkLane(
            row, analysisStatus, nowTs, t, kindLabel,
            activeJobs.find((job) => job.id === ANALYSIS_QUEUE_JOB_ID && job.kind === row.kind)
        )
    })));

    function kindLabel(kind: string): string {
        if (kind === 'reclassify') return $_('jobs.kind_reclassify', { default: 'Reclassification' });
        if (kind === 'reclassify_batch') return $_('settings.data.batch_analysis_title', { default: 'Batch Analysis' });
        if (kind === 'backfill') return $_('jobs.kind_backfill', { default: 'Import of missed visits' });
        if (kind === 'weather_backfill') return $_('jobs.kind_weather_backfill', { default: 'Filling in missing weather' });
        if (kind === 'model_download') return $_('jobs.kind_model_download', { default: 'Model download' });
        if (kind === 'taxonomy_sync') return $_('jobs.kind_taxonomy_sync', { default: 'Taxonomy sync' });
        if (kind === 'auto_video') return $_('jobs.kind_auto_video', { default: 'Automatic video analysis' });
        if (kind === 'video_analysis') return $_('jobs.kind_video_analysis', { default: 'Video analysis' });
        if (kind === 'high_quality_snapshot') return $_('jobs.kind_high_quality_snapshot', { default: 'Best-quality snapshots' });
        if (kind === 'full_visit') return $_('jobs.kind_full_visit', { default: 'Full clips' });
        if (kind === 'favorite_archive') return $_('jobs.kind_favorite_archive', { default: 'Favourite archive' });
        return kind.replace(/_/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase());
    }

    let aggregate = $derived(buildGlobalProgressSummary(activeJobs, rowsByKind, analysisStatus, nowTs, t, kindLabel, serverCounts));

    $effect(() => {
        if (!hasRunningBackfill) return;
        return backfillStatusStore.retain();
    });

    function openJobsPage() {
        if (onNavigate) {
            onNavigate('/notifications');
            return;
        }
        window.location.assign(toAppPath('/notifications'));
    }
</script>

{#if activeJobs.length > 0 || pipeline.kinds.length > 0}
    <!-- A named region: the banner sits above the page's main landmark, and content outside every
         landmark is skipped by people who move through a page by its regions. -->
    <section
        bind:this={container}
        aria-label={$_('jobs.title', { default: 'Jobs' })}
        class="w-full bg-surface border-b border-line-soft overflow-hidden relative shrink-0"
        transition:slide={{ duration: 300 }}
    >
        <div class="px-4 sm:px-6 lg:px-8 2xl:px-12 py-3 relative z-10">
            <div class="flex flex-col gap-2">
                <div class="flex items-center justify-between gap-3">
                    <button
                        type="button"
                        class="flex min-h-11 items-center gap-3 min-w-0 flex-1 text-left bg-transparent focus:outline-hidden focus:ring-2 focus:ring-focus rounded-lg"
                        onclick={() => showDetails = !showDetails}
                        aria-expanded={showDetails}
                        aria-controls="global-progress-details"
                    >
                        <div class="w-6 h-6 rounded-lg bg-accent-soft flex items-center justify-center text-accent-ink shrink-0">
                            <svg xmlns="http://www.w3.org/2000/svg" class="h-3.5 w-3.5 {pipeline.lanes.running > 0 ? 'motion-safe:animate-spin' : ''}" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                            </svg>
                        </div>
                        <!-- Wraps rather than truncates: the reason a job is waiting is the useful part. -->
                        <div class="min-w-0 wrap-break-word">
                            <p class="text-xs font-bold text-strong" data-global-progress-headline>
                                {aggregate.headline}
                            </p>
                            <p class="text-xs text-muted" data-global-progress-subline>
                                {aggregate.subline}
                            </p>
                        </div>
                    </button>

                    <button
                        type="button"
                        class="btn btn-ghost min-h-11 px-3 text-xs"
                        onclick={openJobsPage}
                    >
                        {$_('jobs.open', { default: 'Open Jobs' })}
                    </button>
                </div>

                {#if aggregate.progressLabel}
                    <p class="text-xs font-semibold text-muted">{aggregate.progressLabel}</p>
                {/if}

                <!-- A bar only for a measured total. Work without one gets no bar at all, because any
                     fixed fill would read as a share done. -->
                {#if aggregate.determinate && aggregate.percent !== null}
                    <div
                        class="h-2 w-full bg-track rounded-full overflow-hidden relative"
                        role="progressbar"
                        aria-label={aggregate.progressLabel ?? aggregate.headline}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={aggregate.percent}
                        data-global-progress-bar
                    >
                        <div
                            class="h-full w-full origin-left bg-status-info-line transition-transform duration-200 ease-out motion-reduce:transition-none"
                            style="transform: scaleX({aggregate.percent / 100})"
                        ></div>
                    </div>
                {/if}

                {#if showDetails}
                    <div id="global-progress-details" class="pt-2 border-t border-line-soft mt-1 grid grid-cols-1 gap-2 max-h-[40vh] overflow-auto pr-1">
                        {#each detailLanes as item (item.row.kind)}
                            {@const presentation = item.presentation}
                            <div class="rounded-xl border border-line px-3 py-2 bg-surface">
                                <div class="flex flex-wrap items-center justify-between gap-x-2">
                                    <p class="text-3xs font-bold text-strong">{presentation.title}</p>
                                    <span class="text-3xs font-bold {item.row.running > 0 ? 'text-accent-ink' : 'text-muted'}">
                                        {presentation.stateLabel}
                                    </span>
                                </div>
                                <p class="mt-1 text-3xs font-semibold text-ink">
                                    {presentation.runningLabel} · {presentation.queuedLabel}
                                    {#if presentation.waitingLabel}
                                        · {presentation.waitingLabel}{#if presentation.waitingFreshnessLabel}{' '}<span class="font-normal text-muted" data-jobs-lane-waiting-freshness>({presentation.waitingFreshnessLabel})</span>{/if}
                                    {/if}
                                    {#if presentation.capacityLabel}
                                        · {presentation.capacityLabel}
                                    {/if}
                                </p>
                                {#if presentation.progressLabel}
                                    <p class="mt-1 text-3xs font-semibold text-muted">{presentation.progressLabel}</p>
                                {/if}
                                {#if presentation.batchLabel || presentation.blockerLabel || presentation.candidateLabel}
                                    <p class="mt-1 text-3xs font-semibold {presentation.blockerLabel ? 'text-status-attention' : 'text-muted'}">
                                        {presentation.blockerLabel ?? presentation.batchLabel}
                                        {#if presentation.candidateLabel && !presentation.blockerLabel}
                                            · {presentation.candidateLabel}
                                        {/if}
                                    </p>
                                {/if}
                            </div>
                        {/each}
                        {#if pipeline.kinds.length > detailLimit}
                            <button
                                type="button"
                                class="text-left text-3xs font-bold text-accent-ink hover:underline"
                                onclick={openJobsPage}
                            >
                                {$_('jobs.more_lanes', { values: { count: pipeline.kinds.length - detailLimit }, default: '+{count, plural, one {# more work lane} other {# more work lanes}}' })}
                            </button>
                        {/if}
                    </div>
                {/if}
            </div>
        </div>
    </section>
{/if}
