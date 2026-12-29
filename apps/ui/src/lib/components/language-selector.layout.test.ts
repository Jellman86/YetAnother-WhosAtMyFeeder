import { describe, expect, it } from 'vitest';
// @ts-expect-error -- node:fs resolves at runtime, not in the app tsconfig
import { readFileSync } from 'node:fs';
import selectorSource from './LanguageSelector.svelte?raw';
import flagSource from './LanguageFlag.svelte?raw';

const appCss: string = readFileSync(new URL('../../app.css', import.meta.url), 'utf8');
const highContrast = appCss.slice(appCss.indexOf('/* High Contrast Mode'), appCss.indexOf('/* Respect user motion preferences'));

/**
 * The language picker pairs a searchbox with a listbox of options (keeping the live status sibling
 * outside the listbox for strict ARIA), renders crisp inline 20×14 SVG flags with top-painted
 * inset borders, shows the chosen language by a check as well as a fill, and keeps that fill in
 * high contrast, whose button rules otherwise paint every item the same black.
 */
describe('the language picker', () => {
    it('uses a searchbox paired with a listbox of selectable options and an external status region', () => {
        expect(selectorSource).toContain('role="searchbox"');
        expect(selectorSource).toContain('role="listbox"');
        expect(selectorSource).toContain('role="option"');
        expect(selectorSource).toContain('aria-selected={currentLocaleValue === code}');
        expect(selectorSource.indexOf('role="listbox"')).toBeLessThan(selectorSource.indexOf('role="status"'));
    });

    it('renders crisp aria-hidden 20×14 inline SVG flags with a top-painted inset border and no clipPath IDs', () => {
        expect(selectorSource).toContain('<LanguageFlag');
        expect(flagSource).toContain('viewBox="0 0 20 14"');
        expect(flagSource).toContain('aria-hidden="true"');
        expect(flagSource).toContain('overflow-hidden');
        expect(flagSource).not.toContain('<clipPath');
        expect(flagSource).toContain('stroke="rgb(var(--line))"');
    });

    it('shows the choice by a check as well as its fill', () => {
        expect(selectorSource).toMatch(/\{#if currentLocaleValue === code\}\s*<svg[^>]*data-language-check/);
        expect(selectorSource).toContain("? 'bg-accent text-accent-fg'");
    });

    it('keeps the accent fill and its words in high contrast', () => {
        const fillRule = highContrast.slice(highContrast.indexOf('Chosen-state fills'));
        const fill = fillRule.slice(0, fillRule.indexOf('}'));
        expect(fill).toContain('.bg-accent');
        expect(fill).toContain('background-color: var(--hc-fill) !important');
        expect(highContrast).toMatch(/\.bg-accent,[^{]*\) \* \{\s*color: var\(--hc-on-fill\) !important/);
    });
});
