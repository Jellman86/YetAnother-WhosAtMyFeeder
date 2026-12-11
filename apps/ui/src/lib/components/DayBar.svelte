<script lang="ts">
    import type { Snippet } from 'svelte';
    import { _ } from 'svelte-i18n';
    import BadgeHint from './BadgeHint.svelte';
    import Segmented from './ui/Segmented.svelte';
    import type { DayBarSlots } from '../utils/day-bar';
    import type { DeskWindowKind } from '../utils/desk-window';
    import { formatTime } from '../utils/datetime';
    import type { LiveFeedState } from '../utils/live-feed-state';

    /** A null figure has not been measured: it is never shown as zero. */
    interface Props {
        visitCount: number | null;
        /** The captures the visits were folded from, read with them. */
        captureCount?: number | null;
        /** Of the visits, those that are Unknown birds: usually each its own visit until it is named, then able to join another. */
        unknownVisitCount?: number | null;
        countedBirds: number | null;
        countedCaptures: number | null;
        speciesCount: number | null;
        unresolvedCount: number | null;
        additionalNewSpeciesCount?: number;
        /** Other work may wait on a person (a species check), so zero unresolved is not "nothing needs your call". */
        othersAwaitReview?: boolean;
        audioCalls: number | null;
        audioConfirmations: number | null;
        /** The optional figures, decided from configuration so loading never adds a cell. */
        slots: DayBarSlots;
        /** Only a measured broker session is called live; see live-feed-state.ts. */
        feed: LiveFeedState;
        /** Unmeasured figures are still being read, rather than unavailable. */
        loading?: boolean;
        /** The same for the microphone's reading, which arrives on its own. */
        audioLoading?: boolean;
        /** The window the figures on screen describe; the bar names it only when it offers no choice. */
        windowKind?: DeskWindowKind;
        /** The window this device chose; it differs from `windowKind` only while the choice is read. */
        choice?: DeskWindowKind;
        /** Without it the bar offers no choice and names its window in a quiet line instead. */
        onwindowchange?: (next: DeskWindowKind) => void;
        /** A guest's Today when the owner's shared history begins after the viewer's midnight. */
        sharedFrom?: string | null;
        /** Shell controls placed on the right end of the Dashboard's header row (#1184). */
        headerActions?: Snippet;
    }

    let {
        visitCount,
        captureCount = null,
        unknownVisitCount = null,
        countedBirds,
        countedCaptures,
        speciesCount,
        unresolvedCount,
        additionalNewSpeciesCount = 0,
        othersAwaitReview = false,
        audioCalls,
        audioConfirmations,
        slots,
        feed,
        loading = false,
        audioLoading = false,
        windowKind = 'rolling',
        choice = windowKind,
        onwindowchange,
        sharedFrom = null,
        headerActions
    }: Props = $props();

    const windowName = $derived(
        windowKind === 'today'
            ? $_('dashboard.day_bar.window_today', { default: 'Today' })
            : $_('dashboard.day_bar.window', { default: 'Last 24 hours' })
    );
    // Today first, as every period list names it; the last 24 hours stays the default.
    const windowOptions = $derived<{ value: DeskWindowKind; label: string }[]>([
        { value: 'today', label: $_('dashboard.day_bar.window_today', { default: 'Today' }) },
        { value: 'rolling', label: $_('dashboard.day_bar.window', { default: 'Last 24 hours' }) }
    ]);

    // Visits are counted rather than captures on purpose; the captures they were folded from stand
    // beneath them, as the glossary pairs them (#1152). A window with no visits has none to report.
    const capturesNote = $derived(
        visitCount !== null && visitCount > 0 && captureCount !== null && captureCount > 0
            ? $_('dashboard.day_bar.visits_captures', {
                  values: { count: captureCount },
                  default: 'from {count, plural, one {# capture} other {# captures}}'
              })
            : ''
    );
    // An Unknown bird is not a species, so Species leaves it out and says how many it left (#1146).
    // Naming one can join it to a visit of its species, so Visits can fall while no capture is lost
    // (#1096). The count is one line so the card never grows when they arrive, and the reason opens
    // from that line on hover, focus or tap.
    const unknownBirdsNote = $derived(
        unknownVisitCount !== null && unknownVisitCount > 0
            ? $_('dashboard.day_bar.species_unknown_short', {
                  values: { count: unknownVisitCount },
                  default: 'plus {count, plural, one {# Unknown bird} other {# Unknown birds}}'
              })
            : ''
    );
    const unknownBirdsExplanation = $derived(
        unknownBirdsNote
            ? $_('dashboard.day_bar.species_unknown', {
                  values: { count: unknownVisitCount },
                  default: '{count, plural, one {# visit is an Unknown bird, which Species leaves out.} other {# visits are Unknown birds, which Species leaves out.}} An Unknown bird is usually its own visit. Once it is named, by the model or by hand, it can join a visit of the same species on the same camera within the visit gap, so Visits can fall. No capture is removed.'
              })
            : ''
    );

    const feedTone = $derived(feed === 'live' ? 'live' : feed === 'broker_down' || feed === 'frigate_down' ? 'attention' : 'neutral');
    const feedLabel = $derived.by(() => {
        switch (feed) {
            case 'live':
                return $_('dashboard.live_feed');
            case 'connecting':
                return $_('status.feed_connecting', { default: 'Connecting to the MQTT broker' });
            case 'broker_down':
                return $_('status.feed_broker_down', { default: 'Not receiving camera events. The MQTT broker is not connected.' });
            case 'frigate_down':
                return $_('status.feed_frigate_down', { default: 'Frigate is not answering, so new visits cannot be saved' });
            case 'app_only':
                return $_('status.feed_app_only', { default: 'Connected to YA-WAMF' });
            default:
                return $_('dashboard.day_bar.reconnecting', { default: 'Reconnecting…' });
        }
    });
</script>

{#snippet unmeasured(pending: boolean)}
    {#if pending}
        <span class="inline-block h-3.5 w-5 translate-y-0.5 rounded-sm bg-line animate-pulse motion-reduce:animate-none" aria-hidden="true" data-loading-placeholder></span>
        <span class="sr-only">{$_('dashboard.day_bar.loading', { default: 'still loading' })}</span>
    {:else}
        <span aria-hidden="true">–</span>
        <span class="sr-only">{$_('dashboard.day_bar.unavailable', { default: 'not available' })}</span>
    {/if}
{/snippet}

<!-- The page's name, its window switch, feed status, and shell controls in one header row, then
     every figure for the window in one ruled band. Labels sit above their figures so a row of six
     reads across like a ledger; each figure names its scope beneath when it has one. Columns follow
     `.day-bar-figures-wrap`'s width in rem, so a larger text size narrows them as a smaller screen
     does without trapping header popovers in a layout-containment boundary. -->
<div class="day-bar space-y-4" data-dashboard-day-bar>
    <header class="space-y-1" data-day-bar-header>
        <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
            <!-- The page is named as every page is; the switch beside it names the period, once,
                 and the live status sits right beside the switch while the shell controls anchor
                 to the right end of the same row (#1184). -->
            <div class="flex min-w-0 max-w-full flex-wrap {onwindowchange ? 'items-center' : 'items-baseline'} gap-x-4 gap-y-2">
                <h1 class="day-bar-title min-w-0 max-w-full font-display text-3xl font-bold leading-tight text-strong sm:text-4xl sm:leading-10">
                    {$_('nav.dashboard', { default: 'Dashboard' })}
                </h1>
                {#if onwindowchange}
                    <Segmented
                        value={choice}
                        options={windowOptions}
                        onchange={(next) => { if (next !== choice) onwindowchange?.(next); }}
                        label={$_('dashboard.day_bar.window_choice', { default: 'Period shown' })}
                        width="content"
                        size="sm"
                        optionAttribute="data-day-bar-window"
                    />
                {:else}
                    <p class="text-sm text-muted" data-day-bar-window-name>{windowName}</p>
                {/if}
            </div>

            <!-- On a phone (< sm) the line has a row of its own, two lines tall, from the first
                 paint so status transitions never push the page down. From sm upward, this flex-1
                 wrapper keeps a fixed minimum width for wrapping decisions so longer status text
                 ("Connecting…", broker/Frigate faults) wraps in place beside the switch instead
                 of knocking the shell controls onto a second row. -->
            <div class="min-w-0 max-w-full basis-full sm:min-w-40 sm:flex-1 sm:basis-0">
                <p class="flex min-h-10 w-fit max-w-full items-center gap-2 text-sm font-semibold sm:min-h-0" data-day-bar-feed={feed}>
                    <span
                        class="h-2 w-2 shrink-0 rounded-full {feedTone === 'live'
                            ? 'bg-status-ok-line ring-4 ring-status-ok-line/20'
                            : feedTone === 'attention'
                              ? 'bg-status-attention-line ring-4 ring-status-attention-line/20'
                              : 'bg-status-neutral-line'}"
                        aria-hidden="true"
                    ></span>
                    <span class="day-bar-feed-label min-w-0 {feedTone === 'live'
                        ? 'text-status-ok'
                        : feedTone === 'attention'
                          ? 'text-status-attention'
                          : 'text-muted'}">
                        {feedLabel}
                    </span>
                </p>
            </div>

            {#if headerActions}
                {@render headerActions()}
            {/if}
        </div>
        {#if sharedFrom}
            <p class="text-sm text-muted" data-day-bar-shared-from>
                {$_('dashboard.day_bar.shared_from', {
                    values: { time: formatTime(sharedFrom) },
                    default: 'Shared history starts at {time}, so visits earlier today are not shown.'
                })}
            </p>
        {/if}
    </header>

    <div class="day-bar-figures-wrap">
        <dl class="day-bar-figures card-base grid">
            <!-- A figure that can carry a note holds its line while it is read and after, whether or not a
                 note arrives, so neither the note arriving nor its absence changes the band's height. -->
            <!-- A note with a `hint` is a button that opens the reason on hover, focus or tap. It is one line,
                 exactly as tall as the held one, so the note arriving never moves the band; words too long
                 for a narrow column end in an ellipsis, while the button keeps them whole as its name and
                 the reason holds the rest. An invisible 44px target overflows the line for a finger, and
                 the band does not clip it; the focus ring stays around the words. -->
            {#snippet figure(hook: string, label: string, value: number | null, pending: boolean, tone: 'plain' | 'attention' | 'clear' = 'plain', note: string = '', noted: boolean = false, hint: string = '')}
                <div class="flex min-w-0 flex-col gap-1.5 px-5 py-4" data-day-bar-figure={hook}>
                    <dt class="wrap-break-word text-sm text-muted">{label}</dt>
                    <dd class="flex min-w-0 flex-col gap-1">
                        <span
                            class="figure text-3xl {tone === 'attention'
                                ? 'text-status-attention'
                                : 'text-strong'}"
                        >
                            {#if value === null}{@render unmeasured(pending)}{:else}{value}{/if}
                        </span>
                        {#if note && value !== null && hint}
                            <span class="flex h-4 min-w-0 items-center">
                                <BadgeHint
                                    text={hint}
                                    class="relative flex h-4 min-w-0 max-w-full items-center rounded-sm text-left text-xs text-muted focus-visible:ring-offset-2 focus-visible:ring-offset-surface"
                                    data-day-bar-note-hint
                                ><span class="absolute inset-x-0 top-1/2 h-11 -translate-y-1/2" aria-hidden="true"></span><span class="truncate underline decoration-dotted underline-offset-2" data-day-bar-note-words>{note}</span></BadgeHint>
                            </span>
                        {:else if note && value !== null}
                            <span class="min-w-0 wrap-break-word text-xs {tone === 'clear' ? 'text-status-ok' : 'text-muted'}">{note}</span>
                        {:else if noted}
                            <span class="flex h-4 items-center" aria-hidden="true">
                                {#if value === null && pending}
                                    <span class="h-2.5 w-20 max-w-full rounded-sm bg-line animate-pulse motion-reduce:animate-none" data-loading-placeholder></span>
                                {/if}
                            </span>
                        {/if}
                    </dd>
                </div>
            {/snippet}

            {@render figure(
                'visits',
                $_('dashboard.day_bar.visits', { default: 'Visits' }),
                visitCount,
                loading,
                'plain',
                capturesNote,
                true
            )}
            {#if slots.countedBirds}
                {@render figure(
                    'counted-birds',
                    $_('dashboard.day_bar.birds_found', { default: 'Birds found' }),
                    countedBirds,
                    loading,
                    'plain',
                    countedCaptures === null ? '' : $_('dashboard.day_bar.birds_scope_short', { values: { count: countedCaptures }, default: 'from {count, plural, one {# analysed capture} other {# analysed captures}}' }),
                    true,
                    countedCaptures === null ? '' : $_('dashboard.day_bar.birds_scope', { values: { count: countedCaptures }, default: 'From {count, plural, one {# analysed capture} other {# analysed captures}}; birds may be missed' })
                )}
            {/if}
            {@render figure(
                'species',
                $_('dashboard.stats.species'),
                speciesCount,
                loading,
                'plain',
                unknownBirdsNote,
                true,
                unknownBirdsExplanation
            )}
            {@render figure(
                'unresolved',
                $_('dashboard.day_bar.unresolved', { default: 'Unresolved' }),
                unresolvedCount,
                loading,
                (unresolvedCount ?? 0) > 0 || additionalNewSpeciesCount > 0 ? 'attention' : 'clear',
                additionalNewSpeciesCount > 0
                    ? $_('dashboard.day_bar.additional_new_species', {
                          values: { count: additionalNewSpeciesCount },
                          default: 'plus {count, plural, one {# new species to confirm} other {# new species to confirm}}'
                      })
                    : unresolvedCount === 0 && !othersAwaitReview ? $_('dashboard.day_bar.nothing_to_review', { default: 'nothing needs your call' }) : '',
                true
            )}
            {#if slots.audio}
                {@render figure('calls-heard', $_('dashboard.day_bar.calls_heard', { default: 'Calls heard' }), audioCalls, audioLoading)}
                {@render figure(
                    'cross-confirmed',
                    $_('dashboard.day_bar.cross_confirmed', { default: 'Cross-confirmed' }),
                    audioConfirmations,
                    loading,
                    'plain',
                    $_('dashboard.day_bar.seen_and_heard', { default: 'seen and heard' }),
                    true
                )}
            {/if}
        </dl>
    </div>
</div>

<style>
    /* Measured in rem against the figures container itself (not the header, so header popovers
       like CameraStatus are never trapped inside a layout-containment boundary): the same screen
       at a larger text size is a narrower bar, and the figures step down to fewer columns rather
       than clipping their labels. */
    .day-bar-figures-wrap {
        container-type: inline-size;
    }

    .day-bar-figures {
        grid-template-columns: minmax(0, 1fr);
    }

    .day-bar-figures > div + div {
        border-top: 1px solid rgb(var(--line-soft));
    }

    /* Never smaller to fit: keep whole words on normal screens and hyphenate/break only on narrow
       viewports (such as 320px at 200% text) where a single word cannot fit its column. */
    .day-bar-title,
    .day-bar-feed-label {
        overflow-wrap: break-word;
    }

    @media (width < 24rem) {
        .day-bar-title,
        .day-bar-feed-label {
            hyphens: auto;
            overflow-wrap: anywhere;
        }
    }

    @container (width >= 16rem) {
        .day-bar-figures {
            grid-template-columns: repeat(2, minmax(0, 1fr));
        }

        .day-bar-figures > div + div {
            border-top: 0;
        }
    }

    @container (width >= 30rem) {
        .day-bar-figures {
            grid-template-columns: repeat(3, minmax(0, 1fr));
        }
    }

    /* Wide enough for every figure in one ruled row. */
    @container (width >= 56rem) {
        .day-bar-figures {
            grid-template-columns: none;
            grid-auto-columns: minmax(0, 1fr);
            grid-auto-flow: column;
        }

        .day-bar-figures > div + div {
            border-left: 1px solid rgb(var(--line-soft));
        }
    }
</style>
