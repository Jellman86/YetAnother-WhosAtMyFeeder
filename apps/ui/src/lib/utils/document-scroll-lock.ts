interface SavedDocumentScroll {
    readonly left: number;
    readonly top: number;
    readonly position: string;
    readonly bodyTop: string;
    readonly width: string;
    readonly bodyOverflow: string;
    readonly htmlOverflow: string;
}

const activeLocks = new Set<symbol>();
let savedState: SavedDocumentScroll | null = null;

/**
 * Holds the page still beneath a full-screen dialog and returns an idempotent release function.
 *
 * `overflow: hidden` alone does not stop iOS scrolling the page, so the body is pinned at its
 * scrolled offset and the position is put back on release. A pinned page also loses its
 * scrollbars; WebKit otherwise shrinks `position: fixed` backdrops by their width, leaving a strip
 * of page beside and below the dialog.
 *
 * Overlapping overlays share one active lock set so a second dialog never snapshots the already
 * pinned `position: fixed` body as its "previous" style, and styles plus scroll position are
 * restored only once the last active lock releases.
 */
export function lockDocumentScroll(): () => void {
    if (typeof document === 'undefined' || typeof window === 'undefined' || !document.body || !document.documentElement) {
        return () => {};
    }

    const token = Symbol('document-scroll-lock');
    if (activeLocks.size === 0) {
        const { body, documentElement: html } = document;
        const left = window.scrollX;
        const top = window.scrollY;
        savedState = {
            left,
            top,
            position: body.style.position,
            bodyTop: body.style.top,
            width: body.style.width,
            bodyOverflow: body.style.overflow,
            htmlOverflow: html.style.overflow
        };
        body.style.position = 'fixed';
        body.style.top = `-${top}px`;
        body.style.width = '100%';
        body.style.overflow = 'hidden';
        html.style.overflow = 'hidden';
    }
    activeLocks.add(token);

    return () => {
        if (!activeLocks.delete(token) || activeLocks.size > 0) return;

        const previous = savedState;
        savedState = null;
        if (!previous || typeof document === 'undefined' || typeof window === 'undefined' || !document.body || !document.documentElement) {
            return;
        }
        const { body, documentElement: html } = document;
        body.style.position = previous.position;
        body.style.top = previous.bodyTop;
        body.style.width = previous.width;
        body.style.overflow = previous.bodyOverflow;
        html.style.overflow = previous.htmlOverflow;
        window.scrollTo(previous.left, previous.top);
    };
}
