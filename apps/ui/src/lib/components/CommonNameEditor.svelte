<script lang="ts">
    import { tick, untrack } from 'svelte';
    import { _ } from 'svelte-i18n';
    import {
        clearCommonNameOverride,
        fetchCommonNameOverride,
        setCommonNameOverride,
        type CommonNameOverride
    } from '../api';
    import { speciesRenamed } from '../i18n/api-language.svelte';
    import { authStore } from '../stores/auth.svelte';
    import { toastStore } from '../stores/toast.svelte';
    import { logger } from '../utils/logger';
    import StateBlock from './ui/StateBlock.svelte';

    /**
     * Where an owner gives a species its own common name, the same in a record and in the species
     * details. The name belongs to the species, not to one capture, and stands in every language;
     * going back gives each language its own name again. Every view then reads its names again.
     */
    interface Props {
        scientificName: string | null | undefined;
        /** The name on screen. Editing starts from it. */
        commonName: string | null | undefined;
        /** The species' name from now on, in the reader's language; null when it has none. */
        onrenamed: (commonName: string | null) => void;
        /** `row` is one of a list of actions running edge to edge; `block` stands on its own. */
        layout?: 'row' | 'block';
    }

    let { scientificName, commonName, onrenamed, layout = 'block' }: Props = $props();

    type Failure = 'read' | 'save' | 'reset';

    const id = $props.id();
    const species = $derived(scientificName?.trim() || null);
    let open = $state(false);
    let saved = $state.raw<CommonNameOverride | null>(null);
    let typed = $state('');
    let saving = $state(false);
    let failure = $state<Failure | null>(null);
    let trigger = $state<HTMLButtonElement | null>(null);
    let input = $state<HTMLInputElement | null>(null);
    // Counts what the editor was asked to do, so an answer for a species or an opening left behind is dropped.
    let request = 0;

    const startingName = $derived(saved?.manual_common_name ?? commonName?.trim() ?? '');
    // The sources of a name spell some birds differently. Where this opened on the original name, that
    // is the one to go back to, as it is the one the list behind gives; otherwise the server says it.
    let nameBefore = $state<string | null>(null);
    const originalName = $derived(nameBefore ?? saved?.original_common_name ?? saved?.provider_common_name ?? null);
    const empty = $derived(!typed.trim());

    // The dialog can move on to another bird while the editor is open.
    $effect(() => {
        void species;
        untrack(() => {
            request += 1;
            open = false;
            saved = null;
            nameBefore = null;
            saving = false;
            failure = null;
        });
    });

    async function openEditor(): Promise<void> {
        open = true;
        await readSavedName();
    }

    async function readSavedName(): Promise<void> {
        if (!species) return;
        const current = ++request;
        saved = null;
        failure = null;
        try {
            const answer = await fetchCommonNameOverride(species);
            if (current !== request) return;
            saved = answer;
            if (!answer.manual_common_name) nameBefore = commonName?.trim() || null;
            typed = startingName;
            await tick();
            input?.focus();
            input?.select();
        } catch (error) {
            if (current !== request) return;
            logger.warn('common_name_read_failed', { error });
            failure = 'read';
        }
    }

    async function closeEditor(): Promise<void> {
        request += 1;
        open = false;
        failure = null;
        await tick();
        trigger?.focus();
    }

    async function change(kind: 'save' | 'reset', send: (scientific: string) => Promise<CommonNameOverride>, done: string): Promise<void> {
        if (!species || saving) return;
        const current = ++request;
        saving = true;
        failure = null;
        try {
            const answer = await send(species);
            // The name changed on the server whatever is open now, so every view still reads it.
            speciesRenamed();
            toastStore.success(done);
            if (current !== request) return;
            onrenamed(answer.manual_common_name ?? nameBefore ?? answer.original_common_name ?? answer.effective_common_name ?? null);
            saving = false;
            await closeEditor();
        } catch (error) {
            logger.warn('common_name_change_failed', { kind, error });
            if (current !== request) return;
            failure = kind;
            saving = false;
            await tick();
            input?.focus();
        }
    }

    function save(event: SubmitEvent): void {
        event.preventDefault();
        const name = typed.trim();
        if (!name || saving) return;
        if (name === startingName) {
            void closeEditor();
            return;
        }
        void change('save', (scientific) => setCommonNameOverride(scientific, name), $_('detection.common_name_override_saved', { default: 'Common name updated' }));
    }

    function reset(): void {
        void change('reset', clearCommonNameOverride, $_('detection.common_name_override_cleared', { default: 'Original common name restored' }));
    }

    /** Escape leaves the editor; the dialog around it closes on the next one. */
    function handleKeydown(event: KeyboardEvent): void {
        if (event.key !== 'Escape' || !open) return;
        event.preventDefault();
        event.stopPropagation();
        if (!saving) void closeEditor();
    }

    // Capture phase intercepts Escape before an enclosing modal's window handler sees it,
    // even when focus stays outside the editor (such as WebKit button clicks or read errors).
    $effect(() => {
        if (!open) return;
        window.addEventListener('keydown', handleKeydown, true);
        return () => window.removeEventListener('keydown', handleKeydown, true);
    });
</script>

{#if authStore.hasOwnerAccess}
    {#if species}
        <div data-common-name-editor>
            <button
                bind:this={trigger}
                type="button"
                onclick={() => void (open ? closeEditor() : openEditor())}
                disabled={saving}
                aria-expanded={open}
                aria-controls={open ? `${id}-editor` : undefined}
                class="btn min-h-11 px-3 text-sm {layout === 'row' ? 'btn-ghost w-full justify-start rounded-none' : 'btn-secondary max-w-full'}"
            >
                <span class="min-w-0 text-left wrap-anywhere">{$_('detection.common_name_override_edit', { default: 'Change the common name' })}</span>
            </button>
            {#if open}
                <div id="{id}-editor" class={layout === 'row' ? 'px-3 pb-3' : 'mt-3'}>
                    {#if failure === 'read'}
                        <StateBlock
                            variant="inline"
                            state="failed"
                            cause={$_('detection.common_name_read_failed', { default: 'The saved name could not be read, so it cannot be changed yet.' })}
                            action={{ label: $_('common.retry', { default: 'Retry' }), onclick: () => void readSavedName() }}
                        />
                    {:else if !saved}
                        <StateBlock variant="inline" state="loading" cause={$_('detection.common_name_reading', { default: 'Reading the saved name…' })} />
                    {:else}
                        <form onsubmit={save} class="space-y-2">
                            <label for="{id}-name" class="block text-sm font-semibold text-strong">{$_('detection.common_name_override', { default: 'Common name' })}</label>
                            <input
                                bind:this={input}
                                bind:value={typed}
                                id="{id}-name"
                                type="text"
                                maxlength="120"
                                autocomplete="off"
                                readonly={saving}
                                aria-describedby="{id}-hint"
                                aria-invalid={empty || undefined}
                                class="input-base min-h-11 w-full min-w-0 sm:max-w-md"
                            />
                            <p id="{id}-hint" class="text-xs text-muted" aria-live="polite">
                                {empty
                                    ? $_('detection.common_name_empty', { default: 'Type a name to save it.' })
                                    : $_('detection.common_name_hint', { default: 'This bird goes by this name everywhere in the app, in every language.' })}
                            </p>
                            {#if failure}
                                <p class="text-sm text-status-fail" role="alert">
                                    {failure === 'save'
                                        ? $_('detection.common_name_save_failed', { default: 'The new name was not saved, so the old one still stands. Check the connection, then save again.' })
                                        : $_('detection.common_name_reset_failed', { default: 'The original name was not restored, so yours still stands. Check the connection, then try again.' })}
                                </p>
                            {/if}
                            <div class="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
                                <button type="submit" disabled={empty || saving} class="btn btn-primary min-h-11 px-4 text-sm">
                                    {saving ? $_('common.saving') : $_('common.save')}
                                </button>
                                {#if saved.manual_common_name}
                                    <button type="button" onclick={reset} disabled={saving} class="btn btn-secondary min-h-11 min-w-0 max-w-full px-4 text-sm">
                                        <span class="min-w-0 wrap-anywhere">
                                            {originalName
                                                ? $_('detection.common_name_override_reset_to', { values: { name: originalName }, default: 'Go back to {name}' })
                                                : $_('detection.common_name_override_reset', { default: 'Go back to the original name' })}
                                        </span>
                                    </button>
                                {/if}
                                <button type="button" onclick={() => void closeEditor()} disabled={saving} class="btn btn-ghost min-h-11 px-4 text-sm">{$_('common.cancel')}</button>
                            </div>
                        </form>
                    {/if}
                </div>
            {/if}
        </div>
    {:else}
        <!-- Not a control while it cannot run: its name and the reason, read in order. -->
        <div class={layout === 'row' ? 'px-3 py-2 text-sm' : 'text-sm'} data-common-name-unavailable>
            <p class="font-semibold text-muted">{$_('detection.common_name_override_edit', { default: 'Change the common name' })}</p>
            <p class="text-xs text-muted">{$_('detection.common_name_unavailable', { default: 'This bird has no scientific name here, so its common name cannot be changed.' })}</p>
        </div>
    {/if}
{/if}
