import { blockSuggestedSpecies, IdentificationChangedError, undoReviewDecision, UndoRefusedError, type BlockedCapture, type Detection } from '../api';
import { detectionsStore } from '../stores/detections.svelte';
import { settingsStore } from '../stores/settings.svelte';
import { toastStore } from '../stores/toast.svelte';
import { isUnknownBirdLabel } from './count-scene';
import { getErrorMessage } from './error-handling';

/**
 * Block this species and its Undo, as Needs your call and the record both do them (#1309): the
 * server decides, every list on screen follows, and a refusal is said before it is thrown.
 */

/** Whether the server would act on a block: it refuses a hidden capture, one a person named, and one with no species. */
export function speciesCanBeBlocked(detection: Detection): boolean {
    const name = (detection.display_name ?? '').trim();
    return !detection.is_hidden && !detection.manual_tagged && name !== '' && !isUnknownBirdLabel(name);
}

export async function blockShownSpecies(detection: Detection): Promise<BlockedCapture> {
    try {
        const blocked = await blockSuggestedSpecies(detection.frigate_event, detection.category_name ?? detection.display_name);
        detectionsStore.recordOwnerSpeciesChoice(blocked.capture);
        void settingsStore.load();
        return blocked;
    } catch (e) {
        if (e instanceof IdentificationChangedError) {
            // Changed elsewhere: say what it reads now, and show that rather than the old copy.
            detectionsStore.updateDetection({ ...detection, ...e.current });
            toastStore.show(e.message, 'info');
        } else {
            toastStore.show(getErrorMessage(e), 'error');
        }
        throw e;
    }
}

/** Puts a capture back as it was before the decision the token belongs to, named again after a block. */
export async function undoOwnerDecision(detection: Detection, undoToken: string): Promise<Detection> {
    try {
        const restored = await undoReviewDecision(detection.frigate_event, undoToken);
        // A list read begun before the undo still holds the decision, so it is superseded, not applied.
        detectionsStore.recordOwnerSpeciesChoice(restored);
        void settingsStore.load();
        return restored;
    } catch (e) {
        // A refusal is said on the dialog's own line, next to the decision it is about.
        if (!(e instanceof UndoRefusedError)) toastStore.show(getErrorMessage(e), 'error');
        throw e;
    }
}
