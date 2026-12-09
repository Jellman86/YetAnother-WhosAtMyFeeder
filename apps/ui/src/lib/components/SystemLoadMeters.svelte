<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchSystemDisk, fetchSystemTelemetry } from '../api/system';
    import { telemetrySampleDelayMs } from '../app/public-refresh-budget';
    import { authStore } from '../stores/auth.svelte';
    import { systemStatusStore, telemetrySampleFrom } from '../stores/system_status.svelte';
    import { appendTelemetrySample, diskTone, diskUsedPercent, loadMeters, type TelemetryPoint } from './systemLoadMeters';

    let { watchFrom }: {
        /**
         * The box that scrolls the meters, named by a selector: while it is on screen they count as seen,
         * even scrolled out of its view, since a reader can scroll them back. Judged by their own clip
         * instead, they would empty when that box ends above them, giving back the room that brings them
         * into view, and fill and empty again on every frame.
         */
        watchFrom?: string;
    } = $props();

    let history = $state<TelemetryPoint[]>([]);
    /** The last sample failed (a visitor may be rate-limited): the meters keep it, marked as not current. */
    let stale = $state(false);
    let failures = 0;
    let sampling = false;
    let lastPushedAt: number | null = null;
    let inViewport = false;
    let nextSample: number | null = null;
    let container: HTMLDivElement;
    let disk = $state<{ total: number; free: number } | null>(null);
    let lastDiskAt = 0;

    const meters = $derived(
        loadMeters(history, $_('system_telemetry.cpu', { default: 'CPU' }), $_('ui.state.not_measured', { default: 'Not measured' }))
    );

    const diskMeter = $derived.by(() => {
        if (!disk) return null;
        const percent = diskUsedPercent(disk.total, disk.free);
        const size = (bytes: number) => `${(bytes / (1024 ** 3)).toFixed(1)} GB`;
        const tone = diskTone(disk.free);
        return {
            label: $_('system_telemetry.disk', { default: 'Disk' }),
            percent,
            shown: `${Math.round(percent)}%`,
            title: $_('system_telemetry.disk_free_of', {
                values: { free: size(disk.free), total: size(disk.total) },
                default: '{free} free of {total}'
            }),
            fill: tone === 'fail' ? 'bg-status-fail' : tone === 'attention' ? 'bg-status-attention' : 'bg-ink',
            toneClass: tone === 'fail' ? 'text-status-fail' : tone === 'attention' ? 'text-status-attention' : 'text-ink'
        };
    });

    async function maybeDiskSample(): Promise<void> {
        if (!authStore.showSettings || !watched() || Date.now() - lastDiskAt < 60_000) return;
        lastDiskAt = Date.now();
        try {
            const info = await fetchSystemDisk();
            const [total, , free] = info.disk_usage;
            disk = total > 0 ? { total, free } : null;
        } catch {
            // Keep the last reading; a failed disk sample is not a fault indicator.
        }
    }

    function watched(): boolean {
        return inViewport && !document.hidden;
    }

    function cancelNextSample(): void {
        if (nextSample !== null) window.clearTimeout(nextSample);
        nextSample = null;
    }

    function scheduleNextSample(): void {
        cancelNextSample();
        if (!watched()) return;
        const delay = telemetrySampleDelayMs({
            guest: authStore.isGuest,
            cap: authStore.publicAccessRateLimitPerMinute,
            failures
        });
        nextSample = window.setTimeout(() => void takeSample(), delay);
    }

    /**
     * An owner's samples arrive with the pushed status, so the line costs no requests. A visitor
     * never receives the status and samples the endpoint as before.
     */
    function pushedSamples(): boolean {
        return authStore.showSettings;
    }

    function takePushedSample(): void {
        const telemetry = systemStatusStore.snapshot?.telemetry;
        if (!telemetry || !watched() || telemetry.sampled_at === lastPushedAt) return;
        lastPushedAt = telemetry.sampled_at;
        history = appendTelemetrySample(history, telemetrySampleFrom(telemetry));
        stale = false;
        void maybeDiskSample();
    }

    async function takeSample(): Promise<void> {
        cancelNextSample();
        if (pushedSamples()) {
            takePushedSample();
            return;
        }
        if (sampling || !watched()) return;
        sampling = true;
        try {
            const sample = await fetchSystemTelemetry();
            if (!watched()) return;
            history = appendTelemetrySample(history, sample);
            stale = false;
            failures = 0;
        } catch {
            failures += 1;
            stale = history.length > 0;
        } finally {
            sampling = false;
            scheduleNextSample();
        }
    }

    // Nothing is sampled while no one can see the meters, and a reading from before a pause is not shown as current.
    function pause(): void {
        cancelNextSample();
        history = [];
        stale = false;
        lastPushedAt = null;
        disk = null;
        lastDiskAt = 0;
    }

    onMount(() => {
        const observer = new IntersectionObserver(([entry]) => {
            const isVisible = entry?.isIntersecting ?? false;
            if (isVisible === inViewport) return;
            inViewport = isVisible;
            if (watched()) void takeSample();
            else pause();
        });
        observer.observe((watchFrom ? container.parentElement?.closest<HTMLElement>(watchFrom) : null) ?? container);

        const handleVisibility = () => {
            if (watched()) void takeSample();
            else pause();
        };
        document.addEventListener('visibilitychange', handleVisibility);
        const stopFollowingStatus = systemStatusStore.subscribe(() => {
            if (pushedSamples()) takePushedSample();
        });
        return () => {
            stopFollowingStatus();
            observer.disconnect();
            cancelNextSample();
            document.removeEventListener('visibilitychange', handleVisibility);
        };
    });
</script>

<!--
    The load as meters, one row each for the CPU and the accelerator: its name, a bar that fills, and
    the figure. Each bar wears its series' colour on the Health chart, and the figure says the value,
    so nothing rests on the colour. A tall bar is the warning; the card adds no colour of its own, since
    a busy host is not a fault. Rows sit in the card's own flow, never behind the status rows. The block
    keeps one row's height before the first reading; a host with an accelerator grows by its second row
    when that reading arrives, which for an owner is the status already in hand, so at once. After that a
    missed sample keeps its row, said not measured, so the card does not jump with every gap.
-->
<div bind:this={container} data-system-telemetry class="mt-3 min-h-4 overflow-y-clip text-xs leading-4">
    {#if meters.length > 0}
        {#if stale}
            <!-- A failed sample keeps the last figures, said to be old before they are read, and muted with them. -->
            <p class="mb-1 text-muted" data-telemetry-last-reading>{$_('system_telemetry.last_reading', { default: 'Last reading' })}</p>
        {/if}
        <!-- One grid, so every bar starts and ends on the same lines whatever the names are. The figures are
             clipped vertically with the block: the faces' font boxes are taller than the line, and Chromium
             counted that overhang (about 1.5px) as something to scroll to. -->
        <dl
            class="load-meters grid items-center gap-x-2 gap-y-1.5 tabular-nums"
            data-telemetry-readout
            data-telemetry-stale={stale}
        >
            {#each meters as meter (meter.id)}
                <div class="contents" data-telemetry-meter={meter.id}>
                    <dt class="text-muted">{meter.label}</dt>
                    <dd class="col-span-2 grid grid-cols-subgrid items-center">
                        <span class="block h-1.5 overflow-hidden rounded-full bg-track {stale ? 'opacity-50' : ''}" aria-hidden="true">
                            <span class="block h-full rounded-full {meter.fill}" style="width: {meter.percent}%"></span>
                        </span>
                        <span class="text-right {stale || !meter.measured ? 'text-muted' : 'text-ink'}" data-telemetry-figure>{meter.shown}</span>
                    </dd>
                </div>
            {/each}
            {#if diskMeter}
                <div class="contents" data-telemetry-meter="disk" title={diskMeter.title}>
                    <dt class="text-muted">{diskMeter.label}</dt>
                    <dd class="col-span-2 grid grid-cols-subgrid items-center">
                        <span class="block h-1.5 overflow-hidden rounded-full bg-track" aria-hidden="true">
                            <span class="block h-full rounded-full {diskMeter.fill}" style="width: {diskMeter.percent}%"></span>
                        </span>
                        <span class="text-right {diskMeter.toneClass}" data-telemetry-figure>{diskMeter.shown}</span>
                    </dd>
                </div>
            {/if}
        </dl>
    {/if}
</div>

<style>
    /* Name, bar, figure: the names take what the longest needs, and the bar takes the rest. */
    .load-meters {
        grid-template-columns: auto minmax(0, 1fr) auto;
    }
</style>
