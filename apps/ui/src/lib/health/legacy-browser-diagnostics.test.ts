import { describe, expect, it } from 'vitest';
import {
    LEGACY_DIAGNOSTICS_KEY,
    forgetLegacyBrowserDiagnostics,
    legacyDiagnosticsDocument,
    readLegacyBrowserDiagnostics
} from './legacy-browser-diagnostics';

function storageWith(value: string | null): Storage {
    const items = new Map<string, string>(value === null ? [] : [[LEGACY_DIAGNOSTICS_KEY, value]]);
    return {
        get length() { return items.size; },
        clear: () => items.clear(),
        key: () => null,
        getItem: (key: string) => items.get(key) ?? null,
        setItem: (key: string, next: string) => { items.set(key, next); },
        removeItem: (key: string) => { items.delete(key); }
    };
}

describe('diagnostics the browser saved before Health read them from the server', () => {
    it('offers nothing when nothing, or only empty lists, were saved', () => {
        expect(readLegacyBrowserDiagnostics(null)).toBeNull();
        expect(readLegacyBrowserDiagnostics(storageWith(null))).toBeNull();
        expect(readLegacyBrowserDiagnostics(storageWith('  '))).toBeNull();
        expect(readLegacyBrowserDiagnostics(storageWith(JSON.stringify({ groups: [], healthSnapshots: [{}], bundles: [] })))).toBeNull();
    });

    it('counts the saved bundles and error groups and keeps the text exactly as saved', () => {
        const raw = JSON.stringify({ groups: [{ id: 'a' }], healthSnapshots: [], bundles: [{ id: 'b1' }, { id: 'b2' }] });
        expect(readLegacyBrowserDiagnostics(storageWith(raw))).toEqual({ raw, bundles: 2, errorGroups: 1 });
    });

    it('still offers text that no longer parses, rather than losing it', () => {
        const saved = readLegacyBrowserDiagnostics(storageWith('{"bundles": [tru'));
        expect(saved).toEqual({ raw: '{"bundles": [tru', bundles: 0, errorGroups: 0 });
        expect(legacyDiagnosticsDocument(saved!)).toEqual({ unreadable_saved_text: '{"bundles": [tru' });
    });

    it('downloads parsed JSON as it was saved', () => {
        const raw = JSON.stringify({ bundles: [{ id: 'b1' }] });
        expect(legacyDiagnosticsDocument({ raw, bundles: 1, errorGroups: 0 })).toEqual({ bundles: [{ id: 'b1' }] });
    });

    it('is removed only when asked, and says whether it is gone', () => {
        const storage = storageWith(JSON.stringify({ bundles: [{ id: 'b1' }] }));
        expect(forgetLegacyBrowserDiagnostics(storage)).toBe(true);
        expect(storage.getItem(LEGACY_DIAGNOSTICS_KEY)).toBeNull();
        expect(forgetLegacyBrowserDiagnostics(null)).toBe(false);
    });

    it('treats a browser that refuses storage as having nothing saved', () => {
        const refusing = { getItem: () => { throw new Error('SecurityError'); } };
        expect(readLegacyBrowserDiagnostics(refusing)).toBeNull();
    });
});
