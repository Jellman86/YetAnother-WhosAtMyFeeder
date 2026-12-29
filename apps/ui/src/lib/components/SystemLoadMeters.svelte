<script lang="ts">
    import { onMount } from 'svelte';
    import { _, locale } from 'svelte-i18n';
    import { readDisk, resetDiskReading } from '../api/system-disk';
    import { systemStatusStore, telemetrySampleFrom } from '../stores/system_status.svelte';
    import { formatBytes } from '../utils/system-history';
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
    let lastPushedAt: number | null = null;
    let inViewport = false;
    let container: HTMLDivElement;
    let disk = $state<{ total: number; free: number } | null>(null);

    const meters = $derived(
        loadMeters(history, $_('system_telemetry.cpu', { default: 'CPU' }), $_('ui.state.not_measured', { default: 'Not measured' }))
    );

    const diskMeter = $derived.by(() => {
        if (!disk) return null;
        const percent = diskUsedPercent(disk.total, disk.free);
        // The same formatter and language as System health, so one disk reads the same in both places.
        const size = (bytes: number) => formatBytes(bytes, $locale ?? undefined) ?? '';
        const tone = diskTone(disk.free);
        const freeOf = $_('system_telemetry.disk_free_of', {
            values: { free: size(disk.free), total: size(disk.total) },
            default: '{free} free of {total}'
        });
        return {
            label: $_('system_telemetry.disk', { default: 'Disk' }),
            percent,
            // Colour alone cannot carry the warning: from the warning tone on, the figure itself
            // says how much is left, and the sizes are always read out below.
            shown: tone === 'normal'
                ? `${Math.round(percent)}%`
                : $_('system_telemetry.disk_free', { values: { free: size(disk.free) }, default: '{free} free' }),
            freeOf,
            fill: tone === 'fail' ? 'bg-status-fail' : tone === 'attention' ? 'bg-status-attention' : 'bg-ink',
            toneClass: tone === 'fail' ? 'text-status-fail' : tone === 'attention' ? 'text-status-attention' : 'text-ink'
        };
    });

    async function maybeDiskSample(): Promise<void> {
        if (!watched()) return;
        // The shared reader keeps the minute's throttle and the last reading, so System health
        // showing the same figures costs no second request.
        disk = await readDisk();
    }

    function watched(): boolean {
        return inViewport && !document.hidden;
    }

    /** The samples arrive with the pushed status, so the line costs no requests. */
    function takeSample(): void {
        const telemetry = systemStatusStore.snapshot?.telemetry;
        if (!telemetry || !watched() || telemetry.sampled_at === lastPushedAt) return;
        lastPushedAt = telemetry.sampled_at;
        history = appendTelemetrySample(history, telemetrySampleFrom(telemetry));
        void maybeDiskSample();
    }

    // Nothing is sampled while no one can see the meters, and a reading from before a pause is not shown as current.
    function pause(): void {
        history = [];
        lastPushedAt = null;
        disk = null;
        resetDiskReading();
    }

    onMount(() => {
        const observer = new IntersectionObserver(([entry]) => {
            const isVisible = entry?.isIntersecting ?? false;
            if (isVisible === inViewport) return;
            inViewport = isVisible;
            if (watched()) takeSample();
            else pause();
        });
        observer.observe((watchFrom ? container.parentElement?.closest<HTMLElement>(watchFrom) : null) ?? container);

        const handleVisibility = () => {
            if (watched()) takeSample();
            else pause();
        };
        document.addEventListener('visibilitychange', handleVisibility);
        const stopFollowingStatus = systemStatusStore.subscribe(takeSample);
        return () => {
            stopFollowingStatus();
            observer.disconnect();
            document.removeEventListener('visibilitychange', handleVisibility);
        };
    });
</script>

<!--
    The owner's only: a visitor must not learn how busy the computer is, so the sidebar leaves this out
    for them. The load as meters, one row each for the CPU and the accelerator: its name, a bar that
    fills, and the figure. Each bar wears its series' colour on the Health chart, and the figure says the value,
    so nothing rests on the colour. A tall bar is the warning; the card adds no colour of its own, since
    a busy host is not a fault. Rows sit in the card's own flow, never behind the status rows. The block
    keeps one row's height before the first reading; a host with an accelerator grows by its second row
    when that reading arrives, which is the status already in hand, so at once. After that a
    missed sample keeps its row, said not measured, so the card does not jump with every gap.
-->
<div bind:this={container} data-system-telemetry class="mt-3 min-h-4 overflow-y-clip text-xs leading-4">
    {#if meters.length > 0}
        <!-- One grid, so every bar starts and ends on the same lines whatever the names are. The figures are
             clipped vertically with the block: the faces' font boxes are taller than the line, and Chromium
             counted that overhang (about 1.5px) as something to scroll to. -->
        <dl
            class="load-meters grid items-center gap-x-2 gap-y-1.5 tabular-nums"
            data-telemetry-readout
        >
            {#each meters as meter (meter.id)}
                <div class="contents" data-telemetry-meter={meter.id}>
                    <dt class="text-muted">{meter.label}</dt>
                    <dd class="col-span-2 grid grid-cols-subgrid items-center">
                        <span class="block h-1.5 overflow-hidden rounded-full bg-track" aria-hidden="true">
                            <span class="block h-full rounded-full {meter.fill}" style="width: {meter.percent}%"></span>
                        </span>
                        <span class="text-right {!meter.measured ? 'text-muted' : 'text-ink'}" data-telemetry-figure>{meter.shown}</span>
                    </dd>
                </div>
            {/each}
            {#if diskMeter}
                <div class="contents" data-telemetry-meter="disk">
                    <dt class="text-muted">{diskMeter.label}</dt>
                    <dd class="col-span-2 grid grid-cols-subgrid items-center">
                        <span class="block h-1.5 overflow-hidden rounded-full bg-track" aria-hidden="true">
                            <span class="block h-full rounded-full {diskMeter.fill}" style="width: {diskMeter.percent}%"></span>
                        </span>
                        <!-- Hovering is not the only route to the sizes: the free and total are also read out. -->
                        <span class="text-right {diskMeter.toneClass}" data-telemetry-figure title={diskMeter.freeOf}>
                            {diskMeter.shown}
                            <span class="sr-only">{diskMeter.freeOf}</span>
                        </span>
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
