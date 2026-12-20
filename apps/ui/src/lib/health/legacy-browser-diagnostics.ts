/**
 * Before Health read its diagnostics from the server, the browser kept its own: error groups,
 * health readings and bundles an owner captured, under this key. Nothing writes it any more. What
 * an owner saved is still theirs, so Health offers it as a download until they remove it.
 */
export const LEGACY_DIAGNOSTICS_KEY = 'yawamf_job_diagnostics_v1';

export interface LegacyBrowserDiagnostics {
    /** The stored text exactly as it was saved. */
    raw: string;
    bundles: number;
    errorGroups: number;
}

type ReadableStorage = Pick<Storage, 'getItem'>;
type WritableStorage = Pick<Storage, 'removeItem'>;

function countOf(value: unknown): number {
    return Array.isArray(value) ? value.length : 0;
}

/** What the browser still holds from before; null when there is nothing worth offering. */
export function readLegacyBrowserDiagnostics(storage: ReadableStorage | null): LegacyBrowserDiagnostics | null {
    let raw: string | null = null;
    try {
        raw = storage?.getItem(LEGACY_DIAGNOSTICS_KEY) ?? null;
    } catch {
        return null;
    }
    if (!raw || raw.trim().length === 0) return null;
    try {
        const parsed: unknown = JSON.parse(raw);
        const record = parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : {};
        const bundles = countOf(record.bundles);
        const errorGroups = countOf(record.groups);
        if (bundles === 0 && errorGroups === 0) return null;
        return { raw, bundles, errorGroups };
    } catch {
        // Unreadable as JSON, but it is still what was saved: offered as it is rather than lost.
        return { raw, bundles: 0, errorGroups: 0 };
    }
}

/** The saved text as a document to download: parsed when it parses, otherwise kept as written. */
export function legacyDiagnosticsDocument(saved: LegacyBrowserDiagnostics): unknown {
    try {
        return JSON.parse(saved.raw);
    } catch {
        return { unreadable_saved_text: saved.raw };
    }
}

/** Removes the saved diagnostics from this browser; true when they are gone. */
export function forgetLegacyBrowserDiagnostics(storage: WritableStorage | null): boolean {
    try {
        storage?.removeItem(LEGACY_DIAGNOSTICS_KEY);
        return storage !== null;
    } catch {
        return false;
    }
}
