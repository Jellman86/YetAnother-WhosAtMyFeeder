<script lang="ts">
    import { onMount } from 'svelte';
    import { mapGuarded } from '../api/core';
    import { fetchDiagnosticsHealth } from '../api/diagnostics';
    import { followRevisions } from '../app/revision-follower';
    import { healthPageVerdict, otherMeasuredProblems } from '../health/health-page';
    import { HealthReading } from '../health/health-reading.svelte';
    import { asHealthTree, asText } from '../health/health-tree';
    import { pageRefreshAction } from '../stores/page_refresh_action.svelte';
    import { serviceConnectionsStore } from '../stores/service_connections.svelte';
    import { systemStatusStore } from '../stores/system_status.svelte';
    import { healthProblems } from '../utils/connection-health';
    import SystemHealthPanel from '../components/settings/SystemHealthPanel.svelte';
    import HealthActivity from '../components/health/HealthActivity.svelte';
    import HealthRecentCaptures from '../components/health/HealthRecentCaptures.svelte';
    import HealthSnapshot from '../components/health/HealthSnapshot.svelte';
    import HealthSubsystemDetail from '../components/health/HealthSubsystemDetail.svelte';
    import HealthSystemStatus from '../components/health/HealthSystemStatus.svelte';

    /**
     * Health: whether YA-WAMF is working now, what the host is doing, how each recent capture was
     * handled, and, folded away, what happened since start-up and a snapshot for a support request.
     * Everything here is measured now or read when asked; no history of past faults is kept or
     * counted, so nothing stays listed once its check passes.
     */
    interface Props {
        onNavigate?: (path: string) => void;
    }

    let { onNavigate }: Props = $props();

    const reading = new HealthReading((signal) => fetchDiagnosticsHealth(signal));
    let captures = $state<{ refresh: () => void } | null>(null);

    const detail = $derived(reading.detail);
    const health = $derived(asHealthTree(detail?.health));
    // The pushed status is the reading the sidebar, the banner and the Dashboard show, so no two of
    // them disagree; Health's own reading stands in until the first status arrives.
    const pushedStatus = $derived(systemStatusStore.snapshot);
    const connections = $derived(pushedStatus?.connections ?? detail?.connections ?? null);
    const problems = $derived(healthProblems(connections, pushedStatus));
    const others = $derived(otherMeasuredProblems(detail?.measured_problems, problems));
    const overallStatus = $derived(pushedStatus?.overall.state ?? asText(health?.status, 'unknown'));
    const verdict = $derived(detail ? healthPageVerdict(overallStatus, connections, problems.length + others.length) : 'unknown');

    function readHealth(signal?: AbortSignal) {
        return mapGuarded(reading.refresh(signal), (ok) => {
            if (ok && reading.detail) serviceConnectionsStore.ingest(reading.detail.connections);
            return ok;
        });
    }

    onMount(() => {
        // Every part's state moves without a new fault being recorded (a recovery, events counted).
        // The pushed status names it by a revision; Health reads on opening and again when it moves,
        // and a failed read is retried with the shared backoff until it lands.
        const follower = followRevisions(readHealth, systemStatusStore.snapshot?.health_revision ?? null);
        follower.start();
        const stop = systemStatusStore.subscribe((snapshot) => follower.observe(snapshot.health_revision));
        return () => {
            stop();
            follower.stop();
            reading.stop();
        };
    });

    $effect(() => {
        return pageRefreshAction.register(async () => {
            captures?.refresh();
            await readHealth();
        });
    });

    function refreshNow(): void {
        if (!reading.refreshing) void readHealth();
    }

    function goToRecord(eventId: string): void {
        if (eventId) onNavigate?.(`/events?event=${encodeURIComponent(eventId)}`);
    }
</script>

<div class="space-y-6">
    <!-- One card for the system: whether it is working, then what the host is doing, then the
         detail behind the verdict. -->
    <SystemHealthPanel statusRead={reading.freshness !== 'reading'}>
        {#snippet status()}
            <HealthSystemStatus
                freshness={reading.freshness}
                {verdict}
                {overallStatus}
                {problems}
                {others}
                {connections}
                {health}
                generatedAt={detail?.generated_at ?? null}
                lastReadAt={reading.settled.readAt}
                readError={reading.settled.error ?? ''}
                refreshing={reading.refreshing}
                onrefresh={refreshNow}
            />
        {/snippet}
        {#snippet details()}
            <HealthSubsystemDetail {health} {connections} {overallStatus} />
        {/snippet}
    </SystemHealthPanel>

    <!-- Beneath the verdict only once it has its first reading, so the verdict's arrival moves nothing. -->
    {#if reading.freshness !== 'reading'}
        <HealthRecentCaptures bind:this={captures} />

        <!-- Folded away: looked up when something needs explaining, never read through on every visit. -->
        <HealthActivity {health} generatedAt={detail?.generated_at ?? null} onselect={goToRecord} />
        <HealthSnapshot />
    {/if}
</div>
