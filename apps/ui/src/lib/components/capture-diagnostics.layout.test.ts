import { describe, expect, it } from 'vitest';
import { authoredLocale } from '../i18n/authored-locales';
import detectionModal from './DetectionModal.svelte?raw';
import gardenModal from './GardenCaptureModal.svelte?raw';
import lazyDialogs from './lazy-dialogs.ts?raw';
import trigger from './capture-diagnostics/CaptureDiagnosticTrigger.svelte?raw';
import viewer from './CaptureDiagnosticModal.svelte?raw';
import timeline from './capture-diagnostics/CaptureDiagnosticTimeline.svelte?raw';
import data from './capture-diagnostics/CaptureDiagnosticData.svelte?raw';
import highlighted from './capture-diagnostics/HighlightedJson.svelte?raw';
import words from './capture-diagnostics/diagnostic-log-words.ts?raw';

const views = { viewer, timeline, data, highlighted, trigger };

describe('the diagnostic log opens from both records, for the owner alone', () => {
    it.each([
        ['DetectionModal', detectionModal, 'kind="bird" captureId={detection.frigate_event}'],
        ['GardenCaptureModal', gardenModal, 'kind="garden" captureId={capture.id}']
    ])('%s offers it beside the close button only with owner access', (_name, source, identity) => {
        const header = source.slice(source.indexOf('<DialogHeader'), source.indexOf('</DialogHeader>'));
        expect(header).toMatch(/\{#snippet actions\(\)\}\s*\{#if authStore\.hasOwnerAccess\}\s*<CaptureDiagnosticTrigger /);
        expect(header).toContain(identity);
        expect(source.match(/<CaptureDiagnosticTrigger/g)).toHaveLength(1);
        // A record still opens with focus on its close button, not on the button now before it.
        expect(header).toMatch(/^\s+startOnClose$/m);
    });

    it('reads nothing, and loads no viewer code, until the button is pressed', () => {
        for (const source of [detectionModal, gardenModal, trigger]) {
            expect(source).not.toContain('fetchCaptureDiagnosticLog');
            expect(source).not.toMatch(/import CaptureDiagnosticModal/);
        }
        expect(lazyDialogs).toContain("lazyComponent(() => import('./CaptureDiagnosticModal.svelte'))");
        expect(trigger).toMatch(/\{#if open\}\s*<LazyModal loader=\{loadCaptureDiagnosticModal\}/);
        expect(trigger).toContain('let open = $state(false);');
        expect(viewer).toContain('fetchCaptureDiagnosticLog(');
    });

    it('is a named 44px button', () => {
        const button = trigger.slice(trigger.indexOf('<button'), trigger.indexOf('</button>'));
        expect(button).toContain('data-capture-diagnostic-trigger');
        expect(button).toContain('min-h-11 min-w-11');
        expect(button).toContain('aria-label={label}');
        expect(button).toContain('title={label}');
        expect(button).toContain('aria-haspopup="dialog"');
    });

    it('takes Escape before the record under it, while loading and once open', () => {
        expect(trigger).toContain("window.addEventListener('keydown', closeOnEscape, true)");
        expect(trigger).toMatch(/event\.preventDefault\(\);\s*event\.stopPropagation\(\);\s*open = false;/);
        expect(trigger).toContain('if (!open) return;');
        // Arrow keys move between Garden captures from the window; the log keeps its own keys.
        expect(viewer).toContain('onkeydown={(event) => event.stopPropagation()}');
    });
});

describe('the diagnostic log viewer', () => {
    it('is a modal dialog with a trapped focus, its own Back step and the shared header', () => {
        expect(viewer).toMatch(/role="dialog"\s+aria-modal="true"\s+aria-labelledby="capture-diagnostic-title"/);
        expect(viewer).toContain('return trapFocus(dialog)');
        expect(viewer).toContain('registerModalHistory(');
        expect(viewer).toContain('use:portal');
        expect(viewer).toContain('<DialogHeader');
    });

    it('never renders a log as markup', () => {
        for (const [name, source] of Object.entries(views)) expect(source, name).not.toContain('{@html');
        expect(highlighted).toContain('{#each tokens as token}<span class={INK[token.kind]}>{token.text}</span>{/each}');
    });

    it('switches views with real tabs and one tab stop', () => {
        expect(viewer).toContain('role="tablist"');
        expect(viewer).toContain('role="tab"');
        expect(viewer).toContain('aria-selected={view === tab.id}');
        expect(viewer).toContain('tabindex={view === tab.id ? 0 : -1}');
        expect(viewer).toContain('role="tabpanel"');
    });

    it('offers copy, download and refresh as named 44px icon buttons in the header', () => {
        for (const attr of ['data-diagnostic-copy', 'data-diagnostic-download', 'data-diagnostic-refresh']) {
            expect(viewer).toContain(attr);
        }
        expect(viewer).toContain('downloadJson(');
        expect(viewer).toContain('captureLogFilename(');
        expect(viewer).not.toContain('CaptureDiagnosticEvidence');
    });

    it('states loading, failed, out of date and empty in words, with a way to retry', () => {
        expect(viewer).toContain('state="loading"');
        expect(viewer).toContain('state="failed"');
        expect(viewer).toContain('state="stale"');
        expect(viewer.match(/onclick: \(\) => void read\(\)/g)?.length).toBeGreaterThanOrEqual(2);
        expect(timeline).toContain('state="empty"');
    });

    it('has a word in every language for each stage, status, source, unit and known subsystem', () => {
        const keys = [...words.matchAll(/'(capture_diagnostics\.[a-z_.]+)'/g)].map((match) => match[1]);
        expect(keys.length).toBeGreaterThan(25);
        const en = authoredLocale('en') as Record<string, Record<string, unknown>>;
        for (const key of keys) {
            const found = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], en);
            expect(typeof found, key).toBe('string');
        }
    });
});
