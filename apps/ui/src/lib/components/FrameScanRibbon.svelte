<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { ReclassificationProgress } from '../stores/detections.svelte';
    import { liveLabelNames } from '../live-label-names';
    import { settingsStore } from '../stores/settings.svelte';
    import { frameScan, type FrameScanBar, type FrameScanTone } from '../utils/frame-scan';

    /**
     * A clip scan drawn like the audio sonograms: one bar per sampled frame, its height the
     * model's confidence, a playhead on the frame being read. Every frame keeps its place from the
     * first update, so nothing slides and the layout never moves as results arrive.
     *
     * `overlay` is the record's analysis screen and says its progress in words underneath.
     * `backdrop` fills whatever it is placed in and is drawn behind text, so it is decorative:
     * the surface that uses it states the progress in words.
     */
    type RibbonVariant = 'backdrop' | 'card' | 'overlay';

    let { progress, variant = 'overlay' }: { progress: ReclassificationProgress; variant?: RibbonVariant } = $props();

    let scan = $derived(frameScan(progress, (frame) =>
        $liveLabelNames(frame.label, frame.names, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary)
    ));
    let decorative = $derived(variant === 'backdrop');
    let barsHeightClass = $derived(decorative ? 'h-full' : variant === 'overlay' ? 'h-28' : 'h-10');
    // A long clip has more frames than there is room for gaps.
    let gapClass = $derived(scan.total > 60 ? 'gap-px' : 'gap-0.5');
    let playheadLeft = $derived(
        scan.nextPosition === null ? null : ((scan.nextPosition - 0.5) / scan.total) * 100
    );
    let valueText = $derived.by(() => {
        if (scan.readCount === scan.total) {
            return $_('detection.frame_scan.complete', { values: { total: scan.total }, default: 'All {total} frames read' });
        }
        if (scan.ended) {
            return $_('detection.frame_scan.partly_shown', {
                values: { shown: scan.readCount, total: scan.total },
                default: 'Finished. {shown} of {total} frames shown here'
            });
        }
        // The number of frames is the server's to say, and it says it with the first one.
        if (scan.reached === 0) return $_('detection.frame_scan.waiting', { default: 'Waiting for the first frame' });
        return $_('detection.frame_scan.value_text', {
            values: { read: scan.reached, total: scan.total },
            default: '{read} of {total} frames read'
        });
    });

    // Height carries the confidence; the quieter fill only lets the confident frames stand out.
    const TONE_CLASS: Record<FrameScanTone, string> = {
        strong: 'bg-accent-line',
        moderate: 'bg-accent-line',
        weak: 'bg-subtle',
        pending: 'h-1 bg-track'
    };

    function bestValues(best: NonNullable<typeof scan.best>): { position: number; label: string; score: number } {
        return { position: best.position, label: best.label, score: best.scorePercent };
    }

    function barTitle(bar: FrameScanBar): string {
        if (bar.label === null || bar.scorePercent === null) {
            return scan.ended
                ? $_('detection.frame_scan.bar_missing', {
                    values: { position: bar.position },
                    default: 'Frame {position}: no reading reached this page'
                })
                : $_('detection.frame_scan.bar_waiting', {
                    values: { position: bar.position },
                    default: 'Frame {position}: not read yet'
                });
        }
        return $_('detection.frame_scan.bar_read', {
            values: { position: bar.position, label: bar.label, score: bar.scorePercent },
            default: 'Frame {position}: {label} {score}%'
        });
    }
</script>

<div class="frame-scan-ribbon w-full {decorative ? 'h-full' : ''}" data-frame-scan-variant={variant} aria-hidden={decorative ? 'true' : undefined}>
    <div
        class={decorative ? 'h-full' : undefined}
        role={decorative ? undefined : 'progressbar'}
        aria-label={decorative ? undefined : $_('detection.frame_scan.title', { default: 'Video frames read' })}
        aria-valuemin={decorative ? undefined : 0}
        aria-valuemax={decorative ? undefined : scan.total}
        aria-valuenow={decorative ? undefined : scan.reached}
        aria-valuetext={decorative ? undefined : valueText}
    >
        <div class="relative flex {barsHeightClass} {gapClass} items-end" aria-hidden="true">
            {#each scan.bars as bar (bar.position)}
                <div class="flex h-full min-w-0 flex-1 items-end rounded-xs {variant === 'overlay' ? 'bg-track/50' : ''}" title={barTitle(bar)}>
                    <div
                        class="frame-scan-bar w-full rounded-xs transition-[height] duration-300 ease-out motion-reduce:transition-none {TONE_CLASS[bar.tone]}"
                        data-frame-scan-tone={bar.tone}
                        style:height={bar.tone === 'pending' ? null : `${bar.heightPercent}%`}
                    ></div>
                </div>
            {/each}
            {#if playheadLeft !== null}
                <div
                    class="frame-scan-playhead pointer-events-none absolute -bottom-1 -top-1 w-0.5 -translate-x-1/2 rounded-full bg-strong transition-[left] duration-300 ease-out motion-reduce:transition-none"
                    style:left={`${playheadLeft}%`}
                ></div>
            {/if}
        </div>
    </div>

    {#if variant === 'overlay'}
        <div class="mt-3 space-y-1 text-sm">
            <p class="font-semibold text-strong">{valueText}</p>
            <!-- Its line is there from the start, so the first result moves nothing. -->
            <p class="min-h-5 text-muted">
                {#if scan.best}
                    {scan.ended
                        ? $_('detection.frame_scan.best_final', { values: bestValues(scan.best), default: 'Clearest: frame {position}, {label} {score}%' })
                        : $_('detection.frame_scan.best', { values: bestValues(scan.best), default: 'Clearest so far: frame {position}, {label} {score}%' })}
                {/if}
            </p>
        </div>
    {/if}
</div>
