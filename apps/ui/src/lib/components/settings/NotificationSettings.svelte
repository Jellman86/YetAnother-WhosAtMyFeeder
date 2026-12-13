<script lang="ts">
    import SettingsSubheading from './_primitives/SettingsSubheading.svelte';
    import { _ } from 'svelte-i18n';
    import { notificationLinkPreview, type NotificationLinkTarget } from '../../settings/notification-link';
    import { searchSpecies, type SearchResult } from '../../api';
    import type { BlockedSpeciesEntry, NotificationSpeciesFilterMode } from '../../api/settings';
    import {
        buildBlockedSpeciesEntry,
        formatBlockedSpeciesLabel,
        mergeBlockedSpeciesEntries,
    } from '../../settings/blocked-species';
    import { followSpeciesEntryNames } from '../../settings/species-entry-names.svelte';
    import SettingsCard from './_primitives/SettingsCard.svelte';
    import SettingsToggle from './_primitives/SettingsToggle.svelte';
    import SettingsRow from './_primitives/SettingsRow.svelte';
    import NotificationPolicySentence from './NotificationPolicySentence.svelte';
    import { NOTIFICATION_CHANNELS_SECTION_ID, type PolicyChannel } from '../../settings/notification-policy';
    import { requestErrorMessage } from '../../settings/error-message';
    import FieldRefusal from './_primitives/FieldRefusal.svelte';
    import AdvancedSection from './_primitives/AdvancedSection.svelte';
    import { settingsSectionName } from '../../settings/settings-place';
    import { NOTIFICATION_CUSTOM_RULES_ID } from '../../settings/notification-policy';
    import { settingsFieldErrorLookup } from '../../settings/field-error-context';
    import { LANGUAGES } from '../../i18n/languages';

    // Alerts' rules: when to notify, as one sentence (the section's first screen), and the cooldown,
    // language, link and species filter (under More options). Channels are their own component.
    let {
        // Global filters
        notifyMinConfidence = $bindable(0.7),
        notifyAudioOnly = $bindable(false),
        filterSpeciesMode = $bindable<NotificationSpeciesFilterMode>('none'),
        filterSpeciesEntries = $bindable<BlockedSpeciesEntry[]>([]),
        legacySpeciesWhitelist = $bindable<string[]>([]),
        notifyMode = $bindable<'silent' | 'final' | 'standard' | 'realtime' | 'custom'>('standard'),
        notifyOnInsert = $bindable(true),
        notifyOnUpdate = $bindable(false),
        notifyDelayUntilVideo = $bindable(false),
        notifyVideoFallbackTimeout = $bindable(45),
        notifyCooldownMinutes = $bindable(0),
        cameraOfflineEnabled = $bindable(false),
        cameraOfflineGraceSeconds = $bindable(120),
        cameraOfflineNotifyRecovery = $bindable(true),
        notificationLanguage = $bindable('en'),
        instanceUrl = $bindable(''),
        linkTarget = $bindable<NotificationLinkTarget>('yawamf'),
        frigateExternalUrl = '',
        onOpenConnection = () => {},
        channels,
        region
    }: {
        notifyMinConfidence: number;
        notifyAudioOnly: boolean;
        filterSpeciesMode: NotificationSpeciesFilterMode;
        filterSpeciesEntries: BlockedSpeciesEntry[];
        legacySpeciesWhitelist: string[];
        notifyMode: 'silent' | 'final' | 'standard' | 'realtime' | 'custom';
        notifyOnInsert: boolean;
        notifyOnUpdate: boolean;
        notifyDelayUntilVideo: boolean;
        notifyVideoFallbackTimeout: number;
        notifyCooldownMinutes: number;
        cameraOfflineEnabled?: boolean;
        cameraOfflineGraceSeconds?: number;
        cameraOfflineNotifyRecovery?: boolean;
        notificationLanguage: string;
        instanceUrl: string;
        linkTarget: NotificationLinkTarget;
        frigateExternalUrl?: string;
        /** Opens Connection, where the Frigate public URL is set. */
        onOpenConnection?: () => void;
        /** The channels set up, as the sentence names them. */
        channels: PolicyChannel[];
        /** The sentence on the section's first screen, or the details under More options. */
        region: 'main' | 'more';
    } = $props();

    const fieldErrors = settingsFieldErrorLookup();
    const instanceUrlRefusal = $derived(fieldErrors?.errorFor('notifications_instance_url'));
    const cameraOfflineGraceRefusal = $derived(fieldErrors?.errorFor('notifications_camera_offline_grace_seconds'));

    const CAMERA_OFFLINE_GRACE_PRESETS = [60, 120, 300, 900] as const;
    const isCustomCameraOfflineGrace = $derived(
        !CAMERA_OFFLINE_GRACE_PRESETS.includes(cameraOfflineGraceSeconds as (typeof CAMERA_OFFLINE_GRACE_PRESETS)[number])
    );
    const hasEnabledChannel = $derived(channels.some((channel) => channel.enabled && channel.configured));

    const linkPreview = $derived(notificationLinkPreview(linkTarget, instanceUrl, frigateExternalUrl));
    const frigateUrlMissing = $derived(linkTarget === 'frigate' && frigateExternalUrl.trim() === '');


    let speciesSearchQuery = $state('');
    let speciesSearchResults = $state<SearchResult[]>([]);
    let speciesSearchLoading = $state(false);
    let speciesSearchError = $state('');

    function applyPreset(mode: typeof notifyMode) {
        if (mode === 'silent') {
            notifyOnInsert = false;
            notifyOnUpdate = false;
            notifyDelayUntilVideo = false;
            return;
        }
        if (mode === 'final') {
            notifyOnInsert = true;
            notifyOnUpdate = false;
            notifyDelayUntilVideo = true;
            return;
        }
        if (mode === 'realtime') {
            notifyOnInsert = true;
            notifyOnUpdate = true;
            notifyDelayUntilVideo = false;
            return;
        }
        if (mode === 'standard') {
            notifyOnInsert = true;
            notifyOnUpdate = false;
            notifyDelayUntilVideo = false;
        }
    }

    let rememberedCustomRules: { insert: boolean; update: boolean; video: boolean } | null = null;

    function setMode(mode: typeof notifyMode) {
        if (notifyMode === 'custom' && mode !== 'custom') {
            rememberedCustomRules = {
                insert: notifyOnInsert,
                update: notifyOnUpdate,
                video: notifyDelayUntilVideo
            };
        }
        notifyMode = mode;
        if (mode !== 'custom') {
            applyPreset(mode);
        } else if (rememberedCustomRules) {
            notifyOnInsert = rememberedCustomRules.insert;
            notifyOnUpdate = rememberedCustomRules.update;
            notifyDelayUntilVideo = rememberedCustomRules.video;
            rememberedCustomRules = null;
        }
    }

    // The triggers custom rules use. The backend reads them only in custom mode (every other choice
    // in the sentence decides for itself; backend/tests/test_notification_custom_rules_contract.py
    // pins that), so they can be changed only once custom rules is the choice.
    const customRules = $derived(notifyMode === 'custom');
    function setCustomRule(rule: 'insert' | 'update' | 'video', on: boolean): void {
        if (!customRules) return;
        if (rule === 'insert') notifyOnInsert = on;
        else if (rule === 'update') notifyOnUpdate = on;
        else notifyDelayUntilVideo = on;
    }

    const speciesFilterSectionId = 'notification-species-filter-section';
    // What the cooldown goes back to when switched on again; ten minutes the first time.
    // svelte-ignore state_referenced_locally
    let lastCooldownMinutes = $state(notifyCooldownMinutes > 0 ? notifyCooldownMinutes : 10);

    const speciesFilterCount = $derived(
        filterSpeciesEntries.length +
            (filterSpeciesMode === 'whitelist' ? legacySpeciesWhitelist.length : 0)
    );


    function setSpeciesFilterMode(mode: NotificationSpeciesFilterMode) {
        filterSpeciesMode = mode;
        speciesSearchQuery = '';
        speciesSearchResults = [];
        speciesSearchError = '';
        if (mode === 'none') {
            filterSpeciesEntries = [];
            legacySpeciesWhitelist = [];
        }
    }

    const filterSpeciesNames = followSpeciesEntryNames(() => filterSpeciesEntries);

    function speciesEntryKey(entry: BlockedSpeciesEntry): string {
        if (entry.taxa_id != null) return `taxa:${entry.taxa_id}`;
        if (entry.scientific_name) return `scientific:${entry.scientific_name.toLocaleLowerCase()}`;
        if (entry.common_name) return `common:${entry.common_name.toLocaleLowerCase()}`;
        return 'empty';
    }

    function addSpeciesFilterResult(result: SearchResult) {
        const entry = buildBlockedSpeciesEntry(result);
        if (!entry) return;
        filterSpeciesEntries = mergeBlockedSpeciesEntries([...filterSpeciesEntries, entry]);
        speciesSearchQuery = '';
        speciesSearchResults = [];
        speciesSearchError = '';
    }

    function removeSpeciesFilterEntry(entry: BlockedSpeciesEntry) {
        const key = speciesEntryKey(entry);
        filterSpeciesEntries = filterSpeciesEntries.filter((candidate) => speciesEntryKey(candidate) !== key);
    }

    function removeLegacySpeciesWhitelist(species: string) {
        legacySpeciesWhitelist = legacySpeciesWhitelist.filter((candidate) => candidate !== species);
    }

    function getResultNames(result: SearchResult) {
        const common = result.common_name?.trim() || null;
        const scientific = result.scientific_name?.trim() || null;
        const fallback = result.display_name || result.id;
        if (common && scientific && common !== scientific) {
            return { primary: common, secondary: scientific };
        }
        return { primary: common || scientific || fallback, secondary: null };
    }

    const speciesFilterListTitle = $derived(
        filterSpeciesMode === 'blacklist'
            ? $_('settings.notifications.species_filter_blacklist_list')
            : $_('settings.notifications.species_filter_whitelist_list')
    );

    $effect(() => {
        const query = speciesSearchQuery.trim();
        if (filterSpeciesMode === 'none' || query.length < 2) {
            speciesSearchResults = [];
            speciesSearchLoading = false;
            speciesSearchError = '';
            return;
        }

        speciesSearchLoading = true;
        const timeout = setTimeout(async () => {
            try {
                speciesSearchResults = await searchSpecies(query, 20, true);
                speciesSearchError = '';
            } catch (error) {
                speciesSearchResults = [];
                speciesSearchError = requestErrorMessage(error, $_('settings.notifications.species_filter_search_failed'));
            } finally {
                speciesSearchLoading = false;
            }
        }, 250);

        return () => {
            clearTimeout(timeout);
        };
    });
</script>

<!-- When to notify, as one sentence, on the section's first screen; the cooldown, language, link
 and species filter under More options. The sentence's species and channels are links to them. -->
{#if region === 'main'}
<SettingsCard id="settings-group-notifications-global-filters" title={$_('settings.notifications.global_filters')}>
        <!-- Delivery policy as one sentence; every slot is editable in place -->
        <NotificationPolicySentence
            mode={notifyMode}
            onModeChange={setMode}
            minConfidence={notifyMinConfidence}
            onMinConfidenceChange={(value) => (notifyMinConfidence = value)}
            videoFallbackTimeout={notifyVideoFallbackTimeout}
            onVideoFallbackChange={(value) => (notifyVideoFallbackTimeout = value)}
            audioOnly={notifyAudioOnly}
            onAudioOnlyChange={(value) => (notifyAudioOnly = value)}
            speciesMode={filterSpeciesMode}
            speciesCount={speciesFilterCount}
            speciesSectionId={speciesFilterSectionId}
            {channels}
            channelsSectionId={NOTIFICATION_CHANNELS_SECTION_ID}
        />

        <!-- The triggers custom rules use. Closed until wanted: the choices in the sentence cover most owners. -->
        <AdvancedSection
            id={NOTIFICATION_CUSTOM_RULES_ID}
            title={$_('settings.notifications.custom_rules.title', { default: 'Custom rules' })}
        >
            <!-- What the switches are, and why they cannot be changed outside custom rules. -->
            <p id="notifications-custom-rules-why" class="max-w-prose text-sm leading-relaxed text-muted" data-custom-rules-note={customRules ? 'active' : 'inactive'}>
                {customRules
                    ? $_('settings.notifications.custom_rules.active', { default: 'Your own triggers. A visit sends at most one alert, so these cannot repeat an alert as a visit changes: choose every update in the sentence above for that.' })
                    : $_('settings.notifications.custom_rules.desc', { default: 'These switches can be changed only with custom rules. The other choices in the sentence above set their own start and update triggers and match the video wait to the choice. Choose custom rules there to edit these.' })}
            </p>
            <SettingsRow
                labelId="setting-notify-on-insert"
                label={$_('settings.notifications.custom_rules.on_insert', { default: 'When a visit starts' })}
                description={$_('settings.notifications.custom_rules.on_insert_desc', { default: 'Sends the alert when Frigate first reports the visit, if its name is sure enough by then.' })}
            >
                <SettingsToggle
                    checked={notifyOnInsert}
                    labelledBy="setting-notify-on-insert"
                    disabled={!customRules}
                    describedBy="notifications-custom-rules-why"
                    srLabel={$_('settings.notifications.custom_rules.on_insert', { default: 'When a visit starts' })}
                    onchange={(on) => setCustomRule('insert', on)}
                />
            </SettingsRow>
            <SettingsRow
                labelId="setting-notify-on-update"
                label={$_('settings.notifications.custom_rules.on_update', { default: 'Later, if no alert has gone' })}
                description={$_('settings.notifications.custom_rules.on_update_desc', { default: 'Sends the one alert when Frigate later updates the visit, if none went at the start: the switch above is off, or the name was not sure enough yet. It never sends a second alert.' })}
            >
                <SettingsToggle
                    checked={notifyOnUpdate}
                    labelledBy="setting-notify-on-update"
                    disabled={!customRules}
                    describedBy="notifications-custom-rules-why"
                    srLabel={$_('settings.notifications.custom_rules.on_update', { default: 'Later, if no alert has gone' })}
                    onchange={(on) => setCustomRule('update', on)}
                />
            </SettingsRow>
            <SettingsRow
                labelId="setting-notify-delay-video"
                label={$_('settings.notifications.custom_rules.delay_video', { default: 'Wait for the video check' })}
                description={$_('settings.notifications.custom_rules.delay_video_desc', { values: { section: settingsSectionName('identification', $_) }, default: 'Holds the alert until the video check has confirmed the name, or for the seconds below if it never answers. Needs video checks on, in {section}.' })}
            >
                <!-- The seconds sit under the words they belong to, so the control column holds only
                     the switch and the row keeps the card's measure, as the rows above it do. -->
                {#snippet below()}
                    {#if notifyDelayUntilVideo}
                        <div class="flex flex-wrap items-center gap-2">
                            <input
                                id="notification-video-fallback"
                                type="number"
                                min="0"
                                step="5"
                                value={notifyVideoFallbackTimeout}
                                oninput={(event) => (notifyVideoFallbackTimeout = Math.max(0, Math.floor(Number(event.currentTarget.value) || 0)))}
                                disabled={!customRules}
                                class="input-base min-h-11 w-24"
                                aria-labelledby="notification-video-fallback-label notification-video-fallback-unit"
                            />
                            <span id="notification-video-fallback-label" class="sr-only">{$_('settings.notifications.video_fallback_timeout')}</span>
                            <span id="notification-video-fallback-unit" class="text-sm text-muted">{$_('settings.notifications.video_fallback_seconds')}</span>
                        </div>
                    {/if}
                {/snippet}
                <SettingsToggle
                    checked={notifyDelayUntilVideo}
                    labelledBy="setting-notify-delay-video"
                    disabled={!customRules}
                    describedBy="notifications-custom-rules-why"
                    srLabel={$_('settings.notifications.custom_rules.delay_video', { default: 'Wait for the video check' })}
                    onchange={(on) => setCustomRule('video', on)}
                />
            </SettingsRow>
        </AdvancedSection>

        <SettingsRow
            labelId="setting-camera-offline-alerts"
            label={$_('settings.notifications.camera_offline.title', { default: 'Offline camera alerts' })}
            description={$_('settings.notifications.camera_offline.desc', { default: 'Send an alert through your enabled channels when Frigate stops receiving frames from a camera.' })}
        >
            {#snippet below()}
                {#if cameraOfflineEnabled}
                    <div class="mt-2 space-y-3 rounded-xl border border-line-soft bg-surface-raised p-3" data-camera-offline-options>
                        <div class="space-y-1.5">
                            <label for="camera-offline-grace-seconds" class="block text-xs font-medium text-strong">
                                {$_('settings.notifications.camera_offline.grace_label', { default: 'Wait before alerting' })}
                            </label>
                            <select
                                id="camera-offline-grace-seconds"
                                class="select-base min-h-11 w-full sm:w-auto"
                                value={String(cameraOfflineGraceSeconds)}
                                aria-describedby={cameraOfflineGraceRefusal ? 'camera-offline-grace-seconds-error' : undefined}
                                aria-invalid={cameraOfflineGraceRefusal && !cameraOfflineGraceRefusal.conflict ? 'true' : undefined}
                                onchange={(event) => {
                                    const parsed = Number.parseInt(event.currentTarget.value, 10);
                                    if (Number.isFinite(parsed)) {
                                        cameraOfflineGraceSeconds = parsed;
                                    }
                                }}
                            >
                                <option value="60">{$_('settings.notifications.camera_offline.grace_60', { default: '1 minute' })}</option>
                                <option value="120">{$_('settings.notifications.camera_offline.grace_120', { default: '2 minutes (default)' })}</option>
                                <option value="300">{$_('settings.notifications.camera_offline.grace_300', { default: '5 minutes' })}</option>
                                <option value="900">{$_('settings.notifications.camera_offline.grace_900', { default: '15 minutes' })}</option>
                                {#if isCustomCameraOfflineGrace}
                                    <option value={String(cameraOfflineGraceSeconds)}>
                                        {$_('settings.notifications.camera_offline.grace_custom', {
                                            values: { seconds: cameraOfflineGraceSeconds },
                                            default: '{seconds} seconds'
                                        })}
                                    </option>
                                {/if}
                            </select>
                            <FieldRefusal id="camera-offline-grace-seconds-error" refusal={cameraOfflineGraceRefusal} />
                        </div>

                        <div class="flex min-h-11 items-center justify-between gap-3">
                            <span id="camera-offline-notify-recovery-label" class="text-sm text-ink">
                                {$_('settings.notifications.camera_offline.recovery_label', { default: 'Also notify when the camera comes back online' })}
                            </span>
                            <SettingsToggle
                                id="camera-offline-notify-recovery"
                                checked={cameraOfflineNotifyRecovery}
                                labelledBy="camera-offline-notify-recovery-label"
                                srLabel={$_('settings.notifications.camera_offline.recovery_label', { default: 'Also notify when the camera comes back online' })}
                                onchange={(on) => (cameraOfflineNotifyRecovery = on)}
                            />
                        </div>

                        {#if !hasEnabledChannel}
                            <p class="text-xs text-muted" data-camera-offline-no-channels>
                                {$_('settings.notifications.camera_offline.no_channels', { default: 'Turn on at least one notification channel below to receive camera alerts.' })}
                            </p>
                        {/if}
                    </div>
                {/if}
            {/snippet}
            <SettingsToggle
                id="camera-offline-enabled"
                checked={cameraOfflineEnabled}
                labelledBy="setting-camera-offline-alerts"
                srLabel={$_('settings.notifications.camera_offline.title', { default: 'Offline camera alerts' })}
                onchange={(on) => (cameraOfflineEnabled = on)}
            />
        </SettingsRow>
</SettingsCard>
{:else}
<SettingsCard id="settings-group-notifications-details" nested title={$_('settings.notifications.details_title', { default: 'Cooldown, language, links and species' })}>

        <!-- Off is zero minutes: a switch says so instead of asking for "0 to disable". -->
        <div class="settings-row space-y-3 md:grid md:settings-row-columns md:items-start md:gap-x-8 md:space-y-0" data-settings-row data-notification-cooldown>
            <div class="min-w-0">
                <span id="notification-cooldown-label" class="block text-base font-semibold text-slate-900 dark:text-white">{$_('settings.notifications.cooldown')}</span>
                <span class="mt-1 block max-w-prose text-sm leading-snug text-slate-600 dark:text-slate-400">{$_('settings.notifications.cooldown_desc')}</span>
                <!-- The minutes sit under the words they belong to, so the control column holds only
                     the switch and the row keeps its full measure whether the cooldown is on or off. -->
                {#if notifyCooldownMinutes > 0}
                    <div class="mt-3 flex flex-wrap items-center gap-2">
                        <input
                            id="notification-cooldown-minutes"
                            type="number"
                            min="1"
                            step="1"
                            value={notifyCooldownMinutes}
                            oninput={(event) => {
                                const minutes = Math.max(1, Math.floor(Number(event.currentTarget.value) || 1));
                                notifyCooldownMinutes = minutes;
                                lastCooldownMinutes = minutes;
                            }}
                            onblur={(event) => {
                                // Show what will be saved: whole minutes, at least one.
                                event.currentTarget.value = String(notifyCooldownMinutes);
                            }}
                            class="input-base min-h-11 w-24"
                            aria-labelledby="notification-cooldown-label notification-cooldown-unit"
                        />
                        <span id="notification-cooldown-unit" class="text-sm text-slate-600 dark:text-slate-400">{$_('settings.notifications.cooldown_unit')}</span>
                    </div>
                {/if}
            </div>
            <div class="min-w-0">
                <SettingsToggle
                    checked={notifyCooldownMinutes > 0}
                    labelledBy="notification-cooldown-label"
                    srLabel={$_('settings.notifications.cooldown')}
                    onchange={(on) => (notifyCooldownMinutes = on ? lastCooldownMinutes : 0)}
                />
            </div>
        </div>

        <!-- Notification Language -->
        <div class="settings-row space-y-2 md:grid md:settings-row-columns md:items-start md:gap-x-8 md:space-y-0" data-settings-row>
            <div class="min-w-0">
                <label for="notification-language" class="block text-base font-semibold text-slate-900 dark:text-white">{$_('settings.notifications.notification_language')}</label>
                <p id="notification-language-desc" class="mt-1 max-w-prose text-sm text-slate-600 dark:text-slate-400">{$_('settings.notifications.notification_language_desc')}</p>
            </div>
            <select
                id="notification-language"
                bind:value={notificationLanguage}
                aria-describedby="notification-language-desc"
                class="select-base min-h-11 w-full"
            >
                <!-- The server writes notifications, and it has words only for published languages. -->
                {#each LANGUAGES as { code, name } (code)}
                    <option value={code}>{name}</option>
                {/each}
            </select>
        </div>

        <!-- Instance address: where notifications link back to -->
        <div class="settings-row space-y-2 md:grid md:settings-row-columns md:items-start md:gap-x-8 md:space-y-0" data-settings-row>
            <div class="min-w-0">
                <label for="notification-instance-url" class="block text-base font-semibold text-slate-900 dark:text-white">{$_('settings.notifications.instance_url')}</label>
                <p id="notification-instance-url-hint" class="mt-1 max-w-prose text-sm text-slate-600 dark:text-slate-400">{$_('settings.notifications.instance_url_desc')}</p>
            </div>
            <div class="min-w-0">
                <input
                    id="notification-instance-url"
                    type="url"
                    bind:value={instanceUrl}
                    placeholder={$_('settings.notifications.instance_url_placeholder')}
                    aria-describedby={instanceUrlRefusal ? 'notification-instance-url-hint notification-instance-url-error' : 'notification-instance-url-hint'}
                    aria-invalid={instanceUrlRefusal && !instanceUrlRefusal.conflict ? 'true' : undefined}
                    class="input-base min-h-11 w-full"
                />
                <FieldRefusal id="notification-instance-url-error" refusal={instanceUrlRefusal} />
            </div>
        </div>

        <!-- Where the notification link opens -->
        <div>
            <div class="mb-3"><SettingsSubheading id="notification-link-opens" size="label">{$_('settings.notifications.link_opens')}</SettingsSubheading></div>
            <div class="space-y-1" role="radiogroup" aria-label={$_('settings.notifications.link_opens')}>
                <label class="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-2 py-2 text-left hover:bg-surface-raised has-focus-visible:ring-2 has-focus-visible:ring-focus">
                    <input class="mt-1 h-4 w-4 shrink-0 accent-brand-600" type="radio" name="notification-link-target" value="yawamf" bind:group={linkTarget} />
                    <span class="min-w-0">
                        <span class="block text-sm font-medium text-slate-900 dark:text-white">{$_('settings.notifications.link_opens_yawamf')}</span>
                        <span class="mt-0.5 block text-sm leading-snug text-slate-600 dark:text-slate-400">{$_('settings.notifications.link_opens_yawamf_desc')}</span>
                        <span class="mt-0.5 block text-sm leading-snug text-slate-600 dark:text-slate-400">{$_('settings.notifications.link_opens_yawamf_req')}</span>
                    </span>
                </label>
                <label class="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-2 py-2 text-left hover:bg-surface-raised has-focus-visible:ring-2 has-focus-visible:ring-focus">
                    <input class="mt-1 h-4 w-4 shrink-0 accent-brand-600" type="radio" name="notification-link-target" value="frigate" bind:group={linkTarget} />
                    <span class="min-w-0">
                        <span class="block text-sm font-medium text-slate-900 dark:text-white">{$_('settings.notifications.link_opens_frigate')}</span>
                        <span class="mt-0.5 block text-sm leading-snug text-slate-600 dark:text-slate-400">{$_('settings.notifications.link_opens_frigate_desc')}</span>
                        <span class="mt-0.5 block text-sm leading-snug text-slate-600 dark:text-slate-400">{$_('settings.notifications.link_opens_frigate_req')}</span>
                    </span>
                </label>
            </div>
            {#if frigateUrlMissing}
                <div class="mt-3 flex flex-wrap items-center justify-between gap-3 text-sm text-attention-800 dark:text-attention-200" role="status">
                    <span>{$_('settings.notifications.link_frigate_url_missing')}</span>
                    <button type="button" class="btn btn-ghost text-xs" onclick={onOpenConnection}>{$_('settings.notifications.link_open_connection', { default: 'Open Connection' })}</button>
                </div>
            {/if}
            <div class="mt-4 grid gap-1 text-xs">
                <!-- One space between the words and what follows them, as in a sentence. -->
                <div class="flex flex-wrap gap-x-1 gap-y-1">
                    <span class="text-slate-600 dark:text-slate-400">{$_('settings.notifications.link_preview_telegram')}</span>
                    {#if linkPreview}
                        <span class="font-mono break-all text-slate-900 dark:text-white">{linkPreview}</span>
                    {:else}
                        <span class="text-slate-600 dark:text-slate-400">{$_('settings.notifications.link_preview_none')}</span>
                    {/if}
                </div>
                <span class="text-slate-600 dark:text-slate-400">{$_('settings.notifications.link_preview_others')}</span>
            </div>
        </div>

        <!-- Species Filter -->
        <div id={speciesFilterSectionId} class="scroll-mt-24">
            <div class="mb-3"><SettingsSubheading size="label">{$_('settings.notifications.species_filter')}</SettingsSubheading></div>
            <div class="space-y-1" role="radiogroup" aria-label={$_('settings.notifications.species_filter')}>
                <label class="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-2 py-2 text-left hover:bg-surface-raised has-focus-visible:ring-2 has-focus-visible:ring-focus">
                    <input class="mt-1 h-4 w-4 shrink-0 accent-brand-600" type="radio" name="notification-species-filter-mode" checked={filterSpeciesMode === 'none'} onchange={() => setSpeciesFilterMode('none')} />
                    <span class="min-w-0">
                        <span class="block text-sm font-medium text-slate-900 dark:text-white">{$_('settings.notifications.species_filter_none')}</span>
                        <span class="mt-0.5 block text-sm leading-snug text-slate-600 dark:text-slate-400">{$_('settings.notifications.species_filter_none_desc')}</span>
                    </span>
                </label>
                <label class="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-2 py-2 text-left hover:bg-surface-raised has-focus-visible:ring-2 has-focus-visible:ring-focus">
                    <input class="mt-1 h-4 w-4 shrink-0 accent-brand-600" type="radio" name="notification-species-filter-mode" checked={filterSpeciesMode === 'blacklist'} onchange={() => setSpeciesFilterMode('blacklist')} />
                    <span class="min-w-0">
                        <span class="block text-sm font-medium text-slate-900 dark:text-white">{$_('settings.notifications.species_filter_blacklist')}</span>
                        <span class="mt-0.5 block text-sm leading-snug text-slate-600 dark:text-slate-400">{$_('settings.notifications.species_filter_blacklist_desc')}</span>
                    </span>
                </label>
                <label class="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-2 py-2 text-left hover:bg-surface-raised has-focus-visible:ring-2 has-focus-visible:ring-focus">
                    <input class="mt-1 h-4 w-4 shrink-0 accent-brand-600" type="radio" name="notification-species-filter-mode" checked={filterSpeciesMode === 'whitelist'} onchange={() => setSpeciesFilterMode('whitelist')} />
                    <span class="min-w-0">
                        <span class="block text-sm font-medium text-slate-900 dark:text-white">{$_('settings.notifications.species_filter_whitelist')}</span>
                        <span class="mt-0.5 block text-sm leading-snug text-slate-600 dark:text-slate-400">{$_('settings.notifications.species_filter_whitelist_desc')}</span>
                    </span>
                </label>
            </div>

            {#if filterSpeciesMode !== 'none'}
                <div class="mt-5">
                    <label for="notification-species-search" class="block text-sm font-semibold text-slate-700 mb-2 dark:text-slate-200">{speciesFilterListTitle}</label>
                    <input
                        id="notification-species-search"
                        bind:value={speciesSearchQuery}
                        placeholder={$_('settings.notifications.species_filter_search_placeholder')}
                        aria-label={$_('settings.notifications.species_filter_search_placeholder')}
                        class="input-base w-full"
                    />
                    {#if speciesSearchLoading}
                        <p class="mt-2 text-xs text-slate-600 dark:text-slate-400">{$_('common.loading')}</p>
                    {:else if speciesSearchError}
                        <p class="mt-2 text-xs text-red-700 dark:text-red-300">{speciesSearchError}</p>
                    {:else if speciesSearchQuery.trim().length >= 2 && speciesSearchResults.length === 0}
                        <p class="mt-2 text-xs text-slate-600 dark:text-slate-400">{$_('settings.notifications.species_filter_no_results')}</p>
                    {/if}

                    {#if speciesSearchResults.length > 0}
                        <div class="mt-3 max-h-56 overflow-y-auto rounded-2xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950">
                            {#each speciesSearchResults as result}
                                {@const names = getResultNames(result)}
                                <button
                                    type="button"
                                    onclick={() => addSpeciesFilterResult(result)}
                                    class="block w-full px-4 py-3 text-left hover:bg-brand-50 dark:hover:bg-slate-800"
                                >
                                    <span class="block text-sm font-semibold text-slate-900 dark:text-white">{names.primary}</span>
                                    {#if names.secondary}
                                        <span class="block text-xs font-semibold italic text-slate-600 dark:text-slate-400">{names.secondary}</span>
                                    {/if}
                                </button>
                            {/each}
                        </div>
                    {/if}

                    <div class="mt-4 flex flex-wrap gap-2">
                        {#each filterSpeciesEntries as entry}
                            <span class="group flex items-center gap-2 px-3 py-1.5 bg-white dark:bg-slate-800 border border-brand-200 dark:border-brand-700/50 rounded-xl text-xs font-semibold text-slate-700 dark:text-slate-300">
                                {formatBlockedSpeciesLabel(entry, filterSpeciesNames.shownName(entry))}
                                <button
                                    onclick={() => removeSpeciesFilterEntry(entry)}
                                    aria-label={$_('settings.notifications.species_filter_remove_label', { values: { species: formatBlockedSpeciesLabel(entry, filterSpeciesNames.shownName(entry)) } })}
                                    class="text-slate-600 dark:text-slate-400 hover:text-red-500 transition-colors"
                                >
                                    x
                                </button>
                            </span>
                        {/each}
                        {#if filterSpeciesEntries.length === 0 && legacySpeciesWhitelist.length === 0}
                            <p class="text-xs text-slate-600 dark:text-slate-400">{$_('settings.notifications.no_species_filter')}</p>
                        {/if}
                    </div>

                    {#if filterSpeciesMode === 'whitelist' && legacySpeciesWhitelist.length > 0}
                        <div class="mt-4 border-t border-brand-200/60 pt-3 dark:border-brand-700/30">
                            <p class="mb-2 text-sm font-semibold text-slate-700 dark:text-slate-200">{$_('settings.notifications.species_filter_legacy')}</p>
                            <div class="flex flex-wrap gap-2">
                                {#each legacySpeciesWhitelist as species}
                                    <span class="group flex items-center gap-2 px-3 py-1.5 bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl text-xs font-semibold text-slate-700 dark:text-slate-300">
                                        {species}
                                        <button
                                            onclick={() => removeLegacySpeciesWhitelist(species)}
                                            aria-label={$_('settings.notifications.remove_species_label', { values: { species } })}
                                            class="text-slate-600 dark:text-slate-400 hover:text-red-500 transition-colors"
                                        >
                                            x
                                        </button>
                                    </span>
                                {/each}
                            </div>
                        </div>
                    {/if}
                </div>
            {/if}
        </div>

</SettingsCard>
{/if}
