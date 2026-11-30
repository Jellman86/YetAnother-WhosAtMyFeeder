import { describe, expect, it } from 'vitest';

import { pictureInLanguage, prunePictureCache } from './species-picture-cache';

function filled(language: string, count: number, from = 0): Record<string, number> {
    return Object.fromEntries(Array.from({ length: count }, (_, index) => [`${language}:Bird ${from + index}`, from + index]));
}

/**
 * After a change of language the pictures held in the language just left stand in until the new
 * language's arrive (#1132). A cache trimmed oldest first at its limit dropped them as the new
 * answers came in, once the two languages together held more than the limit.
 */
describe('the reference-picture cache keeps what the page can still show', () => {
    it('keeps both languages\' pictures while the new one is being read', () => {
        const cache = { ...filled('en', 80), ...filled('ru', 80) };
        const kept = prunePictureCache(cache, ['en', 'ru'], 100);
        expect(Object.keys(kept).filter((key) => key.startsWith('en:'))).toHaveLength(80);
        expect(Object.keys(kept).filter((key) => key.startsWith('ru:'))).toHaveLength(80);
    });

    it('holds at most the limit per language in use, dropping each one oldest first', () => {
        const kept = prunePictureCache(filled('en', 130), ['en'], 100);
        expect(Object.keys(kept)).toHaveLength(100);
        expect(kept['en:Bird 29']).toBeUndefined();
        expect(kept['en:Bird 30']).toBe(30);
        expect(kept['en:Bird 129']).toBe(129);
    });

    it('lets a language no longer in use fill only the room left under the limit, newest first', () => {
        const cache = { ...filled('de', 50), ...filled('en', 70) };
        const kept = prunePictureCache(cache, ['en'], 100);
        expect(Object.keys(kept).filter((key) => key.startsWith('en:'))).toHaveLength(70);
        const german = Object.keys(kept).filter((key) => key.startsWith('de:'));
        expect(german).toEqual(Array.from({ length: 30 }, (_, index) => `de:Bird ${20 + index}`));
    });

    it('drops a language no longer in use first when the ones in use fill the limit', () => {
        const cache = { ...filled('de', 10), ...filled('en', 100) };
        const kept = prunePictureCache(cache, ['en'], 100);
        expect(Object.keys(kept).every((key) => key.startsWith('en:'))).toBe(true);
        expect(Object.keys(kept)).toHaveLength(100);
    });

    it('drops a picture the language in use already has before one still standing in for it', () => {
        // Russian pictures have arrived for the ten newest English ones, which are no longer needed;
        // the oldest English pictures still stand in for rows with no Russian one yet.
        const cache = { ...filled('en', 95), ...filled('ru', 10, 85) };
        const kept = prunePictureCache(cache, ['ru'], 100);
        expect(Object.keys(kept)).toHaveLength(100);
        for (let index = 0; index < 85; index += 1) expect(kept[`en:Bird ${index}`]).toBe(index);
    });

    it('reads a species name that holds a colon whole', () => {
        const kept = prunePictureCache({ 'en:Bird: one': 1 }, ['en'], 1);
        expect(kept).toEqual({ 'en:Bird: one': 1 });
    });

    it('keeps the order the pictures arrived in', () => {
        const cache = { 'en:B': 2, 'de:A': 1, 'en:C': 3 };
        expect(Object.keys(prunePictureCache(cache, ['en'], 100))).toEqual(['en:B', 'de:A', 'en:C']);
    });
});

/**
 * A change of language has about two seconds to look up the new language's pictures before its
 * words are shown, three at a time. A Leaderboard with more rows than that gets through blanked the
 * rest to the placeholder until each lookup answered (#1132). The picture is the same bird, so the
 * one held in the language just left stands in until the new one arrives.
 */
describe('a picture is shown in the language on screen, else in one it was held in', () => {
    it('gives the on-screen language its own picture', () => {
        expect(pictureInLanguage({ 'en:Robin': 1, 'ru:Robin': 2 }, 'Robin', 'ru')).toBe(2);
    });

    it('keeps the picture held in another language until the on-screen one arrives', () => {
        expect(pictureInLanguage({ 'en:Robin': 1, 'en:Wren': 3 }, 'Robin', 'ru')).toBe(1);
    });

    it('takes the newest of several other languages', () => {
        expect(pictureInLanguage({ 'de:Robin': 1, 'en:Robin': 2 }, 'Robin', 'ru')).toBe(2);
    });

    it('matches the whole species name, not a name that ends the same way', () => {
        expect(pictureInLanguage({ 'en:European Robin': 1 }, 'Robin', 'ru')).toBeNull();
        expect(pictureInLanguage({ 'en:Bird: one': 4 }, 'Bird: one', 'ru')).toBe(4);
    });

    it('has nothing for a species never looked up', () => {
        expect(pictureInLanguage({}, 'Robin', 'en')).toBeNull();
    });
});
