import { expect, test } from '@playwright/test';
import { replayFeeder, settled } from './accessibility-mock';

/**
 * #1228: an absolutely positioned element inside a box that scrolls is clipped by that box only when
 * the box (or something inside it) positions it. Otherwise it escapes, sits where the box's content
 * would be if unscrolled, and can stretch the page: the Explorer's spoken facet counts did, so the page
 * scrolled on past its footer. No scrolling box on a main page may let one escape.
 */
const SIGNED_IN = { '/api/auth/status': { auth_required: true, public_access_enabled: false, is_authenticated: true, needs_initial_setup: false, username: 'admin' } };

for (const route of ['/', '/events', '/leaderboard', '/audio', '/settings', '/system-health', '/about']) {
    test(`nothing escapes a scrolling box on ${route}`, async ({ page }) => {
        await page.setViewportSize({ width: 1920, height: 919 });
        await replayFeeder(page, 'dark', SIGNED_IN);
        await page.goto(route);
        await settled(page);
        // Open every folded section, so the boxes inside them are laid out and checked too.
        await page.evaluate(() => document.querySelectorAll('details').forEach((section) => (section.open = true)));
        const escaped = await page.evaluate(() => {
            const name = (el: Element): string =>
                `${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''}${[...el.attributes].filter((a) => a.name.startsWith('data-')).map((a) => `[${a.name}]`).join('')}`;
            const scrollers = [...document.querySelectorAll<HTMLElement>('body *')].filter((el) => /(auto|scroll)/.test(getComputedStyle(el).overflowY));
            const found = new Set<string>();
            for (const scroller of scrollers) {
                for (const el of scroller.querySelectorAll<HTMLElement>('*')) {
                    if (getComputedStyle(el).position !== 'absolute') continue;
                    const holder = el.offsetParent;
                    if (holder && holder !== scroller && !scroller.contains(holder)) found.add(`${name(el)} escapes ${name(scroller)}`);
                }
            }
            return [...found];
        });
        expect(escaped).toEqual([]);
    });
}
