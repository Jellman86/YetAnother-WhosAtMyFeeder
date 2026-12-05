import { describe, expect, it } from 'vitest';
import appSource from '../../App.svelte?raw';
import progressSource from './GlobalProgress.svelte?raw';
import settingsPageSource from '../pages/Settings.svelte?raw';
import appearanceSettingsSource from './settings/AppearanceSettings.svelte?raw';
import bannerSource from './GlobalProgress.svelte?raw';
import mobileTopBarSource from './MobileTopBar.svelte?raw';

describe('Global progress layout', () => {
    it('uses the shared app chrome height contract in the single sidebar layout and only enables sticky positioning after scroll begins', () => {
        expect(appSource).toContain('--app-chrome-height');
        expect(appSource).toContain("style=\"--app-chrome-height: {isMobile ? '4rem' : '0rem'};\"");
        expect(appSource).toContain('window.scrollY > 0');
        expect(appSource).toContain("? 'sticky top-(--app-chrome-height) z-30 shrink-0'");
        expect(appSource).toContain(": 'relative z-30 shrink-0 mb-2'");
        expect(appSource).toContain('<GlobalProgress onNavigate={navigate} />');
        expect(appSource).toContain('<Sidebar {currentRoute} onNavigate={navigate} onPrefetch={(path) => void prefetchRoute(path)} {isMobile} {mobileSidebarOpen} onMobileClose={() => mobileSidebarOpen = false}>');
        expect(appSource).not.toContain("effectiveLayout === 'horizontal'");
        expect(mobileTopBarSource).toContain('h-(--app-chrome-height,4rem)');
    });

    it('caps expanded details height and uses explicit, dismissible disclosure', () => {
        expect(bannerSource).toContain('max-h-[40vh] overflow-auto');
        expect(bannerSource).toContain('onclick={() => showDetails = !showDetails}');
        expect(bannerSource).toContain("event.key === 'Escape'");
        expect(bannerSource).toContain("window.addEventListener('pointerdown', closeOnOutsidePress)");
        expect(bannerSource).not.toContain('onmouseenter');
    });

    it('surfaces queue-only work lanes in the global progress details', () => {
        expect(bannerSource).toContain('presentWorkLane');
        expect(bannerSource).toContain('let detailLanes = $derived');
        expect(bannerSource).toContain('{#if activeJobs.length > 0 || pipeline.kinds.length > 0}');
        expect(bannerSource).toContain('{#each detailLanes as item (item.row.kind)}');
        expect(bannerSource).toContain('presentation.runningLabel');
        expect(bannerSource).toContain('presentation.queuedLabel');
        expect(bannerSource).not.toContain('{#each detailJobs as item (item.job.id)}');
        expect(bannerSource).not.toContain('presentActiveJob');
    });

    it('polls backend backfill status only while a running backfill is visible', () => {
        expect(bannerSource).toContain('hasRunningBackfill');
        expect(bannerSource).toContain("item.status === 'running'");
        expect(bannerSource).toContain('return backfillStatusStore.retain();');
    });

    it('removes the appearance layout picker', () => {
        expect(appearanceSettingsSource).not.toContain("{$_('theme.layout')}");
        expect(appearanceSettingsSource).not.toContain("setLayout(");
        expect(settingsPageSource).not.toContain('let currentLayout');
        expect(settingsPageSource).not.toContain('function setLayout');
    });
});

describe('global progress honesty', () => {
    it('draws a bar only for a measured total, never a fixed block standing in for progress', () => {
        expect(progressSource).not.toContain('w-2/5');
        expect(progressSource).toContain('{#if aggregate.determinate && aggregate.percent !== null}');
        expect(progressSource).toContain('data-global-progress-bar');
    });

    it('wraps the headline and the reason rather than cutting them off, on a flat banner', () => {
        expect(progressSource).toContain('data-global-progress-headline');
        expect(progressSource).not.toMatch(/data-global-progress-(headline|subline)[^>]*truncate/);
        expect(progressSource).not.toMatch(/class="[^"]*truncate[^"]*"[^>]*>\s*\{aggregate\./);
        expect(progressSource).not.toContain('bg-brand-500/5');
    });
});

describe('global progress colour', () => {
    it('keeps amber for a blocked lane and runs work in flight on the brand colour', () => {
        // layout-patterns 1.3: amber says "this needs a person"; a job in flight needs nobody.
        expect(progressSource).not.toMatch(/\baccent-\d/);
        expect(progressSource).toContain('bg-status-info-line');
        expect(progressSource).toContain("presentation.blockerLabel ? 'text-status-attention'");
        expect(progressSource).toContain('data-jobs-lane-waiting-freshness');
        expect(progressSource).toMatch(/class="[^"]*\btext-muted\b[^"]*"[^>]*data-jobs-lane-waiting-freshness/);
        expect(progressSource).not.toMatch(/text-status-attention[^>]*data-jobs-lane-waiting-freshness/);
    });
});
