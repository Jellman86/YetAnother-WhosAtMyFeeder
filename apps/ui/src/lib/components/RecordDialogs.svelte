<script lang="ts">
    import { untrack } from 'svelte';
    import { _ } from 'svelte-i18n';
    import LazyModal from './LazyModal.svelte';
    import { loadDetectionModal, loadVideoPlayer } from './lazy-dialogs';
    import type { RecordVideo } from './record-video';
    import type { RecordVisit } from './record-visit';
    import type { RecordBlock } from './record/record-block';
    import { videoHeadingFor } from './video-heading';
    import type { BlockedCapture, Detection } from '../api';
    import { SvelteSet } from 'svelte/reactivity';
    import { fetchEvents, IdentificationChangedError, reclassifyDetection, UndoRefusedError } from '../api';
    import { birdNames } from '../naming';
    import { authStore } from '../stores/auth.svelte';
    import { detectionsStore } from '../stores/detections.svelte';
    import { fullVisitStore } from '../stores/full-visit.svelte';
    import { publicSettingsStore } from '../stores/public_settings.svelte';
    import { settingsStore } from '../stores/settings.svelte';
    import { toastStore } from '../stores/toast.svelte';
    import { withLiveFields } from '../utils/detection-sync';
    import { readingsReadKey, withReadings } from '../utils/record-readings';
    import { fetchFullVisitAndReport } from '../utils/full-visit-fetch';
    import { getErrorMessage } from '../utils/error-handling';
    import { logger } from '../utils/logger';
    import { canWatchRecordVideo, recordingClipsOn } from '../utils/record-access';
    import { selectReclassificationStrategy } from '../utils/reclassification';
    import { blockShownSpecies, undoOwnerDecision } from '../utils/species-block';

    /**
     * The one way a page opens a record and its video. The record offers the same controls and
     * information wherever it opens; only access decides what is shown. A page supplies what is truly
     * its own, such as dropping a row from its list after a delete.
     */
    interface Props {
        record: Detection | null;
        video: RecordVideo | null;
        /** The visit the record's capture belongs to, when the page opened it from that visit. Cleared on close. */
        visit?: RecordVisit | null;
        onViewSpecies: (speciesName: string, scientificName?: string | null) => void;
        /** Opens another page from the record. */
        onNavigate?: (path: string) => void;
        onDeleteSuccess?: (frigateEvent: string, detectionTime?: string) => void | Promise<void>;
        onHideSuccess?: (frigateEvent: string, detectionTime: string | undefined, isHidden: boolean) => void | Promise<void>;
        /** A bird correction, exclusion or recount, for a page that shows counts the server keeps. */
        onbirdschanged?: () => void;
        /** Block this species and its Undo, for a page that reads something of its own again after them. */
        onblock?: (detection: Detection) => Promise<BlockedCapture>;
        /** Another name was saved in a record, or its Undo was refused, so a block made there no longer stands. After a refusal, `reads` is what the capture reads now. */
        onblocksettled?: (eventId: string, refused: UndoRefusedError | null, reads: Detection | null) => void;
        onundo?: (detection: Detection, undoToken: string) => Promise<Detection>;
    }

    let {
        record = $bindable(),
        video = $bindable(),
        visit = $bindable(null),
        onViewSpecies,
        onNavigate,
        onDeleteSuccess,
        onHideSuccess,
        onbirdschanged,
        onblock = blockShownSpecies,
        onblocksettled,
        onundo = undoOwnerDecision
    }: Props = $props();

    const fullVisitsOn = $derived(
        recordingClipsOn(settingsStore.settings, publicSettingsStore.settings) && canWatchRecordVideo(authStore)
    );
    const fullVisitHandler = $derived.by(() => {
        const current = record;
        if (!current || !fullVisitsOn) return undefined;
        return () => fetchFullVisitAndReport(current.frigate_event);
    });

    // Not view state: it only tells a new open from a live update to the record already open.
    let probedEventId: string | null = null;
    $effect(() => {
        if (!fullVisitsOn || !record) return;
        const eventId = record.frigate_event;
        if (eventId !== probedEventId) {
            probedEventId = eventId;
            // A cached 'unavailable' may be wrong now if the clip was fetched in another tab.
            void fullVisitStore.ensureAvailability(eventId, { refresh: true, autoFetch: true });
        } else {
            void fullVisitStore.ensureAvailability(eventId, { autoFetch: true });
        }
    });

    // A reclassification or correction reaches `detectionsStore` from the server's event stream while
    // the record is open. This stays an effect, not a `$derived` copy, because the dialog edits the
    // bound record in place (a species change, an AI note): a derived merge would hand it a fresh,
    // unproxied object on every store change and lose those edits. `withLiveFields` keeps the same
    // object when nothing shown changed, so this never writes back what it just read.
    $effect(() => {
        const current = record;
        if (!current) return;
        const updated = detectionsStore.detections.find((d) => d.frigate_event === current.frigate_event)
            ?? waitingUpdate(current.frigate_event);
        const next = withLiveFields(current, updated);
        if (next !== current) record = next;
    });

    /** What is known of a capture that waits in Needs your call, which the store's list leaves out (#1389). */
    function waitingUpdate(eventId: string): Partial<Detection> | undefined {
        const patch = detectionsStore.getDetectionPatch(eventId);
        return patch?.held_for_review ? patch : undefined;
    }

    // An identification can name a bird the owner keeps, and the server then moves the record to
    // Garden while it is open here. The record stays open, now as a hidden one, and says so.
    $effect(() => {
        const moved = detectionsStore.movedToGarden;
        if (!moved) return;
        untrack(() => {
            const shown = record ?? playedFrom?.record;
            if (shown?.frigate_event !== moved.frigate_event || shown.is_hidden) return;
            const next = withLiveFields(shown, moved);
            if (record) record = next;
            else if (playedFrom) playedFrom = { ...playedFrom, record: next };
            toastStore.success($_('detection.moved_to_garden', { default: 'Moved to Garden. The bird record is hidden; show it again from Hidden to restore it.' }));
        });
    });

    // An owner's record shows the snapshot and video readings when they disagree (#804). List reads
    // leave those out, so the record reads its own detail when it opens and again when its video
    // reading finishes. The key moves only for those, so an unrelated live edit neither repeats nor
    // cancels the read; only the video reading and its comparison are taken from the answer.
    const readingsKey = $derived(
        record
            ? readingsReadKey(record, detectionsStore.settledReclassifications.get(record.frigate_event), authStore.hasOwnerAccess)
            : null
    );
    $effect(() => {
        if (!readingsKey) return;
        const opened = untrack(() => record);
        if (!opened) return;
        const eventId = opened.frigate_event;
        const controller = new AbortController();
        // Hidden captures are asked for only when the opened record is one, as from the Hidden list.
        fetchEvents({ eventId, includeHidden: opened.is_hidden === true, limit: 1, fields: 'detail', requestKey: null, signal: controller.signal })
            .then(([detail]) => {
                const current = record;
                if (controller.signal.aborted || !detail || current?.frigate_event !== eventId) return;
                const next = withReadings(current, detail);
                if (next !== current) record = next;
            })
            .catch((error: unknown) => {
                if (!controller.signal.aborted) logger.warn('Could not read the record readings', { eventId, error });
            });
        return () => controller.abort();
    });

    // A visit belongs to the record it was opened with; a closed record takes it along, so the next
    // record a page opens never shows a visit read for an earlier one.
    function closeRecord(): void {
        record = null;
        visit = null;
    }

    // The record a video was played from, so closing the player returns to it (#1241).
    let playedFrom: { frigateEvent: string; record: Detection; visit: RecordVisit | null } | null = null;

    function play(frigateEvent: string, playIntent: 'auto' | 'user' = 'auto'): void {
        const shown = record;
        playedFrom = shown ? { frigateEvent, record: shown, visit } : null;
        video = {
            frigateEvent,
            heading: shown ? videoHeadingFor(shown, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary, $birdNames) : null,
            shareToken: null,
            playIntent
        };
        // One overlay at a time: the player replaces the record, and gives it back when it closes.
        closeRecord();
    }

    function closeVideo(): void {
        const back = playedFrom?.frigateEvent === video?.frigateEvent ? playedFrom : null;
        playedFrom = null;
        video = null;
        if (back) {
            record = back.record;
            visit = back.visit;
        }
    }

    function viewSpecies(speciesName: string): void {
        const scientificName = record?.scientific_name ?? null;
        leaveRecord();
        onViewSpecies(speciesName, scientificName);
    }

    // The last block made from a record keeps its Undo until another decision or until the record is
    // closed, as in Needs your call. It is held here, not in the record, so that watching the video
    // in between does not lose it.
    let lastBlock = $state.raw<RecordBlock | null>(null);
    // Not view state: a block answered after its record was closed must not leave an Undo for the next opening.
    let closings = 0;
    // The captures whose block or Undo is still unanswered: one decision at a time on each, whichever dialog asked.
    const deciding = new SvelteSet<string>();

    /** The record a video was played from comes back as it was kept, so what was decided meanwhile is kept with it. */
    function carryToPlayedRecord(changed: Detection): void {
        if (playedFrom?.record.frigate_event !== changed.frigate_event) return;
        playedFrom = { ...playedFrom, record: { ...playedFrom.record, ...changed } };
    }

    function leaveRecord(): void {
        closings += 1;
        lastBlock = null;
        closeRecord();
    }

    function settleBlock(eventId: string, changes: Partial<RecordBlock>): void {
        if (lastBlock?.eventId === eventId) lastBlock = { ...lastBlock, ...changes };
    }

    async function blockSpecies(species: string): Promise<void> {
        const shown = record;
        if (!shown || deciding.has(shown.frigate_event)) return;
        const eventId = shown.frigate_event;
        const closingsBefore = closings;
        const session = authStore.sessionGeneration;
        deciding.add(eventId);
        try {
            const { capture, undoToken } = await onblock(shown);
            if (closings !== closingsBefore || session !== authStore.sessionGeneration) return;
            carryToPlayedRecord(capture);
            lastBlock = { eventId, species, undoToken, undo: 'ready' };
        } catch (error) {
            // Said already, where it was refused. What the refusal named may not be all that changed.
            if (error instanceof IdentificationChangedError && session === authStore.sessionGeneration) await readAgain(eventId);
        } finally {
            deciding.delete(eventId);
        }
    }

    async function undoBlock(): Promise<void> {
        const shown = record;
        const block = lastBlock;
        if (!shown || !block?.undoToken || block.eventId !== shown.frigate_event || deciding.has(block.eventId)) return;
        const { eventId, undoToken } = block;
        const session = authStore.sessionGeneration;
        deciding.add(eventId);
        settleBlock(eventId, { undo: 'working' });
        try {
            const restored = await onundo(shown, undoToken);
            if (session !== authStore.sessionGeneration) return;
            carryToPlayedRecord(restored);
            settleBlock(eventId, { undoToken: null, undo: 'undone' });
        } catch (error) {
            if (session !== authStore.sessionGeneration) return;
            if (!(error instanceof UndoRefusedError)) {
                settleBlock(eventId, { undo: 'failed' });
                return;
            }
            settleBlock(eventId, { undoToken: null, undo: 'refused', refusal: error.message });
            const reads = await readAgain(eventId);
            onblocksettled?.(eventId, error, reads);
        } finally {
            deciding.delete(eventId);
        }
    }

    function speciesSaved(eventId: string): void {
        if (lastBlock?.eventId === eventId) lastBlock = null;
        onblocksettled?.(eventId, null, null);
    }

    /** Shows what an open record reads now, after a refusal said it changed elsewhere, and answers with it. */
    async function readAgain(eventId: string): Promise<Detection | null> {
        const session = authStore.sessionGeneration;
        try {
            const [detail] = await fetchEvents({ eventId, includeHidden: true, limit: 1, fields: 'detail', requestKey: null });
            if (!detail || session !== authStore.sessionGeneration) return null;
            detectionsStore.updateDetection(detail);
            carryToPlayedRecord(detail);
            if (record?.frigate_event === eventId) record = { ...record, ...detail };
            return detail;
        } catch (error) {
            logger.warn('Could not read the record again', { eventId, error });
            return null;
        }
    }

    async function reclassify(detection: Detection): Promise<void> {
        const eventId = detection.frigate_event;
        const requestedStrategy = selectReclassificationStrategy(detection.has_clip, fullVisitStore.fetchState[eventId]);
        try {
            const result = await reclassifyDetection(eventId, requestedStrategy);
            if (result.status === 'queued') return;
            if (!result.updated) {
                toastStore.warning($_('notifications.reclassify_no_result'));
                return;
            }
            if (result.actual_strategy && result.actual_strategy !== requestedStrategy) {
                toastStore.warning($_('notifications.reclassify_fallback'));
            }
        } catch (error) {
            detectionsStore.dismissReclassification(eventId);
            const message = getErrorMessage(error);
            logger.error('Failed to start reclassification', error);
            toastStore.error($_('notifications.reclassify_failed', { values: { message } }));
        }
    }

</script>

{#if record}
    <LazyModal loader={loadDetectionModal} onclose={closeRecord}>
        {#snippet children(DetectionModal)}
            {#if record}
                <DetectionModal
                    detection={record}
                    visit={visit?.frigateEvent === record.frigate_event ? visit : null}
                    fullClipSeconds={fullVisitStore.getDurationSeconds(record.frigate_event)}
                    llmReady={settingsStore.llmReady}
                    fullVisitAvailable={fullVisitStore.availability[record.frigate_event] === 'available'}
                    fullVisitFetched={fullVisitStore.fetchState[record.frigate_event] === 'ready'}
                    fullVisitFetchState={fullVisitStore.fetchState[record.frigate_event] ?? 'idle'}
                    onClose={leaveRecord}
                    block={lastBlock?.eventId === record.frigate_event ? lastBlock : null}
                    blockDeciding={deciding.has(record.frigate_event)}
                    onBlockSpecies={blockSpecies}
                    onUndoBlock={undoBlock}
                    onSpeciesSaved={speciesSaved}
                    onReclassify={reclassify}
                    onFetchFullVisit={fullVisitHandler}
                    onPlayVideo={play}
                    onViewSpecies={viewSpecies}
                    {onNavigate}
                    {onDeleteSuccess}
                    {onHideSuccess}
                    {onbirdschanged}
                />
            {/if}
        {/snippet}
    </LazyModal>
{/if}

{#if video}
    <LazyModal loader={loadVideoPlayer} onclose={closeVideo}>
        {#snippet children(VideoPlayer)}
            {#if video}
                <VideoPlayer
                    frigateEvent={video.frigateEvent}
                    heading={video.heading}
                    shareToken={video.shareToken}
                    playIntent={video.playIntent}
                    initialFullVisitPromoted={fullVisitStore.fetchState[video.frigateEvent] === 'ready'}
                    onClose={closeVideo}
                />
            {/if}
        {/snippet}
    </LazyModal>
{/if}
