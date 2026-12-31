import { untrack } from 'svelte';
import { fetchVisitCaptures, type DetectionVisit, type VisitOptions } from '../api/visits';
import type { Detection } from '../api';
import { detectionsStore } from '../stores/detections.svelte';
import { apiLanguage } from '../i18n/api-language.svelte';
import { PagedCaptures } from './paged-captures.svelte';

/**
 * One bird visit's original captures, paged by the shared engine.
 *
 * The visit's membership, the window, the language its names are read in, the names an owner changed
 * and a visitor's narrowed history are this list's key terms. Any other change to the shared history
 * refreshes it where it is, and only when it concerns a capture shown here (#1390).
 * Captures stay deep state: the record mutates the capture it was opened with (for example
 * `is_favorite`), and the row it came from must follow.
 */
export class VisitCaptureList extends PagedCaptures<Detection> {
    constructor(source: () => { visit: DetectionVisit; window: VisitOptions }) {
        super({
            key: () => {
                const { visit, window } = source();
                return JSON.stringify([
                    visit.visit_id, visit.capture_count, visit.end_time, visit.representative.display_name,
                    window.startDate, window.endDate, window.startTime, window.endTime, window.onlyHidden,
                    detectionsStore.publicNarrowingEpoch, apiLanguage.current, apiLanguage.renames
                ]);
            },
            readPage: async ({ offset, limit, signal }) => {
                const { visit, window } = source();
                const response = await fetchVisitCaptures(visit.visit_id, { ...window, limit, offset, signal });
                return { items: response.captures, total: response.total };
            },
            items: 'deep'
        });
    }

    /**
     * Called while a component is set up, keeps the captures it shows true to changes made elsewhere:
     * those the live stream names, and those it cannot name, which a visitor's scheduled refresh and
     * an owner's return after a dropped connection stand for.
     */
    keepCurrent(): void {
        $effect(() => untrack(() => this.follow()));
        $effect(() => {
            void detectionsStore.publicHistoryVersion;
            void detectionsStore.missedChanges;
            untrack(() => void this.refresh());
        });
    }

    /** Hears the changes to captures shown here; returns the call that stops it. */
    follow(): () => void {
        return detectionsStore.onRecordChange((change) => {
            const shown = this.captures.some((capture) => capture.frigate_event === change.id);
            // A page still being read may bring it, so its leaving is told whether or not it is shown yet.
            if (change.kind === 'left') this.drop((capture) => capture.frigate_event === change.id);
            if (shown) void this.refresh();
        });
    }
}
