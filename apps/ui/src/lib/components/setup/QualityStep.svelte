<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchSettings, updateSettings, type SettingsUpdate } from '../../api/settings';
    import { fetchInstalledModels } from '../../api/classifier';
    import { setupWizardStore } from '../../stores/setup_wizard.svelte';
    import { settingsPartPlace } from '../../settings/settings-place';
    import { settingsPartPath } from '../../settings/settings-route';
    import { storedMegabytesToGigabytes } from '../../settings/storage-budget';
    import WizardStepLayout from './WizardStepLayout.svelte';
    import { loadBlockedReason } from './continue-blocked';
    import WizardLoadState, { type WizardLoadStatus } from './WizardLoadState.svelte';

    type BirdFinderStatus = 'unknown' | 'installed' | 'missing';

    const STORAGE_PRESETS_MB = [0, 5120, 10240, 25600] as const;

    let hqSnapshots = $state(false);
    let cacheMaxSizeMb = $state(0);
    let savedCacheMaxSizeMb = $state(0);
    let birdFinderStatus = $state<BirdFinderStatus>('unknown');
    let loadState = $state<WizardLoadStatus>('loading');
    let busy = $state(false);

    let storageOptions = $derived.by(() => {
        const base = STORAGE_PRESETS_MB.map((mb) => ({
            value: mb,
            label: mb === 0
                ? $_('setup.quality.storage_unlimited', { default: 'Unlimited' })
                : $_('setup.quality.storage_preset_gb', {
                    values: { gb: storedMegabytesToGigabytes(mb) },
                    default: '{gb}\u00a0GB'
                })
        }));
        if (savedCacheMaxSizeMb > 0 && !(STORAGE_PRESETS_MB as readonly number[]).includes(savedCacheMaxSizeMb)) {
            const custom = {
                value: savedCacheMaxSizeMb,
                label: $_('setup.quality.storage_custom_gb', {
                    values: { gb: storedMegabytesToGigabytes(savedCacheMaxSizeMb) },
                    default: '{gb}\u00a0GB (current)'
                })
            };
            return [...base, custom].sort((a, b) => a.value - b.value);
        }
        return base;
    });

    async function load(): Promise<void> {
        loadState = 'loading';
        try {
            const [s, installed] = await Promise.all([
                fetchSettings(),
                fetchInstalledModels().catch(() => null)
            ]);
            hqSnapshots = s.media_cache_high_quality_event_snapshots ?? false;
            const maxMb = Number(s.media_cache_max_size_mb ?? 0);
            savedCacheMaxSizeMb = Number.isFinite(maxMb) && maxMb >= 0 ? Math.round(maxMb) : 0;
            cacheMaxSizeMb = savedCacheMaxSizeMb;
            if (installed !== null) {
                const hasFinder = installed.some(
                    (model) => model.metadata?.artifact_kind === 'crop_detector' && model.ready !== false
                );
                birdFinderStatus = hasFinder ? 'installed' : 'missing';
            } else {
                birdFinderStatus = 'unknown';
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

    async function save() {
        if (loadState !== 'ready') return;
        busy = true;
        try {
            const payload: SettingsUpdate = {
                media_cache_high_quality_event_snapshots: hqSnapshots
            };
            const updatingCap = hqSnapshots && cacheMaxSizeMb !== savedCacheMaxSizeMb;
            if (updatingCap) {
                payload.media_cache_max_size_mb = cacheMaxSizeMb;
            }
            await updateSettings(payload);
            if (updatingCap) {
                savedCacheMaxSizeMb = cacheMaxSizeMb;
            }
            await setupWizardStore.refresh();
            setupWizardStore.completeStep();
        } finally {
            busy = false;
        }
    }
</script>

<WizardStepLayout
    title={$_('setup.quality.title', { default: 'Best available snapshots' })}
    description={$_('setup.quality.description', {
        default: 'After each visit, YA-WAMF can choose the clearest frame from the recording and the best close-up of the bird.'
    })}
    showSkip
    canContinue={loadState === 'ready'}
    blockedReason={loadBlockedReason(loadState, $_)}
    {busy}
    onContinue={save}
>
    <WizardLoadState state={loadState} onRetry={load}>
        <label class="flex min-h-12 items-start gap-3 rounded-xl border border-line px-4 py-3 text-sm text-ink">
            <input type="checkbox" bind:checked={hqSnapshots} class="mt-0.5 h-5 w-5 shrink-0 rounded-sm border-line-strong text-accent focus:ring-focus" />
            <span>
                <span class="block font-semibold text-strong">
                    {$_('settings.data.cache_high_quality_event_snapshots', { default: 'Best available event snapshots' })}
                </span>
                <span class="mt-1 block leading-relaxed text-muted">
                    {$_('settings.data.cache_high_quality_event_snapshots_help', { default: 'After an event ends, choose the clearest main-stream frame and best crop available. The full frame is kept when a reliable crop cannot be made.' })}
                </span>
                <span class="mt-1.5 block text-xs leading-relaxed text-muted" data-setup-quality-storage-note>
                    {$_('settings.data.cache_high_quality_storage_note', { default: 'Each visit then also keeps full-resolution frames, often several MB, so set a storage limit if space is tight.' })}
                </span>
            </span>
        </label>

        {#if hqSnapshots}
            <div class="space-y-2 border-l-2 border-line-soft pl-4" data-setup-quality-storage-cap>
                <label for="setup-quality-storage-limit" class="block text-sm font-medium text-ink">
                    {$_('setup.quality.storage_limit_label', { default: 'Photo and video storage cap' })}
                </label>
                <select
                    id="setup-quality-storage-limit"
                    value={String(cacheMaxSizeMb)}
                    onchange={(event) => (cacheMaxSizeMb = Number(event.currentTarget.value))}
                    disabled={busy}
                    class="select-base"
                >
                    {#each storageOptions as opt (opt.value)}
                        <option value={String(opt.value)}>{opt.label}</option>
                    {/each}
                </select>
                <p class="text-xs leading-relaxed text-muted">
                    {$_('setup.quality.storage_limit_help', { default: 'Optional. When stored photos and video pass this size, the oldest are removed first.' })}
                </p>
            </div>
        {/if}

        {#if birdFinderStatus === 'installed'}
            <div class="flex items-start gap-2 rounded-lg bg-status-ok-soft p-3 text-xs leading-relaxed text-status-ok" role="status" data-setup-quality-finder="installed">
                <svg class="mt-0.5 h-4 w-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="m5 13 4 4L19 7" /></svg>
                <span>
                    {$_('setup.quality.finder_installed', { default: 'A bird finder is installed and ready to crop close-ups alongside Frigate’s tracking hints.' })}
                </span>
            </div>
        {:else if birdFinderStatus === 'missing'}
            <div class="space-y-2 rounded-lg bg-surface-raised p-3 text-xs leading-relaxed text-muted" role="status" data-setup-quality-finder="missing">
                <p>
                    {$_('setup.quality.finder_missing', {
                        values: { place: settingsPartPlace('models', $_) },
                        default: 'No bird finder is installed yet, so best-available snapshots will use Frigate’s tracking hints until you download one under {place}.'
                    })}
                </p>
                <button
                    type="button"
                    class="btn btn-ghost min-h-11 px-3 py-1.5 text-xs"
                    data-setup-quality-open-models
                    onclick={() => setupWizardStore.openSettings(settingsPartPath('models'))}
                >
                    {$_('setup.quality.open_models', { default: 'Open Models in Settings' })}
                </button>
            </div>
        {/if}
    </WizardLoadState>
</WizardStepLayout>
