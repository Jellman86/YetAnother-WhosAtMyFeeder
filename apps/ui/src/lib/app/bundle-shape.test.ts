import { describe, expect, it } from 'vitest';
import { chunksImportingAnEntry, draftLanguagesInBundle, viewScriptCounts, type OutputChunks } from './bundle-shape';

const chunks: OutputChunks = {
    'entry.js': { isEntry: true, imports: ['shell.js'], dynamicImports: ['dashboard.js', 'settings.js', 'locale-en.js'] },
    'shell.js': { isEntry: false, imports: ['runtime.js'], dynamicImports: ['chart.js'] },
    'runtime.js': { isEntry: false, imports: [], dynamicImports: [] },
    'shared.js': { isEntry: false, imports: ['shell.js'], dynamicImports: [] },
    'dashboard.js': { isEntry: false, imports: ['shared.js', 'shell.js'], dynamicImports: ['dialog.js'] },
    'dialog.js': { isEntry: false, imports: ['shared.js'], dynamicImports: [] },
    'settings.js': { isEntry: false, imports: ['shared.js'], dynamicImports: ['tab.js'] },
    'tab.js': { isEntry: false, imports: ['settings-common.js'], dynamicImports: [] },
    'settings-common.js': { isEntry: false, imports: ['shared.js'], dynamicImports: [] },
    'chart.js': { isEntry: false, imports: [], dynamicImports: [] },
    'locale-en.js': { isEntry: false, imports: [], dynamicImports: [] }
};

const count = (view: string): number | undefined => viewScriptCounts(chunks).find((entry) => entry.view === view)?.scripts;

describe('viewScriptCounts', () => {
    it('counts the scripts a view needs before it can draw: the entry and its imports, then the view and its imports', () => {
        // entry, shell, runtime, then dashboard and shared.
        expect(count('dashboard.js')).toBe(5);
    });

    it('counts a view opened from another lazily loaded view with the chain that opens it', () => {
        // entry, shell, runtime; settings and shared; the tab and its own common chunk.
        expect(count('tab.js')).toBe(7);
        expect(count('dialog.js')).toBe(6);
    });

    it('counts every lazily loaded chunk, libraries and locales included', () => {
        expect(count('chart.js')).toBe(4);
        expect(viewScriptCounts(chunks).map((entry) => entry.view).sort()).toEqual(
            ['chart.js', 'dashboard.js', 'dialog.js', 'locale-en.js', 'settings.js', 'tab.js']
        );
    });

    it('counts the costliest way a view is reached, not only the first importer found', () => {
        // The map library is opened from the shell, cheaply, and from a page with four chunks of its own.
        const twoWays: OutputChunks = {
            'entry.js': { isEntry: true, imports: ['shell.js'], dynamicImports: ['page.js'] },
            'shell.js': { isEntry: false, imports: [], dynamicImports: ['map.js'] },
            'page.js': { isEntry: false, imports: ['p1.js', 'p2.js', 'p3.js', 'p4.js'], dynamicImports: ['map.js'] },
            'p1.js': { isEntry: false, imports: [], dynamicImports: [] },
            'p2.js': { isEntry: false, imports: [], dynamicImports: [] },
            'p3.js': { isEntry: false, imports: [], dynamicImports: [] },
            'p4.js': { isEntry: false, imports: [], dynamicImports: [] },
            'map.js': { isEntry: false, imports: [], dynamicImports: [] }
        };
        // entry, shell, then page and its four chunks, then the map: 8, not the 3 of the shell's way.
        expect(viewScriptCounts(twoWays).find((entry) => entry.view === 'map.js')?.scripts).toBe(8);
    });

    it('ends on an import cycle between lazily loaded chunks', () => {
        const cyclic: OutputChunks = {
            'entry.js': { isEntry: true, imports: [], dynamicImports: ['a.js'] },
            'a.js': { isEntry: false, imports: [], dynamicImports: ['b.js'] },
            'b.js': { isEntry: false, imports: [], dynamicImports: ['a.js'] }
        };
        expect(viewScriptCounts(cyclic).find((entry) => entry.view === 'b.js')?.scripts).toBe(3);
    });
});

describe('chunksImportingAnEntry', () => {
    it('finds none when every chunk imports only the shared code below the entry', () => {
        expect(chunksImportingAnEntry(chunks)).toEqual([]);
    });

    it('finds a chunk that imports the chunk the entry\'s code went into, when the entry chunk is only a stub', () => {
        // How the deadlock first appeared: the entry module was grouped into `shell`, leaving the
        // entry chunk a stub that imports it, and the locale imported `shell`.
        const merged: OutputChunks = {
            'index.js': { isEntry: true, imports: ['shell.js'], dynamicImports: ['locale-en.js'] },
            'shell.js': { isEntry: false, holdsEntryCode: true, imports: [], dynamicImports: [] },
            'locale-en.js': { isEntry: false, imports: ['shell.js'], dynamicImports: [] }
        };
        expect(chunksImportingAnEntry(merged)).toEqual(['locale-en.js imports shell.js']);
    });

    it("finds a chunk that imports the entry back, which deadlocks while the entry awaits it", () => {
        // The entry awaits its locale at the top level; a locale that imports the entry waits on it in turn.
        const deadlocked: OutputChunks = {
            'shell.js': { isEntry: true, imports: [], dynamicImports: ['locale-en.js'] },
            'locale-en.js': { isEntry: false, imports: ['shell.js'], dynamicImports: [] }
        };
        expect(chunksImportingAnEntry(deadlocked)).toEqual(['locale-en.js imports shell.js']);
    });
});

describe('draftLanguagesInBundle', () => {
    const drafts = [{ code: 'pl', name: 'Polski' }];

    it('passes a bundle that carries no draft language', () => {
        const bundle = [
            { fileName: 'shell.js', moduleIds: ['/app/src/lib/i18n/languages.ts', '/app/src/lib/i18n/locales/plants.ts'], code: 'name:`Português`' },
            { fileName: 'de.js', moduleIds: ['/app/src/lib/i18n/locales/de.ts', '/app/src/lib/i18n/locales/de/nav.json'], code: '' }
        ];
        expect(draftLanguagesInBundle(bundle, drafts)).toEqual([]);
    });

    it("names a chunk holding a draft's loader, its words or its name", () => {
        const bundle = [
            { fileName: 'shell.js', moduleIds: ['/app/src/lib/i18n/languages.ts'], code: '[{code:`pl`,name:`Polski`,latinScript:!0}]' },
            { fileName: 'pl.js', moduleIds: ['/app/src/lib/i18n/locales/pl.ts'], code: '' },
            { fileName: 'nav.js', moduleIds: ['C:\\app\\src\\lib\\i18n\\locales\\pl\\nav.json'], code: '' }
        ];
        expect(draftLanguagesInBundle(bundle, drafts)).toEqual([
            'shell.js holds the name of draft language pl',
            'pl.js holds /app/src/lib/i18n/locales/pl.ts',
            'nav.js holds C:\\app\\src\\lib\\i18n\\locales\\pl\\nav.json'
        ]);
    });
});
