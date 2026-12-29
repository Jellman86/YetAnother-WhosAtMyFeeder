import type { ConfigBackupImportResult } from '../api';

/** Whether an import left something for the owner to read or do. */
export function hasImportNotes(result: ConfigBackupImportResult | null): result is ConfigBackupImportResult {
    return [result?.warnings, result?.restart_required_fields, result?.env_overridden_fields].some((notes) => (notes?.length ?? 0) > 0);
}

let kept: ConfigBackupImportResult | null = null;

/**
 * Holds the last import's result for the rest of this page's life, in memory only. An import that
 * changes the sign-in closes Settings before its notes can be read; they are shown there again
 * once the owner is back. The next import replaces them.
 */
export const keptImportNotes = {
    keep(result: ConfigBackupImportResult | null): void {
        kept = hasImportNotes(result) ? result : null;
    },
    read: (): ConfigBackupImportResult | null => kept
};
