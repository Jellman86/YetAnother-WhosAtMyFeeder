import { expect, test } from '@playwright/test';
import { replayFeeder, settled } from './accessibility-mock';

/**
 * #1228: on a desktop window the Explorer's filter rail sticks to the top and its facets scroll inside
 * it. The words a screen reader hears for each count are absolutely positioned, so unless the facet
 * list itself positions them they belong to the sticky rail instead: they escape the list's clipping,
 * hang below the rail where the list was scrolled, and the page grows to reach them, so it scrolls on
 * past the footer and the footer floats up the screen.
 */
test('the Explorer page ends at its footer however far its facets are scrolled', async ({ page }) => {
    await page.setViewportSize({ width: 1920, height: 919 });
    await replayFeeder(page, 'dark');
    await page.goto('/events');
    await settled(page);

    const facets = page.locator('#explorer-facets');
    await expect(facets.locator('.sr-only').first()).toBeAttached();
    await facets.evaluate((list) => list.scrollTo(0, list.scrollHeight));

    for (let attempt = 0; attempt < 3; attempt++) {
        const room = await page.evaluate(() => {
            window.scrollTo(0, document.documentElement.scrollHeight);
            const footer = document.querySelector('footer')?.getBoundingClientRect();
            return footer ? Math.round(document.documentElement.clientHeight - footer.bottom) : null;
        });
        expect(room, 'empty page below the footer, in px').toBe(0);
    }

    // Every count's spoken words are positioned by the list, so the list clips them.
    const escaped = await facets.evaluate((list) =>
        [...list.querySelectorAll<HTMLElement>('.sr-only')].filter((span) => !span.offsetParent || !list.contains(span.offsetParent) && span.offsetParent !== list).length
    );
    expect(escaped).toBe(0);
});
