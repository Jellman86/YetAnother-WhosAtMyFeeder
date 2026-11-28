import { mount } from 'svelte';
import { i18nReady } from '../src/lib/i18n';
import { authStore } from '../src/lib/stores/auth.svelte';
import { settingsStore } from '../src/lib/stores/settings.svelte';
import { themeStore } from '../src/lib/stores/theme.svelte';
import { detectionsStore } from '../src/lib/stores/detections.svelte';
import Species from '../src/lib/pages/Species.svelte';
import ConfirmDialog from '../src/lib/components/ConfirmDialog.svelte';
import '../src/app.css';
import { installMediaFallback } from '../src/lib/app/media-fallback';

// As the app entry does, so failed pictures degrade here the way they do in the app.
installMediaFallback(document);

await i18nReady;
authStore.statusLoaded = true;
authStore.statusHealthy = true;
authStore.authRequired = false;
if (new URLSearchParams(location.search).has('guest')) {
    authStore.authRequired = true;
    authStore.publicAccessEnabled = true;
}
// `?garden` is an owner with Garden on, so a flagged domestic bird is offered as a kept one;
// `?birdnet` has BirdNET-Go on, so the page also asks what was heard; `?cameras=a,b` names the
// configured cameras a refill can be recorded for.
settingsStore.settings = {
    llm_ready: true,
    cameras: (new URLSearchParams(location.search).get('cameras') ?? '').split(',').filter(Boolean),
    beta_garden_animals: new URLSearchParams(location.search).has('garden'),
    birdnet_enabled: new URLSearchParams(location.search).has('birdnet')
} as NonNullable<typeof settingsStore.settings>;

document.getElementById('toggle-theme')?.addEventListener('click', () => themeStore.toggle());
document.addEventListener('fixture-public-history', () => { detectionsStore.publicHistoryVersion += 1; });
const target = document.getElementById('app');
if (!target) throw new Error('Missing species chart fixture mount');
mount(Species, { target });
// The app shell asks "are you sure?" through this, as before a refill is deleted.
mount(ConfirmDialog, { target: document.body });
