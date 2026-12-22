<script lang="ts">
    import { onMount } from 'svelte';
    import { get } from 'svelte/store';
    import { _ } from 'svelte-i18n';
    import DialogHeader from './ui/DialogHeader.svelte';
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
    import { toastStore } from '../stores/toast.svelte';
    import { formatDateTime } from '../utils/datetime';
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
    let cursor = $state(0);
    let decided = $state(0);
    let skipped = $state(0);
    let saving = $state(false);
    let error = $state<string | null>(null);
    let pickerSeed = $state('');
    let pickerKey = $state(0);
    let identification = $state.raw<GardenIdentificationStatus | null>(null);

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
    const photoFailed = $derived(Boolean(capture && (showingSavedCrop ? failedCrop === capture.id : originalFailed)));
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
                // Panel stays usable with species picker even if model status fails.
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
    }

    async function runDecision(work: () => Promise<unknown>, toastText?: string): Promise<void> {
        if (saving || !capture) return;
        saving = true;
        error = null;
        try {
            await work();
            gardenHistory.invalidate();
            onchanged();
            if (toastText) toastStore.success(toastText);
            advance(true);
        } catch (failure) {
            error = getErrorMessage(failure) || $_('garden.save_error', { default: 'Could not save your review. Try again.' });
            toastStore.error(error);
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
        class="relative flex max-h-dvh w-full max-w-5xl flex-col overflow-hidden rounded-none border border-line bg-surface shadow-2xl sm:max-h-sheet sm:rounded-2xl"
        role="dialog"
        aria-modal="true"
        aria-labelledby="garden-review-queue-title"
        aria-busy={saving}
        tabindex="-1"
        data-garden-review-queue-modal
    >
        <DialogHeader
            label={$_('dashboard.review_queue.title', { default: 'Needs your call' })}
            onClose={onclose}
            closeDisabled={saving}
            closeData={{ 'data-garden-review-queue-close': true }}
            startOnClose
        >
            {#snippet actions()}
                <div class="flex items-center gap-2">
                    <GardenExplorerMarker compact />
                    {#if currentVisit}
                        <span class="rounded-full bg-surface-raised px-2.5 py-1 text-xs font-semibold tabular-nums text-muted" data-garden-review-queue-position>
                            {$_('dashboard.review_session.position', {
                                values: { position: cursor + 1, total },
                                default: '{position} of {total}'
                            })}
                        </span>
                    {/if}
                    {#if capture && authStore.hasOwnerAccess}
                        <CaptureDiagnosticTrigger kind="garden" captureId={capture.id} />
                    {/if}
                </div>
            {/snippet}
        </DialogHeader>

        {#if !currentVisit || !capture || !view || !entryText}
            <div class="flex flex-col items-center justify-center gap-4 px-6 py-12 text-center" data-garden-review-queue-done>
                <h3 id="garden-review-queue-title" class="font-display text-2xl font-bold text-strong">
                    {skipped > 0
                        ? $_('dashboard.review_session.done_with_skips', { default: 'Queue worked through' })
                        : $_('dashboard.review_session.done', { default: 'Queue clear' })}
                </h3>
                <p class="text-sm text-muted">
                    {$_('dashboard.review_session.summary', {
                        values: { resolved: decided, skipped },
                        default: '{resolved} decided, {skipped} skipped'
                    })}
                </p>
                {#if moreWaiting > 0}
                    <p class="text-xs text-muted">
                        {$_('dashboard.review_session.more_waiting', {
                            values: { count: moreWaiting },
                            default: '{count, plural, one {# more is waiting. Open the queue again to carry on.} other {# more are waiting. Open the queue again to carry on.}}'
                        })}
                    </p>
                {/if}
                <button type="button" class="btn btn-primary min-h-11 px-5 text-sm" onclick={onclose}>
                    {$_('dashboard.review_session.back', { default: 'Back to the dashboard' })}
                </button>
            </div>
        {:else}
            <div class="flex flex-1 flex-col overflow-y-auto overscroll-contain lg:grid lg:grid-cols-2 lg:overflow-hidden">
                <div class="flex min-h-0 shrink-0 flex-col bg-media lg:shrink lg:overflow-y-auto lg:border-r lg:border-line">
                    <div bind:clientWidth={mediaWidth} bind:clientHeight={mediaHeight} class="relative aspect-4/3 min-h-72 min-w-0 shrink-0 overflow-hidden bg-media sm:aspect-video lg:flex-1">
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
                                    class="absolute inset-0 z-20 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus-on-dark"
                                    aria-label={$_('garden.explorer.show_whole_photo', { default: 'Show whole photo' })}
                                    aria-pressed={peek.pinned && showingWhole}
                                    onmouseenter={() => peekPhoto('enter')}
                                    onmouseleave={peek.leave}
                                    onfocus={() => peekPhoto('show')}
                                    onblur={peek.leave}
                                    onclick={() => peekPhoto('toggle')}
                                >
                                    <span class="absolute bottom-3 left-3 right-3 rounded-sm bg-media/70 p-2 text-xs text-on-media">
                                        {showingWhole
                                            ? $_('garden.explorer.whole_photo_hint', { default: 'Whole photo. Select again to return to the crop.' })
                                            : $_('garden.explorer.crop_photo_hint', { default: 'Animal crop. Open the whole photo for context.' })}
                                    </span>
                                </button>
                            {/if}
                        {:else}
                            <p class="absolute inset-0 flex items-center justify-center p-4 text-center text-sm text-on-media/70">
                                {$_('garden.snapshot_unavailable', { default: 'Snapshot unavailable' })}
                            </p>
                        {/if}
                        <div class="absolute left-3 top-3 z-30"><GardenExplorerMarker overlay /></div>
                    </div>

                    {#if canPlay || currentVisit.capture_count > 1}
                        <div class="flex flex-wrap items-center justify-between gap-2 bg-media px-5 py-3">
                            {#if currentVisit.capture_count > 1}
                                <span class="text-xs text-on-media/80">
                                    {$_('garden.explorer.visit_heading', {
                                        values: { count: currentVisit.capture_count },
                                        default: '{count, plural, one {# capture in this visit} other {# captures in this visit}}'
                                    })}
                                </span>
                            {:else}
                                <span></span>
                            {/if}
                            {#if canPlay}
                                <button
                                    type="button"
                                    class="btn btn-secondary min-h-11 gap-2 px-3 text-xs"
                                    disabled={saving}
                                    onclick={() => onplay?.(capture, entryText.title)}
                                >
                                    <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z" /></svg>
                                    {$_('garden.explorer.play_clip_short', { default: 'Play clip' })}
                                </button>
                            {/if}
                        </div>
                    {/if}
                </div>

                <div class="min-w-0 space-y-5 p-5 sm:p-6 lg:overflow-y-auto" data-garden-review-queue-rail>
                    <div class="space-y-1.5">
                        <h3 id="garden-review-queue-title" class="font-display text-2xl font-bold text-strong">
                            {entryText.title}
                        </h3>
                        <p class="flex items-start gap-2 text-sm font-semibold text-status-attention" role="status">
                            <span class="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-status-attention-line" aria-hidden="true"></span>
                            {entryText.state}
                        </p>
                        <p class="text-xs text-muted">
                            <time datetime={capture.observed_at}>{formatDateTime(capture.observed_at)}</time> &middot; {capture.camera}
                        </p>
                    </div>

                    {#if error}
                        <p class="text-sm font-semibold text-status-fail" role="alert">{error}</p>
                    {/if}

                    {#if view.nameState === 'suggested' && view.name && !capture.owner_identification}
                        <button
                            type="button"
                            class="btn btn-primary min-h-11 w-full px-4 text-sm"
                            disabled={saving || !photoReady}
                            onclick={() => void acceptSuggestion()}
                            data-garden-review-queue-accept
                        >
                            {$_('garden.explorer.confirm_name', { values: { name: view.name }, default: 'Confirm {name}' })}
                        </button>
                    {/if}

                    {#if capture.review_token}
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
                    {/if}

                    <GardenSecondOpinionPanel
                        {capture}
                        {identification}
                        {provider}
                        busy={saving}
                        {photoReady}
                        onusecandidate={(speciesId, name) => nameAndAdvance(speciesId, name)}
                        onsearchcandidate={(query) => { pickerSeed = query; pickerKey += 1; }}
                    />

                    <div class="flex flex-wrap gap-2 border-t border-line-soft pt-4">
                        {#if capture.status === 'pending'}
                            <button
                                type="button"
                                class="btn btn-secondary min-h-11 px-3 text-xs"
                                disabled={saving || !photoReady}
                                onclick={() => void confirmUnnamed()}
                                data-garden-review-queue-confirm-unnamed
                            >
                                {$_('garden.confirm_manually', { default: 'Confirm animal manually' })}
                            </button>
                        {/if}
                        <button
                            type="button"
                            class="btn btn-secondary min-h-11 px-3 text-xs"
                            disabled={saving}
                            onclick={() => void dismissCurrent()}
                            data-garden-review-queue-dismiss
                        >
                            {$_('garden.dismiss', { default: 'Dismiss capture' })}
                        </button>
                        <button
                            type="button"
                            class="btn btn-ghost min-h-11 px-3 text-xs"
                            disabled={saving}
                            onclick={() => advance(false)}
                            data-garden-review-queue-skip
                        >
                            {$_('dashboard.review_session.skip', { default: 'Skip for now' })}
                        </button>
                        {#if onopenrecord}
                            <button
                                type="button"
                                class="btn btn-ghost min-h-11 px-3 text-xs"
                                disabled={saving}
                                onclick={() => onopenrecord?.(currentVisit)}
                                data-garden-review-queue-open-record
                            >
                                {$_('dashboard.review_session.full_record', { default: 'Open full record' })}
                            </button>
                        {/if}
                    </div>
                </div>
            </div>
        {/if}
    </div>
</div>
