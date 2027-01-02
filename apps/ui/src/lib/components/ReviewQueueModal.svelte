<script lang="ts">
    import { weatherConditionMessage } from '../utils/weather-condition';
    import Separator from './Separator.svelte';
    import DialogCloseButton from './DialogCloseButton.svelte';
    import ClassificationSource from './ClassificationSource.svelte';
    import { onDestroy, onMount, tick, untrack } from 'svelte';
    import { fetchFeederSpecies, fetchSnapshotCandidates, getSnapshotUrl, getThumbnailUrl, searchSpecies, updateCountedBird } from '../api';
    import type { BirdObservation, Detection, SearchResult, SnapshotCandidate } from '../api';
    import FrameStrip from './FrameStrip.svelte';
    import CountedBirds from './CountedBirds.svelte';
    import MediaImage from './MediaImage.svelte';
    import SecondOpinionPanel from './record/SecondOpinionPanel.svelte';
    import { candidateRequestSpecies } from '../utils/second-opinion';
    import { birdNames } from '../naming';
    import { settingsStore } from '../stores/settings.svelte';
    import { authStore } from '../stores/auth.svelte';
    import { detectionsStore } from '../stores/detections.svelte';
    import {
        currentMoment,
        groupCandidatesIntoMoments,
        momentImageUrl,
        outlineLabelClass,
        outlineLabelPlace,
        type FrameMoment
    } from '../utils/frame-moments';
    import { isUnknownBird, resolveCountScene, sceneGeometryIsValid, type SourceSize } from '../utils/count-scene';
    import {
        computeCropViewport,
        DEFAULT_REVIEW_CONFIDENCE_THRESHOLD,
        findMatchingCropCandidateForBird,
        isBirdUncertain,
        partitionReviewMoments,
        shouldAutoFocusUncertainBird,
        singleUncertainBirdToSync
    } from '../utils/review-focus';
    import { feederSpeciesEmptyNote, speciesPickerHeading, speciesPickerNames, withoutCurrentSpecies } from '../utils/species-picker';
    import { getManualTagSearchOptions } from '../search/manual-tag-search';
    import { confirmAction } from '../stores/confirm_dialog.svelte';
    import { advance, advancePast, createReviewSession, refreshCurrent, retire, returnTo, stillSkipped, type ReviewSession } from '../utils/review-session';
    import type { SkipStatus } from '../utils/review-skips';
    import { finishedBefore, noLongerWaiting, waitingBeyond, type LocalWrite, type QueueReading } from '../utils/review-reading';
    import { IdentificationChangedError, UndoRefusedError, type BlockedCapture } from '../api/classifier';
    import { formatDate, formatTime } from '../utils/datetime';
    import { trapFocus } from '../utils/focus-trap';
    import { lockDocumentScroll } from '../utils/document-scroll-lock';
    import { registerModalHistory } from '../utils/modal-history';
    import { portal } from '../utils/portal';
    import { SCORE_TEXT_ON_MEDIA, scoreBand } from '../utils/score-tone';
    import { findMatchingFullFrameCandidate, sameFrameCropCandidates } from '../utils/detection-evidence';
    import { WholeScenePeek } from '../utils/whole-scene-peek.svelte';
    import { reviewReasonFor, reviewReasonNote, reviewSuggestion, speciesWasRejected, type ReviewReason } from '../utils/review-queue';
    import { deskWindowStart, type DeskWindowKind } from '../utils/desk-window';
    import { toAppPath } from '../app/url-base';
    import { _ } from 'svelte-i18n';

    interface Props {
        queue: Detection[];
        /** Waiting beyond this list, so finishing it does not mean nothing is left. */
        moreWaiting?: number;
        /** Why each detection is queued; absent means a low score. */
        reasons?: Map<string, ReviewReason>;
        /**
         * Each decision answers with the token that undoes it, or null when it cannot be undone. A pick
         * may carry `followUp`, the rest of the same decision (the counted bird it renames), for the
         * page to run before it counts the decision as settled.
         */
        onidentify: (
            detection: Detection,
            species: string,
            followUp?: (undoToken: string | null) => Promise<void>,
            modelId?: string | null
        ) => Promise<string | null | void> | void;
        onhide: (detection: Detection) => Promise<string | null | void> | void;
        /** Block the suggested species and return the capture with its name cleared. */
        onblock?: (detection: Detection) => Promise<BlockedCapture>;
        /** Put the capture back as it was before its decision, and return it as it reads now (#1179). */
        onundo?: (detection: Detection, undoToken: string) => Promise<Detection>;
        /** Skip for now: send the capture to the back of the queue for next time too (#1183). */
        onskip?: (detection: Detection) => void;
        /** How each capture's latest skip is getting on with the server. */
        skipStatuses?: ReadonlyMap<string, SkipStatus>;
        /** The server's latest full reading of what waits, and the decisions written since (#1183). */
        reading?: QueueReading | null;
        writes?: readonly LocalWrite[];
        /** Whether the latest full read failed, so what waits is not known. */
        readFailed?: boolean;
        /** The walkthrough finished: read the queue once more. Answers when it finished. */
        onfinish?: () => number;
        onretry?: () => void;
        windowKind?: DeskWindowKind;
        /** Delete outright, for when Frigate caught a rock rather than a bird (#375). */
        ondelete?: (detection: Detection) => Promise<void> | void;
        onopen?: (detection: Detection) => void;
        /**
         * Hidden while a record it opened is on screen, so closing that record comes back to the same
         * capture with its position, decisions and Undo intact (#1241).
         */
        setAside?: boolean;
        onclose: () => void;
        onbirdschanged?: () => void;
    }

    let { queue, moreWaiting = 0, reasons, onidentify, onhide, onblock, onundo, onskip, skipStatuses, reading = null, writes = [], readFailed = false, onfinish, onretry, windowKind = 'rolling', ondelete, onopen, setAside = false, onclose, onbirdschanged }: Props = $props();

    let walkState = $state<ReviewSession>(untrack(() => createReviewSession(queue)));
    // A capture the server's reading no longer lists leaves the walkthrough, so nothing is offered on
    // one decided or hidden elsewhere. A capture with a decision on its way, or settled after that
    // reading began, is unknown to it and stays put: its answer and its Undo need it here.
    const absent = $derived(noLongerWaiting(walkState.items.map((item) => item.frigate_event), reading, writes));
    // A capture blocked here stays open as Unknown bird for a name while the walkthrough runs, even
    // one older than the window that the queue no longer lists (it links to Explorer instead). Once
    // the walkthrough is done, the summary says what the reading says about it.
    let blockedHere = $state.raw<ReadonlySet<string>>(new Set());
    // A capture refreshed after a 409 conflict (#1232) now carries a newer identification than the
    // opening snapshot: ignore its stale opening reason so a newly named species can be confirmed
    // in one click, and show the server's update message in place of the stale reason note.
    let refreshedHere = $state.raw<ReadonlyMap<string, string>>(new Map());
    const session = $derived.by((): ReviewSession => {
        const open = retire(walkState, withoutBlocked(absent, blockedHere));
        return open.done && blockedHere.size > 0 ? retire(walkState, absent) : open;
    });
    // The queue is called clear, or anything said to wait beyond it, only from a reading begun after
    // the walkthrough finished and that every decision had reached.
    let finishedAt = $state<number | null>(null);
    $effect(() => {
        // Asks the server once the walkthrough is done, however it got there (a decision, a skip, or
        // a capture leaving), and forgets the answer when Undo opens it again.
        const done = session.done;
        untrack(() => {
            if (!done) finishedAt = null;
            else if (finishedAt === null) finishedAt = onfinish?.() ?? null;
        });
    });
    const confirmed = $derived(!onfinish || (finishedAt !== null && finishedBefore(reading, writes, finishedAt)));
    const queueClear = $derived(
        confirmed && (onfinish && reading ? reading.total === 0 : session.skipped === 0 && moreWaiting === 0)
    );
    const beyond = $derived(
        !confirmed ? 0 : onfinish && reading ? waitingBeyond(stillSkipped(session), reading) : moreWaiting
    );

    function withoutEvent(eventIds: ReadonlySet<string>, eventId: string): ReadonlySet<string> {
        return eventIds.has(eventId) ? new Set([...eventIds].filter((id) => id !== eventId)) : eventIds;
    }

    function withoutBlocked(eventIds: ReadonlySet<string>, blocked: ReadonlySet<string>): ReadonlySet<string> {
        if (eventIds.size === 0 || blocked.size === 0) return eventIds;
        return new Set([...eventIds].filter((id) => !blocked.has(id)));
    }

    function withoutRefreshed(entries: ReadonlyMap<string, string>, eventId: string): ReadonlyMap<string, string> {
        if (!entries.has(eventId)) return entries;
        const next = new Map(entries);
        next.delete(eventId);
        return next;
    }
    const rejectedSpecies = $derived(speciesWasRejected(session.current));
    const rejectedOutsideWindow = $derived(rejectedSpecies && session.current !== null
        && Date.parse(session.current.detection_time) < deskWindowStart(windowKind, new Date()));
    let reasonElement = $state<HTMLParagraphElement>();
    // The photograph is the record's own saved snapshot, the picture already chosen for it. The
    // candidate list only describes it: which frames exist, where the crop sits in its scene,
    // which birds were counted. A candidate file can be gone while its row remains, so the list
    // never swaps a working photograph for one of its own URLs.
    let fullFrame = $state<SnapshotCandidate | null>(null);
    let cropLoading = $state(false);
    /** The last read of the frames failed, so nobody knows whether any were kept. */
    let framesFailed = $state(false);
    /** A finished reclassification can also save a new photograph and frames for this capture. */
    const settledMediaVersion = $derived(
        session.current ? detectionsStore.settledMediaVersion(session.current.frigate_event) : 0
    );
    // Every frame kept from the visit is shown in an inspection-only strip so the reviewer can
    // inspect uncertain birds up close without accidentally overwriting the record's photograph.
    let candidates = $state<SnapshotCandidate[]>([]);
    let countedBirds = $state<BirdObservation[]>([]);
    /** Advanced on every reread of the birds, so an edit answered after it is not applied. */
    let countedBirdsGeneration = $state(0);
    let countedBirdsLoading = $state(false);
    let countedBirdsError = $state(false);
    const countedParentIdentity = $derived(JSON.stringify([
        session.current?.category_name, session.current?.scientific_name, session.current?.common_name,
        session.current?.display_name, session.current?.score, session.current?.manual_tagged
    ]));
    let photograph = $state<SnapshotCandidate | null>(null);
    const wholeSceneCrops = $derived(sameFrameCropCandidates(candidates, photograph));
    let currentCandidateId = $state<string | null>(null);
    let asRecordedCurrent = $state(false);
    type InspectionTarget =
        | { kind: 'moment'; momentKey: string }
        | { kind: 'bird'; birdId: number; auto?: boolean };
    let inspected = $state<InspectionTarget | null>(null);
    let inspectionTouched = $state(false);
    let showOtherConfidentBirds = $state(false);
    let failedInspectUrls = $state<ReadonlySet<string>>(new Set());
    let countSceneSize = $state<{ src: string; size: SourceSize } | null>(null);

    const confidenceThreshold = $derived(
        settingsStore.settings?.classification_threshold ?? DEFAULT_REVIEW_CONFIDENCE_THRESHOLD
    );
    const moments = $derived<FrameMoment[]>(
        // The current frame still has the saved photograph even when its candidate files expired.
        groupCandidatesIntoMoments(candidates.filter((item) =>
            item.thumbnail_url || item.image_url || item.candidate_id === currentCandidateId
        ), { currentCandidateId })
    );
    const activeMoment = $derived(currentMoment(moments, currentCandidateId, asRecordedCurrent));
    const momentPartition = $derived(
        partitionReviewMoments(moments, session.current, activeMoment?.key ?? null, confidenceThreshold)
    );
    const displayedMoments = $derived(showOtherConfidentBirds ? moments : momentPartition.focusMoments);
    const countScene = $derived(resolveCountScene(countedBirds, candidates));
    const uncertainCountedBirds = $derived(
        countedBirds.filter((bird) => isBirdUncertain(bird, confidenceThreshold))
    );
    const inspectedMoment = $derived.by(() => {
        const target = inspected;
        if (target?.kind !== 'moment') return null;
        return moments.find((moment) => moment.key === target.momentKey) ?? null;
    });
    const inspectedBird = $derived.by(() => {
        const target = inspected;
        if (target?.kind !== 'bird') return null;
        return countedBirds.find((bird) => bird.id === target.birdId && !bird.is_hidden) ?? null;
    });
    const inspectedBirdCropCandidate = $derived(
        inspectedBird ? findMatchingCropCandidateForBird(inspectedBird, candidates) : null
    );
    const inspectedDirectUrl = $derived.by((): string | null => {
        if (inspectedMoment) {
            const url = momentImageUrl(inspectedMoment);
            return url && !failedInspectUrls.has(url) ? url : null;
        }
        if (inspectedBird && inspectedBirdCropCandidate?.image_url) {
            const url = inspectedBirdCropCandidate.image_url;
            return !failedInspectUrls.has(url) ? url : null;
        }
        return null;
    });
    const inspectedSceneUrl = $derived(
        inspectedBird && !inspectedDirectUrl && countScene.status === 'ready' && !failedInspectUrls.has(countScene.imageUrl)
            ? countScene.imageUrl
            : null
    );
    const inspectedSceneViewport = $derived.by(() => {
        if (!inspectedBird || !inspectedSceneUrl) return null;
        if (!countSceneSize || countSceneSize.src !== inspectedSceneUrl) return null;
        if (!sceneGeometryIsValid([inspectedBird], countSceneSize.size)) return null;
        return computeCropViewport(inspectedBird.crop_box, countSceneSize.size);
    });
    const showingInspection = $derived(Boolean(inspectedDirectUrl || inspectedSceneViewport));
    const inspectedStripKey = $derived(
        inspectedMoment
            ? inspectedMoment.key
            : inspectedBird && inspectedBirdCropCandidate
              ? (moments.find((moment) => moment.crop?.candidate_id === inspectedBirdCropCandidate.candidate_id)?.key ?? null)
              : null
    );

    // The photograph is the crop; the whole scene is a look, not a mode (#256). Same
    // controller as the detection record, so the two surfaces behave alike.
    // A whole scene that failed to load is not offered again; the photograph stays where it was.
    let failedSceneUrls = $state<ReadonlySet<string>>(new Set());
    const wholeSceneSources = $derived(
        // Full resolution only: a scene thumbnail is too small to judge by and cannot carry the outlines.
        [fullFrame?.image_url].filter(
            (url): url is string => !!url && !failedSceneUrls.has(url)
        )
    );
    const canPeek = $derived(!showingInspection && Boolean(photograph?.crop_box) && wholeSceneSources.length > 0);
    const wholeScene = new WholeScenePeek(() => canPeek);
    let search = $state('');
    let deciding = $state(false);
    let dialogEl = $state<HTMLElement | null>(null);

    // The queue is captured once on open: items resolving underneath would move the
    // ground while someone is working, and the count is shown up front.
    // An 11,000-label list sorted alphabetically opens on earthworms and spiders, which is
    // no help at a bird feeder. Until someone types, offer what this feeder actually sees.
    // The same opening list as "Pick a different species" on the full record (#503): the
    // feeder's own species, most visits first, and nothing it has never recorded (#1175).
    // Today's sightings alone offered two species on a feeder with forty.
    let feederSpecies = $state.raw<SearchResult[] | null>(null);
    let feederSpeciesFailed = $state(false);
    fetchFeederSpecies()
        .then((results) => (feederSpecies = results))
        .catch(() => (feederSpeciesFailed = true));

    // Typing searches the species catalogue, not the raw classifier labels: many models
    // label by scientific name only, so "Goldcrest" matched nothing while "Regulus regulus"
    // did. The answer is kept with the words it answers, so a late reply to an earlier
    // query can never fill the list under a newer one.
    const SEARCH_DEBOUNCE_MS = 200;
    let searchAnswer = $state.raw<{ term: string; results: SearchResult[]; failed: boolean } | null>(null);
    const searchTerm = $derived(search.trim());
    const searching = $derived(searchTerm.length > 0);
    const currentAnswer = $derived(searching && searchAnswer?.term === searchTerm ? searchAnswer : null);

    $effect(() => {
        const term = searchTerm;
        // Clearing, moving to the next visit, closing, or losing owner access all rerun or
        // tear down this effect, which abandons whatever search was still outstanding.
        if (!term || !authStore.hasOwnerAccess) return;
        const controller = new AbortController();
        const timer = setTimeout(async () => {
            const options = getManualTagSearchOptions(term);
            try {
                const results = await searchSpecies(term, options.limit, options.hydrateMissing, controller.signal);
                if (!controller.signal.aborted) searchAnswer = { term, results, failed: false };
            } catch {
                if (!controller.signal.aborted) searchAnswer = { term, results: [], failed: true };
            }
        }, SEARCH_DEBOUNCE_MS);
        return () => {
            clearTimeout(timer);
            controller.abort();
        };
    });

    const matches = $derived.by(() => {
        const results = searching
            ? (currentAnswer?.results ?? [])
            : withoutCurrentSpecies(feederSpecies ?? [], session.current);
        return results
            .map((result) => ({ id: result.id, ...speciesPickerNames(result) }))
            .filter((choice, index, all) => all.findIndex((other) => other.id === choice.id) === index);
    });

    $effect(() => {
        // A new subject starts with a clean picker.
        void session.current?.frigate_event;
        search = '';
    });

    let candidateReadEpoch = 0;

    /** The read in flight: a later one, or leaving the capture, frees its connection. */
    let candidateRead: AbortController | null = null;

    async function loadCandidates(eventId: string): Promise<void> {
        candidateRead?.abort();
        const controller = new AbortController();
        candidateRead = controller;
        const requestEpoch = ++candidateReadEpoch;
        const parentIdentity = untrack(() => countedParentIdentity);
        const isCurrent = () => requestEpoch === candidateReadEpoch
            && session.current?.frigate_event === eventId && authStore.hasOwnerAccess;
        if (!isCurrent()) return;
        cropLoading = true;
        try {
            const response = await fetchSnapshotCandidates(eventId, controller.signal);
            if (!isCurrent()) return;
            framesFailed = false;
            const all = response.candidates ?? [];
            // Which candidate the saved photograph is. Its record, not its file: the file may be
            // gone, and the photograph on screen does not depend on it.
            photograph = all.find((candidate) => candidate.candidate_id === response.current_candidate_id)
                ?? all.find((candidate) => candidate.selected)
                ?? null;
            fullFrame = findMatchingFullFrameCandidate(
                response.candidates ?? [],
                photograph?.candidate_id ?? null
            );
            candidates = all;
            if (parentIdentity === countedParentIdentity) {
                countedBirds = response.birds ?? [];
                countedBirdsGeneration += 1;
                countedBirdsError = false;
                countedBirdsLoading = false;
            }
            currentCandidateId = response.current_candidate_id ?? null;
            asRecordedCurrent = response.as_recorded_current === true;
            if (!inspectionTouched) {
                const autoBird = shouldAutoFocusUncertainBird(photograph, response.birds ?? [], confidenceThreshold);
                if (autoBird) {
                    const hasCrop = Boolean(findMatchingCropCandidateForBird(autoBird, all));
                    const scene = resolveCountScene(response.birds ?? [], all);
                    if (hasCrop || scene.status === 'ready') {
                        inspected = { kind: 'bird', birdId: autoBird.id, auto: true };
                    }
                }
            }
        } catch {
            // A capture with nothing kept answers with an empty list; this read did not answer.
            if (isCurrent()) {
                framesFailed = true;
                fullFrame = null;
                photograph = null;
                candidates = [];
                if (parentIdentity === countedParentIdentity) {
                    countedBirds = [];
                    countedBirdsGeneration += 1;
                    countedBirdsLoading = false;
                }
            }
        } finally {
            if (requestEpoch === candidateReadEpoch) cropLoading = false;
        }
    }

    async function rereadCandidates(): Promise<void> {
        const eventId = session.current?.frigate_event;
        if (!eventId) return;
        await loadCandidates(eventId);
        await tick();
        // Try again goes once the frames arrive; the dialog keeps the keyboard.
        if (document.activeElement === document.body) dialogEl?.focus();
    }

    let candidateSubject: string | null = null;
    let countedIdentitySubject: { eventId: string; identity: string } | null = null;

    $effect(() => {
        const eventId = session.current?.frigate_event;
        void settledMediaVersion;
        candidateReadEpoch += 1;
        // A settled run rereads the same capture in place, keeping its frames on screen meanwhile.
        const sameCapture = !!eventId && eventId === candidateSubject && authStore.hasOwnerAccess;
        candidateSubject = eventId ?? null;
        if (!sameCapture) {
            fullFrame = null;
            photograph = null;
            candidates = [];
            framesFailed = false;
            countedBirds = [];
            // Read untracked: this effect must not rerun because it advanced the generation.
            untrack(() => { countedBirdsGeneration += 1; });
            currentCandidateId = null;
            asRecordedCurrent = false;
            inspected = null;
            inspectionTouched = false;
            showOtherConfidentBirds = false;
            failedInspectUrls = new Set();
            countSceneSize = null;
            failedSceneUrls = new Set();
            wholeScene.reset();
        }
        if (!eventId || !authStore.hasOwnerAccess) {
            cropLoading = false;
            return;
        }

        void loadCandidates(eventId);
        return () => {
            candidateReadEpoch += 1;
            candidateRead?.abort();
            cropLoading = false;
        };
    });

    $effect(() => {
        const eventId = session.current?.frigate_event;
        const identity = countedParentIdentity;
        const previous = countedIdentitySubject;
        countedIdentitySubject = eventId && authStore.hasOwnerAccess ? { eventId, identity } : null;
        // Identity can change before a reclassification finishes saving its photos.
        // Keep the frame strip's read tied to settlement while updating these names.
        if (!eventId || !authStore.hasOwnerAccess || previous?.eventId !== eventId) {
            countedBirdsLoading = false;
            countedBirdsError = false;
            return;
        }
        if (previous.identity === identity) return;
        const mediaEpoch = candidateReadEpoch;
        let cancelled = false;
        const isCurrent = () => !cancelled && candidateReadEpoch === mediaEpoch
            && session.current?.frigate_event === eventId && countedParentIdentity === identity && authStore.hasOwnerAccess;
        countedBirdsLoading = true;
        countedBirdsError = false;
        untrack(() => { countedBirdsGeneration += 1; });
        const controller = new AbortController();
        void (async () => {
            try {
                const response = await fetchSnapshotCandidates(eventId, controller.signal);
                if (!isCurrent()) return;
                countedBirds = response.birds ?? [];
                countedBirdsGeneration += 1;
            } catch {
                if (isCurrent()) countedBirdsError = true;
            } finally {
                if (isCurrent()) countedBirdsLoading = false;
            }
        })();
        return () => {
            cancelled = true;
            controller.abort();
        };
    });

    function inspectMoment(moment: FrameMoment): void {
        inspectionTouched = true;
        wholeScene.reset();
        if (activeMoment?.key === moment.key) {
            inspected = null;
            return;
        }
        inspected = { kind: 'moment', momentKey: moment.key };
    }

    function inspectBird(bird: BirdObservation): void {
        inspectionTouched = true;
        wholeScene.reset();
        inspected = { kind: 'bird', birdId: bird.id };
    }

    function clearInspection(): void {
        inspectionTouched = true;
        inspected = null;
    }

    function inspectFailed(url: string): void {
        failedInspectUrls = new Set([...failedInspectUrls, url]);
    }

    function measureInspectScene(event: Event): void {
        const image = event.currentTarget as HTMLImageElement;
        const src = image.getAttribute('src');
        if (!src || !image.naturalWidth || !image.naturalHeight) return;
        countSceneSize = { src, size: { width: image.naturalWidth, height: image.naturalHeight } };
    }

    function formatMomentRead(moment: FrameMoment): string | null {
        if (!moment.read) return null;
        const label = $birdNames(
            {
                display_name: moment.read.label,
                common_name: moment.read.commonName ?? null,
                scientific_name: moment.read.scientificName ?? null
            },
            settingsStore.displayCommonNames,
            settingsStore.scientificNamePrimary
        ).primary;
        return moment.read.score === null ? label : `${label} ${Math.round(moment.read.score * 100)}%`;
    }

    function formatBirdInspectionLabel(bird: BirdObservation): string {
        const score = bird.manual_species
            ? null
            : Math.round(((bird.identity_source === 'visit' ? bird.identity_score : bird.classifier_score) ?? 0) * 100);
        const name = isUnknownBird(bird)
            ? $_('detection.counted_birds.unknown_bird', { default: 'Unknown bird' })
            : $birdNames(bird, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary).primary;
        return score === null ? name : `${name} · ${score}%`;
    }

    function otherConfidentSummary(): string {
        return momentPartition.otherSpecies
            .map((entry) => {
                const name = $birdNames(
                    {
                        display_name: entry.label,
                        common_name: entry.commonName,
                        scientific_name: entry.scientificName
                    },
                    settingsStore.displayCommonNames,
                    settingsStore.scientificNamePrimary
                ).primary;
                return `${name} (${Math.round(entry.maxScore * 100)}%)`;
            })
            .join(', ');
    }

    // The saved photograph first, then the camera's thumbnail of the same capture: a working
    // picture is never given up for a missing one.
    const photographSources = $derived(
        session.current
            ? [
                  withVersion(getSnapshotUrl(session.current.frigate_event), settledMediaVersion),
                  getThumbnailUrl(session.current.frigate_event, settledMediaVersion)
              ]
            : []
    );

    function withVersion(url: string, settledVersion: number): string {
        if (settledVersion === 0) return url;
        return `${url}${url.includes('?') ? '&' : '?'}v=${settledVersion}`;
    }

    let sceneEl = $state<HTMLImageElement | null>(null);
    /** The scene URL that has finished drawing; until then the photograph stays visible beneath. */
    let sceneLoadedUrl = $state<string | null>(null);
    const sceneReady = $derived(wholeScene.showing && sceneLoadedUrl !== null && sceneLoadedUrl === wholeSceneSources[0]);

    function sceneLoaded(image: HTMLImageElement): void {
        sceneLoadedUrl = image.getAttribute('src');
        measureWholeScene();
    }

    function sceneFailed(url: string): void {
        failedSceneUrls = new Set([...failedSceneUrls, url]);
        if (wholeSceneSources.length === 0) wholeScene.reset();
    }

    // The outlines are DOM measurements, taken once the whole scene has loaded and again when
    // the window changes size.
    function measureWholeScene(): void {
        // Crop boxes are frame pixels; only the full-resolution scene shares them, never its thumbnail.
        if (!fullFrame?.image_url || !sceneEl || sceneEl.getAttribute('src') !== fullFrame.image_url) {
            wholeScene.outline = null;
            wholeScene.otherOutlines = [];
            return;
        }
        const otherCropBoxes = wholeSceneCrops.slice(1).flatMap((candidate) =>
            candidate.crop_box ? [candidate.crop_box] : []
        );
        wholeScene.measure(sceneEl, wholeSceneCrops[0]?.crop_box, otherCropBoxes);
    }
    $effect(() => {
        if (!wholeScene.showing) {
            wholeScene.outline = null;
            wholeScene.otherOutlines = [];
            sceneLoadedUrl = null;
            return;
        }
        measureWholeScene();
        window.addEventListener('resize', measureWholeScene);
        return () => window.removeEventListener('resize', measureWholeScene);
    });
    onDestroy(wholeScene.destroy);

    // Register modal history before locking scroll so pushState snapshots the page's real scrollY.
    onMount(() => registerModalHistory(() => onclose()));
    // The page behind holds still, and its scrollbars go, while the queue covers it.
    onMount(() => lockDocumentScroll());

    $effect(() => {
        if (!dialogEl) return;
        return trapFocus(dialogEl);
    });

    // Back from a record it opened, focus returns to the control that opened it: the record's own
    // focus return could not reach it while the walkthrough was hidden.
    let openRecordButton = $state<HTMLButtonElement | null>(null);
    let wasSetAside = false;
    $effect(() => {
        if (setAside) {
            wasSetAside = true;
            return;
        }
        if (!wasSetAside) return;
        wasSetAside = false;
        (untrack(() => openRecordButton) ?? dialogEl)?.focus();
    });

    // The last decision stays undoable until the next one is made or the dialog closes (#1179).
    // It is never timed out: someone may still be reading it.
    interface LastDecision {
        readonly eventId: string;
        readonly kind: 'saved' | 'hidden' | 'blocked';
        /** The species as the line names it, in the reader's naming. */
        readonly species: string;
        readonly undoToken: string | null;
        /** The walkthrough as it stood just before the decision, which Undo goes back to. */
        readonly before: ReviewSession;
    }
    type UndoStatus = 'ready' | 'working' | 'undone' | 'changed' | 'unavailable' | 'failed';
    let lastDecision = $state<LastDecision | null>(null);
    let undoStatus = $state<UndoStatus>('ready');

    function decided(decision: LastDecision): void {
        lastDecision = decision;
        undoStatus = 'ready';
    }

    const decisionText = $derived.by((): string => {
        if (!lastDecision) return '';
        switch (undoStatus) {
            case 'undone':
                return $_('dashboard.review_session.decision_undone', { default: 'Undone. This capture is back as it was.' });
            case 'changed':
                return $_('dashboard.review_session.undo_changed', {
                    default: "This capture changed after your decision, so it was not undone. Open its record to see what it reads now."
                });
            case 'unavailable':
                return $_('dashboard.review_session.undo_unavailable', {
                    default: "This decision can no longer be undone. Correct it from the capture's record."
                });
            case 'failed':
                return $_('dashboard.review_session.undo_failed', { default: "Couldn't undo. Check the connection and try again." });
        }
        const saved = lastDecision.kind === 'hidden'
            ? $_('dashboard.review_session.decision_hidden', { default: 'Hidden as not a bird.' })
            : lastDecision.kind === 'blocked'
              ? $_('dashboard.review_session.decision_blocked', { values: { species: lastDecision.species }, default: 'Blocked {species}.' })
              : $_('dashboard.review_session.decision_saved', { values: { species: lastDecision.species }, default: 'Saved as {species}.' });
        // Only a pick can lose its Undo to a changed photo; a hide with no Undo changed nothing.
        return lastDecision.undoToken || lastDecision.kind !== 'saved'
            ? saved
            : `${saved} ${$_('dashboard.review_session.undo_not_offered', { default: 'Its photo changed with the species, so it cannot be undone here.' })}`;
    });
    // Where the skipped captures go next time is said only once the server has every skip; a skip
    // that never arrived, or that the server refused while the capture still waits, is named instead.
    const skippedPlacement = $derived.by((): string => {
        const waiting = stillSkipped(session);
        if (waiting.length === 0 || !onskip) return '';
        const statuses = waiting.map((eventId) => skipStatuses?.get(eventId));
        const failed = statuses.filter((status) => status === 'failed' || status === 'refused').length;
        if (failed > 0) {
            return $_('dashboard.review_session.skipped_not_saved', {
                values: { count: failed },
                default: '{count, plural, one {# skip was not saved, so that capture may come first again next time.} other {# skips were not saved, so those captures may come first again next time.}}'
            });
        }
        if (statuses.some((status) => status !== 'saved')) {
            return $_('dashboard.review_session.skipped_saving', {
                values: { count: waiting.length },
                default: '{count, plural, one {Saving the skip.} other {Saving the skips.}}'
            });
        }
        return $_('dashboard.review_session.skipped_saved', {
            values: { count: waiting.length },
            default: '{count, plural, one {It comes after the others next time.} other {They come after the others next time.}}'
        });
    });
    // A record opened from here and closed again may still be waiting for the answer to its block or
    // Undo, so the capture takes no second decision, and its Undo is not sent twice, until it lands.
    const unansweredEvents = $derived(new Set(writes.filter((write) => write.settledAt === null).map((write) => write.eventId)));
    const busy = $derived(deciding || (session.current !== null && unansweredEvents.has(session.current.frigate_event)));
    const undoBusy = $derived(busy || (lastDecision !== null && unansweredEvents.has(lastDecision.eventId)));
    const canUndo = $derived(
        Boolean(lastDecision?.undoToken && onundo) && (undoStatus === 'ready' || undoStatus === 'working' || undoStatus === 'failed')
    );

    async function undoLastDecision(): Promise<void> {
        const decision = lastDecision;
        if (!decision?.undoToken || !onundo || undoBusy) return;
        // From the walkthrough as it was before the decision: the capture is there whatever happened since.
        const decidedCapture = decision.before.items.find((item) => item.frigate_event === decision.eventId);
        if (!decidedCapture) return;
        deciding = true;
        undoStatus = 'working';
        try {
            showUndone(decision, decidedCapture, await onundo(decidedCapture, decision.undoToken));
            await tick();
            // The Undo button has gone; the capture's own decision area takes the focus.
            reasonElement?.focus({ preventScroll: true });
        } catch (error) {
            if (error instanceof UndoRefusedError) {
                undoRefused(decision, error);
            } else {
                undoStatus = 'failed';
            }
        } finally {
            deciding = false;
        }
    }

    function showUndone(decision: LastDecision, decidedCapture: Detection, restored: Detection): void {
        walkState = returnTo(decision.before, decision.eventId, { ...decidedCapture, ...restored });
        // Undone, the block no longer keeps the capture open: the reading decides again whether it waits.
        if (decision.kind === 'blocked') blockedHere = withoutEvent(blockedHere, decision.eventId);
        lastDecision = { ...decision, undoToken: null };
        undoStatus = 'undone';
    }

    /** The capture in hand, blocked: it stays open as Unknown bird for a name, with the block's Undo. */
    function showBlocked(current: Detection, before: ReviewSession, { capture, undoToken }: BlockedCapture): void {
        const species = $birdNames(current, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary).primary
            || current.display_name;
        blockedHere = new Set([...blockedHere, current.frigate_event]);
        refreshedHere = withoutRefreshed(refreshedHere, current.frigate_event);
        refreshShown(current.frigate_event, capture);
        decided({ eventId: current.frigate_event, kind: 'blocked', species, undoToken, before });
    }

    /** The record opened from here blocked the species of the capture in hand (#1309). */
    export function blockedInRecord(blocked: BlockedCapture): void {
        const current = session.current;
        if (current?.frigate_event === blocked.capture.frigate_event) showBlocked(current, session, blocked);
    }

    /** The record opened from here undid that block. */
    export function undoneInRecord(restored: Detection): void {
        const decision = lastDecision;
        if (decision?.kind !== 'blocked' || decision.eventId !== restored.frigate_event) return;
        const decidedCapture = decision.before.items.find((item) => item.frigate_event === decision.eventId);
        if (decidedCapture) showUndone(decision, decidedCapture, restored);
    }

    /** The server refused that block's Undo in the record, so it cannot be sent from here either. */
    export function undoRefusedInRecord(eventId: string, refused: UndoRefusedError): void {
        if (lastDecision?.eventId === eventId && lastDecision.kind === 'blocked') undoRefused(lastDecision, refused);
    }

    /**
     * The record settled a block made from here another way: another name was saved there, or the server
     * refused its Undo. The block no longer keeps the capture open, and its Undo is spent; a capture that
     * still waits is shown as it reads now.
     */
    export function blockSettledInRecord(eventId: string, refused: UndoRefusedError | null, reads: Detection | null): void {
        if (!blockedHere.has(eventId)) return;
        if (reads) refreshShown(eventId, reads);
        blockedHere = withoutEvent(blockedHere, eventId);
        if (lastDecision?.eventId !== eventId || lastDecision.kind !== 'blocked') return;
        if (refused) undoRefused(lastDecision, refused);
        else lastDecision = null;
    }

    function undoRefused(decision: LastDecision, error: UndoRefusedError): void {
        lastDecision = { ...decision, undoToken: null };
        undoStatus = error.reason === 'decision_changed' ? 'changed' : 'unavailable';
    }

    /** Shows what a capture reads now, while it is still the one on screen. */
    function refreshShown(eventId: string, changes: Partial<Detection>): void {
        if (session.current?.frigate_event === eventId) walkState = refreshCurrent(session, changes);
    }

    function refreshFromConflict(eventId: string, changes: Partial<Detection>, message: string): void {
        if (session.current?.frigate_event !== eventId) return;
        walkState = refreshCurrent(session, changes);
        refreshedHere = new Map([...refreshedHere, [eventId, message]]);
    }

    async function identify(species: string, savedAs: string, modelId?: string | null): Promise<void> {
        const current = session.current;
        if (!current || busy) return;
        const syncTarget = singleUncertainBirdToSync(countedBirds, confidenceThreshold);
        const before = session;
        deciding = true;
        try {
            // The counted bird the pick renames is part of the same decision: it settles inside it, so no
            // reading of the queue can take the capture away before the decision is recorded here.
            let followedUp = false;
            const followUp = syncTarget
                ? async (token: string | null): Promise<void> => {
                      followedUp = true;
                      try {
                          await updateCountedBird(
                              current.frigate_event,
                              syncTarget.id,
                              token ? { species, undo_token: token } : { species }
                          );
                          onbirdschanged?.();
                      } catch {
                          // Best-effort: the visit itself is identified; the bird can still be edited in the full record.
                      }
                  }
                : undefined;
            const undoToken = (await onidentify(current, species, followUp, modelId)) ?? null;
            if (followUp && !followedUp) await followUp(undoToken);
            decided({ eventId: current.frigate_event, kind: 'saved', species: savedAs, undoToken, before });
            walkState = advancePast(session, current.frigate_event, 'resolved');
        } catch (error) {
            // Someone else decided first: stay on the visit and show what it says now.
            if (error instanceof IdentificationChangedError) refreshFromConflict(current.frigate_event, error.current, error.message);
            else throw error;
        } finally {
            deciding = false;
        }
    }

    async function hide(): Promise<void> {
        const current = session.current;
        if (!current || busy) return;
        const before = session;
        deciding = true;
        try {
            const undoToken = (await onhide(current)) ?? null;
            decided({ eventId: current.frigate_event, kind: 'hidden', species: '', undoToken, before });
            walkState = advancePast(session, current.frigate_event, 'resolved');
        } finally {
            deciding = false;
        }
    }

    async function block(): Promise<void> {
        const current = session.current;
        if (!current || busy || !onblock) return;
        const before = session;
        deciding = true;
        try {
            showBlocked(current, before, await onblock(current));
            await tick();
            reasonElement?.focus({ preventScroll: true });
        } catch (error) {
            if (error instanceof IdentificationChangedError) refreshFromConflict(current.frigate_event, error.current, error.message);
        } finally {
            deciding = false;
        }
    }

    async function remove(): Promise<void> {
        const current = session.current;
        if (!current || busy || !ondelete) return;
        // The record and its media go for good, so it is confirmed with the copy that says so
        // and names hiding as the alternative sitting next to it.
        if (!(await confirmAction({
            title: $_('actions.delete_detection', { default: 'Delete this visit permanently' }),
            message: $_('actions.confirm_delete', { values: { species: $birdNames(current, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary).primary } }),
            confirmLabel: $_('dashboard.review_session.delete', { default: 'Delete permanently' })
        }))) return;
        deciding = true;
        try {
            await ondelete(current);
            // Deleting cannot be undone, and the dialog said so before it happened.
            lastDecision = null;
            walkState = advancePast(session, current.frigate_event, 'resolved');
        } finally {
            deciding = false;
        }
    }

    function skip(): void {
        const current = session.current;
        if (busy || !current) return;
        walkState = advance(session, 'skipped');
        // Saved in the background: the walkthrough never waits on it, and the page says if it failed.
        onskip?.(current);
    }

    function handleKeydown(event: KeyboardEvent): void {
        if (event.key === 'Escape') {
            event.preventDefault();
            // A pinned whole scene closes first; then manual frame inspection; the queue stays open.
            if (wholeScene.pinned) {
                wholeScene.reset();
                return;
            }
            if (inspected && !(inspected.kind === 'bird' && inspected.auto)) {
                clearInspection();
                return;
            }
            onclose();
            return;
        }
        // Skip is the only shortcut: identifying by accident is not recoverable in one keystroke.
        const shortcutFocus = event.target === dialogEl || event.target instanceof HTMLButtonElement;
        if (event.key === 's' && shortcutFocus && !event.ctrlKey && !event.metaKey && !event.altKey && !busy && !session.done) {
            event.preventDefault();
            skip();
        }
    }

    // The stored condition is the backend's English word; the reader gets it in their language.
    function conditionText(stored: string | null | undefined): string {
        const message = weatherConditionMessage(stored);
        if (!message) return '';
        return message.key ? $_(message.key, { default: message.default }) : message.default;
    }
</script>

<div
    use:portal
    class="fixed inset-0 z-70 {setAside ? 'hidden' : 'flex'} items-center justify-center bg-slate-950/70 p-0 backdrop-blur-xs sm:p-4"
    inert={setAside}
    data-review-queue-modal
>
    <div
        bind:this={dialogEl}
        role="dialog"
        aria-modal="true"
        aria-labelledby="review-session-title"
        tabindex="-1"
        onkeydown={handleKeydown}
        class="flex h-dvh max-h-dvh w-full max-w-5xl flex-col overflow-hidden rounded-none border border-white/20 bg-surface shadow-2xl sm:h-auto sm:max-h-[92vh] sm:rounded-2xl"
    >
        <!-- The last decision's line rides the header, so the capture below never moves for it. On a phone
             it takes a row of its own under the title. -->
        <div class="relative flex flex-wrap items-center gap-x-3 border-b border-slate-200 py-1.5 pl-5 pr-2 dark:border-slate-700">
            <div class="flex min-w-0 items-baseline gap-x-2.5">
                <h2 id="review-session-title" class="wrap-break-word font-display text-base font-bold text-slate-900 dark:text-white">
                    {$_('dashboard.review_queue.title', { default: 'Needs your call' })}
                </h2>
                <p class="shrink-0 text-xs tabular-nums text-slate-600 dark:text-slate-400" data-review-position>
                    {session.done
                        ? session.leftElsewhere > 0
                            ? $_('dashboard.review_session.summary_with_elsewhere', {
                                  values: { resolved: session.resolved, skipped: session.skipped, elsewhere: session.leftElsewhere },
                                  default: '{resolved} decided, {skipped} skipped, {elsewhere} no longer waiting'
                              })
                            : $_('dashboard.review_session.summary', {
                                  values: { resolved: session.resolved, skipped: session.skipped },
                                  default: '{resolved} decided, {skipped} skipped'
                              })
                        : $_('dashboard.review_session.position', {
                              values: { position: session.position, total: session.total },
                              default: '{position} of {total}'
                          })}
                </p>
            </div>

            {#if decisionText}
                <div class="order-last flex min-h-11 min-w-0 basis-full items-center gap-1 sm:order-none sm:ml-auto sm:basis-auto" data-review-decision>
                    {#if undoStatus === 'ready' || undoStatus === 'working' || undoStatus === 'undone'}
                        <svg class="h-4 w-4 shrink-0 text-status-ok" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">
                            <path stroke-linecap="round" stroke-linejoin="round" d="m5 12 4 4L19 6" />
                        </svg>
                    {/if}
                    <!-- Read once, from the status below, rather than twice. -->
                    <p class="min-w-0 py-1 text-xs text-ink sm:truncate" aria-hidden="true" title={decisionText}>{decisionText}</p>
                    {#if canUndo}
                        <button
                            class="btn btn-ghost min-h-11 shrink-0 px-2 text-xs"
                            disabled={undoBusy}
                            aria-describedby="review-decision-status"
                            onclick={undoLastDecision}
                            data-review-undo
                        >
                            {$_('common.undo', { default: 'Undo' })}
                        </button>
                    {/if}
                </div>
            {/if}

            <DialogCloseButton class={decisionText ? 'ml-auto sm:ml-0' : 'ml-auto'} onclick={onclose} />

            <!-- Always present, so a screen reader hears each decision and each undo as it happens. -->
            <p id="review-decision-status" class="sr-only" aria-live="polite">{decisionText}</p>

            <!-- Progress rides the header's own rule, on every screen size; the words above say it too. -->
            <div class="absolute inset-x-0 -bottom-px h-0.5" aria-hidden="true">
                <div
                    class="h-full bg-brand-500 transition-[width] duration-300 motion-reduce:transition-none"
                    style="width: {session.total === 0 ? 100 : (session.handled / session.total) * 100}%"
                ></div>
            </div>
        </div>

        {#if session.done}
            <div class="flex flex-col items-center justify-center gap-3 px-6 py-14 text-center">
                <div class="grid h-14 w-14 place-items-center rounded-full bg-success-100 text-success-700 dark:bg-success-950/50 dark:text-success-300">
                    <svg class="h-7 w-7" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" d="m5 12 4 4L19 6" />
                    </svg>
                </div>
                <h3 class="font-display text-xl font-bold text-slate-900 dark:text-white">
                    {!queueClear
                        ? $_('dashboard.review_session.done_with_skips', { default: 'Queue worked through' })
                        : $_('dashboard.review_session.done', { default: 'Queue clear' })}
                </h3>
                {#if session.skipped > 0}
                    <p class="max-w-sm text-sm text-muted" data-review-skipped-note>
                        {[
                            $_('dashboard.review_session.skipped_note', {
                                values: { count: session.skipped },
                                default: '{count, plural, one {# left for later. It stays in the queue.} other {# left for later. They stay in the queue.}}'
                            }),
                            skippedPlacement
                        ].filter(Boolean).join(' ')}
                    </p>
                {/if}
                {#if session.leftElsewhere > 0}
                    <!-- A capture that left this way was not given a species here, so nothing claims it was. -->
                    <p class="max-w-sm text-sm text-muted" data-review-left-elsewhere>
                        {$_('dashboard.review_session.left_elsewhere_note', {
                            values: { count: session.leftElsewhere },
                            default: '{count, plural, one {# capture no longer needs your call. It was decided or hidden elsewhere, or fell outside the Dashboard window.} other {# captures no longer need your call. They were decided or hidden elsewhere, or fell outside the Dashboard window.}}'
                        })}
                    </p>
                {/if}
                {#if !confirmed && readFailed}
                    <div class="flex max-w-sm flex-col items-center gap-2" role="status" data-review-check-failed>
                        <p class="text-sm text-muted">
                            {$_('dashboard.review_session.waiting_check_failed', { default: "Couldn't check what is still waiting, so there may be more to decide." })}
                        </p>
                        <button class="btn btn-secondary min-h-11 px-4 py-2 text-xs" onclick={() => onretry?.()}>
                            {$_('common.retry', { default: 'Retry' })}
                        </button>
                    </div>
                {:else if !confirmed}
                    <p class="max-w-sm text-sm text-muted" role="status" data-review-checking>
                        {$_('dashboard.review_session.checking_waiting', { default: 'Checking what is still waiting.' })}
                    </p>
                {:else if queueClear && session.skipped === 0 && session.leftElsewhere === 0}
                    <p class="max-w-sm text-sm text-muted">
                        {$_('dashboard.review_session.done_note', {
                            default: 'Every visit has a species. Your corrections feed the per-camera ranking.'
                        })}
                    </p>
                {/if}
                {#if beyond > 0}
                    <p class="max-w-sm text-sm font-semibold text-attention-800 dark:text-attention-300" data-review-more-waiting>
                        {$_('dashboard.review_session.more_waiting', { values: { count: beyond }, default: '{count, plural, one {# more is waiting. Open the queue again to carry on.} other {# more are waiting. Open the queue again to carry on.}}' })}
                    </p>
                {/if}
                <button class="btn btn-primary mt-2 min-h-11 px-5 py-2" onclick={onclose}>
                    {$_('dashboard.review_session.back', { default: 'Back to the dashboard' })}
                </button>
            </div>
        {:else if session.current}
            {@const current = session.current}
            {@const naming = $birdNames(current, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary)}
            {@const refreshedMessage = refreshedHere.get(current.frigate_event) ?? null}
            {@const reason = refreshedHere.has(current.frigate_event) ? reviewReasonFor(current, undefined) : reviewReasonFor(current, reasons)}
            {@const reasonNote = reviewReasonNote(reason, naming.primary)}
            {@const isNewSpecies = reason === 'new_species'}
            {@const suggestion = reviewSuggestion(current, reason)}
            <!-- A column on phones: the media block keeps its own height and never overlaps the
                 rail beneath it. The two-column grid only applies where there is room. -->
            <div class="flex min-h-0 flex-1 flex-col overflow-y-auto md:grid md:grid-cols-[minmax(0,1.25fr)_minmax(0,0.75fr)] md:overflow-hidden">
                <div class="flex shrink-0 flex-col bg-slate-950 md:min-h-0 md:justify-center">
                    <!-- One box for the photograph whatever it is doing: loading, drawn, peeking at the
                         whole scene or missing. Nothing beneath it moves when an image arrives or fails. -->
                    <div class="relative aspect-4/3 max-h-[52vh] w-full overflow-hidden" data-review-photograph>
                        <MediaImage
                            sources={photographSources}
                            alt={$_('dashboard.review_session.image_alt', {
                                values: { camera: current.camera_name },
                                default: 'Unknown bird on {camera}'
                            })}
                            class="absolute inset-0 h-full w-full object-contain"
                            placeholderClass="text-slate-700"
                            iconClass="h-10 w-10"
                        />
                        {#if inspectedDirectUrl}
                            <div class="absolute inset-0 z-20 bg-media" data-review-inspection-view>
                                <MediaImage
                                    sources={[inspectedDirectUrl]}
                                    alt={inspectedBird
                                        ? formatBirdInspectionLabel(inspectedBird)
                                        : $_('detection.photo_option_image_alt', { default: 'Candidate photograph from this capture' })}
                                    class="absolute inset-0 h-full w-full object-contain"
                                    placeholderClass="hidden"
                                    onfail={inspectFailed}
                                    data-review-inspected-image
                                />
                            </div>
                        {:else if inspectedSceneUrl}
                            {#if inspectedSceneViewport && countSceneSize}
                                <div class="absolute inset-0 z-20 flex items-center justify-center bg-media p-2" data-review-inspection-view>
                                    <div
                                        class="relative max-h-full max-w-full overflow-hidden rounded-lg bg-media"
                                        style="aspect-ratio: {inspectedSceneViewport.width} / {inspectedSceneViewport.height}; width: 100%;"
                                    >
                                        <img
                                            src={inspectedSceneUrl}
                                            alt={inspectedBird ? formatBirdInspectionLabel(inspectedBird) : ''}
                                            class="pointer-events-none absolute max-w-none"
                                            style="width: {(countSceneSize.size.width / inspectedSceneViewport.width) * 100}%; height: {(countSceneSize.size.height / inspectedSceneViewport.height) * 100}%; left: {(-inspectedSceneViewport.x / inspectedSceneViewport.width) * 100}%; top: {(-inspectedSceneViewport.y / inspectedSceneViewport.height) * 100}%;"
                                            onerror={() => inspectFailed(inspectedSceneUrl)}
                                            data-review-inspected-crop-image
                                        />
                                    </div>
                                </div>
                            {:else}
                                <img
                                    src={inspectedSceneUrl}
                                    alt=""
                                    class="pointer-events-none absolute h-px w-px opacity-0"
                                    onload={measureInspectScene}
                                    onerror={() => inspectFailed(inspectedSceneUrl)}
                                    aria-hidden="true"
                                />
                            {/if}
                        {/if}
                        {#if showingInspection}
                            <div class="pointer-events-none absolute inset-x-3 top-3 z-30 flex flex-wrap items-center justify-between gap-2">
                                <span
                                    class="inline-flex items-center gap-1.5 rounded-full border border-on-media/15 bg-media/85 px-2.5 py-1 text-2xs font-semibold text-on-media backdrop-blur-xs"
                                    data-review-inspect-badge
                                >
                                    {#if inspectedBird && isBirdUncertain(inspectedBird, confidenceThreshold)}
                                        <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-status-attention" aria-hidden="true"></span>
                                    {/if}
                                    {#if inspectedBird}
                                        {$_('dashboard.review_session.inspecting_bird', {
                                            values: { bird: formatBirdInspectionLabel(inspectedBird) },
                                            default: 'Closer look: {bird}'
                                        })}
                                    {:else if inspectedMoment}
                                        {@const readText = formatMomentRead(inspectedMoment)}
                                        {readText
                                            ? $_('dashboard.review_session.inspecting_frame_read', {
                                                  values: { read: readText },
                                                  default: 'Inspecting: {read}'
                                              })
                                            : $_('dashboard.review_session.inspecting_frame', {
                                                  default: 'Inspecting another frame'
                                              })}
                                    {/if}
                                </span>
                                <button
                                    type="button"
                                    class="pointer-events-auto inline-flex min-h-9 items-center gap-1 rounded-full border border-on-media/25 bg-media/85 px-3 py-1 text-2xs font-semibold text-on-media backdrop-blur-xs transition-colors hover:bg-media-raised focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus-on-dark"
                                    onclick={clearInspection}
                                    data-review-inspect-reset
                                >
                                    {inspected?.kind === 'bird' && !photograph?.crop_box
                                        ? $_('dashboard.review_session.show_full_photo', { default: 'Show full photo' })
                                        : $_('dashboard.review_session.back_to_saved_photo', { default: 'Back to saved photo' })}
                                </button>
                            </div>
                        {:else if uncertainCountedBirds.length > 0 && !wholeScene.showing && (countScene.status === 'ready' || Boolean(findMatchingCropCandidateForBird(uncertainCountedBirds[0], candidates)))}
                            <div class="pointer-events-none absolute bottom-3 right-3 z-30">
                                <button
                                    type="button"
                                    class="pointer-events-auto inline-flex min-h-9 items-center gap-1.5 rounded-full border border-on-media/25 bg-media/85 px-3 py-1 text-2xs font-semibold text-on-media backdrop-blur-xs transition-colors hover:bg-media-raised focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus-on-dark"
                                    onclick={() => inspectBird(uncertainCountedBirds[0])}
                                    data-review-focus-uncertain
                                >
                                    <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-status-attention" aria-hidden="true"></span>
                                    {$_('dashboard.review_session.focus_uncertain_bird', { default: 'Closer look at uncertain bird' })}
                                </button>
                            </div>
                        {/if}
                        {#if canPeek}
                            <!-- The whole scene is drawn over the photograph only once it has loaded, so a
                                 scene that is slow or missing never takes the photograph away. -->
                            {#if wholeScene.showing}
                                <MediaImage
                                    bind:element={sceneEl}
                                    sources={wholeSceneSources}
                                    alt=""
                                    class="absolute inset-0 h-full w-full bg-slate-950 object-contain transition-opacity duration-150 motion-reduce:transition-none {sceneReady ? 'opacity-100' : 'opacity-0'}"
                                    placeholderClass="hidden"
                                    onload={sceneLoaded}
                                    onfail={sceneFailed}
                                    data-review-whole-scene-image
                                />
                            {/if}
                            <!-- Hover or focus peeks at the whole scene with same-frame crops outlined; a tap or
                                 click pins it. No switch, and no strategy name: how the crop was found is
                                 the app's plumbing, not the reviewer's concern. -->
                            <button
                                type="button"
                                class="absolute inset-0 {wholeScene.pinned ? 'cursor-zoom-out' : 'cursor-zoom-in'} focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white"
                                data-review-whole-scene-peek
                                aria-pressed={wholeScene.pinned}
                                aria-label={wholeScene.pinned
                                    ? $_('detection.whole_scene_back', { default: 'Back to the crop' })
                                    : $_('detection.whole_scene_show', { default: 'Show the whole scene' })}
                                onmouseenter={wholeScene.enter}
                                onmouseleave={wholeScene.leave}
                                onfocus={wholeScene.show}
                                onblur={wholeScene.leave}
                                onclick={wholeScene.toggle}
                            ></button>
                            {#if sceneReady && wholeScene.outline}
                                <div
                                    class="pointer-events-none absolute z-20 rounded-xs border-2 border-solid border-evidence {wholeScene.otherOutlines.length === 0 ? 'shadow-[0_0_0_9999px_rgba(2,6,23,0.35)]' : ''}"
                                    style="left: {wholeScene.outline.left}px; top: {wholeScene.outline.top}px; width: {wholeScene.outline.width}px; height: {wholeScene.outline.height}px;"
                                    data-review-whole-scene-outline
                                    aria-hidden="true"
                                ><span class="absolute whitespace-nowrap rounded-sm bg-evidence px-1.5 py-0.5 text-3xs font-bold text-slate-950 {outlineLabelClass(outlineLabelPlace(wholeScene.outline, { width: sceneEl?.clientWidth ?? 0, height: sceneEl?.clientHeight ?? 0 }))}" data-review-whole-scene-label>{$_('detection.frame_chosen_badge', { default: 'Chosen' })}</span></div>
                                {#each wholeScene.otherOutlines as outline}
                                    <div
                                        class="pointer-events-none absolute z-10 rounded-xs border-2 border-dashed border-white/90"
                                        style="left: {outline.left}px; top: {outline.top}px; width: {outline.width}px; height: {outline.height}px;"
                                        data-review-other-bird-outline
                                        aria-hidden="true"
                                    ></div>
                                {/each}
                            {/if}
                            {#if sceneReady}
                                <span class="pointer-events-none absolute left-3 top-3 z-30 rounded-full border border-white/15 bg-slate-950/70 px-2.5 py-1 text-2xs font-semibold text-white backdrop-blur-xs">
                                    {wholeScene.otherOutlines.length > 0
                                        ? $_('detection.whole_scene_multiple_outlined', { values: { count: wholeScene.otherOutlines.length + 1 }, default: 'Whole scene, {count, plural, one {# crop region outlined} other {# crop regions outlined}}' })
                                        : wholeScene.pinned
                                            ? $_('detection.whole_scene_chip_pinned', { default: 'Whole scene, the crop is outlined' })
                                            : $_('detection.whole_scene_chip', { default: 'Whole scene' })}
                                </span>
                            {/if}
                        {/if}
                    </div>
                    <!-- Who, then when and where, as one block: the record's media footer reads the same way.
                         The way into the full record sits with the capture it opens, not among the decisions. -->
                    <div class="flex items-start gap-3 px-4 pt-3 {authStore.hasOwnerAccess ? '' : 'pb-4'}" data-review-species-heading>
                        <div class="min-w-0 flex-1">
                            <h3 class="wrap-break-word font-display text-xl font-bold leading-tight text-white">{naming.primary}</h3>
                            {#if authStore.hasOwnerAccess}<ClassificationSource evidence={current.classification_input} onDark />{/if}
                            {#if naming.secondary}
                                <p class="mt-0.5 wrap-break-word text-sm italic text-slate-300">{naming.secondary}</p>
                            {/if}
                            <p class="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-2xs text-slate-400">
                                <span>{formatDate(current.detection_time)} {formatTime(current.detection_time)}</span>
                                <Separator />
                                <span>{current.camera_name}</span>
                                {#if !rejectedSpecies}
                                    <Separator />
                                    <span class="font-semibold tabular-nums {SCORE_TEXT_ON_MEDIA[scoreBand(current.score)]}">
                                        <span class="sr-only">{$_('detection.confidence', { default: 'Confidence' })}</span>
                                        {Math.round((current.score ?? 0) * 100)}%
                                    </span>
                                {/if}
                                {#if conditionText(current.weather_condition)}
                                    <Separator />
                                    <span>{conditionText(current.weather_condition)}</span>
                                {/if}
                            </p>
                        </div>
                        {#if onopen}
                            <button
                                type="button"
                                bind:this={openRecordButton}
                                class="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-full border border-white/20 bg-white/5 text-xs font-semibold text-white/90 transition-colors hover:bg-white/10 hover:text-white focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-white sm:px-3.5"
                                onclick={() => onopen?.(current)}
                            >
                                <!-- A phone keeps the width for the name; the arrow alone still names itself. -->
                                <span class="sr-only sm:not-sr-only">{$_('dashboard.review_session.full_record', { default: 'Open full record' })}</span>
                                <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M7 17 17 7M9 7h8v8" stroke-linecap="round" stroke-linejoin="round" /></svg>
                            </button>
                        {/if}
                    </div>
                    {#if authStore.hasOwnerAccess}
                        <!-- Held from the first paint, so the frames arriving do not push anything down. -->
                        <div class="pt-3" data-review-frame-strip>
                            <FrameStrip
                                moments={displayedMoments}
                                current={activeMoment}
                                primaryName={naming.primary}
                                loading={cropLoading}
                                busy={busy}
                                mode="inspect"
                                inspectedKey={inspectedStripKey}
                                photographUrl={photographSources[0] ?? null}
                                emptyText={framesFailed
                                    ? $_('dashboard.review_session.frames_unavailable', {
                                          default: 'The frames from this capture could not be loaded.'
                                      })
                                    : candidates.some((candidate) => candidate.crop_box)
                                    ? null
                                    : $_('dashboard.review_session.no_crop', {
                                          default: 'No crop stored for this capture. Open the full record to scan for one.'
                                      })}
                                eventId={current.frigate_event}
                                oninspect={inspectMoment}
                                onretry={framesFailed ? () => { void rereadCandidates(); } : undefined}
                            />
                            {#if momentPartition.otherConfidentMoments.length > 0}
                                <div
                                    class="mx-3 mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-on-media/15 bg-media-raised/70 px-3 py-1.5 text-2xs text-on-media/80"
                                    data-review-other-birds-bar
                                >
                                    <span class="min-w-0 flex-1 wrap-break-word">
                                        {showOtherConfidentBirds
                                            ? $_('dashboard.review_session.other_confident_showing', {
                                                  values: {
                                                      count: momentPartition.otherConfidentMoments.length,
                                                      species: otherConfidentSummary()
                                                  },
                                                  default: 'Showing {count, plural, one {# confident crop} other {# confident crops}} of {species}.'
                                              })
                                            : $_('dashboard.review_session.other_confident_hidden', {
                                                  values: {
                                                      count: momentPartition.otherConfidentMoments.length,
                                                      species: otherConfidentSummary()
                                                  },
                                                  default: '{count, plural, one {# confident crop} other {# confident crops}} of {species} tucked away.'
                                              })}
                                    </span>
                                    <button
                                        type="button"
                                        class="inline-flex min-h-9 shrink-0 items-center rounded-lg px-2.5 text-2xs font-semibold text-on-media transition-colors hover:bg-on-media/10 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus-on-dark"
                                        aria-expanded={showOtherConfidentBirds}
                                        onclick={() => { showOtherConfidentBirds = !showOtherConfidentBirds; }}
                                        data-review-other-birds-toggle
                                    >
                                        {showOtherConfidentBirds
                                            ? $_('dashboard.review_session.hide_other_confident', { default: 'Hide' })
                                            : $_('dashboard.review_session.show_other_confident', { default: 'Show' })}
                                    </button>
                                </div>
                            {/if}
                        </div>
                    {/if}
                </div>

                <div class="flex flex-col gap-3 p-4 md:min-h-0 md:overflow-y-auto">
                    <!-- Why this needs a person, in words, with the amber wash flagged rows carry elsewhere.
                         The header already asks for the call, so there is no second heading over it. -->
                    <p class="-mx-4 -mt-4 flex items-start gap-2 bg-attention-50 px-4 py-3 text-sm text-slate-700 dark:bg-attention-500/10 dark:text-slate-200" tabindex="-1" bind:this={reasonElement} data-review-reason>
                        <span class="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-attention-500" aria-hidden="true"></span>
                        <span>
                            {#if rejectedSpecies}
                                {$_('dashboard.review_session.blocked_capture_note', { default: 'Species blocked. This capture is now an Unknown bird. Pick a species below.' })}
                                {#if rejectedOutsideWindow}
                                    <span class="mt-1 block">
                                        {$_('dashboard.review_session.blocked_capture_outside_window', { default: 'If you leave, you can find this older capture in Explorer.' })}
                                    </span>
                                    <span class="block">
                                        <a class="btn btn-ghost -ml-2 min-h-11 px-2 text-sm" href={toAppPath(`/events?event=${encodeURIComponent(current.frigate_event)}`)}>
                                            {$_('dashboard.review_session.blocked_capture_explorer', { default: 'Open this record in Explorer' })}
                                        </a>
                                    </span>
                                {/if}
                            {:else if refreshedMessage}
                                {refreshedMessage}
                            {:else}
                                {$_(reasonNote.key, { values: reasonNote.values, default: reasonNote.default })}
                            {/if}
                        </span>
                    </p>

                    <!-- The model's own name is the likeliest answer, so it is one step away; the list below
                         is for a different species. A visit with no species has nothing to confirm. -->
                    {#if suggestion}
                        <div class="flex flex-wrap gap-2" data-review-suggestion-actions>
                            <button
                                class="btn btn-primary min-h-11 flex-1 px-3 py-2 text-xs"
                                disabled={busy}
                                onclick={() => identify(suggestion, naming.primary || suggestion)}
                            >
                                {$_('dashboard.review_session.confirm_species', {
                                    values: { species: naming.primary || suggestion },
                                    default: 'Confirm {species}'
                                })}
                            </button>
                            {#if isNewSpecies && onblock}
                                <button
                                    class="btn btn-secondary min-h-11 px-3 py-2 text-xs"
                                    disabled={busy}
                                    onclick={block}
                                >
                                    {$_('dashboard.review_session.block_species', {
                                        default: 'Block this species'
                                    })}
                                </button>
                            {/if}
                        </div>
                    {/if}

                    <SecondOpinionPanel
                        detection={current}
                        {busy}
                        compact={true}
                        onusecandidate={(candidate, displayName, modelId) => identify(candidateRequestSpecies(candidate), displayName, modelId)}
                    />

                    <label class="block">
                        <span class="sr-only">{$_('detection.search_species', { default: 'Search species' })}</span>
                        <input
                            class="input-base"
                            type="search"
                            bind:value={search}
                            placeholder={$_('dashboard.review_session.search', { default: 'Search species…' })}
                        />
                    </label>

                    <p id="review-species-choices" class="-mb-1 text-2xs font-semibold text-slate-600 dark:text-slate-400">
                        {speciesPickerHeading(searching, $_)}
                    </p>

                    <!-- One list, rows split by hairlines rather than a stack of cards. -->
                    <ul
                        class="flex flex-col divide-y divide-slate-200/70 border-y border-slate-200/70 md:min-h-40 md:flex-1 md:overflow-y-auto dark:divide-slate-700/50 dark:border-slate-700/50"
                        aria-labelledby="review-species-choices"
                    >
                        {#each matches as choice (choice.id)}
                            <li>
                                <button
                                    class="group flex min-h-11 w-full items-center justify-between gap-3 rounded-lg px-2 py-2 text-left text-sm text-slate-800 transition-colors hover:bg-brand-50 focus-ring disabled:opacity-50 dark:text-slate-100 dark:hover:bg-brand-950/30"
                                    disabled={busy}
                                    onclick={() => identify(choice.id, choice.primary)}
                                >
                                    <span class="min-w-0">
                                        <span class="block wrap-break-word font-medium">{choice.primary}</span>
                                        {#if choice.secondary}
                                            <span class="block wrap-break-word text-xs italic text-slate-600 dark:text-slate-400">
                                                {choice.secondary}
                                            </span>
                                        {/if}
                                    </span>
                                    <!-- Said on every row for the button's name, but only the row in hand calls attention to it. -->
                                    <span class="shrink-0 text-xs font-semibold text-slate-600 transition-colors group-hover:text-brand-700 group-focus-visible:text-brand-700 dark:text-slate-400 dark:group-hover:text-brand-300 dark:group-focus-visible:text-brand-300">
                                        {$_('dashboard.field_log.identify', { default: 'Identify' })}
                                    </span>
                                </button>
                            </li>
                        {:else}
                            <li class="px-2 py-3 text-xs text-slate-600 dark:text-slate-400">
                                {#if searching && !currentAnswer}
                                    {$_('common.loading')}
                                {:else if currentAnswer?.failed}
                                    {$_('dashboard.review_session.search_failed', {
                                        default: "Couldn't search species. Edit the search to try again."
                                    })}
                                {:else if searching}
                                    {$_('dashboard.review_session.no_matches', {
                                        default: 'No species matches that. Try fewer letters.'
                                    })}
                                {:else}
                                    {feederSpeciesEmptyNote(
                                        {
                                            loading: feederSpecies === null && !feederSpeciesFailed,
                                            failed: feederSpeciesFailed,
                                            recordedCount: feederSpecies?.length ?? 0
                                        },
                                        $_
                                    )}
                                {/if}
                            </li>
                        {/each}
                    </ul>

                    <!-- On a phone the list can run to every species this feeder has seen, so the ways out
                         stay pinned at the foot of the screen until their own place scrolls into view. -->
                    <div class="sticky bottom-0 z-10 -mx-4 flex flex-wrap gap-2 border-t border-slate-200/70 bg-white px-4 py-3 md:static md:mx-0 md:border-t-0 md:bg-transparent md:px-0 md:py-0 md:pt-1 dark:border-slate-700/50 dark:bg-slate-800 md:dark:bg-transparent" data-review-actions>
                        <button class="btn btn-secondary min-h-11 px-3 py-2 text-xs" disabled={busy} onclick={skip}>
                            {$_('dashboard.review_session.skip', { default: 'Skip for now' })}
                        </button>
                        <button class="btn btn-ghost min-h-11 px-3 py-2 text-xs" disabled={busy} onclick={hide}>
                            {$_('dashboard.review_session.not_a_bird', { default: 'Not a bird, hide it' })}
                        </button>
                        {#if ondelete}
                            <button
                                class="btn btn-ghost min-h-11 px-3 py-2 text-xs text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-900/20"
                                disabled={busy}
                                onclick={remove}
                            >
                                {$_('dashboard.review_session.delete', { default: 'Delete permanently' })}
                            </button>
                        {/if}
                    </div>
                    <!-- The decision comes first on every screen; the birds counted in the capture are
                         supporting detail one scroll beneath it, in focus order as well as on screen. -->
                    {#if countedBirds.length > 0 || countedBirdsError}
                        {#key current.frigate_event}
                            <CountedBirds
                                eventId={current.frigate_event}
                                birds={countedBirds}
                                {candidates}
                                {photograph}
                                generation={countedBirdsGeneration}
                                loading={countedBirdsLoading}
                                error={countedBirdsError}
                                reviewFocus={true}
                                {confidenceThreshold}
                                inspectedBirdId={inspectedBird?.id ?? null}
                                oninspect={inspectBird}
                                onretry={() => { void rereadCandidates(); }}
                                onchanged={(updated) => { countedBirds = countedBirds.map((bird) => bird.id === updated.id ? updated : bird); onbirdschanged?.(); }}
                                onstale={() => { void rereadCandidates(); onbirdschanged?.(); }}
                            />
                        {/key}
                    {/if}
                </div>
            </div>

        {/if}
    </div>
</div>
