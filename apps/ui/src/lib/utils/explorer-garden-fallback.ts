import { gardenBlocker, type ExplorerSubjects, type GardenFilterState } from './garden-explorer';

/**
 * How the Explorer's current view was affected when owner settings could not be read:
 * - `none`: settings were read, or Garden was not expected for this view;
 * - `omitted`: the owner expected Garden in Both, so birds were read and Garden was left out;
 * - `blocked`: a Garden-only view stopped until owner settings can be read.
 */
export type SettingsGardenFallback = 'none' | 'omitted' | 'blocked';

export type SettingsRecoveryAction = 'none' | 'clear' | 'reload';

/**
 * Whether a read that ran without owner settings left out Garden captures the owner expected to
 * see in Both. Normal Birds views, guests, installs with Garden off, and views whose bird-only
 * filters already hide Garden stay quiet.
 */
export function gardenOmittedWithoutSettings(input: {
    hasOwnerAccess: boolean;
    gardenAnimalsEnabled: boolean;
    settingsKnown: boolean;
    chosenSubjects: ExplorerSubjects;
    filters: GardenFilterState;
}): boolean {
    if (!input.hasOwnerAccess || !input.gardenAnimalsEnabled || input.settingsKnown) return false;
    if (input.chosenSubjects !== 'all') return false;
    return gardenBlocker('all', input.filters) === null;
}

/**
 * What the Explorer should do once owner settings become available after a read ran without them.
 * Reloads when Garden can now populate the current view (or unblock a Garden-only error), and
 * clears the fallback without an extra read when the birds already on screen are complete.
 */
export function shouldReconcileRecoveredSettings(input: {
    hasOwnerAccess: boolean;
    loadedWithoutSettings: boolean;
    settingsGardenFallback: SettingsGardenFallback;
    betaGardenAnimals: boolean;
    chosenSubjects: ExplorerSubjects;
    filters: GardenFilterState;
}): SettingsRecoveryAction {
    if (!input.hasOwnerAccess) {
        return input.loadedWithoutSettings || input.settingsGardenFallback !== 'none' ? 'clear' : 'none';
    }
    if (!input.loadedWithoutSettings && input.settingsGardenFallback === 'none') return 'none';
    if (input.settingsGardenFallback === 'blocked') return 'reload';
    if (input.betaGardenAnimals) {
        if (input.chosenSubjects === 'garden') return 'reload';
        if (input.chosenSubjects === 'all' && gardenBlocker('all', input.filters) === null) return 'reload';
    }
    return 'clear';
}

/**
 * Whether an empty bird result should be named as bird-only because Garden captures for Both could
 * not be loaded or have not joined the page yet.
 */
export function isBirdOnlyEmptyState(input: {
    hasOwnerAccess: boolean;
    settingsGardenFallback: SettingsGardenFallback;
    gardenInTimeline: boolean;
    gardenFailed: boolean;
    lateGardenState: 'reading' | 'ready' | 'none' | 'failed' | null;
}): boolean {
    if (input.hasOwnerAccess && input.settingsGardenFallback === 'omitted') return true;
    if (!input.gardenInTimeline) return false;
    if (input.gardenFailed) return true;
    return input.lateGardenState === 'reading' || input.lateGardenState === 'ready' || input.lateGardenState === 'failed';
}
