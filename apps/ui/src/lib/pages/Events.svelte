<script lang="ts">
    import { settingsPartPlace } from '../settings/settings-place';
    import { prefersReducedMotion } from '../stores/accessibility_applied.svelte';
    import { formatCalendarDay } from '../utils/datetime';
    import Separator from '../components/Separator.svelte';
    import VisitCaptures from '../components/VisitCaptures.svelte';
    import HeardBandRow from '../components/HeardBandRow.svelte';
    import HeardBandCard from '../components/HeardBandCard.svelte';
    import { hasCaptureFooter, visitCompanionSpecies } from '../utils/visit-captures';
    import { fetchHeardGroups, type HeardGroup, type HeardVisitCalls } from '../api/audio';
    import { buildHeardTimeline, heardWindow, sameHeardWindow, type HeardBand } from '../utils/heard-timeline';
    import { explorerHeardStore } from '../stores/explorer_heard.svelte';
    import GardenExplorerRow from '../components/GardenExplorerRow.svelte';
    import GardenExplorerCard from '../components/GardenExplorerCard.svelte';
    import { fetchGardenVisits, fetchGardenVisitCaptures, fetchGardenCaptureAtTime, fetchGardenCapture, type GardenServerVisit, type GardenCapture } from '../api/garden';
    import { explorerSubjectsStore } from '../stores/explorer_subjects.svelte';
    import { findRefreshedGardenVisit, gardenVisitIdentity, gardenBelongs, gardenBlocker, gardenWindow, placeGardenCaptures, type GardenVisit, type ExplorerSubjects, type GardenBlocker, type GardenFilterState, type GardenReview } from '../utils/garden-explorer';
    import { gardenOmittedWithoutSettings, isBirdOnlyEmptyState, shouldReconcileRecoveredSettings, type SettingsGardenFallback } from '../utils/explorer-garden-fallback';
    import { reviewGardenBatch } from '../api/garden';
    import type { DetectionVisit } from '../api/visits';
    import { mayHaveLostConfirmation, ownerConfirmationScope } from '../utils/visit-grouping';
    import { onDestroy, onMount, untrack } from 'svelte';
    import { MediaQuery } from 'svelte/reactivity';
    import {
        fetchEvents,
        fetchVisits,
        fetchEventFilters,
        getThumbnailUrl,
        bulkDeleteDetections,
        reclassifyDetection,
        bulkUpdateDetectionSpecies,
        fetchHiddenCount,
        fetchEventsCount,
        searchSpecies,
        fetchFeederSpecies,
        type Detection,
        type EventFilters,
        type EventFilterSpecies,
        type EventsCountResponse,
        type SearchResult
    } from '../api';
    import ExplorerFilters from '../components/ExplorerFilters.svelte';
    import ExplorerSearch from '../components/ExplorerSearch.svelte';
    import { explorerSearchChoice, taxonAppliesTo, type SearchOption, type TaxonChoice } from '../utils/explorer-search';
    import { fetchTaxonLineage } from '../api/taxonomy';
    import { detectionsStore, type RecordChange } from '../stores/detections.svelte';
    import { explorerViewStore } from '../stores/explorer_view.svelte';
    import { explorerFiltersStore } from '../stores/explorer_filters.svelte';
    import { settingsStore } from '../stores/settings.svelte';
    import { publicSettingsStore } from '../stores/public_settings.svelte';
    import { gardenHistory } from '../stores/garden_history.svelte';
    import { pageRefreshAction } from '../stores/page_refresh_action.svelte';
    import { fullVisitStore } from '../stores/full-visit.svelte';
    import { authStore } from '../stores/auth.svelte';
    import { classifierLabelsStore } from '../stores/classifier_labels.svelte';
    import { toAppPath } from '../app/url-base';
    import { toastStore } from '../stores/toast.svelte';
    import { confirmAction } from '../stores/confirm_dialog.svelte';
    import { _ } from 'svelte-i18n';
    import Pagination from '../components/Pagination.svelte';
    import Segmented from '../components/ui/Segmented.svelte';
    import FamilyTreeLink from '../components/family-tree/FamilyTreeLink.svelte';
    import type { NavigateTo } from '../app/page-navigation';
    import AddObservationLink from '../components/AddObservationLink.svelte';
    import DetectionCard from '../components/DetectionCard.svelte';
    import DetectionRow from '../components/DetectionRow.svelte';
    import LazyModal from '../components/LazyModal.svelte';
    import { loadGardenCaptureModal, loadSpeciesDetailModal } from '../components/lazy-dialogs';
    import { handleModalPopState, noteHistoryUrlReplaced, registerModalHistory } from '../utils/modal-history';
    import RecordDialogs from '../components/RecordDialogs.svelte';
    import { recordVisit, type RecordVisit } from '../components/record-visit';
    import type { RecordVideo } from '../components/record-video';
    import { canWatchRecordVideo, recordingClipsOn } from '../utils/record-access';
    import { withLiveFields } from '../utils/detection-sync';
    import { waitsForOwner } from '../utils/held-capture';
    import { fetchFullVisitAndReport } from '../utils/full-visit-fetch';
    import ReclassificationOverlay from '../components/ReclassificationOverlay.svelte';
    import { toLocalYMD } from '../utils/date-only';
    import { getErrorMessage } from '../utils/error-handling';
    import { logger } from '../utils/logger';
    import { feederSpeciesEmptyNote, speciesPickerHeading, speciesPickerNames } from '../utils/species-picker';
    import { explanation } from '../utils/explanation';
    import { explorerCountMessage, explorerPane, measuredFigure } from '../utils/explorer-results';
    import { explorerReadWindow, rereadsAfterRecordChange, writeExplorerQuery, type ExplorerQuery, type ExplorerWindow } from '../utils/explorer-query';
    import { isOwnExplorerAddress, markOwnExplorerAddress, openingExplorerQuery, saveExplorerDates, saveExplorerGrouping } from '../utils/explorer-preference';
    import { ShownExplorerWindow } from '../utils/explorer-shown-window.svelte';
    import { explorerCameraOptions, seenGardenCameras } from '../utils/explorer-cameras';
    import {
        explorerFacetCounts,
        explorerFacetKey,
        explorerFacetOptions,
        explorerFacetReadNeeded,
        explorerFacetWindowKey,
        type ExplorerFacetChoice,
        type ExplorerFacetRead
    } from '../utils/explorer-facets';
    import ExplorerPlaceholders from '../components/ExplorerPlaceholders.svelte';
    import ExplorerLiveNotice from '../components/ExplorerLiveNotice.svelte';
    import DepartedRecord from '../components/DepartedRecord.svelte';
    import { afterRead, forgetArrivals, liveNotice, liveView, NO_LIVE_CHANGES, noteNewEntries, noteRecordChange, noteUnknownChange, type LiveChanges } from '../utils/explorer-live';
    import { createBackgroundRefresh, createReadsUnderWay, type BackgroundRefresh } from '../utils/background-refresh';
    import { cameSince, capturePlace, findRowsAgain, gardenVisitPlace, PlacesUnknown, visitPlace, windowAsRead, type RowsRequest } from '../utils/rows-in-place';

    import { birdNames } from '../naming';
    import { rereadWhenNamesChange } from '../i18n/api-language.svelte';
    import { videoHeadingFor } from '../components/video-heading';
    import { createEventMetadataRefresh } from './event-metadata-refresh';
    import { EVENTS_PAGE_REQUEST_KEYS } from './events-request-keys';
    import { createLatestRequest } from '../utils/latest-request';

    type Props = {
        /** Opens an in-app address in place, so the shell stays and unsaved work elsewhere is asked about. */
        onNavigate?: NavigateTo;
        /** Starts loading a page's code when its link is pointed at or focused. */
        onPrefetch?: (path: string) => void;
    };

    let { onNavigate, onPrefetch }: Props = $props();

    let events = $state<Detection[]>([]);
    let loading = $state(true);
    let error = $state<string | null>(null);
    /** A read has finished since the results were last cleared, so a count and an empty page mean something. */
    let measured = $state(false);
    let countElement = $state<HTMLElement | null>(null);

    // Filters and state
    let showHidden = $state(false);
    let hiddenCount = $state(0);
    let currentPage = $state(1);
    let pageSize = $state(24);
    let totalCount = $state(0);
    /** The other unit of the same results, read with `totalCount`: captures in Visits, visits in Captures. */
    let otherCount = $state<number | null>(null);
    /** The unit `totalCount` was read in, kept with it so a view switched mid-read never relabels the old figures. */
    let countUnit = $state<'visits' | 'captures'>('visits');
    let availableSpecies: EventFilterSpecies[] = $state([]);
    let availableCameras: string[] = $state([]);
    let eventFilters = $state<EventFilters | null>(null);
    /** Cameras the Garden captures read so far came from; a visitor has no other source. */
    let gardenCamerasSeen = $state.raw<readonly string[]>([]);
    let datePreset = $state<ExplorerQuery['datePreset']>('all');
    let customStartDate = $state('');
    let customEndDate = $state('');
    let speciesFilter = $state('');
    /** A group of species chosen in the search, by catalogue id; never set beside a species. */
    let taxonFilter = $state<number | null>(null);
    /** The chosen group's names, for its token; read from the catalogue when a link names only its id. */
    let taxonChoice = $state.raw<TaxonChoice | null>(null);
    let cameraFilter = $state('');
    let favoritesOnly = $state(false);
    let audioConfirmedOnly = $state(false);
    let multipleSpeciesOnly = $state(false);
    let ownerConfirmedChosen = $state(false);
    /** Owner-only: a visitor's view is never narrowed by it, whatever the address or a sign-out left behind. */
    const ownerConfirmedOnly = $derived(authStore.hasOwnerAccess && ownerConfirmedChosen);
    let sortOrder = $state<'newest' | 'oldest' | 'confidence'>('newest');

    let selectedEvent = $state<Detection | null>(null);
    let selectedSpecies = $state<string | null>(null);
    let selectedScientificName = $state<string | null>(null);
    let pendingEventId = $state<string | null>(null);
    /** A Garden capture a notification links to, opened once Garden is known to be readable here. */
    let pendingGardenCaptureId = $state<string | null>(null);
    const explorerView = $derived(explorerViewStore.resolve(settingsStore.settings?.appearance_explorer_view ?? authStore.explorerView));
    let selectionMode = $state(false);
    let groupVisits = $state(true);
    let pageVisits = $state<DetectionVisit[]>([]);
    /** Cards this page saw lose their species or confirmation since the visits were read; their visit's confirmation waits for the next read. */
    let unconfirmedSinceVisitRead = $state.raw<ReadonlySet<string>>(new Set());
    /** The visit just before this page, which bounds the calls this page owns. */
    let previousVisit = $state<DetectionVisit | null>(null);
    let heardGroups = $state.raw<HeardGroup[] | null>(null);
    let heardCallCount = $state(0);
    let heardTruncated = $state(false);
    let heardMatched = $state.raw<HeardVisitCalls[]>([]);
    let heardFailed = $state(false);
    let heardLoadGeneration = 0;
    let gardenItems = $state.raw<GardenCapture[] | null>(null);
    let serverGardenVisits = $state.raw<GardenServerVisit[]>([]);
    /** Every visit the last Garden read listed, those waiting to be shown included. */
    let gardenAnswer: readonly GardenServerVisit[] = [];
    let gardenCaptureTotal = $state(0);
    // Camera candidates held back until their automatic check decides; only the owner is told.
    let gardenAwaitingCheck = $state(0);
    let openedGardenGroup = $state.raw<GardenVisit | null>(null);
    /**
     * The scope the open Garden record was opened in. Its group is an id in that window, so its pages
     * are read there too, even after a Garden refresh moves the rows on screen to a newer window.
     */
    let openedGardenScope = $state.raw<OpenedGardenScope | null>(null);
    let gardenGroupOffset = $state(0);
    let gardenGroupLoading = $state(false);
    let gardenGroupError = $state<string | null>(null);
    let gardenGroupGeneration = 0;
    let gardenTotal = $state(0);
    let gardenFailed = $state(false);
    let gardenLoadGeneration = 0;
    /** Whether the last owner read ran without settings, so background recovery can reconcile it. */
    let loadedWithoutSettings = $state(false);
    /** Whether the current view omitted or blocked Garden because owner settings could not be read. */
    let settingsGardenFallback = $state<SettingsGardenFallback>('none');
    let selectedGarden = $state.raw<GardenCapture | null>(null);
    /** Which Garden captures the Garden view lists; the default is the animals. */
    let gardenReview = $state<GardenReview>('reviewable');
    /** A group just dismissed together, offered back while its photos remain. */
    let gardenUndo = $state.raw<{ ids: string[]; skipped: number; returnToReview: boolean } | null>(null);
    /** The address asked for Garden animals, as an old Garden page link does. */
    let gardenRequested = $state(false);
    let selectedEventIds = $state<string[]>([]);
    let showBulkTagModal = $state(false);
    let bulkTagSearchQuery = $state('');
    let bulkSearchResults = $state<SearchResult[]>([]);
    let bulkTagging = $state(false);
    let bulkTagPendingId = $state<string | null>(null);
    let bulkSearchTimeout: ReturnType<typeof setTimeout> | null = null;
    let bulkSearching = $state(false);
    let bulkFeederSpeciesFailed = $state(false);
    const bulkTagSearchTyped = $derived(bulkTagSearchQuery.trim().length > 0);
    let bulkDeleting = $state(false);
    let bulkReclassifying = $state(false);
    let fullVisitAvailability = $derived(fullVisitStore.availability);
    let fullVisitFetchState = $derived(fullVisitStore.fetchState);
    let recordingClipFetchEnabled = $derived(
        recordingClipsOn(settingsStore.settings, publicSettingsStore.settings) && canWatchRecordVideo(authStore)
    );

    let eventsSyncFrame: number | null = null;
    let eventMetadataRefreshTimeout: number | null = null;
    const eventsLoad = createLatestRequest();
    /** What happened since the list on screen was read. It is told to its reader, never read by itself (#1390). */
    let live = $state.raw<LiveChanges>(NO_LIVE_CHANGES);
    let listReadAt = 0;
    /** The filters `live` was judged against. */
    let liveChoice = '';
    /** The reader's Garden reads: those of a page of visits are still under way once it has loaded. */
    const readerGardenReads = createReadsUnderWay();
    /** A visitor's rows were withdrawn, and no read has begun since. */
    let guestRowsWithdrawn = false;
    // Only the newest species read fills the bulk picker: a typed search that answers after the
    // field was cleared would otherwise sit under "Seen at this feeder" (#1175).
    const bulkSpeciesSearch = createLatestRequest();
    let handledVisibleReclassifyCompletions = $state<Record<string, number>>({});
    let refreshingFilterOptions = $state(false);
    /** The filters of the bird results read last: the counts beside the filters describe them. */
    let resultsChoice = $state.raw<ExplorerFacetChoice | null>(null);
    /** The newest read of the counts, settled or not, and the window it was read over. */
    let facetRead = $state.raw<ExplorerFacetRead | null>(null);
    let facetWindow: ExplorerWindow['request'] | null = null;
    let facetGeneration = 0;
    let hiddenReads = 0;
    /** The next results read reads the counts again even under the same filters and window. */
    let facetRefreshRequested = false;

    function speciesOptionNames(item: EventFilterSpecies): { primary: string; secondary: string | null } {
        const naming = $birdNames({
            display_name: item.display_name,
            scientific_name: item.scientific_name ?? undefined,
            common_name: item.common_name ?? undefined
        }, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary);
        return { primary: naming.primary, secondary: naming.secondary || null };
    }

    // The API's display name is a stable fallback, not necessarily the owner's chosen
    // naming presentation. Keep the canonical filter value intact while deriving the
    // visible label from the same common/scientific-name policy as detection cards.
    let displaySpecies = $derived(
        availableSpecies.map((item) => {
            const names = speciesOptionNames(item);
            return { ...item, display_name: names.primary, display_secondary: names.secondary };
        })
    );

    /** The window of the bird results on screen; each read fixes its own and publishes it with them. */
    const shownWindow = new ShownExplorerWindow();
    /**
     * The window of the Garden rows on screen. A mixed refresh shows its bird visits before its
     * Garden read lands, so the Garden rows keep their own window until theirs are replaced.
     */
    const shownGardenWindow = new ShownExplorerWindow();

    /**
     * `language`: the same view read again for a new language. Its filter options and the calls heard
     * between the visits on screen then go out with the results, not after them, so their names are
     * ready when the new words are shown (#1132).
     */
    async function loadEvents({ language = false }: { language?: boolean } = {}) {
        // A link naming a species by its name reads the value its option offers, once the options are known.
        if (availableSpecies.length) normaliseSpeciesFilter();
        const load = eventsLoad.begin();
        // Anything the page was reading for itself, or had queued, is answered by this read.
        cancelBackgroundReads();
        guestRowsWithdrawn = false;
        const choice = JSON.stringify([subjects, gardenReview, explorerFacetKey(facetChoice)]);
        if (choice !== liveChoice) live = forgetArrivals(live);
        liveChoice = choice;
        const asked = { since: live.sequence, at: Date.now() };
        const settleNews = (shown: string[]): void => {
            live = afterRead(live, { since: asked.since, firstPage: currentPage === 1, shown: new Set(shown) });
            listReadAt = asked.at;
        };
        loading = true;
        error = null;
        // Whether Garden can be read is an owner setting. Reading before it is known sent a Garden
        // link to bird visits, then labelled them an empty Garden queue, so an owner's read waits
        // for a successful settings read. Only Garden depends on it: when there is none, a Garden
        // view (from a link or this device's choice) stops and says why, while birds are read as
        // usual, without Garden or the history duration. Visitors read the public projection and
        // never load owner settings.
        // The settings store alone decides whether settings are known: its read joins one in
        // flight, answers from the copy it holds, and rejects when there is none to be had.
        let settingsKnownForRead = true;
        if (authStore.hasOwnerAccess) {
            const settingsKnown = await settingsStore.read().then(() => true, () => false);
            if (!load.isCurrent()) return;
            settingsKnownForRead = settingsKnown;
            if (!settingsKnown && explorerSubjectsStore.value === 'garden') {
                loadedWithoutSettings = true;
                settingsGardenFallback = 'blocked';
                error = $_('events.settings_unavailable', { default: 'Your settings could not be loaded, so the Explorer cannot tell which visitors to show. Nothing was changed. Try again in a moment.' });
                loading = false;
                return;
            }
        }
        const recoveringGarden = settingsKnownForRead && settingsGardenFallback === 'omitted';
        const omittedGarden = gardenOmittedWithoutSettings({
            hasOwnerAccess: authStore.hasOwnerAccess,
            gardenAnimalsEnabled: authStore.gardenAnimalsEnabled,
            settingsKnown: settingsKnownForRead,
            chosenSubjects: explorerSubjectsStore.value,
            filters: currentGardenFilters()
        });
        if (authStore.hasOwnerAccess) {
            if (settingsKnownForRead) {
                loadedWithoutSettings = false;
                settingsGardenFallback = 'none';
            } else {
                loadedWithoutSettings = true;
            }
        }
        writeAddress();
        try {
            // One pair of instants for the whole read, so its visits, captures, count, Garden and calls agree.
            const readAt = new Date();
            const range = explorerReadWindow(datePreset, { start: customStartDate, end: customEndDate }, readAt);
            // The counts are read over this same window, so a count and its results share their bounds.
            const startFacetCounts = gardenOnly ? null : syncFacetCounts(facetChoice, range.request);
            if (language) startFacetCounts?.();
            // The visits on screen are the ones being read again, so their calls can be asked for now.
            const heardAsked = language && heardActive ? pageHeardWindow(pageVisits, previousVisit, totalCount, range, readAt) : null;
            if (heardAsked) void loadHeard(heardAsked);
            let newEvents: Detection[];
            let nextTotal: number;
            let nextOther: number | null = null;
            let nextUnit: 'visits' | 'captures' = 'captures';
            let pairRead: Promise<EventsCountResponse | null> | null = null;
            let nextVisits: DetectionVisit[] = [];
            let nextPrevious: DetectionVisit | null = null;
            if (gardenOnly) {
                // Garden pages complete groups; no bird history is read.
                const gardenGeneration = ++gardenLoadGeneration;
                const page = await fetchGardenVisits({
                    start: range.start?.toISOString() ?? null,
                    end: range.end?.toISOString(),
                    camera: cameraFilter || undefined,
                    taxon: taxonFilter ?? undefined,
                    order: sortOrder === 'oldest' ? 'oldest' : 'newest',
                    status: gardenReview,
                    limit: effectivePageSize,
                    offset: (currentPage - 1) * effectivePageSize
                });
                if (!load.isCurrent() || gardenGeneration !== gardenLoadGeneration) return;
                shownWindow.publish(range);
                shownGardenWindow.publish(range);
                events = [];
                pageVisits = [];
                previousVisit = null;
                totalCount = page.total;
                otherCount = null;
                gardenAnswer = serverGardenVisits = page.visits;
                gardenItems = page.visits.map((visit) => visit.representative);
                gardenCamerasSeen = seenGardenCameras(gardenCamerasSeen, gardenItems);
                gardenCaptureTotal = page.capture_total;
            gardenAwaitingCheck = page.awaiting_check ?? 0;
                gardenTotal = page.total;
                gardenFailed = false;
                measured = true;
                settleNews(page.visits.map((visit) => visit.id));
                void loadHeard();
                return;
            }
            // The results are read first; the counts follow them, whether they arrived or failed.
            try {
                if (groupVisits && !selectionMode) {
                    // Heard calls between this page and the one before it belong to this page, so the
                    // visit just before it is read too, to know where those calls start.
                    const offset = (currentPage - 1) * pageSize;
                    const padded = (heardWanted || gardenInTimeline) && offset > 0 ? 1 : 0;
                    const result = await fetchVisits({
                        limit: pageSize + padded, offset: offset - padded,
                        ...range.request,
                        species: speciesFilter || undefined, camera: cameraFilter || undefined, taxon: taxonFilter ?? undefined,
                        sort: sortOrder, onlyHidden: showHidden, favoritesOnly, audioConfirmedOnly, multipleSpeciesOnly, ownerConfirmedOnly,
                        requestKey: EVENTS_PAGE_REQUEST_KEYS.visits
                    });
                    nextPrevious = padded ? (result.visits[0] ?? null) : null;
                    nextVisits = result.visits.slice(padded);
                    newEvents = nextVisits.map((visit) => visit.representative);
                    nextTotal = result.total;
                    nextOther = measuredFigure(result.capture_total);
                    nextUnit = 'visits';
                } else {
                    const counted = {
                        ...range.request,
                        species: speciesFilter || undefined,
                        camera: cameraFilter || undefined,
                        taxon: taxonFilter ?? undefined,
                        onlyHidden: showHidden,
                        favoritesOnly,
                        audioConfirmedOnly,
                        multipleSpeciesOnly,
                        ownerConfirmedOnly
                    };
                    // Counting the visits groups the whole period, seconds on a long history, so the list
                    // never waits for it: the plain count it pages by comes first, and the pair, both
                    // figures from one reading, replaces it when it lands. A failed pair leaves the count.
                    pairRead = fetchEventsCount({ ...counted, withVisitCount: true, requestKey: EVENTS_PAGE_REQUEST_KEYS.pair })
                        .then((pair) => pair, () => null);
                    const [captures, countRes] = await Promise.all([
                    fetchEvents({
                        limit: pageSize,
                        offset: (currentPage - 1) * pageSize,
                        ...range.request,
                        species: speciesFilter || undefined,
                        camera: cameraFilter || undefined,
                        taxon: taxonFilter ?? undefined,
                        sort: sortOrder,
                        onlyHidden: showHidden,
                        favoritesOnly,
                        audioConfirmedOnly,
                        multipleSpeciesOnly,
                        ownerConfirmedOnly,
                        fields: 'list',
                        requestKey: EVENTS_PAGE_REQUEST_KEYS.list
                    }),
                    fetchEventsCount({ ...counted, requestKey: EVENTS_PAGE_REQUEST_KEYS.count })
                    ]);
                    newEvents = captures;
                    nextTotal = countRes.count;
                }
            } finally {
                // A read replaced meanwhile, by another read or by Garden animals alone, asks for no counts.
                if (load.isCurrent() && !language) startFacetCounts?.();
            }
            if (!load.isCurrent()) return;
            // Days without a bird can still hold Garden visits, so that read is asked before they are judged.
            const gardenOfEmptyDays = nextTotal === 0 && rememberedDaysAlone()
                ? readerGardenReads.track(readGarden({ visits: nextVisits, previous: nextPrevious, total: nextTotal, window: range }))
                : null;
            const gardenInTime = gardenOfEmptyDays && await withinFirstPaint(gardenOfEmptyDays);
            const found = gardenOfEmptyDays ? gardenVisitsFound(gardenInTime) : nextTotal;
            if (!load.isCurrent()) return;
            if (droppedRememberedDates(found)) return await loadEvents({ language });
            // The first page is drawn once, with its Garden captures already in their places. Drawn
            // in two steps, the captures land between visits a moment later and every card after
            // them jumps. A page that replaces one on screen keeps its visits unblocked, except when
            // reconciling a read that had to omit Garden while owner settings were unavailable.
            // The wait is bounded: a slow or unreachable Garden read must not hold back visits
            // that are already here.
            const waitForGarden = events.length === 0 || recoveringGarden;
            if (waitForGarden) {
                lateGarden = null;
                const gardenRead = gardenOfEmptyDays
                    ?? readerGardenReads.track(readGarden({ visits: nextVisits, previous: nextPrevious, total: nextTotal, window: range }));
                // A read already waited for is not given a second wait.
                const inTime = gardenOfEmptyDays ? gardenInTime : await withinFirstPaint(gardenRead);
                if (!load.isCurrent()) return;
                if (inTime) {
                    applyGarden(inTime);
                } else {
                    lateGarden = { state: 'reading' };
                    void gardenRead.then((read) => {
                        if (load.isCurrent() && lateGarden) holdGarden(read);
                    });
                }
            }
            shownWindow.publish(range);
            events = newEvents;
            pageVisits = nextVisits;
            unconfirmedSinceVisitRead = new Set();
            previousVisit = nextPrevious;
            totalCount = nextTotal;
            otherCount = nextOther;
            countUnit = nextUnit;
            if (!settingsKnownForRead) settingsGardenFallback = omittedGarden ? 'omitted' : 'none';
            measured = true;
            settleNews(newEvents.map((event) => event.frigate_event));
            void pairRead?.then((pair) => {
                if (!pair || !load.isCurrent()) return;
                totalCount = pair.count;
                otherCount = measuredFigure(pair.visit_count);
            });
            // Asked again only when the visits read moved the window the calls were asked for.
            const heardSpan = pageHeardWindow(nextVisits, nextPrevious, nextTotal, range, readAt);
            if (!heardAsked || !sameHeardWindow(heardAsked, heardSpan)) void loadHeard(heardSpan);
            if (!waitForGarden) void loadGarden();
            if (pendingEventId) {
                const target = newEvents.find((event) => event.frigate_event === pendingEventId);
                if (target) {
                    showRecord(target);
                    pendingEventId = null;
                    clearEventVideoDeepLinkParams();
                } else {
                    // Read beside the list, which is ready: it neither dims nor waits for the record.
                    void loadDeepLinkedEvent(pendingEventId);
                }
            }
        } catch (e) {
            // A read replaced by a newer one is no longer current, so what is left here failed or timed out.
            if (!load.isCurrent()) return;
            // Events can look "empty" when the API is unreachable; surface a visible error instead.
            if (authStore.isGuest) {
                events = [];
                totalCount = 0;
                otherCount = null;
            }
            error = gardenOnly || (groupVisits && !selectionMode)
                ? $_('events.load_failed', { default: 'The visits could not be loaded. Your history is unchanged.' })
                : $_('events.load_failed_captures', { default: 'The captures could not be loaded. Your history is unchanged.' });
            console.error('Failed to load events', e);
        } finally {
            if (load.isCurrent()) loading = false;
        }
    }

    /** The record link's own read: a newer one replaces it, and a visitor's narrowing cancels it. */
    let deepLinkRead: AbortController | null = null;

    async function loadDeepLinkedEvent(eventId: string) {
        deepLinkRead?.abort();
        const read = new AbortController();
        deepLinkRead = read;
        const narrowedSince = guestNarrowingWatch();
        try {
            const [target] = await fetchEvents({
                eventId,
                limit: 1,
                fields: 'detail',
                requestKey: EVENTS_PAGE_REQUEST_KEYS.deepLink,
                signal: read.signal
            });
            if (read.signal.aborted || narrowedSince() || !target || pendingEventId !== eventId) return;
            showRecord(target);
            pendingEventId = null;
            clearEventVideoDeepLinkParams();
        } catch (e) {
            if (read.signal.aborted || narrowedSince()) return;
            if (!(e instanceof Error && e.name === 'AbortError')) {
                console.error('Failed to resolve event deep link', e);
            }
        }
    }

    function clearEventMetadata() {
        availableSpecies = [];
        availableCameras = [];
        eventFilters = null;
    }

    const eventMetadataRefresh = createEventMetadataRefresh({
        fetch: fetchEventFilters,
        apply: (filters) => {
            availableSpecies = filters.species;
            availableCameras = filters.cameras;
            eventFilters = filters;
        },
        clear: clearEventMetadata,
        isGuest: () => authStore.isGuest
    });

    /** Whether Hidden is offered depends on all of history, not on the filters, so it is read alone. */
    async function loadHiddenCount(): Promise<void> {
        // The hidden count is only ever shown behind owner access, and the endpoint refuses a
        // guest, so asking as a guest just logs a 403.
        const read = ++hiddenReads;
        if (!authStore.hasOwnerAccess) {
            hiddenCount = 0;
            return;
        }
        const hidden = await fetchHiddenCount().catch(() => null);
        // The newest answer wins: an older one, however late it arrives, says nothing now.
        if (hidden && read === hiddenReads) hiddenCount = hidden.hidden_count;
    }

    /**
     * The results being read: their counts are read for them, over their window, once the results
     * have been read, so the counts never slow the page down. A read of the same filters and window
     * (another page, another order) keeps the last counts in view, marked as updating; any other
     * read waits in placeholders. Returns what starts the read.
     */
    function syncFacetCounts(choice: ExplorerFacetChoice, window: ExplorerWindow['request']): () => void {
        resultsChoice = choice;
        const force = facetRefreshRequested;
        facetRefreshRequested = false;
        const again = !explorerFacetReadNeeded(facetRead, explorerFacetKey(choice), explorerFacetWindowKey(window));
        // The last counts read stay in view through any number of rereads of the same filters and window.
        const read = beginFacetRead(choice, window, again && !force && facetsShown() ? 'updating' : 'pending');
        return () => void finishFacetRead(read, choice, window, force);
    }

    const facetsShown = (): boolean => facetRead?.status === 'current' || facetRead?.status === 'updating';

    /** Refresh options: the counts read at once, waiting in placeholders. */
    async function readFacetCounts(choice: ExplorerFacetChoice, window: ExplorerWindow['request'], forceRefresh: boolean): Promise<void> {
        await finishFacetRead(beginFacetRead(choice, window, 'pending'), choice, window, forceRefresh);
    }

    function beginFacetRead(choice: ExplorerFacetChoice, window: ExplorerWindow['request'], status: 'pending' | 'updating'): ExplorerFacetRead {
        facetWindow = window;
        // Any read still in flight is replaced from now, not only once this one starts.
        eventMetadataRefresh.invalidate();
        const read: ExplorerFacetRead = {
            generation: ++facetGeneration,
            choice: explorerFacetKey(choice),
            window: explorerFacetWindowKey(window),
            visits: choice.visits,
            status
        };
        facetRead = read;
        return read;
    }

    /** Reads the filter options, each counted under `choice` over `window`, unless a newer read replaced it. */
    async function finishFacetRead(
        read: ExplorerFacetRead,
        choice: ExplorerFacetChoice,
        window: ExplorerWindow['request'],
        forceRefresh: boolean
    ): Promise<void> {
        if (read.generation !== facetGeneration) return;
        const filters = await eventMetadataRefresh.load(forceRefresh, explorerFacetOptions(choice, window), () => read.generation === facetGeneration);
        // A newer read replaced this one; its answer, or its failure, says nothing now.
        if (read.generation !== facetGeneration) return;
        facetRead = { ...read, status: filters ? 'current' : 'failed' };
        if (filters && normaliseSpeciesFilter()) {
            currentPage = 1;
            void loadEvents();
        }
    }

    /**
     * A visitor's shared history changed: no count or option asked for before now is shown, whenever it
     * arrives. The last ones read stay in view, marked as updating, until `rereadFacetCounts` answers.
     */
    function outdateFacetCounts(): void {
        facetGeneration += 1;
        eventMetadataRefresh.invalidate();
        if (facetRead) facetRead = { ...facetRead, status: facetsShown() ? 'updating' : 'pending' };
    }

    async function rereadFacetCounts(window: ExplorerWindow['request']): Promise<void> {
        if (!resultsChoice || gardenOnly) return;
        await finishFacetRead(beginFacetRead(resultsChoice, window, facetsShown() ? 'updating' : 'pending'), resultsChoice, window, false);
    }

    /** A link may name a species by its name; the filter keeps the value its option offers. */
    function normaliseSpeciesFilter(): boolean {
        if (!speciesFilter || speciesFilter.startsWith('taxa:')) return false;
        const normalized = speciesFilter.toLowerCase();
        const match = availableSpecies.find((s) => {
            const display = String(s.display_name || '').toLowerCase();
            const sci = String(s.scientific_name || '').toLowerCase();
            const common = String(s.common_name || '').toLowerCase();
            return display === normalized || sci === normalized || common === normalized;
        });
        if (!match || match.value === speciesFilter) return false;
        speciesFilter = match.value;
        return true;
    }

    /** Refresh options, and record changes: the counts of the results on screen, read again. */
    async function refreshEventMetadata(forceRefresh = true) {
        if (refreshingFilterOptions) return;
        refreshingFilterOptions = true;
        try {
            // Started together: the counts wait from the moment they are asked for, not behind Hidden.
            const counts =
                resultsChoice && !gardenOnly
                    ? readFacetCounts(
                          resultsChoice,
                          facetWindow ?? explorerReadWindow(datePreset, { start: customStartDate, end: customEndDate }, new Date()).request,
                          forceRefresh
                      )
                    : Promise.resolve();
            await Promise.all([loadHiddenCount(), counts]);
        } finally {
            refreshingFilterOptions = false;
        }
    }

    async function refreshCurrentEventsPage(publicVersion?: number) {
        if (publicVersion !== undefined && publicVersion !== detectionsStore.publicHistoryVersion) return;
        facetRefreshRequested = true;
        void loadHiddenCount();
        await loadEvents();
    }

    function scheduleEventMetadataRefresh() {
        if (typeof window === 'undefined') {
            void refreshEventMetadata(true);
            return;
        }
        if (eventMetadataRefreshTimeout !== null) return;
        eventMetadataRefreshTimeout = window.setTimeout(() => {
            eventMetadataRefreshTimeout = null;
            void refreshEventMetadata(true);
        }, 900);
    }

    function handlePageChange(page: number) {
        currentPage = page;
        void loadEvents();
        revealResultsTop();
    }

    /** A new page starts at its top, with focus on the count that will announce it, not at the old page's foot. */
    function revealResultsTop(): void {
        const count = countElement;
        if (!count) return;
        const reduceMotion = prefersReducedMotion();
        count.scrollIntoView({ block: 'start', behavior: reduceMotion ? 'auto' : 'smooth' });
        count.focus({ preventScroll: true });
    }

    function handlePageSizeChange(size: number) {
        pageSize = size;
        currentPage = 1;
        void loadEvents();
    }

    /** The filters the rail holds now, as the address states them. */
    function currentQuery(): ExplorerQuery {
        return {
            subjects: gardenAvailable ? subjects : null,
            gardenReview,
            datePreset,
            customStartDate,
            customEndDate,
            speciesFilter,
            taxonFilter,
            cameraFilter,
            favoritesOnly,
            audioConfirmedOnly,
            multipleSpeciesOnly,
            ownerConfirmedOnly,
            showHidden,
            groupVisits,
            page: currentPage
        };
    }

    /** A guest may no longer be shown the custom days this browser kept; false once the page has read them. */
    let rememberedDatesUnread = false;

    /** Opens what the address says, or the view this browser last chose when it says nothing. */
    function openAddress(): void {
        const opening = openingExplorerQuery(window.location.search, window.history.state, { owner: authStore.hasOwnerAccess });
        rememberedDatesUnread = opening.customDatesRemembered;
        applyQuery(opening.query);
        // A link's entry is marked at once: opening its record empties the address before the next read.
        if (window.location.search) markAddress();
    }

    function markAddress(): void {
        const state: unknown = window.history.state;
        if (!isOwnExplorerAddress(state)) window.history.replaceState(markOwnExplorerAddress(state), '');
    }

    /** Keeps the range on screen for next time; only a range the person chose here comes through this. */
    function rememberDates(): void {
        rememberedDatesUnread = false;
        saveExplorerDates(datePreset, customStartDate, customEndDate);
    }

    /** Whether a guest is being shown the remembered days for the first time, with nothing narrowing them. */
    function rememberedDaysAlone(): boolean {
        return rememberedDatesUnread && datePreset === 'custom' && authStore.isGuest
            && (!gardenAvailable || gardenInTimeline) && !speciesFilter && !cameraFilter && !taxonFilter
            && !favoritesOnly && !audioConfirmedOnly && !multipleSpeciesOnly && !ownerConfirmedOnly;
    }

    /**
     * Whether a guest's first read of the remembered days found nothing, as days from before the
     * shared history starts do. The page then shows all time instead of opening empty. A figure that
     * could not be read (null) is no proof of that, so the days stay; nor is a filter that matches
     * nothing, so the days are still unread after one.
     */
    function droppedRememberedDates(found: number | null): boolean {
        const judged = rememberedDaysAlone();
        if (judged || (found ?? 0) > 0) rememberedDatesUnread = false;
        if (!judged || found !== 0) return false;
        datePreset = 'all';
        customStartDate = '';
        customEndDate = '';
        return true;
    }

    function applyQuery(query: ExplorerQuery): void {
        explorerSubjectsStore.open(query.subjects);
        gardenRequested = query.subjects === 'garden';
        gardenReview = query.gardenReview;
        datePreset = query.datePreset;
        customStartDate = query.customStartDate;
        customEndDate = query.customEndDate;
        speciesFilter = query.speciesFilter;
        taxonFilter = query.taxonFilter;
        cameraFilter = query.cameraFilter;
        favoritesOnly = query.favoritesOnly;
        audioConfirmedOnly = query.audioConfirmedOnly;
        multipleSpeciesOnly = query.multipleSpeciesOnly;
        ownerConfirmedChosen = query.ownerConfirmedOnly;
        showHidden = query.showHidden;
        groupVisits = query.groupVisits;
        currentPage = query.page;
    }

    /**
     * The address follows the filters only once the page has read the one it opened with, and
     * only while this page owns it: a read finishing after the app moved on must not rewrite
     * another page's address.
     */
    let explorerPath: string | null = null;

    /**
     * Every read states its filters in the address, replacing the current history entry rather
     * than adding one: Back leaves the Explorer for where it was opened from, instead of stepping
     * through each filter tried on the way.
     */
    function writeAddress(): void {
        if (explorerPath === null || window.location.pathname !== explorerPath) return;
        const search = writeExplorerQuery(window.location.search, currentQuery(), { owner: authStore.hasOwnerAccess, gardenAvailable });
        const next = `${window.location.pathname}${search ? `?${search}` : ''}${window.location.hash}`;
        if (next !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
            window.history.replaceState(window.history.state, '', next);
            noteHistoryUrlReplaced(next);
        }
        markAddress();
    }

    // Another history entry for this same page (the app links here with filters) is read again.
    $effect(() => {
        const reread = (event: PopStateEvent) => {
            if (handleModalPopState(event)) return;
            if (explorerPath === null || window.location.pathname !== explorerPath) return;
            openAddress();
            void loadEvents();
        };
        window.addEventListener('popstate', reread);
        return () => window.removeEventListener('popstate', reread);
    });

    $effect(() => {
        if (!authStore.hasOwnerAccess || !showBulkTagModal) return;
        return registerModalHistory(() => {
            if (bulkTagging) return false;
            showBulkTagModal = false;
            return true;
        });
    });

    onMount(async () => {
        const params = new URLSearchParams(window.location.search);
        openAddress();
        explorerPath = window.location.pathname;
        const deepLinkedEvent = params.get('event');
        const linkedGardenCapture = params.get(GARDEN_CAPTURE_PARAM);
        if (linkedGardenCapture !== null) {
            if (GARDEN_CAPTURE_ID.test(linkedGardenCapture)) pendingGardenCaptureId = linkedGardenCapture;
            else clearGardenCaptureLinkParam();
        }
        const deepLinkedShare = params.get('share');
        const videoParam = params.get('video');
        const deepLinkWantsVideo = videoParam === '1' || videoParam === 'true';
        if (deepLinkedEvent && deepLinkWantsVideo) {
            video = { frigateEvent: deepLinkedEvent, heading: null, shareToken: deepLinkedShare, playIntent: 'auto' };
            if (!deepLinkedShare) {
                clearEventVideoDeepLinkParams();
            }
        } else if (deepLinkedEvent) {
            pendingEventId = deepLinkedEvent;
        }

        const openedViaShare = !!(deepLinkedEvent && deepLinkWantsVideo && deepLinkedShare);
        if (openedViaShare) {
            // No read follows, so the address is stated here: a visitor's link loses owner-only filters.
            writeAddress();
            loading = false;
            return;
        }

        void loadHiddenCount();
        await loadEvents();
    });

    $effect(() => {
        return pageRefreshAction.register(refreshCurrentEventsPage);
    });

    $effect(() => {
        if (selectedEvent || video) {
            selectionMode = false;
            selectedEventIds = [];
        }
    });

    $effect(() => {
        if (!showBulkTagModal) {
            if (bulkSearchTimeout) {
                clearTimeout(bulkSearchTimeout);
                bulkSearchTimeout = null;
            }
            bulkSpeciesSearch.supersede();
            bulkTagSearchQuery = '';
            bulkSearchResults = [];
            bulkSearching = false;
            bulkTagPendingId = null;
            return;
        }

        const query = bulkTagSearchQuery.trim();
        if (bulkSearchTimeout) {
            clearTimeout(bulkSearchTimeout);
            bulkSearchTimeout = null;
        }

        if (query.length === 0) {
            const read = bulkSpeciesSearch.begin();
            bulkSearching = true;
            bulkFeederSpeciesFailed = false;
            (async () => {
                try {
                    const results = await fetchFeederSpecies();
                    if (read.isCurrent()) bulkSearchResults = results;
                } catch (e) {
                    console.error('Bulk species search failed', e);
                    // Only this feeder's own species open the list (#1175); typing reaches the rest.
                    if (read.isCurrent()) {
                        bulkSearchResults = [];
                        bulkFeederSpeciesFailed = true;
                    }
                } finally {
                    if (read.isCurrent()) bulkSearching = false;
                }
            })();
            return;
        }

        bulkSpeciesSearch.supersede();
        bulkSearchTimeout = setTimeout(async () => {
            const read = bulkSpeciesSearch.begin();
            bulkSearching = true;
            try {
                const results = await searchSpecies(query);
                if (read.isCurrent()) bulkSearchResults = results;
            } catch (e) {
                console.error('Bulk species search failed', e);
                const fallback = await classifierLabelsStore.searchFallback(query);
                if (read.isCurrent()) bulkSearchResults = fallback;
            } finally {
                if (read.isCurrent()) bulkSearching = false;
            }
        }, 300);
    });

    /** Draws what is newly known of a row where the row is; nothing is read and nothing moves. */
    function mergeIntoRows(patchOf: (event: Detection) => Partial<Detection> | undefined): void {
        let changed = false;
        const unconfirmed = new Set(unconfirmedSinceVisitRead);
        const nextEvents = events.map((event) => {
            const merged = withLiveFields(event, patchOf(event));
            if (merged === event) return event;
            changed = true;
            if (mayHaveLostConfirmation(event, merged)) unconfirmed.add(event.frigate_event);
            return merged;
        });
        if (changed) {
            events = nextEvents;
            if (unconfirmed.size !== unconfirmedSinceVisitRead.size) unconfirmedSinceVisitRead = unconfirmed;
        }
    }

    function applyStoreUpdatesToEventList() {
        if (!events.length) return;
        mergeIntoRows((event) => detectionsStore.getDetectionPatch(event.frigate_event));
    }

    function scheduleEventListSync() {
        if (typeof window === 'undefined') {
            applyStoreUpdatesToEventList();
            return;
        }
        if (eventsSyncFrame !== null) return;
        eventsSyncFrame = window.requestAnimationFrame(() => {
            eventsSyncFrame = null;
            applyStoreUpdatesToEventList();
        });
    }

    /** The owner's own edit may move its record, so the list is read again, as after any action of theirs. */
    const ownEditReread = createBackgroundRefresh({ delayMs: 700, busy: readerReads, run: () => loadEvents() });
    // These two read the same rows, so one waits for the other.
    const placeRefresh: BackgroundRefresh = createBackgroundRefresh({ delayMs: 350, busy: () => readerReads() || gardenRefresh.running, run: refreshInPlace });
    const gardenRefresh: BackgroundRefresh = createBackgroundRefresh({ delayMs: 350, busy: () => readerReads() || placeRefresh.running, run: refreshGarden });
    const facetRefresh = createBackgroundRefresh({
        delayMs: 350, busy: readerReads,
        run: () => rereadFacetCounts(explorerReadWindow(datePreset, { start: customStartDate, end: customEndDate }, new Date()).request)
    });
    /** Rows whose clip check finished, each to be read by itself. */
    const settledRows = new Set<string>();
    const settledRowsRead = createBackgroundRefresh({ delayMs: 700, busy: readerReads, run: readSettledRows });

    /** Whether something its reader asked for is being read, the Garden captures of a page they turned to included. */
    function readerReads(): boolean {
        return loading || readerGardenReads.any;
    }

    /** The reader's own read answers what these would have, but not for a Garden record that is open. */
    function cancelBackgroundReads(): void {
        ownEditReread.cancel();
        placeRefresh.cancel();
        facetRefresh.cancel();
        gardenRefresh.giveWay();
    }

    /** One record changed somewhere: weighed against the list on screen, which stays as it is. */
    function noteLiveChange(change: RecordChange): void {
        if (change.own) {
            const view = { groupVisits, selectionMode, speciesFilter, taxonFilter, favoritesOnly, audioConfirmedOnly, multipleSpeciesOnly, ownerConfirmedOnly, showHidden };
            if (rereadsAfterRecordChange(view)) ownEditReread.schedule();
            // A decision, or its undo, can bring a capture into the list or send it back to Needs your call (#1389).
            else if (!selectionMode && change.capture && (waitsForOwner(change.capture) || !events.some((event) => event.frigate_event === change.id))) ownEditReread.schedule();
            return;
        }
        if (gardenOnly) return;
        const view = liveView({
            window: explorerReadWindow(datePreset, { start: customStartDate, end: customEndDate }, new Date()),
            datePreset, speciesFilter, speciesNames, taxonFilter, cameraFilter, favoritesOnly, audioConfirmedOnly, multipleSpeciesOnly, ownerConfirmedOnly, showHidden
        });
        live = noteRecordChange(live, change, view, {
            captures: events, visits: pageVisits, readAt: listReadAt,
            page: { sort: sortOrder, first: currentPage === 1, full: events.length >= pageSize }
        });
        // A record that is gone cannot be acted on, so it is no longer among those selected.
        if (live.left.has(change.id) && selectedEventIds.includes(change.id)) selectedEventIds = selectedEventIds.filter((id) => id !== change.id);
        // With nothing on screen to keep still, the first match is shown without being asked for.
        if (measured && events.length === 0 && currentPage === 1 && liveNotice(live) === 'new') placeRefresh.schedule();
    }

    // The live stream is outside Svelte, and each change is weighed once, as it happens.
    $effect(() => untrack(() => detectionsStore.onRecordChange(noteLiveChange)));

    // What changed while the owner's live stream was away was never told, so nothing on screen is
    // known to be out of date, and nothing is known to be right either: the list is offered again.
    let handledMissedChanges = detectionsStore.missedChanges;
    $effect(() => {
        const missed = detectionsStore.missedChanges;
        if (missed === handledMissedChanges) return;
        handledMissedChanges = missed;
        untrack(() => {
            // Garden animals alone are read again by themselves, with the rest of Garden.
            if (!gardenOnly) live = noteUnknownChange(live);
        });
    });

    async function readSettledRows(): Promise<void> {
        const ids = [...settledRows];
        settledRows.clear();
        for (const id of ids) {
            const row = events.find((event) => event.frigate_event === id);
            // The page may have turned, or closed, while an earlier one was read.
            if (!row || explorerPath === null) continue;
            try {
                const [capture] = await fetchEvents({ eventId: id, includeHidden: true, limit: 1, fields: 'detail', requestKey: null });
                const hidden = capture?.is_hidden === true;
                noteLiveChange({ kind: capture && !hidden && !waitsForOwner(capture) ? 'updated' : 'left', id, capture: capture ?? null, previous: row, at: row.detection_time, hidden, own: false });
                if (capture) mergeIntoRows((event) => (event.frigate_event === id ? capture : undefined));
            } catch (failure) {
                live = noteUnknownChange(live);
                logger.warn('Could not read a record after its clip check', { id, failure });
            }
        }
    }

    /** The most rows one read of the page's own may bring: the server's cap for a visitor, a light read for the owner. */
    const refreshReadLimit = (): number => (authStore.isGuest ? 50 : 200);

    /**
     * Reads what is on screen again without dimming it, for a change that did not say what changed:
     * each row keeps its place, one that is gone goes at once, and new ones wait for the reader.
     */
    async function refreshInPlace(signal: AbortSignal): Promise<void> {
        const narrowedSince = guestNarrowingWatch();
        const outdated = (): boolean => signal.aborted || narrowedSince();
        try {
            if (gardenOnly) return await refreshGardenRows(signal, outdated);
            const idsOfNew = await refreshBirdRows(signal, outdated);
            if (outdated()) return;
            // A visitor's refresh names nothing, so an option may name what has since been renamed or withdrawn.
            if (authStore.isGuest) facetRefresh.schedule();
            if (gardenInTimeline) await refreshTimelineGarden(signal);
            // What has gone did not wait for this, and nothing on screen depends on it: failing, it is asked next time.
            if (outdated() || !idsOfNew || liveNotice(live) === 'new') return;
            const ids = await idsOfNew().catch((failure: unknown) => {
                if (!outdated()) logger.warn('Could not tell whether new captures have arrived', { failure });
                return [];
            });
            if (!outdated()) live = noteNewEntries(live, ids);
        } catch (failure) {
            if (outdated()) return;
            // What a visitor sees could not be confirmed, so it is withdrawn and read again in full.
            if (authStore.isGuest) {
                discardGuestRows();
                void refreshCurrentEventsPage();
                return;
            }
            live = noteUnknownChange(live);
            logger.warn('Could not refresh the list in place', { failure });
        }
    }

    /**
     * The visits or captures on screen, read again in the list as it stood when it was read. Returns
     * what reads the ids of any that have come since.
     */
    async function refreshBirdRows(signal: AbortSignal, outdated: () => boolean): Promise<(() => Promise<string[]>) | null> {
        const now = explorerReadWindow(datePreset, { start: customStartDate, end: customEndDate }, new Date());
        const filters = {
            species: speciesFilter || undefined, camera: cameraFilter || undefined, taxon: taxonFilter ?? undefined,
            sort: sortOrder, onlyHidden: showHidden, favoritesOnly, audioConfirmedOnly, multipleSpeciesOnly, ownerConfirmedOnly, signal
        };
        const page = { start: (currentPage - 1) * pageSize, size: pageSize };
        const place = { page, limit: refreshReadLimit() };
        const asRead = (newest: number[]) => windowAsRead(shownWindow.current, listReadAt, Math.max(0, ...newest));
        const readVisits = async (window: ExplorerWindow['request'], part: RowsRequest) => {
            const answer = await fetchVisits({ ...filters, ...window, ...part });
            return { rows: answer.visits, total: answer.total, captures: answer.capture_total };
        };
        const readCaptures = async (window: ExplorerWindow['request'], part: RowsRequest) => ({
            rows: await fetchEvents({ ...filters, ...window, ...part, fields: 'list', requestKey: null })
        });
        const grouped = groupVisits && !selectionMode;
        // With nothing on screen to keep still, whatever the page holds now is simply read.
        if (events.length === 0) {
            const found = await (grouped ? readVisits : readCaptures)(now.request, { offset: page.start, limit: 1 });
            if (!outdated() && found.rows.length > 0) await loadEvents();
            return null;
        }
        if (!grouped) {
            const newestAt = (event: Detection): number => Date.parse(event.detection_time);
            const window = asRead(events.map(newestAt));
            const { kept, added } = await findRowsAgain({
                ...place, shown: events, id: (event) => event.frigate_event, place: (event) => capturePlace(event, sortOrder)
            }, (part) => readCaptures(window.request, part));
            if (outdated()) return null;
            events = kept;
            live = noteNewEntries(live, added.map((event) => event.frigate_event));
            return async () => (await cameSince(window.end, now, newestAt, readCaptures)).map((event) => event.frigate_event);
        }
        const newestAt = (visit: DetectionVisit): number => Date.parse(visit.latest.detection_time);
        const window = asRead(pageVisits.map(newestAt));
        const { kept, added, answer } = await findRowsAgain({
            ...place, shown: pageVisits, id: (visit) => visit.visit_id, place: (visit) => visitPlace(visit, sortOrder)
        }, (part) => readVisits(window.request, part));
        if (outdated()) return null;
        if (kept.length < pageVisits.length) {
            totalCount = answer.total;
            otherCount = measuredFigure(answer.captures);
        }
        pageVisits = kept;
        events = kept.map((visit) => visit.representative);
        live = noteNewEntries(live, added.map((visit) => visit.visit_id));
        return async () => (await cameSince(window.end, now, newestAt, readVisits)).map((visit) => visit.visit_id);
    }

    /** The Garden view's rows. An animal still being seen grows where it is, so its list is read as it is now. */
    async function refreshGardenRows(signal: AbortSignal, outdated: () => boolean): Promise<void> {
        const scope = gardenReadScope(explorerReadWindow(datePreset, { start: customStartDate, end: customEndDate }, new Date()));
        const readVisits = async (part: RowsRequest) => {
            const answer = await fetchGardenVisits({ ...scope, status: gardenReview, ...part }, signal);
            return { rows: answer.visits, total: answer.total };
        };
        const page = { start: (currentPage - 1) * effectivePageSize, size: effectivePageSize };
        if (serverGardenVisits.length === 0) {
            const found = await readVisits({ offset: page.start, limit: 1 });
            if (!outdated() && found.rows.length > 0) await loadEvents();
            return;
        }
        const { kept, added, read, answer } = await findRowsAgain({
            shown: serverGardenVisits, id: (visit) => visit.id, place: (visit) => gardenVisitPlace(visit, sortOrder), page, limit: refreshReadLimit()
        }, readVisits);
        if (outdated()) return;
        gardenAnswer = read;
        if (kept.length < serverGardenVisits.length) totalCount = gardenTotal = answer.total;
        serverGardenVisits = kept;
        gardenItems = kept.map((visit) => visit.representative);
        live = noteNewEntries(live, added.map((visit) => visit.id));
    }

    /** Garden captures between the visits on screen, read again where they are. */
    async function refreshTimelineGarden(signal: AbortSignal): Promise<void> {
        const anchor = { visits: pageVisits, previous: previousVisit, total: totalCount, window: shownWindow.current };
        const limit = refreshReadLimit();
        const first = await readGarden(anchor, { offset: 0, limit }, signal);
        if (signal.aborted) return;
        if (lateGarden) return holdGarden(first);
        if (first.kind !== 'page') return applyGarden(first);
        const shown = gardenItems === null ? [] : serverGardenVisits;
        const unlisted = gardenItems === null ? 0 : gardenTotal - shown.length;
        let answered: GardenRead | null = first;
        const { kept, added, read, answer } = await findRowsAgain({
            shown, id: (visit) => visit.id, place: (visit) => gardenVisitPlace(visit, sortOrder), page: { start: 0, size: unlisted > 0 ? shown.length : Infinity }, limit
        }, async (part) => {
            const next = answered ?? await readGarden(anchor, part, signal);
            answered = null;
            if (next.kind !== 'page') throw new PlacesUnknown();
            return { rows: next.page.visits, total: next.page.total, next };
        });
        if (signal.aborted) return;
        applyGarden({ ...answer.next, page: { ...answer.next.page, visits: kept, total: kept.length + unlisted } });
        gardenAnswer = read;
        live = noteNewEntries(live, added.map((visit) => visit.id));
    }

    /** Garden history changed: what is on screen follows, and so does a Garden record that is open. */
    async function refreshGarden(signal: AbortSignal): Promise<void> {
        if (gardenOnly) await refreshInPlace(signal);
        else if (gardenInTimeline) await refreshTimelineGarden(signal).catch((failure: unknown) => {
            if (signal.aborted) return;
            live = noteUnknownChange(live);
            logger.warn('Could not refresh the Garden captures in place', { failure });
        });
        if (signal.aborted || !selectedGarden || gardenFailed) return;
        const refreshed = findRefreshedGardenVisit(gardenAnswer, openedGardenGroup);
        if (refreshed && openedGardenGroup) {
            // The refreshed id belongs to the Garden read just applied, so its window comes with it.
            openedGardenGroup = { ...openedGardenGroup, id: refreshed.id, captureCount: refreshed.capture_count };
            openedGardenScope = gardenCaptureScope();
            await loadGardenCapturePage(gardenGroupOffset, false);
            return;
        }
        // A species correction can change the visit ID. Re-read this
        // capture before closing it; a revoked capture is still removed.
        const selected = selectedGarden;
        const generation = ++gardenGroupGeneration;
        try {
            const current = await fetchGardenCaptureAtTime(selected, gardenOnly ? gardenReview : 'reviewable');
            if (generation !== gardenGroupGeneration || selectedGarden?.id !== selected.id) return;
            selectedGarden = current;
            openedGardenGroup = current ? { id: current.id, kind: 'visit', captureCount: 1, items: [current] } : null;
            openedGardenScope = current ? gardenCaptureScope() : null;
            gardenGroupOffset = 0;
        } catch (failure) {
            if (generation === gardenGroupGeneration) gardenGroupError = failure instanceof Error ? failure.message : $_('garden.save_error');
        }
    }

    let handledGardenHistoryVersion = gardenHistory.version;
    $effect(() => {
        const version = gardenHistory.version;
        if (version === handledGardenHistoryVersion) return;
        handledGardenHistoryVersion = version;
        untrack(() => {
            if (gardenAvailable && (gardenOnly || gardenInTimeline)) gardenRefresh.schedule();
        });
    });

    /**
     * What a visitor may see has changed, or could not be confirmed: no row or count asked for before
     * now is shown, whenever it arrives, and the page waits in its loading state for the read that replaces it.
     */
    function discardGuestRows(): void {
        eventsLoad.supersede();
        cancelBackgroundReads();
        live = forgetArrivals(live);
        events = [];
        pageVisits = [];
        totalCount = 0;
        otherCount = null;
        gardenLoadGeneration += 1;
        gardenItems = null;
        serverGardenVisits = [];
        lateGarden = null;
        loading = true;
        measured = false;
        error = null;
        facetGeneration += 1;
        eventMetadataRefresh.invalidate();
        clearEventMetadata();
        // The counts were withdrawn with the options: the rail says it is counting, not that none were found.
        if (facetRead) facetRead = { ...facetRead, status: 'pending' };
    }

    /**
     * Whether records have left a visitor's history since this was called. Read untracked, so an
     * effect that starts a read never starts another because of a narrowing.
     */
    function guestNarrowingWatch(): () => boolean {
        const narrowing = untrack(() => detectionsStore.publicNarrowingEpoch);
        return () => authStore.isGuest && narrowing !== detectionsStore.publicNarrowingEpoch;
    }

    /**
     * A record or Garden link still being read may name a record just hidden. It is cancelled and
     * dropped for good: nothing opens, nothing is reported, and it is not read again.
     */
    function dropPendingLinks(): void {
        deepLinkRead?.abort();
        deepLinkRead = null;
        if (pendingEventId) {
            pendingEventId = null;
            clearEventVideoDeepLinkParams();
        }
        if (pendingGardenCaptureId) {
            // The link effect's cleanup cancels the read in flight.
            pendingGardenCaptureId = null;
            clearGardenCaptureLinkParam();
        }
    }

    /** Records left a visitor's history: reads still pending may name them too. */
    function discardGuestNarrowedAnswers(): void {
        discardGuestRows();
        guestRowsWithdrawn = true;
        gardenCamerasSeen = [];
        // A searched record still being read for opening may be the one just hidden.
        cancelSearchedRecordRead();
        dropPendingLinks();
    }

    /** A visitor's open Garden record is read again, as an open bird record is, and closes unless it is still shared. */
    async function recheckGuestGardenRecord(): Promise<void> {
        const open = selectedGarden;
        if (!open) return;
        const stillOpen = (): boolean => selectedGarden?.id === open.id;
        try {
            const current = await fetchGardenCapture(open.id);
            if (!stillOpen()) return;
            selectedGarden = current;
        } catch {
            if (stillOpen()) closeGardenRecord();
            return;
        }
        const group = openedGardenGroup;
        // A page of the visit being read for its reader is as new as one read now.
        if (!group || (group.captureCount ?? 1) < 2 || gardenGroupLoading) return;
        await loadGardenCapturePage(gardenGroupOffset, false);
        // The others of its visit could not be confirmed, so the record goes on without them.
        if (gardenGroupError && openedGardenGroup === group && selectedGarden) openedGardenGroup = { ...group, captureCount: 1, items: [selectedGarden] };
    }

    let handledPublicHistoryVersion = detectionsStore.publicHistoryVersion;
    $effect(() => {
        const version = detectionsStore.publicHistoryVersion;
        if (version <= handledPublicHistoryVersion || !authStore.isGuest) return;
        handledPublicHistoryVersion = version;
        if (version > 0 && authStore.isGuest) untrack(() => {
            void recheckGuestGardenRecord();
            // Nothing was withdrawn, so records only arrived or changed: what is on screen stays in view
            // while it is checked. After a narrowing the page is already empty and is read in full.
            if (!guestRowsWithdrawn) {
                // Counts this refresh is reading itself are as new as its rows, and are left to land.
                if (!facetRefresh.running) outdateFacetCounts();
                placeRefresh.schedule();
                return;
            }
            discardGuestRows();
            void refreshCurrentEventsPage(version);
        });
    });

    // Results and filter options carry the server's names. The same filters, page and open record
    // are read again in the new language; its counts stay in view, dimmed, until they land.
    rereadWhenNamesChange(() => { void loadEvents({ language: true }); });

    // Records left the visitor's history: drop what is held at once. Reading again waits for the
    // scheduled history refresh, which advances the version above, so a narrowing asks for nothing
    // more than that refresh, and a new capture, which does not narrow, discards nothing here.
    let handledNarrowingEpoch = detectionsStore.publicNarrowingEpoch;
    $effect(() => {
        const epoch = detectionsStore.publicNarrowingEpoch;
        if (epoch === handledNarrowingEpoch) return;
        handledNarrowingEpoch = epoch;
        if (authStore.isGuest) untrack(discardGuestNarrowedAnswers);
    });

    $effect(() => {
        if (loading) return;
        if (!events.length) return;
        const _mutationVersion = detectionsStore.mutationVersion;
        void _mutationVersion;
        scheduleEventListSync();
    });

    $effect(() => {
        if (loading) return;
        if (!events.length) return;
        const _mutationVersion = detectionsStore.mutationVersion;
        void _mutationVersion;
        const _progressMap = detectionsStore.progressMap;
        void _progressMap;

        let nextHandled = handledVisibleReclassifyCompletions;
        let handledChanged = false;

        for (const event of events) {
            const progress = detectionsStore.getReclassificationProgress(event.frigate_event);
            if (!progress || progress.status !== 'completed') continue;
            const completedAt = Number(progress.completedAt ?? progress.lastUpdateAt ?? 0);
            if (!Number.isFinite(completedAt) || completedAt <= 0) continue;
            if ((handledVisibleReclassifyCompletions[event.frigate_event] ?? 0) >= completedAt) continue;

            if (!handledChanged) {
                nextHandled = { ...handledVisibleReclassifyCompletions };
                handledChanged = true;
            }
            nextHandled[event.frigate_event] = completedAt;
            settledRows.add(event.frigate_event);
            settledRowsRead.schedule();
        }

        const handledKeys = Object.keys(nextHandled);
        if (handledKeys.length > 512) {
            const activeProgressIds = new Set(detectionsStore.progressMap.keys());
            const visibleIds = new Set(events.map((event) => event.frigate_event));
            const pruned: Record<string, number> = {};
            for (const id of handledKeys) {
                if (activeProgressIds.has(id) || visibleIds.has(id)) {
                    pruned[id] = nextHandled[id];
                }
            }
            nextHandled = pruned;
            handledChanged = true;
        }

        if (handledChanged) {
            handledVisibleReclassifyCompletions = nextHandled;
        }
    });

    onDestroy(() => {
        explorerPath = null;
        // A read still in flight belongs to a page that is gone: it asks for no counts and applies nothing.
        eventsLoad.supersede();
        facetGeneration += 1;
        eventMetadataRefresh.invalidate();
        cancelSearchedRecordRead();
        if (eventsSyncFrame !== null && typeof window !== 'undefined') {
            window.cancelAnimationFrame(eventsSyncFrame);
            eventsSyncFrame = null;
        }
        cancelBackgroundReads();
        gardenRefresh.cancel();
        settledRowsRead.cancel();
        if (eventMetadataRefreshTimeout !== null && typeof window !== 'undefined') {
            window.clearTimeout(eventMetadataRefreshTimeout);
            eventMetadataRefreshTimeout = null;
        }
        if (bulkSearchTimeout !== null) {
            clearTimeout(bulkSearchTimeout);
            bulkSearchTimeout = null;
        }
    });

    let video = $state.raw<RecordVideo | null>(null);

    let selectedTimelineBucket = $state<string>('all');

    function detectionDayKey(detection: Detection): string {
        const date = new Date(detection.detection_time);
        const year = date.getFullYear();
        const month = String(date.getMonth() + 1).padStart(2, '0');
        const day = String(date.getDate()).padStart(2, '0');
        return `${year}-${month}-${day}`;
    }

    function formatTimelineBucketLabel(bucket: string): string {
        return formatCalendarDay(bucket);
    }

    let timelineBuckets = $derived.by(() => {
        const counts = new Map<string, number>();
        for (const event of events) {
            const key = detectionDayKey(event);
            counts.set(key, (counts.get(key) ?? 0) + 1);
        }
        for (const item of (gardenOnly || gardenInTimeline) ? (gardenItems ?? []) : []) {
            const key = detectionDayKey({ detection_time: item.observed_at } as Detection);
            counts.set(key, (counts.get(key) ?? 0) + 1);
        }
        return Array.from(counts.entries())
            .sort((a, b) => b[0].localeCompare(a[0]))
            .map(([key, count]) => ({ key, count, label: formatTimelineBucketLabel(key) }));
    });

    let hasActiveExplorerFilters = $derived(
        Boolean(
            speciesFilter ||
                taxonFilter !== null ||
                cameraFilter ||
                favoritesOnly ||
                audioConfirmedOnly ||
                multipleSpeciesOnly ||
                ownerConfirmedOnly ||
                showHidden ||
                datePreset !== 'all' ||
                selectedTimelineBucket !== 'all'
        )
    );

    const visitsByEvent = $derived(new Map(pageVisits.map((visit) => [visit.representative.frigate_event, visit])));
    const captureWindow = $derived({ ...shownWindow.current.request, onlyHidden: showHidden });

    let visibleEvents = $derived.by(() => {
        if (selectedTimelineBucket === 'all') return events;
        return events.filter((event) => {
            const visit = visitsByEvent.get(event.frigate_event);
            if (!visit) return detectionDayKey(event) === selectedTimelineBucket;
            const start = detectionDayKey({ ...event, detection_time: visit.start_time });
            const end = detectionDayKey({ ...event, detection_time: visit.end_time });
            return start <= selectedTimelineBucket && end >= selectedTimelineBucket;
        });
    });

    $effect(() => {
        if (!recordingClipFetchEnabled) return;
        for (const event of visibleEvents) {
            void fullVisitStore.ensureAvailability(event.frigate_event);
        }
    });

    $effect(() => {
        if (selectedTimelineBucket === 'all') return;
        if (!timelineBuckets.some((bucket) => bucket.key === selectedTimelineBucket)) {
            selectedTimelineBucket = 'all';
        }
    });

    $effect(() => {
        if (authStore.hasOwnerAccess) return;
        if (ownerConfirmedChosen) ownerConfirmedChosen = false;
        if (selectionMode) selectionMode = false;
        if (showBulkTagModal) showBulkTagModal = false;
        if (selectedEventIds.length) selectedEventIds = [];
    });

    function moveTimelineSelection(direction: 1 | -1): void {
        const keys = ['all', ...timelineBuckets.map((bucket) => bucket.key)];
        const current = Math.max(0, keys.indexOf(selectedTimelineBucket));
        const next = Math.min(keys.length - 1, Math.max(0, current + direction));
        selectedTimelineBucket = keys[next];
    }

    function handleTimelineKeydown(event: KeyboardEvent): void {
        const target = event.target as HTMLElement | null;
        const tag = target?.tagName?.toLowerCase();
        if (tag === 'input' || tag === 'textarea' || target?.isContentEditable) return;
        if (selectedEvent || video) return;

        if (event.key === '[' || (event.altKey && event.key === 'ArrowLeft')) {
            event.preventDefault();
            moveTimelineSelection(1);
            return;
        }
        if (event.key === ']' || (event.altKey && event.key === 'ArrowRight')) {
            event.preventDefault();
            moveTimelineSelection(-1);
            return;
        }
        if (event.key === '0') {
            selectedTimelineBucket = 'all';
        }
    }

    const GARDEN_CAPTURE_PARAM = 'garden_capture';
    const GARDEN_CAPTURE_ID = /^[a-f0-9]{32}$/;

    /** The link has done its job once the record opens, so a reload or Back does not reopen it. */
    function clearGardenCaptureLinkParam(): void {
        const url = new URL(window.location.href);
        if (!url.searchParams.has(GARDEN_CAPTURE_PARAM)) return;
        url.searchParams.delete(GARDEN_CAPTURE_PARAM);
        const next = `${url.pathname}${url.search}${url.hash}`;
        window.history.replaceState(window.history.state, '', next);
        noteHistoryUrlReplaced(next);
    }

    /** Leaves for another page from an open record. Back opens the same record again, over the same filters. */
    function leaveRecord(param: 'event' | typeof GARDEN_CAPTURE_PARAM, id: string): ((path: string) => void) | undefined {
        if (!onNavigate) return undefined;
        return (path) => {
            const url = new URL(window.location.href);
            url.searchParams.set(param, id);
            onNavigate(path, { returnTo: `${url.pathname}${url.search}` });
        };
    }

    async function openLinkedGardenCapture(id: string, signal: AbortSignal): Promise<void> {
        const narrowedSince = guestNarrowingWatch();
        try {
            const capture = await fetchGardenCapture(id, signal);
            if (signal.aborted || narrowedSince() || pendingGardenCaptureId !== id) return;
            pendingGardenCaptureId = null;
            clearGardenCaptureLinkParam();
            openGardenCapture(capture);
        } catch (failure) {
            if (signal.aborted || narrowedSince() || pendingGardenCaptureId !== id) return;
            pendingGardenCaptureId = null;
            clearGardenCaptureLinkParam();
            console.error('Failed to resolve Garden capture link', failure);
            toastStore.warning($_('garden.capture_link_unavailable', { default: 'This Garden capture is no longer available, or is not shared here.' }));
        }
    }

    // Reading the linked record is I/O; it waits until Garden is known to be readable here.
    $effect(() => {
        const id = pendingGardenCaptureId;
        if (!id || !gardenAvailable) return;
        const controller = new AbortController();
        void openLinkedGardenCapture(id, controller.signal);
        return () => controller.abort();
    });

    function clearEventVideoDeepLinkParams() {
        const url = new URL(window.location.href);
        let changed = false;
        if (url.searchParams.has('event')) {
            url.searchParams.delete('event');
            changed = true;
        }
        if (url.searchParams.has('video')) {
            url.searchParams.delete('video');
            changed = true;
        }
        if (url.searchParams.has('clip')) {
            url.searchParams.delete('clip');
            changed = true;
        }
        if (changed) {
            const next = `${url.pathname}${url.search}${url.hash}`;
            window.history.replaceState(window.history.state, '', next);
            noteHistoryUrlReplaced(next);
        }
    }

    function eventKey(event: Detection): string {
        const eventId = event?.frigate_event ?? 'unknown';
        const eventIndex = event?.detection_index ?? 0;
        const eventTime = event?.detection_time ?? '';
        return `${eventId}:${eventIndex}:${eventTime}`;
    }

    function toggleSelectionMode() {
        if (!authStore.hasOwnerAccess) return;
        selectionMode = !selectionMode;
        currentPage = 1;
        void loadEvents();
        selectedEventIds = [];
        showBulkTagModal = false;
    }

    function toggleEventSelection(eventId: string) {
        if (!authStore.hasOwnerAccess) return;
        if (selectedEventIds.includes(eventId)) {
            selectedEventIds = selectedEventIds.filter((id) => id !== eventId);
        } else {
            selectedEventIds = [...selectedEventIds, eventId];
        }
    }

    function handleEventCardClick(event: Detection, visit: RecordVisit | null = null) {
        if (selectionMode) {
            toggleEventSelection(event.frigate_event);
            return;
        }
        showRecord(event, visit);
    }

    // The visit a record was opened from, so the record can say it is one capture of that visit.
    // Every opener sets it, a search or a link to none, and the shared opener clears it on close,
    // so a count read earlier is never shown again.
    let openedVisit = $state<RecordVisit | null>(null);

    function showRecord(detection: Detection, visit: RecordVisit | null = null): void {
        openedVisit = visit;
        selectedEvent = detection;
    }

    function openCaptureOfVisit(capture: Detection, visit: DetectionVisit | undefined): void {
        handleEventCardClick(capture, visit
            ? recordVisit(capture.frigate_event, { captureCount: visit.capture_count, startTime: visit.start_time, endTime: visit.end_time })
            : null);
    }

    function closeGardenRecord(): void {
        gardenGroupGeneration++;
        selectedGarden = null;
        openedGardenGroup = null;
        openedGardenScope = null;
    }

    /**
     * A Garden capture's Frigate clip plays in the bird player; the capture carries it only while
     * clips are on, and for a visitor only while the owner shares video. The Garden record closes
     * before it plays, as a bird record does, so the player is the only dialog.
     */
    function playGardenClip(capture: GardenCapture, title?: string): void {
        if (!capture.clip_event) return;
        video = {
            frigateEvent: capture.clip_event,
            heading: { name: title || $_('garden.explorer.eyebrow_capture', { default: 'Garden capture' }), at: capture.observed_at },
            shareToken: null,
            playIntent: 'user'
        };
        selectedEvent = null;
    }

    function playClip(detection: Detection) {
        video = {
            frigateEvent: detection.frigate_event,
            heading: videoHeadingFor(detection, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary, $birdNames),
            shareToken: null,
            playIntent: 'user'
        };
        selectedEvent = null;
    }

    async function applyBulkManualTag(selection: SearchResult) {
        if (!authStore.hasOwnerAccess) return;
        const eventIds = [...selectedEventIds];
        if (!eventIds.length || bulkTagging) return;

        bulkTagging = true;
        bulkTagPendingId = selection.id;
        try {
            const result = await bulkUpdateDetectionSpecies(eventIds, selection.id);
            const appliedSpecies = result.new_species || selection.common_name || selection.scientific_name || selection.display_name || selection.id;
            const updatedSet = new Set(result.updated_event_ids);

            events = events.map((event) => (
                updatedSet.has(event.frigate_event)
                    ? {
                        ...event,
                        display_name: appliedSpecies,
                        category_name: selection.scientific_name ?? selection.display_name ?? selection.id,
                        scientific_name: selection.scientific_name ?? null,
                        common_name: selection.common_name ?? null,
                        taxa_id: selection.taxa_id ?? null,
                        manual_tagged: true
                    }
                    : event
            ));

            for (const eventId of result.updated_event_ids) {
                // An uploaded video's photo follows its species, so it may now be a different bird.
                if (eventId.startsWith('manual_')) detectionsStore.notePhotoChanged(eventId);
                const existing = events.find((event) => event.frigate_event === eventId);
                if (existing) {
                    detectionsStore.updateDetection({
                        ...existing,
                        display_name: appliedSpecies,
                        category_name: selection.scientific_name ?? selection.display_name ?? selection.id,
                        scientific_name: selection.scientific_name ?? null,
                        common_name: selection.common_name ?? null,
                        taxa_id: selection.taxa_id ?? null,
                        manual_tagged: true
                    });
                }
            }

            if (recordingClipFetchEnabled) {
                await Promise.all(result.updated_event_ids.map((eventId) => (
                    fullVisitStore.ensureAvailability(eventId, { refresh: true })
                )));
            }

            showBulkTagModal = false;
            selectionMode = false;
            selectedEventIds = [];
            await loadEvents();
            scheduleEventMetadataRefresh();

            const names = speciesPickerNames(selection);
            toastStore.success(
                $_('events.bulk_tag_applied', { values: { species: names.primary || appliedSpecies, count: result.updated_count } })
            );
            if (result.failed_count > 0 || result.missing_count > 0) {
                toastStore.warning(
                    $_('events.bulk_tag_partial', {
                        values: { count: result.failed_count + result.missing_count },
                        default: '{count, plural, one {# selected record was not updated.} other {# selected records were not updated.}}'
                    })
                );
            }
        } catch (e) {
            toastStore.error($_('notifications.reclassify_failed', { values: { message: getErrorMessage(e) } }));
        } finally {
            bulkTagPendingId = null;
            bulkTagging = false;
        }
    }

    async function handleBulkDelete() {
        if (selectedEventIds.length === 0) return;
        const count = selectedEventIds.length;
        const confirmed = await confirmAction({
            title: $_('actions.delete_selected', { default: 'Delete selected' }),
            message: $_('events.bulk_delete_confirm', {
                values: { count },
                default: 'Delete {count, plural, one {# record} other {# records}}? This cannot be undone.'
            }),
            confirmLabel: $_('actions.delete_selected', { default: 'Delete selected' })
        });
        if (!confirmed) return;
        bulkDeleting = true;
        const ids = [...selectedEventIds];
        try {
            const result = await bulkDeleteDetections(ids);
            if (result.deleted_count > 0) {
                events = events.filter(e => !result.deleted_event_ids.includes(e.frigate_event));
                toastStore.success($_('events.bulk_delete_success', {
                    values: { count: result.deleted_count },
                    default: 'Deleted {count, plural, one {# record} other {# records}}.'
                }));
            }
            if (result.missing_count > 0) {
                toastStore.warning($_('events.bulk_delete_missing', {
                    values: { count: result.missing_count },
                    default: '{count, plural, one {# record was not found.} other {# records were not found.}}'
                }));
            }
            selectedEventIds = [];
            await refreshCurrentEventsPage();
        } catch (e) {
            const message = getErrorMessage(e);
            toastStore.error($_('events.bulk_delete_failed', {
                values: { message },
                default: `Delete failed: ${message}`
            }));
        } finally {
            bulkDeleting = false;
        }
    }

    async function handleBulkReclassify() {
        if (selectedEventIds.length === 0) return;
        bulkReclassifying = true;
        const ids = [...selectedEventIds];
        let queued = 0;
        let failed = 0;
        try {
            for (const eventId of ids) {
                try {
                    await reclassifyDetection(eventId, 'video');
                    queued++;
                } catch {
                    failed++;
                }
            }
            selectedEventIds = [];
            if (failed === 0) {
                toastStore.success($_('events.bulk_reclassify_success', {
                    values: { count: queued },
                    default: 'Queued {count, plural, one {# record} other {# records}} for video analysis.'
                }));
            } else {
                toastStore.warning($_('events.bulk_reclassify_partial', {
                    values: { queued, failed },
                    default: `Queued ${queued}, failed to queue ${failed}`
                }));
            }
        } finally {
            bulkReclassifying = false;
        }
    }

    // The listening history is a list of detections, so it is opened from the Explorer.
    const audioHistoryAvailable = $derived(
        (settingsStore.settings?.birdnet_enabled ?? authStore.birdnetEnabled ?? false) && authStore.canViewAudio
    );

    // Garden captures are owner-only and beta, so a guest or an installation without Garden sees birds.
    const gardenAvailable = $derived(
        (authStore.hasOwnerAccess && settingsStore.settings?.beta_garden_animals === true) || authStore.guestCanViewGarden
    );
    const subjects = $derived<ExplorerSubjects>(gardenAvailable ? explorerSubjectsStore.value : 'birds');
    const gardenOnly = $derived(subjects === 'garden');
    // Page size counts complete server groups, including position stacks.
    const effectivePageSize = $derived(pageSize);
    let totalPages = $derived(Math.ceil(totalCount / effectivePageSize));

    // Heard calls between visits (off until this device turns them on).
    const heardWanted = $derived(audioHistoryAvailable && explorerHeardStore.enabled && groupVisits && !selectionMode && subjects !== 'garden');
    /**
     * Calls have no camera, no favourite and no review state, so a filter about those cannot be
     * applied to them. Rather than mix filtered visits with unfiltered calls, the calls step aside
     * and the page says why.
     */
    const heardBlocker = $derived.by((): string | null => {
        if (!heardWanted) return null;
        if (cameraFilter) return $_('events.heard.blocked_camera', { default: 'Heard calls are hidden while a camera is chosen, because a call is not tied to a camera.' });
        if (favoritesOnly || showHidden || multipleSpeciesOnly || ownerConfirmedOnly || audioConfirmedOnly) {
            return $_('events.heard.blocked_visit_filter', { default: 'Heard calls are hidden while Favourites, Hidden, Multiple species, Owner confirmed or Matching call is on. Those only describe camera visits.' });
        }
        if (taxonFilter !== null) return $_('events.heard.blocked_group', { default: 'Heard calls are hidden while a group of species is chosen. Choose one species to see its calls.' });
        if (sortOrder === 'confidence') return $_('events.heard.blocked_sort', { default: 'Heard calls show between visits only when visits are in time order.' });
        return null;
    });
    const heardActive = $derived(heardWanted && heardBlocker === null);

    const HEARD_MAX_SPAN_MS = 93 * 24 * 60 * 60 * 1000;

    /** The span of calls a page of visits owns, read over `bounds` at `now`. */
    function pageHeardWindow(
        visits: DetectionVisit[],
        previous: DetectionVisit | null,
        total: number,
        bounds: { start: Date | null; end: Date | null },
        now: Date
    ): { start: Date; end: Date } | null {
        return heardWindow({
            visits,
            sort: sortOrder === 'oldest' ? 'oldest' : 'newest',
            previous,
            hasNextPage: currentPage * pageSize < total,
            rangeStart: bounds.start,
            rangeEnd: bounds.end,
            now
        });
    }

    async function loadHeard(
        span: { start: Date; end: Date } | null = pageHeardWindow(pageVisits, previousVisit, totalCount, shownWindow.current, new Date())
    ): Promise<void> {
        const generation = ++heardLoadGeneration;
        if (!heardActive) {
            heardGroups = null;
            heardFailed = false;
            return;
        }
        if (!span) {
            heardGroups = [];
            heardCallCount = 0;
            return;
        }
        const start = span.end.getTime() - span.start.getTime() > HEARD_MAX_SPAN_MS ? new Date(span.end.getTime() - HEARD_MAX_SPAN_MS) : span.start;
        try {
            const result = await fetchHeardGroups(start.toISOString(), span.end.toISOString());
            if (generation !== heardLoadGeneration) return;
            heardGroups = result.groups;
            heardCallCount = result.call_count;
            heardTruncated = result.truncated || start > span.start;
            heardMatched = result.matched_visits ?? [];
            heardFailed = false;
        } catch (e) {
            if (generation !== heardLoadGeneration) return;
            heardGroups = null;
            heardFailed = true;
            console.error('Failed to load heard calls', e);
        }
    }

    function setHeard(next: boolean): void {
        explorerHeardStore.set(next);
        // The page is read again, because calls back to the previous page need its last visit.
        void loadEvents();
    }

    /** One species chosen in the rail narrows the calls to it, by any of its names. */
    const speciesNames = $derived.by((): Set<string> | null => {
        if (!speciesFilter) return null;
        const chosen = availableSpecies.find((item) => item.value === speciesFilter);
        const names = [speciesFilter, chosen?.scientific_name, chosen?.common_name, chosen?.display_name];
        return new Set(names.filter((name): name is string => !!name).map((name) => name.trim().toLocaleLowerCase()));
    });

    const visibleHeardGroups = $derived.by((): HeardGroup[] => {
        if (!heardActive || !heardGroups) return [];
        const names = speciesNames;
        if (!names) return heardGroups;
        return heardGroups.filter((group) =>
            [group.scientific_name, group.species].some((name) => !!name && names.has(name.trim().toLocaleLowerCase()))
        );
    });


    const gardenCameraCount = $derived(settingsStore.settings?.garden_cameras?.length ?? 0);
    // The owner's Garden cameras are a setting; a camera taken off Garden keeps its captures, so
    // the cameras those came from are offered too. A visitor has only the captures to go by.
    const gardenCameras = $derived(
        authStore.hasOwnerAccess ? [...(settingsStore.settings?.garden_cameras ?? []), ...gardenCamerasSeen] : gardenCamerasSeen
    );
    const facetChoice = $derived<ExplorerFacetChoice>({
        datePreset,
        customStartDate,
        customEndDate,
        visits: groupVisits && !selectionMode,
        species: speciesFilter,
        taxon: taxonFilter,
        camera: cameraFilter,
        favoritesOnly,
        audioConfirmedOnly,
        multipleSpeciesOnly,
        ownerConfirmedOnly,
        onlyHidden: showHidden
    });
    const facetCounts = $derived(explorerFacetCounts(resultsChoice ? explorerFacetKey(resultsChoice) : null, facetRead));
    /** The counts are visits when the read they came from counted visits. */
    const facetCountsVisits = $derived(facetRead?.visits ?? facetChoice.visits);
    const cameraOptions = $derived(explorerCameraOptions({
        subjects,
        birdCameras: availableCameras,
        birdCounts: eventFilters?.camera_counts,
        gardenCameras,
        chosen: cameraFilter
    }));
    function currentGardenFilters(): GardenFilterState {
        return { speciesFilter, favoritesOnly, showHidden, multipleSpeciesOnly, ownerConfirmedOnly, audioConfirmedOnly, sortOrder, groupVisits, selectionMode };
    }

    const gardenNotice = $derived<GardenBlocker | null>(
        gardenBlocker(subjects, { speciesFilter, favoritesOnly, showHidden, multipleSpeciesOnly, ownerConfirmedOnly, audioConfirmedOnly, sortOrder, groupVisits, selectionMode })
    );
    const gardenInTimeline = $derived(subjects === 'all' && gardenNotice === null);

    async function retryGardenWithSettings(): Promise<void> {
        if (events.length === 0) measured = false;
        await loadEvents();
    }

    // Reconcile as soon as owner settings recover after a degraded read (for example on tab return),
    // so Both never appears selected over bird-only or empty results that never read Garden.
    $effect(() => {
        const hasOwnerAccess = authStore.hasOwnerAccess;
        const settings = hasOwnerAccess ? settingsStore.settings : null;
        const withoutSettings = loadedWithoutSettings;
        const fallback = settingsGardenFallback;
        if (!hasOwnerAccess) {
            if (withoutSettings || fallback !== 'none') {
                untrack(() => {
                    loadedWithoutSettings = false;
                    settingsGardenFallback = 'none';
                });
            }
            return;
        }
        if (!settings || loading) return;
        const action = shouldReconcileRecoveredSettings({
            hasOwnerAccess,
            loadedWithoutSettings: withoutSettings,
            settingsGardenFallback: fallback,
            betaGardenAnimals: settings.beta_garden_animals === true,
            chosenSubjects: explorerSubjectsStore.value,
            filters: currentGardenFilters()
        });
        if (action === 'none') return;
        untrack(() => {
            if (action === 'clear') {
                loadedWithoutSettings = false;
                settingsGardenFallback = 'none';
                return;
            }
            if (fallback === 'omitted' && events.length === 0) {
                measured = false;
            }
            void loadEvents();
        });
    });
    const GARDEN_WINDOW_LIMIT = 200;

    /** The bird page the Garden captures are read around, and its window; the page on screen unless one is given. */
    interface GardenAnchorPage { visits: DetectionVisit[]; previous: DetectionVisit | null; total: number; window: ExplorerWindow }

    type GardenTimelinePage = Awaited<ReturnType<typeof fetchGardenVisits>>;
    /** What one Garden read found. Nothing is drawn until it is applied. */
    type GardenRead =
        | { kind: 'superseded' }
        | { kind: 'off' }
        | { kind: 'none' }
        | { kind: 'page'; page: GardenTimelinePage; window: ExplorerWindow }
        | { kind: 'failed' };

    /**
     * How long the first page's visits, already read, wait for their Garden captures so both are
     * drawn together. On the same host the Garden read answers in tens of milliseconds, so this is
     * rarely reached; 300 ms is short enough to pass as the tail of the page's own loading state
     * rather than as a second wait. Past it the visits are shown and the captures are offered.
     */
    const GARDEN_FIRST_PAINT_WAIT_MS = 300;

    /**
     * A Garden read that outlasted that wait. Its captures belong between visits already on screen,
     * and dropping them in would move every card after them, so one row of fixed height says where
     * the read stands and the reader chooses when the captures are shown.
     */
    type LateGarden =
        | { state: 'reading' }
        | { state: 'ready'; read: GardenRead; count: number }
        | { state: 'none' }
        | { state: 'failed' };
    let lateGarden = $state.raw<LateGarden | null>(null);

    async function readGarden(page: GardenAnchorPage, part: RowsRequest = { offset: 0, limit: GARDEN_WINDOW_LIMIT }, signal?: AbortSignal): Promise<GardenRead> {
        if (gardenOnly) return { kind: 'superseded' };
        const generation = ++gardenLoadGeneration;
        if (!gardenInTimeline) return { kind: 'off' };
        const sort = sortOrder === 'oldest' ? 'oldest' : 'newest';
        const span = gardenWindow({
            visits: page.visits,
            sort,
            previous: page.previous,
            hasNextPage: currentPage * pageSize < page.total,
            birdTotal: page.total,
            rangeStart: page.window.start,
            rangeEnd: page.window.end,
            now: new Date()
        });
        if (!span) return { kind: 'none' };
        try {
            const timeline = await fetchGardenVisits({
                start: page.window.start?.toISOString() ?? null,
                end: page.window.end?.toISOString(),
                pageStart: span.start?.toISOString(),
                pageEnd: span.end.toISOString(),
                camera: cameraFilter || undefined,
                taxon: taxonFilter ?? undefined,
                order: sort,
                ...part
            }, signal);
            return generation === gardenLoadGeneration ? { kind: 'page', page: timeline, window: page.window } : { kind: 'superseded' };
        } catch (e) {
            if (generation !== gardenLoadGeneration || signal?.aborted) return { kind: 'superseded' };
            console.error('Failed to load Garden captures', e);
            return { kind: 'failed' };
        }
    }

    /** A Garden read, or null once it has taken longer than the first page may wait for it. */
    function withinFirstPaint(read: Promise<GardenRead>): Promise<GardenRead | null> {
        return Promise.race([read, new Promise<null>((resolve) => setTimeout(() => resolve(null), GARDEN_FIRST_PAINT_WAIT_MS))]);
    }

    /** The Garden visits a read found among days without a bird; null when it did not say. */
    function gardenVisitsFound(read: GardenRead | null): number | null {
        if (read?.kind === 'page') return read.page.total;
        return read?.kind === 'off' || read?.kind === 'none' ? 0 : null;
    }

    function applyGarden(read: GardenRead): void {
        if (read.kind === 'superseded') return;
        if (read.kind === 'off') {
            gardenItems = null;
            gardenFailed = false;
        } else if (read.kind === 'none') {
            gardenItems = [];
            gardenTotal = 0;
        } else if (read.kind === 'failed') {
            gardenItems = null;
            gardenFailed = true;
        } else {
            shownGardenWindow.publish(read.window);
            gardenAnswer = serverGardenVisits = read.page.visits;
            gardenItems = read.page.visits.map((visit) => visit.representative);
            gardenCamerasSeen = seenGardenCameras(gardenCamerasSeen, gardenItems);
            gardenCaptureTotal = read.page.capture_total;
            gardenAwaitingCheck = read.page.awaiting_check ?? 0;
            gardenTotal = read.page.total;
            gardenFailed = false;
        }
    }

    /** Where a read stands for the held row. Only a read with nothing to draw is applied under the reader. */
    function holdGarden(read: GardenRead): void {
        if (read.kind === 'superseded') return;
        if (read.kind === 'off') {
            applyGarden(read);
            lateGarden = null;
        } else if (read.kind === 'failed') {
            lateGarden = { state: 'failed' };
        } else if (read.kind === 'page' && read.page.visits.length > 0) {
            lateGarden = { state: 'ready', read, count: read.page.visits.length };
        } else {
            applyGarden(read);
            lateGarden = { state: 'none' };
        }
    }

    function showLateGarden(): void {
        if (lateGarden?.state !== 'ready') return;
        applyGarden(lateGarden.read);
        lateGarden = null;
    }

    async function loadGarden(page: GardenAnchorPage = { visits: pageVisits, previous: previousVisit, total: totalCount, window: shownWindow.current }): Promise<void> {
        // Asked for by its reader, so a background read of the same captures stands aside.
        placeRefresh.giveWay();
        gardenRefresh.giveWay();
        const read = await readerGardenReads.track(readGarden(page));
        // Once the visits have been shown without their captures, later reads feed the held row too.
        if (lateGarden) holdGarden(read);
        else applyGarden(read);
    }

    async function retryLateGarden(): Promise<void> {
        lateGarden = { state: 'reading' };
        await loadGarden();
    }

    function gardenReadScope(range: ExplorerWindow): { start: string | null; end?: string; camera?: string; taxon?: number; order: 'oldest' | 'newest' } {
        return { start: range.start?.toISOString() ?? null, end: range.end?.toISOString(), camera: cameraFilter || undefined,
            taxon: taxonFilter ?? undefined, order: sortOrder === 'oldest' ? 'oldest' : 'newest' };
    }

    type OpenedGardenScope = { start: string | null; end?: string; camera?: string; taxon?: number; status: GardenReview };

    function gardenCaptureScope(): OpenedGardenScope {
        return { start: shownGardenWindow.current.start?.toISOString() ?? null,
            end: shownGardenWindow.current.end?.toISOString(), camera: cameraFilter || undefined,
            taxon: taxonFilter ?? undefined, status: gardenOnly ? gardenReview : 'reviewable' };
    }

    async function loadGardenCapturePage(index: number, selectCapture = true): Promise<void> {
        const group = openedGardenGroup;
        if (!group) return;
        const scope = openedGardenScope ?? gardenCaptureScope();
        const generation = ++gardenGroupGeneration;
        const selectedId = selectedGarden?.id;
        gardenGroupLoading = true;
        gardenGroupError = null;
        const offset = Math.floor(index / 128) * 128;
        try {
            const page = await fetchGardenVisitCaptures(group.id, scope, offset);
            if (generation !== gardenGroupGeneration || !selectedGarden || selectedGarden.id !== selectedId) return;
            openedGardenGroup = { ...group, captureCount: page.total, items: page.items };
            gardenGroupOffset = offset;
            if (selectCapture) selectedGarden = page.items[index - offset] ?? page.items[0] ?? null;
            else selectedGarden = page.items.find((item) => item.id === selectedId) ?? page.items[0] ?? null;
        } catch (failure) {
            if (generation !== gardenGroupGeneration) return;
            gardenGroupError = failure instanceof Error ? failure.message : $_('garden.save_error');
        } finally {
            if (generation === gardenGroupGeneration) gardenGroupLoading = false;
        }
    }

    function openGardenCapture(capture: GardenCapture, visit?: GardenVisit, index = 0): void {
        gardenGroupGeneration++;
        selectedGarden = capture;
        openedGardenGroup = visit ? { ...visit, items: [capture] } : gardenGroups.find((group) => group.items[0].id === capture.id) ?? null;
        openedGardenScope = openedGardenGroup ? gardenCaptureScope() : null;
        gardenGroupOffset = Math.floor(index / 128) * 128;
        gardenGroupError = null;
        if (openedGardenGroup) void readerGardenReads.track(loadGardenCapturePage(index, false));
    }

    function setSubjects(next: ExplorerSubjects): void {
        explorerSubjectsStore.set(next);
    }

    // Opening a searched record is a read that can outlive the choice that began it, so a newer choice
    // or leaving the page cancels it, and a read that was cancelled can neither open nor warn.
    let searchedRecordRead: AbortController | null = null;

    function cancelSearchedRecordRead(): void {
        searchedRecordRead?.abort();
        searchedRecordRead = null;
    }

    function beginSearchedRecordRead(): AbortSignal {
        cancelSearchedRecordRead();
        searchedRecordRead = new AbortController();
        return searchedRecordRead.signal;
    }

    /** A search result narrows the Explorer through the filters the rail already holds, or opens its record. */
    function handleSearchChoice(option: SearchOption): void {
        const choice = explorerSearchChoice(option, { subjects, gardenAvailable, today: toLocalYMD(new Date()) });
        cancelSearchedRecordRead();
        if (choice.kind === 'open') {
            const signal = beginSearchedRecordRead();
            if (choice.record.kind === 'garden') {
                void openSearchedGardenCapture(choice.record.id, signal);
            } else {
                void openSearchedEvent(choice.record.id, choice.record.hidden === true, signal);
            }
            return;
        }
        if (choice.subjects) setSubjects(choice.subjects);
        if (choice.speciesFilter !== undefined) speciesFilter = choice.speciesFilter;
        if (choice.taxon !== undefined) {
            taxonFilter = choice.taxon?.id ?? null;
            taxonChoice = choice.taxon;
        }
        if (choice.cameraFilter !== undefined) cameraFilter = choice.cameraFilter;
        if (choice.datePreset !== undefined) {
            // A day looked up in the search is a search, not a range to open on next time.
            rememberedDatesUnread = false;
            datePreset = choice.datePreset;
            customStartDate = choice.customStartDate ?? '';
            customEndDate = choice.customEndDate ?? '';
        }
        gardenUndo = null;
        currentPage = 1;
        void loadEvents();
    }

    async function openSearchedEvent(id: string, hidden: boolean, signal: AbortSignal): Promise<void> {
        try {
            // No request key: the key would replace the signal, and this read is cancelled by the search choice.
            const [target] = await fetchEvents({
                eventId: id,
                includeHidden: hidden || undefined,
                limit: 1,
                fields: 'detail',
                requestKey: null,
                signal
            });
            if (signal.aborted) return;
            if (!target) throw new Error('The searched detection was not returned');
            showRecord(target);
        } catch (failure) {
            if (signal.aborted) return;
            console.error('Failed to open the searched detection', failure);
            toastStore.warning($_('events.search.record_open_failed', { default: 'This record could not be opened. It may have been removed.' }));
        }
    }

    async function openSearchedGardenCapture(id: string, signal: AbortSignal): Promise<void> {
        try {
            const capture = await fetchGardenCapture(id, signal);
            if (signal.aborted) return;
            openGardenCapture(capture);
        } catch (failure) {
            if (signal.aborted) return;
            console.error('Failed to open the searched Garden capture', failure);
            toastStore.warning($_('garden.capture_link_unavailable', { default: 'This Garden capture is no longer available, or is not shared here.' }));
        }
    }

    // A group named in a link arrives as its id alone; its names are read from the catalogue for the token.
    $effect(() => {
        const id = taxonFilter;
        if (id === null || taxonChoice?.id === id) return;
        const controller = new AbortController();
        fetchTaxonLineage(id, controller.signal)
            .then(({ lineage }) => {
                const taxon = lineage.at(-1);
                if (taxon && taxon.taxon_id === id) taxonChoice = { id, rank: taxon.rank, name: taxon.name ?? null, scientificName: taxon.scientific_name };
            })
            .catch((failure: unknown) => {
                if (!(failure instanceof Error && failure.name === 'AbortError')) console.error('Failed to name the chosen group of species', failure);
            });
        return () => controller.abort();
    });

    /** The chosen group's token: its rank and the name the owner reads species by. */
    const taxonLabel = $derived.by((): string => {
        if (taxonFilter === null) return '';
        const known = taxonChoice?.id === taxonFilter ? taxonChoice : null;
        if (!known) return $_('events.search.taxon_token_unnamed', { default: 'Chosen group of species' });
        const name = known.rank === 'species'
            ? $birdNames({ display_name: known.name ?? known.scientificName, common_name: known.name ?? undefined, scientific_name: known.scientificName }, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary).primary
            : known.name ?? known.scientificName;
        return $_('events.search.taxon_token', { values: { rank: $_(`taxonomy.rank.${known.rank}`, { default: known.rank }), name }, default: '{rank}: {name}' });
    });

    /** A capture after a review: kept where it still belongs, otherwise the next photo of its group opens. */
    function gardenChanged(next: GardenCapture): void {
        gardenHistory.invalidate();
        gardenGroupGeneration++;
        gardenGroupLoading = false;
        gardenGroupError = null;
        const view: GardenReview = gardenOnly ? gardenReview : 'reviewable';
        if (gardenBelongs(next, view)) {
            gardenItems = (gardenItems ?? []).map((item) => (item.id === next.id ? next : item));
            selectedGarden = next;
            if (openedGardenGroup) {
                const previous = openedGardenGroup.items.find((item) => item.id === next.id);
                if (!previous || previous.status !== next.status || gardenVisitIdentity(previous) !== gardenVisitIdentity(next)) {
                    // A changed identity/state no longer belongs to the cached stack.
                    openedGardenGroup = { id: next.id, kind: 'visit', captureCount: 1, items: [next] };
                    gardenGroupOffset = 0;
                } else {
                    openedGardenGroup = { ...openedGardenGroup, items: openedGardenGroup.items.map((item) => item.id === next.id ? next : item) };
                }
            }
            void (gardenOnly ? loadEvents() : loadGarden());
            return;
        }
        const group = openedGardenGroup?.items ?? [];
        const at = group.findIndex((item) => item.id === next.id);
        const neighbour = group[at + 1] ?? group[at - 1] ?? null;
        gardenItems = (gardenItems ?? []).filter((item) => item.id !== next.id);
        selectedGarden = neighbour;
        if (openedGardenGroup) openedGardenGroup = { ...openedGardenGroup, items: group.filter((item) => item.id !== next.id), captureCount: Math.max(0, (openedGardenGroup.captureCount ?? group.length) - 1) };
        void (gardenOnly ? loadEvents() : loadGarden());
    }

    function gardenGroupDismissed(ids: string[], skipped: number, restoreMode?: 'review'): void {
        gardenHistory.invalidate();
        const removed = new Set(ids);
        gardenItems = (gardenItems ?? []).filter((item) => !removed.has(item.id));
        gardenUndo = ids.length ? { ids, skipped, returnToReview: restoreMode === 'review' } : null;
        selectedGarden = null;
        openedGardenGroup = null;
        openedGardenScope = null;
        void (gardenOnly ? loadEvents() : loadGarden());
        const message = $_('garden.batch_dismissed', { default: '{count, plural, one {# photo dismissed.} other {# photos dismissed.}}', values: { count: ids.length } });
        if (skipped > 0) {
            toastStore.warning(`${message} ${$_('garden.batch_skipped', { default: '{count, plural, one {# photo was unchanged because its review or availability changed.} other {# photos were unchanged because their review or availability changed.}}', values: { count: skipped } })}`);
        } else {
            toastStore.success(message);
        }
    }

    async function undoGardenGroup(): Promise<void> {
        const undo = gardenUndo;
        if (!undo) return;
        try {
            const result = await reviewGardenBatch(undo.ids, 'restore');
            gardenUndo = null;
            toastStore.success($_('garden.batch_restored', { default: '{count, plural, one {# photo returned to Needs your call.} other {# photos returned to Needs your call.}}', values: { count: result.updated_ids.length } }));
            await loadEvents();
        } catch (failure) {
            toastStore.error(failure instanceof Error ? failure.message : $_('garden.save_error', { default: 'Could not save your review. Try again.' }));
        }
    }

    const gardenNoticeText = $derived.by((): string | null => {
        switch (gardenNotice) {
            case 'bird_filter':
                return $_('garden.explorer.blocked_bird_filter', { default: 'Garden captures are hidden while a species, Favourites, Hidden, Multiple species, Owner confirmed or Matching call is chosen. Those only describe bird visits.' });
            case 'confidence_sort':
                return $_('garden.explorer.blocked_sort', { default: 'Garden captures show between visits only when visits are in time order.' });
            case 'ungrouped':
                return $_('garden.explorer.blocked_ungrouped', { default: 'Garden captures show between visits. Group captures into visits, or choose Garden animals to see them on their own.' });
            case 'selection':
                return $_('garden.explorer.blocked_selection', { default: 'Garden captures are hidden while you select bird visits.' });
            case 'bird_filter_ignored':
                return $_('garden.explorer.bird_filters_ignored', { default: 'Species, Favourites, Hidden, Multiple species, Owner confirmed, Matching call and confidence order describe bird visits, so they are not applied to Garden captures.' });
            default:
                return null;
        }
    });

    const gardenDayKey = (item: GardenCapture): string => detectionDayKey({ detection_time: item.observed_at } as Detection);
    const shownGarden = $derived(
        (gardenOnly || gardenInTimeline) && gardenItems
            ? gardenItems.filter((item) => selectedTimelineBucket === 'all' || gardenDayKey(item) === selectedTimelineBucket)
            : []
    );

    /** Motion proposals around one position open as one entry, as the Garden review grouped them. */
    /** One animal's stay is one entry, as a bird's is; unconfirmed motion proposals stack by position. */
    const gardenGroups = $derived(serverGardenVisits
        .filter((visit) => shownGarden.some((item) => item.id === visit.representative.id))
        .map((visit): GardenVisit => ({ id: visit.id, kind: visit.kind,
            captureCount: visit.capture_count, startTime: visit.start_time, endTime: visit.end_time, items: [visit.representative] })));

    type ExplorerEntry =
        | { kind: 'visit'; event: Detection; visit: DetectionVisit | undefined; matchedCalls: number }
        | { kind: 'band'; band: HeardBand }
        | { kind: 'garden'; capture: GardenCapture; visit?: GardenVisit };

    const eventsByKey = $derived(new Map(events.map((event) => [event.frigate_event, event])));

    function bandOnDay(band: HeardBand, day: string): boolean {
        const first = detectionDayKey({ detection_time: band.firstHeard } as Detection);
        const last = detectionDayKey({ detection_time: band.lastHeard } as Detection);
        return first <= day && last >= day;
    }

    const birdEntries = $derived.by((): ExplorerEntry[] => {
        if (!heardActive || heardGroups === null || pageVisits.length === 0) {
            return visibleEvents.map((event) => ({ kind: 'visit', event, visit: visitsByEvent.get(event.frigate_event), matchedCalls: 0 }));
        }
        const visible = new Set(visibleEvents.map((event) => event.frigate_event));
        const timeline = buildHeardTimeline({
            visits: pageVisits,
            groups: visibleHeardGroups,
            sort: sortOrder === 'oldest' ? 'oldest' : 'newest',
            matched: heardMatched,
            hasPreviousPage: previousVisit !== null,
            hasNextPage: currentPage * pageSize < totalCount
        });
        const shown: ExplorerEntry[] = [];
        for (const entry of timeline) {
            if (entry.kind === 'band') {
                if (selectedTimelineBucket === 'all' || bandOnDay(entry.band, selectedTimelineBucket)) shown.push(entry);
                continue;
            }
            const event = eventsByKey.get(entry.visit.representative.frigate_event);
            if (event && visible.has(event.frigate_event)) shown.push({ kind: 'visit', event, visit: entry.visit, matchedCalls: entry.matchedCalls });
        }
        return shown;
    });

    const selectedGardenVisit = $derived(
        selectedGarden ? openedGardenGroup ?? gardenGroups.find((group) => group.items.some((item) => item.id === selectedGarden?.id)) ?? null : null
    );

    function entryTime(entry: ExplorerEntry): number {
        if (entry.kind === 'band') return Date.parse(entry.band.firstHeard);
        if (entry.kind === 'garden') return Date.parse(entry.capture.observed_at);
        return Date.parse(entry.event.detection_time);
    }

    const entries = $derived.by((): ExplorerEntry[] => {
        const groups = new Map(gardenGroups.map((group) => [group.items[0].id, group]));
        const withGroup = (entry: ExplorerEntry): ExplorerEntry =>
            entry.kind === 'garden' ? { ...entry, visit: groups.get(entry.capture.id) } : entry;
        const leads = gardenGroups.map((group) => group.items[0]);
        if (gardenOnly) return leads.map((capture) => withGroup({ kind: 'garden', capture }));
        if (!leads.length) return birdEntries;
        return placeGardenCaptures(birdEntries, entryTime, leads, sortOrder === 'oldest' ? 'oldest' : 'newest').map(withGroup);
    });

    /** Every call the page shows: those in bands and those counted on their visits. */
    const heardShownCalls = $derived(
        entries.reduce((sum, entry) => sum + (entry.kind === 'band' ? entry.band.callCount : entry.kind === 'visit' ? entry.matchedCalls : 0), 0)
    );

    function entryKey(entry: ExplorerEntry): string {
        if (entry.kind === 'band') return `band:${entry.band.key}`;
        if (entry.kind === 'garden') return `garden:${entry.capture.id}`;
        return eventKey(entry.event);
    }

    // The search finds and opens anything, so on a desktop it heads the page rather than the
    // filters, and stays when they are hidden. A phone keeps it above the results in the rail.
    // Tailwind's lg, so the header and the rail switch at the same width as the layout.
    const wideExplorer = new MediaQuery('min-width: 1024px', false);
    // Heard calls belong to grouped bird visits; choosing captures is the owner's, and birds only.
    const heardToggleAvailable = $derived(audioHistoryAvailable && groupVisits && !selectionMode && !gardenOnly);
    const multiSelectAvailable = $derived(authStore.hasOwnerAccess && !gardenOnly);
    const pane = $derived(explorerPane({ loading, failed: error !== null, measured, entries: entries.length, filtered: hasActiveExplorerFilters }));
    const countMessage = $derived(explorerCountMessage(countUnit, totalCount, otherCount));
    /** Told once the list has been read and while nothing else is being read for its reader. */
    const liveNews = $derived(loading || error !== null || !measured ? 'none' : liveNotice(live));
    const showAwaitingCheck = $derived(pane.count === 'measured' && gardenAwaitingCheck > 0 && authStore.hasOwnerAccess);
    const showGardenOnPage = $derived(pane.count === 'measured' && gardenInTimeline && gardenItems !== null && shownGarden.length > 0);
    const showHeardOnPage = $derived(pane.count === 'measured' && heardActive && heardGroups !== null);
    /** A note beside the count can be shown to this reader, so a phone holds its line from the first paint. */
    const countNotesHeld = $derived(heardActive || gardenInTimeline || (gardenOnly && authStore.hasOwnerAccess));
    const gardenSettingsUnavailable = $derived(authStore.hasOwnerAccess && settingsGardenFallback === 'omitted');
    const showGardenLoadFailed = $derived(
        pane.state !== 'error' && pane.state !== 'first-load' && pane.state !== 'idle'
            && ((gardenInTimeline && gardenFailed) || gardenSettingsUnavailable)
    );
    const birdOnlyEmpty = $derived(isBirdOnlyEmptyState({
        hasOwnerAccess: authStore.hasOwnerAccess,
        settingsGardenFallback,
        gardenInTimeline,
        gardenFailed,
        lateGardenState: lateGarden?.state ?? null
    }));

</script>

<svelte:window onkeydown={handleTimelineKeydown} />

{#snippet explorerSearch()}
    <ExplorerSearch
        species={displaySpecies}
        cameras={cameraOptions.cameras}
        cameraCounts={cameraOptions.counts}
        counts={facetCounts}
        countsVisits={facetCountsVisits}
        shortcutEnabled={!selectedEvent && !video && !selectedGarden && !showBulkTagModal}
        historyNarrowings={authStore.isGuest ? detectionsStore.publicNarrowingEpoch : 0}
        onchoose={handleSearchChoice}
    />
{/snippet}

<!-- The page's own controls. A desktop holds them all in the header row. On a narrower screen the
     view switch sits beside the Filters button and the two used less often open with the filters,
     so three rows of buttons no longer stand between the title and the first photo. -->
{#snippet heardToggle()}
    {#if heardToggleAvailable}
        <button
            type="button"
            class="btn min-h-11 px-3 text-xs focus-visible:ring-2 focus-visible:ring-focus {explorerHeardStore.enabled
                ? 'border border-accent-line bg-accent-soft text-accent-ink'
                : 'btn-secondary'}"
            aria-pressed={explorerHeardStore.enabled}
            use:explanation={$_('events.heard.toggle_hint', { default: 'Show BirdNET-Go calls between the camera visits. Off until you turn it on; this device remembers the choice.' })}
            onclick={() => setHeard(!explorerHeardStore.enabled)}
            data-explorer-heard-toggle
        >
            <svg aria-hidden="true" class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                <path stroke-linecap="round" stroke-linejoin="round" d="M4 12v2m4-5v8m4-13v16m4-13v10m4-7v4" />
            </svg>
            {$_('events.heard.toggle', { default: 'Heard calls' })}
        </button>
    {/if}
{/snippet}

{#snippet viewSwitch()}
    <!-- The shared choose-one track: at the largest text size on a phone the two choices wrap
         inside it rather than off the screen. -->
    <Segmented
        value={explorerView}
        options={[{ value: 'cards', label: $_('settings.explorer_view.cards') }, { value: 'list', label: $_('settings.explorer_view.list') }]}
        onchange={(next) => explorerViewStore.set(next as 'cards' | 'list')}
        labelledBy="explorer-view-label"
        width="content"
        size="sm"
        optionAttribute="data-explorer-view-toggle"
    />
    <span id="explorer-view-label" class="sr-only">{$_('settings.explorer_view.label')}</span>
{/snippet}

{#snippet multiSelectToggle()}
    {#if multiSelectAvailable}
        <button
            type="button"
            class="btn min-h-11 px-3 py-2 text-xs {selectionMode
                ? 'border border-accent-line bg-accent-soft text-accent-ink'
                : 'btn-secondary'}"
            onclick={toggleSelectionMode}
        >
            <span>{selectionMode ? $_('common.cancel') : $_('common.multi_select', { default: 'Multi Select' })}</span>
        </button>
    {/if}
{/snippet}

<!-- The owner's way to add a photo or video of their own: it joins the history this page shows. Only
     the desktop header row holds it; narrower, that row has no other control, so it would be a row
     to itself, and the shell's header icon (or the phone menu) is one tap away. -->
{#snippet addObservation()}
    {#if authStore.showSettings}
        <AddObservationLink variant="labelled" {onNavigate} {onPrefetch} />
    {/if}
{/snippet}

{#snippet familyTree()}
    <FamilyTreeLink class="px-3 py-2 text-xs" {onNavigate} {onPrefetch} />
{/snippet}

{#snippet sheetControls()}
    <div class="flex flex-wrap items-center gap-2" data-explorer-sheet-controls>
        {@render heardToggle()}
        {@render multiSelectToggle()}
        {@render familyTree()}
    </div>
{/snippet}

<div class="space-y-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
        {#if wideExplorer.current}
            <div class="min-w-0 max-w-2xl flex-1 basis-80" data-explorer-header-search>{@render explorerSearch()}</div>
        {/if}
        <!-- The count arrives after the page is drawn and its length depends on what was found, so
             it has a line of its own: beside the controls, a long count wrapped them under the
             search and moved the whole page. It follows the search in reading order; a desktop
             shows it beneath the header row, a phone above the search.
             A count is stated only once measured; paging moves focus here so the new page is announced. -->
        <div class="relative basis-full lg:order-last lg:flex lg:items-center lg:gap-3" data-explorer-count-line>
            <div
                bind:this={countElement}
                class="w-fit max-w-full rounded-sm text-sm text-muted focus:outline-hidden focus-visible:ring-2 focus-visible:ring-focus"
                role="status"
                tabindex="-1"
                data-explorer-count={pane.count}
            >
                {#if pane.count === 'pending'}
                    <span class="sr-only">{$_('events.results_loading', { default: 'Loading results…' })}</span>
                    <span class="inline-block h-3 w-20 rounded-sm bg-line align-middle animate-pulse motion-reduce:animate-none" aria-hidden="true" data-loading-placeholder></span>
                {:else if pane.count === 'unavailable'}
                    <span class="font-semibold text-ink">{$_('events.count_unavailable', { default: 'Count unavailable' })}</span>
                {:else}
                <span class="font-semibold text-ink" data-explorer-count-figures>{gardenOnly
                    ? $_('garden.explorer.entry_total', { values: { count: totalCount, captures: gardenCaptureTotal }, default: '{count, plural, one {# Garden visit} other {# Garden visits}} · {captures, plural, one {# capture} other {# captures}}' })
                    : $_(countMessage.key, { values: countMessage.values, default: countMessage.fallback })}</span>
                {/if}
                <!-- On a phone the notes beside the count take a line of their own, held from the first
                     paint whenever this reader can be shown one: the longer count and a note no longer
                     share a phone's line, and a line that appeared with them would move the page. -->
                {#if countNotesHeld}
                    <span class="max-sm:block max-sm:min-h-lh" data-explorer-count-notes>
                        {#if showAwaitingCheck}
                            <span class="max-sm:hidden"><Separator /></span>
                            <span data-garden-awaiting-check>{$_('garden.explorer.awaiting_check', { values: { count: gardenAwaitingCheck }, default: '{count, plural, one {# camera capture waiting for the automatic check} other {# camera captures waiting for the automatic check}}' })}</span>
                        {/if}
                        <!-- Said only when there is one: "0 Garden visits on this page" read as a fault. -->
                        {#if showGardenOnPage}
                            <span class={showAwaitingCheck ? '' : 'max-sm:hidden'}><Separator /></span>
                            {$_('garden.explorer.count_on_page', { values: { count: shownGarden.length }, default: '{count, plural, one {# Garden visit on this page} other {# Garden visits on this page}}' })}
                        {/if}
                        {#if showHeardOnPage}
                            <span class={showAwaitingCheck || showGardenOnPage ? '' : 'max-sm:hidden'}><Separator /></span>
                            {$_('events.heard.count_on_page', { values: { count: heardShownCalls }, default: '{count} calls heard on this page' })}
                        {/if}
                    </span>
                {/if}
            </div>
            <!-- New captures belong on the first page; anything else is read again where the reader is. -->
            <ExplorerLiveNotice news={liveNews} firstPage={currentPage === 1} onshow={() => handlePageChange(liveNews === 'new' ? 1 : currentPage)} />
        </div>
        {#if wideExplorer.current}
            <div class="flex flex-wrap items-center gap-2" data-explorer-controls>
                {@render heardToggle()}
                <button
                    class="btn btn-secondary hidden min-h-11 px-3 py-2 text-xs lg:inline-flex"
                    aria-expanded={!explorerFiltersStore.collapsed}
                    aria-controls="explorer-filter-rail"
                    onclick={() => explorerFiltersStore.set(!explorerFiltersStore.collapsed)}
                    data-explorer-rail-toggle
                >
                    <svg
                        class="h-3.5 w-3.5 transition-transform duration-200 {explorerFiltersStore.collapsed ? '' : 'rotate-180'}"
                        viewBox="0 0 20 20"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="2"
                        aria-hidden="true"
                    >
                        <path d="M12 5 7 10l5 5" stroke-linecap="round" stroke-linejoin="round"></path>
                    </svg>
                    {explorerFiltersStore.collapsed
                        ? $_('events.filters.show_rail', { default: 'Show filters' })
                        : $_('events.filters.hide_rail', { default: 'Hide filters' })}
                </button>
                {@render viewSwitch()}
                {@render multiSelectToggle()}
                {@render familyTree()}
                {@render addObservation()}
            </div>
        {/if}
    </div>

    {#if authStore.hasOwnerAccess && selectionMode}
        <div class="card-base rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3 border border-accent-line bg-accent-soft">
            <div>
                <p class="text-sm font-semibold text-accent-ink">
                    {$_('common.multi_select', { default: 'Multi-Select' })}
                </p>
                <p class="text-xs text-accent-ink" role="status" data-explorer-selection-count>
                    {$_('events.selection_count', {
                        values: { count: selectedEventIds.length },
                        default: '{count, plural, =0 {No captures selected} one {# capture selected} other {# captures selected}}'
                    })}
                </p>
            </div>
            <div class="flex flex-wrap items-center gap-2">
                <button
                    type="button"
                    class="btn btn-ghost px-3 py-2 text-xs"
                    onclick={() => selectedEventIds = []}
                    disabled={selectedEventIds.length === 0}
                >
                    {$_('common.clear', { default: 'Clear' })}
                </button>
                <button
                    type="button"
                    class="btn btn-primary px-3 py-2 text-xs"
                    onclick={handleBulkReclassify}
                    disabled={selectedEventIds.length === 0 || bulkReclassifying || bulkDeleting}
                >
                    {bulkReclassifying ? $_('common.working', { default: 'Working…' }) : $_('actions.reclassify_selected', { default: 'Reclassify selected' })}
                </button>
                <button
                    type="button"
                    class="btn btn-secondary px-3 py-2 text-xs"
                    onclick={() => showBulkTagModal = true}
                    disabled={selectedEventIds.length === 0 || bulkDeleting || bulkReclassifying}
                >
                    {$_('actions.manual_tag')}
                </button>
                <button
                    type="button"
                    class="btn btn-danger px-3 py-2 text-xs"
                    onclick={handleBulkDelete}
                    disabled={selectedEventIds.length === 0 || bulkDeleting || bulkReclassifying}
                >
                    {bulkDeleting ? $_('common.working', { default: 'Working…' }) : $_('actions.delete_selected', { default: 'Delete selected' })}
                </button>
                <!-- The way out is on the bar itself: on a phone the switch that started this is behind Filters. -->
                <button type="button" class="btn btn-ghost px-3 py-2 text-xs" onclick={toggleSelectionMode} disabled={bulkDeleting || bulkReclassifying} data-explorer-selection-done>
                    {$_('events.selection_done', { default: 'Done' })}
                </button>
            </div>
        </div>
    {/if}

    <div
        class="grid gap-4 lg:items-start lg:gap-6 {explorerFiltersStore.collapsed
            ? ''
            : 'lg:grid-cols-[16rem_minmax(0,1fr)]'}"
        data-explorer-layout
    >
        <div id="explorer-filter-rail" class={explorerFiltersStore.collapsed ? '' : 'lg:sticky lg:top-4'}>
        <ExplorerFilters
            collapsed={explorerFiltersStore.collapsed}
            oncollapsechange={(next) => explorerFiltersStore.set(next)}
            species={displaySpecies}
            cameras={cameraOptions.cameras}
            cameraCounts={cameraOptions.counts}
            filters={eventFilters}
            {datePreset}
            {speciesFilter}
            {taxonLabel}
            {cameraFilter}
            {favoritesOnly}
            {audioConfirmedOnly}
            {multipleSpeciesOnly}
            {ownerConfirmedOnly}
            {groupVisits}
            groupingLocked={selectionMode}
            {showHidden}
            {hiddenCount}
            {customStartDate}
            {customEndDate}
            historyDays={authStore.hasOwnerAccess ? (settingsStore.settings?.retention_days ?? null) : null}
            canSeeHidden={authStore.hasOwnerAccess}
            refreshing={refreshingFilterOptions}
            counts={facetCounts}
            countsVisits={facetCountsVisits}
            {gardenAvailable}
            gardenReviewAvailable={authStore.hasOwnerAccess}
            {subjects}
            {gardenReview}
            onchange={(next) => {
                if (next.subjects !== undefined) {
                    setSubjects(next.subjects);
                    // A group with no visitors in the new view would only show an empty page.
                    if (taxonFilter !== null && taxonChoice?.id === taxonFilter && !taxonAppliesTo(taxonChoice, next.subjects)) {
                        taxonFilter = null;
                        toastStore.info($_('events.search.taxon_dropped', { default: 'The group filter was removed because it has no visitors in this view.' }));
                    }
                }
                if (next.gardenReview !== undefined) gardenReview = next.gardenReview;
                gardenUndo = null;
                if (next.datePreset !== undefined) datePreset = next.datePreset;
                if (next.speciesFilter !== undefined) {
                    speciesFilter = next.speciesFilter;
                    // A species and a group of species are one choice: picking one replaces the other.
                    if (next.speciesFilter) taxonFilter = null;
                }
                if (next.taxonFilter !== undefined) taxonFilter = next.taxonFilter;
                if (next.cameraFilter !== undefined) cameraFilter = next.cameraFilter;
                if (next.favoritesOnly !== undefined) favoritesOnly = next.favoritesOnly;
                if (next.audioConfirmedOnly !== undefined) audioConfirmedOnly = next.audioConfirmedOnly;
                if (next.multipleSpeciesOnly !== undefined) multipleSpeciesOnly = next.multipleSpeciesOnly;
                if (next.ownerConfirmedOnly !== undefined) ownerConfirmedChosen = next.ownerConfirmedOnly;
                if (next.groupVisits !== undefined) groupVisits = next.groupVisits;
                if (next.showHidden !== undefined) showHidden = next.showHidden;
                if (next.customStartDate !== undefined) customStartDate = next.customStartDate;
                if (next.customEndDate !== undefined) customEndDate = next.customEndDate;
                if (next.datePreset !== undefined || next.customStartDate !== undefined || next.customEndDate !== undefined) {
                    rememberDates();
                }
                if (next.groupVisits !== undefined) saveExplorerGrouping(next.groupVisits);
                currentPage = 1;
                loadEvents();
            }}
            onclear={() => {
                if (gardenAvailable) setSubjects('all');
                gardenReview = 'reviewable';
                gardenUndo = null;
                datePreset = 'all';
                speciesFilter = '';
                taxonFilter = null;
                cameraFilter = '';
                favoritesOnly = false;
                audioConfirmedOnly = false;
                multipleSpeciesOnly = false;
                ownerConfirmedChosen = false;
                showHidden = false;
                customStartDate = '';
                customEndDate = '';
                rememberDates();
                currentPage = 1;
                loadEvents();
            }}
            onrefresh={() => refreshEventMetadata(true)}
            search={wideExplorer.current ? undefined : explorerSearch}
            beside={wideExplorer.current ? undefined : viewSwitch}
            controls={wideExplorer.current || !(heardToggleAvailable || multiSelectAvailable) ? undefined : sheetControls}
        />
        </div>

        <div class="min-w-0">



        {#if error && (pane.state === 'error' || pane.state === 'results')}
            <!-- With nothing to show the failure takes the pane; earlier results stay, dimmed, beneath it. -->
            <div
                role="alert"
                class="flex rounded-2xl border border-status-fail-line bg-status-fail-soft
                    {pane.state === 'error' ? 'flex-col items-center px-6 py-10 text-center' : 'mb-4 flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3'}"
                data-explorer-error={pane.state}
            >
                <span class="flex min-w-0 items-start gap-2 text-sm font-semibold text-status-fail {pane.state === 'error' ? 'flex-col items-center' : 'flex-1'}">
                    <svg class="{pane.state === 'error' ? 'h-8 w-8' : 'mt-0.5 h-4 w-4'} shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M12 8v4m0 4h.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z" />
                    </svg>
                    <span>{error}</span>
                </span>
                <button type="button" class="btn btn-secondary min-h-11 px-4 {pane.state === 'error' ? 'mt-4' : ''}" onclick={() => void loadEvents()} data-explorer-retry>
                    {$_('events.try_again', { default: 'Try again' })}
                </button>
            </div>
        {/if}

        <!-- The first read's placeholders and the results that replace them are separate panes: what
             was drawn while loading is taken away whole, so a day strip or a notice arriving above
             the results moves nothing that was already on screen. -->
        {#key pane.state === 'first-load'}
        <!-- With one day on the page the strip would only repeat the count above it, so it is left out. -->
        {#if pane.state === 'results' && timelineBuckets.length > 1}
            <section data-events-timeline class="pb-4 pt-1 transition-opacity motion-reduce:transition-none {pane.stale ? 'opacity-60' : ''}">
                <!--
                    These chips group the loaded page, and clicking one narrows to that
                    day within the page. The heading beside them counts the whole filter,
                    so without this the two numbers look like the same measurement
                    disagreeing with itself.
                -->
                <p
                    id="events-timeline-scope"
                    data-events-timeline-scope
                    class="mb-2 text-2xs font-semibold text-muted"
                >
                    {$_('events.timeline_scope', { default: 'Days on this page' })}
                </p>
                <!-- One scrolling row on a phone, so a long page of days does not push the visits down. -->
                <div class="flex items-center gap-2 overflow-x-auto overscroll-x-contain scrollbar-none sm:flex-wrap sm:overflow-visible [&::-webkit-scrollbar]:hidden" role="group" aria-labelledby="events-timeline-scope">
                    {#snippet dayChip(key: string, label: string, count: number)}
                        {@const chosen = selectedTimelineBucket === key}
                        <!-- The name and its count as plain text: one outline per choice, nothing drawn inside it. -->
                        <button
                            type="button"
                            class="inline-flex min-h-11 shrink-0 items-center gap-2 rounded-full border px-3 py-2 text-xs font-semibold transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus
                                {chosen
                                    ? 'bg-accent-soft border-accent-line text-accent-ink shadow-xs'
                                    : 'bg-surface border-line text-ink hover:bg-surface-raised'}"
                            onclick={() => selectedTimelineBucket = key}
                            aria-pressed={chosen}
                            data-events-timeline-day={key}
                        >
                            <span>{label}</span>
                            <span class="font-normal tabular-nums">{count}</span>
                        </button>
                    {/snippet}
                    {@render dayChip('all', $_('common.all', { default: 'All' }), events.length + ((gardenOnly || gardenInTimeline) ? (gardenItems?.length ?? 0) : 0))}
                    {#each timelineBuckets as bucket (bucket.key)}
                        {@render dayChip(bucket.key, bucket.label, bucket.count)}
                    {/each}
                </div>
            </section>
        {/if}

        {#if heardBlocker}
            <p class="mb-4 flex items-start gap-2 rounded-xl border border-line-soft bg-surface px-3 py-2.5 text-sm text-muted" role="status" data-explorer-heard-notice>
                <svg class="mt-0.5 h-4 w-4 shrink-0 text-accent-ink" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M12 8v4m0 4h.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z" /></svg>
                <span>{heardBlocker}</span>
            </p>
        {:else if heardActive && heardFailed}
            <p class="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-line-soft bg-surface px-3 py-2 text-sm text-muted" role="alert" data-explorer-heard-notice>
                {$_('events.heard.load_failed', { default: 'Could not load the heard calls. The visits are unaffected.' })}
                <button type="button" class="btn btn-secondary min-h-11 px-3 text-xs" onclick={() => void loadHeard()}>{$_('common.retry', { default: 'Retry' })}</button>
            </p>
        {:else if heardActive && heardGroups !== null && heardGroups.length === 0 && pageVisits.length > 0}
            <!-- Nothing stored is not the same as nothing heard: BirdNET-Go may have been offline. -->
            <p class="mb-4 rounded-xl border border-line-soft bg-surface px-3 py-2.5 text-sm text-muted" role="status" data-explorer-heard-notice>
                {$_('events.heard.none_stored', { values: { place: settingsPartPlace('birdnet', $_) }, default: 'No BirdNET-Go calls are stored for the time these visits cover. If calls were expected, check BirdNET-Go’s connection in {place}.' })}
            </p>
        {:else if heardActive && heardTruncated}
            <p class="mb-4 rounded-xl border border-line-soft bg-surface px-3 py-2.5 text-sm text-muted" role="status" data-explorer-heard-notice>
                {$_('events.heard.truncated', { default: 'This page spans more calls than can be shown at once, so the oldest calls are left out. Narrow the dates to see them.' })}
            </p>
        {/if}

        {#if gardenNoticeText}
            <p class="mb-4 flex items-start gap-2 rounded-xl border border-line-soft bg-surface px-3 py-2.5 text-sm text-muted" role="status" data-explorer-garden-notice>
                <svg class="mt-0.5 h-4 w-4 shrink-0 text-accent-ink" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M12 8v4m0 4h.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z" /></svg>
                <span>{gardenNoticeText}</span>
            </p>
        {/if}
        {#if gardenRequested && authStore.hasOwnerAccess && settingsStore.settings?.beta_garden_animals === false}
            <div class="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-line-soft bg-surface px-3 py-2.5 text-sm text-muted" role="status" data-garden-beta-off>
                <span class="min-w-0 flex-1">{$_('garden.beta_off_desc', { default: 'Garden animals is a beta feature. Turn it on in Settings, Beta features, to collect and review non-bird visitors. Saved captures are kept while it is off.' })}</span>
                <a href={toAppPath('/settings/beta')} class="btn btn-secondary inline-flex min-h-11 items-center px-3 text-xs">{$_('garden.beta_off_action', { default: 'Open Beta features' })}</a>
            </div>
        {/if}
        {#if gardenUndo}
            <div class="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-line-soft bg-surface px-3 py-2 text-sm text-muted" role="status" data-explorer-garden-undo>
                <span class="min-w-0 flex-1">
                    {$_('garden.batch_dismissed', { default: '{count, plural, one {# photo dismissed.} other {# photos dismissed.}}', values: { count: gardenUndo.ids.length } })}
                    {#if gardenUndo.skipped > 0}{' '}{$_('garden.batch_skipped', { default: '{count, plural, one {# photo was unchanged because its review or availability changed.} other {# photos were unchanged because their review or availability changed.}}', values: { count: gardenUndo.skipped } })}{/if}
                    {' '}{gardenUndo.returnToReview
                        ? $_('garden.visit_return_help', { default: 'Returning photos to Needs your call does not reconfirm presence or the species name. Dismissed photos may make room for new captures.' })
                        : $_('garden.batch_undo_help', { default: 'Undo is available while photos remain. Dismissed photos may make room for new captures.' })}
                </span>
                <button type="button" class="btn btn-secondary min-h-11 whitespace-normal px-3 text-xs" onclick={undoGardenGroup}>{gardenUndo.returnToReview
                    ? $_('garden.visit_return', { default: 'Return captures to Needs your call' })
                    : $_('garden.batch_undo', { default: 'Undo group dismissal' })}</button>
            </div>
        {/if}
        {#if lateGarden && gardenInTimeline}
            <!-- One height in every state, so the read finishing moves nothing beneath it. -->
            <div class="mb-4 flex h-16 items-center gap-x-3 rounded-xl border border-line-soft bg-surface px-3 text-sm text-muted" role="status" data-explorer-garden-late={lateGarden.state}>
                <span class="line-clamp-2 min-w-0 flex-1">
                    {#if lateGarden.state === 'reading'}
                        {$_('garden.explorer.late_reading', { default: 'Reading Garden captures…' })}
                    {:else if lateGarden.state === 'ready'}
                        {$_('garden.explorer.late_ready', { values: { count: lateGarden.count }, default: '{count, plural, one {# Garden capture on this page was read after the visits.} other {# Garden captures on this page were read after the visits.}}' })}
                    {:else if lateGarden.state === 'failed'}
                        {$_('garden.explorer.load_failed', { default: 'Could not load the Garden captures. The visits are unaffected.' })}
                    {:else}
                        {$_('garden.explorer.late_none', { default: 'No Garden captures on this page.' })}
                    {/if}
                </span>
                {#if lateGarden.state === 'ready'}
                    <button type="button" class="btn btn-secondary min-h-11 shrink-0 px-3 text-xs" onclick={showLateGarden}>{$_('garden.explorer.late_show', { default: 'Show Garden captures' })}</button>
                {:else if lateGarden.state === 'failed'}
                    <button type="button" class="btn btn-secondary min-h-11 shrink-0 px-3 text-xs" onclick={() => void retryLateGarden()}>{$_('common.retry', { default: 'Retry' })}</button>
                {/if}
            </div>
        {/if}
        {#if showGardenLoadFailed}
            <p
                class="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-line-soft bg-surface px-3 py-2 text-sm text-muted"
                role="alert"
                data-explorer-garden-notice={gardenSettingsUnavailable ? 'settings-unavailable' : 'load-failed'}
            >
                {$_('garden.explorer.load_failed', { default: 'Could not load the Garden captures. The visits are unaffected.' })}
                <button
                    type="button"
                    class="btn btn-secondary min-h-11 px-3 text-xs"
                    onclick={() => void (gardenSettingsUnavailable ? retryGardenWithSettings() : loadGarden())}
                >{$_('common.retry', { default: 'Retry' })}</button>
            </p>
        {:else if gardenInTimeline && gardenItems !== null && gardenTotal > gardenItems.length}
            <p class="mb-4 rounded-xl border border-line-soft bg-surface px-3 py-2.5 text-sm text-muted" role="status" data-explorer-garden-notice>
                {$_('garden.explorer.truncated', { values: { shown: gardenItems.length, total: gardenTotal }, default: 'This page spans {total} Garden visits; {shown} are shown. Choose Garden animals to page through them all.' })}
            </p>
        {/if}

        <div
            class="transition-opacity motion-reduce:transition-none {pane.stale ? 'opacity-60' : ''}"
            aria-busy={loading}
            data-explorer-results={pane.state}
            data-explorer-stale={pane.stale}
        >
        {#if pane.state === 'error' || pane.state === 'idle'}
            <!-- The failure is stated above; with no read asked for, nothing is claimed. -->
        {:else if pane.state === 'empty' && gardenOnly && authStore.hasOwnerAccess && gardenCameraCount === 0}
            <div class="border-y border-dashed border-line py-12 text-center" data-explorer-garden-empty>
                <h2 class="text-lg font-semibold text-strong">{$_('garden.explorer.no_cameras_title', { default: 'No camera has Garden animals turned on' })}</h2>
                <p class="mt-2 text-sm text-muted">{$_('garden.explorer.no_cameras_desc', { default: 'Turn Garden animals on for a camera, and its confirmed animals and the captures that need your call appear here.' })}</p>
                <a href={toAppPath('/settings/beta')} class="btn btn-secondary mt-4 inline-flex min-h-11 items-center px-4">{$_('garden.open_settings', { default: 'Garden settings' })}</a>
            </div>
        {:else if pane.state === 'empty' && gardenOnly}
            <div class="border-y border-dashed border-line py-12 text-center" data-explorer-garden-empty>
                <h2 class="text-lg font-semibold text-strong">
                    {gardenReview === 'pending'
                        ? $_('garden.explorer.empty_pending', { default: 'No Garden captures need your call' })
                        : gardenReview === 'confirmed'
                          ? $_('garden.explorer.empty_confirmed', { default: 'No confirmed animals yet' })
                          : gardenReview === 'dismissed'
                            ? $_('garden.explorer.empty_dismissed', { default: 'No dismissed Garden captures' })
                            : $_('garden.explorer.empty_title', { default: 'No Garden captures yet' })}
                </h2>
                {#if gardenAwaitingCheck > 0 && authStore.hasOwnerAccess}
                    <p class="mt-2 text-sm text-muted" data-garden-awaiting-check-empty>
                        {$_('garden.explorer.awaiting_check_empty', { values: { count: gardenAwaitingCheck }, default: '{count, plural, one {# camera capture is waiting for the automatic check.} other {# camera captures are waiting for the automatic check.}} Animals it names go to Confirmed animals, photos without one go to Dismissed, and any it cannot decide appear here.' })}
                    </p>
                {/if}
                <p class="mt-2 text-sm text-muted">{authStore.hasOwnerAccess
                    ? $_('garden.explorer.empty_desc', { default: 'Confirmed animals and captures that need your call appear here. Dismissed captures are under Garden status, Dismissed.' })
                    : $_('garden.explorer.empty_guest_desc', { default: 'Animals confirmed on the Garden cameras appear here.' })}</p>
            </div>
        {:else if pane.state === 'empty' || pane.state === 'empty-filtered'}
            <div class="border-y border-dashed border-line py-12 text-center" data-explorer-empty={pane.state}>
                <svg class="mx-auto mb-4 h-10 w-10 text-accent-ink" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M16 7h.01M3.5 18H12a8 8 0 0 0 8-8V7a4 4 0 0 0-7.3-2.3L2 20" />
                    <path stroke-linecap="round" stroke-linejoin="round" d="m20 7 2 .5-2 .5M10 18v3m4-3.25V21M7 18a6 6 0 0 0 3.8-10.6" />
                </svg>
                {#if pane.state === 'empty-filtered'}
                    <!-- An empty page under active filters is a statement about the
                         filters, never about the feeder (#301): saying "no events
                         yet" here told an owner their history was gone. A failed read
                         is neither; explorerPane() keeps it out of both empty states. -->
                    <h2 class="text-lg font-semibold text-strong">{birdOnlyEmpty
                        ? $_('events.empty_filtered_birds_title', { default: 'No bird visits match these filters' })
                        : $_('events.empty_filtered_title', { default: 'No visits match these filters' })}</h2>
                    <p class="text-sm text-muted mt-2">{$_('events.empty_filtered_desc', { default: 'Your history is still here. Widen the date range or remove a filter to see it.' })}</p>
                    <button
                        type="button"
                        class="btn btn-secondary mt-4 min-h-11 px-4"
                        onclick={() => {
                            datePreset = 'all';
                            speciesFilter = '';
                            taxonFilter = null;
                            cameraFilter = '';
                            favoritesOnly = false;
                            audioConfirmedOnly = false;
                            multipleSpeciesOnly = false;
                            ownerConfirmedChosen = false;
                            showHidden = false;
                            customStartDate = '';
                            customEndDate = '';
                            rememberDates();
                            selectedTimelineBucket = 'all';
                            currentPage = 1;
                            loadEvents();
                        }}
                    >
                        {$_('events.empty_filtered_clear', { default: 'Clear all filters' })}
                    </button>
                {:else}
                    <h2 class="text-lg font-semibold text-strong">{birdOnlyEmpty
                        ? $_('events.empty_birds_title', { default: 'No bird visits yet' })
                        : $_('events.empty_title')}</h2>
                    <p class="text-sm text-muted mt-2">{$_('events.empty_desc')}</p>
                {/if}
            </div>
        {:else if explorerView === 'list'}
            <!-- Visits are divided from each other; inside one, only its captures footer is. -->
            <!-- The list takes the page's width like every other surface (#663); a capped column left
                 half of a large display empty beside it. -->
            <div class="divide-y divide-line-soft overflow-hidden rounded-2xl border border-line-soft bg-surface" data-explorer-list>
                {#if pane.state === 'first-load'}
                    <ExplorerPlaceholders view="list" />
                {/if}
                {#each entries as entry (entryKey(entry))}
                    {#if entry.kind === 'band'}
                        <HeardBandRow band={entry.band} />
                    {:else if entry.kind === 'garden'}
                        <GardenExplorerRow capture={entry.capture} visit={entry.visit} scope={gardenCaptureScope()} onplay={playGardenClip} onopen={(capture) => openGardenCapture(capture)} oncapture={(capture, index) => openGardenCapture(capture, entry.visit, index)} />
                    {:else}
                        {@const event = entry.event}
                        {@const visit = entry.visit}
                        {@const departed = live.left.has(event.frigate_event)}
                        <div class="relative" data-explorer-visit={visit?.visit_id}>
                        <div class="*:data-detection-row:border-b-0 {departed ? 'invisible' : ''}" inert={departed}>
                        <DetectionRow
                            detection={event}
                            onclick={() => openCaptureOfVisit(event, visit)}
                            onPlay={() => playClip(event)}
                            selectionMode={selectionMode}
                            selected={selectedEventIds.includes(event.frigate_event)}
                            ownerConfirmation={ownerConfirmationScope(event, visit, unconfirmedSinceVisitRead.has(event.frigate_event))}
                            companions={visitCompanionSpecies(visit)}
                            matchedCalls={entry.matchedCalls}
                            onopenCapture={(capture) => openCaptureOfVisit(capture, visit)}
                            hideProgress={selectedEvent?.frigate_event === event.frigate_event}
                        />
                        {#if visit}<VisitCaptures {visit} window={captureWindow} onselect={(capture) => openCaptureOfVisit(capture, visit)} onplay={playClip} />{/if}
                        </div>
                        {#if departed}<DepartedRecord row waiting={waitsForOwner(event)} />{/if}
                        </div>
                    {/if}
                {/each}
            </div>
        {:else}
            <!-- A minimum card width keeps the overlay row's one-line guarantee
                 structural: fixed column counts measured 141-227px cards beside
                 the open sidebar and filter rail, clipping the play button. -->
            <!-- Capture panels float above the grid; every card keeps its place. -->
            <!-- min() lets one card fill a phone narrower than the minimum, as at 320px with the largest text. -->
            <div class="grid grid-cols-[repeat(auto-fill,minmax(min(16rem,100%),1fr))] gap-4" data-explorer-grid>
                {#if pane.state === 'first-load'}
                    <ExplorerPlaceholders view="cards" />
                {/if}
                {#each entries as entry, index (entryKey(entry))}
                    {#if entry.kind === 'band'}
                        <div class="min-w-0"><HeardBandCard band={entry.band} /></div>
                    {:else if entry.kind === 'garden'}
                        <div class="min-w-0"><GardenExplorerCard capture={entry.capture} visit={entry.visit} scope={gardenCaptureScope()} onplay={playGardenClip} onopen={(capture) => openGardenCapture(capture)} oncapture={(capture, index) => openGardenCapture(capture, entry.visit, index)} /></div>
                    {:else}
                    {@const event = entry.event}
                    {@const visit = entry.visit}
                    <!-- The card is the one outline; a visit's captures sit inside it, not in a second box. -->
                    {@const departed = live.left.has(event.frigate_event)}
                    <div class="relative min-w-0" data-explorer-visit={visit?.visit_id}>
                    {#snippet captures()}
                        {#if visit}<VisitCaptures floating {visit} window={captureWindow} onselect={(capture) => openCaptureOfVisit(capture, visit)} onplay={playClip} />{/if}
                    {/snippet}
                    <div class="h-full {departed ? 'invisible' : ''}" inert={departed}>
                    <DetectionCard
                        detection={event}
                        {index}
                        onclick={() => openCaptureOfVisit(event, visit)}
                        onPlay={() => playClip(event)}
                        onFetchFullVisit={recordingClipFetchEnabled ? () => fetchFullVisitAndReport(event.frigate_event) : undefined}
                        fullVisitAvailable={fullVisitAvailability[event.frigate_event] === 'available'}
                        fullVisitFetched={fullVisitFetchState[event.frigate_event] === 'ready'}
                        fullVisitFetchState={fullVisitFetchState[event.frigate_event] ?? 'idle'}
                        hideProgress={selectedEvent?.frigate_event === event.frigate_event}
                        selectionMode={selectionMode}
                        selected={selectedEventIds.includes(event.frigate_event)}
                        footer={visit && hasCaptureFooter(visit) ? captures : undefined}
                        ownerConfirmation={ownerConfirmationScope(event, visit, unconfirmedSinceVisitRead.has(event.frigate_event))}
                        companions={visitCompanionSpecies(visit)}
                        onopenCapture={(capture) => openCaptureOfVisit(capture, visit)}
                        matchedCalls={entry.matchedCalls}
                    />
                    </div>
                    {#if departed}<DepartedRecord waiting={waitsForOwner(event)} />{/if}
                    </div>
                    {/if}
                {/each}
            </div>
        {/if}
        </div>
        {/key}

        <!-- An emptied later page keeps its way back. -->
        {#if pane.state === 'results' || ((pane.state === 'empty' || pane.state === 'empty-filtered') && totalCount > 0)}
            <Pagination
                {currentPage}
                {totalPages}
                totalItems={totalCount}
                itemsPerPage={effectivePageSize}
                showPageSize={effectivePageSize === pageSize}
                onPageChange={handlePageChange}
                onPageSizeChange={handlePageSizeChange}
            />
        {/if}
        </div>
    </div>
</div>

<RecordDialogs
    bind:record={selectedEvent}
    bind:video
    bind:visit={openedVisit}
    onViewSpecies={(species: string, scientificName?: string | null) => {
        selectedSpecies = species;
        selectedScientificName = scientificName ?? null;
    }}
    onNavigate={selectedEvent ? leaveRecord('event', selectedEvent.frigate_event) : undefined}
    onDeleteSuccess={async (deletedEventId: string, detectionTime?: string) => {
        events = events.filter((event) => event.frigate_event !== deletedEventId);
        detectionsStore.removeDetection(deletedEventId, detectionTime);
        selectedEvent = null;
        await refreshCurrentEventsPage();
    }}
    onHideSuccess={async (hiddenEventId: string, detectionTime: string | undefined, isHidden: boolean) => {
        if (isHidden) {
            if (showHidden) {
                events = events.map((event) => event.frigate_event === hiddenEventId ? { ...event, is_hidden: true } : event);
            } else {
                events = events.filter((event) => event.frigate_event !== hiddenEventId);
                detectionsStore.removeDetection(hiddenEventId, detectionTime);
            }
            hiddenCount++;
        } else {
            // In the hidden-only view an unhidden row no longer qualifies.
            events = showHidden
                ? events.filter((event) => event.frigate_event !== hiddenEventId)
                : events.map((event) => event.frigate_event === hiddenEventId ? { ...event, is_hidden: false } : event);
            hiddenCount = Math.max(0, hiddenCount - 1);
        }
        selectedEvent = null;
        await refreshCurrentEventsPage();
    }}
/>
{#if selectedGarden && gardenAvailable}
    <LazyModal loader={loadGardenCaptureModal} onclose={closeGardenRecord}>
        {#snippet children(GardenCaptureModal)}
            {#if selectedGarden}
                <GardenCaptureModal
                    capture={selectedGarden}
                    group={selectedGardenVisit?.items ?? [selectedGarden]}
                    groupKind={selectedGardenVisit?.kind ?? 'visit'}
                    groupTotal={selectedGardenVisit?.captureCount ?? 1}
                    groupOffset={gardenGroupOffset}
                    groupLoading={gardenGroupLoading}
                    groupError={gardenGroupError}
                    onpage={(index) => void readerGardenReads.track(loadGardenCapturePage(index))}
                    onclose={closeGardenRecord}
                    onchanged={gardenChanged}
                    onselect={(capture) => (selectedGarden = capture)}
                    ongroupdismissed={gardenGroupDismissed}
                    onplay={(capture, title) => { closeGardenRecord(); playGardenClip(capture, title); }}
                    onNavigate={leaveRecord(GARDEN_CAPTURE_PARAM, selectedGarden.id)}
                />
            {/if}
        {/snippet}
    </LazyModal>
{/if}
{#if selectedSpecies}
    <LazyModal loader={loadSpeciesDetailModal} onclose={() => { selectedSpecies = null; selectedScientificName = null; }}>
        {#snippet children(SpeciesDetailModal)}
            {#if selectedSpecies}
                <SpeciesDetailModal
                    speciesName={selectedSpecies}
                    scientificName={selectedScientificName}
                    onNavigate={onNavigate ? (path) => {
                        onNavigate(path);
                        if (!path.startsWith('/events')) return;
                        openAddress();
                        void loadEvents();
                    } : undefined}
                    onclose={() => { selectedSpecies = null; selectedScientificName = null; }}
                />
            {/if}
        {/snippet}
    </LazyModal>
{/if}
{#if authStore.hasOwnerAccess && showBulkTagModal}
    <div
        class="fixed inset-0 z-50 flex items-center justify-center bg-media/60 backdrop-blur-xs p-4"
        onclick={(e) => {
            if (e.target === e.currentTarget && !bulkTagging) {
                showBulkTagModal = false;
            }
        }}
        onkeydown={(e) => {
            if ((e.key === 'Escape' || e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget && !bulkTagging) {
                e.preventDefault();
                showBulkTagModal = false;
            }
        }}
        role="button"
        tabindex="0"
    >
        <div class="w-full max-w-md mx-2 bg-surface rounded-2xl shadow-2xl border border-line overflow-hidden" aria-busy={bulkTagging}>
            <div class="px-5 py-4 border-b border-line-soft flex items-center justify-between">
                <div>
                    <h2 class="text-sm font-semibold text-strong">
                        {$_('actions.manual_tag')}
                    </h2>
                    <p class="mt-1 text-xs text-muted">
                        {$_('events.selection_count', {
                            values: { count: selectedEventIds.length },
                            default: '{count, plural, =0 {No captures selected} one {# capture selected} other {# captures selected}}'
                        })}
                    </p>
                </div>
                <button
                    type="button"
                    onclick={() => showBulkTagModal = false}
                    disabled={bulkTagging}
                    class="text-xs font-bold text-muted hover:text-ink"
                >
                    {$_('common.cancel')}
                </button>
            </div>
            <div class="p-4 border-b border-line-soft bg-surface-raised">
                <input
                    type="text"
                    bind:value={bulkTagSearchQuery}
                    disabled={bulkTagging}
                    placeholder={$_('detection.tagging.search_placeholder')}
                    class="w-full px-4 py-2 text-sm rounded-xl input-base"
                />
            </div>
            <div class="max-h-72 overflow-y-auto overscroll-contain p-1" role="group" aria-labelledby="bulk-tag-species-choices">
                <p id="bulk-tag-species-choices" class="px-4 pb-1 pt-2 text-2xs font-semibold text-muted">
                    {speciesPickerHeading(bulkTagSearchTyped, $_)}
                </p>
                {#each bulkSearchResults as result}
                    {@const names = speciesPickerNames(result)}
                    {@const isPending = bulkTagging && bulkTagPendingId === result.id}
                    <button
                        type="button"
                        onclick={() => applyBulkManualTag(result)}
                        disabled={bulkTagging}
                        class="w-full px-4 py-2.5 text-left text-sm font-medium rounded-lg transition-all touch-manipulation hover:bg-accent-soft hover:text-accent-ink disabled:opacity-60 disabled:cursor-wait text-muted"
                    >
                        <span class="block text-sm leading-tight">
                            {names.primary}
                            {#if isPending}
                                <span class="ml-2 inline-flex items-center gap-1 text-3xs font-semibold text-accent-ink">
                                    <span class="inline-block h-2 w-2 rounded-full border border-current border-t-transparent animate-spin"></span>
                                    {$_('common.saving')}
                                </span>
                            {/if}
                        </span>
                        {#if names.secondary}
                            <span class="block text-2xs text-muted italic">{names.secondary}</span>
                        {/if}
                    </button>
                {/each}
                {#if bulkSearchResults.length === 0}
                    <p class="px-4 py-6 text-sm text-muted italic text-center">
                        {#if bulkTagSearchTyped}
                            {bulkSearching ? $_('common.loading') : $_('detection.tagging.no_results')}
                        {:else}
                            {feederSpeciesEmptyNote({ loading: bulkSearching, failed: bulkFeederSpeciesFailed, recordedCount: 0 }, $_)}
                        {/if}
                    </p>
                {/if}
            </div>
        </div>
    </div>
{/if}
