<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { MeasuredHealthProblem, ServiceConnections } from '../../api/diagnostics';
    import { getFrigateMediaAdvisory, getVideoMediaMissRate } from '../../errors/health';
    import type { HealthTree } from '../../health/health-tree';
    import type { HealthProblem } from '../../utils/connection-health';
    import { formatDateTime } from '../../utils/datetime';
    import { STATUS_SURFACE, STATUS_TONE, statusLabelKey, statusTone } from '../../utils/status-tone';
    import StatusChip from '../ui/StatusChip.svelte';
    import HealthConnections from './HealthConnections.svelte';

    /**
     * Whether YA-WAMF is working, from the reading taken now: the verdict, what is measured wrong
     * and what to do about it, then the two connections. Nothing recorded earlier is listed here;
     * a problem leaves the list as soon as its check passes.
     */
    interface Props {
        freshness: 'reading' | 'read' | 'stale' | 'failed';
        verdict: string;
        overallStatus: string;
        problems: readonly HealthProblem[];
        others: readonly MeasuredHealthProblem[];
        connections: ServiceConnections | null;
        health: HealthTree | null;
        generatedAt: string | null;
        lastReadAt: number | null;
        /** The raw reason the latest read failed, for the technical details only. */
        readError: string;
        refreshing: boolean;
        onrefresh: () => void;
    }

    let { freshness, verdict, overallStatus, problems, others, connections, health, generatedAt, lastReadAt, readError, refreshing, onrefresh }: Props = $props();

    const FRIGATE_MISSING_DOCS_URL =
        'https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/blob/dev/docs/troubleshooting/frigate-event-not-found.md';

    const openCount = $derived(problems.length + others.length);
    const frigateMediaAdvisory = $derived(getFrigateMediaAdvisory(health));
    const videoMediaMissRate = $derived(getVideoMediaMissRate(health));

    function statusLabel(value: string): string {
        const key = statusLabelKey(value);
        return key ? $_(key, { default: value }) : value.trim();
    }

    /** One short item per failed connection: what is wrong, then what to do. */
    function problemItem(problem: HealthProblem): { title: string; next: string } {
        const server = connections ? `${connections.mqtt.server}:${connections.mqtt.port}` : '';
        const url = connections?.frigate.url ?? '';
        switch (problem) {
            case 'mqtt_down':
                return {
                    title: $_('jobs.errors_problem.mqtt_down', { values: { server }, default: 'The MQTT broker at {server} is not connected, so no new visits can be recorded.' }),
                    next: $_('jobs.errors_problem.mqtt_down_next', { default: 'Check its address in Settings → Cameras & connection and that the broker is running.' })
                };
            case 'mqtt_not_configured':
                return {
                    title: $_('jobs.errors_problem.mqtt_not_configured', { default: 'No MQTT broker is set, so no visits can be recorded.' }),
                    next: $_('jobs.errors_problem.mqtt_not_configured_next', { default: 'Add one in Settings → Cameras & connection.' })
                };
            case 'mqtt_stopped':
                return {
                    title: $_('jobs.errors_problem.mqtt_stopped', { default: 'The MQTT service is not running, so no new visits can be recorded.' }),
                    next: $_('jobs.errors_problem.mqtt_stopped_next', { default: 'Restart YA-WAMF to start it again.' })
                };
            case 'frigate_down':
                return {
                    title: $_('jobs.errors_problem.frigate_down', { values: { url }, default: 'Frigate at {url} is not answering, so new visits cannot be saved.' }),
                    next: $_('jobs.errors_problem.frigate_down_next', { default: 'Check its address in Settings → Cameras & connection and that Frigate is running.' })
                };
            case 'model_missing':
                return {
                    title: $_('jobs.errors_problem.model_missing', { default: 'The chosen identification model is not on this install, so no bird can be named.' }),
                    next: $_('jobs.errors_problem.model_missing_next', { default: 'Download it, or choose one that is installed, in Settings → Identifying birds.' })
                };
        }
    }

    function overallSummary(): string {
        const status = overallStatus.toLowerCase();
        if ((status === 'ok' || status === 'healthy') && connections === null) {
            return $_('jobs.errors_summary_connections_unread', { default: 'Nothing inside YA-WAMF reports a fault, but the MQTT broker and Frigate connections could not be read.' });
        }
        if (status === 'ok' || status === 'healthy') return $_('jobs.errors_summary_healthy', { default: 'Everything YA-WAMF checks is working.' });
        if (statusTone(status) === 'unknown') {
            return $_('jobs.errors_summary_unknown', { default: 'This reading did not say whether YA-WAMF is working, so no state is claimed.' });
        }
        if (status === 'degraded') return $_('jobs.errors_summary_degraded', { default: 'Some parts are busy or recovering. YA-WAMF is still working.' });
        return $_('jobs.errors_summary_faults', { default: 'Something is failing and needs your attention. The problems are listed below.' });
    }

    function readAtLine(): string {
        const parsed = generatedAt ? Date.parse(generatedAt) : Number.NaN;
        if (!Number.isFinite(parsed)) return $_('jobs.errors_no_snapshot', { default: 'No health reading yet.' });
        return $_('jobs.errors_read_at', { values: { at: formatDateTime(parsed) }, default: 'Read at {at}' });
    }
</script>

{#snippet technicalDetails(lines: string[])}
    <details class="group mt-1">
        <summary class="flex min-h-11 cursor-pointer items-center gap-1.5 text-xs font-semibold text-ink focus-ring">
            <svg class="h-3.5 w-3.5 shrink-0 transition-transform duration-200 group-open:rotate-90" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="m8 5 5 5-5 5" /></svg>
            {$_('common.technical_details', { default: 'Technical details' })}
        </summary>
        <div class="space-y-1 pb-1 font-mono text-xs wrap-anywhere text-ink">
            {#each lines as line, index (index)}
                <p>{line}</p>
            {/each}
        </div>
    </details>
{/snippet}

<div class="space-y-4" data-health-status data-health-read-state={freshness}>
    <!-- Held at its usual height while the first reading is on its way, so its arrival moves nothing. -->
    <div class="min-h-28 rounded-2xl border px-4 py-4 sm:px-5 {STATUS_SURFACE[statusTone(verdict)]}">
        <div class="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            {#if freshness !== 'reading' && freshness !== 'failed'}
                <span class="inline-flex shrink-0" data-health-status-pill>
                    <StatusChip tone={STATUS_TONE[statusTone(verdict)]} label={statusLabel(verdict)} title={verdict} size="md" />
                </span>
            {/if}
            <h3 class="min-w-0 flex-1 font-display text-lg font-bold text-strong">{$_('jobs.errors_system_status', { default: 'System status' })}</h3>
            <button
                type="button"
                class="btn btn-secondary min-h-11 shrink-0 px-3 py-2 text-xs"
                onclick={onrefresh}
                aria-disabled={refreshing}
                aria-describedby="health-refresh-effect"
                data-health-refresh
            >
                {refreshing ? $_('capture_diagnostics.refreshing', { default: 'Refreshing…' }) : $_('common.refresh', { default: 'Refresh' })}
            </button>
            <span id="health-refresh-effect" class="sr-only">{$_('health.system.refresh_effect', { default: "Reads every part's live state again." })}</span>
        </div>
        <div class="mt-2 min-w-0 wrap-break-word">
            {#if freshness === 'reading'}
                <p class="text-sm text-ink" data-health-reading>{$_('jobs.errors_reading', { default: 'Reading the latest health…' })}</p>
            {:else if freshness === 'failed'}
                <!-- Nothing was measured, so nothing is claimed: no pill and no problem count. -->
                <p class="text-sm font-semibold text-strong" data-health-read-failed>{$_('jobs.errors_read_failed', { default: 'The health reading could not be loaded, so this page claims no state.' })}</p>
                <p class="text-sm text-ink">{$_('jobs.errors_read_failed_next', { default: 'Refresh to try again. If it keeps failing, check that the YA-WAMF backend is running.' })}</p>
                {@render technicalDetails([readError])}
            {:else}
                {#if openCount > 0}
                    <h4 class="mt-1 eyebrow text-ink" data-health-open-heading>
                        {$_('jobs.errors_open_issues_title', { values: { count: openCount }, default: '{count, plural, one {Open issue} other {Open issues}}' })}
                    </h4>
                    <ul class="mt-2 divide-y divide-line-soft" data-health-problems>
                        {#each problems as problem (problem)}
                            {@const text = problemItem(problem)}
                            <li class="py-3 first:pt-0 last:pb-0 wrap-break-word text-sm" data-health-problem={problem}>
                                <p class="max-w-prose font-semibold text-strong">{text.title}</p>
                                <p class="mt-0.5 max-w-prose text-ink">{text.next}</p>
                            </li>
                        {/each}
                        {#each others as problem (problem.id)}
                            {@const commonVideoMiss = problem.id === 'frigate_video_media_misses_high' && videoMediaMissRate !== null}
                            <li class="py-3 first:pt-0 last:pb-0 wrap-break-word text-sm" data-health-measured-problem={problem.id}>
                                <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                                    <StatusChip tone={STATUS_TONE[statusTone(problem.severity)]} label={statusLabel(problem.severity)} title={problem.component} class="shrink-0" />
                                    <p class="min-w-0 flex-1 basis-48 max-w-prose font-semibold text-strong">
                                        {commonVideoMiss ? $_('jobs.diagnostic_words.clip_unavailable.title', { default: problem.title }) : problem.title}
                                    </p>
                                </div>
                                {#if commonVideoMiss && videoMediaMissRate}
                                    <p class="mt-0.5 max-w-prose text-ink">
                                        {$_('jobs.diagnostic_words.clip_unavailable.next_common', {
                                            values: { misses: videoMediaMissRate.misses, attempts: videoMediaMissRate.attempts, percent: videoMediaMissRate.percent },
                                            default: '{misses} of the last {attempts} automatic video runs ({percent}%) had no event or clip in Frigate. The captures are still kept from their snapshots. Check that recordings are enabled for the camera in Frigate and kept long enough for video analysis to reach them.'
                                        })}
                                    </p>
                                    <a
                                        href={`${FRIGATE_MISSING_DOCS_URL}#when-health-calls-it-an-open-issue`}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        class="-mx-1.5 mt-1.5 inline-flex min-h-6 items-center rounded px-1.5 text-xs font-bold text-strong underline underline-offset-2 hover:no-underline focus-ring"
                                    >
                                        {$_('jobs.frigate_media_advisory_link', { default: 'How to reduce this →' })}
                                    </a>
                                {:else}
                                    <p class="mt-0.5 max-w-prose text-ink">{problem.summary}</p>
                                    {#if problem.action_hint}
                                        <p class="mt-0.5 max-w-prose text-ink" data-health-problem-action>
                                            {$_('health.system.what_to_do', { values: { action: problem.action_hint }, default: 'What to do: {action}' })}
                                        </p>
                                    {/if}
                                {/if}
                            </li>
                        {/each}
                    </ul>
                    <p class="mt-2 max-w-prose text-xs text-ink">{$_('health.system.measured_note', { default: 'Each problem is listed only while it is measured now, and clears by itself once its check passes.' })}</p>
                {:else}
                    <p class="max-w-prose text-sm text-ink">{overallSummary()}</p>
                {/if}
                {#if freshness === 'stale' && lastReadAt}
                    <p class="mt-2 text-sm font-semibold text-strong" data-health-stale>
                        {$_('jobs.errors_read_stale', { values: { at: formatDateTime(lastReadAt) }, default: 'The latest refresh failed, so this is the reading from {at}. Refresh to try again.' })}
                    </p>
                    {@render technicalDetails([readError])}
                {/if}
                <!-- Two lines on a phone, where the dated reading wraps; held so its arrival moves nothing. -->
                <p class="mt-2 min-h-8 text-xs text-ink sm:min-h-4">{readAtLine()}</p>
            {/if}
        </div>
    </div>
    {#if frigateMediaAdvisory.elevated}
        <div class="rounded-2xl border border-status-attention-line bg-status-attention-soft p-4 text-status-attention">
            <div class="flex items-start gap-3">
                <div class="mt-0.5 shrink-0">
                    <svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z" />
                    </svg>
                </div>
                <div class="min-w-0 flex-1">
                    <h4 class="eyebrow text-inherit">{$_('jobs.frigate_media_advisory_title', { default: 'Frigate often has no snapshot for an event' })}</h4>
                    <p class="mt-1 max-w-prose text-sm font-semibold">{$_('jobs.frigate_media_advisory_body', { values: { percent: Math.round(frigateMediaAdvisory.rate * 100), dropped: frigateMediaAdvisory.dropped.toLocaleString(), started: frigateMediaAdvisory.started.toLocaleString() }, default: '{percent}% of recent Frigate events ({dropped} of {started}) were dropped because Frigate had no snapshot, thumbnail or recording for them. This usually means birds tracked too briefly for Frigate to keep, or recordings kept for too short a time.' })}</p>
                    <a href={FRIGATE_MISSING_DOCS_URL} target="_blank" rel="noopener noreferrer" class="mt-2 inline-block text-xs font-bold underline underline-offset-2 hover:no-underline">
                        {$_('jobs.frigate_media_advisory_link', { default: 'How to reduce this →' })}
                    </a>
                </div>
            </div>
        </div>
    {/if}
    {#if freshness !== 'reading'}
        <HealthConnections {connections} {health} />
    {/if}
</div>
