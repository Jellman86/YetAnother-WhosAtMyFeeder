<script lang="ts">
    import { onMount } from 'svelte';
    import { initKeyboardShortcuts } from '../src/lib/utils/keyboard-shortcuts';
    import { gardenHistory } from '../src/lib/stores/garden_history.svelte';
    import { detectionsStore } from '../src/lib/stores/detections.svelte';
    import Events from '../src/lib/pages/Events.svelte';
    import SpeciesDetailModal from '../src/lib/components/SpeciesDetailModal.svelte';
    import { authStore } from '../src/lib/stores/auth.svelte';
    import { settingsStore } from '../src/lib/stores/settings.svelte';
    import Toast from '../src/lib/components/Toast.svelte';
    import { toDetection } from '../src/lib/app/live-updates';

    type LiveUpdate = Parameters<typeof toDetection>[0];

    // Real pages own loading and controls; the spec supplies the HTTP boundary.
    authStore.statusLoaded = true;
    authStore.statusHealthy = true;
    authStore.authRequired = true;
    const params = new URLSearchParams(location.search);
    // guest=1: a public visitor while the owner has Garden animals on; visitors never read settings.
    const guest = params.get('guest') === '1';
    authStore.isAuthenticated = !guest;
    authStore.publicAccessEnabled = guest;
    authStore.gardenAnimalsEnabled = guest || params.get('garden') === '1';
    // garden=1: the owner has the Garden beta on for one camera, or for those gardencams lists.
    // garden=0: switched off, as a saved setting says it.
    const gardenCameras = params.get('gardencams')?.split(',').filter(Boolean) ?? ['patio'];
    const garden = params.get('garden') === '1' ? { beta_garden_animals: true, garden_cameras: gardenCameras } : params.get('garden') === '0' ? { beta_garden_animals: false } : {};
    // retention=N: the owner keeps N days of history (Settings → Storage & upkeep), 0 for everything.
    const retention = params.has('retention') ? { retention_days: Number(params.get('retention')) } : {};
    // birdnet=1: the owner has BirdNET-Go on, so the page can show heard calls.
    const birdnet = params.get('birdnet') === '1' ? { birdnet_enabled: true } : {};
    // settings=late: the owner's settings arrive from /api/settings after the page mounts, as they
    // do in the app, rather than being in place before it.
    if (!guest && params.get('settings') === 'late') void settingsStore.load();
    else if (!guest) settingsStore.settings = { enrichment_summary_provider: 'disabled', ...garden, ...retention, ...birdnet } as unknown as NonNullable<typeof settingsStore.settings>;
    const surface = params.get('surface');
    // row=N: the dialog was opened from a Leaderboard row that showed N visits in the last 30 days.
    const rowVisits = params.has('row') ? Number(params.get('row')) : null;
    // The app's global Escape handler must not consume native capture-panel dismissal.
    onMount(() => {
        const releaseShortcuts = initKeyboardShortcuts({ Escape: () => {} });
        const invalidateGarden = () => gardenHistory.invalidate();
        window.addEventListener('fixture-garden-change', invalidateGarden);
        // A video run for one record settles, as the server's reclassification_completed event says.
        const settleRun = (event: Event) => detectionsStore.completeReclassification((event as CustomEvent<string>).detail, [], 'success');
        window.addEventListener('fixture-run-settled', settleRun);
        // A raw detection_updated message, read as the app's live updates read it.
        const updateLive = (event: Event) => {
            const data = (event as CustomEvent<LiveUpdate>).detail;
            detectionsStore.updateDetection(toDetection(data), { fromSse: true, movedToGarden: data.moved_to_garden === true });
        };
        window.addEventListener('fixture-detection-updated', updateLive);
        return () => {
            releaseShortcuts();
            window.removeEventListener('fixture-garden-change', invalidateGarden);
            window.removeEventListener('fixture-run-settled', settleRun);
            window.removeEventListener('fixture-detection-updated', updateLive);
        };
    });
    if (params.get('theme') === 'dark') document.documentElement.classList.add('dark');
</script>

{#if surface === 'species'}
    <SpeciesDetailModal speciesName="Cyanistes caeruleus" openedFrom={rowVisits === null ? null : { unit: 'visits', count: rowVisits, span: 'month' }} onclose={() => {}} />
{:else}
    <button class="btn btn-secondary" onclick={() => detectionsStore.addDetection({ frigate_event: 'incoming', display_name: 'Turdus merula', scientific_name: 'Turdus merula', camera_name: 'birdcam', detection_time: new Date().toISOString(), score: 0.95 })}>Notify new capture</button>
    <Events />
{/if}
<!-- Garden review announces each saved decision; the app shell normally provides this. -->
{#if params.get('garden') === '1'}<Toast />{/if}
