<script lang="ts">
    import { _ } from 'svelte-i18n';
    import DialogHeader from './ui/DialogHeader.svelte';
    import { ApiRequestError } from '../api/core';
    import { recordRefill, type FeederRefillRecorded } from '../api/refills';
    import { camerasToOffer } from '../leaderboard/refills';
    import { portal } from '../utils/portal';
    import { trapFocus } from '../utils/focus-trap';
    import { lockDocumentScroll } from '../utils/document-scroll-lock';
    import { getErrorMessage } from '../utils/error-handling';
    import { toDateTimeLocalValue } from '../utils/manual-observation-upload';

    /**
     * Records one feeder refill (#946): when, which camera watches that feeder, and a note. The
     * camera starts on the only one configured; with several it starts on none, which the owner can
     * keep. A refill cannot be edited afterwards, only deleted and recorded again, so the dialog
     * says what will be stored before it is.
     */
    type Props = {
        cameras: readonly string[];
        onclose: () => void;
        onrecorded: (result: FeederRefillRecorded) => void;
        /** The connection failed after the request left, so the refill may or may not be stored. */
        onunconfirmed: () => void;
    };

    let { cameras, onclose, onrecorded, onunconfirmed }: Props = $props();

    const NOTE_LIMIT = 280;
    const offer = $derived(camerasToOffer(cameras));
    let dialog = $state<HTMLElement | null>(null);
    let whenInput = $state<HTMLInputElement | null>(null);
    // The field shows the minute the dialog opened; left as it is, the refill keeps that exact instant.
    const opened = new Date();
    const openedValue = toDateTimeLocalValue(opened.toISOString()).slice(0, 16);
    let filledAt = $state(openedValue);
    // The camera the owner chose; until they choose, the only configured one.
    let chosenCamera = $state<string | null>(null);
    const camera = $derived(chosenCamera ?? offer.preselected);
    let note = $state('');
    let saving = $state(false);
    let problem = $state<string | null>(null);
    let serverDetail = $state<string | null>(null);
    let timeInvalid = $state(false);

    $effect(() => lockDocumentScroll());
    $effect(() => {
        if (!dialog) return;
        const release = trapFocus(dialog);
        whenInput?.focus();
        return release;
    });

    function handleKeydown(event: KeyboardEvent) {
        event.stopPropagation();
        if (event.key !== 'Escape' || saving) return;
        event.preventDefault();
        onclose();
    }

    async function submit(event: SubmitEvent) {
        event.preventDefault();
        if (saving) return;
        problem = null;
        serverDetail = null;
        timeInvalid = false;
        const at = filledAt === openedValue ? opened : filledAt ? new Date(filledAt) : null;
        if (!at || Number.isNaN(at.getTime())) {
            problem = $_('leaderboard.refill.when_required', { default: 'Choose when you filled the feeder.' });
            timeInvalid = true;
            whenInput?.focus();
            return;
        }
        if (at.getTime() > Date.now()) {
            problem = $_('leaderboard.refill.future', { default: 'That time is in the future. Choose when you filled the feeder.' });
            timeInvalid = true;
            whenInput?.focus();
            return;
        }
        saving = true;
        try {
            const result = await recordRefill({
                refilled_at: at.toISOString(),
                camera_name: camera || null,
                note: note.trim() || null,
                source: 'manual'
            });
            onrecorded(result);
        } catch (error) {
            if (error instanceof ApiRequestError && (error.status === 401 || error.status === 403)) {
                problem = $_('leaderboard.refill.forbidden', { default: 'Only the owner can record refills. Sign in again, then record it.' });
            } else if (error instanceof ApiRequestError && error.status < 500) {
                problem = $_('leaderboard.refill.refused', { default: 'YA-WAMF did not accept this refill. Check the time, the camera and the note, then record it again.' });
                serverDetail = getErrorMessage(error);
            } else {
                // A lost connection or a server failure after the request left: the page reads the
                // refills again and says what is saved.
                onunconfirmed();
            }
        } finally {
            saving = false;
        }
    }
</script>

<div
    use:portal
    class="fixed inset-0 z-90 flex items-end justify-center overflow-y-auto bg-media/60 p-0 backdrop-blur-xs sm:items-center sm:p-4"
    role="presentation"
    onclick={(event) => {
        if (event.target === event.currentTarget && !saving) onclose();
    }}
>
    <div
        bind:this={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="record-refill-title"
        aria-describedby="record-refill-subtitle"
        tabindex="-1"
        onkeydown={handleKeydown}
        class="flex max-h-dvh w-full max-w-lg flex-col overflow-hidden border border-line-soft bg-surface shadow-2xl sm:rounded-2xl"
        data-record-refill-dialog
    >
        <DialogHeader
            title={$_('leaderboard.refill.dialog_title', { default: 'Record a refill' })}
            titleId="record-refill-title"
            onClose={onclose}
            closeDisabled={saving}
            class="bg-surface-raised"
        >
            {#snippet details()}
                <p id="record-refill-subtitle" class="text-sm text-muted">
                    {$_('leaderboard.refill.dialog_subtitle', { default: 'Mark when you filled a feeder, so a rise in visits after it has an explanation on the chart. A refill cannot be edited later, only deleted and recorded again.' })}
                </p>
            {/snippet}
        </DialogHeader>
        <form class="flex min-h-0 flex-1 flex-col" onsubmit={submit} novalidate>
            <div class="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-5">
                <div>
                    <label for="record-refill-when" class="text-sm font-semibold text-strong">{$_('leaderboard.refill.when_label', { default: 'Filled at' })}</label>
                    <input
                        bind:this={whenInput}
                        id="record-refill-when"
                        class="input-base mt-1.5 min-h-11"
                        type="datetime-local"
                        max={openedValue}
                        bind:value={filledAt}
                        aria-describedby="record-refill-when-help"
                        aria-invalid={timeInvalid}
                        data-record-refill-when
                    />
                    <p id="record-refill-when-help" class="mt-1 text-xs text-muted">{$_('leaderboard.refill.when_help', { default: 'Now, unless you are recording an earlier refill.' })}</p>
                </div>
                <div>
                    <label for="record-refill-camera" class="text-sm font-semibold text-strong">{$_('leaderboard.refill.camera_label', { default: 'Camera' })}</label>
                    <select
                        id="record-refill-camera"
                        class="select-base mt-1.5 min-h-11"
                        value={camera}
                        onchange={(event) => (chosenCamera = event.currentTarget.value)}
                        aria-describedby="record-refill-camera-help"
                        data-record-refill-camera
                    >
                        <option value="">{$_('leaderboard.refill.camera_none', { default: 'No camera' })}</option>
                        {#each offer.options as name (name)}
                            <option value={name}>{name}</option>
                        {/each}
                    </select>
                    <p id="record-refill-camera-help" class="mt-1 text-xs text-muted">{$_('leaderboard.refill.camera_help', { default: 'The camera that watches this feeder. Choose No camera when the refill was for every feeder.' })}</p>
                </div>
                <div>
                    <label for="record-refill-note" class="text-sm font-semibold text-strong">{$_('leaderboard.refill.note_label', { default: 'Note (optional)' })}</label>
                    <input
                        id="record-refill-note"
                        class="input-base mt-1.5 min-h-11"
                        type="text"
                        maxlength={NOTE_LIMIT}
                        bind:value={note}
                        aria-describedby="record-refill-note-help"
                        data-record-refill-note
                    />
                    <p id="record-refill-note-help" class="mt-1 text-xs text-muted">
                        {$_('leaderboard.refill.note_help', { values: { count: NOTE_LIMIT - note.length }, default: 'What you put out, for example. {count, plural, one {# character left} other {# characters left}}.' })}
                    </p>
                </div>
                {#if problem}
                    <div class="rounded-lg border border-status-fail-line bg-status-fail-soft p-3 text-sm text-status-fail" role="alert" data-record-refill-problem>
                        <p>{problem}</p>
                        {#if serverDetail}
                            <details class="group/detail mt-2">
                                <summary class="inline-flex min-h-11 cursor-pointer list-none items-center gap-1.5 rounded-lg text-xs font-semibold focus-ring">
                                    <svg class="h-3.5 w-3.5 transition-transform group-open/detail:rotate-90 motion-reduce:transition-none" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                        <path d="M6 4l4 4-4 4" />
                                    </svg>
                                    {$_('leaderboard.refill.server_detail', { default: 'What YA-WAMF said' })}
                                </summary>
                                <p class="mt-1 text-xs">{serverDetail}</p>
                            </details>
                        {/if}
                    </div>
                {/if}
            </div>
            <div class="flex shrink-0 justify-end gap-2 border-t border-line-soft px-4 py-3 sm:px-5">
                <button type="submit" class="btn btn-primary min-h-11 px-4 text-sm" disabled={saving} data-record-refill-submit>
                    {saving
                        ? $_('leaderboard.refill.saving', { default: 'Recording…' })
                        : $_('leaderboard.refill.submit', { default: 'Record refill' })}
                </button>
            </div>
        </form>
    </div>
</div>
