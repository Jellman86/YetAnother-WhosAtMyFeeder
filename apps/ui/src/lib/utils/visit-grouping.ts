import type { Detection } from '../api';
import type { DetectionVisit as ServerVisit } from '../api/visits';

/**
 * A visit groups captures of a species at one camera over a short window. Frigate emits several frames
 * for a single approach, and the dashboard used to print one card per frame, so a
 * blackbird that landed once could appear four times.
 */
export interface DetectionVisit {
    /** Server visits use the first accessible capture as their stable key. */
    key: string;
    species: string;
    camera: string;
    /** Summary captures, or all captures in local fixture groups. */
    frames: Detection[];
    /** The newest capture. */
    lead: Detection;
    /** The highest-scoring frame, the one worth showing a picture of. */
    best: Detection;
    startTime: string;
    endTime: string;
    needsReview: boolean;
    /** A matching call was heard for at least one frame; a second sensor agrees with the camera. */
    audioConfirmed: boolean;
    /** An owner explicitly confirmed this species in a visible capture of the visit. */
    ownerConfirmed?: boolean;
    captureCount?: number;
    server?: ServerVisit;
    window?: { startTime?: string; endTime?: string };
}

/** Frames further apart than this are separate approaches, not one visit, until the owner sets a gap. */
export const VISIT_GAP_MS = 60 * 1000;

/** The range the backend accepts for `visit_gap_seconds`. */
const MIN_VISIT_GAP_SECONDS = 5;
const MAX_VISIT_GAP_SECONDS = 300;

/**
 * The owner's visit gap in milliseconds, or the default while it is unread or unusable, so a
 * grouping never runs on a gap the backend would refuse.
 */
export function visitGapMs(seconds: number | null | undefined): number {
    if (typeof seconds !== 'number' || !Number.isInteger(seconds)) return VISIT_GAP_MS;
    if (seconds < MIN_VISIT_GAP_SECONDS || seconds > MAX_VISIT_GAP_SECONDS) return VISIT_GAP_MS;
    return seconds * 1000;
}

/** The dashboard's default window, the last 24 hours; Explorer holds the longer history. */
const DESK_WINDOW_MS = 24 * 60 * 60 * 1000;

const UNRESOLVED_LABEL = 'unknown bird';

export interface VisitGroupingOptions {
    /** The saved classifier naming threshold. Null means it has not been loaded. */
    reviewThreshold: number | null;
    gapMs?: number;
}

function timestamp(detection: Detection): number {
    const parsed = Date.parse(detection.detection_time);
    return Number.isNaN(parsed) ? Number.NaN : parsed;
}

/** The classifier gave no species: the label is empty or the "Unknown Bird" placeholder. */
function hasNoSpecies(detection: Detection): boolean {
    const label = (detection.display_name ?? '').trim().toLowerCase();
    return !label || label === UNRESOLVED_LABEL;
}

export function needsReview(detection: Detection, reviewThreshold: number | null): boolean {
    if (hasNoSpecies(detection)) return true;
    if (detection.manual_tagged === true) return false;
    if (reviewThreshold === null || !Number.isFinite(reviewThreshold)) return false;
    return (detection.score ?? 0) < reviewThreshold;
}

/** A person named this species. Tagging a record as unknown confirms nothing. */
function isOwnerConfirmed(detection: Detection): boolean {
    return detection.manual_tagged === true && !hasNoSpecies(detection);
}

/**
 * What an Explorer record can claim was confirmed. A grouped card may wear a capture other than the
 * confirmed one, even one shown as Unknown Bird, so a loaded visit answers for itself; the record
 * still counts while a fresh choice has not reached the visit yet. `lostSinceRead` is the page's
 * own record that it saw this card lose its species or its confirmation after the visit was read.
 */
export function ownerConfirmationScope(
    detection: Detection,
    visit: Pick<ServerVisit, 'owner_confirmed'> | undefined,
    lostSinceRead = false
): 'visit' | 'capture' | null {
    if (visit) return !lostSinceRead && (visit.owner_confirmed === true || isOwnerConfirmed(detection)) ? 'visit' : null;
    return isOwnerConfirmed(detection) ? 'capture' : null;
}

/**
 * A change on this page took the record's species or its owner's confirmation away, as when the
 * model names another bird on Score again. A confirmation read before it may no longer hold.
 */
export function mayHaveLostConfirmation(before: Detection, after: Detection): boolean {
    return (!hasNoSpecies(before) && hasNoSpecies(after)) || (isOwnerConfirmed(before) && !isOwnerConfirmed(after));
}

function belongsToVisit(previous: Detection, candidate: Detection, gapMs: number): boolean {
    if (previous.display_name !== candidate.display_name) return false;
    if (previous.camera_name !== candidate.camera_name) return false;

    const previousAt = timestamp(previous);
    const candidateAt = timestamp(candidate);
    // An unparseable timestamp cannot be shown to be within the window, so it starts
    // its own visit rather than being folded into an unrelated one.
    if (Number.isNaN(previousAt) || Number.isNaN(candidateAt)) return false;

    return Math.abs(previousAt - candidateAt) <= gapMs;
}

function toVisit(frames: Detection[], reviewThreshold: number | null): DetectionVisit {
    const lead = frames[0];
    const best = frames.reduce(
        (strongest, frame) => ((frame.score ?? 0) > (strongest.score ?? 0) ? frame : strongest),
        lead
    );
    const oldest = frames[frames.length - 1];

    return {
        key: lead.frigate_event,
        species: lead.display_name,
        camera: lead.camera_name,
        frames,
        lead,
        best,
        startTime: oldest.detection_time,
        endTime: lead.detection_time,
        needsReview: frames.every((frame) => needsReview(frame, reviewThreshold)),
        ownerConfirmed: frames.some(isOwnerConfirmed),
        // A visit needs a person only if every frame does, but one heard call confirms it.
        // A manual observation has no camera moment for a call to match.
        audioConfirmed: frames.some(
            (frame) => frame.observation_source !== 'manual_upload' && Boolean(frame.audio_confirmed)
        )
    };
}

/**
 * The slice of a detection list the desk describes. Everything on the dashboard (the log,
 * the queue, the camera counts, the sensor comparison) must agree on one window, or the
 * numbers contradict each other. `startsAt` is the window's first instant: the last 24 hours
 * by default, or Today's local midnight.
 */
export function withinDeskWindow(
    detections: readonly Detection[],
    now: number = Date.now(),
    startsAt: number = now - DESK_WINDOW_MS
): Detection[] {
    return detections.filter((detection) => {
        const at = timestamp(detection);
        // Keep anything we cannot place rather than silently dropping a real detection.
        if (Number.isNaN(at)) return true;
        return at >= startsAt;
    });
}

/**
 * Fold a newest-first detection list into visits. Pure: the input array is left alone.
 */
export function groupDetectionsIntoVisits(
    detections: readonly Detection[],
    { reviewThreshold, gapMs = VISIT_GAP_MS }: VisitGroupingOptions
): DetectionVisit[] {
    if (detections.length === 0) return [];

    const ordered = [...detections].sort((left, right) => {
        const leftAt = timestamp(left);
        const rightAt = timestamp(right);
        if (Number.isNaN(leftAt) && Number.isNaN(rightAt)) return 0;
        if (Number.isNaN(leftAt)) return 1;
        if (Number.isNaN(rightAt)) return -1;
        return rightAt - leftAt;
    });

    const visits: Detection[][] = [];
    for (const detection of ordered) {
        const current = visits.find((frames) => belongsToVisit(frames[frames.length - 1], detection, gapMs));
        if (current && detection.observation_source !== 'manual_upload' && detection.display_name.trim().toLowerCase() !== UNRESOLVED_LABEL) {
            current.push(detection);
        } else {
            visits.push([detection]);
        }
    }

    return visits.map((frames) => toVisit(frames, reviewThreshold));
}

/** Loaded summaries carry their full capture count even when the timeline is closed. */
export function fromServerVisit(visit: ServerVisit, window?: { startTime?: string; endTime?: string }): DetectionVisit {
    const captures = [visit.representative, visit.latest, visit.peak_capture].filter((capture): capture is Detection => capture !== null);
    const unique = [...new Map(captures.map((capture) => [capture.frigate_event, capture])).values()];
    return {
        key: visit.visit_id, species: visit.representative.display_name,
        camera: visit.representative.camera_name, frames: unique,
        lead: visit.latest, best: visit.representative,
        startTime: visit.start_time, endTime: visit.end_time,
        needsReview: visit.needs_review, audioConfirmed: visit.audio_confirmed,
        ownerConfirmed: visit.owner_confirmed === true,
        captureCount: visit.capture_count, server: visit, window
    };
}
