<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { setupWizardStore, WIZARD_STEPS } from '../../stores/setup_wizard.svelte';
    import type { SetupSectionId, SetupSectionState, SetupSectionStatus } from '../../api/setup';
    import WizardStepLayout from './WizardStepLayout.svelte';
    import { reviewSettingsTargets, reviewStatusLabel, reviewStatusTone, type ReviewSettingsTarget } from './review-status';
    import { fetchClassifierStatus, type ClassifierStatus } from '../../api/classifier';
    import { classifierReadiness, reportedModelId } from '../../settings/model-readiness';
    import { settingsSectionName } from '../../settings/settings-place';
    import { settingsSectionPath } from '../../settings/settings-route';
    import { modelActivityStore } from '../../stores/model_activity.svelte';

    const STATUS_BADGE: Record<SetupSectionStatus, string> = {
        ok: 'bg-status-ok-soft text-status-ok',
        attention: 'bg-status-attention-soft text-status-attention',
        optional: 'bg-surface-raised text-muted'
    };

    let sections = $derived(setupWizardStore.setupState?.sections ?? []);

    // The classifier's own report, the one the model step reads, so both steps say the same state.
    let classifierStatus = $state.raw<ClassifierStatus | null>(null);
    // With work this app started on the model (a download begun on the model step), as every surface reads it.
    const modelReadiness = $derived(
        classifierStatus ? classifierReadiness(classifierStatus, modelActivityStore.phase(reportedModelId(classifierStatus))) : null
    );

    // Without it the row keeps the server's own finding, so a failed read claims nothing more.
    function readClassifier(): void {
        fetchClassifierStatus().then((status) => (classifierStatus = status)).catch(() => (classifierStatus = null));
    }

    onMount(() => {
        void setupWizardStore.refresh();
        readClassifier();
        // Work on the model is the server's to report; when it ends, the model is read again.
        return modelActivityStore.watch(() => {
            void setupWizardStore.refresh();
            readClassifier();
        });
    });

    function openSection(section: SetupSectionId): void {
        const step = WIZARD_STEPS.find((s) => s.section === section);
        if (step) setupWizardStore.openFromReview(step.id);
    }

    function sectionLabel(section: SetupSectionId): string {
        const labels: Record<SetupSectionId, string> = {
            account: $_('setup.account.title', { default: 'Owner account' }),
            connection: $_('setup.connection.title', { default: 'Frigate & MQTT connection' }),
            cameras: $_('setup.cameras.title', { default: 'Cameras' }),
            location: $_('setup.location.title', { default: 'Location and units' }),
            model: $_('setup.model.title', { default: 'Model and hardware' }),
            quality: $_('setup.quality.title', { default: 'Best available snapshots' }),
            integrations: $_('setup.integrations.title', { default: 'Integrations' })
        };
        return labels[section];
    }

    function openSettingsTarget(target: ReviewSettingsTarget): void {
        setupWizardStore.openSettings(settingsSectionPath(target));
    }

    function sectionDetail(section: SetupSectionState): string {
        const values = section.detail_values ?? {};
        const text = (key: string): string => String(values[key] ?? '');
        switch (section.detail_code) {
            case 'account_password_protected':
                return $_('setup.review.detail.account_password_protected', { default: 'Password protected' });
            case 'account_auth_disabled':
                return $_('setup.review.detail.account_auth_disabled', { default: 'Authentication disabled' });
            case 'account_not_configured':
                return $_('setup.review.detail.account_not_configured', { default: 'Not configured' });
            case 'connection_ready':
            case 'connection_connected':
                return text('url');
            case 'connection_unreachable': {
                const unreachableLabels: Record<string, string> = {
                    mqtt: $_('setup.review.detail.mqtt_broker', { default: 'MQTT broker' }),
                    frigate: $_('setup.review.detail.frigate', { default: 'Frigate' })
                };
                const items = text('items').split(',').filter(Boolean).map((item) => unreachableLabels[item] ?? item);
                return $_('setup.review.detail.connection_unreachable', { values: { items: items.join(', ') }, default: `Could not reach: ${items.join(', ')}. Check the addresses and that both are running.` });
            }
            case 'connection_missing': {
                const itemLabels: Record<string, string> = {
                    frigate_url: $_('setup.review.detail.frigate_url', { default: 'Frigate URL' }),
                    mqtt_broker: $_('setup.review.detail.mqtt_broker', { default: 'MQTT broker' }),
                    mqtt_username: $_('setup.review.detail.mqtt_username', { default: 'MQTT username' }),
                    mqtt_password: $_('setup.review.detail.mqtt_password', { default: 'MQTT password' })
                };
                const items = text('items').split(',').filter(Boolean).map((item) => itemLabels[item] ?? item);
                return $_('setup.review.detail.connection_missing', { values: { items: items.join(', ') }, default: `Set ${items.join(', ')}` });
            }
            case 'cameras_count':
                return $_('setup.review.detail.cameras_count', { values: { count: Number(values.count ?? 0) }, default: '{count, plural, one {# camera} other {# cameras}}' });
            case 'cameras_all':
                return $_('setup.review.detail.cameras_all', { default: 'All cameras' });
            case 'location_auto':
                return $_('setup.review.detail.location_auto', { default: 'Auto-detect' });
            case 'location_auto_resolved':
                return $_('setup.review.detail.location_auto_resolved', { values: { place: text('place') }, default: 'Auto-detect ({place})' });
            case 'location_manual_place':
                return text('place');
            case 'location_manual_coords':
                return text('coords');
            case 'location_missing':
                return $_('setup.review.detail.location_missing', { default: 'Enter latitude and longitude' });
            case 'model_wrong_kind':
                return $_('setup.review.detail.model_wrong_kind', { default: 'A bird finder is chosen where a model that names birds is needed' });
            case 'model_retired':
                return $_('setup.review.detail.model_retired', { default: 'The saved model is no longer offered' });
            case 'model_missing':
                return text('model')
                    ? $_('setup.review.detail.model_missing', { values: { model: text('model') }, default: '{model} is not on this install, so nothing is naming birds yet.' })
                    : $_('setup.review.detail.model_missing_bundled', { default: 'The bundled model is not on this install, so nothing is naming birds yet.' });
            case 'model_failed':
                return text('model')
                    ? $_('setup.review.detail.model_failed', { values: { model: text('model') }, default: '{model} is installed but could not be loaded, so nothing is naming birds.' })
                    : $_('setup.review.detail.model_failed_bundled', { default: 'The bundled model is installed but could not be loaded, so nothing is naming birds.' });
            case 'model_loading':
            case 'model_ready':
            case 'model_running':
                return text('model') || $_('setup.review.detail.model_bundled', { default: 'Bundled model' });
            case 'model_selected':
                return text('model');
            case 'model_fallback':
                return $_('setup.review.detail.model_fallback', { default: 'Built-in model, used as a fallback' });
            case 'quality_best':
                return $_('setup.review.detail.quality_best', { default: 'Best available snapshots' });
            case 'quality_standard':
                return $_('setup.review.detail.quality_standard', { default: 'Standard snapshots' });
            case 'integrations_incomplete': {
                const incomplete = text('incomplete');
                const configured = text('configured');
                const needs = $_('setup.review.detail.integrations_needs', { values: { integrations: incomplete }, default: `Needs setup: ${incomplete}` });
                return configured
                    ? `${needs} · ${$_('setup.review.detail.integrations_configured', { values: { integrations: configured }, default: `Configured: ${configured}` })}`
                    : needs;
            }
            case 'integrations_configured':
                return $_('setup.review.detail.integrations_configured', { values: { integrations: text('configured') }, default: `Configured: ${text('configured')}` });
            case 'integrations_birdnet_listening':
                return $_('setup.review.detail.integrations_birdnet_listening', { default: 'BirdNET-Go is listening over MQTT, with no URL to check it' });
            case 'integrations_none':
                return $_('setup.review.detail.integrations_none', { default: 'None enabled' });
            default:
                return section.detail ?? '';
        }
    }
</script>

<WizardStepLayout
    title={$_('setup.review.title', { default: 'Review setup' })}
    description={$_('setup.review.description', {
        default: 'Here is where each section stands. Jump into any one to change it; nothing else is affected.'
    })}
    showBack={setupWizardStore.mode === 'first_run'}
    canContinue={sections.length > 0}
    continueLabel={setupWizardStore.mode === 'first_run'
        ? $_('setup.review.finish', { default: 'Finish' })
        : $_('setup.review.done', { default: 'Done' })}
    onContinue={() => setupWizardStore.close()}
>
    {#if setupWizardStore.refreshing && sections.length === 0}
        <div role="status" class="flex min-h-28 items-center justify-center gap-3 text-sm text-muted">
            <span class="h-5 w-5 animate-spin rounded-full border-2 border-accent-line/30 border-t-accent" aria-hidden="true"></span>
            {$_('setup.review.loading', { default: 'Checking the saved setup…' })}
        </div>
    {:else if setupWizardStore.refreshFailed && sections.length === 0}
        <div role="alert" class="space-y-3 border-l-2 border-status-fail-line bg-status-fail-soft px-4 py-3 text-sm text-status-fail">
            <p>{$_('setup.review.load_failed', { default: 'The setup summary could not be loaded. Your saved settings were not changed.' })}</p>
            <button type="button" class="btn btn-secondary min-h-11 px-4 py-2" onclick={() => setupWizardStore.refresh()}>
                {$_('setup.review.retry', { default: 'Retry summary' })}
            </button>
        </div>
    {:else}
    {#if setupWizardStore.refreshFailed}
        <div role="alert" class="flex flex-wrap items-center justify-between gap-2 border-l-2 border-status-attention-line bg-status-attention-soft px-3 py-2 text-sm text-status-attention">
            <span>{$_('setup.review.stale', { default: 'Showing the last setup summary because the latest refresh failed.' })}</span>
            <button type="button" class="btn btn-ghost min-h-11 px-3 py-2" onclick={() => setupWizardStore.refresh()}>{$_('common.retry', { default: 'Retry' })}</button>
        </div>
    {/if}
    <ul class="divide-y divide-line border-y border-line">
        {#each sections as section}
            {@const settingsTargets = reviewSettingsTargets(section)}
            <li class="flex flex-wrap items-center justify-between gap-3 p-3">
                <div class="min-w-0 flex-1">
                    <p class="text-sm font-medium text-strong">{sectionLabel(section.id)}</p>
                    {#if sectionDetail(section)}
                        <p class="wrap-break-word text-xs leading-relaxed text-muted">{sectionDetail(section)}</p>
                    {/if}
                </div>
                <div class="flex shrink-0 flex-wrap items-center gap-2">
                    <span class="rounded-full px-2 py-0.5 text-xs font-semibold {STATUS_BADGE[reviewStatusTone(section, modelReadiness)]}" data-setup-status={section.detail_code ?? section.status} data-setup-tone={reviewStatusTone(section, modelReadiness)} data-setup-readiness={section.id === 'model' ? modelReadiness ?? undefined : undefined}>{reviewStatusLabel(section, $_, modelReadiness)}</span>
                    {#each settingsTargets as target (target)}
                        <button
                            type="button"
                            class="btn btn-secondary px-3 py-1.5 text-xs"
                            data-setup-open-settings={settingsSectionPath(target)}
                            onclick={() => openSettingsTarget(target)}
                        >
                            {settingsTargets.length === 1
                                ? $_('setup.review.open_in_settings', { default: 'Open in Settings' })
                                : $_('setup.review.open_section_in_settings', {
                                    values: { section: settingsSectionName(target, $_) },
                                    default: 'Open {section}'
                                })}
                        </button>
                    {/each}
                    <button type="button" class="btn btn-ghost px-3 py-1.5 text-xs" onclick={() => openSection(section.id)}>
                        {$_('setup.review.edit', { default: 'Review' })}
                    </button>
                </div>
            </li>
        {/each}
    </ul>
    {/if}
</WizardStepLayout>
