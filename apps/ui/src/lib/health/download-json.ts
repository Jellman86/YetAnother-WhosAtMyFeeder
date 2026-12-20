/** Saves a value as a readable JSON file through the browser's own download, leaving nothing behind. */
export function downloadJson(value: unknown, filename: string): void {
    const blob = new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
}

/** A file name that sorts by when the document was made and never holds a character a disk refuses. */
export function timestampedJsonName(prefix: string, generatedAt: string): string {
    const parsed = Date.parse(generatedAt);
    const stamp = Number.isFinite(parsed) ? new Date(parsed).toISOString() : new Date(0).toISOString();
    return `${prefix}-${stamp.slice(0, 19).replace(/[:T]/g, '-')}.json`;
}
