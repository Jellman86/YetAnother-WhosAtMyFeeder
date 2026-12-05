import { describe, expect, it } from 'vitest';
import wallSource from './CaptureWall.svelte?raw';
import { LANGUAGES } from '../i18n/languages';

// Every locale's Leaderboard copy, so the new wording is checked in each language at once.
const locales = import.meta.glob<Record<string, string>>('../i18n/locales/*/leaderboard.json', { eager: true, import: 'default' });
const leaderboard = (code: string): Record<string, string> => {
    const copy = locales[`../i18n/locales/${code}/leaderboard.json`];
    if (!copy) throw new Error(`No Leaderboard copy for ${code}`);
    return copy;
};

describe('a wall photograph opens the record of the capture it shows (#1185)', () => {
    it('is a link to that capture\'s record, the destination the species dialog\'s captures use', () => {
        expect(wallSource).toContain("const recordHref = (tile: WallTile): string => toAppPath(`/events?event=${encodeURIComponent(tile.frigateEvent)}`);");
        expect(wallSource).toContain('href={recordHref(tile)}');
        // A click no longer opens the species dialog.
        expect(wallSource).not.toContain('if (tile.speciesKey) onopen(tile.speciesKey);');
    });

    it('opens a visit the rankings do not name, which used to be a dead end', () => {
        expect(wallSource).not.toContain('aria-disabled={tile.speciesKey === null}');
        expect(wallSource).not.toContain("[aria-disabled='true']");
    });

    it('keeps the species one action away in the pop-out, which is a group because it holds controls', () => {
        expect(wallSource).not.toContain('role="tooltip"');
        expect(wallSource).toContain('role="group"');
        expect(wallSource).toContain('data-capture-wall-popout-record');
        expect(wallSource).toContain('data-capture-wall-popout-species');
        expect(wallSource).toContain('onclick={() => openSpecies(open.speciesKey)}');
    });

    it('says what a photograph opens in every language, and no longer says it opens a species', () => {
        const english = leaderboard('en');
        expect(english.wall_open_record).toBe('Open the record');
        expect(english.wall_footer).toContain('opens the record of the capture it shows');
        expect(english.wall_keys).toContain('Tab');
        for (const { code } of LANGUAGES) {
            const copy = leaderboard(code);
            expect(copy.wall_open_record, code).toBeTruthy();
            if (code !== 'en') {
                expect(copy.wall_open_record, code).not.toBe(english.wall_open_record);
                expect(copy.wall_footer, code).not.toBe(english.wall_footer);
            }
        }
        expect(leaderboard('de').wall_footer).toContain('Eintrag');
    });
});
