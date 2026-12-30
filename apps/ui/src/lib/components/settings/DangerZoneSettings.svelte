<script lang="ts">
    import SettingsSubheading from './_primitives/SettingsSubheading.svelte';
    import { _ } from 'svelte-i18n';
    import SettingsCard from './_primitives/SettingsCard.svelte';
    import type { ClassifierStatus, FeedbackClearSource } from '../../api';

    // Deleting data, last in Storage & upkeep and outside More options: one block per action,
    // narrowest reach first, each consequence beside its own button. Every action asks first.
    let {
        clearingFeedback,
        clearingFeedbackSource = null,
        classifierStatus = null,
        clearingFavorites,
        resettingDatabase,
        handleClearFeedback,
        handleClearFavorites,
        handleResetDatabase
    }: {
        clearingFeedback: boolean;
        clearingFeedbackSource?: FeedbackClearSource | null;
        classifierStatus?: ClassifierStatus | null;
        clearingFavorites: boolean;
        resettingDatabase: boolean;
        handleClearFeedback: (source?: FeedbackClearSource) => Promise<void>;
        handleClearFavorites: () => Promise<void>;
        handleResetDatabase: () => Promise<void>;
    } = $props();

    const buttonDangerOutlineClass = 'btn btn-danger min-h-11 px-4 py-3';
    const buttonDangerSolidClass = 'btn btn-danger-solid min-h-11 px-4 py-3';
</script>

{#snippet spinner()}
    <svg class="h-4 w-4 animate-spin" fill="none" viewBox="0 0 24 24" aria-hidden="true">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
    </svg>
{/snippet}

<SettingsCard
    id="data-danger"
    title={$_('settings.danger.title')}
    description={$_('settings.danger.subtitle')}
>
    <!-- One block per action, narrowest reach first, each consequence beside its own button. -->
    <ul class="@container divide-y divide-line-soft" data-danger-actions>
        <li class="flex flex-col gap-3 p-4" data-danger-action="feedback">
            <div class="min-w-0 space-y-1">
                <SettingsSubheading>{$_('settings.danger.feedback_title', { default: 'Identification learning data' })}</SettingsSubheading>
                {#if classifierStatus}
                    <p class="text-xs font-medium text-ink" data-danger-feedback-counts>
                        {$_('settings.detection.personalization_owner_tags', { default: 'Your corrections' })}: {classifierStatus.personalization_manual_feedback_rows ?? 0}
                        · {$_('settings.detection.personalization_video_tags', { default: 'Video consensus' })}: {classifierStatus.personalization_video_feedback_rows ?? 0}
                    </p>
                {/if}
                <p id="danger-feedback-consequence" class="text-xs leading-snug text-muted">
                    {$_('settings.danger.clear_feedback_desc', { default: 'YA-WAMF learns from your manual corrections and from confident video consensus to adjust scores for each camera and model. You can clear either source on its own or delete both.' })}
                    {$_('settings.danger.clear_feedback_hint', { default: 'Captures and photos stay. New corrections start the adjustment again.' })}
                </p>
            </div>
            <div class="flex flex-wrap gap-2">
                <button
                    type="button"
                    data-clear-feedback-source="video_consensus"
                    onclick={() => handleClearFeedback('video_consensus')}
                    disabled={clearingFeedback}
                    aria-describedby="danger-feedback-consequence"
                    class="max-w-full whitespace-normal text-center {buttonDangerOutlineClass}"
                >
                    {#if clearingFeedbackSource === 'video_consensus'}{@render spinner()}{/if}
                    {clearingFeedbackSource === 'video_consensus'
                        ? $_('settings.danger.clearing_feedback', { default: 'Clearing…' })
                        : $_('settings.danger.clear_video_feedback_button', { default: 'Delete video learning' })}
                </button>
                <button
                    type="button"
                    data-clear-feedback-source="manual_tag"
                    onclick={() => handleClearFeedback('manual_tag')}
                    disabled={clearingFeedback}
                    aria-describedby="danger-feedback-consequence"
                    class="max-w-full whitespace-normal text-center {buttonDangerOutlineClass}"
                >
                    {#if clearingFeedbackSource === 'manual_tag'}{@render spinner()}{/if}
                    {clearingFeedbackSource === 'manual_tag'
                        ? $_('settings.danger.clearing_feedback', { default: 'Clearing…' })
                        : $_('settings.danger.clear_owner_feedback_button', { default: 'Delete your corrections' })}
                </button>
                <button
                    type="button"
                    data-clear-feedback-source="all"
                    onclick={() => handleClearFeedback('all')}
                    disabled={clearingFeedback}
                    aria-describedby="danger-feedback-consequence"
                    class="max-w-full whitespace-normal text-center {buttonDangerOutlineClass}"
                >
                    {#if clearingFeedbackSource === 'all'}{@render spinner()}{/if}
                    {clearingFeedbackSource === 'all'
                        ? $_('settings.danger.clearing_feedback', { default: 'Clearing…' })
                        : $_('settings.danger.clear_feedback_button', { default: 'Delete all learning data' })}
                </button>
            </div>
        </li>
        <li class="flex flex-col gap-3 p-4 @xl:flex-row @xl:items-center @xl:justify-between @xl:gap-6" data-danger-action="favorites">
            <div class="min-w-0 space-y-1">
                <SettingsSubheading>{$_('settings.danger.favorites_title', { default: 'Favourites' })}</SettingsSubheading>
                <p id="danger-favorites-consequence" class="text-xs leading-snug text-muted">{$_('settings.data.clear_favorites_desc')}</p>
            </div>
            <button
                type="button"
                onclick={handleClearFavorites}
                disabled={clearingFavorites}
                aria-describedby="danger-favorites-consequence"
                class="shrink-0 {buttonDangerOutlineClass}"
            >
                {#if clearingFavorites}{@render spinner()}{/if}
                {clearingFavorites ? $_('settings.data.cleaning') : $_('settings.data.clear_favorites_button')}
            </button>
        </li>
        <li class="flex flex-col gap-3 p-4 @xl:flex-row @xl:items-center @xl:justify-between @xl:gap-6" data-danger-action="reset">
            <div class="min-w-0 space-y-1">
                <SettingsSubheading>{$_('settings.danger.reset_title', { default: 'Database and media cache' })}</SettingsSubheading>
                <p id="danger-reset-consequence" class="text-xs leading-snug text-muted">{$_('settings.danger.reset_desc')}</p>
            </div>
            <button
                type="button"
                onclick={handleResetDatabase}
                disabled={resettingDatabase}
                aria-describedby="danger-reset-consequence"
                class="shrink-0 {buttonDangerSolidClass}"
            >
                {#if resettingDatabase}{@render spinner()}{/if}
                {resettingDatabase ? $_('settings.danger.resetting') : $_('settings.danger.reset_button')}
            </button>
        </li>
    </ul>
</SettingsCard>
