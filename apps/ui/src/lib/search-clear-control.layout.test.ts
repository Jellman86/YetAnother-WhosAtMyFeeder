import { describe, expect, it } from 'vitest';

// Chromium draws its own cancel control inside a search field that holds text. A field that also
// draws the app's translated, 44 px "Clear search" button would then show two (#1164).
const sources = import.meta.glob(['./**/*.svelte'], { eager: true, query: '?raw', import: 'default' }) as Record<string, string>;

const HIDES_NATIVE_CANCEL = /\[&::-webkit-search-cancel-button\]:hidden|\binput-own-clear\b/;

function searchInputs(source: string): string[] {
    return [...source.matchAll(/<input\b[^>]*>/g)].map((match) => match[0]).filter((tag) => tag.includes('type="search"'));
}

const withOwnClearButton = Object.entries(sources).filter(
    ([, source]) => searchInputs(source).length > 0 && source.includes("default: 'Clear search'")
);

describe('search fields with their own clear button', () => {
    it('include Audio history, the Explorer, the family tree and Settings', () => {
        expect(withOwnClearButton.map(([path]) => path).sort()).toEqual([
            './components/ExplorerSearch.svelte',
            './components/family-tree/FamilyTreeSearch.svelte',
            './components/settings/SettingsSearch.svelte',
            './pages/AudioHistory.svelte'
        ]);
    });

    it.each(withOwnClearButton)('hide the browser cancel control in %s, so only one clear control shows', (_path, source) => {
        for (const tag of searchInputs(source)) {
            expect(tag).toMatch(HIDES_NATIVE_CANCEL);
        }
    });
});
