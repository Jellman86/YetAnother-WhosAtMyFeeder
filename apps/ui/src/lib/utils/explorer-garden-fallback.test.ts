import { describe, expect, it } from 'vitest';
import type { GardenFilterState } from './garden-explorer';
import {
    gardenOmittedWithoutSettings,
    isBirdOnlyEmptyState,
    shouldReconcileRecoveredSettings
} from './explorer-garden-fallback';

const DEFAULT_FILTERS: GardenFilterState = {
    speciesFilter: '',
    favoritesOnly: false,
    showHidden: false,
    multipleSpeciesOnly: false,
    ownerConfirmedOnly: false,
    audioConfirmedOnly: false,
    sortOrder: 'newest',
    groupVisits: true,
    selectionMode: false
};

describe('gardenOmittedWithoutSettings', () => {
    it('flags default Both for an owner with Garden enabled when settings could not be read', () => {
        expect(gardenOmittedWithoutSettings({
            hasOwnerAccess: true,
            gardenAnimalsEnabled: true,
            settingsKnown: false,
            chosenSubjects: 'all',
            filters: DEFAULT_FILTERS
        })).toBe(true);
    });

    it('stays quiet for guests, bird-only installs, explicit Birds, Garden-only, or known settings', () => {
        expect(gardenOmittedWithoutSettings({
            hasOwnerAccess: false,
            gardenAnimalsEnabled: true,
            settingsKnown: false,
            chosenSubjects: 'all',
            filters: DEFAULT_FILTERS
        })).toBe(false);

        expect(gardenOmittedWithoutSettings({
            hasOwnerAccess: true,
            gardenAnimalsEnabled: false,
            settingsKnown: false,
            chosenSubjects: 'all',
            filters: DEFAULT_FILTERS
        })).toBe(false);

        expect(gardenOmittedWithoutSettings({
            hasOwnerAccess: true,
            gardenAnimalsEnabled: true,
            settingsKnown: true,
            chosenSubjects: 'all',
            filters: DEFAULT_FILTERS
        })).toBe(false);

        for (const chosenSubjects of ['birds', 'garden'] as const) {
            expect(gardenOmittedWithoutSettings({
                hasOwnerAccess: true,
                gardenAnimalsEnabled: true,
                settingsKnown: false,
                chosenSubjects,
                filters: DEFAULT_FILTERS
            }), chosenSubjects).toBe(false);
        }
    });

    it('stays quiet when an active bird-only filter would hide Garden captures anyway', () => {
        const blockedStates: Partial<GardenFilterState>[] = [
            { speciesFilter: 'Prunella modularis' },
            { favoritesOnly: true },
            { showHidden: true },
            { multipleSpeciesOnly: true },
            { ownerConfirmedOnly: true },
            { audioConfirmedOnly: true },
            { sortOrder: 'confidence' },
            { groupVisits: false },
            { selectionMode: true }
        ];
        for (const override of blockedStates) {
            expect(gardenOmittedWithoutSettings({
                hasOwnerAccess: true,
                gardenAnimalsEnabled: true,
                settingsKnown: false,
                chosenSubjects: 'all',
                filters: { ...DEFAULT_FILTERS, ...override }
            }), JSON.stringify(override)).toBe(false);
        }
    });
});

describe('shouldReconcileRecoveredSettings', () => {
    it('reloads Both and Garden views when settings recover with Garden enabled', () => {
        expect(shouldReconcileRecoveredSettings({
            hasOwnerAccess: true,
            loadedWithoutSettings: true,
            settingsGardenFallback: 'omitted',
            betaGardenAnimals: true,
            chosenSubjects: 'all',
            filters: DEFAULT_FILTERS
        })).toBe('reload');

        expect(shouldReconcileRecoveredSettings({
            hasOwnerAccess: true,
            loadedWithoutSettings: true,
            settingsGardenFallback: 'blocked',
            betaGardenAnimals: true,
            chosenSubjects: 'garden',
            filters: DEFAULT_FILTERS
        })).toBe('reload');

        // A blocked Garden-only view also reconciles when settings reveal Garden is off.
        expect(shouldReconcileRecoveredSettings({
            hasOwnerAccess: true,
            loadedWithoutSettings: true,
            settingsGardenFallback: 'blocked',
            betaGardenAnimals: false,
            chosenSubjects: 'garden',
            filters: DEFAULT_FILTERS
        })).toBe('reload');
    });

    it('clears without refetching when Birds is chosen, Garden is off, or filters already exclude Garden', () => {
        expect(shouldReconcileRecoveredSettings({
            hasOwnerAccess: true,
            loadedWithoutSettings: true,
            settingsGardenFallback: 'none',
            betaGardenAnimals: true,
            chosenSubjects: 'birds',
            filters: DEFAULT_FILTERS
        })).toBe('clear');

        expect(shouldReconcileRecoveredSettings({
            hasOwnerAccess: true,
            loadedWithoutSettings: true,
            settingsGardenFallback: 'omitted',
            betaGardenAnimals: false,
            chosenSubjects: 'all',
            filters: DEFAULT_FILTERS
        })).toBe('clear');

        expect(shouldReconcileRecoveredSettings({
            hasOwnerAccess: true,
            loadedWithoutSettings: true,
            settingsGardenFallback: 'none',
            betaGardenAnimals: true,
            chosenSubjects: 'all',
            filters: { ...DEFAULT_FILTERS, speciesFilter: 'Prunella modularis' }
        })).toBe('clear');
    });

    it('does nothing when no read ran without settings, and clears when owner access is lost', () => {
        expect(shouldReconcileRecoveredSettings({
            hasOwnerAccess: true,
            loadedWithoutSettings: false,
            settingsGardenFallback: 'none',
            betaGardenAnimals: true,
            chosenSubjects: 'all',
            filters: DEFAULT_FILTERS
        })).toBe('none');

        expect(shouldReconcileRecoveredSettings({
            hasOwnerAccess: false,
            loadedWithoutSettings: true,
            settingsGardenFallback: 'omitted',
            betaGardenAnimals: true,
            chosenSubjects: 'all',
            filters: DEFAULT_FILTERS
        })).toBe('clear');
    });
});

describe('isBirdOnlyEmptyState', () => {
    it('identifies an empty bird read as bird-only when Garden could not be loaded or has not joined yet', () => {
        expect(isBirdOnlyEmptyState({
            hasOwnerAccess: true,
            settingsGardenFallback: 'omitted',
            gardenInTimeline: false,
            gardenFailed: false,
            lateGardenState: null
        })).toBe(true);

        expect(isBirdOnlyEmptyState({
            hasOwnerAccess: true,
            settingsGardenFallback: 'none',
            gardenInTimeline: true,
            gardenFailed: true,
            lateGardenState: null
        })).toBe(true);

        for (const lateGardenState of ['reading', 'ready', 'failed'] as const) {
            expect(isBirdOnlyEmptyState({
                hasOwnerAccess: true,
                settingsGardenFallback: 'none',
                gardenInTimeline: true,
                gardenFailed: false,
                lateGardenState
            }), lateGardenState).toBe(true);
        }
    });

    it('keeps normal Birds and measured-empty Both views on the standard empty wording', () => {
        expect(isBirdOnlyEmptyState({
            hasOwnerAccess: true,
            settingsGardenFallback: 'none',
            gardenInTimeline: false,
            gardenFailed: false,
            lateGardenState: null
        })).toBe(false);

        expect(isBirdOnlyEmptyState({
            hasOwnerAccess: true,
            settingsGardenFallback: 'none',
            gardenInTimeline: true,
            gardenFailed: false,
            lateGardenState: 'none'
        })).toBe(false);

        expect(isBirdOnlyEmptyState({
            hasOwnerAccess: false,
            settingsGardenFallback: 'omitted',
            gardenInTimeline: false,
            gardenFailed: false,
            lateGardenState: null
        })).toBe(false);
    });
});
