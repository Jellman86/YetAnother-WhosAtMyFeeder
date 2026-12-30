<script lang="ts">
    import { _ } from 'svelte-i18n';
    import { getVideoClassifierCardState } from '../../errors/health';
    import { asNumber, asText, startupWarnings, type HealthTree } from '../../health/health-tree';
    import type { ServiceConnections } from '../../api/diagnostics';
    import { pipelineCardStatus } from '../../utils/connection-health';
    import { formatDateTime } from '../../utils/datetime';
    import { diagnosticWordsKey } from '../../utils/diagnostic-words';
    import {
        degradingFaultDropCount,
        eventPipelineVerdict,
        faultDropCount,
        filteredDropCount,
        filteredDropReasons,
        heldBackDropReasons,
        keyedPipelineDetections,
        recentFilteredDetections
    } from '../../utils/pipeline-health';
    import { STATUS_TONE, statusLabelKey, statusTone } from '../../utils/status-tone';
    import StateBlock from '../ui/StateBlock.svelte';
    import StatusChip from '../ui/StatusChip.svelte';

    /**
     * What each part inside YA-WAMF is doing, under the verdict: one ruled list on the card's own
     * surface. Each row is told apart by its heading and says its state in a worded chip; nothing
     * is tinted and no text is dimmed.
     */
    interface Props {
        health: HealthTree | null;
        connections: ServiceConnections | null;
        /** The pushed overall state, so the pipeline row agrees with the verdict above it. */
        overallStatus: string;
    }

    let { health, connections, overallStatus }: Props = $props();

    const videoCard = $derived(getVideoClassifierCardState(health));
    const heldBackReasons = $derived(heldBackDropReasons(health?.event_pipeline));
    const warnings = $derived(startupWarnings(health));

    const GENERIC_DIAGNOSTIC_TITLE = 'A processing step failed in a way YA-WAMF does not recognise.';

    function diagnosticWords(reasonCode: string | null | undefined): { title: string; next: string | null } {
        const key = diagnosticWordsKey(reasonCode);
        const title = $_(`jobs.diagnostic_words.${key}.title`, { default: '' })
            || $_('jobs.diagnostic_words.generic.title', { default: GENERIC_DIAGNOSTIC_TITLE });
        const next = $_(`jobs.diagnostic_words.${key}.next`, { default: '' });
        return { title, next: next || null };
    }

    /** A reported status in words, in sentence case; a word we do not know is shown as sent. */
    function statusLabel(value: string): string {
        const key = statusLabelKey(value);
        return key ? $_(key, { default: value }) : value.trim();
    }

    function at(value: string | null | undefined): string {
        const parsed = value ? Date.parse(value) : Number.NaN;
        return Number.isFinite(parsed) ? formatDateTime(parsed) : $_('common.unknown', { default: 'unknown' });
    }

    function eventPipelineStatus(): string {
        return pipelineCardStatus(eventPipelineVerdict(health?.event_pipeline, overallStatus), connections);
    }

    function eventPipelineSummary(): string {
        const pipeline = health?.event_pipeline ?? {};
        const criticalFailures = asNumber(pipeline.critical_failures);
        const faults = faultDropCount(pipeline);
        if (eventPipelineStatus() === 'unknown') {
            return $_('jobs.errors_pipeline_unmeasured', { default: 'Nothing can arrive while the MQTT broker is not connected, so these counts do not show whether processing works.' });
        }
        if (pipeline.critical_failure_active === true) return $_('jobs.errors_pipeline_critical', { values: { count: criticalFailures }, default: '{count, plural, one {# critical failure recorded.} other {# critical failures recorded.}}' });
        if (criticalFailures > 0) return $_('jobs.errors_pipeline_historical', { values: { count: criticalFailures }, default: '{count, plural, one {# earlier failure recorded; processing has since recovered.} other {# earlier failures recorded; processing has since recovered.}}' });
        const degradingFaults = degradingFaultDropCount(pipeline);
        // A rare snapshot miss is not counted as a fault here; Dropped still counts it.
        if (degradingFaults > 0) return $_('jobs.errors_pipeline_dropped', { values: { count: degradingFaults }, default: '{count, plural, one {# Frigate event was dropped by a fault.} other {# Frigate events were dropped by a fault.}}' });
        // What is left are snapshot misses rare enough to be ordinary, said as such rather than as a fault.
        if (faults > 0) return $_('jobs.errors_pipeline_snapshot_misses', { values: { count: faults }, default: '{count, plural, one {# Frigate event was dropped because Frigate had no snapshot for it. This is often normal for birds that fly past briefly.} other {# Frigate events were dropped because Frigate had no snapshot for them. This is often normal for birds that fly past briefly.}}' });
        if (asNumber(pipeline.started_events) === 0) return $_('jobs.errors_pipeline_idle', { default: 'Nothing has arrived from Frigate since this instance started.' });
        return $_('jobs.errors_pipeline_ok', { default: 'What Frigate sends is being processed normally.' });
    }

    // Filtering is reported on its own, away from the verdict: it is useful to see how much the
    // confidence floor is rejecting, but it is not a fault.
    function filteredSummary(): string {
        const count = filteredDropCount(health?.event_pipeline);
        if (count === 0) return $_('jobs.errors_filtered_none', { default: 'Nothing has been filtered out yet.' });
        return $_('jobs.errors_filtered_summary', {
            values: { count },
            default: '{count, plural, one {# Frigate event did not pass your identification settings.} other {# Frigate events did not pass your identification settings.}} This is the filter working, not a fault.'
        });
    }

    function filteredReasonLabel(reason: string): string {
        return $_(`jobs.errors_drop_reason.${reason}`, { default: reason });
    }

    function liveStatus(): string {
        const live = health?.ml?.live_image ?? {};
        return asText(live.pressure_level || live.status, 'unknown');
    }

    function liveSummary(): string {
        const live = health?.ml?.live_image ?? {};
        const queued = asNumber(live.queued);
        const running = asNumber(live.in_flight).toLocaleString();
        const maxConcurrent = asNumber(live.max_concurrent).toLocaleString();
        if (live.recovery_active) {
            return $_('jobs.errors_live_class_recovering', { values: { running, maxConcurrent }, default: 'Naming is recovering: {running} of {maxConcurrent} running.' });
        }
        if (queued > 0) {
            return $_('jobs.errors_live_class_queued', { values: { queued: queued.toLocaleString(), running, maxConcurrent }, default: '{queued} waiting to be named, behind {running} of {maxConcurrent} running.' });
        }
        return $_('jobs.errors_live_class_ok', { default: 'Nothing is waiting to be named.' });
    }

    function videoSummary(): string {
        if (videoCard.paused) {
            return videoCard.pausedUntil
                ? $_('jobs.errors_video_paused_until', { values: { at: at(videoCard.pausedUntil), count: videoCard.failureCount }, default: 'Video analysis is paused until {at}, after {count, plural, one {# failure} other {# failures}} in a row.' })
                : $_('jobs.errors_video_paused', { values: { count: videoCard.failureCount }, default: 'Video analysis is paused after {count, plural, one {# failure} other {# failures}} in a row.' });
        }
        return $_('jobs.errors_video_not_paused', { values: { queued: videoCard.pending.toLocaleString(), running: videoCard.active.toLocaleString() }, default: 'Video analysis is not paused: {queued} waiting, {running} running.' });
    }

    const VIDEO_SETTLED_REASON_DEFAULTS: Record<string, string> = {
        auto_video_off: 'Automatic video analysis turned off',
        auto_video_backlog_expired: 'Waited longer than 24 hours',
        stale_timeout: 'Stopped making progress'
    };

    function videoSettledReasonLabel(reason: string): string {
        const fallback = VIDEO_SETTLED_REASON_DEFAULTS[reason];
        if (fallback) return $_(`jobs.errors_video_settled_reason.${reason}`, { default: fallback });
        return $_('jobs.errors_video_settled_reason.other', { default: 'Cleared automatically' });
    }

    function backgroundStatus(): string {
        const background = health?.ml?.background_image ?? {};
        if (background.background_throttled) return 'degraded';
        return asText(background.status, 'unknown');
    }

    function backgroundSummary(): string {
        const background = health?.ml?.background_image ?? {};
        if (background.background_throttled) {
            return $_('jobs.errors_background_throttled', { values: { queued: asNumber(background.queued).toLocaleString() }, default: 'Background work is held back, with {queued} waiting, so new visits are named first.' });
        }
        return $_('jobs.errors_background_plain', { values: { queued: asNumber(background.queued).toLocaleString(), running: asNumber(background.in_flight).toLocaleString() }, default: 'Background work: {queued} waiting, {running} running.' });
    }

    function dispatcherStatus(): string {
        if (asNumber(health?.notification_dispatcher?.dropped_jobs) > 0) return 'error';
        if (asNumber(health?.db_pool?.acquire_wait_max_ms) >= 5000) return 'warning';
        return 'ok';
    }

    function dispatcherSummary(): string {
        const droppedJobs = asNumber(health?.notification_dispatcher?.dropped_jobs);
        const dbWait = asNumber(health?.db_pool?.acquire_wait_max_ms);
        if (droppedJobs > 0) {
            return $_('jobs.errors_dispatcher_dropped', { values: { count: droppedJobs }, default: '{count, plural, one {# notification was not sent because too many were waiting.} other {# notifications were not sent because too many were waiting.}}' });
        }
        if (dbWait >= 5000) {
            return $_('jobs.errors_dispatcher_db_wait', { values: { ms: dbWait.toLocaleString() }, default: 'The longest wait for the database was {ms} ms.' });
        }
        return $_('jobs.errors_dispatcher_ok', { default: 'Notifications are being sent and the database is answering.' });
    }

    function startupSummary(): string {
        if (warnings.length === 0) return $_('jobs.errors_startup_ok', { default: 'YA-WAMF started without warnings.' });
        const phase = asText(warnings[0]?.phase, $_('jobs.errors_unknown_phase', { default: 'Unknown step' }));
        return $_('jobs.errors_startup_summary', { values: { count: warnings.length, phase }, default: '{count, plural, one {# start-up warning recorded.} other {# start-up warnings recorded.}} Latest step: {phase}.' });
    }

    function namingStatus(): string {
        const verdicts = Object.values(health?.ml?.models ?? {}).map((model) => model?.labels?.verdict);
        // A label file that no longer matches what was published names every capture from it
        // wrongly, so it outranks anything else here.
        if (verdicts.includes('changed')) return 'critical';
        if (verdicts.includes('missing')) return 'degraded';
        return health?.naming?.species_reference?.available ? 'ok' : 'unknown';
    }

    function namingSummary(): string {
        const changed = Object.entries(health?.ml?.models ?? {})
            .filter(([, model]) => model?.labels?.verdict === 'changed')
            .map(([name]) => name);
        if (changed.length > 0) {
            return $_('jobs.errors_naming_labels_changed', {
                values: { models: changed.join(', ') },
                default: 'The label file for {models} does not match the checksum it was published with. Species names taken from it are not trustworthy.'
            });
        }
        if (!health?.naming?.species_reference?.available) {
            return $_('jobs.errors_naming_no_reference', { default: 'No bundled species reference, so names come from the network only.' });
        }
        return $_('jobs.errors_naming_ok', {
            values: { count: asNumber(health?.naming?.species_reference?.taxon_count) },
            default: '{count, plural, one {# species can be named without the network.} other {# species can be named without the network.}}'
        });
    }

    function namingLocales(): string {
        const names = Object.keys(health?.naming?.localized_names?.locales ?? {});
        return names.length === 0 ? $_('jobs.errors_naming_no_locales', { default: 'English only' }) : names.sort().join(', ');
    }

    function catalogSpecies(): string {
        const catalog = health?.naming?.species_catalog;
        return catalog?.available ? asNumber(catalog.species_count).toLocaleString() : $_('common.unknown', { default: 'unknown' });
    }

    // The catalogue redistributes work under CC BY terms. Attribution the owner is never shown is
    // not attribution, so the citation is rendered as the source gave it rather than summarised.
    function catalogSources(): Array<{ heading: string; citation: string }> {
        const sources = health?.naming?.species_catalog?.active_release?.sources ?? [];
        return sources
            .filter((source) => Boolean(source?.id))
            .map((source) => {
                const version = String(source.version ?? '').trim();
                const licence = String(source.licence ?? '').trim();
                const heading = [String(source.id).trim(), version].filter(Boolean).join(' ');
                return { heading: licence ? `${heading} (${licence})` : heading, citation: String(source.citation ?? '').trim() };
            });
    }

    function catalogSummary(): string | null {
        const catalog = health?.naming?.species_catalog;
        if (!catalog?.available) {
            return $_('jobs.errors_naming_catalog_missing', { default: 'No species catalogue is available. Supported models cannot classify until the catalogue is restored or refreshed; custom models still use their label files.' });
        }
        if (asNumber(catalog.species_count) === 0) {
            return $_('jobs.errors_naming_catalog_empty', { default: 'The species catalogue is empty. Supported models cannot classify until a catalogue release is imported; custom models still use their label files.' });
        }
        const artifacts = catalog.artifacts ?? [];
        const unresolved = artifacts.reduce((total, artifact) => total + asNumber(artifact?.unresolved_outputs), 0);
        if (unresolved > 0) {
            return $_('jobs.errors_naming_catalog_gaps', { values: { unresolved: unresolved.toLocaleString() }, default: '{unresolved} model output classes have no catalogue identity yet and keep their original label text.' });
        }
        if (artifacts.length > 0) return $_('jobs.errors_naming_catalog_ok', { default: 'Every mapped model output resolves to a catalogue identity.' });
        return null;
    }
</script>

{#snippet subsystemHead(title: string, chip: string, tone: string, rawStatus: string)}
    <div class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h4 class="text-sm font-bold text-strong">{title}</h4>
        <!-- The state in words; the tone and its icon only repeat it. -->
        <StatusChip tone={STATUS_TONE[statusTone(tone)]} label={chip} title={rawStatus} class="shrink-0" />
    </div>
{/snippet}

{#snippet metricList(metrics: Array<{ label: string; value: string }>)}
    <dl class="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-4">
        {#each metrics as metric (metric.label)}
            <div class="min-w-0">
                <dt class="wrap-break-word text-muted">{metric.label}</dt>
                <dd class="wrap-break-word font-semibold tabular-nums text-strong">{metric.value}</dd>
            </div>
        {/each}
    </dl>
{/snippet}

<details class="border-t border-line-soft pt-4" data-subsystem-detail>
    <summary class="group flex min-h-11 cursor-pointer items-center justify-between gap-3 py-2 eyebrow focus-ring">
        <span>{$_('jobs.errors_subsystems_title', { default: 'Detail by part' })}</span>
        <svg class="h-4 w-4 shrink-0 text-muted transition-transform duration-200 group-open:rotate-180" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9" /></svg>
    </summary>
    {#if !health}
        <StateBlock class="mt-2" state="not-measured" cause={$_('jobs.errors_subsystems_unread', { default: 'Nothing to show until a health reading has loaded.' })} />
    {:else}
        <ul class="mt-2 divide-y divide-line-soft" data-health-subsystems>
            <li class="py-4" data-health-subsystem="pipeline">
                {@render subsystemHead($_('jobs.pipeline_title', { default: 'Pipeline' }), statusLabel(eventPipelineStatus()), eventPipelineStatus(), eventPipelineStatus())}
                <p class="mt-1 text-sm text-ink">{eventPipelineSummary()}</p>
                {@render metricList([
                    { label: $_('jobs.errors_metric_started', { default: 'Started' }), value: asNumber(health.event_pipeline?.started_events).toLocaleString() },
                    { label: $_('jobs.errors_metric_completed', { default: 'Completed' }), value: asNumber(health.event_pipeline?.completed_events).toLocaleString() },
                    { label: $_('jobs.errors_metric_dropped', { default: 'Dropped' }), value: asNumber(health.event_pipeline?.dropped_events).toLocaleString() },
                    { label: $_('jobs.errors_metric_critical', { default: 'Critical' }), value: asNumber(health.event_pipeline?.critical_failures).toLocaleString() }
                ])}
                {#if heldBackReasons.length > 0}
                    <p class="mt-3 text-xs font-bold text-ink">{$_('jobs.errors_activity_held_back', { default: 'Skipped on purpose' })}</p>
                    <dl class="mt-1 grid grid-cols-1 gap-2 text-xs sm:max-w-md" data-health-held-back>
                        {#each heldBackReasons as entry (entry.reason)}
                            {@const words = diagnosticWords(entry.reason)}
                            <div class="flex items-baseline justify-between gap-3">
                                <dt class="min-w-0 wrap-break-word text-ink">
                                    {words.title}
                                    {#if words.next}<span class="block text-muted">{words.next}</span>{/if}
                                </dt>
                                <dd class="shrink-0 font-semibold tabular-nums text-strong">{entry.count.toLocaleString()}</dd>
                            </div>
                        {/each}
                    </dl>
                {/if}
            </li>

            <!-- Filtering is the identification settings working, not a state: its chip is a count in neutral ink. -->
            <li class="py-4" data-health-subsystem="filtered">
                {@render subsystemHead($_('jobs.errors_filtered_title', { default: 'Filtered out' }), filteredDropCount(health.event_pipeline).toLocaleString(), 'unknown', filteredDropCount(health.event_pipeline) > 0 ? 'info' : 'clear')}
                <p class="mt-1 text-sm text-ink">{filteredSummary()}</p>
                {#if filteredDropReasons(health.event_pipeline).length > 0}
                    <dl class="mt-2 grid grid-cols-1 gap-1 text-xs sm:max-w-md">
                        {#each filteredDropReasons(health.event_pipeline) as entry (entry.reason)}
                            <div class="flex items-baseline justify-between gap-3">
                                <dt class="min-w-0 wrap-break-word text-ink">{filteredReasonLabel(entry.reason)}</dt>
                                <dd class="shrink-0 font-semibold tabular-nums text-strong">{entry.count.toLocaleString()}</dd>
                            </div>
                        {/each}
                    </dl>
                    {#if recentFilteredDetections(health.event_pipeline).length > 0}
                        <p class="mt-3 text-xs font-bold text-ink">{$_('jobs.errors_filtered_recent', { default: 'Most recent' })}</p>
                        <ul class="mt-1 space-y-1 text-xs sm:max-w-md">
                            {#each keyedPipelineDetections(recentFilteredDetections(health.event_pipeline)) as { key, entry } (key)}
                                <li
                                    class="flex items-baseline justify-between gap-3"
                                    title={`${filteredReasonLabel(entry.reason)}${entry.timestamp ? ` · ${formatDateTime(Date.parse(entry.timestamp))}` : ''} · ${entry.eventId}`}
                                >
                                    <span class="min-w-0 wrap-break-word italic text-strong">{entry.label ?? $_('common.unknown_species', { default: 'Species not named' })}</span>
                                    <span class="shrink-0 tabular-nums text-ink">{entry.score === null ? '' : `${Math.round(entry.score * 100)}%`}</span>
                                </li>
                            {/each}
                        </ul>
                    {/if}
                    <p class="mt-2 text-xs text-ink">{$_('jobs.errors_filtered_hint', { default: 'Lower the minimum confidence floor in Settings → Identifying birds to keep more of these as Unknown bird.' })}</p>
                {/if}
            </li>

            <li class="py-4" data-health-subsystem="live">
                {@render subsystemHead($_('jobs.errors_card_live_classification', { default: 'Naming new visits' }), statusLabel(liveStatus()), liveStatus(), liveStatus())}
                <p class="mt-1 text-sm text-ink">{liveSummary()}</p>
                {@render metricList([
                    { label: $_('jobs.errors_metric_waiting', { default: 'Waiting' }), value: asNumber(health.ml?.live_image?.queued).toLocaleString() },
                    { label: $_('jobs.errors_metric_being_named', { default: 'Being named now' }), value: asNumber(health.ml?.live_image?.in_flight).toLocaleString() },
                    { label: $_('jobs.errors_metric_at_once', { default: 'At most at once' }), value: asNumber(health.ml?.live_image?.max_concurrent).toLocaleString() },
                    { label: $_('jobs.errors_metric_given_up', { default: 'Given up' }), value: asNumber(health.ml?.live_image?.abandoned).toLocaleString() }
                ])}
            </li>

            <li class="py-4" data-health-subsystem="video">
                {@render subsystemHead($_('jobs.errors_card_video_classification', { default: 'Video analysis' }), statusLabel(videoCard.status), videoCard.status, videoCard.status)}
                <p class="mt-1 text-sm text-ink">{videoSummary()}</p>
                {@render metricList([
                    { label: $_('jobs.errors_metric_waiting', { default: 'Waiting' }), value: videoCard.pending.toLocaleString() },
                    { label: $_('jobs.errors_metric_running', { default: 'Running' }), value: videoCard.active.toLocaleString() },
                    { label: $_('jobs.errors_metric_failures_in_a_row', { default: 'Failures in a row' }), value: videoCard.failureCount.toLocaleString() }
                ])}
                {#if videoCard.settledByReason.length > 0}
                    <p class="mt-3 text-xs font-bold text-ink">{$_('jobs.errors_video_settled_title', { default: 'Automatically cleared' })}</p>
                    <dl class="mt-1 grid grid-cols-1 gap-1 text-xs sm:max-w-md" data-health-video-settled>
                        {#each videoCard.settledByReason as entry (entry.reason)}
                            <div class="flex items-baseline justify-between gap-4">
                                <dt class="min-w-0 wrap-break-word text-ink">{videoSettledReasonLabel(entry.reason)}</dt>
                                <dd class="shrink-0 font-semibold tabular-nums text-strong">{entry.count.toLocaleString()}</dd>
                            </div>
                        {/each}
                    </dl>
                {/if}
            </li>

            <li class="py-4" data-health-subsystem="background">
                {@render subsystemHead($_('jobs.errors_card_background_maintenance', { default: 'Background work' }), statusLabel(backgroundStatus()), backgroundStatus(), backgroundStatus())}
                <p class="mt-1 text-sm text-ink">{backgroundSummary()}</p>
                {@render metricList([
                    { label: $_('jobs.errors_metric_waiting', { default: 'Waiting' }), value: asNumber(health.ml?.background_image?.queued).toLocaleString() },
                    { label: $_('jobs.errors_metric_running', { default: 'Running' }), value: asNumber(health.ml?.background_image?.in_flight).toLocaleString() },
                    { label: $_('jobs.errors_metric_given_up', { default: 'Given up' }), value: asNumber(health.ml?.background_image?.abandoned).toLocaleString() },
                    { label: $_('jobs.errors_metric_held_back', { default: 'Held back for live work' }), value: health.ml?.background_image?.background_throttled ? $_('common.yes', { default: 'Yes' }) : $_('common.no', { default: 'No' }) }
                ])}
            </li>

            <li class="py-4" data-health-subsystem="dispatch">
                {@render subsystemHead($_('jobs.errors_card_notifications_db', { default: 'Notifications and database' }), statusLabel(dispatcherStatus()), dispatcherStatus(), dispatcherStatus())}
                <p class="mt-1 text-sm text-ink">{dispatcherSummary()}</p>
                {@render metricList([
                    { label: $_('jobs.errors_metric_notifications_dropped', { default: 'Notifications dropped' }), value: asNumber(health.notification_dispatcher?.dropped_jobs).toLocaleString() },
                    { label: $_('jobs.errors_metric_waiting_to_send', { default: 'Waiting to send' }), value: $_('jobs.errors_metric_of', { values: { count: asNumber(health.notification_dispatcher?.queue_size).toLocaleString(), total: asNumber(health.notification_dispatcher?.queue_max).toLocaleString() }, default: '{count} of {total}' }) },
                    { label: $_('jobs.errors_metric_db_longest_wait', { default: 'Longest wait for the database' }), value: `${asNumber(health.db_pool?.acquire_wait_max_ms).toLocaleString()} ms` },
                    { label: $_('jobs.errors_metric_db_waits_timed_out', { default: 'Database waits that timed out' }), value: asNumber(health.db_pool?.acquire_timeouts).toLocaleString() }
                ])}
            </li>

            <li class="py-4" data-health-subsystem="naming">
                {@render subsystemHead($_('jobs.errors_card_naming', { default: 'Naming sources' }), statusLabel(namingStatus()), namingStatus(), namingStatus())}
                <p class="mt-1 max-w-prose text-sm text-ink">{namingSummary()}</p>
                {@render metricList([
                    { label: $_('jobs.errors_metric_offline_species', { default: 'Offline species' }), value: asNumber(health.naming?.species_reference?.taxon_count).toLocaleString() },
                    { label: $_('jobs.errors_metric_languages', { default: 'Languages' }), value: namingLocales() },
                    { label: $_('jobs.errors_metric_catalog', { default: 'Catalogue species' }), value: catalogSpecies() }
                ])}
                {#if catalogSummary()}
                    <p class="mt-2 max-w-prose text-xs text-ink">{catalogSummary()}</p>
                {/if}
                {#if catalogSources().length > 0}
                    <p class="mt-3 text-xs font-bold text-ink">{$_('jobs.errors_catalog_sources', { default: 'Catalogue sources' })}</p>
                    <!-- Rendered without an each-key on purpose: the list is short and static for a release,
                         while a duplicate key throws, and this page must work when something is wrong. -->
                    <ul class="mt-1 space-y-2 text-xs">
                        {#each catalogSources() as source}
                            <li>
                                <span class="font-semibold text-strong">{source.heading}</span>
                                {#if source.citation}
                                    <span class="mt-0.5 block text-ink">{source.citation}</span>
                                {/if}
                            </li>
                        {/each}
                    </ul>
                    <p class="mt-2 text-xs text-ink">{$_('jobs.errors_catalog_rollback', { default: 'The catalogue is a separate file from your visit history. Rolling back switches the active catalogue release without deleting previously imported species or changing your recorded visits, and a backup of the data folder covers both.' })}</p>
                {/if}
            </li>

            <li class="py-4" data-health-subsystem="startup">
                {@render subsystemHead($_('jobs.errors_card_startup_warnings', { default: 'Startup warnings' }), statusLabel(warnings.length > 0 ? 'warning' : 'ok'), warnings.length > 0 ? 'warning' : 'ok', warnings.length > 0 ? 'warning' : 'ok')}
                <p class="mt-1 text-sm text-ink">{startupSummary()}</p>
                {#if warnings.length > 0}
                    <ul class="mt-2 space-y-2 text-xs">
                        {#each warnings.slice(0, 2) as warning, index (index)}
                            <li>
                                <p class="text-ink">{asText(warning.phase, $_('jobs.errors_unknown_phase', { default: 'Unknown step' }))}</p>
                                <p class="font-semibold wrap-break-word text-strong">{asText(warning.error, $_('jobs.errors_unknown_warning', { default: 'Unknown warning' }))}</p>
                            </li>
                        {/each}
                    </ul>
                {/if}
            </li>
        </ul>
    {/if}
</details>
