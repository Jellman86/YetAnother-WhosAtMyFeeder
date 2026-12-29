<script lang="ts">
    import { onMount, untrack } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchSettings, updateSettings, type SettingsUpdate } from '../../api/settings';
    import { reverseGeocode } from '../../api/geocoding';
    import { setupWizardStore } from '../../stores/setup_wizard.svelte';
    import type { WeatherUnitSystem } from '../../utils/weather-units';
    import WizardStepLayout from './WizardStepLayout.svelte';
    import { loadBlockedReason } from './continue-blocked';
    import WizardLoadState, { type WizardLoadStatus } from './WizardLoadState.svelte';
    import { feederCoordinates } from './model-choices';

    function normalizeUnits(value: string | null | undefined): WeatherUnitSystem {
        if (value === 'imperial' || value === 'british') return value;
        return 'metric';
    }

    let locationAuto = $state(true);
    let latitudeText = $state('');
    let longitudeText = $state('');
    let savedLat: number | null = null;
    let savedLon: number | null = null;
    let savedState = $state('');
    let savedCountry = $state('');
    let weatherUnitSystem = $state<WeatherUnitSystem>('metric');
    let geocodeLoading = $state(false);
    let geocodePlace = $state<string | null>(null);
    let geocodeFailed = $state(false);
    let lookupKey: string | null = null;
    let completedKey: string | null = null;
    let resolvedState = $state('');
    let resolvedCountry = $state('');
    let loadState = $state<WizardLoadStatus>('loading');
    let busy = $state(false);

    let coordinates = $derived(feederCoordinates(latitudeText, longitudeText));
    let manualValid = $derived(
        locationAuto || (coordinates.error === null && coordinates.latitude !== null && coordinates.longitude !== null)
    );
    let savedPlace = $derived([savedState, savedCountry].filter(Boolean).join(', '));
    let coordKey = $derived(
        !locationAuto && coordinates.error === null && coordinates.latitude !== null && coordinates.longitude !== null
            ? `${coordinates.latitude.toFixed(2)},${coordinates.longitude.toFixed(2)}`
            : null
    );
    let blockedReason = $derived.by(() => {
        const loading = loadBlockedReason(loadState, $_);
        if (loading) return loading;
        if (!manualValid) {
            if (coordinates.error === 'range') {
                return $_('manual_observation.location.invalid', { default: 'Latitude must be −90 to 90 and longitude −180 to 180.' });
            }
            return $_('setup.location.blocked_manual', { default: 'Enter both latitude and longitude to continue, or choose Auto-detect.' });
        }
        return '';
    });

    async function load(): Promise<void> {
        loadState = 'loading';
        try {
            const s = await fetchSettings();
            locationAuto = s.location_automatic ?? true;
            savedLat = s.location_latitude ?? null;
            savedLon = s.location_longitude ?? null;
            latitudeText = savedLat === null ? '' : String(savedLat);
            longitudeText = savedLon === null ? '' : String(savedLon);
            savedState = (s.location_state ?? '').trim();
            savedCountry = (s.location_country ?? '').trim();
            weatherUnitSystem = normalizeUnits(s.location_weather_unit_system);
            const initialPlace = [savedState, savedCountry].filter(Boolean).join(', ');
            geocodePlace = initialPlace || null;
            geocodeFailed = false;
            geocodeLoading = false;
            if (
                !locationAuto
                && savedLat !== null
                && savedLon !== null
                && Number.isFinite(savedLat)
                && Number.isFinite(savedLon)
                && initialPlace
            ) {
                const initialKey = `${savedLat.toFixed(2)},${savedLon.toFixed(2)}`;
                lookupKey = initialKey;
                completedKey = initialKey;
                resolvedState = savedState;
                resolvedCountry = savedCountry;
            } else {
                lookupKey = null;
                completedKey = null;
                resolvedState = '';
                resolvedCountry = '';
            }
        } catch {
            loadState = 'error';
            return;
        }
        loadState = 'ready';
    }

    onMount(() => {
        void load();
    });

    $effect(() => {
        if (loadState !== 'ready') return;
        const key = locationAuto ? null : coordKey;
        if (!key) {
            lookupKey = null;
            completedKey = null;
            resolvedState = '';
            resolvedCountry = '';
            geocodePlace = null;
            geocodeLoading = false;
            geocodeFailed = false;
            return;
        }
        if (key === lookupKey) return;
        lookupKey = key;
        completedKey = null;
        resolvedState = '';
        resolvedCountry = '';
        geocodePlace = null;
        geocodeFailed = false;
        geocodeLoading = true;
        let cancelled = false;
        const timer = setTimeout(() => {
            const latest = untrack(() => coordinates);
            if (cancelled || lookupKey !== key || latest.latitude === null || latest.longitude === null) {
                if (!cancelled && lookupKey === key) geocodeLoading = false;
                return;
            }
            reverseGeocode(latest.latitude, latest.longitude)
                .then((result) => {
                    if (cancelled || lookupKey !== key) return;
                    resolvedState = (result.state ?? '').trim();
                    resolvedCountry = (result.country ?? '').trim();
                    geocodePlace = result.place_guess
                        || [resolvedState, resolvedCountry].filter(Boolean).join(', ')
                        || null;
                    completedKey = key;
                })
                .catch(() => {
                    if (cancelled || lookupKey !== key) return;
                    geocodeFailed = true;
                    geocodePlace = null;
                    resolvedState = '';
                    resolvedCountry = '';
                    completedKey = key;
                })
                .finally(() => {
                    if (!cancelled && lookupKey === key) geocodeLoading = false;
                });
        }, 250);
        return () => {
            cancelled = true;
            clearTimeout(timer);
        };
    });

    async function save(): Promise<void> {
        if (loadState !== 'ready' || !manualValid) return;
        busy = true;
        try {
            const payload: SettingsUpdate = {
                location_automatic: locationAuto,
                location_weather_unit_system: weatherUnitSystem
            };

            if (!locationAuto && coordinates.latitude !== null && coordinates.longitude !== null) {
                payload.location_latitude = coordinates.latitude;
                payload.location_longitude = coordinates.longitude;

                const moved = coordinates.latitude !== savedLat || coordinates.longitude !== savedLon;
                const hasFreshLookup = coordKey !== null && completedKey === coordKey;
                let state = hasFreshLookup ? resolvedState : '';
                let country = hasFreshLookup ? resolvedCountry : '';

                if (moved && !hasFreshLookup) {
                    try {
                        const result = await reverseGeocode(coordinates.latitude, coordinates.longitude);
                        state = (result.state ?? '').trim();
                        country = (result.country ?? '').trim();
                    } catch {
                        // Offline or geocoding unavailable: save manual coordinates anyway and clear stale region.
                    }
                } else if (!moved && !hasFreshLookup) {
                    state = savedState;
                    country = savedCountry;
                }

                if (moved) {
                    payload.location_state = state || null;
                    payload.location_country = country || null;
                } else {
                    if (state) payload.location_state = state;
                    if (country) payload.location_country = country;
                }
            }

            await updateSettings(payload);
            await setupWizardStore.refresh();
            setupWizardStore.completeStep();
        } finally {
            busy = false;
        }
    }
</script>

<WizardStepLayout
    title={$_('setup.location.title', { default: 'Location and units' })}
    description={$_('setup.location.description', {
        default: 'Used for weather recorded with each visit, regional bird lists and location-aware models.'
    })}
    showSkip
    canContinue={loadState === 'ready' && manualValid}
    {blockedReason}
    {busy}
    onContinue={save}
>
    <WizardLoadState state={loadState} onRetry={load}>
        <fieldset class="space-y-2">
            <legend class="text-sm font-medium text-ink">
                {$_('settings.location.mode_title', { default: 'Location source' })}
            </legend>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <label class="cursor-pointer">
                    <input
                        class="peer sr-only"
                        type="radio"
                        name="setup-location-mode"
                        value="auto"
                        checked={locationAuto}
                        onchange={() => (locationAuto = true)}
                    />
                    <span class="block min-h-11 rounded-xl border border-line px-3.5 py-2.5 text-left transition-colors peer-checked:border-accent-line peer-checked:bg-accent-soft peer-focus-visible:ring-2 peer-focus-visible:ring-focus peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-surface">
                        <span class="block text-sm font-semibold text-strong">
                            {$_('settings.location.mode_auto', { default: 'Auto-detect' })}
                        </span>
                        <span class="block text-xs text-muted">
                            {$_('settings.location.mode_auto_sub', { default: 'Resolved from your network' })}
                        </span>
                    </span>
                </label>
                <label class="cursor-pointer">
                    <input
                        class="peer sr-only"
                        type="radio"
                        name="setup-location-mode"
                        value="manual"
                        checked={!locationAuto}
                        onchange={() => (locationAuto = false)}
                    />
                    <span class="block min-h-11 rounded-xl border border-line px-3.5 py-2.5 text-left transition-colors peer-checked:border-accent-line peer-checked:bg-accent-soft peer-focus-visible:ring-2 peer-focus-visible:ring-focus peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-surface">
                        <span class="block text-sm font-semibold text-strong">
                            {$_('setup.location.mode_manual', { default: 'Manual coordinates' })}
                        </span>
                        <span class="block text-xs text-muted">
                            {$_('settings.location.mode_manual_sub', { default: 'Pin exact latitude and longitude' })}
                        </span>
                    </span>
                </label>
            </div>
        </fieldset>

        {#if !locationAuto}
            <fieldset class="space-y-2 border-l-2 border-line-soft pl-4" data-setup-location-manual>
                <legend class="text-sm font-medium text-ink">
                    {$_('setup.location.coordinates_title', { default: 'Feeder coordinates' })}
                </legend>
                <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label for="setup-location-latitude" class="text-sm text-ink">
                        {$_('manual_observation.location.latitude', { default: 'Latitude' })}
                        <input
                            id="setup-location-latitude"
                            type="number"
                            min="-90"
                            max="90"
                            step="any"
                            value={latitudeText}
                            oninput={(event) => (latitudeText = event.currentTarget.value)}
                            class="input-base mt-1"
                            aria-invalid={!manualValid}
                            aria-describedby="setup-location-status"
                        />
                    </label>
                    <label for="setup-location-longitude" class="text-sm text-ink">
                        {$_('manual_observation.location.longitude', { default: 'Longitude' })}
                        <input
                            id="setup-location-longitude"
                            type="number"
                            min="-180"
                            max="180"
                            step="any"
                            value={longitudeText}
                            oninput={(event) => (longitudeText = event.currentTarget.value)}
                            class="input-base mt-1"
                            aria-invalid={!manualValid}
                            aria-describedby="setup-location-status"
                        />
                    </label>
                </div>
                <p
                    id="setup-location-status"
                    role={!manualValid ? 'alert' : 'status'}
                    class="text-xs leading-relaxed {!manualValid ? 'font-semibold text-status-fail' : 'text-muted'}"
                    data-setup-location-status
                >
                    {#if coordinates.error === 'range'}
                        {$_('manual_observation.location.invalid', { default: 'Latitude must be −90 to 90 and longitude −180 to 180.' })}
                    {:else if coordinates.error === 'incomplete' || coordinates.latitude === null}
                        {$_('setup.location.manual_required', { default: 'Enter both latitude and longitude, or switch to Auto-detect.' })}
                    {:else if geocodeLoading}
                        {$_('settings.location.resolving', { default: 'Looking up…' })}
                    {:else if geocodePlace}
                        {$_('setup.location.resolved_place', { values: { place: geocodePlace }, default: 'Resolved region: {place}' })}
                    {:else if geocodeFailed}
                        {$_('setup.location.resolve_offline', { default: 'Region name could not be looked up right now. Your coordinates will still be saved.' })}
                    {:else}
                        {$_('settings.location.resolve_empty', { default: 'No place name available for these coordinates' })}
                    {/if}
                </p>
            </fieldset>
        {:else if savedPlace}
            <p class="text-xs text-muted" data-setup-location-auto-place>
                {$_('setup.location.resolved_place', { values: { place: savedPlace }, default: 'Resolved region: {place}' })}
            </p>
        {/if}

        <div class="border-t border-line pt-4">
            <label for="setup-weather-units" class="text-sm font-medium text-ink">
                {$_('settings.location.weather_unit_system', { default: 'Weather units' })}
            </label>
            <select
                id="setup-weather-units"
                bind:value={weatherUnitSystem}
                disabled={busy}
                class="select-base mt-1"
            >
                <option value="metric">{$_('settings.location.metric', { default: 'Metric (°C, km/h, mm)' })}</option>
                <option value="imperial">{$_('settings.location.imperial', { default: 'Imperial (°F, mph, in)' })}</option>
                <option value="british">{$_('settings.location.british', { default: 'British (°C, mph, mm)' })}</option>
            </select>
            <p class="mt-1 text-xs text-muted">
                {$_('settings.units.desc', { default: 'For everyone who opens this install, not only this device.' })}
            </p>
        </div>
    </WizardLoadState>
</WizardStepLayout>
