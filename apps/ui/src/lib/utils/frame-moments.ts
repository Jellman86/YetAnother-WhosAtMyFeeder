import type { SnapshotCandidate } from '../api';

/**
 * A moment of the visit that can be the record's photograph.
 *
 * The classifier produces several candidates per frame: the whole scene, a crop guided by the
 * camera's box, a crop from the bird detector. Which subsystem produced a picture is the app's
 * own plumbing (#256). Ordinary framings of one frame fold into one thumbnail. When the detector
 * finds several birds in that frame, each crop becomes a separate photograph choice. A photograph
 * the record used before a later run replaced it is a moment of its own: no frame, no time.
 */
export interface FrameMoment {
    /** Stable identity within the strip. */
    key: string;
    /** 1-based place in the strip, in time order. */
    position: number;
    frameIndex: number | null;
    offsetSeconds: number | null;
    /** The framing closest on the bird, if the moment has one. */
    crop: SnapshotCandidate | null;
    /** The uncropped scene for the same moment, if the moment has one. */
    whole: SnapshotCandidate | null;
    /** What the model read in this moment, from the photograph shown. */
    read: {
        label: string;
        score: number | null;
        commonName?: string | null;
        scientificName?: string | null;
    } | null;
    /** The camera's own saved snapshot, which has no candidate record. */
    asRecorded: boolean;
    /** A photograph kept when a later run replaced it. Which frame it shows, and when, is unknown. */
    previous: SnapshotCandidate | null;
    /** Multi-bird frames expose their photographs; ordinary frames fold their framings. */
    choice: 'as_recorded' | 'previous' | 'folded' | 'crop' | 'whole';
    /**
     * Every candidate this thumbnail stands for, the one shown first. Removing the thumbnail
     * removes all of them, so another framing of the same frame cannot take its place (#1107).
     * A crop's whole-scene preview is not one of its members.
     */
    members: SnapshotCandidate[];
}

export const AS_RECORDED_KEY = 'as-recorded';

const WHOLE_SCENE_MODES = new Set(['full_frame', 'hq_candidate_full_frame']);
// The tracked region is the camera's own subject, so it is a framing of the frame and never one
// more bird; it is also the loosest crop, so it comes last.
const CROP_PREFERENCE = ['model_crop', 'frigate_hint_crop', 'frigate_region_crop'];
const PREVIOUS_PHOTO_MODE = 'retained_photo';

function isWholeSceneCandidate(candidate: SnapshotCandidate): boolean {
    return WHOLE_SCENE_MODES.has(candidate.source_mode);
}

// The candidate the server names as the photograph outranks a row's selected flag, which can be stale.
function pickWhole(candidates: SnapshotCandidate[], currentId: string | null): SnapshotCandidate | null {
    const wholes = candidates.filter(isWholeSceneCandidate);
    return wholes.find((candidate) => candidate.candidate_id === currentId)
        ?? wholes.find((candidate) => candidate.selected) ?? wholes[0] ?? null;
}

/** The shown candidate first, then the rest in their given order. */
function shownFirst(shown: SnapshotCandidate | null, candidates: SnapshotCandidate[]): SnapshotCandidate[] {
    return shown ? [shown, ...candidates.filter((candidate) => candidate !== shown)] : candidates;
}

function pickCrop(candidates: SnapshotCandidate[], currentId: string | null): SnapshotCandidate | null {
    const crops = candidates.filter((candidate) => !isWholeSceneCandidate(candidate));
    if (crops.length === 0) return null;
    const selected = crops.find((candidate) => candidate.candidate_id === currentId) ?? crops.find((candidate) => candidate.selected);
    if (selected) return selected;
    for (const mode of CROP_PREFERENCE) {
        const preferred = crops
            .filter((candidate) => candidate.source_mode === mode)
            .sort((a, b) => b.ranking_score - a.ranking_score)[0];
        if (preferred) return preferred;
    }
    return [...crops].sort((a, b) => b.ranking_score - a.ranking_score)[0] ?? null;
}

function pickRead(candidate: SnapshotCandidate | null): FrameMoment['read'] {
    if (!candidate?.classifier_label?.trim()) return null;
    const read: NonNullable<FrameMoment['read']> = {
        label: candidate.classifier_label,
        score: candidate.classifier_score ?? null
    };
    if (candidate.classifier_common_name) read.commonName = candidate.classifier_common_name;
    if (candidate.classifier_scientific_name) read.scientificName = candidate.classifier_scientific_name;
    return read;
}

function cropsAreSpatiallyDistinct(left: SnapshotCandidate, right: SnapshotCandidate): boolean {
    const a = left.crop_box;
    const b = right.crop_box;
    if (!a || !b || a.length < 4 || b.length < 4) return false;
    return Math.min(a[2], b[2]) <= Math.max(a[0], b[0])
        || Math.min(a[3], b[3]) <= Math.max(a[1], b[1]);
}

/**
 * Fold candidates into moments, oldest first. The camera's own snapshot, when it is still
 * available, leads the strip: it is the one picture that exists before any analysis ran. Earlier
 * photographs follow it, each on its own, since they too came before the run that replaced them.
 */
export function groupCandidatesIntoMoments(
    candidates: SnapshotCandidate[],
    options: { asRecordedAvailable?: boolean; currentCandidateId?: string | null } = {}
): FrameMoment[] {
    const currentId = options.currentCandidateId ?? null;
    const groups = new Map<string, SnapshotCandidate[]>();
    const previousPhotos: FrameMoment[] = [];
    for (const candidate of candidates) {
        if (candidate.source_mode === 'model_observation') continue;
        if (candidate.source_mode === PREVIOUS_PHOTO_MODE) {
            if (candidate.photo_hidden) continue;
            previousPhotos.push({
                key: `previous:${candidate.candidate_id}`,
                position: 0,
                frameIndex: null,
                offsetSeconds: null,
                crop: null,
                whole: null,
                read: pickRead(candidate),
                asRecorded: false,
                previous: candidate,
                choice: 'previous',
                members: [candidate]
            });
            continue;
        }
        const key = `${candidate.clip_variant}:${candidate.frame_index}`;
        const group = groups.get(key);
        if (group) group.push(candidate);
        else groups.set(key, [candidate]);
    }

    const moments: FrameMoment[] = [];
    if (options.asRecordedAvailable) {
        moments.push({
            key: AS_RECORDED_KEY,
            position: 0,
            frameIndex: null,
            offsetSeconds: null,
            crop: null,
            whole: null,
            read: null,
            asRecorded: true,
            previous: null,
            choice: 'as_recorded',
            members: []
        });
    }
    moments.push(...previousPhotos);

    // Whether a frame shows several birds is read from every photograph it had, removed or not, so
    // removing one bird's crop leaves the others as they were instead of folding them together.
    const grouped = [...groups.entries()].flatMap(([key, everyPhoto]): FrameMoment[] => {
        const group = everyPhoto.filter((candidate) => !candidate.photo_hidden);
        if (group.length === 0) return [];
        const offsets = group
            .map((candidate) => candidate.frame_offset_seconds)
            .filter((value): value is number => typeof value === 'number');
        const whole = pickWhole(group, currentId);
        const frameIndex = group[0]?.frame_index ?? null;
        const offsetSeconds = offsets.length > 0 ? Math.min(...offsets) : null;
        const everyCrop = everyPhoto.filter((candidate) => !isWholeSceneCandidate(candidate));
        const modelCrops = everyCrop.filter((candidate) => candidate.source_mode === 'model_crop');
        const hasDistinctBirds = modelCrops.length > 1 || everyCrop.some((candidate, index) =>
            everyCrop.slice(index + 1).some((other) => cropsAreSpatiallyDistinct(candidate, other))
        );
        if (hasDistinctBirds) {
            const crops = group.filter((candidate) => !isWholeSceneCandidate(candidate));
            crops.sort((a, b) => {
                const leftA = a.crop_box?.[0];
                const leftB = b.crop_box?.[0];
                if (typeof leftA === 'number' && typeof leftB === 'number' && leftA !== leftB) return leftA - leftB;
                return b.ranking_score - a.ranking_score;
            });
            const views: FrameMoment[] = [];
            if (whole) {
                views.push({
                    key: `${key}:${whole.candidate_id}`,
                    position: 0,
                    frameIndex,
                    offsetSeconds,
                    crop: null,
                    whole,
                    read: pickRead(whole),
                    asRecorded: false,
                    previous: null,
                    choice: 'whole',
                    members: shownFirst(whole, group.filter(isWholeSceneCandidate))
                });
            }
            for (const candidate of crops) {
                views.push({
                    key: `${key}:${candidate.candidate_id}`,
                    position: 0,
                    frameIndex,
                    offsetSeconds,
                    crop: candidate,
                    whole,
                    read: pickRead(candidate),
                    asRecorded: false,
                    previous: null,
                    choice: 'crop',
                    members: [candidate]
                });
            }
            return views;
        }
        const crop = pickCrop(group, currentId);
        const named = group.find((candidate) => candidate.candidate_id === currentId);
        const shown = named ?? (whole?.selected ? whole : crop ?? whole);
        return [{
            key,
            position: 0,
            frameIndex,
            offsetSeconds,
            crop,
            whole,
            read: pickRead(shown),
            asRecorded: false,
            previous: null,
            choice: 'folded',
            members: shownFirst(shown, group)
        } satisfies FrameMoment];
    });
    grouped.sort((a, b) => {
        const byOffset = (a.offsetSeconds ?? Number.POSITIVE_INFINITY) - (b.offsetSeconds ?? Number.POSITIVE_INFINITY);
        if (byOffset !== 0 && Number.isFinite(byOffset)) return byOffset;
        return (a.frameIndex ?? 0) - (b.frameIndex ?? 0);
    });
    moments.push(...grouped);

    return moments.map((moment, index) => ({ ...moment, position: index + 1 }));
}

/** What removing a moment removes: its candidates, or the camera's own snapshot, the shown one first. */
export function momentCandidateIds(moment: FrameMoment): string[] {
    if (moment.asRecorded) return [AS_RECORDED_KEY];
    return moment.members.map((candidate) => candidate.candidate_id);
}

/** Whether the server refuses to remove a moment, because a photo choice behind it may be the saved photograph. */
export function isProtectedChoice(moment: FrameMoment, protectedIds: ReadonlySet<string>): boolean {
    return momentCandidateIds(moment).some((candidateId) => protectedIds.has(candidateId));
}

export type PhotoChoiceRemovalBlockReason = 'current' | 'as_recorded_protected' | 'protected';

/**
 * Why a photo choice cannot be removed right now, or null when it can be removed immediately (#1233).
 *
 * The active photograph, a protected original camera frame, and another server-protected choice
 * each stay disabled to match the server's data-integrity invariant, but carry distinct reasons.
 */
export function photoChoiceRemovalBlockReason(
    moment: FrameMoment,
    current: FrameMoment | null,
    protectedIds: ReadonlySet<string>
): PhotoChoiceRemovalBlockReason | null {
    if (current?.key === moment.key) return 'current';
    if (!isProtectedChoice(moment, protectedIds)) return null;
    return moment.asRecorded ? 'as_recorded_protected' : 'protected';
}

/** The candidate a moment stands for: close on the bird when it can be, the whole scene otherwise. */
export function preferredCandidate(moment: FrameMoment): SnapshotCandidate | null {
    if (moment.choice === 'previous') return moment.previous;
    if (moment.choice === 'crop') return moment.crop;
    if (moment.choice === 'whole') return moment.whole;
    // A folded moment lists the framing it shows first.
    return moment.members[0] ?? null;
}

export function momentThumbnailUrl(moment: FrameMoment): string | null {
    const candidate = preferredCandidate(moment);
    return candidate?.thumbnail_url ?? candidate?.image_url ?? null;
}

export function momentImageUrl(moment: FrameMoment): string | null {
    const candidate = preferredCandidate(moment);
    return candidate?.image_url ?? candidate?.thumbnail_url ?? null;
}

/**
 * Which moment the record currently uses as its photograph, or null when none matches.
 *
 * The server decides: the candidate it names, else the camera's own snapshot when it says so. An
 * earlier photograph keeps the source of the photo it was, often the camera's snapshot, so neither
 * the source nor a row's selected flag can stand in for that answer (#1131). With no candidate
 * named and the original not current, nothing is marked.
 */
export function currentMoment(
    moments: FrameMoment[],
    currentCandidateId: string | null,
    asRecordedCurrent: boolean
): FrameMoment | null {
    if (currentCandidateId) {
        return moments.find((moment) => moment.members.some((candidate) => candidate.candidate_id === currentCandidateId)) ?? null;
    }
    return asRecordedCurrent ? moments.find((moment) => moment.asRecorded) ?? null : null;
}

/** "0:07" for a clip offset. Offsets under a second read as 0:00. */
export function formatOffset(seconds: number | null): string | null {
    if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return null;
    const whole = Math.floor(seconds);
    const minutes = Math.floor(whole / 60);
    const rest = whole % 60;
    return `${minutes}:${String(rest).padStart(2, '0')}`;
}

export interface OutlineBox {
    left: number;
    top: number;
    width: number;
    height: number;
}

/**
 * Where the crop sits on a whole-scene image drawn with `object-fit: contain`.
 *
 * `cropBox` is the classifier's pixel box on the full frame (left, top, right, bottom). The
 * result is in container pixels, accounting for the letterbox `contain` adds, so an outline
 * positioned with it lands on the bird and not on the bars.
 */
export function wholeSceneOutline(
    cropBox: ReadonlyArray<number> | null | undefined,
    natural: { width: number; height: number },
    container: { width: number; height: number }
): OutlineBox | null {
    if (!cropBox || cropBox.length < 4) return null;
    const [left, top, right, bottom] = cropBox;
    if (natural.width <= 0 || natural.height <= 0 || container.width <= 0 || container.height <= 0) return null;
    if (right <= left || bottom <= top) return null;

    const scale = Math.min(container.width / natural.width, container.height / natural.height);
    const drawnWidth = natural.width * scale;
    const drawnHeight = natural.height * scale;
    const offsetX = (container.width - drawnWidth) / 2;
    const offsetY = (container.height - drawnHeight) / 2;

    const clampX = (value: number) => Math.min(Math.max(value, 0), natural.width);
    const clampY = (value: number) => Math.min(Math.max(value, 0), natural.height);
    const l = clampX(left);
    const t = clampY(top);
    const r = clampX(right);
    const b = clampY(bottom);
    if (r <= l || b <= t) return null;

    return {
        left: offsetX + l * scale,
        top: offsetY + t * scale,
        width: (r - l) * scale,
        height: (b - t) * scale
    };
}

export interface OutlineLabelPlace {
    block: 'above' | 'below' | 'inside';
    inline: 'start' | 'end';
}

/** The room a short outline label needs outside its box, in container pixels. */
const OUTLINE_LABEL_ROOM = { height: 24, width: 96 };

/**
 * Where an outline's label hangs so it stays on the picture and covers as little of what the
 * outline marks as it can: outside the box, above it; below it when the box sits too near the top
 * of the frame; and, when there is room on neither side (a crop the full height of the frame, or
 * one that ends where controls float over the picture's foot), inside the box's top corner, which
 * is always on the picture. `footRoom` is the height at the frame's foot that controls cover. It
 * starts at the box's left edge unless that would run it out of the frame, where it ends at the
 * right edge. An unmeasured frame gives no reason to move it from above.
 */
export function outlineLabelPlace(outline: OutlineBox, frame: { width: number; height: number }, footRoom = 0): OutlineLabelPlace {
    const fitsAbove = outline.top >= OUTLINE_LABEL_ROOM.height;
    const fitsBelow = frame.height > 0 && outline.top + outline.height + OUTLINE_LABEL_ROOM.height <= frame.height - footRoom;
    return {
        block: fitsAbove || frame.height <= 0 ? 'above' : fitsBelow ? 'below' : 'inside',
        inline: frame.width > 0 && outline.left + OUTLINE_LABEL_ROOM.width > frame.width ? 'end' : 'start'
    };
}

/** The classes that hang an outline's label at a place, shared by every surface that draws one. */
export function outlineLabelClass(place: OutlineLabelPlace): string {
    const block = place.block === 'above' ? 'bottom-full mb-1' : place.block === 'below' ? 'top-full mt-1' : 'top-0';
    const edge = place.block === 'inside' ? '0' : '-0.5';
    return `${block} ${place.inline === 'start' ? `${edge === '0' ? 'left-0' : '-left-0.5'}` : `${edge === '0' ? 'right-0' : '-right-0.5'}`}`;
}
