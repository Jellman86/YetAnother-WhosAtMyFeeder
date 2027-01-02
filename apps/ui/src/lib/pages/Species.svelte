<script lang="ts">
    import { accessibilityApplied, prefersReducedMotion } from '../stores/accessibility_applied.svelte';
    import Separator from '../components/Separator.svelte';
    import Segmented from '../components/ui/Segmented.svelte';
    import FamilyTreeLink from '../components/family-tree/FamilyTreeLink.svelte';
    import Disclosure from '../components/ui/Disclosure.svelte';
    import ChartFigure from '../components/ui/ChartFigure.svelte';
    import DailyTotalsNote from '../components/DailyTotalsNote.svelte';
    import RecordRefillDialog from '../components/RecordRefillDialog.svelte';
    import { ApiRequestError } from '../api/core';
    import { deleteRefill, type FeederRefillRecorded, type TimelineRefill } from '../api/refills';
    import { nextBucketStart, placeRefills, refillAge, refillsPerBucket, type TimelineBucket } from '../leaderboard/refills';
    import { confirmDialog } from '../stores/confirm_dialog.svelte';
    import { bucketPrecipitation, chartTable, shareTable, type ChartSeries } from '../utils/chart-table';
    import CaptureWall from '../components/CaptureWall.svelte';
    import SpeciesChecks from '../components/SpeciesChecks.svelte';
    import SpeciesCheckSheet from '../components/SpeciesCheckSheet.svelte';
    import { buildShowcaseRows, RANKING_PORTRAITS } from '../leaderboard/showcase';
    import { DomesticBirdOffers } from '../utils/domestic-bird-offers.svelte';
    import { wallTiles } from '../leaderboard/wall';
    import { distinctSeriesLabels, type SeriesName } from '../utils/distinct-series-labels';
    import { onDestroy, tick, untrack } from 'svelte';
    import {
        analyzeLeaderboardGraph,
        fetchDetectionsActivityHeatmapSpan,
        fetchEvents,
        type Detection,
        fetchDetectionsTimelineSpan,
        fetchLeaderboardAnalysis,
        fetchLeaderboardPortraits,
        getReelImageUrl,
        fetchLeaderboardSpecies,
        type LeaderboardPortrait,
        fetchSpeciesInfo,
        fetchAudioSpeciesLeaderboard,
        type AudioSpeciesLeaderboardItem,
        type DetectionsActivityHeatmapResponse,
        type DetectionsTimelineSpanResponse,
        type LeaderboardDateRange,
        type LeaderboardSpan,
        type SpeciesInfo
    } from '../api';
    import { withAuthParams } from '../api/core';
    import { chartjsWhenNear, toggleChartSlice, type CanvasChartConfig, type MixedCanvasChartConfig } from '../actions/chartjs';
    import { whenNearViewport } from '../actions/near-viewport';
    import { roomFor } from '../actions/box-width';
    import LazyModal from '../components/LazyModal.svelte';
    import { loadSpeciesDetailModal } from '../components/lazy-dialogs';
    import { rowFigureFor } from '../leaderboard/row-figure';
    import { defaultLeaderboardChartPreferences } from '../leaderboard/chart-defaults';
    import { timelineTooltipFooter } from '../leaderboard/timeline-tooltip';
    import { buildLeaderboardAnalysisPromptConfig } from '../leaderboard/analysis-config';
    import {
        activityTimestampForMode,
        countForMode,
        deltaForMode,
        trendForMode,
        type SourceMode
    } from '../leaderboard/source-metrics';
    import { settingsStore } from '../stores/settings.svelte';
    import { savedVisitGapMs } from '../stores/public_settings.svelte';
    import { authStore } from '../stores/auth.svelte';
    import { detectionsStore } from '../stores/detections.svelte';
    import { themeStore } from '../stores/theme.svelte';
    import { birdNames } from '../naming';
    import { formatTemperature } from '../utils/temperature';
    import { formatDateTime, formatHour, formatShortDay, formatTime } from '../utils/datetime';
    import { getErrorMessage, isTransientRequestError } from '../utils/error-handling';
    import {
        convertWindSpeed,
        formatPrecipitation,
        getTemperatureUnitForSystem,
        resolveWeatherUnitSystem
    } from '../utils/weather-units';
    import { displayDistance } from '../utils/display-distance.svelte';
    import { logger } from '../utils/logger';
    import { toLocalYMD } from '../utils/date-only';
    import { defaultCustomDateRange, validateCustomDateRange, type CustomDateRange } from '../utils/custom-date-range';
    import { msUntilNextLocalMidnight } from './audio-history-window';
    import { _, locale } from 'svelte-i18n';
    import { apiLanguage } from '../i18n/api-language.svelte';
    import { refreshCoordinator } from '../stores/refresh_coordinator.svelte';
    import { pageRefreshAction } from '../stores/page_refresh_action.svelte';
    import { StaleTracker } from '../utils/stale_tracker';
    import type { ChartDataset, Plugin } from 'chart.js';
    import { doughnutInsightPlugin } from '../actions/chartjs-doughnut';
    import { unknownBarHatchPlugin, unknownDoughnutHatchPlugin } from '../actions/chartjs-unknown-hatch';
    import type { TemperatureUnit } from '../utils/temperature';
    import { evidenceFor, trendMeasured, type SpeciesEvidence } from '../leaderboard/evidence';
    import { standingSpecies } from '../leaderboard/standing';
    import { pictureInLanguage, prunePictureCache } from '../utils/species-picture-cache';
    import { heardFor, heardLookup, needsSpeciesCheck, parseSpeciesPageLink } from '../leaderboard/species-checks';
    import { readLeaderboardCustomRange, readLeaderboardSpan, saveLeaderboardCustomRange, saveLeaderboardSpan } from '../leaderboard/span-preference';
    import { leaderboardPeriodKey, opensOnTheClock, shortenedWindowStart, trendGap, windowsAgree, type WindowMismatch, type WindowReading } from '../leaderboard/period';
    import { HEATMAP_SPECIES_CHOICES, busiestHourOfDay, keptHeatmapChoice, weekdayHourTable } from '../leaderboard/heatmap';
    import ActivityHeatmap from '../components/ActivityHeatmap.svelte';
    import HeatmapSpeciesChips from '../components/HeatmapSpeciesChips.svelte';
    import {
        buildCompositionSlices,
        buildSpeciesSlotMap,
        isUnknownBirdSpecies,
        otherSeriesColor,
        selectCompareSpecies as pickCompareSpecies,
        speciesKeyColor,
        unknownHatchGradient,
        unknownHatchStroke
    } from '../leaderboard/species-palette';

    type Props = {
        onNavigate?: (path: string) => void;
    };

    let { onNavigate }: Props = $props();

    type LeaderboardRow = {
        species: string;
        scientific_name?: string | null;
        common_name?: string | null;
        taxa_id?: number | null;
        count: number;
        prev_count?: number | null;
        heard_prev_count?: number | null;
        delta?: number | null;
        percent?: number | null;
        first_seen?: string | null;
        last_seen?: string | null;
        avg_confidence?: number | null;
        camera_count?: number | null;
        /** Detections a person named or confirmed in the window; null where the route does not count them. */
        confirmed_count?: number | null;
        /** Whether eBird birders reported it near the feeder recently; null when unknown. */
        reported_nearby?: boolean | null;
    };
    type TrendMode = 'off' | 'smooth' | 'both';
    type AudioLoadState = 'disabled' | 'loading' | 'ready' | 'error';

    // A leaderboard row enriched for the table: naming + merged BirdNET "heard" data.
    type LeaderboardTableRow = LeaderboardRow & {
        displayName: string;
        subName: string | null;
        heard_count: number;
        heard_delta: number | null;
        heard_percent: number | null;
        heard_avg: number | null;
        heard_last: string | null;
        audio_only: boolean;
    };

    // Whole responses, replaced on each read and never edited in place: raw, so the page does not
    // wrap hundreds of rows in reactive proxies on every load.
    let species: LeaderboardRow[] = $state.raw([]);
    let audioSpecies = $state.raw<AudioSpeciesLeaderboardItem[]>([]);
    let audioLoadState = $state<AudioLoadState>('disabled');
    let sourceMode = $state<SourceMode>('seen');
    let loading = $state(true);
    let pageElement: HTMLDivElement | undefined;
    let refreshHeight = $state(0);
    // Null until the ranking frame has been laid out once; see `roomFor`.
    let rankingTableFits = $state<boolean | null>(null);
    let error = $state<string | null>(null);
    // A link can ask for a window and for the checks card, as the Dashboard's "Needs your call" does.
    const pageLink = parseSpeciesPageLink(window.location.search, window.location.hash);
    let span = $state<NonNullable<LeaderboardSpan>>(pageLink.span ?? readLeaderboardSpan());
    const initialCustomRange = pageLink.customRange ?? readLeaderboardCustomRange();
    let customStartDate = $state(initialCustomRange?.start ?? '');
    let customEndDate = $state(initialCustomRange?.end ?? '');
    const customRangeState = $derived(validateCustomDateRange(customStartDate, customEndDate));
    const activeCustomRange = $derived(
        span === 'custom' && customRangeState.status === 'valid' ? customRangeState.range : null
    );
    const selectedPeriodKey = $derived(leaderboardPeriodKey(span, activeCustomRange));
    let viewerToday = $state(new Date());
    $effect(() => {
        void viewerToday;
        const timer = setTimeout(() => { viewerToday = new Date(); }, msUntilNextLocalMidnight(new Date()) + 1000);
        return () => clearTimeout(timer);
    });
    const todayYmd = $derived(toLocalYMD(viewerToday));

    function chooseSpan(next: NonNullable<LeaderboardSpan>): void {
        if (next === 'custom' && !customStartDate && !customEndDate) {
            const defaults = defaultCustomDateRange(viewerToday);
            customStartDate = defaults.start;
            customEndDate = defaults.end;
            saveLeaderboardCustomRange(defaults);
        }
        span = next;
        if (next === 'custom') {
            const check = validateCustomDateRange(customStartDate, customEndDate);
            if (check.status === 'valid') {
                saveLeaderboardCustomRange(check.range);
                saveLeaderboardSpan(next);
            }
        } else {
            saveLeaderboardSpan(next);
        }
    }

    function updateCustomDates(next: { start?: string; end?: string }): void {
        if (next.start !== undefined) customStartDate = next.start;
        if (next.end !== undefined) customEndDate = next.end;
        const check = validateCustomDateRange(customStartDate, customEndDate);
        if (check.status === 'valid') {
            saveLeaderboardCustomRange(check.range);
            if (span === 'custom') saveLeaderboardSpan('custom');
        }
    }

    // The period the rows on screen were counted over. Until a newly chosen period answers, the old
    // rows keep the name they were counted under rather than borrowing the new one.
    let loadedSpan = $state<LeaderboardSpan | null>(null);
    let loadedPeriodKey = $state<string | null>(null);
    let loadedCustomRange = $state<LeaderboardDateRange | null>(null);
    let shownSpan = $derived(loadedSpan ?? span);
    let shownCustomRange = $derived<CustomDateRange | null>(
        shownSpan === 'custom'
            ? loadedSpan === 'custom'
                ? (loadedCustomRange?.startDate && loadedCustomRange?.endDate
                      ? { start: loadedCustomRange.startDate, end: loadedCustomRange.endDate }
                      : null)
                : activeCustomRange
            : null
    );
    let leaderboardWindow = $state<{ start: string; end: string } | null>(null);
    // Today's start as the rankings on screen counted it, which every overlay must share.
    let acceptedTodayStart = $derived(loadedSpan === 'today' ? (leaderboardWindow?.start ?? null) : null);
    // The start of any period that opens where the clock turns, which the species grid must share.
    let acceptedClockStart = $derived(opensOnTheClock(loadedSpan) ? (leaderboardWindow?.start ?? null) : null);
    let historyStart = $state<string | null>(null);
    let countsAreVisits = $state(false);
    let previousWindowComplete = $state(false);
    let audioPreviousWindowComplete = $state(false);
    let audioHistoryStart = $state<string | null>(null);
    // Whether a guest's allowance cut each source's window, and whether its previous window is like for like.
    let seenWindowCut = $state.raw<{ shortened: boolean; mismatch: WindowMismatch | null }>({ shortened: false, mismatch: null });
    let audioWindow = $state.raw<{ start: string; shortened: boolean; mismatch: WindowMismatch | null } | null>(null);
    let seenWindowReading = $derived<WindowReading | null>(
        leaderboardWindow
            ? { start: leaderboardWindow.start, ...seenWindowCut, complete: previousWindowComplete }
            : null
    );
    let heardWindowReading = $derived<WindowReading | null>(
        audioWindow ? { ...audioWindow, complete: audioPreviousWindowComplete } : null
    );
    let shortenedFrom = $derived(shownSpan === 'all' ? null : shortenedWindowStart(sourceMode, seenWindowReading, heardWindowReading));
    // "No visits yet today" only for a Today that answered with nothing at all: a failed load says
    // so in its alert, and a board of Unknown bird alone is empty only because of the filter.
    let todayMeasuredEmpty = $derived(
        !error && !loading && loadedSpan === 'today' && sourceMode !== 'heard' && species.length === 0
    );
    let currentTrendGap = $derived(shownSpan === 'all' ? null : trendGap(sourceMode, seenWindowReading, heardWindowReading));
    // The history the current trend would need: the camera's, BirdNET's, or the later of the two.
    let trendHistoryStart = $derived(
        sourceMode === 'seen'
            ? historyStart
            : sourceMode === 'heard'
              ? audioHistoryStart
              : [historyStart, audioHistoryStart].filter((value): value is string => Boolean(value)).sort().at(-1) ?? null
    );
    let nearbyCheck = $state<{ radiusKm: number; daysBack: number } | null>(null);
    // A window whose predecessor began before the first detection has nothing to be compared
    // with; every species would read as rising. The trend is only claimed when it was measured.
    let trendAvailable = $derived(
        shownSpan !== 'all'
            && trendMeasured(sourceMode, { seen: previousWindowComplete, heard: audioPreviousWindowComplete })
    );
    let hiddenTimelineSeries = $state<string[]>([]);
    /**
     * The rain bands are the `--rain-band` token, drawn by the chart (read from the page, as a canvas
     * cannot use a class) and by the key's swatches at the strengths their classes name.
     */
    const RAIN_KEY = ['bg-rain-band/10', 'bg-rain-band/20', 'bg-rain-band/30'] as const;
    function rainBand(alpha: number): string {
        const channels = typeof document === 'undefined' ? '' : getComputedStyle(document.documentElement).getPropertyValue('--rain-band').trim();
        return channels ? `rgb(${channels} / ${alpha.toFixed(3)})` : 'transparent';
    }
    /**
     * A refill is drawn as a dashed line in the page's strongest ink with a triangle at its head,
     * so the key can name it by shape as well as by colour (read from the page, as for the rain).
     */
    function refillInk(): string {
        const channels = typeof document === 'undefined' ? '' : getComputedStyle(document.documentElement).getPropertyValue('--ink-strong').trim();
        return channels ? `rgb(${channels})` : '#0f172a';
    }
    let includeUnknownBird = $state(false);
    const spanOptions = $derived<{ value: NonNullable<LeaderboardSpan>; label: string }[]>([
        { value: 'today', label: $_('leaderboard.sort_by_today', { default: 'Today' }) },
        { value: 'day', label: $_('leaderboard.sort_by_day') },
        { value: 'week', label: $_('leaderboard.sort_by_week') },
        { value: 'month', label: $_('leaderboard.sort_by_month') },
        { value: 'all', label: $_('leaderboard.sort_by_total') },
        { value: 'custom', label: $_('events.filters.custom', { default: 'Custom' }) }
    ]);
    const sourceOptions = $derived<{ value: SourceMode; label: string }[]>([
        { value: 'seen', label: $_('leaderboard.source_seen', { default: 'Seen' }) },
        { value: 'heard', label: $_('leaderboard.source_heard', { default: 'Heard' }) },
        { value: 'both', label: $_('leaderboard.source_both', { default: 'Both' }) }
    ]);
    let selectedSpecies = $state<string | null>(null);
    // Names the species for the dialog even when it was only ever heard, and finds its row after a rename.
    let selectedScientificName = $state<string | null>(null);

    function openSpecies(name: string, scientificName?: string | null): void {
        selectedSpecies = name;
        selectedScientificName = scientificName
            ?? leaderboardRows.find((row) => row.species === name)?.scientific_name
            ?? null;
    }
    /** The flagged species the owner opened the check sheet on, or null when it is closed. */
    let checkStart = $state<string | null>(null);
    let timeline = $state.raw<DetectionsTimelineSpanResponse | null>(null);
    /**
     * Feeder refills (#946) are the owner's, and the server decides who that is: an owner's timeline
     * carries a refills array, perhaps empty, and a guest's carries null. Without the array the page
     * shows no refill and asks for none, whatever the auth store believes.
     */
    const showRefills = $derived(authStore.hasOwnerAccess && Array.isArray(timeline?.refills));
    let recordingRefill = $state(false);
    let refillStatus = $state<string | null>(null);
    // From a refill write until the timeline has been read again; the refill actions wait meanwhile.
    let refillBusy = $state(false);
    // The read after a write failed, so the refills on screen could be out of date and are not shown.
    let refillsUnread = $state(false);
    // Each read after a write takes a number; an answer whose number is no longer the latest is dropped.
    let refillReadGeneration = 0;
    // Counts refill writes as their answers arrive. A page load whose timeline was asked for before
    // one of them may predate it, so its refills are read again once it is on screen.
    let refillWritesSettled = 0;
    // Every try at Today's charts answered for a different day than its rankings.
    let chartsDayChanged = $state(false);
    // The charts answer after the rankings, so they are named by the period they were counted over.
    let timelineSpan = $derived<string | undefined>(timeline?.span ?? shownSpan);
    let activityHeatmap = $state.raw<DetectionsActivityHeatmapResponse | null>(null);
    let speciesInfoCache = $state<Record<string, SpeciesInfo>>({});
    let speciesInfoPending = $state<Record<string, boolean>>({});
    let chartEl = $state<HTMLCanvasElement | null>(null);
    let donutChartEl = $state<HTMLCanvasElement | null>(null);
    let hiddenDonutState = $state({ theme: '', indices: [] as number[] });
    let hiddenDonutSpecies = $derived(hiddenDonutState.theme === `${themeStore.isDark}-${accessibilityApplied.highContrast}-${themeStore.colorTheme}-${accessibilityApplied.reducedMotion}` ? hiddenDonutState.indices : []);

    function toggleDonutSlice(index: number) {
        const visible = toggleChartSlice(donutChartEl, index);
        if (visible === null) return;
        hiddenDonutState = {
            theme: `${themeStore.isDark}-${accessibilityApplied.highContrast}-${themeStore.colorTheme}-${accessibilityApplied.reducedMotion}`,
            indices: visible ? hiddenDonutSpecies.filter((item) => item !== index) : [...hiddenDonutSpecies, index],
        };
    }
    let leaderboardAnalysis = $state<string | null>(null);
    let leaderboardAnalysisTimestamp = $state<string | null>(null);
    let leaderboardAnalysisLoading = $state(false);
    let leaderboardAnalysisError = $state<string | null>(null);
    let leaderboardConfigKey = $state<string | null>(null);
    let llmReady = $state(false);
    let showTemperature = $state(false);
    let showWind = $state(false);
    let showPrecip = $state(false);
    let chartViewMode = $state<'auto' | 'line' | 'bar'>('bar');
    let trendMode = $state<TrendMode>('off');
    let leaderboardAbortController: AbortController | null = null;
    let leaderboardLoadGeneration = 0;
    // The compare species the timeline on screen was asked for, or null when none is on screen.
    let chartedCompareSpecies: string[] | null = null;
    // A timeline read on its own, after Include Unknown bird changed; any newer read or load drops it.
    let timelineAbortController: AbortController | null = null;
    let timelineReadGeneration = 0;
    const speciesInfoAbortController = new AbortController();
    const MAX_SPECIES_INFO_CACHE_ENTRIES = 100;
    const speciesInfoLocale = $derived(apiLanguage.current ?? 'en');

    function getSpeciesInfoCacheKey(speciesName: string, language: string): string {
        return `${language}:${speciesName}`;
    }

    // Read in the language on screen, so a change of language keeps the pictures until the words change.
    const shownInfoLocale = $derived(apiLanguage.shown ?? 'en');

    function getCachedSpeciesInfo(speciesName?: string | null): SpeciesInfo | null {
        if (!speciesName) return null;
        return pictureInLanguage(speciesInfoCache, speciesName, shownInfoLocale);
    }

    const enrichmentModeSetting = $derived(settingsStore.settings?.enrichment_mode ?? authStore.enrichmentMode ?? 'per_enrichment');
    const enrichmentSingleProviderSetting = $derived(settingsStore.settings?.enrichment_single_provider ?? authStore.enrichmentSingleProvider ?? 'wikipedia');
    const enrichmentSummaryProvider = $derived(
        enrichmentModeSetting === 'single'
            ? enrichmentSingleProviderSetting
            : (settingsStore.settings?.enrichment_summary_source ?? authStore.enrichmentSummarySource ?? 'wikipedia')
    );
    const summaryEnabled = $derived(enrichmentSummaryProvider !== 'disabled');
    const canUseLeaderboardAnalysis = $derived(llmReady && authStore.canModify);
    const birdnetEnabled = $derived(
        (settingsStore.settings?.birdnet_enabled ?? authStore.birdnetEnabled ?? false) && authStore.canViewAudio
    );

    $effect(() => {
        llmReady = settingsStore.llmReady;
        if (!llmReady) {
            leaderboardAnalysis = null;
            leaderboardAnalysisTimestamp = null;
            leaderboardAnalysisError = null;
        }
    });

    let leaderboardSpecies = $derived(() => {
        if (includeUnknownBird) return species;
        return species.filter((s) => s.species !== "Unknown Bird");
    });

    // Derived processed species with naming logic
    let processedSpecies = $derived(() => {
        const showCommon = settingsStore.displayCommonNames;
        const preferSci = settingsStore.scientificNamePrimary;

        return leaderboardSpecies().map(item => {
            const naming = $birdNames(item, showCommon, preferSci);
            return {
                ...item,
                displayName: naming.primary,
                subName: naming.secondary
            };
        });
    });

    // Derived sorted species
    let sortedSpecies = $derived(() => {
        const sorted = [...processedSpecies()];
        sorted.sort((a, b) => (b.count || 0) - (a.count || 0));
        return sorted;
    });

    // Stats
    let totalCount = $derived(leaderboardSpecies().reduce((sum, s) => sum + (s.count || 0), 0));
    let maxCount = $derived(Math.max(...leaderboardSpecies().map(s => s.count || 0), 1));

    let topByCount = $derived(sortedSpecies()[0]);

    let leaderboardRows = $derived(leaderboardTableRows(sourceMode));
    let sourceLeader = $derived(leaderboardRows[0] ?? null);
    /** The wall shows the camera's visits, so it stands for Seen and Both when there is a leader to show. */
    const showsWall = $derived(sourceMode !== 'heard' && sourceLeader !== null && sourceLeader.count > 0);
    // This feeder's own photograph of each leading species, fetched beside the standings and
    // never blocking them; a species without one shows its reference image, labelled.
    let portraits = $state.raw<LeaderboardPortrait[]>([]);
    let portraitsRequestGeneration = 0;
    $effect(() => {
        // Asked for the selected period once its rankings have committed, and for Today the midnight
        // its rankings counted from. Switching span or custom dates aborts any in-flight portraits for the old period.
        const selectedSpan = span;
        const selectedKey = selectedPeriodKey;
        const requestedSpan = loadedSpan;
        const requestedKey = loadedPeriodKey;
        const requestedRange = loadedCustomRange;
        const todayStart = acceptedTodayStart;
        const publicVersion = authStore.isGuest ? detectionsStore.publicHistoryVersion : 0;
        void publicVersion;
        const requestGeneration = ++portraitsRequestGeneration;
        if (requestedSpan === null) {
            portraits = [];
            return;
        }
        if (requestedSpan !== selectedSpan || requestedKey !== selectedKey) return;
        portraits = [];
        const controller = new AbortController();
        void fetchLeaderboardPortraits(requestedSpan, controller.signal, RANKING_PORTRAITS, requestedRange ?? undefined)
            .then((response) => {
                if (controller.signal.aborted || requestGeneration !== portraitsRequestGeneration || span !== requestedSpan || selectedPeriodKey !== requestedKey) return;
                // Photographs chosen for another day are left out rather than shown under this one.
                portraits = todayStart && !windowsAgree([todayStart, response.window_start]) ? [] : response.portraits;
            })
            .catch((error) => {
                if (controller.signal.aborted || requestGeneration !== portraitsRequestGeneration) return;
                logger.warn('Leaderboard portraits unavailable', { message: getErrorMessage(error) });
            });
        return () => controller.abort();
    });
    let showcaseRows = $derived(
        buildShowcaseRows(leaderboardRows, {
            sourceMode,
            portraits,
            isFlagged: (row) => needsSpeciesCheck(row, { audioKnown }),
            referenceFor: (name) => ({
                url: getCachedSpeciesInfo(name)?.thumbnail_url ?? null,
                source: getCachedSpeciesInfo(name)?.source ?? null
            })
        })
    );
    // A flagged species can be a domestic bird the owner keeps under its wild name: the bird model
    // calls chickens Red Junglefowl. Only an owner with Garden on can move those records.
    const gardenOwner = $derived(authStore.hasOwnerAccess && settingsStore.settings?.beta_garden_animals === true);
    const domesticOffers = new DomesticBirdOffers(() => gardenOwner);
    const keptBirds = $derived(gardenOwner ? domesticOffers.offersFor(showcaseRows.filter((row) => row.flagged)) : []);

    function showcaseCountLabel(count: number): string {
        if (sourceMode === 'both') {
            return countsAreVisits
                ? $_('leaderboard.showcase_visits_and_calls', { values: { count }, default: 'visits and calls' })
                : $_('leaderboard.showcase_detections_and_calls', { values: { count }, default: 'captures and calls' });
        }
        if (countsAreVisits) {
            return count === 1
                ? $_('leaderboard.showcase_visit', { default: 'visit' })
                : $_('leaderboard.showcase_visits', { values: { count }, default: 'visits' });
        }
        return count === 1
            ? $_('leaderboard.showcase_detection', { default: 'capture' })
            : $_('leaderboard.showcase_detections', { values: { count }, default: 'captures' });
    }
    // The opener: a contact sheet of this feeder's own visits in the window. It loads beside the
    // standings and never blocks them; a failed load simply leaves the wall out.
    const WALL_CAPTURES = 400;
    // A capture is matched to its species by name, scientific name or taxon, so the list carries those.
    const WALL_FIELDS = 'frigate_event,detection_time,display_name,score,camera_name,has_clip,has_snapshot,is_hidden,observation_source,scientific_name,taxa_id';
    // A guest's photographs share the request budget with everything else the page asks for.
    const GUEST_WALL_TILES = 24;
    // The captures are kept with the period they were fetched for, so a wall never shows one window
    // under another's heading while the next load is in flight.
    let wallFetched = $state.raw<{ span: LeaderboardSpan | null; periodKey: string | null; detections: Detection[] }>({ span: null, periodKey: null, detections: [] });
    // Dates select whole days, so the captures are cut to the window's own start and end.
    let wallDetections = $derived.by(() => {
        if (wallFetched.span !== loadedSpan || wallFetched.periodKey !== loadedPeriodKey) return [];
        const start = leaderboardWindow ? Date.parse(leaderboardWindow.start) : Number.NaN;
        const end = leaderboardWindow ? Date.parse(leaderboardWindow.end) : Number.NaN;
        if (Number.isNaN(start) || Number.isNaN(end)) return wallFetched.detections;
        return wallFetched.detections.filter((detection) => {
            const at = Date.parse(detection.detection_time);
            return Number.isNaN(at) || (at >= start && at <= end);
        });
    });
    // The skeleton stands in only for a window's first answer: a refresh of a window already known to be
    // too quiet for a wall must not push the page about with a placeholder.
    let wallLoading = $state(true);
    let wallLoadGeneration = $state(0);
    let wallRequestGeneration = 0;
    $effect(() => {
        // The wall shows the selected window once its rankings have committed; switching span or custom
        // dates aborts any in-flight capture fetch for the old period instead of letting it land late.
        const selectedSpan = span;
        const selectedKey = selectedPeriodKey;
        const requestedSpan = loadedSpan;
        const requestedKey = loadedPeriodKey;
        const range = leaderboardWindow;
        const publicVersion = authStore.isGuest ? detectionsStore.publicHistoryVersion : 0;
        void publicVersion;
        const requestGeneration = ++wallRequestGeneration;
        if (requestedSpan === null || requestedSpan !== selectedSpan || requestedKey !== selectedKey || (requestedSpan !== 'all' && range === null)) {
            wallLoading = true;
            return;
        }
        const controller = new AbortController();
        const isCurrent = () => !controller.signal.aborted && requestGeneration === wallRequestGeneration && span === requestedSpan && selectedPeriodKey === requestedKey;
        wallLoading = true;
        if (authStore.isGuest) wallFetched = { span: requestedSpan, periodKey: requestedKey, detections: [] };
        void fetchEvents({
            limit: WALL_CAPTURES,
            fields: WALL_FIELDS,
            startDate: requestedSpan === 'all' || !range ? undefined : toLocalYMD(range.start),
            endDate: requestedSpan === 'all' || !range ? undefined : toLocalYMD(range.end),
            requestKey: 'leaderboard:wall',
            signal: controller.signal
        })
            .then((response) => {
                if (isCurrent()) {
                    wallFetched = { span: requestedSpan, periodKey: requestedKey, detections: response };
                    wallLoadGeneration += 1;
                }
            })
            .catch((error) => {
                if (!isCurrent()) return;
                wallFetched = { span: requestedSpan, periodKey: requestedKey, detections: [] };
                logger.warn('Leaderboard wall unavailable', { message: getErrorMessage(error) });
            })
            .finally(() => {
                if (isCurrent()) wallLoading = false;
            });
        return () => controller.abort();
    });
    let leaderboardWall = $derived(
        wallTiles(wallDetections, showcaseRows, {
            reviewThreshold: settingsStore.settings?.classification_threshold ?? null,
            gapMs: savedVisitGapMs(),
            filmEvents: new Set(portraits.filter((portrait) => portrait.film_url).map((portrait) => portrait.frigate_event))
        })
    );
    // One value, so rows derived again for the same species (as when a language's words load) are
    // not a change.
    const flaggedSpecies = $derived(showcaseRows.filter((row) => row.flagged).map((row) => row.key).join('\n'));
    $effect(() => {
        // The reference image stands in for a flagged species with no crop of its own. Every other
        // row reads its reference when it comes near the viewport, not for the whole table at load.
        // Asked for when the rankings are read or the language changes, not when a lookup settles:
        // a failed one is not asked again in a loop.
        const flagged = flaggedSpecies.split('\n').filter(Boolean);
        void [species, audioSpecies, speciesInfoLocale];
        untrack(() => {
            for (const key of flagged) void loadSpeciesInfo(key);
        });
    });
    // Each reference picture on screen is asked for in a new language while its names are read, so it
    // is there when its words are shown. Only pictures that were found are asked for again.
    $effect(() => {
        const asked = speciesInfoLocale;
        untrack(() => {
            if (asked === shownInfoLocale) return;
            const shownPrefix = `${shownInfoLocale}:`;
            for (const key of Object.keys(speciesInfoCache)) {
                if (key.startsWith(shownPrefix)) void loadSpeciesInfo(key.slice(shownPrefix.length));
            }
        });
    });
    // A ranking row's picture: this feeder's own newest crop of the species (its portrait, else its
    // newest visit on the wall), then the species' reference image, else nothing at all.
    let failedRowPictures = $state(new Set<string>());
    function rowPicture(index: number, species: string): string | null {
        const row = showcaseRows[index];
        const visit = row && !row.photo ? leaderboardWall.find((tile) => tile.speciesKey === row.key) : undefined;
        // A circle of 40 to 48 px needs the tile, not the card: the visit names it either way.
        const ownEvent = row?.photoEvent ?? visit?.frigateEvent ?? null;
        const own = ownEvent ? getReelImageUrl(ownEvent, 'tile') : row?.photo ? withAuthParams(row.photo) : null;
        const candidates = [own, getCachedSpeciesInfo(species)?.thumbnail_url ?? null];
        return candidates.find((url): url is string => Boolean(url) && !failedRowPictures.has(url as string)) ?? null;
    }
    function rowPictureFailed(url: string): void {
        failedRowPictures = new Set([...failedRowPictures, url]);
    }
    function scrollToChecks(): void {
        const checks = document.querySelector<HTMLElement>('[data-spotlight-checks]');
        if (!checks) return;
        const still = prefersReducedMotion();
        checks.scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'nearest' });
        checks.querySelector<HTMLElement>('button')?.focus({ preventScroll: true });
    }
    // A link to the checks lands on them once the window has loaded; with none left, the page simply opens.
    let checksFocusPending = pageLink.focusChecks;
    $effect(() => {
        if (!checksFocusPending || loading) return;
        checksFocusPending = false;
        if (showcaseRows.some((row) => row.flagged)) void tick().then(scrollToChecks);
    });
    let topByTrend = $derived(
        !trendAvailable
            ? null
            : [...leaderboardRows]
                .filter((row) => (deltaForMode(row, sourceMode) ?? 0) > 0)
                .sort(
                    (a, b) => (deltaForMode(b, sourceMode) ?? 0) - (deltaForMode(a, sourceMode) ?? 0)
                )[0] ?? null
    );
    let mostRecent = $derived([...leaderboardRows].sort((a, b) => {
        const aTime = Date.parse(activityTimestampForMode(a, sourceMode) ?? '') || 0;
        const bTime = Date.parse(activityTimestampForMode(b, sourceMode) ?? '') || 0;
        return bTime - aTime;
    })[0] ?? null);

    // BirdNET silence only means "not heard" when it was listening and its window loaded.
    let audioKnown = $derived(birdnetEnabled && audioLoadState === 'ready');
    let rowEvidence = $derived(
        new Map(leaderboardRows.map((row) => [`${row.species}|${row.audio_only}`, evidenceFor(row, { audioKnown })] as const))
    );
    function evidenceOf(row: LeaderboardTableRow): SpeciesEvidence {
        return rowEvidence.get(`${row.species}|${row.audio_only}`) ?? 'unknown';
    }
    // "The rest are the camera alone" is only true when no species' evidence is unknown; where a
    // confirmation count is missing the band says so instead of counting.
    let standing = $derived(standingSpecies(leaderboardRows, evidenceOf));
    function evidenceLabel(evidence: SpeciesEvidence): string {
        if (evidence === 'confirmed') return $_('leaderboard.evidence_confirmed', { default: 'Confirmed by you' });
        if (evidence === 'seen_and_heard') return $_('leaderboard.evidence_seen_and_heard', { default: 'Also heard' });
        if (evidence === 'heard_only') return $_('leaderboard.evidence_heard_only', { default: 'Heard only' });
        if (evidence === 'camera_only') return $_('leaderboard.evidence_camera_only', { default: 'Camera only' });
        if (evidence === 'unconfirmed') return $_('leaderboard.evidence_unconfirmed', { default: 'Not confirmed' });
        return '—';
    }
    let unlikelyRows = $derived(
        leaderboardRows.filter((row) => needsSpeciesCheck(row, { audioKnown }))
    );
    let unlikelyKeys = $derived(new Set(unlikelyRows.map((row) => `${row.species}|${row.audio_only}`)));
    function unlikelyHere(row: LeaderboardTableRow): boolean {
        return unlikelyKeys.has(`${row.species}|${row.audio_only}`);
    }
    let showCameraColumn = $derived(leaderboardRows.some((row) => (row.camera_count ?? 0) > 1));
    let unidentifiedCount = $derived(species.find((row) => row.species === 'Unknown Bird')?.count ?? 0);
    let busiestHour = $derived(busiestHourOfDay(activityHeatmap?.cells ?? []));

    // The weekday grid can show one species' pattern: "when does the Robin come?" is the question
    // the all-species grid cannot answer. A choice that falls out of the window's list lapses.
    let heatmapSpeciesOptions = $derived.by(() => {
        const rows = leaderboardRows.filter((row) => !row.audio_only && row.count > 0 && row.species !== 'Unknown Bird').slice(0, HEATMAP_SPECIES_CHOICES);
        const labels = distinctSeriesLabels(rows.map((row) => ({ name: row.displayName, qualifier: row.scientific_name })));
        // Asked for by scientific name where there is one: the row's name is translated and can be shared.
        return rows.map((row, index) => ({ ...row, displayName: labels[index], heatmapKey: row.scientific_name || row.species }));
    });
    let heatmapSpeciesChips = $derived(heatmapSpeciesOptions.map((row) => ({ key: row.heatmapKey, label: row.displayName })));
    let heatmapChoice = $state<string | null>(null);
    let heatmapSpecies = $derived(keptHeatmapChoice(heatmapChoice, heatmapSpeciesChips));
    let speciesHeatmap = $state.raw<DetectionsActivityHeatmapResponse | null>(null);
    let speciesHeatmapLoading = $state(false);
    let speciesHeatmapFailed = $state(false);
    // The period, and the start it was counted from, of the rankings on screen, and the one the species
    // grid was drawn for: a grid of another period is never shown, not even dimmed, under this one.
    let heatmapPeriod = $derived(`${loadedPeriodKey ?? ''}|${acceptedClockStart ?? ''}`);
    let speciesHeatmapPeriod = $state<string | null>(null);
    let currentSpeciesHeatmap = $derived(speciesHeatmapPeriod === heatmapPeriod ? speciesHeatmap : null);
    $effect(() => {
        const requested = heatmapSpecies;
        const requestedSpan = loadedSpan;
        const requestedRange = loadedCustomRange;
        const boardStart = acceptedClockStart;
        const period = heatmapPeriod;
        if (!requested || requestedSpan === null) {
            speciesHeatmapLoading = false;
            speciesHeatmapFailed = false;
            return;
        }
        const controller = new AbortController();
        speciesHeatmapLoading = true;
        speciesHeatmapFailed = false;
        fetchDetectionsActivityHeatmapSpan(requestedSpan, controller.signal, requested, requestedRange ?? undefined)
            .then((response) => {
                if (controller.signal.aborted) return;
                speciesHeatmapLoading = false;
                // The clock turned since the rankings were read: the grid is not theirs, so it is not
                // shown, and the whole board is read again, which asks for this grid again with it.
                if (boardStart && !windowsAgree([boardStart, response.window_start])) {
                    speciesHeatmap = null;
                    speciesHeatmapFailed = true;
                    void loadLeaderboard();
                    return;
                }
                speciesHeatmap = response;
                speciesHeatmapPeriod = period;
            })
            .catch((error) => {
                if (controller.signal.aborted) return;
                speciesHeatmapLoading = false;
                speciesHeatmapFailed = true;
                logger.warn('Species activity heatmap unavailable', { message: getErrorMessage(error) });
            });
        return () => controller.abort();
    });
    // While another species loads, the previous grid stays (dimmed) under its own name, so the
    // label never describes data that is not on screen.
    let shownHeatmap = $derived(heatmapSpecies ? currentSpeciesHeatmap : activityHeatmap);
    let heatmapSubject = $derived(
        shownHeatmap?.species
            ? (heatmapSpeciesOptions.find((row) => row.heatmapKey === shownHeatmap?.species)?.displayName ?? shownHeatmap.species)
            : null
    );

    let audioByKey = $derived(heardLookup(audioSpecies));

    // Rows for the leaderboard table: visual species with heard data merged in, plus
    // (in Heard/Both modes) audio-only species that were never seen on camera. Sort key
    // follows the active source toggle. Visual analytics remain separate, while the
    // podium and ranking list follow the source the user selected.
    function leaderboardTableRows(mode: SourceMode): LeaderboardTableRow[] {
        const showCommon = settingsStore.displayCommonNames;
        const preferSci = settingsStore.scientificNamePrimary;
        const map = audioByKey;
        const usedAudioKeys = new Set<string>();

        const rows: LeaderboardTableRow[] = leaderboardSpecies().map((item) => {
            const naming = $birdNames(item, showCommon, preferSci);
            const heard = heardFor(item, map);
            if (heard) {
                if (heard.scientific_name) usedAudioKeys.add(`sci:${heard.scientific_name.toLowerCase()}`);
                else if (heard.species) usedAudioKeys.add(`nm:${heard.species.toLowerCase()}`);
            }
            return {
                ...item,
                displayName: naming.primary,
                subName: naming.secondary,
                heard_count: heard?.heard_count ?? 0,
                heard_prev_count: heard?.heard_prev_count ?? null,
                heard_delta: heard?.heard_delta ?? null,
                heard_percent: heard?.heard_percent ?? null,
                heard_avg: heard?.avg_confidence ?? null,
                heard_last: heard?.last_heard ?? null,
                audio_only: false
            };
        });

        if (birdnetEnabled && mode !== 'seen') {
            for (const a of audioSpecies) {
                const sciKey = a.scientific_name ? `sci:${a.scientific_name.toLowerCase()}` : null;
                const nmKey = !sciKey && a.species ? `nm:${a.species.toLowerCase()}` : null;
                if ((sciKey && usedAudioKeys.has(sciKey)) || (nmKey && usedAudioKeys.has(nmKey))) continue;
                if (!includeUnknownBird && a.species === 'Unknown Bird') continue;
                rows.push({
                    species: a.species,
                    scientific_name: a.scientific_name ?? null,
                    common_name: null,
                    taxa_id: null,
                    count: 0,
                    prev_count: null,
                    delta: null,
                    percent: null,
                    first_seen: null,
                    last_seen: a.last_heard ?? null,
                    avg_confidence: null,
                    camera_count: null,
                    displayName: a.species,
                    subName: a.scientific_name ?? null,
                    heard_count: a.heard_count,
                    heard_prev_count: a.heard_prev_count,
                    heard_delta: a.heard_delta,
                    heard_percent: a.heard_percent,
                    heard_avg: a.avg_confidence,
                    heard_last: a.last_heard ?? null,
                    audio_only: true
                });
                if (sciKey) usedAudioKeys.add(sciKey);
                else if (nmKey) usedAudioKeys.add(nmKey);
            }
        }

        const sortValue = (r: LeaderboardTableRow) =>
            mode === 'heard'
                ? (r.heard_count || 0)
                : mode === 'both'
                    ? (r.count || 0) + (r.heard_count || 0)
                    : (r.count || 0);
        rows.sort((a, b) => sortValue(b) - sortValue(a));
        return rows;
    }

    let maxHeard = $derived(Math.max(...leaderboardRows.map((row) => row.heard_count || 0), 1));
    let sourceTotal = $derived(
        leaderboardRows.reduce((total, row) => total + countForMode(row, sourceMode), 0)
    );

    const leaderboardStale = new StaleTracker(120_000); // 2 minutes

    onDestroy(() => {
        leaderboardLoadGeneration += 1;
        portraitsRequestGeneration += 1;
        wallRequestGeneration += 1;
        leaderboardAbortController?.abort();
        dropTimelineRead();
        speciesInfoAbortController.abort();
    });

    // Read again for another period, custom range, language or species name: the rankings carry the server's names.
    $effect(() => {
        const _deps = [span, activeCustomRange?.start ?? '', activeCustomRange?.end ?? '', apiLanguage.current, apiLanguage.renames];
        if (span === 'custom' && !activeCustomRange) {
            leaderboardLoadGeneration += 1;
            leaderboardAbortController?.abort();
            leaderboardAbortController = null;
            dropTimelineRead();
            loading = false;
            return;
        }
        void loadLeaderboard();
    });

    let handledPublicHistoryVersion = detectionsStore.publicHistoryVersion;
    $effect(() => {
        const version = detectionsStore.publicHistoryVersion;
        if (version <= handledPublicHistoryVersion || !authStore.isGuest) return;
        handledPublicHistoryVersion = version;
        untrack(() => {
            // Clear private records immediately, but keep the document tall enough
            // that the browser does not clamp the reader's scroll position.
            refreshHeight = pageElement?.getBoundingClientRect().height ?? 0;
            species = [];
            audioSpecies = [];
            portraits = [];
            wallFetched = { span: null, periodKey: null, detections: [] };
            timeline = null;
            chartedCompareSpecies = null;
            leaderboardWindow = null;
            historyStart = null;
            audioHistoryStart = null;
            previousWindowComplete = false;
            audioPreviousWindowComplete = false;
            seenWindowCut = { shortened: false, mismatch: null };
            audioWindow = null;
            activityHeatmap = null;
            speciesHeatmap = null;
            heatmapChoice = null;
            leaderboardAnalysis = null;
            leaderboardAnalysisTimestamp = null;
            void loadLeaderboard();
        });
    });

    // Re-fetch leaderboard when tab regains focus or user navigates here,
    // but only if the data is older than the stale threshold.
    $effect(() => {
        return refreshCoordinator.register(async () => {
            if (loading || !leaderboardStale.isStale()) return;
            await loadLeaderboard();
        });
    });

    $effect(() => {
        return pageRefreshAction.register(loadLeaderboard);
    });

    $effect(() => {
        if (!includeUnknownBird && selectedSpecies === "Unknown Bird") {
            selectedSpecies = null;
        }
    });

    // Windows rank by visits, the object the dashboard shows, when the route counts them; an older
    // route only has frames, and the page then says detections rather than calling them visits.
    function windowCountsAreVisits(resp: Awaited<ReturnType<typeof fetchLeaderboardSpecies>>): boolean {
        return (resp.species || []).some((s) => typeof s.window_visit_count === 'number' && s.window_visit_count > 0);
    }

    // All time has no window before it, so its rows carry no previous count to draw a trend from.
    function mapWindowSpecies(resp: Awaited<ReturnType<typeof fetchLeaderboardSpecies>>, visits: boolean, compared: boolean): LeaderboardRow[] {
        return (resp.species || []).map((s) => {
            const count = visits ? (s.window_visit_count ?? 0) : (s.window_count ?? 0);
            const prevCount = visits ? (s.window_prev_visit_count ?? 0) : (s.window_prev_count ?? 0);
            return {
            species: s.species,
            scientific_name: s.scientific_name ?? null,
            common_name: s.common_name ?? null,
            taxa_id: s.taxa_id ?? null,
            count,
            prev_count: compared ? prevCount : null,
            delta: compared ? count - prevCount : null,
            percent: !compared ? null : prevCount > 0 ? ((count - prevCount) / prevCount) * 100 : 0,
            first_seen: s.window_first_seen ?? null,
            last_seen: s.window_last_seen ?? null,
            avg_confidence: s.window_avg_confidence ?? null,
            camera_count: s.window_camera_count ?? null,
            confirmed_count: s.window_confirmed_count ?? null,
            reported_nearby: s.reported_nearby ?? null
            };
        });
    }

    function selectCompareSpecies(rows: LeaderboardRow[]): string[] {
        return pickCompareSpecies(rows, includeUnknownBird);
    }

    // A load sent either side of midnight can be answered for two different days, for Today and for the
    // 7 or 30 days that end with it, and the last 24 hours turn with the hour; it is asked again, at most this many times, rather than summing
    // or charting the two as one.
    const MAX_DAY_RELOADS = 2;

    function loadLeaderboard(): Promise<void> {
        return loadLeaderboardAttempt(0);
    }

    async function loadLeaderboardAttempt(attempt: number): Promise<void> {
        const requestedSpan = span;
        const requestedCustom = requestedSpan === 'custom' ? activeCustomRange : null;
        if (requestedSpan === 'custom' && !requestedCustom) return;
        const requestedRange: LeaderboardDateRange | undefined = requestedCustom
            ? { startDate: requestedCustom.start, endDate: requestedCustom.end }
            : undefined;
        const requestedKey = leaderboardPeriodKey(requestedSpan, requestedCustom);
        leaderboardAbortController?.abort();
        dropTimelineRead();
        const controller = new AbortController();
        leaderboardAbortController = controller;
        const loadGeneration = ++leaderboardLoadGeneration;
        const superseded = () => loadGeneration !== leaderboardLoadGeneration || controller.signal.aborted;
        loading = true;
        error = null;
        // The rows, calls, dates and period on screen stay as they are until Seen and Heard have both
        // answered for one window, and are then replaced together: today's visits beside thirty days
        // of calls, or old rows under new dates, would read as one count.
        const [rankingResult, audioResult] = await Promise.allSettled([
            fetchLeaderboardSpecies(requestedSpan, controller.signal, requestedRange),
            birdnetEnabled ? fetchAudioSpeciesLeaderboard(requestedSpan, controller.signal, requestedRange) : Promise.resolve(null)
        ]);
        if (superseded()) return;
        const rankingStart = rankingResult.status === 'fulfilled' ? rankingResult.value.window_start : null;
        const audioStart = audioResult.status === 'fulfilled' ? audioResult.value?.window_start : null;
        if (opensOnTheClock(requestedSpan) && !windowsAgree([rankingStart, audioStart])) {
            if (attempt < MAX_DAY_RELOADS) return loadLeaderboardAttempt(attempt + 1);
            refuseStraddledDay(loadGeneration);
            return;
        }

        if (rankingResult.status === 'fulfilled') {
            const response = rankingResult.value;
            // All time is every range's count over the whole history: the same visits, with no
            // dated window to print and nothing earlier to compare it with.
            const allTime = requestedSpan === 'all';
            countsAreVisits = windowCountsAreVisits(response);
            species = mapWindowSpecies(response, countsAreVisits, !allTime);
            loadedSpan = requestedSpan;
            loadedPeriodKey = requestedKey;
            loadedCustomRange = requestedRange ?? null;
            leaderboardWindow = allTime ? null : { start: response.window_start, end: response.window_end };
            historyStart = allTime ? null : (response.history_start ?? null);
            previousWindowComplete = response.previous_window_complete ?? false;
            seenWindowCut = {
                shortened: response.window_shortened ?? false,
                mismatch: response.previous_window_mismatch ?? null
            };
            nearbyCheck = response.nearby_radius_km && response.nearby_days_back
                ? { radiusKm: response.nearby_radius_km, daysBack: response.nearby_days_back }
                : null;
        } else if (rankingResult.status === 'rejected') {
            error = $_('leaderboard.load_failed');
            species = [];
            loadedSpan = requestedSpan;
            loadedPeriodKey = requestedKey;
            loadedCustomRange = requestedRange ?? null;
            leaderboardWindow = null;
            if (isTransientRequestError(rankingResult.reason)) {
                logger.warn('Leaderboard species fetch failed (transient)', {
                    message: getErrorMessage(rankingResult.reason)
                });
            } else {
                logger.error('Failed to load leaderboard species', rankingResult.reason);
            }
        }
        domesticOffers.measured();

        // Audio "heard" data is supplementary — a failure here must not disturb the
        // visual leaderboard, so it is handled independently and degrades to empty.
        if (audioResult.status === 'fulfilled') {
            audioSpecies = audioResult.value?.species ?? [];
            audioPreviousWindowComplete = audioResult.value?.previous_window_complete ?? false;
            audioHistoryStart = audioResult.value?.history_start ?? null;
            audioWindow = audioResult.value
                ? {
                      start: audioResult.value.window_start,
                      shortened: audioResult.value.window_shortened ?? false,
                      mismatch: audioResult.value.previous_window_mismatch ?? null
                  }
                : null;
            audioLoadState = birdnetEnabled ? 'ready' : 'disabled';
        } else {
            audioSpecies = [];
            audioPreviousWindowComplete = false;
            audioHistoryStart = null;
            audioWindow = null;
            audioLoadState = 'error';
            if (isTransientRequestError(audioResult.reason)) {
                logger.warn('Audio species leaderboard fetch failed (transient)', {
                    message: getErrorMessage(audioResult.reason)
                });
            } else {
                logger.error('Failed to load audio species leaderboard', audioResult.reason);
            }
        }

        // Fetch the charts after the rankings and on their own, so a chart/weather failure doesn't
        // make the leaderboard table disappear.
        const compareSpecies = selectCompareSpecies(species);
        const refillWritesBeforeCharts = refillWritesSettled;
        const [timelineResult, heatmapResult] = await Promise.allSettled([
            fetchDetectionsTimelineSpan(requestedSpan, {
                includeWeather: true,
                compareSpecies,
                ...requestedRange,
                signal: controller.signal
            }),
            fetchDetectionsActivityHeatmapSpan(requestedSpan, controller.signal, undefined, requestedRange)
        ]);
        if (superseded()) return;
        const chartStarts = [
            leaderboardWindow?.start,
            timelineResult.status === 'fulfilled' ? timelineResult.value.window_start : null,
            heatmapResult.status === 'fulfilled' ? heatmapResult.value.window_start : null
        ];
        if (opensOnTheClock(requestedSpan) && !windowsAgree(chartStarts)) {
            if (attempt < MAX_DAY_RELOADS) return loadLeaderboardAttempt(attempt + 1);
            // Charts of another period or day are taken down, not left beside these rankings.
            timeline = null;
            activityHeatmap = null;
            chartsDayChanged = true;
            chartedCompareSpecies = null;
            logger.warn('Leaderboard charts answered for another day', { attempts: attempt + 1 });
        } else {
            commitCharts(timelineResult, heatmapResult, compareSpecies);
            if (refillWritesSettled !== refillWritesBeforeCharts && showRefills) void readRefillsAgain();
        }

        // A board whose charts could not be read for its day is not up to date.
        if (!error && !chartsDayChanged) leaderboardStale.touch();
        if (loadGeneration === leaderboardLoadGeneration) {
            loading = false;
            leaderboardAbortController = null;
            await tick();
            if (loadGeneration === leaderboardLoadGeneration) refreshHeight = 0;
        }
    }

    /** Midnight passed during every try: what was on screen stays, with a way to count the new day. */
    function refuseStraddledDay(loadGeneration: number): void {
        error = $_('leaderboard.today_changed', { default: 'The day changed while the Leaderboard was loading, so nothing new is shown. Retry to count the new day.' });
        logger.warn('Leaderboard answered for two days', { attempts: MAX_DAY_RELOADS + 1 });
        if (loadGeneration === leaderboardLoadGeneration) {
            loading = false;
            leaderboardAbortController = null;
        }
    }

    function commitCharts(
        timelineResult: PromiseSettledResult<DetectionsTimelineSpanResponse>,
        heatmapResult: PromiseSettledResult<DetectionsActivityHeatmapResponse>,
        compareSpecies: string[]
    ): void {
        hiddenDonutState = { theme: '', indices: [] };
        chartsDayChanged = false;
        refillStatus = null;
        commitTimeline(timelineResult, compareSpecies);

        if (heatmapResult.status === 'fulfilled') {
            activityHeatmap = heatmapResult.value;
        } else {
            activityHeatmap = null;
            if (isTransientRequestError(heatmapResult.reason)) {
                logger.warn('Leaderboard activity heatmap fetch failed (transient)', {
                    message: getErrorMessage(heatmapResult.reason)
                });
            } else {
                logger.error('Failed to load activity heatmap', heatmapResult.reason);
            }
        }
    }

    /** Puts a timeline answer on screen; a refill read asked for before it would bring back its old series. */
    function commitTimeline(result: PromiseSettledResult<DetectionsTimelineSpanResponse>, compareSpecies: string[]): void {
        hiddenTimelineSeries = [];
        refillReadGeneration += 1;
        refillsUnread = false;
        if (result.status === 'fulfilled') {
            timeline = result.value;
            chartedCompareSpecies = compareSpecies;
            return;
        }
        timeline = null;
        chartedCompareSpecies = null;
        if (isTransientRequestError(result.reason)) {
            logger.warn('Leaderboard timeline fetch failed (transient)', { message: getErrorMessage(result.reason) });
        } else {
            logger.error('Failed to load leaderboard timeline', result.reason);
        }
    }

    function dropTimelineRead(): void {
        timelineReadGeneration += 1;
        timelineAbortController?.abort();
        timelineAbortController = null;
    }

    /**
     * Include Unknown bird decides whether Unknown bird is one of the timeline's own series or part of
     * Other (#1176). The rankings, the composition and the heatmaps already hold Unknown bird, so only
     * the timeline is read again, and the rest of the page stays as it is.
     */
    function setIncludeUnknownBird(include: boolean): void {
        includeUnknownBird = include;
        // A load on its way may have chosen its compare species before the box changed.
        if (loading) {
            void loadLeaderboard();
            return;
        }
        void readTimelineForCompareSpecies();
    }

    async function readTimelineForCompareSpecies(): Promise<void> {
        dropTimelineRead();
        const compareSpecies = selectCompareSpecies(species);
        if (chartedCompareSpecies && sameSpeciesList(compareSpecies, chartedCompareSpecies)) return;
        const generation = timelineReadGeneration;
        const controller = new AbortController();
        timelineAbortController = controller;
        const requestedSpan = loadedSpan ?? span;
        const requestedRange = loadedCustomRange;
        const refillWritesBefore = refillWritesSettled;
        let result: PromiseSettledResult<DetectionsTimelineSpanResponse>;
        try {
            const value = await fetchDetectionsTimelineSpan(requestedSpan, {
                includeWeather: true,
                compareSpecies,
                ...(requestedRange ?? {}),
                signal: controller.signal
            });
            result = { status: 'fulfilled', value };
        } catch (reason) {
            result = { status: 'rejected', reason };
        }
        if (generation !== timelineReadGeneration || controller.signal.aborted) return;
        timelineAbortController = null;
        if (opensOnTheClock(requestedSpan) && result.status === 'fulfilled' && !windowsAgree([leaderboardWindow?.start, result.value.window_start])) {
            // The day turned since the rankings were read: the whole board is read for the new day.
            void loadLeaderboard();
            return;
        }
        commitTimeline(result, compareSpecies);
        if (refillWritesSettled !== refillWritesBefore && showRefills) void readRefillsAgain();
    }

    function sameSpeciesList(a: string[], b: string[]): boolean {
        return a.length === b.length && a.every((name, index) => name === b[index]);
    }

    async function loadSpeciesInfo(speciesName: string) {
        const cacheKey = getSpeciesInfoCacheKey(speciesName, speciesInfoLocale);
        if (
            !speciesName ||
            speciesName === "Unknown Bird" ||
            speciesInfoCache[cacheKey] ||
            speciesInfoPending[cacheKey]
        ) {
            return;
        }
        speciesInfoPending = { ...speciesInfoPending, [cacheKey]: true };
        // Three at a time, at the API client, which frees a slot while an answer waits for its language.
        try {
            const info = await fetchSpeciesInfo(speciesName, speciesInfoAbortController.signal);
            // A picture held in the language just left stands in until its new one arrives, so both are kept.
            speciesInfoCache = prunePictureCache({ ...speciesInfoCache, [cacheKey]: info }, [shownInfoLocale, speciesInfoLocale], MAX_SPECIES_INFO_CACHE_ENTRIES);
        } catch (error) {
            if (!(error instanceof Error && error.name === 'AbortError')) {
                logger.debug('Species portrait enrichment unavailable', { species: speciesName });
            }
        } finally {
            const { [cacheKey]: _discarded, ...rest } = speciesInfoPending;
            speciesInfoPending = rest;
        }
    }

    function formatDate(value?: string | null): string {
        if (!value) return '—';
        return formatDateTime(value);
    }

    /** A period's name; by default the one the rows on screen were counted over. */
    function spanLabel(period: string | undefined = shownSpan): string {
        if (period === 'today') return $_('leaderboard.sort_by_today', { default: 'Today' });
        if (period === 'day') return $_('leaderboard.sort_by_day');
        if (period === 'week') return $_('leaderboard.sort_by_week');
        if (period === 'month') return $_('leaderboard.sort_by_month');
        if (period === 'custom') return $_('events.filters.custom', { default: 'Custom' });
        return $_('leaderboard.sort_by_total');
    }

    function wallEyebrow(): string {
        return $_('leaderboard.wall_eyebrow', {
            values: { unit: showcaseCountLabel(2), window: selectedCountLabel() },
            default: 'Most {unit} · {window}'
        });
    }

    /**
     * The one window the page states, worded as the rankings word it: the span and its dates. The wall,
     * the rankings and the composition all count over it, so none of them names it differently.
     */
    function selectedCountLabel(): string {
        if (shownSpan === 'all') return $_('leaderboard.total_sightings');
        return `${spanLabel()} · ${formatRangeCompact(leaderboardWindow?.start, leaderboardWindow?.end)}`;
    }

    function bucketLabel(bucket?: DetectionsTimelineSpanResponse['bucket'] | null): string {
        if (bucket === 'hour') return $_('leaderboard.bucket_hour', { default: 'Hourly' });
        if (bucket === 'halfday') return $_('leaderboard.bucket_halfday', { default: 'AM/PM' });
        if (bucket === 'day') return $_('leaderboard.bucket_day', { default: 'Daily' });
        if (bucket === 'month') return $_('leaderboard.bucket_month', { default: 'Monthly' });
        return '—';
    }

    function formatShortDate(value?: string | null): string {
        if (!value) return '—';
        return formatShortDay(value) || '—';
    }

    function formatRangeCompact(start?: string | null, end?: string | null): string {
        if (!start || !end) return '—';
        return `${formatShortDate(start)}-${formatShortDate(end)}`;
    }

    /** The timeline's caption: how it is bucketed, its total, peak and average, and what it leaves out. */
    function timelineCaption(): string {
        const parts = [
            bucketLabel(timeline?.bucket),
            $_('common.chart_total', { values: { count: (timeline?.total_count ?? 0).toLocaleString() }, default: 'Total: {count}' }),
            `${$_('leaderboard.metric_peak', { default: 'Peak' })}: ${formatMetricValue(metricPeak())}`,
            `${$_('leaderboard.metric_avg', { default: 'Avg' })}: ${formatMetricValue(metricAvg())}`
        ];
        if (refillMarkers.length > 0) {
            parts.push($_('leaderboard.refill.caption', { values: { count: refillMarkers.length }, default: '{count, plural, one {# refill marked} other {# refills marked}}' }));
        }
        if (unidentifiedCount > 0 && !includeUnknownBird) {
            parts.push($_('leaderboard.includes_unidentified', { values: { count: unidentifiedCount.toLocaleString() }, default: 'including {count} not identified to species' }));
        }
        return parts.join(' · ');
    }

    function metricLabel(): string {
        return $_('leaderboard.metric_detections', { default: 'Captures' });
    }

    function metricValueFromPoint(point: DetectionsTimelineSpanResponse['points'][number]): number {
        return Math.max(0, Number(point.count ?? 0));
    }

    function formatMetricValue(value: number): string {
        if (!Number.isFinite(value)) return '—';
        return Math.round(value).toLocaleString();
    }

    function movingAverage(values: number[], windowSize: number): Array<number | null> {
        if (!values.length) return [];
        const out: Array<number | null> = [];
        for (let i = 0; i < values.length; i += 1) {
            const start = Math.max(0, i - windowSize + 1);
            const slice = values.slice(start, i + 1);
            if (!slice.length) {
                out.push(null);
                continue;
            }
            out.push(slice.reduce((sum, n) => sum + n, 0) / slice.length);
        }
        return out;
    }

    let timelinePoints = $derived(() => timeline?.points || []);
    /** Older days in range come from daily totals, which have no time of day for the heatmap. */
    const heatmapCountsStoredOnly = $derived(Boolean(timeline?.daily_totals?.totals_through));
    let metricValues = $derived(() => timelinePoints().map((p) => metricValueFromPoint(p)));
    let metricPeak = $derived(() => metricValues().length ? Math.max(...metricValues()) : 0);
    let metricAvg = $derived(() => metricValues().length
        ? metricValues().reduce((sum, n) => sum + n, 0) / metricValues().length
        : 0);
    let showRawSeries = $derived(trendMode !== 'smooth');
    let showSmoothSeries = $derived(trendMode !== 'off');
    let smoothedMetricValues = $derived(() => movingAverage(metricValues(), 7));
    let detectionUsesBars = $derived(() => {
        if (!showRawSeries) return false;
        if (chartViewMode === 'line') return false;
        if (chartViewMode === 'bar') return true;
        return span === 'week' || span === 'month' || (span === 'custom' && timeline?.bucket === 'day');
    });
    // Exposed at component scope so the template can adapt container height
    let isStackedChart = $derived(() => detectionUsesBars() && (timeline?.compare_series?.length ?? 0) > 0);
    let chartModeLabel = $derived(() => {
        if (chartViewMode === 'line') return $_('leaderboard.chart_line', { default: 'Line' });
        if (chartViewMode === 'bar') return $_('leaderboard.chart_bar', { default: 'Histogram' });
        return $_('leaderboard.chart_auto', { default: 'Auto' });
    });
    let isDark = $derived(() => themeStore.isDark);
    let isHighContrast = $derived(() => accessibilityApplied.highContrast);
    let weatherUnitSystem = $derived(
        resolveWeatherUnitSystem(
            settingsStore.settings?.location_weather_unit_system ?? authStore.locationWeatherUnitSystem,
            settingsStore.settings?.location_temperature_unit ?? authStore.locationTemperatureUnit
        )
    );
    let temperatureUnit = $derived(getTemperatureUnitForSystem(weatherUnitSystem));
    let windUnitLabel = $derived(
        weatherUnitSystem === 'imperial'
            ? $_('common.unit_mph', { default: 'mph' })
            : $_('common.unit_kmh', { default: 'km/h' })
    );
    let weatherByBucket = $derived(() => new Map((timeline?.weather ?? []).map((w) => [w.bucket_start, w] as const)));
    let hasWeather = $derived(() => !!(timeline?.weather && timeline.weather.length));
    let weatherOverlayEligible = $derived(() => {
        if (!timeline) return false;
        const startMs = Date.parse(timeline.window_start);
        const endMs = Date.parse(timeline.window_end);
        if (!Number.isFinite(startMs) || !Number.isFinite(endMs)) return false;
        const windowDays = Math.max(0, (endMs - startMs) / 86_400_000);
        return windowDays <= 31 && ['hour', 'halfday', 'day'].includes(timeline.bucket);
    });

    function convertTemperature(value: number | null | undefined) {
        if (value === null || value === undefined || Number.isNaN(value)) return null;
        if (temperatureUnit === 'fahrenheit') {
            return (value * 9) / 5 + 32;
        }
        return value;
    }

    type TimelineWeather = NonNullable<DetectionsTimelineSpanResponse['weather']>[number];
    function weatherValue(bucketStart: string, key: keyof TimelineWeather): number | null {
        const weather = weatherByBucket().get(bucketStart);
        const val = weather?.[key];
        if (val === undefined || val === null || Number.isNaN(val)) return null;
        return Number(val);
    }

    function bucketDurationMs(bucket?: DetectionsTimelineSpanResponse['bucket'] | null): number {
        if (bucket === 'hour') return 60 * 60 * 1000;
        if (bucket === 'halfday') return 12 * 60 * 60 * 1000;
        if (bucket === 'day') return 24 * 60 * 60 * 1000;
        // Monthly buckets vary; use a safe 30-day approximation for annotation width.
        return 30 * 24 * 60 * 60 * 1000;
    }

    let rainBandAnnotations = $derived(() => {
        if (!showPrecip || !hasWeather()) return [];
        const points = timelinePoints();
        if (!points.length) return [];
        const duration = bucketDurationMs(timeline?.bucket);
        const annotations: Array<{ x: number; x2: number; fillColor: string; opacity: number; borderColor: string }> = [];
        for (let i = 0; i < points.length; i += 1) {
            const bucketStart = points[i].bucket_start;
            const start = Date.parse(bucketStart);
            if (!Number.isFinite(start)) continue;
            const next = points[i + 1]?.bucket_start ? Date.parse(points[i + 1].bucket_start) : NaN;
            const end = Number.isFinite(next) ? next : (start + duration);
            const intensity = bucketPrecipitation(weatherValue(bucketStart, 'rain_total'), weatherValue(bucketStart, 'snow_total'), weatherValue(bucketStart, 'precip_total'));
            if (intensity <= 0) continue;
            // From the key's Low (0.1) to its High (0.3), so a band reads against the swatch beside it.
            const alpha = Math.min(0.3, 0.1 + (intensity * 0.1));
            annotations.push({
                x: start,
                x2: end,
                fillColor: rainBand(alpha),
                opacity: 0.85,
                borderColor: rainBand(0.12)
            });
        }
        return annotations;
    });

    const shownRefills = $derived<TimelineRefill[]>(showRefills && !refillsUnread ? (timeline?.refills ?? []) : []);
    const latestRefill = $derived<TimelineRefill | null>(showRefills && !refillsUnread ? (timeline?.latest_refill ?? null) : null);
    const refillBucketStarts = $derived(timelinePoints().map((point) => point.bucket_start).filter((start) => Number.isFinite(Date.parse(start))));
    const refillMarkers = $derived.by(() => {
        const lastStart = refillBucketStarts.at(-1);
        const lastEnd = lastStart && timeline ? nextBucketStart(lastStart, timeline.bucket as TimelineBucket, Intl.DateTimeFormat().resolvedOptions().timeZone) : null;
        if (!timeline || lastEnd === null) return [];
        return placeRefills(refillBucketStarts, timeline.window_start, timeline.window_end, new Date(lastEnd).toISOString(), shownRefills);
    });

    /** "Last refilled 3 days ago (birdcam), 25 Nov 09:15." or why there is no such line. */
    const lastRefillLine = $derived.by(() => {
        if (refillsUnread) {
            return $_('leaderboard.refill.unread', { default: 'The refills could not be read again, so they are not shown. Read them again, or reload the page.' });
        }
        if (!latestRefill) {
            return $_('leaderboard.refill.none', { default: 'No refill recorded yet. Record one when you fill a feeder, and it is marked on this chart.' });
        }
        const age = refillAge(latestRefill.refilled_at, Date.now());
        const ageText = !age || age.count === 0
            ? $_('leaderboard.refill.age_now', { default: 'just now' })
            : $_(`leaderboard.refill.age_${age.unit}`, { values: { count: age.count }, default: age.unit === 'days' ? '{count, plural, one {# day ago} other {# days ago}}' : age.unit === 'hours' ? '{count, plural, one {# hour ago} other {# hours ago}}' : '{count, plural, one {# minute ago} other {# minutes ago}}' });
        const when = formatDateTime(latestRefill.refilled_at);
        return latestRefill.camera_name
            ? $_('leaderboard.refill.last_camera', { values: { age: ageText, camera: latestRefill.camera_name, when }, default: 'Last refilled {age} ({camera}), {when}.' })
            : $_('leaderboard.refill.last', { values: { age: ageText, when }, default: 'Last refilled {age}, {when}.' });
    });

    /**
     * After every refill write, the active timeline is read once more and its refills, its newest
     * refill and its window replace what was on screen: the page never works out for itself what a
     * write changed. An answer superseded by a newer read, a reload or another session is dropped.
     */
    async function readRefillsAgain(): Promise<boolean> {
        const current = timeline;
        if (!current) return false;
        const generation = ++refillReadGeneration;
        const session = authStore.sessionGeneration;
        try {
            const fresh = await fetchDetectionsTimelineSpan(current.span as LeaderboardSpan, {
                includeWeather: true,
                compareSpecies: (current.compare_series ?? []).map((series) => series.species),
                ...(loadedCustomRange ?? {})
            });
            if (generation !== refillReadGeneration || session !== authStore.sessionGeneration) return false;
            if (opensOnTheClock(current.span) && !windowsAgree([leaderboardWindow?.start, fresh.window_start])) {
                // The day turned while the owner wrote: the whole board is read for the new day.
                void loadLeaderboard();
                return false;
            }
            timeline = fresh;
            refillsUnread = false;
            return true;
        } catch (error) {
            if (generation !== refillReadGeneration) return false;
            logger.warn('Refills could not be read again after a write', { message: getErrorMessage(error) });
            refillsUnread = true;
            return false;
        }
    }

    async function readRefillsOnRequest(): Promise<void> {
        if (refillBusy) return;
        refillBusy = true;
        try {
            await readRefillsAgain();
        } finally {
            refillBusy = false;
        }
    }

    async function refillRecorded(result: FeederRefillRecorded): Promise<void> {
        recordingRefill = false;
        refillWritesSettled += 1;
        refillBusy = true;
        const session = authStore.sessionGeneration;
        try {
            const read = await readRefillsAgain();
            if (session !== authStore.sessionGeneration) return;
            const when = formatDateTime(result.refill.refilled_at);
            if (result.outcome === 'within_cooldown') {
                refillStatus = $_('leaderboard.refill.within_cooldown', { values: { when }, default: 'A refill of this feeder was already recorded for {when}, within 15 minutes of this one, so nothing new was added.' });
            } else if (result.outcome === 'same_event') {
                refillStatus = $_('leaderboard.refill.same_event', { values: { when }, default: 'This refill was already recorded for {when}, so nothing new was added.' });
            } else if (read && !shownRefills.some((refill) => refill.id === result.refill.id)) {
                refillStatus = $_('leaderboard.refill.recorded_outside', { values: { when }, default: 'Refill recorded for {when}. It falls outside this window, so this chart does not mark it.' });
            } else {
                refillStatus = $_('leaderboard.refill.recorded', { values: { when }, default: 'Refill recorded for {when}.' });
            }
        } finally {
            refillBusy = false;
        }
    }

    /** The connection failed after the request left, so the server may have stored the refill. */
    async function refillUnconfirmed(): Promise<void> {
        recordingRefill = false;
        refillWritesSettled += 1;
        refillBusy = true;
        try {
            await readRefillsAgain();
            refillStatus = $_('leaderboard.refill.record_unconfirmed', { default: 'YA-WAMF did not confirm the refill. The list shows what is saved; record it again only if it is missing.' });
        } finally {
            refillBusy = false;
        }
    }

    async function removeRefill(refill: TimelineRefill): Promise<void> {
        if (refillBusy) return;
        const when = formatDateTime(refill.refilled_at);
        const session = authStore.sessionGeneration;
        const confirmed = await confirmDialog.request({
            title: $_('leaderboard.refill.delete_title', { default: 'Delete this refill?' }),
            message: $_('leaderboard.refill.delete_message', { values: { when }, default: 'The refill at {when} is removed for good and leaves the chart. Record it again if you need it back.' }),
            confirmLabel: $_('leaderboard.refill.delete_confirm', { default: 'Delete refill' }),
            tone: 'danger'
        });
        // The answer can come after a sign-out, a session change or another write.
        if (!confirmed || refillBusy || !showRefills || session !== authStore.sessionGeneration) return;
        refillBusy = true;
        try {
            let message: string;
            try {
                await deleteRefill(refill.id);
                message = $_('leaderboard.refill.deleted', { values: { when }, default: 'The refill at {when} was deleted.' });
            } catch (error) {
                if (error instanceof ApiRequestError && error.status === 403) {
                    refillStatus = $_('leaderboard.refill.delete_forbidden', { default: 'Only the owner can delete refills. Sign in again, then delete it.' });
                    return;
                }
                logger.warn('Refill delete was not confirmed', { message: getErrorMessage(error) });
                message = error instanceof ApiRequestError && error.status === 404
                    ? $_('leaderboard.refill.already_deleted', { values: { when }, default: 'The refill at {when} had already been deleted.' })
                    : error instanceof ApiRequestError && error.status < 500
                        ? $_('leaderboard.refill.delete_failed', { values: { when }, default: 'The refill at {when} was not deleted. Check that YA-WAMF can be reached, then delete it again.' })
                        : $_('leaderboard.refill.delete_unconfirmed', { values: { when }, default: 'YA-WAMF did not confirm the delete of the refill at {when}. The list shows what is saved.' });
            }
            refillWritesSettled += 1;
            if (session !== authStore.sessionGeneration) return;
            await readRefillsAgain();
            refillStatus = message;
        } finally {
            refillBusy = false;
        }
    }

    let chartOptions = $derived((): MixedCanvasChartConfig => {
        const points = timelinePoints();
        const indexedPoints = points
            .map((point, idx) => {
                const x = Date.parse(point.bucket_start);
                if (!Number.isFinite(x)) return null;
                return { point, idx, x };
            })
            .filter(
                (entry): entry is {
                    point: DetectionsTimelineSpanResponse['points'][number];
                    idx: number;
                    x: number;
                } => !!entry
            );

        const series: Array<{
            name: string;
            qualifier?: string;
            type: 'bar' | 'area' | 'line';
            color: string;
            data: Array<{ x: number; y: number | null }>;
        }> = [];
        const isBlueTit = themeStore.colorTheme === 'bluetit';
        const primaryColor = isBlueTit ? '#2563eb' : '#16a34a';
        const smoothColor = isBlueTit ? '#1d4ed8' : '#0f766e';
        const primaryName = metricLabel();
        const smoothName = $_('leaderboard.metric_smooth', { default: 'Smoothed' });

        const rawData = indexedPoints.map(({ point, x }) => ({
            x,
            y: metricValueFromPoint(point)
        }));
        const smoothData = indexedPoints.map(({ idx, x }) => ({
            x,
            y: smoothedMetricValues()[idx] ?? null
        }));
        const isStacked = detectionUsesBars() && (timeline?.compare_series?.length ?? 0) > 0;

        if (showRawSeries) {
            if (isStacked && timeline?.compare_series?.length) {
                // The compare series are requested by scientific name where one exists, so name them by both keys.
                const displayNames = new Map(
                    processedSpecies().flatMap((item) => [
                        [item.species, item.displayName] as const,
                        ...(item.scientific_name ? [[item.scientific_name, item.displayName] as const] : [])
                    ])
                );
                const compareEntries = timeline.compare_series;
                const compareMaps = compareEntries.map((entry) =>
                    new Map(
                        (entry.points || []).map((point) => [
                            point.bucket_start,
                            Math.max(0, Number(point.count ?? 0))
                        ] as const)
                    )
                );
                compareEntries.forEach((entry, idx) => {
                    series.push({
                        name: displayNames.get(entry.species) ?? entry.species,
                        qualifier: entry.species,
                        type: 'bar',
                        color: speciesKeyColor(entry.species, speciesSlot(), isDark(), isHighContrast()),
                        data: indexedPoints.map(({ point, x }) => ({
                            x,
                            y: compareMaps[idx].get(point.bucket_start) ?? 0
                        }))
                    });
                });
                const otherData = indexedPoints.map(({ point, x }) => {
                    const total = metricValueFromPoint(point);
                    const compareSum = compareMaps.reduce((sum, m) => sum + (m.get(point.bucket_start) ?? 0), 0);
                    return { x, y: Math.max(0, total - compareSum) };
                });
                if (otherData.some((p) => p.y > 0)) {
                    series.push({
                        name: $_('leaderboard.other_species', { default: 'Other' }),
                        type: 'bar',
                        color: otherSeriesColor(isDark()),
                        data: otherData
                    });
                }
            } else {
                series.push({
                    name: primaryName,
                    type: detectionUsesBars() ? 'bar' : 'area',
                    color: primaryColor,
                    data: rawData
                });
            }
        }

        if (showSmoothSeries && !isStacked) {
            series.push({
                name: smoothName,
                type: 'line',
                color: smoothColor,
                data: smoothData
            });
        }

        if (!series.length) {
            series.push({
                name: primaryName,
                type: 'line',
                color: primaryColor,
                data: rawData
            });
        }

        const labels = indexedPoints.map(({ point }) => point.label);
        const seriesLabels = distinctSeriesLabels(series);
        const datasets: ChartDataset<'bar' | 'line', number[]>[] = series.map((item, seriesIndex) => {
            const isBar = item.type === 'bar';
            return {
                type: isBar ? 'bar' : 'line',
                label: seriesLabels[seriesIndex],
                data: item.data.map((point) => point.y ?? NaN),
                backgroundColor: isBar ? item.color : (item.type === 'area' ? `${item.color}33` : item.color),
                borderColor: item.color,
                borderWidth: isBar ? 0 : 2,
                borderRadius: isBar ? 4 : 0,
                barPercentage: 0.8,
                categoryPercentage: 0.9,
                maxBarThickness: 72,
                fill: item.type === 'area',
                tension: isBar ? 0 : 0.32,
                pointRadius: 0,
                pointHoverRadius: 4,
                borderDash: item.name === smoothName ? [5, 4] : [],
                order: isBar ? 2 : 1,
                hidden: hiddenTimelineSeries.includes(seriesLabels[seriesIndex])
            };
        });
        const rainBands = rainBandAnnotations();
        const rainCells = indexedPoints.flatMap(({ x }, index) => {
            const band = rainBands.find((item) => x >= item.x && x < item.x2);
            return band ? [{ index, color: band.fillColor }] : [];
        });
        const rainPlugin: Plugin<'bar' | 'line'> = {
            id: 'leaderboardRainBands',
            beforeDatasetsDraw(chart) {
                const xScale = chart.scales.x;
                if (!xScale || !rainCells.length) return;
                const { ctx, chartArea } = chart;
                const gap = indexedPoints.length > 1
                    ? Math.abs(xScale.getPixelForValue(1) - xScale.getPixelForValue(0))
                    : chartArea.width;
                ctx.save();
                for (const { index, color } of rainCells) {
                    ctx.fillStyle = color;
                    const center = xScale.getPixelForValue(index);
                    ctx.fillRect(Math.max(chartArea.left, center - gap / 2), chartArea.top,
                        Math.min(gap, chartArea.right - Math.max(chartArea.left, center - gap / 2)), chartArea.height);
                }
                ctx.restore();
            }
        };
        const markers = refillMarkers;
        const refillPlugin: Plugin<'bar' | 'line'> = {
            id: 'leaderboardRefills',
            afterDatasetsDraw(chart) {
                const xScale = chart.scales.x;
                if (!xScale || !markers.length) return;
                const { ctx, chartArea } = chart;
                const gap = indexedPoints.length > 1
                    ? Math.abs(xScale.getPixelForValue(1) - xScale.getPixelForValue(0))
                    : chartArea.width;
                const ink = refillInk();
                ctx.save();
                ctx.strokeStyle = ink;
                ctx.fillStyle = ink;
                ctx.lineWidth = 2;
                for (const { index, fraction } of markers) {
                    const x = Math.min(chartArea.right - 1, Math.max(chartArea.left + 1, xScale.getPixelForValue(index) - gap / 2 + fraction * gap));
                    ctx.setLineDash([4, 3]);
                    ctx.beginPath();
                    ctx.moveTo(x, chartArea.top + 7);
                    ctx.lineTo(x, chartArea.bottom);
                    ctx.stroke();
                    ctx.setLineDash([]);
                    ctx.beginPath();
                    ctx.moveTo(x - 5, chartArea.top);
                    ctx.lineTo(x + 5, chartArea.top);
                    ctx.lineTo(x, chartArea.top + 7);
                    ctx.closePath();
                    ctx.fill();
                }
                ctx.restore();
            }
        };
        const unknownDatasetIndex = series.findIndex((item) => item.type === 'bar' && isUnknownBirdSpecies(item.qualifier));
        const unknownHatchPlugin = unknownBarHatchPlugin(unknownDatasetIndex, unknownHatchStroke(isDark(), isHighContrast()));
        const gridColor = isDark() ? 'rgba(148,163,184,0.12)' : 'rgba(148,163,184,0.2)';
        const textColor = isDark() ? '#94a3b8' : '#64748b';
        return {
            type: detectionUsesBars() ? 'bar' : 'line',
            data: { labels, datasets },
            plugins: [rainPlugin, unknownHatchPlugin, refillPlugin],
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: prefersReducedMotion()
                    ? false : { duration: 300 },
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            title: (items) => indexedPoints[items[0]?.dataIndex]?.point.label ?? '',
                            label: (item) => {
                                return `${item.dataset.label ?? ''}: ${formatMetricValue(item.parsed.y ?? 0)}`;
                            },
                            footer: (items) => timelineTooltipFooter(
                                items,
                                isStacked,
                                (total) => $_('leaderboard.tooltip_total_captures', {
                                    values: { count: formatMetricValue(total) },
                                    default: 'Total captures: {count}'
                                })
                            )
                        }
                    }
                },
                scales: {
                    x: {
                        stacked: isStacked,
                        // Inner alignment keeps the end labels inside the plot, so its width matches the weather charts below.
                        ticks: { color: textColor, maxTicksLimit: 6, maxRotation: 0, align: 'inner' },
                        grid: { display: false }
                    },
                    y: {
                        stacked: isStacked,
                        beginAtZero: true,
                        // Captures are whole: steps of a half on a quiet or empty day read "0 0 1 1".
                        ticks: { color: textColor, precision: 0, callback: (value) => formatMetricValue(Number(value)) },
                        grid: { color: gridColor },
                        afterFit: alignValueAxis
                    }
                }
            }
        };

    });

    // Every chart in the timeline stack reserves the same width for its value axis, so the plot
    // areas line up and a temperature under a bar sits on the same bucket.
    function alignValueAxis(scale: { width: number }) {
        scale.width = 64;
    }

    type WeatherPanel = { key: 'temperature' | 'wind'; title: string; config: CanvasChartConfig; format: (value: number) => string };
    // Weather gets its own small charts under the detections rather than a second y-axis on them:
    // two scales on one plot invite reading a coincidence of heights as a relationship.
    let weatherPanels = $derived((): WeatherPanel[] => {
        if (!timeline || !hasWeather()) return [];
        const points = timelinePoints().filter((point) => Number.isFinite(Date.parse(point.bucket_start)));
        const labels = points.map((point) => point.label);
        const gridColor = isDark() ? 'rgba(148,163,184,0.12)' : 'rgba(148,163,184,0.2)';
        const textColor = isDark() ? '#94a3b8' : '#64748b';
        const reduced = prefersReducedMotion();
        const lineColor = isDark() ? '#cbd5e1' : '#475569';
        const panel = (
            key: WeatherPanel['key'],
            title: string,
            values: Array<number | null>,
            format: (value: number) => string
        ): WeatherPanel | null => {
            if (!values.some((value) => value !== null)) return null;
            return {
                key,
                title,
                format,
                config: {
                    type: 'line',
                    data: {
                        labels,
                        datasets: [{
                            label: title,
                            data: values.map((value) => value ?? NaN),
                            borderColor: lineColor,
                            backgroundColor: lineColor,
                            borderWidth: 2,
                            pointRadius: 0,
                            pointHoverRadius: 4,
                            tension: 0.32,
                            spanGaps: true
                        }]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        animation: reduced ? false : { duration: 300 },
                        interaction: { mode: 'index', intersect: false },
                        plugins: {
                            legend: { display: false },
                            tooltip: { callbacks: { label: (item) => `${title}: ${format(item.parsed.y ?? 0)}` } }
                        },
                        scales: {
                            // Bars sit centred in their bucket; the line must use the same offset to share x.
                            x: { offset: detectionUsesBars(), ticks: { display: false }, grid: { display: false } },
                            y: {
                                ticks: { color: textColor, maxTicksLimit: 3, callback: (value) => format(Number(value)) },
                                grid: { color: gridColor },
                                afterFit: alignValueAxis
                            }
                        }
                    }
                }
            };
        };
        return [
            showTemperature
                ? panel(
                    'temperature',
                    $_('leaderboard.temperature'),
                    points.map((point) => convertTemperature(weatherValue(point.bucket_start, 'temp_avg'))),
                    (value) => formatTemperature(value, temperatureUnit as TemperatureUnit)
                )
                : null,
            showWind
                ? panel(
                    'wind',
                    $_('leaderboard.wind_avg'),
                    points.map((point) => convertWindSpeed(weatherValue(point.bucket_start, 'wind_avg'), weatherUnitSystem)),
                    (value) => `${Math.round(value)}\u00a0${windUnitLabel}`
                )
                : null
        ].filter((item): item is WeatherPanel => item !== null);
    });

    // Named species keep the same colour slot across the timeline, composition chart and capture
    // wall regardless of Include Unknown bird; Unknown bird always uses its own neutral colour.
    let speciesSlot = $derived(() => buildSpeciesSlotMap(species));
    let timelineLegend = $derived(() =>
        (chartOptions().data.datasets ?? []).map((dataset, index) => ({
            label: String(dataset.label ?? ''),
            color: String(dataset.borderColor ?? ''),
            dashed: ((dataset as { borderDash?: number[] }).borderDash?.length ?? 0) > 0,
            line: dataset.type === 'line',
            hatched: isStackedChart() && isUnknownBirdSpecies(timeline?.compare_series?.[index]?.species)
        }))
    );
    function toggleTimelineSeries(name: string) {
        hiddenTimelineSeries = hiddenTimelineSeries.includes(name)
            ? hiddenTimelineSeries.filter((item) => item !== name)
            : [...hiddenTimelineSeries, name];
    }

    function weekdayLabel(dayOfWeek: number): string {
        if (dayOfWeek === 1) return $_('leaderboard.weekday_mon', { default: 'Mon' });
        if (dayOfWeek === 2) return $_('leaderboard.weekday_tue', { default: 'Tue' });
        if (dayOfWeek === 3) return $_('leaderboard.weekday_wed', { default: 'Wed' });
        if (dayOfWeek === 4) return $_('leaderboard.weekday_thu', { default: 'Thu' });
        if (dayOfWeek === 5) return $_('leaderboard.weekday_fri', { default: 'Fri' });
        if (dayOfWeek === 6) return $_('leaderboard.weekday_sat', { default: 'Sat' });
        return $_('leaderboard.weekday_sun', { default: 'Sun' });
    }



    let donutSeries = $derived(() => {
        const slices = buildCompositionSlices(sortedSpecies(), $_('leaderboard.other_species', { default: 'Other' }));
        if (!slices.length) return { labels: [] as string[], series: [] as number[], keys: [] as Array<string | null> };
        const names: SeriesName[] = slices.map((slice) => ({ name: slice.name, qualifier: slice.qualifier }));
        return {
            labels: distinctSeriesLabels(names),
            series: slices.map((slice) => slice.value),
            keys: slices.map((slice) => slice.key)
        };
    });
    // Each chart as a table, built from what the chart draws (its labels, visible series and
    // weather), so the equivalent record follows the window, the series shown and the overlays.
    const figureValue = (value: number): string => value.toLocaleString(undefined, { maximumFractionDigits: 1 });
    const timelineTable = $derived.by(() => {
        if (!timeline?.points?.length) return { columns: [], rows: [] };
        const config = chartOptions();
        const series: ChartSeries[] = config.data.datasets.map((dataset) => ({ label: String(dataset.label ?? ''), data: dataset.data, hidden: Boolean(dataset.hidden) }));
        const weather: ChartSeries[] = weatherPanels().map((panel) => ({ label: panel.title, data: (panel.config.data.datasets[0]?.data ?? []) as number[], format: panel.format }));
        // The rain bands as a column, from the same per-bucket readings, on the chart's own buckets.
        if (showPrecip && hasWeather()) {
            const buckets = timelinePoints().filter((point) => Number.isFinite(Date.parse(point.bucket_start)));
            weather.push({
                label: $_('leaderboard.show_precip', { default: 'Precipitation' }),
                data: buckets.map((point) => {
                    const readings = [weatherValue(point.bucket_start, 'rain_total'), weatherValue(point.bucket_start, 'snow_total'), weatherValue(point.bucket_start, 'precip_total')];
                    return readings.every((reading) => reading === null) ? Number.NaN : bucketPrecipitation(readings[0], readings[1], readings[2]);
                }),
                format: (value) => formatPrecipitation(value, weatherUnitSystem, { metric: $_('common.unit_mm', { default: 'mm' }), imperial: $_('common.unit_in', { default: 'in' }) })
            });
        }
        const table = chartTable($_('common.period', { default: 'Period' }), (config.data.labels ?? []).map(String), [...series, ...weather], figureValue);
        // A week or month buckets by day, so a marker sits on a day; the table carries each refill's exact time.
        if (!refillMarkers.length) return table;
        const perBucket = refillsPerBucket(refillMarkers, table.rows.length);
        const refillTime = (refill: TimelineRefill): string => {
            const at = timeline?.bucket === 'month' ? formatDateTime(refill.refilled_at) : formatTime(refill.refilled_at);
            return refill.camera_name ? `${at} (${refill.camera_name})` : at;
        };
        return {
            columns: [...table.columns, $_('leaderboard.refill.table_column', { default: 'Refills' })],
            rows: table.rows.map((row, index) => [...row, (perBucket[index] ?? []).map(refillTime).join(', ')])
        };
    });
    const heatmapTable = $derived(
        weekdayHourTable(shownHeatmap?.cells ?? [], { day: $_('leaderboard.heatmap_day_column', { default: 'Day' }), weekday: weekdayLabel, hour: formatHour })
    );
    const compositionTable = $derived.by(() => {
        const { labels, series } = donutSeries();
        return shareTable(
            [
                $_('leaderboard.species', { default: 'Species' }),
                countsAreVisits ? $_('leaderboard.metric_visits', { default: 'Visits' }) : $_('leaderboard.metric_detections', { default: 'Captures' }),
                $_('leaderboard.table_share', { default: 'Share' })
            ],
            labels,
            series,
            hiddenDonutSpecies,
            (value) => value.toLocaleString()
        );
    });

    function donutColor(index: number): string {
        return speciesKeyColor(donutSeries().keys[index], speciesSlot(), isDark(), isHighContrast());
    }
    let donutHasData = $derived(() => donutSeries().series.some((v) => v > 0));
    let donutChartOptions = $derived((): CanvasChartConfig => {
        const { labels, series, keys } = donutSeries();
        const totalLabel = countsAreVisits
            ? $_('leaderboard.metric_visits', { default: 'Visits' })
            : $_('leaderboard.metric_detections', { default: 'Captures' });
        const unknownSliceIndex = keys.findIndex((key) => isUnknownBirdSpecies(key));
        const unknownHatch = unknownDoughnutHatchPlugin(unknownSliceIndex, unknownHatchStroke(isDark(), isHighContrast()));
        const centerTotal = doughnutInsightPlugin('leaderboardCenterTotal', series, totalLabel, isDark());
        return {
            type: 'doughnut',
            data: {
                labels,
                datasets: [{ data: series, backgroundColor: labels.map((_, index) => donutColor(index)), borderColor: isHighContrast() ? '#000000' : isDark() ? '#0a1225' : '#ffffff', borderWidth: 2 }]
            },
            plugins: [unknownHatch, centerTotal],
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: prefersReducedMotion()
                    ? false : { duration: 250 },
                cutout: '62%',
                plugins: {
                    legend: { display: false },
                    tooltip: { callbacks: { label: (item) => `${item.label}: ${Number(item.raw).toLocaleString()} ${totalLabel.toLowerCase()}` } }
                }
            }
        };
    });

    const relativeUnits: Array<[Intl.RelativeTimeFormatUnit, number]> = [
        ['day', 86_400_000],
        ['hour', 3_600_000],
        ['minute', 60_000]
    ];
    function formatRelative(value?: string | null): string {
        if (!value) return '—';
        const at = Date.parse(value);
        if (!Number.isFinite(at)) return '—';
        const elapsed = at - Date.now();
        const format = new Intl.RelativeTimeFormat(($locale || 'en') as string, { numeric: 'auto', style: 'short' });
        for (const [unit, size] of relativeUnits) {
            if (Math.abs(elapsed) >= size || unit === 'minute') return format.format(Math.round(elapsed / size), unit);
        }
        return formatDate(value);
    }

    function trendTone(row: LeaderboardTableRow): string {
        const delta = deltaForMode(row, sourceMode) ?? 0;
        if (delta > 0) return 'text-status-ok';
        if (delta < 0) return 'text-status-fail';
        return 'text-muted';
    }
    function trendGlyph(row: LeaderboardTableRow): string {
        const delta = deltaForMode(row, sourceMode) ?? 0;
        return delta > 0 ? '▲' : delta < 0 ? '▼' : '';
    }

    function stableStringify(value: unknown): string {
        if (value === null || typeof value !== 'object') {
            return JSON.stringify(value);
        }
        if (Array.isArray(value)) {
            return `[${value.map(stableStringify).join(',')}]`;
        }
        const record = value as Record<string, unknown>;
        const keys = Object.keys(record).sort();
        return `{${keys.map((key) => `${JSON.stringify(key)}:${stableStringify(record[key])}`).join(',')}}`;
    }

    async function computeConfigKey(config: Record<string, unknown>): Promise<string> {
        const raw = stableStringify(config);
        const subtle = globalThis.crypto?.subtle;
        if (subtle && globalThis.isSecureContext) {
            const data = new TextEncoder().encode(raw);
            const hash = await subtle.digest('SHA-256', data);
            return Array.from(new Uint8Array(hash)).map((b) => b.toString(16).padStart(2, '0')).join('');
        }
        let hash = 5381;
        for (let i = 0; i < raw.length; i += 1) {
            hash = ((hash << 5) + hash) + raw.charCodeAt(i);
            hash |= 0;
        }
        return `fallback-${Math.abs(hash)}`;
    }

    function sleep(ms: number) {
        return new Promise((resolve) => setTimeout(resolve, ms));
    }

    function buildLeaderboardConfig() {
        return {
            span,
            includeUnknownBird,
            trend_mode: trendMode,
            chart_view_mode: chartViewMode,
            chart_detection_type: detectionUsesBars() ? 'bar' : 'line',
            bucket: timeline?.bucket ?? null,
            window_start: timeline?.window_start ?? null,
            window_end: timeline?.window_end ?? null,
            total_count: timeline?.total_count ?? 0,
            points: timeline?.points?.length ?? 0,
            ...buildLeaderboardAnalysisPromptConfig({
                timeframe: `${spanLabel(timelineSpan)} (${formatRangeCompact(timeline?.window_start, timeline?.window_end)})`,
                metricLabel: metricLabel(),
                bucketLabel: bucketLabel(timeline?.bucket),
                trendMode,
                chartDetectionType: detectionUsesBars() ? 'bar' : 'line',
                timeline,
            })
        };
    }

    async function refreshLeaderboardAnalysis() {
        if (!timeline || !canUseLeaderboardAnalysis) return;
        leaderboardAnalysisError = null;
        const config = buildLeaderboardConfig();
        const key = await computeConfigKey(config);
        if (leaderboardConfigKey === key && leaderboardAnalysis) return;
        leaderboardConfigKey = key;
        try {
            const result = await fetchLeaderboardAnalysis(key);
            leaderboardAnalysis = result.analysis;
            leaderboardAnalysisTimestamp = result.analysis_timestamp;
        } catch {
            leaderboardAnalysis = null;
            leaderboardAnalysisTimestamp = null;
        }
    }

    $effect(() => {
        if (!timeline) return;
        const _deps = [
            span,
            includeUnknownBird,
            chartViewMode,
            trendMode,
            timeline.bucket,
            timeline.window_start,
            timeline.window_end,
            timeline.total_count
        ];
        void refreshLeaderboardAnalysis();
    });

    async function runLeaderboardAnalysis(force = false) {
        if (!canUseLeaderboardAnalysis) return;
        if (!chartEl) return;
        if (!timeline?.points?.length) return;
        leaderboardAnalysisLoading = true;
        leaderboardAnalysisError = null;
        try {
            const config = buildLeaderboardConfig();
            await tick();
            await sleep(200);
            const key = await computeConfigKey(config);
            leaderboardConfigKey = key;
            const chartInstance = (chartEl as HTMLCanvasElement & { __chartjs?: unknown }).__chartjs;
            const imageBase64 = chartInstance ? chartEl.toDataURL('image/png') : null;
            if (!imageBase64) {
                throw new Error('Unable to capture chart image');
            }
            const result = await analyzeLeaderboardGraph({
                config,
                image_base64: imageBase64,
                force,
                config_key: key
            });
            leaderboardAnalysis = result.analysis;
            leaderboardAnalysisTimestamp = result.analysis_timestamp;
        } catch (e) {
            leaderboardAnalysisError = getErrorMessage(e) || 'Failed to analyze chart';
        } finally {
            await tick();
            await sleep(150);
            leaderboardAnalysisLoading = false;
        }
    }

    type AiBlock = { type: 'heading' | 'paragraph'; text: string };

    function parseAiAnalysis(text: string): AiBlock[] {
        if (!text) return [];
        const lines = text
            .split('\n')
            .map((line) => line.trim())
            .filter(Boolean);

        const blocks: AiBlock[] = [];

        for (const line of lines) {
            const headingMatch = line.match(/^#{1,6}\s+(.*)$/);
            if (headingMatch) {
                blocks.push({ type: 'heading', text: headingMatch[1] });
                continue;
            }

            const listMatch = line.match(/^[-*•]\s+(.*)$/);
            if (listMatch) {
                const last = blocks[blocks.length - 1];
                if (last?.type === 'paragraph') {
                    last.text = `${last.text} ${listMatch[1]}`.trim();
                } else {
                    blocks.push({ type: 'paragraph', text: listMatch[1] });
                }
                continue;
            }
            blocks.push({ type: 'paragraph', text: line });
        }

        return blocks;
    }

    let leaderboardAiBlocks = $derived(() => (leaderboardAnalysis ? parseAiAnalysis(leaderboardAnalysis) : []));
</script>

<!-- The owner's refill line, actions and list (#946), under the timeline. Directly under the empty
     state it takes that state's rule instead of drawing a second one. -->
{#snippet refillPanel(ruleAbove: boolean)}
                    <div class="mt-4 pt-4 {ruleAbove ? 'border-t border-line' : ''}" data-leaderboard-refills>
                        <div class="flex flex-wrap items-center justify-between gap-3">
                            <p class="min-w-0 flex-1 basis-64 text-sm text-ink" data-leaderboard-last-refill>{lastRefillLine}</p>
                            {#if refillsUnread}
                                <button type="button" class="btn btn-secondary min-h-11 px-3 text-xs" disabled={refillBusy} onclick={() => void readRefillsOnRequest()} data-leaderboard-read-refills>
                                    {$_('leaderboard.refill.read_again', { default: 'Read refills again' })}
                                </button>
                            {/if}
                            <button type="button" class="btn btn-secondary min-h-11 px-3 text-xs" disabled={refillBusy} aria-busy={refillBusy} onclick={() => (recordingRefill = true)} data-leaderboard-record-refill>
                                {$_('leaderboard.refill.record', { default: 'Record a refill' })}
                            </button>
                        </div>
                        <p class="mt-2 text-sm text-muted" role="status" data-leaderboard-refill-status>{refillStatus ?? ''}</p>
                        {#if shownRefills.length > 0}
                            <details class="group/refills mt-2" data-leaderboard-refill-list>
                                <summary class="inline-flex min-h-11 cursor-pointer list-none items-center gap-1.5 rounded-lg text-xs font-semibold text-accent-ink focus-ring">
                                    <svg class="h-3.5 w-3.5 transition-transform group-open/refills:rotate-90 motion-reduce:transition-none" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                        <path d="M6 4l4 4-4 4" />
                                    </svg>
                                    {$_('leaderboard.refill.in_window', { values: { count: shownRefills.length }, default: '{count, plural, one {# refill in this window} other {# refills in this window}}' })}
                                </summary>
                                <ul class="mt-1 divide-y divide-line">
                                    {#each [...shownRefills].reverse() as refill (refill.id)}
                                        {@const when = formatDateTime(refill.refilled_at)}
                                        <li class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2" data-leaderboard-refill-row>
                                            <div class="min-w-0 flex-1 basis-48">
                                                <p class="text-sm text-ink">{when}{#if refill.camera_name}<span class="text-muted">{` · ${refill.camera_name}`}</span>{/if}</p>
                                                {#if refill.note}<p class="text-xs text-muted wrap-break-word">{refill.note}</p>{/if}
                                            </div>
                                            <button
                                                type="button"
                                                class="btn btn-ghost min-h-11 px-3 text-xs"
                                                disabled={refillBusy}
                                                aria-label={refill.camera_name
                                                    ? $_('leaderboard.refill.delete_label', { values: { when, camera: refill.camera_name }, default: 'Delete the refill at {when} ({camera})' })
                                                    : $_('leaderboard.refill.delete_label_no_camera', { values: { when }, default: 'Delete the refill at {when} (no camera)' })}
                                                onclick={() => void removeRefill(refill)}
                                                data-leaderboard-delete-refill
                                            >
                                                {$_('leaderboard.refill.delete', { default: 'Delete' })}
                                            </button>
                                        </li>
                                    {/each}
                                </ul>
                            </details>
                        {/if}
                    </div>
{/snippet}

<!-- Captures over time, with its refills. An owner also sees it under an empty window, so a refill
     can be recorded before the first visit of the day and its marker shown (#1174). -->
{#snippet timelineFigure(ruleAbove: boolean)}
            <ChartFigure
                title={$_('leaderboard.detections_over_time')}
                description={timelineCaption()}
                table={timelineTable}
                class="{ruleAbove ? 'border-y' : 'border-b'} border-line py-6"
            >
                <div class="mt-6 w-full shrink-0 {isStackedChart() ? 'chart-h-tall' : 'chart-h'}">
                    {#if timeline?.points?.length}
                        {#key `${selectedPeriodKey}-${timeline.window_start}-${timeline.window_end}-${timeline.total_count}-${timeline.bucket}-${showPrecip}-${isDark()}-${isHighContrast()}-${themeStore.colorTheme}-${accessibilityApplied.reducedMotion}`}
                            <div class="flex h-full min-w-0 flex-col">
                                <div class="relative min-h-0 flex-1"><canvas use:chartjsWhenNear={chartOptions()} bind:this={chartEl} aria-label="{$_('leaderboard.detections_over_time')}: {metricLabel()}" class="w-full"></canvas></div>
                            </div>
                        {/key}
                    {:else}
                        <div class="h-full w-full rounded-2xl bg-surface-raised animate-pulse"></div>
                    {/if}
                </div>
                <DailyTotalsNote coverage={timeline?.daily_totals} />
                {#each weatherPanels() as panel (panel.key)}
                    <div class="mt-3" data-leaderboard-weather-panel={panel.key}>
                        <p class="mb-1 text-xs font-semibold text-muted">{panel.title}</p>
                        <div class="h-24 w-full">
                            {#key `${selectedPeriodKey}-${timeline?.window_start}-${timeline?.window_end}-${timeline?.total_count}-${timeline?.bucket}-${isDark()}-${panel.key}`}
                                <canvas use:chartjsWhenNear={panel.config} aria-label={panel.title}></canvas>
                            {/key}
                        </div>
                    </div>
                {/each}
                {#if timeline?.points?.length && timelineLegend().length > 1}
                    <div class="mt-3 flex flex-wrap gap-1" role="group" aria-label={$_('leaderboard.chart_legend', { default: 'Series in this chart' })} data-leaderboard-timeline-legend>
                        {#each timelineLegend() as entry (entry.label)}
                            {@const hidden = hiddenTimelineSeries.includes(entry.label)}
                            <button type="button" class="btn btn-ghost min-h-11 gap-1.5 px-2 text-xs focus-visible:ring-2 focus-visible:ring-focus {hidden ? 'opacity-45 line-through' : ''}"
                                aria-pressed={!hidden} aria-label="{hidden ? $_('common.show') : $_('common.hide')} {entry.label}" onclick={() => toggleTimelineSeries(entry.label)}>
                                {#if entry.line}
                                    <span class="inline-block h-0.5 w-4 rounded-full {entry.dashed ? 'border-t-2 border-dashed bg-transparent' : ''}" style={entry.dashed ? `border-color: ${entry.color}` : `background-color: ${entry.color}`}></span>
                                {:else}
                                    <span class="h-2.5 w-2.5 rounded-xs" style:background-color={entry.color} style:background-image={entry.hatched ? unknownHatchGradient(isDark(), isHighContrast(), true) : undefined}></span>
                                {/if}
                                {entry.label}
                            </button>
                        {/each}
                    </div>
                {/if}

                {#if showRefills && refillMarkers.length > 0}
                    <p class="mt-2 inline-flex items-center gap-1.5 text-xs text-ink" data-leaderboard-refill-key>
                        <svg class="h-4 w-3 shrink-0 text-strong" viewBox="0 0 12 16" aria-hidden="true">
                            <path d="M1 0h10L6 6z" fill="currentColor"></path>
                            <path d="M6 6v10" stroke="currentColor" stroke-width="2" stroke-dasharray="3 2"></path>
                        </svg>
                        {$_('leaderboard.refill.key', { default: 'Refill (dashed line). Exact times are in the table.' })}
                    </p>
                {/if}

                {#if showRefills}
                    {@render refillPanel(true)}
                {/if}

                {#if canUseLeaderboardAnalysis && (leaderboardAnalysisLoading || leaderboardAnalysisError || leaderboardAnalysis)}
                    <div class="mt-4 rounded-xl bg-surface-raised px-4 py-3 text-sm text-muted">
                        <div class="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold text-muted">
                            <span>{$_('leaderboard.ai_summary', { default: 'AI insight' })}</span>
                            {#if leaderboardAnalysisTimestamp}
                                <span class="font-semibold normal-case tracking-normal">{formatDateTime(leaderboardAnalysisTimestamp)}</span>
                            {/if}
                        </div>
                        {#if leaderboardAnalysisLoading}
                            <p class="mt-2 text-xs text-muted">{$_('leaderboard.ai_analyzing', { default: 'Analyzing…' })}</p>
                        {:else if leaderboardAnalysisError}
                            <p class="mt-2 text-xs text-status-fail" role="alert">{leaderboardAnalysisError}</p>
                        {:else if leaderboardAnalysis}
                            <div class="mt-2 space-y-2">
                                {#each leaderboardAiBlocks() as block}
                                    {#if block.type === 'heading'}
                                        <p class="text-xs font-semibold text-strong">{block.text}</p>
                                    {:else}
                                        <p class="text-sm text-ink leading-relaxed whitespace-pre-wrap">{block.text}</p>
                                    {/if}
                                {/each}
                            </div>
                        {/if}
                    </div>
                {/if}
                <!-- Weather overlays -->
                <details class="mt-3 group/weather">
                    <summary class="flex min-h-11 w-fit max-w-full cursor-pointer list-none select-none flex-wrap items-center gap-x-2 gap-y-1 rounded-xl px-2 py-2 text-xs font-semibold text-muted transition-colors hover:bg-surface-raised focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus [&::-webkit-details-marker]:hidden">
                        <svg class="h-3 w-3" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                            <path d="M6 9a4 4 0 1 1 7.5-1.8A2.8 2.8 0 1 1 14 13H6.5"></path>
                            <path d="M7 14.5v2M10 14.5v2M13 14.5v2"></path>
                        </svg>
                        {$_('leaderboard.weather_overlays', { default: 'Weather overlays' })}
                        <svg class="h-3 w-3 transition-transform group-open/weather:rotate-180" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                            <path d="M6 8l4 4 4-4"></path>
                        </svg>
                        {#if timeline?.sunrise_range}
                            <span class="font-semibold normal-case tracking-normal text-ink">{$_('leaderboard.sunrise')} {timeline.sunrise_range}</span>
                        {/if}
                        {#if timeline?.sunset_range}
                            <span class="font-semibold normal-case tracking-normal text-ink">{$_('leaderboard.sunset')} {timeline.sunset_range}</span>
                        {/if}
                    </summary>
                    <div class="mt-2 flex flex-wrap items-center gap-2 text-xs">
                        <button
                            type="button"
                            aria-pressed={showTemperature}
                            onclick={() => showTemperature = !showTemperature}
                            disabled={!hasWeather()}
                            class="inline-flex min-h-11 items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus disabled:cursor-not-allowed disabled:opacity-45
                                {showTemperature ? 'border-accent-line bg-accent-soft text-accent-ink' : 'border-line text-muted'}"
                        >
                            <svg class="h-3 w-3" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                                <path d="M10 4a2 2 0 0 0-4 0v6.4a3.5 3.5 0 1 0 4 0V4z"></path>
                                <path d="M8 9.5V4"></path>
                            </svg>
                            {$_('leaderboard.temperature')}
                        </button>
                        <button
                            type="button"
                            aria-pressed={showWind}
                            onclick={() => showWind = !showWind}
                            disabled={!hasWeather()}
                            class="inline-flex min-h-11 items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus disabled:cursor-not-allowed disabled:opacity-45
                                {showWind ? 'border-accent-line bg-accent-soft text-accent-ink' : 'border-line text-muted'}"
                        >
                            <svg class="h-3 w-3" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                                <path d="M3 8h9a2 2 0 1 0-2-2"></path>
                                <path d="M3 12h12a2 2 0 1 1-2 2"></path>
                            </svg>
                            {$_('leaderboard.wind_avg')}
                        </button>
                        <button
                            type="button"
                            aria-pressed={showPrecip}
                            onclick={() => showPrecip = !showPrecip}
                            disabled={!hasWeather()}
                            class="inline-flex min-h-11 items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus disabled:cursor-not-allowed disabled:opacity-45
                                {showPrecip ? 'border-accent-line bg-accent-soft text-accent-ink' : 'border-line text-muted'}"
                        >
                            <svg class="h-3 w-3" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                                <path d="M6 9a4 4 0 1 1 7.5-1.8A2.8 2.8 0 1 1 14 13H6.5"></path>
                                <path d="M7 14.5v2M10 14.5v2M13 14.5v2"></path>
                            </svg>
                            {$_('leaderboard.show_precip', { default: 'Precipitation' })}
                        </button>
                        {#if showPrecip && hasWeather()}
                            <span class="inline-flex items-center gap-2 text-xs font-semibold text-muted">
                                {#each [$_('leaderboard.band_low', { default: 'Low' }), $_('leaderboard.band_medium', { default: 'Med' }), $_('leaderboard.band_high', { default: 'High' })] as band, index (band)}
                                    <span class="h-2.5 w-2.5 rounded-xs {RAIN_KEY[index]}" aria-hidden="true"></span>{band}
                                {/each}
                            </span>
                        {/if}
                        {#if !hasWeather()}
                            <span class="text-xs text-muted">
                                {weatherOverlayEligible()
                                    ? $_('leaderboard.weather_overlay_no_data', { default: 'No weather data in this range yet.' })
                                    : $_('leaderboard.weather_overlay_range_limited', { default: 'Weather overlays are available for spans up to 31 days.' })}
                            </span>
                        {/if}
                    </div>
                </details>
            </ChartFigure>
{/snippet}

{#snippet unlikelyReason(radiusKm: number)}
    <span class="mt-1 flex items-center gap-1.5 text-xs font-semibold text-status-attention" data-leaderboard-unlikely-reason>
        <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-status-attention-line" aria-hidden="true"></span>
        {$_('leaderboard.unlikely_reason', { values: { distance: displayDistance(radiusKm, $_) }, default: 'Not reported within {distance}' })}
    </span>
{/snippet}

{#snippet rowPortrait(index: number, item: LeaderboardTableRow, size: string)}
    {@const picture = rowPicture(index, item.species)}
    <!-- The same box with or without a picture, so names stay in line; no stand-in icon. -->
    <span data-leaderboard-species-portrait={picture ? 'photo' : 'none'} class="{size} shrink-0 overflow-hidden rounded-full bg-surface-raised" use:whenNearViewport={() => void loadSpeciesInfo(item.species)}>
        {#if picture}<img src={picture} alt="" class="h-full w-full object-cover" loading="lazy" onerror={() => rowPictureFailed(picture)} />{/if}
    </span>
{/snippet}

{#snippet evidenceGlyph(evidence: SpeciesEvidence)}
    {#if evidence === 'confirmed'}
        <svg class="h-3.5 w-3.5 shrink-0 text-status-ok" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="m5 10.5 3.2 3L15 6.5" /></svg>
    {:else if evidence === 'seen_and_heard' || evidence === 'heard_only'}
        <svg class="h-3.5 w-3.5 shrink-0 text-accent-ink" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M4 12v2m4-5v8m4-13v16m4-13v10m4-7v4" /></svg>
    {:else}
        <svg class="h-3.5 w-3.5 shrink-0 text-muted" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M3 8a2 2 0 0 1 2-2h2l1.5-2h7L17 6h2a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8z" /><circle cx="12" cy="13" r="3.5" /></svg>
    {/if}
{/snippet}

<div class="space-y-10" data-leaderboard-page bind:this={pageElement} style:min-height={refreshHeight ? `${refreshHeight}px` : undefined}>
    <!-- Ranking controls: on a phone one compact row (the span as a select, the source as a switch)
         with the rarer choice under More, so the leader is on the first screen. -->
    <div class="border-y border-line py-3 sm:py-4" data-leaderboard-controls>
        <div class="flex flex-wrap items-center gap-x-4 gap-y-3 lg:justify-between">
            <label class="sm:hidden">
                <span class="sr-only">{$_('leaderboard.span_group', { default: 'Time span' })}</span>
                <select class="select-base min-h-11 w-auto py-2 text-sm" value={span} onchange={(event) => {
                    const option = spanOptions[event.currentTarget.selectedIndex];
                    if (option) chooseSpan(option.value);
                }} data-leaderboard-span-select>
                    {#each spanOptions as option (option.value)}<option value={option.value}>{option.label}</option>{/each}
                </select>
            </label>
            <div class="hidden sm:block">
            <Segmented
                value={span}
                options={spanOptions}
                onchange={chooseSpan}
                label={$_('leaderboard.span_group', { default: 'Time span' })}
                width="content"
                size="sm"
                data-leaderboard-span-bar
            />
            </div>
            <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
                {#if birdnetEnabled}
                    <Segmented
                        value={sourceMode}
                        options={sourceOptions}
                        onchange={(next) => (sourceMode = next)}
                        label={$_('leaderboard.source_toggle', { default: 'Seen or heard' })}
                        width="content"
                        size="sm"
                        optionAttribute="data-leaderboard-source"
                    />
                {/if}
                <label class="hidden min-h-11 items-center gap-2 text-sm text-ink select-none sm:inline-flex">
                    <input type="checkbox" class="h-4 w-4 rounded-sm accent-accent focus-ring" checked={includeUnknownBird} onchange={(event) => setIncludeUnknownBird(event.currentTarget.checked)} />
                    {$_('leaderboard.include_unknown')}
                </label>
                <Disclosure class="sm:hidden" label={$_('leaderboard.more_options', { default: 'More' })} data-leaderboard-more-controls>
                    <label class="inline-flex min-h-11 items-center gap-2 text-sm text-ink select-none">
                        <input type="checkbox" class="h-4 w-4 rounded-sm accent-accent focus-ring" checked={includeUnknownBird} onchange={(event) => setIncludeUnknownBird(event.currentTarget.checked)} />
                        {$_('leaderboard.include_unknown')}
                    </label>
                </Disclosure>
                <FamilyTreeLink class="px-3 py-2 text-xs" {onNavigate} />
            </div>
        </div>
        {#if span === 'custom'}
            <div class="mt-3 flex flex-wrap items-end gap-3 border-t border-line-soft pt-3" data-leaderboard-custom-range>
                <label class="block min-w-0 flex-1 sm:flex-none">
                    <span class="mb-1 block text-xs font-semibold leading-4 text-muted">{$_('events.filters.start_date', { default: 'From' })}</span>
                    <input
                        class="input-base min-h-11 text-sm focus-visible:ring-2 focus-visible:ring-focus"
                        type="date"
                        value={customStartDate}
                        max={customEndDate && customEndDate <= todayYmd ? customEndDate : todayYmd}
                        aria-describedby={customRangeState.status !== 'valid' ? 'leaderboard-custom-range-hint' : undefined}
                        onchange={(event) => updateCustomDates({ start: event.currentTarget.value })}
                        data-leaderboard-custom-start
                    />
                </label>
                <label class="block min-w-0 flex-1 sm:flex-none">
                    <span class="mb-1 block text-xs font-semibold leading-4 text-muted">{$_('events.filters.end_date', { default: 'To' })}</span>
                    <input
                        class="input-base min-h-11 text-sm focus-visible:ring-2 focus-visible:ring-focus"
                        type="date"
                        value={customEndDate}
                        min={customStartDate && customStartDate <= todayYmd ? customStartDate : undefined}
                        max={todayYmd}
                        aria-describedby={customRangeState.status !== 'valid' ? 'leaderboard-custom-range-hint' : undefined}
                        onchange={(event) => updateCustomDates({ end: event.currentTarget.value })}
                        data-leaderboard-custom-end
                    />
                </label>
                {#if customRangeState.status === 'inverted'}
                    <p id="leaderboard-custom-range-hint" class="w-full text-xs font-semibold text-status-fail sm:w-auto sm:pb-3" role="status" data-leaderboard-custom-hint>
                        {$_('events.filters.custom_range_inverted', { default: 'Choose a start date on or before the end date.' })}
                    </p>
                {:else if customRangeState.status === 'too_long'}
                    <p id="leaderboard-custom-range-hint" class="w-full text-xs font-semibold text-status-fail sm:w-auto sm:pb-3" role="status" data-leaderboard-custom-hint>
                        {$_('events.filters.custom_range_too_long', { values: { days: customRangeState.maxDays }, default: 'Choose a range of at most {days} days.' })}
                    </p>
                {:else if customRangeState.status === 'incomplete'}
                    <p id="leaderboard-custom-range-hint" class="w-full text-xs text-muted sm:w-auto sm:pb-3" role="status" data-leaderboard-custom-hint>
                        {$_('events.filters.custom_range_incomplete', { default: 'Choose both dates to load this range.' })}
                    </p>
                {/if}
            </div>
        {/if}
    </div>

    {#if shortenedFrom}
        <p class="text-sm text-muted" data-leaderboard-window-shortened>
            {$_('leaderboard.window_shortened_note', { values: { time: formatDateTime(shortenedFrom) }, default: 'Counted from {time}, when the history shared with guests begins.' })}
        </p>
    {/if}

    {#if error}
        <div class="rounded-lg border border-status-fail-line bg-status-fail-soft p-4 text-status-fail" role="alert">
            {error}
            <button type="button" onclick={loadLeaderboard} class="btn btn-secondary ml-2 min-h-11 px-3 text-xs">{$_('common.retry')}</button>
        </div>
    {/if}

    {#if loading && leaderboardRows.length === 0}
        <div class="space-y-3" role="status" aria-label={$_('common.loading', { default: 'Loading…' })}>
            {#each [1, 2, 3, 4, 5, 6] as _}
                <div class="h-16 rounded-xl bg-surface-raised motion-safe:animate-pulse" aria-hidden="true"></div>
            {/each}
        </div>
    {:else if sourceMode !== 'seen' && audioLoadState === 'error'}
        <div class="border-y border-status-fail-line bg-status-fail-soft px-4 py-6 text-status-fail" role="status">
            <h2 class="font-semibold">{$_('leaderboard.audio_unavailable_title', { default: 'BirdNET results unavailable' })}</h2>
            <p class="mt-1 text-sm">{$_('leaderboard.audio_unavailable_desc', { default: 'The listening leaderboard could not be loaded. Seen results are still available.' })}</p>
            <button class="btn btn-secondary mt-3 min-h-11 px-3 py-2 text-xs" onclick={loadLeaderboard}>
                {$_('common.retry')}
            </button>
        </div>
    {:else if loadedSpan === null && span === 'custom' && !activeCustomRange && !error}
        <!-- Waiting for a valid custom range before the first measurement; avoid claiming zero visits. -->
    {:else if error && leaderboardRows.length === 0}
        <!-- The alert above says the rankings did not load; an empty board would claim they were measured. -->
    {:else if leaderboardRows.length === 0}
        <!-- One block, so what follows the empty state sits under its rule, not a page gap and a second rule. -->
        <div data-leaderboard-empty-window>
            <div class="border-y border-line py-14 text-center">
                {#if todayMeasuredEmpty}
                    <h2 class="text-lg font-semibold text-strong mb-2">{$_('leaderboard.today_empty_title', { default: 'No visits yet today' })}</h2>
                {:else}
                    <h2 class="text-lg font-semibold text-strong mb-2">{$_('leaderboard.no_species')}</h2>
                {/if}
                <p class="text-muted">
                    {sourceMode === 'heard'
                        ? $_('leaderboard.no_audio_species', { default: 'No calls were heard in this window.' })
                        : species.length > 0 && !includeUnknownBird
                        ? $_('leaderboard.only_unknown_desc')
                        : todayMeasuredEmpty
                        ? $_('leaderboard.today_empty_desc', { default: 'Today counts from midnight, so it starts empty each morning. Visits appear here as they arrive. Choose Last 24 hours to include yesterday evening.' })
                        : $_('leaderboard.no_species_desc')}
                </p>
            </div>
            {#if showRefills}
                <!-- An empty window still takes a refill: a feeder is often filled before the first
                     visit of the day (#1174). The chart shows where the refill falls once it is saved. -->
                <div data-leaderboard-empty-refills>
                    {#if timeline?.points?.length}
                        {@render timelineFigure(false)}
                    {:else}
                        {@render refillPanel(false)}
                    {/if}
                </div>
            {/if}
        </div>
    {:else}
        <!-- The page uses the width it has: at 1280 px and wider the standing figures, which summarise
             rather than ask for anything, stand in a side column beside the wall; the rankings table
             and the charts below take the full width. -->
        <div class="grid grid-cols-1 gap-10 xl:grid-cols-12 xl:gap-x-10" data-leaderboard-layout>
        {#if showsWall}
        <div class="min-w-0 space-y-10 xl:col-span-8 2xl:col-span-9">
            <CaptureWall
                tiles={leaderboardWall}
                rows={showcaseRows}
                eyebrow={wallEyebrow()}
                label={$_('leaderboard.wall_label', { default: 'Photographs of recent visits to this feeder' })}
                countLabel={showcaseCountLabel}
                colourFor={(key) => speciesKeyColor(key, speciesSlot(), isDark(), isHighContrast())}
                otherColour={otherSeriesColor(isDark())}
                unknownHatch={unknownHatchGradient(isDark(), isHighContrast())}
                unknownSwatchHatch={unknownHatchGradient(isDark(), isHighContrast(), true)}
                loading={wallLoading && (wallFetched.span !== loadedSpan || wallFetched.periodKey !== loadedPeriodKey)}
                retryGeneration={wallLoadGeneration}
                maxTiles={authStore.isGuest ? GUEST_WALL_TILES : undefined}
                onopen={openSpecies}
                onchecks={scrollToChecks}
            />
            <SpeciesChecks
                checks={showcaseRows.filter((row) => row.flagged)}
                countLabel={showcaseCountLabel}
                nearbyRadiusKm={nearbyCheck?.radiusKm ?? null}
                onopen={openSpecies}
                oncheck={authStore.hasOwnerAccess ? (key) => (checkStart = key) : undefined}
                {keptBirds}
                onkept={(bird) => {
                    domesticOffers.kept(bird);
                    void loadLeaderboard();
                }}
            />
        </div>
        {/if}
        <!-- Beside the wall on a wide screen; with no wall (Heard), the figures take the full width. -->
        <aside class="min-w-0 {showsWall ? 'xl:col-span-4 2xl:col-span-3' : 'xl:col-span-12'}" aria-labelledby="leaderboard-standing-title" data-leaderboard-side>
            <div class={showsWall ? 'xl:sticky xl:top-6' : ''}>
            <h2 id="leaderboard-standing-title" class="sr-only">{$_('leaderboard.standing_heading', { default: 'How the window stands' })}</h2>
        <div class="@container">
        <dl class="grid grid-cols-1 gap-x-6 gap-y-5 border-y border-line py-5 @xs:grid-cols-2 @2xl:grid-cols-3 @6xl:grid-cols-6" data-leaderboard-standing>
            <div class="min-w-0">
                <dt class="text-xs font-semibold text-muted">{$_('leaderboard.standing_species', { default: 'Species' })}</dt>
                <dd class="mt-1 font-display text-2xl font-bold tabular-nums text-strong" data-leaderboard-standing-species>{standing.count.toLocaleString()}</dd>
            </div>
            <div class="min-w-0">
                <dt class="text-xs font-semibold text-muted">
                    {sourceMode === 'heard'
                        ? $_('leaderboard.standing_calls', { default: 'Calls heard' })
                        : sourceMode === 'both'
                          ? countsAreVisits
                            ? $_('leaderboard.standing_visits_and_calls', { default: 'Visits and calls' })
                            : $_('leaderboard.standing_detections_and_calls', { default: 'Captures and calls' })
                          : countsAreVisits
                            ? $_('leaderboard.metric_visits', { default: 'Visits' })
                            : $_('leaderboard.metric_detections', { default: 'Captures' })}
                </dt>
                <dd class="mt-1 font-display text-2xl font-bold tabular-nums text-strong">{sourceTotal.toLocaleString()}</dd>
            </div>
            <div class="min-w-0">
                <dt class="text-xs font-semibold text-muted">{$_('leaderboard.standing_busiest_hour', { default: 'Busiest hour' })}</dt>
                <dd class="mt-1 font-display text-2xl font-bold tabular-nums text-strong">{busiestHour ? formatHour(busiestHour.hour) : '—'}</dd>
                {#if busiestHour}<dd class="text-xs text-muted">{$_('leaderboard.standing_busiest_hour_count', { values: { count: busiestHour.count }, default: '{count, plural, one {# capture} other {# captures}} on camera' })}</dd>{/if}
            </div>
            <div class="min-w-0" data-leaderboard-corroboration>
                <dt class="text-xs font-semibold text-muted">{audioKnown ? $_('leaderboard.standing_corroborated', { default: 'Heard or confirmed' }) : $_('leaderboard.standing_confirmed', { default: 'Confirmed by you' })}</dt>
                {#if standing.evidenceKnown}
                    <dd class="mt-1 font-display text-2xl font-bold tabular-nums text-strong">{standing.corroborated}<span class="text-base font-semibold text-muted"> / {standing.count}</span></dd>
                    <dd class="text-xs text-muted">{$_('leaderboard.standing_corroborated_hint', { default: 'species, the rest are the camera alone' })}</dd>
                {:else}
                    <dd class="mt-1 font-display text-2xl font-bold text-muted">—</dd>
                    <dd class="text-xs text-muted">{$_('leaderboard.standing_corroborated_unknown', { default: 'Counted for the day, week and month' })}</dd>
                {/if}
            </div>
            <div class="min-w-0">
                <dt class="flex items-center gap-1.5 text-xs font-semibold text-muted">
                    <svg class="h-3.5 w-3.5 text-status-ok" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="m4 17 5-5 4 4 7-9m-5 0h5v5" /></svg>
                    {$_('leaderboard.rising')}
                </dt>
                {#if topByTrend}
                    <dd class="mt-1 wrap-break-word text-base font-semibold text-strong">{topByTrend.displayName}</dd>
                    <dd class="text-xs tabular-nums text-status-ok">{trendForMode(topByTrend, sourceMode)}</dd>
                {:else}
                    <dd class="mt-1 text-base font-semibold text-muted">—</dd>
                    <dd class="text-xs text-muted">{shownSpan === 'all' ? $_('leaderboard.rising_all_time', { default: 'No earlier window for all time' }) : !trendAvailable ? $_('leaderboard.rising_no_history', { default: 'Needs a full earlier window' }) : $_('leaderboard.rising_none', { default: 'Nothing up on the window before' })}</dd>
                {/if}
            </div>
            <div class="min-w-0">
                <dt class="flex items-center gap-1.5 text-xs font-semibold text-muted">
                    <svg class="h-3.5 w-3.5 text-accent-ink" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="8" /><path stroke-linecap="round" d="M12 8v4l3 2" /></svg>
                    {$_('leaderboard.most_recent')}
                </dt>
                {#if mostRecent}
                    <dd class="mt-1 wrap-break-word text-base font-semibold text-strong">{mostRecent.displayName}</dd>
                    <dd class="text-xs text-muted" title={formatDate(activityTimestampForMode(mostRecent, sourceMode))}>{formatRelative(activityTimestampForMode(mostRecent, sourceMode))}</dd>
                {:else}
                    <dd class="mt-1 text-base font-semibold text-muted">—</dd>
                {/if}
            </div>
        </dl>
        </div>
            </div>
        </aside>
        </div>

        <section class="space-y-5" data-leaderboard-rankings>
            <div class="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
                <div class="flex items-center gap-3">
                    <div>
                        <h2 class="text-xl font-bold text-strong">{$_('leaderboard.full_rankings', { default: 'Full rankings' })}</h2>
                        <p class="text-sm text-muted" data-leaderboard-rankings-window>{spanLabel()} · {shownSpan === 'all' ? $_('leaderboard.all_species') : formatRangeCompact(leaderboardWindow?.start, leaderboardWindow?.end)}</p>
                    </div>
                </div>
            </div>
            {#if !trendAvailable && currentTrendGap === 'clock_change'}
                <p class="text-sm text-muted" data-leaderboard-trend-note>
                    {$_('leaderboard.trend_not_comparable_clock', { default: 'No trend today. A clock change skipped or repeated this time yesterday, or made the two days different lengths.' })}
                </p>
            {:else if !trendAvailable && currentTrendGap === 'shared_window'}
                <p class="text-sm text-muted" data-leaderboard-trend-note>
                    {$_('leaderboard.trend_not_comparable_shared', { default: 'No trend here. The history shared with guests does not cover the whole earlier window.' })}
                </p>
            {:else if !trendAvailable && currentTrendGap === 'cleanup'}
                <p class="text-sm text-muted" data-leaderboard-trend-note>
                    {$_('leaderboard.trend_not_comparable_cleanup', { default: 'No trend here. Cleanup removed captures from part of the earlier window, so its count would be too low.' })}
                </p>
            {:else if shownSpan !== 'all' && !trendAvailable && currentTrendGap === 'history' && trendHistoryStart}
                <p class="text-sm text-muted" data-leaderboard-trend-note>
                    {$_('leaderboard.trend_needs_history', { values: { date: formatShortDate(trendHistoryStart) }, default: 'No trend yet. Records start {date}, so there is no complete earlier window to compare with.' })}
                </p>
            {/if}
            {#if unlikelyRows.length > 0 && nearbyCheck}
                <div class="flex items-start gap-3 rounded-xl bg-status-attention-soft px-4 py-3 text-sm text-status-attention" role="note" data-leaderboard-unlikely-note>
                    <span class="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-status-attention-line" aria-hidden="true"></span>
                    <p>
                        {$_('leaderboard.unlikely_note', {
                            values: { count: unlikelyRows.length, distance: displayDistance(nearbyCheck.radiusKm, $_), days: nearbyCheck.daysBack },
                            default: '{count, plural, one {# species has no call, no confirmation and no eBird report within {distance} in the last {days} days. It is probably a misidentification: open it to confirm or correct it.} other {# species have no call, no confirmation and no eBird report within {distance} in the last {days} days. They are probably misidentifications: open one to confirm or correct it.}}'
                        })}
                    </p>
                </div>
            {/if}

            {#key `${sourceMode}-${selectedPeriodKey}`}
                <!-- The ranking is a table only where its columns have room at the reader's text size:
                     the widths below are in rem of this box, so larger text reflows it into rows.
                     Only the arrangement that fits is built: the ruler is the 56rem the table needs, in this
                     reader's text size, and this one measurement alone decides, so no width can show neither. -->
                <div class="@container relative" data-leaderboard-ranking-frame use:roomFor={(fits) => (rankingTableFits = fits)}>
                <div class="pointer-events-none invisible absolute inset-x-0 top-0 h-0 overflow-hidden" aria-hidden="true"><div class="h-0 w-4xl" data-room-ruler></div></div>
                {#if rankingTableFits === false}
                <div class="divide-y divide-line border-y border-line" data-leaderboard-stacked-rankings>
                {#each leaderboardRows as item, index (`mobile-${item.scientific_name || item.species}|${item.audio_only}|${index}`)}
                    {@const evidence = evidenceOf(item)}
                    <button
                        type="button"
                        onclick={() => openSpecies(item.species, item.scientific_name)}
                        class="group flex min-h-20 w-full flex-wrap items-center gap-x-3 gap-y-1 py-3 text-left transition hover:bg-surface-raised focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus {unlikelyHere(item) ? 'bg-status-attention-soft' : ''}"
                        title={item.species === "Unknown Bird" ? $_('leaderboard.unidentified_desc') : ""}
                    >
                        <span class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-bold tabular-nums {index < 3 ? 'bg-accent-soft text-accent-ink' : 'text-muted'}" aria-label={`${$_('leaderboard.rank')} ${index + 1}`}>{index + 1}</span>
                        <span class="hidden @sm:block">{@render rowPortrait(index, item, 'h-12 w-12')}</span>
                        <span class="min-w-0 flex-1 basis-32">
                            <span class="flex items-center gap-2">
                                <span class="wrap-break-word font-semibold text-strong">{item.displayName}</span>
                            </span>
                            {#if item.subName}<span class="mt-0.5 block wrap-break-word text-xs italic text-muted">{item.subName}</span>{/if}
                            {#if unlikelyHere(item) && nearbyCheck}{@render unlikelyReason(nearbyCheck.radiusKm)}{/if}
                            <span class="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-muted">
                                {#if evidence !== 'unknown'}<span class="inline-flex items-center gap-1 font-semibold {evidence === 'camera_only' || evidence === 'unconfirmed' ? '' : 'text-ink'}" data-leaderboard-evidence={evidence}>{@render evidenceGlyph(evidence)}{evidenceLabel(evidence)}</span><span class="hidden @sm:inline"><Separator /></span>{/if}
                                <span title={formatDate(activityTimestampForMode(item, sourceMode))}>{formatRelative(activityTimestampForMode(item, sourceMode))}</span>
                            </span>
                        </span>
                        <span class="ml-auto shrink-0 text-right">
                            <span class="block text-base font-bold tabular-nums text-strong">{countForMode(item, sourceMode).toLocaleString()}</span>
                            {#if trendAvailable}<span class="block text-xs font-semibold tabular-nums {trendTone(item)}">{trendGlyph(item)} {trendForMode(item, sourceMode)}</span>{/if}
                        </span>
                        <svg class="hidden h-4 w-4 shrink-0 text-muted transition group-hover:translate-x-0.5 @sm:block" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="m8 5 5 5-5 5" /></svg>
                    </button>
                {/each}
                </div>
                {/if}

                {#if rankingTableFits === true}
                <div class="overflow-hidden border-y border-line" data-leaderboard-table-rankings>
                <table class="w-full table-fixed text-left text-sm" data-testid="leaderboard-table">
                    <thead class="border-b border-line text-xs font-semibold text-muted">
                        <tr>
                            <th scope="col" class="w-14 px-3 py-3 text-center">{$_('leaderboard.rank')}</th>
                            <th scope="col" class="w-1/3 px-3 py-3">{$_('leaderboard.species')}</th>
                            <th scope="col" class="px-3 py-3 text-right">{countsAreVisits ? $_('leaderboard.metric_visits', { default: 'Visits' }) : $_('leaderboard.metric_detections', { default: 'Captures' })}</th>
                            {#if birdnetEnabled}<th scope="col" class="px-3 py-3 text-right">{$_('leaderboard.source_heard', { default: 'Heard' })}</th>{/if}
                            <th scope="col" class="hidden w-52 px-3 py-3 @5xl:table-cell" title={$_('leaderboard.evidence_hint', { default: 'Camera only: BirdNET did not hear this species in the same window and none of its visits has been confirmed. Worth a look before you trust it.' })}>{$_('leaderboard.evidence', { default: 'Evidence' })}</th>
                            {#if trendAvailable}<th scope="col" class="hidden px-3 py-3 text-right @5xl:table-cell">{$_('leaderboard.trend')}</th>{/if}
                            {#if showCameraColumn}<th scope="col" class="hidden px-3 py-3 text-right @6xl:table-cell">{$_('leaderboard.cameras')}</th>{/if}
                            <th scope="col" class="hidden px-3 py-3 text-right @6xl:table-cell">{$_('leaderboard.avg_confidence')}</th>
                            <th scope="col" class="hidden w-32 px-3 py-3 text-right @5xl:table-cell">{sourceMode === 'heard' ? $_('audio.card.last_heard') : sourceMode === 'both' ? $_('leaderboard.most_recent') : $_('leaderboard.last_seen')}</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-line-soft">
                        {#each leaderboardRows as item, index (`desktop-${item.scientific_name || item.species}|${item.audio_only}|${index}`)}
                            {@const rowCountPct = maxCount > 0 ? Math.round((item.count / maxCount) * 100) : 0}
                            {@const rowHeardPct = maxHeard > 0 ? Math.round((item.heard_count / maxHeard) * 100) : 0}
                            {@const evidence = evidenceOf(item)}
                            <tr class="transition hover:bg-surface-raised {unlikelyHere(item) ? 'bg-status-attention-soft' : ''}" data-leaderboard-unlikely={unlikelyHere(item) ? 'true' : undefined}>
                                <td class="px-3 py-3 text-center"><span class="inline-flex h-8 w-8 items-center justify-center rounded-full text-sm font-bold tabular-nums {index < 3 ? 'bg-accent-soft text-accent-ink' : 'text-muted'}" aria-label={`${$_('leaderboard.rank')} ${index + 1}`}>{index + 1}</span></td>
                                <td class="px-3 py-3">
                                    <button type="button" onclick={() => openSpecies(item.species, item.scientific_name)} class="group flex min-h-11 max-w-full items-center gap-3 text-left focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus">
                                        {@render rowPortrait(index, item, 'h-10 w-10')}
                                        <span class="min-w-0"><span class="block wrap-break-word font-semibold text-strong group-hover:text-accent-ink">{item.displayName}</span>{#if item.subName}<span class="block wrap-break-word text-xs italic text-muted">{item.subName}</span>{/if}</span>
                                    </button>
                                </td>
                                <td class="px-3 py-3 text-right">{#if item.audio_only}<span class="text-muted">—</span>{:else}<span class="font-semibold tabular-nums text-ink">{item.count.toLocaleString()}</span><span class="ml-auto mt-1 block h-1 w-14 overflow-hidden rounded-full bg-track"><span class="block h-full rounded-full bg-status-info-line" style="width: {rowCountPct}%"></span></span>{/if}</td>
                                {#if birdnetEnabled}<td class="px-3 py-3 text-right">{#if audioLoadState === 'ready'}<span class="font-semibold tabular-nums text-ink">{item.heard_count.toLocaleString()}</span><span class="ml-auto mt-1 block h-1 w-14 overflow-hidden rounded-full bg-track"><span class="block h-full rounded-full bg-status-neutral-line" style="width: {rowHeardPct}%"></span></span>{:else}<span class="text-muted" title={$_('common.unavailable')}>—</span>{/if}</td>{/if}
                                <td class="hidden px-3 py-3 @5xl:table-cell">{#if evidence === 'unknown'}<span class="text-muted">—</span>{:else}<span class="inline-flex items-center gap-1.5 text-xs font-semibold {evidence === 'camera_only' || evidence === 'unconfirmed' ? 'text-muted' : 'text-ink'}" data-leaderboard-evidence={evidence}>{@render evidenceGlyph(evidence)}{evidenceLabel(evidence)}</span>{/if}{#if unlikelyHere(item) && nearbyCheck}{@render unlikelyReason(nearbyCheck.radiusKm)}{/if}</td>
                                {#if trendAvailable}<td class="hidden px-3 py-3 text-right font-semibold tabular-nums @5xl:table-cell {trendTone(item)}"><span aria-hidden="true" class="mr-0.5 text-xs">{trendGlyph(item)}</span>{trendForMode(item, sourceMode)}</td>{/if}
                                {#if showCameraColumn}<td class="hidden px-3 py-3 text-right tabular-nums text-muted @6xl:table-cell">{(item.camera_count ?? 0).toLocaleString()}</td>{/if}
                                <td class="hidden px-3 py-3 text-right tabular-nums text-muted @6xl:table-cell">{item.avg_confidence != null ? `${Math.round(item.avg_confidence * 100)}%` : '—'}</td>
                                <td class="hidden px-3 py-3 text-right text-muted @5xl:table-cell" title={formatDate(activityTimestampForMode(item, sourceMode))}>{formatRelative(activityTimestampForMode(item, sourceMode))}</td>
                            </tr>
                        {/each}
                    </tbody>
                </table>
                </div>
                {/if}
                </div>
            {/key}
        </section>


        <!-- One heading per chart, the window said once for the section, totals in each caption, and
             every chart with its data as a table. Charts take the page's full width. -->
        <section class="space-y-8 border-t border-line pt-8" data-leaderboard-analytics aria-labelledby="leaderboard-analytics-title">
            <header class="flex flex-wrap items-end justify-between gap-3">
                <div>
                    <h2 id="leaderboard-analytics-title" class="text-xl font-bold text-strong">{$_('leaderboard.analytics_section', { default: 'Analytics' })}</h2>
                    <p class="text-sm text-muted" data-leaderboard-analytics-window>{spanLabel(timelineSpan)} · {timelineSpan === 'all' ? $_('leaderboard.all_species') : formatRangeCompact(timeline?.window_start, timeline?.window_end)}</p>
                    {#if chartsDayChanged}
                        <div class="mt-3 rounded-lg border border-status-fail-line bg-status-fail-soft p-3 text-sm text-status-fail" role="alert" data-leaderboard-charts-day-changed>
                            {$_('leaderboard.charts_day_changed', { default: 'The day changed while the charts were loading, so they are not shown. Retry to draw the new day.' })}
                            <button type="button" onclick={loadLeaderboard} class="btn btn-secondary ml-2 min-h-11 px-3 text-xs">{$_('common.retry')}</button>
                        </div>
                    {/if}
                </div>
                <div class="flex flex-wrap items-center gap-2">
                            {#if canUseLeaderboardAnalysis}
                                <button
                                    type="button"
                                    class="btn btn-secondary min-h-11 px-3 text-xs"
                                    disabled={!timeline?.points?.length || leaderboardAnalysisLoading}
                                    onclick={() => runLeaderboardAnalysis(!!leaderboardAnalysis)}
                                >
                                    {leaderboardAnalysisLoading
                                        ? $_('leaderboard.ai_analyzing', { default: 'Analyzing…' })
                                        : leaderboardAnalysis
                                            ? $_('leaderboard.ai_rerun', { default: 'Rerun analysis' })
                                            : $_('leaderboard.ai_analyze', { default: 'Analyze chart' })}
                                </button>
                            {/if}
                </div>
            </header>

            {@render timelineFigure(true)}

            <div class="grid grid-cols-1 gap-8 xl:grid-cols-5">
                <ChartFigure
                    title={$_('leaderboard.activity_heatmap_subtitle', { default: 'Activity by hour and weekday' })}
                    description={$_('common.chart_total', { values: { count: formatMetricValue(shownHeatmap?.total_count ?? 0) }, default: 'Total: {count}' })}
                    table={heatmapTable}
                    class="xl:col-span-3"
                >
                    <HeatmapSpeciesChips
                        options={heatmapSpeciesChips}
                        selected={heatmapSpecies}
                        label={$_('leaderboard.heatmap_species_picker', { default: 'Show the activity of' })}
                        onselect={(key) => (heatmapChoice = key)}
                        data-leaderboard-heatmap-species
                    />

                    <div class="mt-4 min-h-64" aria-busy={speciesHeatmapLoading}>
                        {#if shownHeatmap && (shownHeatmap.total_count ?? 0) > 0}
                            <div class="transition-opacity {speciesHeatmapLoading ? 'opacity-50' : ''}">
                                <ActivityHeatmap
                                    cells={shownHeatmap.cells}
                                    maxCellCount={shownHeatmap.max_cell_count}
                                    dark={isDark()}
                                    dayLabel={weekdayLabel}
                                    subject={heatmapSubject}
                                />
                            </div>
                        {:else if heatmapSpecies && speciesHeatmapFailed}
                            <div class="h-64 w-full rounded-2xl border border-dashed border-line bg-surface-raised flex items-center justify-center px-6 text-center text-sm text-muted" role="status">
                                {$_('leaderboard.heatmap_species_failed', { default: 'That species\u2019 activity could not be loaded. Choose it again to retry.' })}
                            </div>
                        {:else if heatmapSpecies && shownHeatmap}
                            <div class="h-64 w-full rounded-2xl border border-dashed border-line bg-surface-raised flex items-center justify-center px-6 text-center text-sm text-muted">
                                {$_('leaderboard.heatmap_species_empty', { values: { species: heatmapSubject ?? '' }, default: 'No {species} captures in this window.' })}
                            </div>
                        {:else if activityHeatmap && !heatmapSpecies}
                            <div class="h-64 w-full rounded-2xl border border-dashed border-line bg-surface-raised flex items-center justify-center px-6 text-center text-sm text-muted" data-heatmap-empty>
                                {heatmapCountsStoredOnly
                                    ? $_('leaderboard.no_activity_daily_totals', { default: 'These days come from daily totals, which keep the count of captures but not the time of day.' })
                                    : $_('leaderboard.no_activity_data', { default: 'No activity captured in this window yet.' })}
                            </div>
                        {:else}
                            <div class="h-64 w-full rounded-2xl bg-surface-raised animate-pulse"></div>
                        {/if}
                    </div>
                    {#if heatmapCountsStoredOnly && shownHeatmap && (shownHeatmap.total_count ?? 0) > 0}
                        <p class="mt-3 max-w-prose text-xs leading-snug text-muted" data-heatmap-stored-only>
                            {$_('leaderboard.heatmap_stored_only', { default: 'Hour and weekday count stored captures only: a daily total has no time of day.' })}
                        </p>
                    {/if}
                </ChartFigure>
                <ChartFigure
                    title={$_('leaderboard.detection_breakdown_subtitle', { default: 'Species composition' })}
                    description={`${totalCount.toLocaleString()} ${countsAreVisits ? $_('leaderboard.showcase_visits', { default: 'visits' }) : $_('leaderboard.showcase_detections', { default: 'captures' })}`}
                    table={compositionTable}
                    class="xl:col-span-2"
                >
                    <div class="min-h-64">
                        {#if donutHasData()}
                            {#key `${selectedPeriodKey}-${donutSeries().series.join(',')}-${isDark()}-${isHighContrast()}-${themeStore.colorTheme}-${accessibilityApplied.reducedMotion}`}
                                <div class="relative chart-h w-full"><canvas use:chartjsWhenNear={donutChartOptions()} bind:this={donutChartEl} aria-label={$_('leaderboard.detection_breakdown_subtitle', { default: 'Species composition' })}></canvas></div>
                                <div class="mt-2 flex flex-wrap justify-center gap-x-1" role="group" aria-label={$_('leaderboard.detection_breakdown_subtitle', { default: 'Species composition' })}>
                                    {#each donutSeries().labels as label, index}
                                        <button type="button" class="btn btn-ghost min-h-11 gap-1.5 px-2 text-xs focus-visible:ring-2 focus-visible:ring-focus {hiddenDonutSpecies.includes(index) ? 'opacity-45 line-through' : ''}"
                                            aria-pressed={!hiddenDonutSpecies.includes(index)} aria-label="{hiddenDonutSpecies.includes(index) ? $_('common.show') : $_('common.hide')} {label}" onclick={() => toggleDonutSlice(index)}>
                                            <span class="h-2.5 w-2.5 rounded-xs" style:background-color={donutColor(index)} style:background-image={isUnknownBirdSpecies(donutSeries().keys[index]) ? unknownHatchGradient(isDark(), isHighContrast(), true) : undefined}></span>{label}
                                        </button>
                                    {/each}
                                </div>
                            {/key}
                        {:else}
                            <div class="h-64 w-full rounded-2xl border border-dashed border-line bg-surface-raised flex items-center justify-center text-sm text-muted">
                                {$_('leaderboard.no_compare_data', { default: 'Not enough data for comparison yet.' })}
                            </div>
                        {/if}
                    </div>
                </ChartFigure>
            </div>
        </section>
    {/if}
</div>

<!-- Species Detail Modal -->
{#if selectedSpecies}
    <LazyModal loader={loadSpeciesDetailModal} onclose={() => (selectedSpecies = null)}>
        {#snippet children(SpeciesDetailModal)}
            {#if selectedSpecies}<SpeciesDetailModal speciesName={selectedSpecies} scientificName={selectedScientificName} openedFrom={rowFigureFor(leaderboardRows, selectedSpecies, { countsAreVisits, span: shownSpan, customRange: shownCustomRange }, selectedScientificName)} {onNavigate} onclose={() => (selectedSpecies = null)} />{/if}
        {/snippet}
    </LazyModal>
{/if}

{#if recordingRefill && showRefills}
    <RecordRefillDialog
        onclose={() => (recordingRefill = false)}
        onrecorded={(result) => void refillRecorded(result)}
        onunconfirmed={() => void refillUnconfirmed()}
    />
{/if}

{#if checkStart !== null}
    <SpeciesCheckSheet
        checks={showcaseRows.filter((row) => row.flagged).map((row) => ({ key: row.key, displayName: row.displayName, scientificName: row.scientificName }))}
        startKey={checkStart}
        window={leaderboardWindow}
        dateRange={loadedSpan === 'custom' && leaderboardWindow ? { start: toLocalYMD(leaderboardWindow.start), end: toLocalYMD(leaderboardWindow.end) } : null}
        nearbyRadiusKm={nearbyCheck?.radiusKm ?? null}
        onclose={() => (checkStart = null)}
        onchanged={() => void loadLeaderboard()}
    />
{/if}
