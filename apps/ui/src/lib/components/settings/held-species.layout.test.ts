import { describe, expect, it } from 'vitest';
import source from './HeldSpeciesSettings.svelte?raw';
import detectionSettingsSource from './DetectionSettings.svelte?raw';
import settingsPageSource from '../../pages/Settings.svelte?raw';
import en from '../../i18n/locales/en/settings.json';

const words = en.detection;

describe('the species always held for review (#1389)', () => {
    it('sits directly after the blocked species, in the same form and the same save', () => {
        expect(detectionSettingsSource).toMatch(/<\/SettingsCard>\s*<HeldSpeciesSettings bind:heldSpecies bind:notifyOnHeldSpecies \/>/);
        expect(settingsPageSource).toContain('bind:heldSpecies');
        expect(settingsPageSource).toContain('bind:notifyOnHeldSpecies');
    });

    it('says what marking does, what it leaves alone, and what taking a species off leaves waiting', () => {
        expect(words.held_species_desc).toContain('Needs your call');
        expect(words.held_species_desc).toContain('stays out of your history');
        expect(words.held_species_scope).toMatch(/already in your history stay/);
        expect(words.held_species_scope).toMatch(/still need your decision/);
        for (const key of ['held_species_desc', 'held_species_scope']) expect(source).toContain(`settings.detection.${key}`);
    });

    it('sends no alert for a waiting capture unless the owner turns it on', () => {
        expect(source).toContain('notifyOnHeldSpecies = $bindable(false)');
        expect(words.held_species_notify_desc).toContain('asks you to check');
    });

    it('is worked by keyboard: the search takes focus back after a species is added or taken off', () => {
        expect(source.match(/focusSearch\(\)/g)?.length).toBeGreaterThanOrEqual(3);
        expect(source).toContain("aria-label={$_('settings.detection.held_species_remove'");
        expect(source).toContain('min-h-11');
    });
});
