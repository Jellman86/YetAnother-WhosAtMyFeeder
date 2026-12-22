<script lang="ts">
    import { onMount, tick } from 'svelte';
    import { get } from 'svelte/store';
    import { _ } from 'svelte-i18n';
    import DialogCloseButton from './DialogCloseButton.svelte';
    import Separator from './Separator.svelte';
    import CaptureDiagnosticTrigger from './capture-diagnostics/CaptureDiagnosticTrigger.svelte';
    import GardenExplorerMarker from './GardenExplorerMarker.svelte';
    import GardenSpeciesPicker from './GardenSpeciesPicker.svelte';
    import GardenSecondOpinionPanel from './GardenSecondOpinionPanel.svelte';
    import {
        fetchGardenIdentification,
        renameGardenSpecies,
        reviewGarden,
        reviewGardenIdentification,
        type GardenCapture,
        type GardenIdentificationStatus,
        type GardenIdentifyRequest,
        type GardenServerVisit
    } from '../api/garden';
    import { withAuthParams } from '../api/core';
    import { authStore } from '../stores/auth.svelte';
    import { gardenHistory } from '../stores/garden_history.svelte';
    import { formatDateTime } from '../utils/datetime';
    import { SCORE_TEXT_ON_MEDIA, scoreBand } from '../utils/score-tone';
    import { getErrorMessage } from '../utils/error-handling';
    import { gardenEntryText, gardenEntryView } from '../utils/garden-explorer';
    import { gardenPhotoOutline, gardenPreviewStyle } from '../utils/garden-photo';
    import { WholeScenePeek } from '../utils/whole-scene-peek.svelte';
    import { canWatchRecordVideo } from '../utils/record-access';
    import { trapFocus } from '../utils/focus-trap';
    import { lockDocumentScroll } from '../utils/document-scroll-lock';
    import { registerModalHistory } from '../utils/modal-history';
    import { portal } from '../utils/portal';

    type Provider = NonNullable<GardenIdentifyRequest['provider']>;

    interface Props {
        visits: GardenServerVisit[];
        moreWaiting?: number;
        setAside?: boolean;
        onclose: () => void;
        onchanged: () => void;
        onopenrecord?: (visit: GardenServerVisit) => void;
        onplay?: (capture: GardenCapture, title: string) => void;
    }

    let {
        visits,
        moreWaiting = 0,
        setAside = false,
        onclose,
        onchanged,
        onopenrecord,
        onplay
    }: Props = $props();

    let dialog = $state<HTMLElement | null>(null);
    let scroller = $state<HTMLElement | null>(null);
    let rail = $state<HTMLElement | null>(null);
    let pickerSlot = $state<HTMLElement | null>(null);
    let reasonElement = $state<HTMLElement | null>(null);
    let doneButton = $state<HTMLButtonElement | null>(null);
    let cursor = $state(0);
    let decided = $state(0);
    let skipped = $state(0);
    let saving = $state(false);
    let error = $state<string | null>(null);
    /** What the last decision saved. It rides the header, where a toast would cover the pinned controls. */
    let lastDecision = $state('');
    let pickerSeed = $state('');
    let pickerKey = $state(0);
    let identification = $state.raw<GardenIdentificationStatus | null>(null);
    let identificationLoading = $state(true);

    let size = $state<readonly [number, number] | undefined>(undefined);
    let sizeCapture = $state<string | null>(null);
    let failedPhoto = $state<string | null>(null);
    let failedCrop = $state<string | null>(null);
    let mediaWidth = $state(0);
    let mediaHeight = $state(0);
    let peekCapture = $state<string | null>(null);

    const provider = $derived<Provider>(
        identification?.preferred_provider === 'intel_npu' ? 'intel_npu'
        : identification?.preferred_provider === 'intel_gpu' ? 'intel_gpu'
        : identification?.preferred_provider === 'intel_cpu' ? 'intel_cpu'
        : identification?.preferred_provider === 'cuda' ? 'cuda' : 'cpu'
    );

    const total = $derived(visits.length);
    // Work left for later or still beyond this list means the queue was worked through, not cleared.
    const queueClear = $derived(skipped === 0 && moreWaiting === 0);
    const currentVisit = $derived<GardenServerVisit | null>(cursor < visits.length ? visits[cursor] : null);
    const capture = $derived<GardenCapture | null>(currentVisit?.representative ?? null);

    const translate = (key: string, fallback: string, values?: Record<string, string | number>): string =>
        get(_)(key, { values, default: fallback });

    const view = $derived(capture ? gardenEntryView(capture) : null);
    const entryText = $derived(capture && view ? gardenEntryText(capture, view, translate, 'owner') : null);
    const canPlay = $derived(Boolean(capture && onplay && canWatchRecordVideo(authStore) && capture.clip_event));

    const originalFailed = $derived(Boolean(capture && failedPhoto === capture.id));
    const originalSize = $derived(capture && sizeCapture === capture.id ? size : undefined);
    const canPeek = $derived(Boolean(capture?.snapshot_url && !originalFailed && (
        (capture.crop_url && failedCrop !== capture.id) || gardenPhotoOutline(capture, originalSize)
    )));
    const peek = new WholeScenePeek(() => canPeek);
    const showingWhole = $derived(Boolean(capture && peekCapture === capture.id && peek.showing));
    const showingSavedCrop = $derived(Boolean(capture?.crop_url && failedCrop !== capture.id && !showingWhole));
    const photoUrl = $derived(capture ? (showingSavedCrop ? capture.crop_url : capture.snapshot_url) : null);
    const outline = $derived(capture && !showingSavedCrop ? gardenPhotoOutline(capture, originalSize) : null);
    const cropStyle = $derived(
        capture && !showingSavedCrop && !showingWhole
            ? gardenPreviewStyle(capture, originalSize, mediaWidth > 0 && mediaHeight > 0 ? mediaWidth / mediaHeight : 4 / 3)
            : null
    );
    const imageStyle = $derived(
        cropStyle
            ? `width:${cropStyle.width}%;height:${cropStyle.height}%;left:${cropStyle.left}%;top:${cropStyle.top}%;max-width:none`
            : 'left:0;top:0'
    );
    const peekLabel = $derived(
        peek.pinned && showingWhole
            ? $_('detection.whole_scene_back', { default: 'Back to the crop' })
            : $_('garden.explorer.show_whole_photo', { default: 'Show whole photo' })
    );
    const photoFailed = $derived(Boolean(capture && (showingSavedCrop ? failedCrop === capture.id : originalFailed)));
    // Said only once the photo is known to be missing, so the note never flashes while one loads.
    const photoMissing = $derived(Boolean(capture && (!capture.snapshot_url || photoFailed)));
    const photoReady = $derived(Boolean(capture?.snapshot_url && !originalFailed && (originalSize || showingSavedCrop)));

    onMount(() => {
        const releaseHistory = registerModalHistory(() => {
            if (saving || setAside) return false;
            onclose();
            return true;
        });
        const release = lockDocumentScroll();
        const controller = new AbortController();
        fetchGardenIdentification(controller.signal)
            .then((status) => {
                if (!controller.signal.aborted) identification = status;
            })
            .catch(() => {
                // The species search still works without the model status, so its failure hides only the panel.
            })
            .finally(() => {
                if (!controller.signal.aborted) identificationLoading = false;
            });
        return () => {
            controller.abort();
            peek.destroy();
            releaseHistory();
            release();
        };
    });

    $effect(() => {
        if (dialog && !setAside) return trapFocus(dialog);
    });

    function resetForNext(): void {
        peek.reset();
        size = undefined;
        error = null;
        pickerSeed = '';
        pickerKey += 1;
    }

    function advance(wasDecided: boolean): void {
        if (wasDecided) decided += 1;
        else skipped += 1;
        cursor += 1;
        resetForNext();
        void showNext();
    }

    /** Starts the next capture at its photograph, and keeps focus in the dialog when its control has gone. */
    async function showNext(): Promise<void> {
        await tick();
        scroller?.scrollTo({ top: 0 });
        rail?.scrollTo({ top: 0 });
        const focused = document.activeElement;
        if (focused instanceof HTMLElement && dialog?.contains(focused) && !focused.matches(':disabled')) return;
        (doneButton ?? reasonElement)?.focus({ preventScroll: true });
    }

    /** A second opinion's name goes into the search, and the reader goes with it. */
    async function searchFor(name: string): Promise<void> {
        pickerSeed = name;
        pickerKey += 1;
        await tick();
        pickerSlot?.querySelector('input')?.focus();
    }

    async function runDecision(work: () => Promise<unknown>, savedAs: string): Promise<void> {
        if (saving || !capture) return;
        saving = true;
        error = null;
        try {
            await work();
            gardenHistory.invalidate();
            onchanged();
            lastDecision = savedAs;
            advance(true);
        } catch (failure) {
            error = getErrorMessage(failure) || $_('garden.save_error', { default: 'Could not save your review. Try again.' });
        } finally {
            saving = false;
        }
    }

    function nameAndAdvance(speciesId: number, name: string): Promise<void> {
        if (!capture?.review_token) return Promise.resolve();
        const token = capture.review_token;
        const captureId = capture.id;
        return runDecision(
            () => renameGardenSpecies(captureId, speciesId, token),
            $_('garden.confirmed_and_named', { values: { name }, default: 'Confirmed and named as {name}.' })
        );
    }

    function acceptSuggestion(): Promise<void> {
        if (!capture || !view?.name) return Promise.resolve();
        const captureId = capture.id;
        const name = view.name;
        return runDecision(
            () => reviewGardenIdentification(captureId, 'accept'),
            $_('garden.confirmed_and_named', { values: { name }, default: 'Confirmed and named as {name}.' })
        );
    }

    function confirmUnnamed(): Promise<void> {
        if (!capture) return Promise.resolve();
        const captureId = capture.id;
        return runDecision(
            () => reviewGarden(captureId, 'confirm'),
            $_('garden.photo_confirmed', { default: 'Photo confirmed.' })
        );
    }

    function dismissCurrent(): Promise<void> {
        if (!capture) return Promise.resolve();
        const captureId = capture.id;
        return runDecision(
            () => reviewGarden(captureId, 'dismiss'),
            $_('garden.explorer.dismissed', { default: 'Capture dismissed. Find it under Garden animals › Dismissed.' })
        );
    }

    function photoLoaded(event: Event): void {
        const image = event.currentTarget;
        if (capture && image instanceof HTMLImageElement && image.naturalWidth > 0 && image.naturalHeight > 0) {
            size = [image.naturalWidth, image.naturalHeight];
            sizeCapture = capture.id;
        }
    }

    function peekPhoto(action: 'enter' | 'show' | 'toggle'): void {
        if (!capture) return;
        if (peekCapture !== capture.id) peek.reset();
        peekCapture = capture.id;
        peek[action]();
    }

    function onkeydown(event: KeyboardEvent): void {
        if (setAside) return;
        if (event.key === 'Escape' && !saving) {
            event.preventDefault();
            if (showingWhole) peek.reset();
            else onclose();
        }
    }
</script>

<svelte:window {onkeydown} />

<div
    use:portal
    class="fixed inset-0 z-50 flex items-center justify-center bg-media/65 p-0 backdrop-blur-xs sm:p-4 {setAside ? 'hidden' : ''}"
    role="presentation"
    onclick={(event) => { if (event.target === event.currentTarget && !saving) onclose(); }}
>
    <div
        bind:this={dialog}
        class="relative flex h-dvh max-h-dvh w-full max-w-5xl flex-col overflow-hidden rounded-none border border-line bg-surface shadow-2xl sm:h-auto sm:max-h-sheet sm:rounded-2xl"
        role="dialog"
        aria-modal="true"
        aria-labelledby="garden-review-queue-title"
        aria-busy={saving}
        tabindex="-1"
        data-garden-review-queue-modal
    >
        <!-- The bird walkthrough's header: the queue's name, where this capture stands in it, and progress on the rule. -->
        <div class="relative flex shrink-0 flex-wrap items-center gap-x-1 border-b border-line-soft py-1.5 pl-5 pr-2">
            <div class="flex min-w-0 flex-1 basis-32 flex-wrap items-baseline gap-x-2.5 {lastDecision ? 'sm:flex-none' : ''}">
                <h2 id="garden-review-queue-title" class="wrap-break-word font-display text-base font-bold text-strong">
                    {$_('dashboard.review_queue.title', { default: 'Needs your call' })}
                </h2>
                <p class="shrink-0 text-xs tabular-nums text-muted" aria-live="polite" data-garden-review-queue-position>
                    {currentVisit
                        ? $_('dashboard.review_session.position', {
                              values: { position: cursor + 1, total },
                              default: '{position} of {total}'
                          })
                        : $_('dashboard.review_session.summary', {
                              values: { resolved: decided, skipped },
                              default: '{resolved} decided, {skipped} skipped'
                          })}
                </p>
            </div>
            {#if lastDecision}
                <div class="order-last flex min-h-11 min-w-0 basis-full items-center gap-1 sm:order-none sm:flex-1 sm:basis-0 sm:justify-end sm:pl-4 sm:pr-2" data-garden-review-queue-decision>
                    <svg class="h-4 w-4 shrink-0 text-status-ok" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" d="m5 12 4 4L19 6" />
                    </svg>
                    <!-- Read once, from the status below, rather than twice. -->
                    <p class="min-w-0 py-1 text-xs text-ink sm:truncate" aria-hidden="true" title={lastDecision}>{lastDecision}</p>
                </div>
            {/if}
            {#if capture && authStore.hasOwnerAccess}
                <CaptureDiagnosticTrigger kind="garden" captureId={capture.id} />
            {/if}
            <DialogCloseButton onclick={onclose} disabled={saving} data-initial-focus data-garden-review-queue-close />
            <!-- Always present, so a screen reader hears each decision as it lands. -->
            <p class="sr-only" aria-live="polite">{lastDecision}</p>
            <div class="absolute inset-x-0 -bottom-px h-0.5" aria-hidden="true">
                <div
                    class="h-full bg-accent transition-all duration-300 motion-reduce:transition-none"
                    style="width: {total === 0 ? 100 : (Math.min(cursor, total) / total) * 100}%"
                ></div>
            </div>
        </div>

        {#if !currentVisit || !capture || !view || !entryText}
            <div class="flex flex-1 flex-col items-center justify-center gap-3 px-6 py-14 text-center" data-garden-review-queue-done>
                <div class="grid h-14 w-14 place-items-center rounded-full bg-status-ok-soft text-status-ok">
                    <svg class="h-7 w-7" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" d="m5 12 4 4L19 6" />
                    </svg>
                </div>
                <h3 class="font-display text-xl font-bold text-strong">
                    {queueClear
                        ? $_('dashboard.review_session.done', { default: 'Queue clear' })
                        : $_('dashboard.review_session.done_with_skips', { default: 'Queue worked through' })}
                </h3>
                {#if skipped > 0}
                    <p class="max-w-sm text-sm text-muted">
                        {$_('dashboard.review_session.skipped_note', {
                            values: { count: skipped },
                            default: '{count, plural, one {# left for later. It stays in the queue.} other {# left for later. They stay in the queue.}}'
                        })}
                    </p>
                {/if}
                {#if moreWaiting > 0}
                    <p class="max-w-sm text-sm font-semibold text-status-attention">
                        {$_('dashboard.review_session.more_waiting', {
                            values: { count: moreWaiting },
                            default: '{count, plural, one {# more is waiting. Open the queue again to carry on.} other {# more are waiting. Open the queue again to carry on.}}'
                        })}
                    </p>
                {/if}
                <button type="button" bind:this={doneButton} class="btn btn-primary mt-2 min-h-11 px-5 py-2" onclick={onclose}>
                    {$_('dashboard.review_session.back', { default: 'Back to the dashboard' })}
                </button>
            </div>
        {:else}
            <!-- One column on phones. With room for two, the photograph alone sets the height and the rail
                 scrolls inside it, so nothing that loads or opens in the rail resizes the dialog. -->
            <div
                bind:this={scroller}
                class="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain md:grid md:grid-cols-12 md:overflow-hidden"
            >
                <div class="flex shrink-0 flex-col bg-media md:col-span-7 md:min-h-0 md:justify-center md:overflow-y-auto">
                    <div bind:clientWidth={mediaWidth} bind:clientHeight={mediaHeight} class="relative aspect-4/3 min-h-48 w-full overflow-hidden bg-media">
                        {#if photoUrl && !photoFailed}
                            {#key `${capture.id}:${photoUrl}`}
                                <img src={withAuthParams(photoUrl)} alt="" aria-hidden="true" class="absolute inset-0 h-full w-full scale-110 object-cover opacity-25 blur-2xl" />
                                <div class="absolute inset-0 bg-media/55" aria-hidden="true"></div>
                                <img
                                    class="absolute h-full w-full object-contain"
                                    style={imageStyle}
                                    src={withAuthParams(photoUrl)}
                                    alt={$_('garden.photo_alt', { default: 'Animal capture from {camera}', values: { camera: capture.camera } })}
                                    onload={showingSavedCrop ? undefined : photoLoaded}
                                    onerror={() => { if (showingSavedCrop) failedCrop = capture.id; else failedPhoto = capture.id; }}
                                    data-garden-review-queue-photo
                                />
                            {/key}
                            {#if outline && !cropStyle}
                                {@const box = outline.box}
                                {@const frame = outline.size}
                                <svg class="pointer-events-none absolute inset-0 h-full w-full text-evidence" viewBox={`0 0 ${frame[0]} ${frame[1]}`} preserveAspectRatio="xMidYMid meet" aria-hidden="true">
                                    <rect x={box[0] * frame[0]} y={box[1] * frame[1]} width={box[2] * frame[0]} height={box[3] * frame[1]} fill="none" stroke="black" stroke-width="4" vector-effect="non-scaling-stroke" />
                                    <rect x={box[0] * frame[0]} y={box[1] * frame[1]} width={box[2] * frame[0]} height={box[3] * frame[1]} fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke" />
                                </svg>
                            {/if}
                            {#if canPeek}
                                <button
                                    type="button"
                                    class="absolute inset-0 z-20 {peek.pinned ? 'cursor-zoom-out' : 'cursor-zoom-in'} focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus-on-dark"
                                    aria-label={peekLabel}
                                    aria-pressed={peek.pinned && showingWhole}
                                    onmouseenter={() => peekPhoto('enter')}
                                    onmouseleave={peek.leave}
                                    onfocus={() => peekPhoto('show')}
                                    onblur={peek.leave}
                                    onclick={() => peekPhoto('toggle')}
                                >
                                    <!-- Out of the way while a pointer peeks: the words come back when there is something to select. -->
                                    {#if peek.pinned || !showingWhole}
                                        <span class="absolute bottom-3 right-3 inline-flex min-h-9 items-center gap-1.5 rounded-full border border-on-media/25 bg-media/85 px-3 py-1 text-2xs font-semibold text-on-media backdrop-blur-xs">
                                            {peekLabel}
                                        </span>
                                    {/if}
                                </button>
                            {/if}
                        {:else}
                            <p class="absolute inset-0 flex items-center justify-center p-4 text-center text-sm text-on-media/70">
                                {$_('garden.snapshot_unavailable', { default: 'Snapshot unavailable' })}
                            </p>
                        {/if}
                        <div class="absolute left-3 top-3 z-30"><GardenExplorerMarker overlay /></div>
                    </div>

                    <!-- Who, then when and where, as the bird walkthrough gives it. What opens or plays this
                         capture sits with it, apart from the decisions. -->
                    <div class="shrink-0 px-4 py-3">
                        <!-- As tall with a scientific name as without one, so the next capture lands in the same frame. -->
                        <div class="flex min-h-12 items-center gap-2">
                            <div class="min-w-0 flex-1">
                                <h3 class="wrap-break-word font-display text-xl font-bold leading-tight text-on-media">{entryText.title}</h3>
                                {#if view.name && capture.scientific_name && capture.scientific_name !== view.name}
                                    <p class="mt-0.5 wrap-break-word text-sm italic text-on-media/80">{capture.scientific_name}</p>
                                {/if}
                            </div>
                            <!-- Where the width is needed for the name, each icon alone still names itself. -->
                            {#if canPlay}
                                <button
                                    type="button"
                                    class="btn btn-on-dark min-h-11 min-w-11 shrink-0 gap-1.5 rounded-full px-0 text-xs lg:px-3.5"
                                    disabled={saving}
                                    onclick={() => onplay?.(capture, entryText.title)}
                                >
                                    <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z" /></svg>
                                    <span class="sr-only lg:not-sr-only">{$_('garden.explorer.play_clip_short', { default: 'Play clip' })}</span>
                                </button>
                            {/if}
                            {#if onopenrecord}
                                <button
                                    type="button"
                                    class="btn btn-on-dark min-h-11 min-w-11 shrink-0 gap-1.5 rounded-full px-0 text-xs lg:px-3.5"
                                    disabled={saving}
                                    onclick={() => onopenrecord?.(currentVisit)}
                                    data-garden-review-queue-open-record
                                >
                                    <span class="sr-only lg:not-sr-only">{$_('dashboard.review_session.full_record', { default: 'Open full record' })}</span>
                                    <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M7 17 17 7M9 7h8v8" stroke-linecap="round" stroke-linejoin="round" /></svg>
                                </button>
                            {/if}
                        </div>
                        <p class="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-2xs text-on-media/70">
                            <time datetime={capture.observed_at}>{formatDateTime(capture.observed_at)}</time>
                            <Separator />
                            <span class="wrap-anywhere">{capture.camera}</span>
                            {#if view.score !== null}
                                <Separator />
                                <span class="font-semibold tabular-nums {SCORE_TEXT_ON_MEDIA[scoreBand(view.score)]}">
                                    <span class="sr-only">{$_('detection.confidence', { default: 'Confidence' })}</span>
                                    {Math.round(view.score * 100)}%
                                </span>
                            {/if}
                            {#if currentVisit.capture_count > 1}
                                <Separator />
                                <span>
                                    {$_('garden.explorer.visit_heading', {
                                        values: { count: currentVisit.capture_count },
                                        default: '{count, plural, one {# capture in this visit} other {# captures in this visit}}'
                                    })}
                                </span>
                            {/if}
                        </p>
                    </div>
                </div>

                <div class="min-w-0 md:relative md:col-span-5" data-garden-review-queue-rail>
                    <div bind:this={rail} class="flex flex-col gap-4 p-4 md:absolute md:inset-0 md:overflow-y-auto">
                        <!-- Why this needs a person, in words, on the amber wash flagged rows carry elsewhere. -->
                        <p
                            bind:this={reasonElement}
                            class="-mx-4 -mt-4 flex items-start gap-2 bg-status-attention-soft px-4 py-3 text-sm text-ink focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
                            tabindex="-1"
                            data-garden-review-queue-reason
                        >
                            <span class="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-status-attention-line" aria-hidden="true"></span>
                            <span>{entryText.state}</span>
                        </p>

                        {#if photoMissing}
                            <p id="garden-review-queue-photo-note" class="text-xs text-muted">
                                {$_('garden.explorer.confirm_needs_photo', { default: 'An animal can be confirmed only while its photo is shown.' })}
                            </p>
                        {/if}

                        {#if view.nameState === 'suggested' && view.name && !capture.owner_identification}
                            <button
                                type="button"
                                class="btn btn-primary min-h-11 w-full shrink-0 px-3 py-2 text-sm"
                                disabled={saving || !photoReady}
                                aria-describedby={photoMissing ? 'garden-review-queue-photo-note' : undefined}
                                onclick={() => void acceptSuggestion()}
                                data-garden-review-queue-accept
                            >
                                <span class="min-w-0 wrap-anywhere">{$_('garden.explorer.confirm_name', { values: { name: view.name }, default: 'Confirm {name}' })}</span>
                            </button>
                        {/if}

                        {#if capture.review_token}
                            <div bind:this={pickerSlot}>
                                {#key `${capture.id}:${pickerKey}`}
                                    <GardenSpeciesPicker
                                        busy={saving || !photoReady}
                                        inline
                                        initialQuery={pickerSeed}
                                        saveLabel={capture.status === 'pending'
                                            ? $_('garden.rename.confirm_and_save', { default: 'Confirm & save species' })
                                            : $_('garden.rename.save', { default: 'Save species' })}
                                        onsave={(speciesId, name) => { void nameAndAdvance(speciesId, name); }}
                                    />
                                {/key}
                            </div>
                        {/if}

                        <GardenSecondOpinionPanel
                            {capture}
                            {identification}
                            loading={identificationLoading}
                            {provider}
                            busy={saving}
                            {photoReady}
                            onusecandidate={(speciesId, name) => nameAndAdvance(speciesId, name)}
                            onsearchcandidate={(query) => void searchFor(query)}
                        />
                    </div>
                </div>
            </div>

            <!-- Pinned under both columns, in the bird walkthrough's order: leave it for later on the left,
                 settle it without a species on the right. -->
            <div class="flex shrink-0 flex-wrap items-center gap-2 border-t border-line-soft px-4 py-3" data-garden-review-queue-actions>
                {#if error}
                    <p class="basis-full text-sm font-semibold text-status-fail" role="alert" data-garden-review-queue-error>{error}</p>
                {/if}
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 grow basis-32 px-3 py-2 text-xs sm:mr-auto sm:grow-0 sm:basis-auto"
                    disabled={saving}
                    onclick={() => advance(false)}
                    data-garden-review-queue-skip
                >
                    {$_('dashboard.review_session.skip', { default: 'Skip for now' })}
                </button>
                <button
                    type="button"
                    class="btn btn-ghost min-h-11 grow basis-32 px-3 py-2 text-xs sm:grow-0 sm:basis-auto"
                    disabled={saving}
                    onclick={() => void dismissCurrent()}
                    data-garden-review-queue-dismiss
                >
                    {$_('garden.dismiss', { default: 'Dismiss capture' })}
                </button>
                {#if capture.status === 'pending'}
                    <button
                        type="button"
                        class="btn btn-secondary min-h-11 grow px-3 py-2 text-xs sm:grow-0"
                        disabled={saving || !photoReady}
                        aria-describedby={photoMissing ? 'garden-review-queue-photo-note' : undefined}
                        onclick={() => void confirmUnnamed()}
                        data-garden-review-queue-confirm-unnamed
                    >
                        {$_('garden.confirm_manually', { default: 'Confirm animal manually' })}
                    </button>
                {/if}
            </div>
        {/if}
    </div>
</div>
