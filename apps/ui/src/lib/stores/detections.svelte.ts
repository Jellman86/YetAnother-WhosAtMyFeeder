import { untrack } from 'svelte';
import {
    type Detection,
    type VideoClassificationDiagnostics,
    fetchEvents,
    fetchEventsCount
} from '../api';
import { logger } from '../utils/logger';
import { getErrorMessage, isTransientRequestError } from '../utils/error-handling';
import { toLocalYMD } from '../utils/date-only';
import { startsWaiting, waitsForOwner } from '../utils/held-capture';
import { isSameSpecies, namesAnotherSpecies } from '../utils/species-identity';
import { StaleTracker } from '../utils/stale_tracker';
import { refreshCoordinator } from './refresh_coordinator.svelte';
import type { LiveLabelNames } from '../live-label-names';
import type { AnalysisAnnouncements } from '../app/analysis-announcements';
import { requestLanguage } from '../i18n/api-language.svelte';

// A Record edit can include evidence from an older detail read. Keep it out of shared list updates.
const detailEvidenceFields = new Set(['bird_summary', 'reading_agreement', 'snapshot_reading', 'video_reading']);

/** The names the server writes in the reader's language; a patch keeps them only in that language. */
const languageBearingFields = ['common_name', 'audio_species', 'audio_context_species'] as const;

function withoutLanguageBearingNames(patch: Partial<Detection>): Partial<Detection> {
    const kept: Partial<Detection> = { ...patch };
    for (const field of languageBearingFields) delete kept[field];
    return kept;
}

function liveDetectionEntries(detection: Partial<Detection>): [string, unknown][] {
    return Object.entries(detection).filter(([key, value]) => !detailEvidenceFields.has(key) && value !== undefined);
}

interface FrameResult {
    score: number;
    /** The classifier's own label; `names` holds what a reader is shown. */
    label: string;
    names?: LiveLabelNames | null;
    thumb?: string | null;
}

/** The dashboard store's cancellation keys, distinct from every page's own. */
export const DETECTIONS_STORE_REQUEST_KEYS = {
    list: 'detections-store:list',
    count: 'detections-store:count'
} as const;

export interface ReclassificationProgress {
    eventId: string;
    strategy?: string | null;
    currentFrame: number;
    totalFrames: number;
    modelName?: string | null;
    ramUsage?: string | null;
    frameResults: FrameResult[];
    status: 'running' | 'completed';
    startedAt: number;
    lastUpdateAt: number;
    completedAt?: number | null;
    results?: unknown; // Final results from backend
    outcome?: 'success' | 'no_result' | 'failed' | null;
    reason?: string | null;
    diagnostics?: VideoClassificationDiagnostics | null;
    // Set when the backend downgrades a video run to snapshot mid-flight (e.g.
    // clip_not_retained, event_not_found with no cached clip).  The UI uses
    // this to swap the frame-ribbon "video analysis" framing for a "snapshot
    // fallback" state instead of silently carrying on.
    fallbackFrom?: string | null;
    fallbackReason?: string | null;
}

/** One record's change, told as it happens to whatever shows a list of records. */
export interface RecordChange {
    /** `left`: it was hidden or deleted, or now waits for the owner, so the ordinary lists no longer hold it. */
    kind: 'arrived' | 'updated' | 'left';
    id: string;
    /** The record as it is known now; null when only its leaving is. */
    capture: Partial<Detection> | null;
    /** The record as this browser knew it before, or null when it did not. */
    previous: Partial<Detection> | null;
    /** When it was captured, where the change said so. */
    at: string | null;
    /** It left by being hidden, so the hidden list holds it. */
    hidden: boolean;
    /** Made on this page, rather than heard over the live stream. */
    own: boolean;
}

// Svelte 5 shared state
export class DetectionsStore {
    detections = $state<Detection[]>([]);
    totalToday = $state(0);
    isLoading = $state(false);
    /**
     * Whether the recent history has been read for this access: until it has, an empty list
     * means "not known yet", not "nothing there", and screens must not claim a quiet day.
     */
    historyStatus = $state<'pending' | 'ready' | 'failed'>('pending');
    connected = $state(false);
    progressMap = $state<Map<string, ReclassificationProgress>>(new Map());
    /**
     * The media version each event was given when its latest run settled, kept apart from
     * progressMap so an open record can reread its saved photograph once the run settles, without
     * reacting to every progress tick, and even after its overlay was dismissed or pruned.
     */
    settledReclassifications = $state<Map<string, number>>(new Map());
    /**
     * Advanced when the recent history changes after it was first read: an edit, a live update,
     * or a later read that brought different rows. Reading the history the first time is not a
     * change, so pages that reload after edits do not read twice on every cold load.
     */
    mutationVersion = $state(0);
    publicHistoryVersion = $state(0);
    /**
     * Advanced the moment a visitor learns that records left what they may see (a hide, a delete
     * or a change of sharing), before anything is read again. An answer requested at an earlier
     * count may hold those records and must not be shown. It never goes back, so an answer from
     * before an access change cannot match a later count.
     */
    publicNarrowingEpoch = $state(0);
    /**
     * Advanced when an owner's live stream comes back after a gap. Records may have been added, changed
     * or removed meanwhile, and nothing will say which, so lists on screen offer to be read again.
     */
    missedChanges = $state(0);
    /** The live stream, which alone tells a visitor of a narrowing, dropped since their history was last read. */
    private mayHaveMissedNarrowing = false;
    patchMap = $state<Map<string, Partial<Detection>>>(new Map());
    /**
     * The last record the server moved to Garden after an identification named a bird the owner
     * keeps. It has left the lists, so a page still showing it learns of the move here.
     */
    movedToGarden = $state.raw<Detection | null>(null);

    private MAX_ITEMS = 50;
    private MAX_RECLASSIFICATION_FRAMES = 240;
    private MAX_PATCH_ITEMS = 2000;
    private MAX_SETTLED_ITEMS = 2000;
    /**
     * Versions are drawn from one sequence for the life of the document and never reset, so an
     * access change that forgets which events settled cannot hand out a URL this page has already
     * cached with an older photograph.
     */
    private lastMediaVersion = 0;
    private loadPromise: Promise<boolean> | null = null;
    private accessGeneration = 0;
    /** The language the history on screen was read in, or null before it has been read. */
    private historyLanguage: string | null = null;
    /** Advanced by each accepted owner bird edit; a list read before it is not applied. */
    private ownerEvidenceEpoch = 0;
    private queuedOwnerRefresh: Promise<void> | null = null;
    private queuedOwnerRefreshToken: symbol | null = null;

    private readonly staleTracker = new StaleTracker(30_000); // 30 seconds

    constructor() {
        refreshCoordinator.register(() => this.refreshIfStale());
    }

    private markMutated() {
        this.mutationVersion += 1;
    }

    private readonly recordListeners = new Set<(change: RecordChange) => void>();

    /**
     * Hears every record change as it happens; returns the call that stops it. `mutationVersion`
     * says only that something changed, so a list of one species reread itself for every other (#1390).
     */
    onRecordChange(listener: (change: RecordChange) => void): () => void {
        this.recordListeners.add(listener);
        return () => this.recordListeners.delete(listener);
    }

    private tell(change: RecordChange): void {
        for (const listener of [...this.recordListeners]) listener(change);
    }

    private knownRecord(eventId: string): Partial<Detection> | null {
        const row = this.detections.find((detection) => detection.frigate_event === eventId);
        const patch = this.patchMap.get(eventId);
        return row || patch ? { ...row, ...patch } : null;
    }

    private rememberPatch(updated: Partial<Detection>) {
        const eventId = typeof updated?.frigate_event === 'string' ? updated.frigate_event.trim() : '';
        if (!eventId) return;

        const definedEntries = liveDetectionEntries(updated);
        if (definedEntries.length === 0) return;

        const patch = Object.fromEntries(definedEntries) as Partial<Detection>;
        const next = new Map(this.patchMap);
        const existing = next.get(eventId) ?? {};
        // Refresh insertion order for LRU-style pruning.
        next.delete(eventId);
        next.set(eventId, { ...existing, ...patch });

        while (next.size > this.MAX_PATCH_ITEMS) {
            const oldestKey = next.keys().next().value;
            if (!oldestKey) break;
            next.delete(oldestKey);
        }
        this.patchMap = next;
    }

    /** How many open views show the recent history; it is read only while there is one. */
    private consumers = 0;

    /**
     * A view that shows the recent history opened: it is read the first time in this access, then
     * only when stale, while at least one such view is open. Returns the call that closes the view.
     * Pages that do not show it never call this, so a cold visit to About or a Settings tab, or a
     * route visited after the Dashboard, asks nothing about recent detections.
     */
    follow(): () => void {
        this.consumers += 1;
        if (this.historyStatus === 'pending') void this.loadInitial();
        else void this.refreshIfStale();
        let open = true;
        return () => {
            if (!open) return;
            open = false;
            this.consumers -= 1;
        };
    }

    async refreshIfStale(): Promise<void> {
        // The first read of an access is the app's to start; a refresh sweep must not race it.
        if (this.consumers === 0 || this.isLoading || this.historyStatus === 'pending' || !this.staleTracker.isStale()) return;
        await this.loadInitial();
    }

    /** Drop session-specific data before fetching a different access projection. */
    resetForAccessChange(): void {
        this.accessGeneration += 1;
        this.loadPromise = null;
        this.queuedOwnerRefresh = null;
        this.isLoading = false;
        this.historyStatus = 'pending';
        this.clearHistory();
        this.progressMap = new Map();
        this.settledReclassifications = new Map();
        this.publicHistoryVersion = 0;
        this.publicNarrowingEpoch += 1;
        this.staleTracker.reset();
    }

    /**
     * The language on screen changed, or an owner renamed a species. The edits and live updates held
     * stay, without the names they were written in, and the history is read again once, while a view shows
     * it; a read already in flight reads again when it lands. With no view open, the next one reads.
     */
    namesChanged(): void {
        if (this.patchMap.size > 0) {
            this.patchMap = new Map([...this.patchMap].map(([eventId, patch]) => [eventId, withoutLanguageBearingNames(patch)]));
        }
        this.staleTracker.reset();
        if (this.consumers > 0 && !this.loadPromise) void this.loadInitial();
    }

    /** Records left a visitor's history; synchronous, so it lands before any answer still in flight. */
    markPublicHistoryNarrowed(): void {
        this.publicNarrowingEpoch += 1;
    }

    /** The owner's live stream was away: what it would have told is lost. */
    markChangesMissed(): void {
        this.missedChanges += 1;
    }

    private clearHistory(): void {
        const hadHistory = this.detections.length > 0 || this.totalToday > 0 || this.patchMap.size > 0;
        this.detections = [];
        this.totalToday = 0;
        this.patchMap = new Map();
        this.movedToGarden = null;
        if (hadHistory) this.markMutated();
    }

    /**
     * A visitor's history changed. Views that show the recent list read it again; a visitor whose
     * page does not show it reads it only for live announcements (`includeList`).
     */
    async refreshPublicHistory({ includeList = false }: { includeList?: boolean } = {}): Promise<void> {
        // Whatever is held may have been withdrawn while nobody could say so: it goes before the read.
        if (this.mayHaveMissedNarrowing) {
            this.markPublicHistoryNarrowed();
            this.mayHaveMissedNarrowing = !this.connected;
        }
        const epoch = this.publicNarrowingEpoch;
        // A notification during an existing fetch must cause a new fetch after it,
        // rather than joining a response that predates an owner visibility change.
        if (this.loadPromise) await this.loadPromise;
        // A narrowing already queued its own refresh (or a reload on a sharing change).
        // This earlier refresh must not release views waiting for that one.
        if (epoch !== this.publicNarrowingEpoch) return;
        // Whether a view shows the list is decided after that wait: the Dashboard may have closed
        // during it. With none open, anything held is withdrawn rather than kept past a visibility
        // change, and the next view to open reads it afresh; open guest modals and the Explorer
        // revalidate from the version. A live announcement reads the list regardless.
        if (this.consumers === 0 && !includeList) {
            this.clearHistory();
            this.historyStatus = 'pending';
            this.publicHistoryVersion += 1;
            return;
        }
        const loaded = await this.loadInitial();
        if (epoch !== this.publicNarrowingEpoch) return;
        if (!loaded) {
            this.clearHistory();
            this.historyStatus = 'failed';
        }
        // Revalidate open guest modals and Explorer even if recent history failed.
        this.publicHistoryVersion += 1;
        if (!loaded) throw new Error('Public history refresh failed');
    }

    /**
     * Bird summaries come from the server after an owner correction or exclusion, never from a
     * client patch. Edits arriving together share one load after any read already in flight.
     */
    refreshAfterOwnerEdit(): Promise<void> {
        this.ownerEvidenceEpoch += 1;
        if (this.queuedOwnerRefresh) return this.queuedOwnerRefresh;
        const generation = this.accessGeneration;
        const pending = this.loadPromise;
        const token = Symbol('owner-refresh');
        this.queuedOwnerRefreshToken = token;
        this.queuedOwnerRefresh = (async () => {
            await pending;
            // Once started, a later edit queues behind this load rather than joining it.
            if (this.queuedOwnerRefreshToken === token) this.queuedOwnerRefresh = null;
            if (generation !== this.accessGeneration) return;
            await this.loadInitial();
        })();
        return this.queuedOwnerRefresh;
    }

    async loadInitial(): Promise<boolean> {
        if (this.loadPromise) return this.loadPromise;
        const generation = this.accessGeneration;
        const narrowingEpoch = untrack(() => this.publicNarrowingEpoch);
        const evidenceEpoch = this.ownerEvidenceEpoch;
        this.loadPromise = (async () => {
            this.isLoading = true;
            try {
                let read = await this.readRecentHistory();
                // An answer asked for in a language no longer on screen names its birds in that one.
                while (read.language !== requestLanguage() && narrowingEpoch === this.publicNarrowingEpoch) {
                    read = await this.readRecentHistory();
                }
                const { recent, countResult, language } = read;
                if (narrowingEpoch !== this.publicNarrowingEpoch) return false;
                // Read before an owner bird edit: the queued refresh supplies the current rows.
                if (evidenceEpoch !== this.ownerEvidenceEpoch) return true;
                // A newer authoritative read can reopen a choice (for example after reanalysis
                // in another tab). Do not retain an older owner patch after that row leaves the page.
                for (const detection of recent) {
                    const patch = this.patchMap.get(detection.frigate_event);
                    if (patch?.manual_tagged === true && patch.classification_input?.source === 'owner_species_choice') {
                        this.rememberPatch(detection);
                    }
                }
                // The same history in another language is not a change: views read their own again.
                const changed = this.historyStatus === 'ready'
                    && language === this.historyLanguage
                    && (countResult.count !== this.totalToday || JSON.stringify(recent) !== JSON.stringify(this.detections));
                this.detections = recent;
                this.totalToday = countResult.count;
                this.historyLanguage = language;
                this.historyStatus = 'ready';
                if (changed) this.markMutated();
                this.staleTracker.touch();
                return true;
            } catch (e) {
                if (isTransientRequestError(e)) {
                    logger.warn('Initial detections fetch failed (transient)', {
                        message: getErrorMessage(e)
                    });
                } else {
                    logger.error('Failed to load initial detections', e);
                }
                // History already shown stays shown; only a first read that failed is unknown.
                if (narrowingEpoch === this.publicNarrowingEpoch && this.historyStatus !== 'ready') this.historyStatus = 'failed';
                return false;
            } finally {
                // A superseded owner request must not unlock/clear a guest load.
                if (generation === this.accessGeneration) {
                    this.isLoading = false;
                    this.loadPromise = null;
                }
            }
        })();
        return this.loadPromise;
    }

    private async readRecentHistory(): Promise<{ recent: Detection[]; countResult: Awaited<ReturnType<typeof fetchEventsCount>>; language: string | null }> {
        // Read before the requests go out: they are asked in the language on screen at this moment.
        const language = requestLanguage();
        const d = new Date();
        d.setDate(d.getDate() - 3);
        const startDate = toLocalYMD(d);
        const [recent, countResult] = await Promise.all([
            fetchEvents({
                limit: this.MAX_ITEMS,
                startDate,
                requestKey: DETECTIONS_STORE_REQUEST_KEYS.list
            }),
            fetchEventsCount({
                startDate: toLocalYMD(),
                endDate: toLocalYMD(),
                requestKey: DETECTIONS_STORE_REQUEST_KEYS.count
            })
        ]);
        return { recent, countResult, language };
    }

    addDetection(detection: Detection) {
        if (!detection || typeof detection.frigate_event !== 'string' || detection.frigate_event.trim().length === 0) {
            logger.warn('Skipping invalid detection payload without event id', { detection });
            return;
        }
        const previous = this.knownRecord(detection.frigate_event);
        this.insert(detection);
        this.tell({
            kind: !previous ? 'arrived' : startsWaiting(previous, detection) ? 'left' : 'updated',
            id: detection.frigate_event,
            capture: this.knownRecord(detection.frigate_event),
            previous,
            at: detection.detection_time ?? null,
            hidden: false,
            own: false
        });
    }

    private insert(detection: Detection) {
        this.rememberPatch(detection);
        if (waitsForOwner(detection)) {
            this.withhold(detection.frigate_event);
            this.markMutated();
            return;
        }
        if (!this.detections.find(d => d.frigate_event === detection.frigate_event)) {
            this.detections = [detection, ...this.detections].slice(0, this.MAX_ITEMS);
            this.totalToday++;
        }
        this.markMutated();
    }

    recordOwnerSpeciesChoice(updated: Detection): void {
        this.updateDetection(updated);
        void this.refreshAfterOwnerEdit();
    }

    updateDetection(updated: Detection, options?: { fromSse?: boolean; movedToGarden?: boolean }) {
        const previous = this.knownRecord(updated.frigate_event);
        const applied = this.applyUpdate(updated, options);
        const hidden = applied.is_hidden === true;
        const left = hidden || startsWaiting(previous, applied);
        this.tell({
            kind: left ? 'left' : 'updated',
            id: updated.frigate_event,
            capture: { ...previous, ...this.knownRecord(updated.frigate_event), ...(left ? applied : {}) },
            previous,
            at: applied.detection_time ?? previous?.detection_time ?? null,
            hidden,
            own: options?.fromSse !== true
        });
    }

    /** Applies an update to what is held, and answers with it as it was applied. */
    private applyUpdate(updated: Detection, options?: { fromSse?: boolean; movedToGarden?: boolean }): Detection {
        let effectiveUpdate = updated;
        const activeLanguage = requestLanguage();
        if (options?.fromSse && activeLanguage && activeLanguage !== 'en') {
            const listRow = this.detections.find(d => d.frigate_event === updated.frigate_event);
            const patchRow = this.patchMap.get(updated.frigate_event);
            const existing = patchRow ? { ...listRow, ...patchRow } : listRow;
            // SSE broadcasts raw stored DB names rather than per-viewer localized names.
            // Unless the bird is known to have changed, leave the name out: what holds the
            // reader's own name keeps it (here, or a page's own row through withLiveFields).
            const kept: Partial<Detection> = {};
            if (!namesAnotherSpecies(existing, updated)) kept.common_name = existing?.common_name || undefined;
            if (isSameSpecies(existing, updated) && existing?.audio_confirmed && updated.audio_confirmed && existing.audio_species) {
                kept.audio_species = existing.audio_species;
            }
            effectiveUpdate = { ...updated, ...kept };
        }
        this.rememberPatch(effectiveUpdate);
        if (effectiveUpdate.is_hidden) {
            if (options?.movedToGarden) this.movedToGarden = effectiveUpdate;
            this.forget(effectiveUpdate.frigate_event, effectiveUpdate.detection_time);
            return effectiveUpdate;
        }
        if (this.movedToGarden?.frigate_event === effectiveUpdate.frigate_event) this.movedToGarden = null;
        if (waitsForOwner(effectiveUpdate)) {
            this.withhold(effectiveUpdate.frigate_event);
            this.markMutated();
            return effectiveUpdate;
        }

        const index = this.detections.findIndex(d => d.frigate_event === effectiveUpdate.frigate_event);
        const definedEntries = liveDetectionEntries(effectiveUpdate);
        if (definedEntries.length === 0) return effectiveUpdate;
        const definedPatch = Object.fromEntries(definedEntries) as Partial<Detection>;
        if (index !== -1) {
            // Preserve existing fields when SSE payloads omit optional values.
            const existing = this.detections[index];
            const changed = definedEntries.some(
                ([key, value]) => existing[key as keyof Detection] !== value
            );
            if (!changed) {
                this.markMutated();
                return effectiveUpdate;
            }
            this.detections[index] = { ...existing, ...definedPatch };
        } else {
            this.insert(definedPatch as Detection);
            return effectiveUpdate;
        }
        this.markMutated();
        return effectiveUpdate;
    }

    /**
     * A capture that waits for the owner is part of no list or count here. The caller marks the
     * change so pages read their totals and Needs your call again.
     */
    private withhold(eventId: string) {
        const listed = this.detections.find((detection) => detection.frigate_event === eventId);
        if (!listed) return;
        this.detections = this.detections.filter((detection) => detection.frigate_event !== eventId);
        if (listed.detection_time.startsWith(toLocalYMD()) && this.totalToday > 0) this.totalToday--;
    }

    removeDetection(eventId: string, detectionDate?: string) {
        const previous = this.knownRecord(eventId);
        this.forget(eventId, detectionDate);
        if (!eventId) return;
        this.tell({ kind: 'left', id: eventId, capture: null, previous, at: detectionDate ?? previous?.detection_time ?? null, hidden: false, own: false });
    }

    private forget(eventId: string, detectionDate?: string) {
        if (eventId) {
            const next = new Map(this.patchMap);
            next.delete(eventId);
            this.patchMap = next;
        }
        const wasInList = this.detections.find(d => d.frigate_event === eventId);
        if (wasInList) {
            this.detections = this.detections.filter(d => d.frigate_event !== eventId);
        }
        if (eventId) {
            // Even when a deleted or hidden event fell outside the 50-row buffer, server-side
            // window totals (such as the daily summary's unresolved count) still need a refresh.
            this.markMutated();
        }

        const today = toLocalYMD();
        const isToday =
            detectionDate
                ? detectionDate.startsWith(today)
                : (wasInList && wasInList.detection_time.startsWith(today));

        if (isToday && this.totalToday > 0) {
            this.totalToday--;
        }
    }

    setConnected(status: boolean) {
        if (this.connected && !status) this.mayHaveMissedNarrowing = true;
        this.connected = status;
    }

    private toSafeInt(value: unknown, fallback: number, min = 0): number {
        const parsed = Number(value);
        if (!Number.isFinite(parsed)) return fallback;
        return Math.max(min, Math.floor(parsed));
    }

    private reclassificationListener: AnalysisAnnouncements | null = null;

    /** Hears each analysis run start and end (by its event and start time), for the page's announcer. */
    setReclassificationListener(listener: AnalysisAnnouncements | null) {
        this.reclassificationListener = listener;
    }

    startReclassification(eventId: string, totalFrames: number = 15, strategy: string | null = null) {
        if (!eventId || typeof eventId !== 'string') return;
        const now = Date.now();
        const normalizedTotal = Math.min(
            this.MAX_RECLASSIFICATION_FRAMES,
            this.toSafeInt(totalFrames, 1, 1)
        );
        const existing = this.progressMap.get(eventId);
        if (
            existing &&
            existing.status === 'running' &&
            existing.currentFrame === 0 &&
            existing.totalFrames === normalizedTotal &&
            (existing.strategy ?? null) === strategy
        ) {
            return;
        }
        const newMap = new Map(this.progressMap);
        newMap.set(eventId, {
            eventId,
            strategy,
            currentFrame: 0,
            totalFrames: normalizedTotal,
            frameResults: [],
            status: 'running',
            startedAt: now,
            lastUpdateAt: now,
            completedAt: null
        });
        this.progressMap = newMap;
        this.reclassificationListener?.started(eventId, now);
    }

    updateReclassificationProgress(
        eventId: string,
        currentFrame: number,
        totalFrames: number,
        frameScore: number,
        topLabel: string,
        frameThumb?: string | null,
        modelName?: string | null,
        ramUsage?: string | null,
        topLabelNames?: LiveLabelNames | null
    ) {
        if (!eventId || typeof eventId !== 'string') return;
        const now = Date.now();
        const newMap = new Map(this.progressMap);
        const existing = newMap.get(eventId);
        
        if (existing) {
            // Never revive a completed overlay on a late/out-of-order progress frame.
            if (existing.status === 'completed') return;
            const safeCurrentFrame = this.toSafeInt(currentFrame, existing.currentFrame, 0);
            const safeTotalFrames = this.toSafeInt(totalFrames, existing.totalFrames, 1);
            const boundedCurrentFrame = Math.min(this.MAX_RECLASSIFICATION_FRAMES, safeCurrentFrame);
            const boundedTotalFrames = Math.min(this.MAX_RECLASSIFICATION_FRAMES, safeTotalFrames);
            
            // Trust backend's total frames if it's explicitly provided and valid
            const nextTotalFrames = boundedTotalFrames > 0 
                ? boundedTotalFrames 
                : Math.max(1, existing.totalFrames, boundedCurrentFrame);
                
            const nextCurrentFrame = Math.min(
                nextTotalFrames,
                Math.max(existing.currentFrame, boundedCurrentFrame)
            );
            const slot = Math.min(
                nextTotalFrames - 1,
                Math.max(0, (boundedCurrentFrame > 0 ? boundedCurrentFrame : nextCurrentFrame) - 1)
            );
            const nextModelName = modelName ?? existing.modelName ?? null;
            const nextRamUsage = ramUsage ?? existing.ramUsage ?? null;
            const previousFrame = existing.frameResults[slot];
            const safeFrameScore = Number.isFinite(frameScore) ? frameScore : 0;
            const safeTopLabel = typeof topLabel === 'string' ? topLabel : String(topLabel ?? '');
            const nextTopLabelNames = topLabelNames ?? null;
            const sameNames = JSON.stringify(previousFrame?.names ?? null) === JSON.stringify(nextTopLabelNames);
            const sameFrameResult = Boolean(
                previousFrame &&
                previousFrame.score === safeFrameScore &&
                previousFrame.label === safeTopLabel &&
                previousFrame.thumb === frameThumb &&
                sameNames
            );
            if (
                sameFrameResult &&
                nextCurrentFrame === existing.currentFrame &&
                nextTotalFrames === existing.totalFrames &&
                nextModelName === (existing.modelName ?? null) &&
                nextRamUsage === (existing.ramUsage ?? null)
            ) {
                return;
            }

            const frameResults = [...existing.frameResults];
            if (frameResults.length < nextTotalFrames) {
                frameResults.length = nextTotalFrames;
            }

            frameResults[slot] = {
                score: safeFrameScore,
                label: safeTopLabel,
                names: topLabelNames ?? null,
                thumb: frameThumb
            };
            newMap.set(eventId, {
                ...existing,
                currentFrame: nextCurrentFrame,
                totalFrames: nextTotalFrames,
                modelName: nextModelName,
                ramUsage: nextRamUsage,
                frameResults,
                status: 'running',
                lastUpdateAt: now
            });
            this.progressMap = newMap;
        }
    }

    completeReclassification(
        eventId: string,
        results: unknown,
        outcome: ReclassificationProgress['outcome'] = null,
        reason: string | null = null,
        diagnostics: VideoClassificationDiagnostics | null = null
    ) {
        const now = Date.now();
        const newMap = new Map(this.progressMap);
        const existing = newMap.get(eventId);
        // A repeated completion for a run already shown as finished has no new work to read.
        if (existing?.status !== 'completed') this.noteReclassificationSettled(eventId);
        if (existing) this.reclassificationListener?.finished(eventId, existing.startedAt);
        if (existing) {
            newMap.set(eventId, {
                ...existing,
                status: 'completed',
                lastUpdateAt: now,
                completedAt: now,
                results,
                outcome,
                reason,
                diagnostics
            });
            this.progressMap = newMap;
        }
    }

    pruneReclassifications(runningTimeoutMs: number = 90_000, completedRetentionMs: number = 35_000): boolean {
        const now = Date.now();
        const newMap = new Map(this.progressMap);
        let changed = false;

        for (const [eventId, progress] of newMap.entries()) {
            if (progress.status === 'running') {
                if (now - progress.lastUpdateAt > runningTimeoutMs) {
                    // A run that went silent has ended for whoever was listening.
                    this.reclassificationListener?.finished(eventId, progress.startedAt);
                    newMap.delete(eventId);
                    changed = true;
                }
                continue;
            }

            const completedAt = progress.completedAt ?? progress.lastUpdateAt;
            if (now - completedAt > completedRetentionMs) {
                newMap.delete(eventId);
                changed = true;
            }
        }

        if (changed) {
            this.progressMap = newMap;
        }
        return changed;
    }

    markReclassificationStrategyChanged(
        eventId: string,
        from: string | null,
        to: string | null,
        reason: string | null
    ) {
        if (!eventId || typeof eventId !== 'string') return;
        const existing = this.progressMap.get(eventId);
        // No progress entry means the overlay is not open (e.g. manual reclassify
        // that downgraded before it ever opened a video overlay) — silently drop.
        if (!existing) return;
        // Never revive a completed overlay: a late strategy_changed SSE (arriving
        // after reclassification_completed due to out-of-order delivery) must not
        // flip a finished result back into the "running snapshot fallback" state.
        if (existing.status === 'completed') return;
        const newMap = new Map(this.progressMap);
        newMap.set(eventId, {
            ...existing,
            strategy: to ?? existing.strategy ?? null,
            fallbackFrom: from ?? null,
            fallbackReason: reason ?? null,
            lastUpdateAt: Date.now()
        });
        this.progressMap = newMap;
    }

    /** A hard failure can follow partly saved work, so the record is reread as well as closed. */
    failReclassification(eventId: string) {
        this.noteReclassificationSettled(eventId);
        this.dismissReclassification(eventId);
    }

    private noteReclassificationSettled(eventId: string) {
        if (!eventId || typeof eventId !== 'string') return;
        const next = new Map(this.settledReclassifications);
        this.lastMediaVersion += 1;
        next.delete(eventId);
        next.set(eventId, this.lastMediaVersion);
        while (next.size > this.MAX_SETTLED_ITEMS) {
            const oldestKey = next.keys().next().value;
            if (!oldestKey) break;
            next.delete(oldestKey);
        }
        this.settledReclassifications = next;
    }

    /** A species correction moved the photo behind the same address (an uploaded video's, #481). */
    notePhotoChanged(eventId: string) {
        this.noteReclassificationSettled(eventId);
    }

    /** 0 until a run for the event settles; afterwards a version no earlier settle has used. */
    settledMediaVersion(eventId: string): number {
        return this.settledReclassifications.get(eventId) ?? 0;
    }

    dismissReclassification(eventId: string) {
        const existing = this.progressMap.get(eventId);
        if (existing) this.reclassificationListener?.finished(eventId, existing.startedAt);
        const newMap = new Map(this.progressMap);
        newMap.delete(eventId);
        this.progressMap = newMap;
    }

    getReclassificationProgress(eventId: string): ReclassificationProgress | undefined {
        return this.progressMap.get(eventId);
    }

    getDetectionPatch(eventId: string): Partial<Detection> | undefined {
        return this.patchMap.get(eventId);
    }
}

export const detectionsStore = new DetectionsStore();
