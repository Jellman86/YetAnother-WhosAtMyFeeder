<script lang="ts">
    import { untrack } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchVisits } from '../../api/visits';
    import { asNumber, type HealthTree } from '../../health/health-tree';
    import { getErrorMessage } from '../../utils/error-handling';
    import { buildHealthTimeline, hiddenEventCount, instanceWindowMs, representedEventCount } from '../../utils/health-timeline';
    import { logger } from '../../utils/logger';
    import { recentFaultDetections, recentFilteredDetections, recentHeldBackDetections } from '../../utils/pipeline-health';
    import { fromServerVisit } from '../../utils/visit-grouping';
    import HealthActivityTimeline from '../HealthActivityTimeline.svelte';
    import Disclosure from '../ui/Disclosure.svelte';
    import Panel from '../ui/Panel.svelte';
    import StateBlock from '../ui/StateBlock.svelte';

    /**
     * What happened since this instance started: kept visits beside the frames that were filtered,
     * the work skipped on purpose and the events that failed before anything was saved, which have
     * no capture log of their own. It is folded away, and the visits are read only once it is open.
     */
    interface Props {
        health: HealthTree | null;
        /** When the health reading was taken; a newer one reads the visits again while this is open. */
        generatedAt: string | null;
        onselect: (eventId: string) => void;
    }

    let { health, generatedAt, onselect }: Props = $props();

    /** Bounds the visit read, body included, so a stalled answer never holds the section. */
    const VISITS_TIMEOUT_MS = 15_000;

    let open = $state(false);
    let visits = $state.raw<ReturnType<typeof fromServerVisit>[]>([]);
    let visitsRead = $state<'idle' | 'reading' | 'read' | 'failed'>('idle');

    const startedAt = $derived(typeof health?.startup_started_at === 'string' ? health.startup_started_at : null);
    const instanceWindow = $derived(instanceWindowMs(startedAt));
    const rows = $derived(
        buildHealthTimeline({
            visits,
            filtered: recentFilteredDetections(health?.event_pipeline, 25),
            faults: recentFaultDetections(health?.event_pipeline, 25),
            heldBack: recentHeldBackDetections(health?.event_pipeline, 25),
            limit: 25
        })
    );
    const hidden = $derived(hiddenEventCount(asNumber(health?.event_pipeline?.started_events), representedEventCount(rows)));

    // The visit read is the network, outside Svelte: it follows the open section and the reading's
    // time, and a newer read cancels the one in flight.
    $effect(() => {
        if (!open || !startedAt) return;
        void generatedAt;
        const controller = new AbortController();
        untrack(() => readVisits(startedAt, controller.signal));
        return () => controller.abort();
    });

    function readVisits(started: string, signal: AbortSignal): void {
        const window = { startTime: started, endTime: new Date().toISOString() };
        visitsRead = 'reading';
        fetchVisits({ ...window, limit: 25, requestKey: 'health:visits', timeoutMs: VISITS_TIMEOUT_MS, signal }).then(
            (result) => {
                if (signal.aborted) return;
                visits = result.visits.map((visit) => fromServerVisit(visit, window));
                visitsRead = 'read';
            },
            (error: unknown) => {
                if (signal.aborted) return;
                logger.warn('health_visits_unread', { message: getErrorMessage(error) });
                visitsRead = 'failed';
            }
        );
    }

    function startedAgoText(): string {
        if (instanceWindow === null) return $_('common.unknown', { default: 'unknown' });
        const minutes = Math.floor(instanceWindow / 60000);
        if (minutes < 60) return $_('about.instance.uptime_minutes', { values: { count: minutes }, default: '{count} min' });
        return $_('about.instance.uptime_hours', { values: { count: Math.floor(minutes / 60) }, default: '{count} h' });
    }
</script>

<Panel
    title={$_('jobs.errors_activity_title', { default: 'What happened' })}
    description={$_('jobs.errors_activity_subtitle', { default: 'Recorded visits, filtered events, work skipped on purpose and faults, in the order they happened' })}
    data-health-timeline
>
    <Disclosure
        class="mt-3"
        label={$_('health.activity.show', { default: 'Show what happened since this instance started' })}
        note={instanceWindow === null ? undefined : startedAgoText()}
        ontoggle={(next) => (open = next)}
        data-health-activity
    >
        {#if !health}
            <StateBlock state="not-measured" cause={$_('jobs.errors_activity_unread', { default: 'Activity cannot be shown until a health reading has loaded.' })} />
        {:else if instanceWindow === null}
            <StateBlock compact state="not-measured" cause={$_('jobs.errors_activity_no_window', { default: 'This instance has not reported when it started, so activity cannot be placed in a window yet.' })} />
        {:else}
            {#if visitsRead === 'failed'}
                <p class="mb-2 text-sm font-semibold text-strong" data-health-activity-visits-failed>
                    {$_('health.activity.visits_failed', { default: 'The recorded visits could not be read, so only filtered and skipped events are shown. Refresh to try again.' })}
                </p>
            {/if}
            <HealthActivityTimeline
                {rows}
                emptyMessage={$_('jobs.errors_activity_empty', {
                    values: { started: startedAgoText() },
                    default: 'No visits, filtered events, work skipped on purpose or faults have been reported since this instance started {started} ago.'
                })}
                hiddenCount={hidden}
                hiddenLabel={$_('jobs.errors_activity_earlier', {
                    values: { count: hidden },
                    default: '{count, plural, one {# earlier event in this window} other {# earlier events in this window}}'
                })}
                loading={visitsRead === 'reading' && rows.length === 0}
                onselect={(detection) => onselect(detection.frigate_event)}
            />
        {/if}
    </Disclosure>
</Panel>
