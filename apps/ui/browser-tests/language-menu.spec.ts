import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';

/**
 * The searchable language picker opens a popover with a pinned searchbox, inline 20×14 SVG flags,
 * a listbox of endonym options, and a sibling status region outside the listbox.
 */
const READY = { timeout: 15_000 };

async function openApp(page: Page, viewport = { width: 1440, height: 900 }) {
    await replayFeeder(page, 'light');
    await page.setViewportSize(viewport);
    await page.goto('/');
    const trigger = page.getByRole('button', { name: 'English', exact: true }).first();
    await expect(trigger).toBeVisible(READY);
    return trigger;
}

const focusedName = (page: Page) => page.evaluate(() => {
    const active = document.activeElement;
    return active ? `${active.getAttribute('role') ?? active.tagName}:${active.textContent?.trim() ?? ''}` : 'none';
});

test('Enter and ArrowDown open the picker with search focused, inline SVG flags, and clean axe audit', async ({ page }) => {
    const trigger = await openApp(page);
    await trigger.focus();
    await page.keyboard.press('Enter');

    const search = page.getByRole('searchbox', { name: 'Search languages…' });
    const listbox = page.getByRole('listbox', { name: 'Language' });
    await expect(search).toBeFocused();
    await expect(trigger).toHaveAttribute('aria-expanded', 'true');
    await expect(listbox.getByRole('option')).toHaveCount(9);
    await expect(listbox.locator('svg[viewBox="0 0 20 14"][aria-hidden="true"]')).toHaveCount(9);
    await expect(listbox.getByRole('option', { name: 'English', exact: true })).toHaveAttribute('aria-selected', 'true');

    const populatedAxe = await new AxeBuilder({ page })
        .include('[role="listbox"], [role="searchbox"], [role="status"]')
        .analyze();
    expect(populatedAxe.violations).toEqual([]);

    await page.keyboard.press('Escape');
    await expect(listbox).toHaveCount(0);
    await expect(trigger).toBeFocused();
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');

    await page.keyboard.press('ArrowDown');
    await expect(search).toBeFocused();
});

test('filters by endonym, English name, locale code, and diacritics; guards IME composition; supports localized empty state', async ({ page }) => {
    const trigger = await openApp(page);
    await trigger.click();

    const search = page.getByRole('searchbox', { name: 'Search languages…' });
    const listbox = page.getByRole('listbox', { name: 'Language' });
    await expect(search).toBeFocused();

    // IME composition keys (Japanese/Chinese) must not commit a selection or close the popover.
    await search.dispatchEvent('keydown', { key: 'Enter', isComposing: true });
    await search.dispatchEvent('keydown', { key: 'Escape', isComposing: true });
    await expect(listbox).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');

    // Diacritic-insensitive endonym match
    await search.fill('espanol');
    await expect(listbox.getByRole('option')).toHaveCount(1);
    await expect(listbox.getByRole('option', { name: 'Español', exact: true })).toBeVisible();

    // English name match
    await search.fill('german');
    await expect(listbox.getByRole('option')).toHaveCount(1);
    await expect(listbox.getByRole('option', { name: 'Deutsch', exact: true })).toBeVisible();

    // Locale code match + Enter selects the first match and refocuses the trigger
    await search.fill('fr');
    await expect(listbox.getByRole('option')).toHaveCount(1);
    await search.press('Enter');
    await expect(page.locator('html')).toHaveAttribute('lang', 'fr', READY);
    const frenchTrigger = page.getByRole('button', { name: 'Français', exact: true }).first();
    await expect(frenchTrigger).toBeFocused(READY);

    // Reopen resets query, localized empty state shows outside listbox, axe stays clean, Clear restores all 9 options
    await frenchTrigger.click();
    const frSearch = page.getByRole('searchbox', { name: 'Rechercher une langue…' });
    const frListbox = page.getByRole('listbox', { name: 'Langue' });
    await expect(frSearch).toHaveValue('');
    await frSearch.fill('klingon');
    await expect(frListbox.getByRole('option')).toHaveCount(0);
    await expect(page.locator('[data-language-changing][role="status"]')).toHaveText('Aucune langue ne correspond à « klingon ».');

    const emptyAxe = await new AxeBuilder({ page })
        .include('[role="searchbox"], [data-language-changing][role="status"]')
        .analyze();
    expect(emptyAxe.violations).toEqual([]);

    await page.getByRole('button', { name: 'Effacer la recherche' }).click();
    await expect(frSearch).toBeFocused();
    await expect(frListbox.getByRole('option')).toHaveCount(9);
});

test('keyboard navigation moves between searchbox and options, Tab/focus-out closes the popover', async ({ page }) => {
    const trigger = await openApp(page);
    await trigger.focus();
    await page.keyboard.press('Enter');

    const search = page.getByRole('searchbox', { name: 'Search languages…' });
    const options = page.getByRole('listbox', { name: 'Language' }).getByRole('option');
    await expect(search).toBeFocused();

    // ArrowDown enters the listbox on the first option; ArrowUp on the first option returns to search.
    await search.press('ArrowDown');
    await expect(options.first()).toBeFocused();
    await page.keyboard.press('ArrowUp');
    await expect(search).toBeFocused();

    // Home/End work from an empty searchbox and inside the listbox.
    await search.press('End');
    await expect(options.last()).toBeFocused();
    await page.keyboard.press('Home');
    await expect(options.first()).toBeFocused();
    await expect(options.nth(1)).toHaveAttribute('tabindex', '-1');

    // Space chooses a language and keeps it selected next time it opens.
    await page.keyboard.press('ArrowDown');
    await expect(page.getByRole('option', { name: 'Español' })).toBeFocused();
    await page.keyboard.press(' ');
    const spanish = page.getByRole('button', { name: 'Español', exact: true }).first();
    await expect(spanish).toBeFocused(READY);
    await expect(page.locator('html')).toHaveAttribute('lang', 'es');

    await spanish.click();
    await expect(page.getByRole('option', { name: 'Español' })).toHaveAttribute('aria-selected', 'true');

    // Tabbing / moving focus outside closes the popover cleanly.
    await page.keyboard.press('Tab');
    await expect(page.getByRole('listbox')).toHaveCount(0);
    expect(await focusedName(page)).not.toBe('BODY:');
});

const SPANISH_MODULE = (url: URL) => /\/i18n\/locales\/es\.ts$/.test(url.pathname);

test('a language that fails to load keeps focus in the picker, says so, and Escape still closes it', async ({ page }) => {
    const trigger = await openApp(page);
    await page.route(SPANISH_MODULE, (route) => route.fulfill({ status: 503, body: 'unavailable' }));
    await trigger.focus();
    await page.keyboard.press('Enter');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    const spanish = page.getByRole('option', { name: 'Español' });
    await expect(spanish).toBeFocused();
    await page.keyboard.press('Enter');

    await expect(page.locator('[data-language-error][role="alert"]')).toContainText('could not be loaded', READY);
    await expect(spanish).toBeFocused();
    await expect(spanish).toHaveAttribute('aria-selected', 'false');
    await expect(page.getByRole('option', { name: 'English' })).toHaveAttribute('aria-selected', 'true');

    await page.keyboard.press('ArrowUp');
    await expect(page.getByRole('option', { name: 'English' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('listbox')).toHaveCount(0);
    await expect(trigger).toBeFocused();
});

test('while a language loads, its option keeps focus and every option says it is unavailable', async ({ page }) => {
    const trigger = await openApp(page);
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route(SPANISH_MODULE, async (route) => { await held; await route.continue(); });
    await trigger.focus();
    await page.keyboard.press('Enter');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    const spanish = page.getByRole('option', { name: 'Español' });
    await page.keyboard.press('Enter');

    await expect(spanish).toHaveAttribute('aria-disabled', 'true');
    await expect(page.getByRole('option', { name: 'Français' })).toHaveAttribute('aria-disabled', 'true');
    await expect(spanish).toBeFocused();

    // A second choice while the first is loading does nothing.
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('listbox')).toBeVisible();

    release();
    await expect(page.getByRole('listbox')).toHaveCount(0, READY);
    await expect(page.getByRole('button', { name: 'Español', exact: true }).first()).toBeFocused();
    await expect(page.locator('html')).toHaveAttribute('lang', 'es');
});

test('fits cleanly on a 390px phone viewport with search and inline flags', async ({ page }) => {
    await replayFeeder(page, 'light');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');

    await page.getByRole('button', { name: 'Menu', exact: true }).click();
    const sidebar = page.locator('aside');
    await sidebar.getByRole('button', { name: 'English', exact: true }).click();

    const search = page.getByRole('searchbox', { name: 'Search languages…' });
    const listbox = page.getByRole('listbox', { name: 'Language' });
    await expect(search).toBeVisible();
    await expect(listbox.getByRole('option')).toHaveCount(9);

    const box = await listbox.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(390);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
