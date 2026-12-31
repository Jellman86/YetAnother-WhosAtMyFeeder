<script lang="ts">
    import { untrack } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchSpeciesHold, setSpeciesHold } from '../api';
    import { authStore } from '../stores/auth.svelte';
    import { logger } from '../utils/logger';
    import SettingsToggle from './settings/_primitives/SettingsToggle.svelte';
    import StateBlock from './ui/StateBlock.svelte';

    /**
     * Where an owner has every new capture of one species wait for them (#1389). The same list is
     * edited in Settings; here one switch marks or unmarks the bird on screen, and is saved at once.
     */
    interface Props {
        /** Any name the species goes by; the server matches it by what the bird is. */
        species: string;
    }

    let { species }: Props = $props();

    const id = $props.id();
    let held = $state<boolean | null>(null);
    let saving = $state(false);
    let failure = $state<'read' | 'save' | null>(null);
    // Counts the requests, so an answer about a bird the dialog has moved on from is dropped.
    let request = 0;

    $effect(() => {
        void species;
        untrack(() => {
            held = null;
            saving = false;
            void read();
        });
    });

    async function read(): Promise<void> {
        if (!authStore.hasOwnerAccess) return;
        const current = ++request;
        failure = null;
        try {
            const answer = await fetchSpeciesHold(species);
            if (current === request) held = answer.held_for_review;
        } catch (error) {
            if (current !== request) return;
            logger.warn('species_hold_read_failed', { error });
            failure = 'read';
        }
    }

    async function save(next: boolean): Promise<void> {
        if (saving) return;
        const current = ++request;
        saving = true;
        failure = null;
        try {
            const answer = await setSpeciesHold(species, next);
            if (current === request) held = answer.held_for_review;
        } catch (error) {
            if (current !== request) return;
            logger.warn('species_hold_save_failed', { error });
            failure = 'save';
        } finally {
            if (current === request) saving = false;
        }
    }
</script>

{#if authStore.hasOwnerAccess}
    <div data-species-hold>
        {#if held !== null}
            <div class="flex items-start justify-between gap-4 sm:max-w-prose">
                <div class="min-w-0">
                    <p id="{id}-label" class="text-sm font-semibold text-strong">{$_('species_detail.hold_label', { default: 'Always hold for review' })}</p>
                    <p id="{id}-hint" class="mt-1 text-sm text-muted">
                        {held
                            ? $_('species_detail.hold_on', { default: 'Each new capture waits in Needs your call and stays out of your history until you decide. If you turn this off, captures already waiting still need your decision.' })
                            : $_('species_detail.hold_off', { default: 'If you turn this on, each new capture waits in Needs your call and stays out of your history until you decide. Captures already in your history stay there.' })}
                    </p>
                </div>
                <SettingsToggle
                    checked={held}
                    labelledBy="{id}-label"
                    describedBy="{id}-hint"
                    srLabel={$_('species_detail.hold_label', { default: 'Always hold for review' })}
                    disabled={saving}
                    onchange={(next) => void save(next)}
                />
            </div>
            {#if failure === 'save'}
                <p class="mt-2 text-sm text-status-fail" role="alert">
                    {$_('species_detail.hold_save_failed', { default: 'Nothing changed: the choice was not saved. Check the connection, then try again.' })}
                </p>
            {/if}
        {:else if failure === 'read'}
            <StateBlock
                variant="inline"
                state="failed"
                cause={$_('species_detail.hold_read_failed', { default: 'Could not read whether this species is held for review.' })}
                action={{ label: $_('common.retry', { default: 'Retry' }), onclick: () => void read() }}
            />
        {:else}
            <StateBlock variant="inline" state="loading" cause={$_('species_detail.hold_reading', { default: 'Reading whether this species is held for review…' })} />
        {/if}
    </div>
{/if}
