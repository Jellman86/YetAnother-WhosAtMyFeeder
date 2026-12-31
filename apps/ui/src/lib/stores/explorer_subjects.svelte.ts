import type { ExplorerSubjects } from '../utils/garden-explorer';

/**
 * Whether the Explorer shows birds, Garden captures, or both, for this browser.
 *
 * Both by default once Garden is on: turning Garden on for a camera is what puts its animals here.
 * Like the Cards/List choice it is a view preference kept per device, never a setting.
 */

const STORAGE_KEY = 'yawamf:explorer-subjects';

function readStored(): ExplorerSubjects {
    try {
        const stored = localStorage.getItem(STORAGE_KEY);
        return stored === 'birds' || stored === 'garden' ? stored : 'all';
    } catch {
        // Private browsing, or storage disabled. Both still applies.
        return 'all';
    }
}

class ExplorerSubjectsStore {
    private chosen = readStored();
    private shown = $state<ExplorerSubjects>(this.chosen);

    get value(): ExplorerSubjects {
        return this.shown;
    }

    /** Opens an address: what it names is shown for that view only, and one that names nothing shows this browser's choice. */
    open(linked: ExplorerSubjects | null): void {
        this.shown = linked ?? this.chosen;
    }

    set(next: ExplorerSubjects): void {
        this.chosen = next;
        this.shown = next;
        try {
            if (next === 'all') localStorage.removeItem(STORAGE_KEY);
            else localStorage.setItem(STORAGE_KEY, next);
        } catch {
            // The choice still applies for this session; it just will not persist.
        }
    }
}

export const explorerSubjectsStore = new ExplorerSubjectsStore();
