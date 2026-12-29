<script lang="ts">
    import { get } from 'svelte/store';
    import { _, locale } from 'svelte-i18n';
    import DetectionCard from '../src/lib/components/DetectionCard.svelte';
    import ReclassificationOverlay from '../src/lib/components/ReclassificationOverlay.svelte';
    import type { Detection } from '../src/lib/api';
    import { LiveUpdateCoordinator } from '../src/lib/app/live-updates';
    import { detectionsStore } from '../src/lib/stores/detections.svelte';
    import { liveLabelNames } from '../src/lib/live-label-names';
    import { settingsStore } from '../src/lib/stores/settings.svelte';

    // The page's own wiring, fed raw stream messages through `window.stream`: the coordinator reads
    // them, the store keeps them, and the real card and overlay draw them.
    const search = new URLSearchParams(location.search);
    const detection: Detection = {
        frigate_event: search.get('event') ?? 'evt-1',
        display_name: 'Great Tit',
        common_name: search.get('heading') ?? 'Great Tit',
        scientific_name: search.get('scientific') ?? 'Parus major',
        camera_name: 'birdcam',
        detection_time: '2026-12-18T09:00:00Z',
        score: 0.94,
        has_clip: true
    };
    let notified = $state('');
    const coordinator = new LiveUpdateCoordinator({
        t: (key, values = {}) => get(_)(key, { values: values as Record<string, string> }),
        shouldNotify: () => true,
        applyNotificationPolicy: () => true,
        notificationCenter: {
            items: [],
            add: () => undefined,
            upsert: (item) => { notified = item.message ?? ''; },
            remove: () => undefined
        },
        jobProgress: {
            upsertRunning: () => undefined,
            markCompleted: () => undefined,
            markFailed: () => undefined,
            markStale: () => undefined
        },
        detectionsStore,
        accessibility: { liveAnnouncements: false },
        announcer: { announce: () => undefined },
        logger: { warn: () => undefined, error: () => undefined, sseEvent: () => undefined },
        nameLabel: (label, names) => get(liveLabelNames)(label, names, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary)
    });
    Object.assign(window, {
        stream: (message: unknown) => coordinator.handlePayload(message),
        speak: (language: string) => locale.set(language)
    });
    const progress = $derived(detectionsStore.getReclassificationProgress(detection.frigate_event));
</script>

<div class="flex flex-wrap items-start gap-6">
    <div class="w-72" data-fixture="card"><DetectionCard {detection} /></div>
    <section data-fixture="record" class="relative overflow-hidden rounded-2xl border border-line" style="width: 36rem; height: 44rem">
        <p class="p-4 text-strong">{detection.common_name}</p>
        {#if progress}<ReclassificationOverlay {progress} />{/if}
    </section>
</div>
<p data-fixture-notified>{notified}</p>
