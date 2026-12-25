<script lang="ts">
    import { onMount, untrack } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchRecentCaptureDiagnostics, type RecentCaptureDiagnostic } from '../../api/diagnostics';
    import {
        CAPTURE_OUTCOME_WORDS,
        captureListQueryKind,
        effectiveCaptureFilter,
        traceReading,
        type CaptureFilter
    } from '../../health/health-page';
    import { authStore } from '../../stores/auth.svelte';
    import { detectionsStore } from '../../stores/detections.svelte';
    import { gardenHistory } from '../../stores/garden_history.svelte';
    import { settingsStore } from '../../stores/settings.svelte';
    import { formatDateTime } from '../../utils/datetime';
    import { getErrorMessage } from '../../utils/error-handling';
    import { logger } from '../../utils/logger';
    import { INITIAL_READ, readFreshness, settleRead, type ReadSettled } from '../../utils/read-freshness';
    import { loadCaptureDiagnosticModal } from '../lazy-dialogs';
    import LazyModal from '../LazyModal.svelte';
    import Panel from '../ui/Panel.svelte';
    import Segmented from '../ui/Segmented.svelte';
    import Separator from '../Separator.svelte';
    import StateBlock from '../ui/StateBlock.svelte';
    import StatusChip from '../ui/StatusChip.svelte';

    /**
     * The newest bird and Garden captures, each with how its handling is known and whether a step
     * went wrong. A row opens the capture's own diagnostic log. The list is read when Health opens,
     * when the owner asks, and shortly after a new bird or Garden capture arrives.
     */
    const LIMIT = 25;
    /** New captures often arrive in a burst; one read covers the burst. */
    const LIVE_REFRESH_DELAY_MS = 1_500;

    let filter = $state<CaptureFilter>('all');
    let items = $state.raw<RecentCaptureDiagnostic[] | null>(null);
    let settled = $state<ReadSettled>(INITIAL_READ);
    let reading = $state(false);
    let opened = $state<{ kind: RecentCaptureDiagnostic['capture_kind']; captureId: string } | null>(null);
    let controller: AbortController | null = null;
    let token = 0;

    const gardenEnabled = $derived(settingsStore.settings?.beta_garden_animals ?? authStore.gardenAnimalsEnabled);
    const activeFilter = $derived(effectiveCaptureFilter(filter, gardenEnabled));
    const freshness = $derived(readFreshness(items !== null, settled));
    const filterLabelId = $props.id();

    /** Reads the list for the chosen filter now, cancelling a read still on its way. */
    export function refresh(): void {
        controller?.abort();
        const current = new AbortController();
        controller = current;
        const mine = ++token;
        const kind = captureListQueryKind(filter, gardenEnabled);
        reading = true;
        fetchRecentCaptureDiagnostics({ limit: LIMIT, kind, signal: current.signal })
            .then(
                (answer) => {
                    if (current.signal.aborted) return;
                    items = answer.items;
                    settled = settleRead(settled, mine, { ok: true, at: Date.now() });
                },
                (error: unknown) => {
                    if (current.signal.aborted) return;
                    logger.warn('recent_capture_diagnostics_unread', { message: getErrorMessage(error) });
                    settled = settleRead(settled, mine, { ok: false, error: getErrorMessage(error) });
                }
            )
            .finally(() => {
                if (controller === current) {
                    controller = null;
                    reading = false;
                }
            });
    }

    function choose(next: CaptureFilter): void {
        if (next === filter) return;
        filter = next;
        // Rows of another kind are not shown under a filter that excludes them, even for a moment.
        items = null;
        settled = { ...INITIAL_READ, token: settled.token };
        refresh();
    }

    onMount(() => {
        refresh();
        return () => controller?.abort();
    });

    // A new bird or Garden capture changes the list; the stores count those changes, and the read
    // is the network outside Svelte, so this follows the counts rather than deriving anything.
    let lastGardenEnabled = untrack(() => gardenEnabled);
    let lastMutationChanges = untrack(
        () => `${detectionsStore.mutationVersion}:${gardenEnabled ? gardenHistory.version : 0}`
    );

    $effect(() => {
        const current = gardenEnabled;
        if (current === lastGardenEnabled) return;
        lastGardenEnabled = current;
        if (!current && filter === 'garden') {
            // Reset so re-enabling Garden later opens on All instead of jumping straight back to Garden.
            filter = 'all';
        }
        lastMutationChanges = untrack(
            () => `${detectionsStore.mutationVersion}:${current ? gardenHistory.version : 0}`
        );
        items = null;
        settled = { ...INITIAL_READ, token: settled.token };
        untrack(refresh);
    });

    $effect(() => {
        const changes = `${detectionsStore.mutationVersion}:${gardenEnabled ? gardenHistory.version : 0}`;
        if (changes === lastMutationChanges) return;
        lastMutationChanges = changes;
        const timer = setTimeout(() => untrack(refresh), LIVE_REFRESH_DELAY_MS);
        return () => clearTimeout(timer);
    });

    function outcomeWords(outcome: string): string {
        const words = Object.hasOwn(CAPTURE_OUTCOME_WORDS, outcome) ? CAPTURE_OUTCOME_WORDS[outcome] : undefined;
        return words ? $_(words[0], { default: words[1] }) : outcome;
    }

    function observed(value: string): string {
        const parsed = Date.parse(value);
        return Number.isFinite(parsed) ? formatDateTime(parsed) : $_('common.unknown', { default: 'unknown' });
    }

    function nameOf(item: RecentCaptureDiagnostic): string {
        return item.display_name?.trim() || $_('health.captures.unnamed', { default: 'Not named' });
    }

    function kindWords(kind: RecentCaptureDiagnostic['capture_kind']): string {
        return kind === 'bird' ? $_('health.captures.kind.bird', { default: 'Bird' }) : $_('health.captures.kind.garden', { default: 'Garden' });
    }

    function emptyCause(): string {
        if (activeFilter === 'bird') return $_('health.captures.empty.bird', { default: 'No bird captures yet. Each new one is listed here with its log.' });
        if (activeFilter === 'garden') return $_('health.captures.empty.garden', { default: 'No Garden captures yet. Each new one is listed here with its log.' });
        return $_('health.captures.empty.all', { default: 'No captures yet. Each new bird or Garden capture is listed here with its log.' });
    }

    /** Escape closes the log alone, before the page or anything under it hears it. */
    function closeOnEscape(event: KeyboardEvent): void {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        event.stopPropagation();
        opened = null;
    }

    $effect(() => {
        if (!opened) return;
        window.addEventListener('keydown', closeOnEscape, true);
        return () => window.removeEventListener('keydown', closeOnEscape, true);
    });
</script>

<Panel
    title={$_('health.captures.title', { default: 'Recent capture logs' })}
    description={$_('health.captures.description', { default: 'How each of the newest captures was handled. Open one to read its log.' })}
    data-health-recent-captures
>
    {#snippet actions()}
        <button
            type="button"
            class="btn btn-secondary min-h-11 px-3 py-2 text-xs"
            onclick={() => { if (!reading) refresh(); }}
            aria-disabled={reading}
            data-health-captures-refresh
        >
            {reading ? $_('capture_diagnostics.refreshing', { default: 'Refreshing…' }) : $_('common.refresh', { default: 'Refresh' })}
        </button>
    {/snippet}

    {#if gardenEnabled}
        <div class="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2">
            <span id={filterLabelId} class="text-xs font-semibold text-ink">{$_('health.captures.filter_label', { default: 'Captures shown' })}</span>
            <Segmented
                value={filter}
                labelledBy={filterLabelId}
                width="content"
                size="sm"
                options={[
                    { value: 'all', label: $_('health.captures.filter.all', { default: 'All' }) },
                    { value: 'bird', label: $_('health.captures.filter.bird', { default: 'Birds' }) },
                    { value: 'garden', label: $_('health.captures.filter.garden', { default: 'Garden' }) }
                ]}
                onchange={choose}
                optionAttribute="data-health-captures-filter"
            />
        </div>
    {/if}

    {#if freshness === 'reading'}
        <StateBlock class="mt-4" state="loading" cause={$_('health.captures.loading', { default: 'Reading the newest captures…' })} />
    {:else if freshness === 'failed'}
        <StateBlock
            class="mt-4"
            state="failed"
            cause={$_('health.captures.failed', { default: 'The capture list could not be read. Check the connection, then try again.' })}
            action={{ label: $_('common.retry', { default: 'Retry' }), onclick: refresh, busy: reading }}
            data-health-captures-failed
        />
    {:else if items}
        {#if freshness === 'stale' && settled.readAt}
            <StateBlock
                class="mt-4"
                compact
                state="stale"
                cause={$_('health.captures.stale', { values: { at: formatDateTime(settled.readAt) }, default: 'The latest refresh failed, so this is the list read at {at}.' })}
                action={{ label: $_('common.retry', { default: 'Retry' }), onclick: refresh, busy: reading }}
            />
        {/if}
        {#if items.length === 0}
            <StateBlock class="mt-4" state="empty" cause={emptyCause()} data-health-captures-empty />
        {:else}
            <ul class="mt-3 divide-y divide-line-soft" data-health-captures-list>
                {#each items as item (`${item.capture_kind}:${item.capture_id}`)}
                    {@const trace = traceReading(item)}
                    <li data-health-capture={item.capture_kind} data-health-capture-id={item.capture_id}>
                        <button
                            type="button"
                            class="focus-ring flex min-h-11 w-full flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg px-2 py-2.5 text-left hover:bg-surface-raised"
                            aria-haspopup="dialog"
                            onclick={() => (opened = { kind: item.capture_kind, captureId: item.capture_id })}
                            data-health-capture-open
                        >
                            <!-- The row's own words are its name, so a spoken command matches what is seen. -->
                            <span class="sr-only">{$_('capture_diagnostics.open', { default: 'Open the diagnostic log' })}:</span>
                            <StatusChip tone="neutral" label={kindWords(item.capture_kind)} class="shrink-0" data-health-capture-kind={item.capture_kind} />
                            <span class="min-w-0 flex-1 basis-48">
                                <span class="block wrap-break-word text-sm font-semibold text-strong">{nameOf(item)}</span>
                                <span class="block wrap-break-word text-xs text-ink">
                                    {item.camera} <Separator /> {outcomeWords(item.outcome)} <Separator /> <span class="tabular-nums">{observed(item.observed_at)}</span>
                                </span>
                            </span>
                            <span class="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
                                {#if item.has_issues}
                                    <StatusChip tone="attention" label={$_('health.captures.has_issues', { default: 'A step failed or fell back' })} data-health-capture-issue />
                                {/if}
                                <span class="min-w-0 wrap-break-word text-xs tabular-nums text-ink" data-health-capture-trace={trace.kind}>
                                    {trace.kind === 'recorded'
                                        ? $_('health.captures.steps_recorded', { values: { count: trace.steps }, default: '{count, plural, one {# step recorded} other {# steps recorded}}' })
                                        : $_('health.captures.reconstructed', { default: 'Reconstructed from what was saved' })}
                                </span>
                            </span>
                        </button>
                    </li>
                {/each}
            </ul>
        {/if}
    {/if}
</Panel>

{#if opened}
    {@const target = opened}
    <LazyModal loader={loadCaptureDiagnosticModal} onclose={() => (opened = null)}>
        {#snippet children(CaptureDiagnosticModal)}
            <CaptureDiagnosticModal kind={target.kind} captureId={target.captureId} onclose={() => (opened = null)} />
        {/snippet}
    </LazyModal>
{/if}
