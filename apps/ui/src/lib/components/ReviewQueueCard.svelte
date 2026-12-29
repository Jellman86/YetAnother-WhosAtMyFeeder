<script lang="ts">
    import type { DeskWindowKind } from '../utils/desk-window';
    import { getThumbnailUrl } from '../api';
    import type { Detection } from '../api';
    import type { GardenCapture, GardenServerVisit } from '../api/garden';
    import { withAuthParams } from '../api/core';
    import { detectionsStore } from '../stores/detections.svelte';
    import { reviewReasonFor, reviewReasonMessage, speciesWasRejected, type ReviewQueue } from '../utils/review-queue';
    import MediaImage from './MediaImage.svelte';
    import GardenExplorerMarker from './GardenExplorerMarker.svelte';
    import GardenPhotoPreview from './GardenPhotoPreview.svelte';
    import Separator from './Separator.svelte';
    import { formatDate, formatTime } from '../utils/datetime';
    import { needsYourCall, type ChecksStatus, type ReadingStatus, type SpeciesChecksView } from '../utils/needs-your-call';
    import type { DomesticBirdKey } from '../utils/domestic-birds';
    import KeptBirdOffers from './KeptBirdOffers.svelte';
    import { get } from 'svelte/store';
    import { _, locale } from 'svelte-i18n';
    import { displayDistance } from '../utils/display-distance.svelte';
    import { birdNames } from '../naming';
    import { settingsStore } from '../stores/settings.svelte';
    import { analysisQueueStatusStore } from '../stores/analysis_queue_status.svelte';
    import { unknownAnalysisStore } from '../stores/unknown_analysis.svelte';
    import { batchAnalysisRemaining } from '../utils/analyse-unknowns';
    import { SCORE_TEXT, scoreBand } from '../utils/score-tone';
    import { gardenCapturePhoto } from '../utils/garden-photo';
    import { gardenEntryText, gardenEntryView } from '../utils/garden-explorer';

    interface Props {
        /** The Dashboard's window: the captures waiting and the species checks are read for it. */
        windowKind?: DeskWindowKind;
        queue: ReviewQueue;
        /** Until the history is read, an empty queue is unknown, not "nothing waiting". */
        status?: ReadingStatus;
        /** Garden visits awaiting a person in the same window; `gardenStatus='off'` when Garden beta is off. */
        gardenVisits?: readonly GardenServerVisit[];
        gardenTotal?: number;
        gardenStatus?: ChecksStatus;
        checks: SpeciesChecksView;
        onreview?: (detection: Detection) => void;
        onreviewall?: () => void;
        onretry?: () => void;
        ongardenreview?: (visit: GardenServerVisit) => void;
        ongardenreviewall?: () => void;
        onretrygarden?: () => void;
        onopenchecks?: () => void;
        onretrychecks?: () => void;
        onkept?: (bird: DomesticBirdKey) => void;
    }

    let {
        queue,
        status = 'ready',
        gardenVisits = [],
        gardenTotal = 0,
        gardenStatus = 'off',
        checks,
        onreview,
        onreviewall,
        onretry,
        ongardenreview,
        ongardenreviewall,
        onretrygarden,
        onopenchecks,
        onretrychecks,
        onkept,
        windowKind = 'rolling'
    }: Props = $props();

    const call = $derived(
        needsYourCall({
            canReview: true,
            queueStatus: status,
            queueTotal: queue.total,
            gardenStatus,
            gardenTotal,
            checksStatus: checks.status,
            checkCount: checks.names.length
        })
    );

    const analysisRemaining = $derived(batchAnalysisRemaining(analysisQueueStatusStore.analysisStatus));
    const gardenRemaining = $derived(Math.max(gardenTotal - gardenVisits.length, 0));
    const showGardenSection = $derived(!call.nothingWaiting && call.garden !== 'clear' && call.garden !== 'off');
    const showBirdVisitsClear = $derived(call.visits === 'clear' && !showGardenSection);

    let failedGardenPhotos = $state.raw<ReadonlySet<string>>(new Set());
    function markGardenPhotoFailed(src: string): void {
        failedGardenPhotos = new Set([...failedGardenPhotos, src]);
    }
    const translateGarden = (key: string, fallback: string, values?: Record<string, string | number>): string =>
        get(_)(key, { values, default: fallback });

    function gardenPhoto(capture: GardenCapture) {
        return gardenCapturePhoto(capture, failedGardenPhotos, withAuthParams);
    }

    function gardenRow(visit: GardenServerVisit) {
        const capture = visit.representative;
        const view = gardenEntryView(capture);
        const text = gardenEntryText(capture, view, translateGarden, 'owner');
        return { capture, view, text };
    }

    // The queue reaches back further than today, so a bare time would be ambiguous.
    function whenInstant(iso: string): string {
        const at = new Date(iso);
        if (Number.isNaN(at.getTime())) return '';
        const isToday = at.toDateString() === new Date().toDateString();
        return isToday ? formatTime(iso) : `${formatDate(iso)} ${formatTime(iso)}`;
    }

    // A long list of names would bury the sentence; the rest are counted and named on the Leaderboard.
    const NAMED_CHECKS = 3;
    const checkNames = $derived.by(() => {
        const named = checks.names.slice(0, NAMED_CHECKS);
        const rest = checks.names.length - named.length;
        if (rest > 0) named.push($_('dashboard.review_queue.checks_more', { values: { count: rest }, default: '{count} more' }));
        return new Intl.ListFormat($locale ?? 'en', { style: 'long', type: 'conjunction' }).format(named);
    });

    // The queue reaches back further than today, so a bare time would be ambiguous.
    function when(detection: Detection): string {
        return whenInstant(detection.detection_time);
    }

    // The same name the field log prints for this visit: the reader's naming preference and language.
    function name(detection: Detection): string {
        return $birdNames(detection, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary).primary;
    }

    // The same reason, from the same rule, that the review dialog states for this visit.
    function reason(detection: Detection): string {
        const message = reviewReasonMessage(
            reviewReasonFor(detection, queue.reasons),
            queue.newSpeciesSightings.get(detection.frigate_event) ?? 1
        );
        return $_(message.key, { values: message.values, default: message.default });
    }
</script>

<!-- A panel like the rest of the desk. Amber is kept for what waits on the owner (the flag, the
     count and each reason), not spread over the whole card. -->
<section
    class="rounded-2xl border border-line-soft bg-surface p-5"
    data-dashboard-review-queue
    aria-labelledby="review-queue-title"
>
    <header class="flex items-center gap-2">
        <svg
            class="h-4 w-4 {call.total > 0
                ? 'text-status-attention'
                : 'text-muted'}"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.8"
            aria-hidden="true"
        >
            <path stroke-linecap="round" stroke-linejoin="round" d="M5 21V4h9l-1 3h6l-2 4 2 4h-9l-1-3H5" />
        </svg>
        <h2 id="review-queue-title" class="font-display text-xl font-bold text-strong">
            {$_('dashboard.review_queue.title', { default: 'Needs your call' })}
        </h2>
        {#if call.total > 0}
            <span
                class="ml-auto rounded-full border border-status-attention-line bg-status-attention-soft px-2 py-0.5 text-xs font-bold tabular-nums text-status-attention"
                data-review-queue-count
            >
                {call.total}
            </span>
        {/if}
    </header>

    {#if call.nothingWaiting}
        <p class="mt-2 text-xs text-muted">
            {windowKind === 'today'
                ? $_('dashboard.review_queue.empty_today', { default: 'Every visit today has a species. Nothing waiting on you.' })
                : $_('dashboard.review_queue.empty', { default: 'Every visit in the last 24 hours has a species. Nothing waiting on you.' })}
        </p>
    {:else if call.visits === 'loading'}
        <p role="status" class="sr-only">
            {$_('dashboard.review_queue.loading', { default: 'Checking for visits that need you…' })}
        </p>
        <div class="mt-3 space-y-2" aria-hidden="true">
            {#each ['w-28', 'w-20'] as width (width)}
                <div class="flex items-center gap-2.5 px-1.5">
                    <span class="h-8 w-8 shrink-0 rounded-lg bg-line animate-pulse motion-reduce:animate-none" data-loading-placeholder></span>
                    <span class="h-3 rounded-sm bg-line animate-pulse motion-reduce:animate-none {width}" data-loading-placeholder></span>
                </div>
            {/each}
        </div>
    {:else if call.visits === 'unavailable'}
        <p class="mt-2 text-xs text-muted">
            {$_('dashboard.review_queue.unavailable', {
                default: 'The queue could not be checked, so it is not known whether anything is waiting.'
            })}
        </p>
        {#if onretry}
            <button type="button" class="btn btn-secondary mt-3 min-h-11 px-3 text-xs" onclick={() => onretry?.()}>
                {$_('dashboard.field_log.retry', { default: 'Try again' })}
            </button>
        {/if}
    {:else if call.visits === 'clear'}
        {#if showBirdVisitsClear}
            <p class="mt-2 text-xs text-muted" data-review-queue-visits-clear>
                {windowKind === 'today' ? $_('dashboard.review_queue.visits_clear_today', { default: 'Every visit today has a species.' }) : $_('dashboard.review_queue.visits_clear', { default: 'Every visit in the last 24 hours has a species.' })}
            </p>
        {/if}
    {:else}
        {#if call.visits === 'stale'}
            <p class="mt-2 text-xs text-muted" data-review-queue-visits-stale>
                {$_('dashboard.review_queue.visits_stale', {
                    default: 'The visit history could not be read again, so this list may be out of date.'
                })}
            </p>
            {#if onretry}
                <button type="button" class="btn btn-secondary mt-2 min-h-11 px-3 text-xs" onclick={() => onretry?.()}>
                    {$_('dashboard.field_log.retry', { default: 'Try again' })}
                </button>
            {/if}
        {/if}
        <ul class="mt-3 space-y-2">
            {#each queue.items as detection (detection.frigate_event)}
                <li>
                    <button
                        class="flex w-full items-center gap-2.5 rounded-xl px-1.5 py-1.5 text-left transition-colors hover:bg-surface focus-ring"
                        onclick={() => onreview?.(detection)}
                    >
                        <MediaImage
                            sources={[getThumbnailUrl(detection.frigate_event, detectionsStore.settledMediaVersion(detection.frigate_event))]}
                            alt=""
                            loading="lazy"
                            decoding="async"
                            width={32}
                            height={32}
                            class="h-8 w-8 shrink-0 rounded-lg bg-surface-raised object-cover"
                            iconClass="h-4 w-4"
                        />
                        <span class="min-w-0 flex-1">
                            <span class="block wrap-break-word text-xs font-semibold text-strong">
                                {name(detection)}
                            </span>
                            <!-- Why it waits comes first, on its own line; when and where follow, and a phone
                                 drops the camera. The separator stays with the camera, so it never ends a line. -->
                            <span class="block wrap-break-word text-2xs font-semibold text-status-attention" data-review-queue-reason>{reason(detection)}</span>
                            <span class="block wrap-break-word text-2xs text-muted">
                                {when(detection)}<span class="hidden sm:inline" data-review-queue-camera><span class="whitespace-nowrap"><Separator spaced />{detection.camera_name}</span></span>
                            </span>
                        </span>
                        {#if !speciesWasRejected(detection)}
                            <span class="shrink-0 text-2xs font-bold tabular-nums {SCORE_TEXT[scoreBand(detection.score)]}" data-review-queue-score>
                                {Math.round((detection.score ?? 0) * 100)}%
                            </span>
                        {/if}
                    </button>
                </li>
            {/each}
        </ul>

        {#if queue.remaining > 0}
            <p class="mt-2 text-2xs text-muted">
                {$_('dashboard.review_queue.remaining', {
                    values: { count: queue.remaining },
                    default: '{count} more waiting'
                })}
            </p>
        {/if}

        <div class="mt-3 flex flex-wrap gap-2">
            <button class="btn btn-primary min-h-11 px-4 py-2 text-xs" onclick={() => onreviewall?.()}>
                {$_('dashboard.review_queue.work_through', { default: 'Work through the queue' })}
            </button>
            <button
                type="button"
                class="btn btn-secondary min-h-11 px-4 py-2 text-xs"
                onclick={() => void unknownAnalysisStore.start()}
                disabled={unknownAnalysisStore.starting || analysisRemaining > 0}
                aria-describedby="review-queue-analyse-note"
                data-review-queue-analyse
            >
                {unknownAnalysisStore.starting
                    ? $_('settings.data.batch_analysis_queueing', { default: 'Queueing…' })
                    : $_('settings.data.batch_analysis_button', { default: 'Analyse all unknowns' })}
            </button>
        </div>
        <!-- Why the button is off while a batch runs, else what it covers: more than the visits listed. -->
        <p id="review-queue-analyse-note" class="mt-2 text-2xs text-muted" data-review-queue-analyse-note>
            {analysisRemaining > 0
                ? $_('jobs.analyse_unknowns.running', {
                      values: { count: analysisRemaining },
                      default: '{count, plural, one {Video analysis is running: # visit left.} other {Video analysis is running: # visits left.}}'
                  })
                : $_('jobs.analyse_unknowns.scope', { default: 'Analysing checks the clips of all Unknown bird visits again, not only the ones listed here.' })}
        </p>
    {/if}

    {#if showGardenSection}
        <div
            class={call.visits !== 'clear' ? 'mt-3 border-t border-line-soft pt-3' : ''}
            data-review-queue-garden={call.garden}
        >
            {#if call.garden === 'loading'}
                <p role="status" class="sr-only">
                    {$_('dashboard.review_queue.garden_loading', { default: 'Checking for Garden captures that need you…' })}
                </p>
                <div class="mt-3 space-y-2" aria-hidden="true">
                    <div class="flex items-center gap-2.5 px-1.5">
                        <span class="h-8 w-8 shrink-0 rounded-lg bg-line animate-pulse motion-reduce:animate-none" data-loading-placeholder></span>
                        <span class="h-3 w-28 rounded-sm bg-line animate-pulse motion-reduce:animate-none" data-loading-placeholder></span>
                    </div>
                </div>
            {:else if call.garden === 'unavailable'}
                <p class="mt-2 text-xs text-muted">
                    {$_('dashboard.review_queue.garden_unavailable', {
                        default: 'Garden captures waiting for review could not be checked.'
                    })}
                </p>
                {#if onretrygarden}
                    <button type="button" class="btn btn-secondary mt-3 min-h-11 px-3 text-xs" onclick={() => onretrygarden?.()}>
                        {$_('dashboard.field_log.retry', { default: 'Try again' })}
                    </button>
                {/if}
            {:else}
                {#if call.garden === 'stale'}
                    <p class="mt-2 text-xs text-muted" data-review-queue-garden-stale>
                        {$_('dashboard.review_queue.garden_stale', {
                            default: 'Waiting Garden captures could not be read again, so this list may be out of date.'
                        })}
                    </p>
                    {#if onretrygarden}
                        <button type="button" class="btn btn-secondary mt-2 min-h-11 px-3 text-xs" onclick={() => onretrygarden?.()}>
                            {$_('dashboard.field_log.retry', { default: 'Try again' })}
                        </button>
                    {/if}
                {/if}
                <ul class="mt-3 space-y-2" data-review-queue-garden-list>
                    {#each gardenVisits as visit (visit.id)}
                        {@const entry = gardenRow(visit)}
                        {@const photo = gardenPhoto(entry.capture)}
                        <li>
                            <button
                                type="button"
                                class="flex w-full items-center gap-2.5 rounded-xl px-1.5 py-1.5 text-left transition-colors hover:bg-surface focus-ring"
                                onclick={() => ongardenreview?.(visit)}
                                data-review-queue-garden-item={visit.id}
                            >
                                <span class="flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-surface-raised">
                                    {#if photo}
                                        <GardenPhotoPreview
                                            capture={entry.capture}
                                            src={photo.src}
                                            cropped={photo.cropped}
                                            fill
                                            aspect={1}
                                            onerror={() => markGardenPhotoFailed(photo.src)}
                                        />
                                    {:else}
                                        <svg class="h-4 w-4 text-subtle" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
                                            <path stroke-linecap="round" stroke-linejoin="round" d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2 1.586-1.586a2 2 0 012.828 0L20 14M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z" />
                                        </svg>
                                    {/if}
                                </span>
                                <span class="min-w-0 flex-1">
                                    <span class="flex flex-wrap items-center gap-1.5 text-xs font-semibold text-strong">
                                        <span class="wrap-break-word">{entry.text.title}</span>
                                        <GardenExplorerMarker compact />
                                    </span>
                                    <span class="block wrap-break-word text-2xs font-semibold text-status-attention" data-review-queue-garden-reason>
                                        {entry.text.state}
                                    </span>
                                    <span class="block wrap-break-word text-2xs text-muted">
                                        {whenInstant(visit.end_time)}<span class="hidden sm:inline" data-review-queue-garden-camera><span class="whitespace-nowrap"><Separator spaced />{entry.capture.camera}</span></span>
                                    </span>
                                </span>
                                {#if entry.view.score !== null}
                                    <span class="shrink-0 text-2xs font-bold tabular-nums {SCORE_TEXT[scoreBand(entry.view.score)]}" data-review-queue-garden-score>
                                        {Math.round(entry.view.score * 100)}%
                                    </span>
                                {/if}
                            </button>
                        </li>
                    {/each}
                </ul>

                {#if gardenRemaining > 0}
                    <p class="mt-2 text-2xs text-muted">
                        {$_('dashboard.review_queue.remaining', {
                            values: { count: gardenRemaining },
                            default: '{count} more waiting'
                        })}
                    </p>
                {/if}
                {#if ongardenreviewall && gardenTotal > 0}
                    <button
                        type="button"
                        class="btn btn-primary mt-3 min-h-11 px-4 py-2 text-xs"
                        onclick={() => ongardenreviewall?.()}
                        data-review-queue-garden-work-through
                    >
                        {call.visits === 'waiting' || call.visits === 'stale'
                            ? $_('dashboard.review_queue.work_through_garden', { default: 'Work through Garden queue' })
                            : $_('dashboard.review_queue.work_through', { default: 'Work through the queue' })}
                    </button>
                {/if}
            {/if}
        </div>
    {/if}

    {#if !call.nothingWaiting && call.checks !== 'clear' && call.checks !== 'off'}
        <div class="mt-3 border-t border-line-soft pt-3" data-review-queue-checks={call.checks}>
            {#if call.checks === 'loading'}
                <p role="status" class="sr-only">
                    {$_('dashboard.review_queue.checks_loading', { default: 'Checking for species that may be misnamed…' })}
                </p>
                <span class="block h-3 w-40 rounded-sm bg-line animate-pulse motion-reduce:animate-none" aria-hidden="true" data-loading-placeholder></span>
            {:else if call.checks === 'unavailable'}
                <p class="text-xs text-muted">
                    {$_('dashboard.review_queue.checks_unavailable', {
                        default: 'The range check could not be read, so it is not known whether a species may be misnamed.'
                    })}
                </p>
                {#if onretrychecks}
                    <button type="button" class="btn btn-secondary mt-3 min-h-11 px-3 text-xs" onclick={() => onretrychecks?.()}>
                        {$_('dashboard.field_log.retry', { default: 'Try again' })}
                    </button>
                {/if}
            {:else}
                {#if call.checks === 'stale'}
                    <p class="mb-2 text-xs text-muted" data-review-queue-checks-stale>
                        {$_('dashboard.review_queue.checks_stale', {
                            default: 'The range check could not be read again, so this list may be out of date.'
                        })}
                    </p>
                    {#if onretrychecks}
                        <button type="button" class="btn btn-secondary mb-3 min-h-11 px-3 text-xs" onclick={() => onretrychecks?.()}>
                            {$_('dashboard.field_log.retry', { default: 'Try again' })}
                        </button>
                    {/if}
                {/if}
                <p class="flex items-start gap-2 text-xs font-semibold text-status-attention">
                    <span class="mt-1 h-2 w-2 shrink-0 rounded-full bg-status-attention-line" aria-hidden="true"></span>
                    <span>
                        {$_('dashboard.review_queue.checks_summary', {
                            values: { count: checks.names.length, species: checkNames },
                            default: '{count, plural, one {# species may be misnamed: {species}.} other {# species may be misnamed: {species}.}}'
                        })}
                    </span>
                </p>
                <p class="mt-1 text-2xs text-muted">
                    {checks.nearbyRadiusKm
                        ? $_('dashboard.review_queue.checks_body', {
                              values: { count: checks.names.length, distance: displayDistance(checks.nearbyRadiusKm, $_) },
                              default: '{count, plural, one {Only the camera backs it and no birder has reported it within {distance}.} other {Only the camera backs them and no birder has reported them within {distance}.}}'
                          })
                        : $_('dashboard.review_queue.checks_body_plain', {
                              values: { count: checks.names.length },
                              default: '{count, plural, one {Only the camera backs it.} other {Only the camera backs them.}}'
                          })}
                </p>
                <!-- It leaves the page for the Leaderboard, so it says so and points onward. -->
                <button
                    type="button"
                    class="mt-2 inline-flex min-h-11 items-center gap-1.5 rounded-xl px-2 py-2 text-xs font-semibold text-accent-ink transition-colors hover:bg-accent-soft focus-ring"
                    onclick={() => onopenchecks?.()}
                    data-review-queue-open-checks
                >
                    {$_('dashboard.review_queue.checks_open', { default: 'Open the checks on the Leaderboard' })}
                    <svg class="h-3.5 w-3.5 shrink-0" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" d="m8 5 5 5-5 5" />
                    </svg>
                </button>
                {#if checks.keptBirds.length > 0}
                    <div class="mt-2">
                        <KeptBirdOffers candidates={checks.keptBirds} {onkept} stacked size="small" />
                    </div>
                {/if}
            {/if}
        </div>
    {/if}
</section>
