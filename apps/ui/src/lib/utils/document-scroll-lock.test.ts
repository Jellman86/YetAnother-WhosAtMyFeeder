import { afterEach, describe, expect, it, vi } from 'vitest';
import { lockDocumentScroll } from './document-scroll-lock';

const svelteSources = import.meta.glob('../**/*.svelte', {
    eager: true,
    query: '?raw',
    import: 'default'
}) as Record<string, string>;

interface FakeStyle {
    position: string;
    top: string;
    width: string;
    overflow: string;
}

interface FakeDom {
    bodyStyle: FakeStyle;
    htmlStyle: { overflow: string };
    scrollTo: ReturnType<typeof vi.fn>;
    setScroll: (x: number, y: number) => void;
    getScroll: () => { x: number; y: number };
}

function setupFakeDom(options: {
    scrollX?: number;
    scrollY?: number;
    bodyStyle?: Partial<FakeStyle>;
    htmlOverflow?: string;
} = {}): FakeDom {
    let scrollX = options.scrollX ?? 0;
    let scrollY = options.scrollY ?? 0;
    let positionValue = options.bodyStyle?.position ?? '';

    const bodyStyle: FakeStyle = {
        get position() {
            return positionValue;
        },
        set position(value: string) {
            positionValue = value;
            // Mirrors real browsers: fixing the body collapses window scroll offsets to 0.
            if (value === 'fixed') {
                scrollX = 0;
                scrollY = 0;
            }
        },
        top: options.bodyStyle?.top ?? '',
        width: options.bodyStyle?.width ?? '',
        overflow: options.bodyStyle?.overflow ?? ''
    };
    const htmlStyle = { overflow: options.htmlOverflow ?? '' };

    const scrollTo = vi.fn((x: number, y: number) => {
        scrollX = x;
        scrollY = y;
    });

    vi.stubGlobal('window', {
        get scrollX() {
            return scrollX;
        },
        get scrollY() {
            return scrollY;
        },
        scrollTo
    });

    vi.stubGlobal('document', {
        body: { style: bodyStyle },
        documentElement: { style: htmlStyle }
    });

    return {
        bodyStyle,
        htmlStyle,
        scrollTo,
        setScroll: (x: number, y: number) => {
            scrollX = x;
            scrollY = y;
        },
        getScroll: () => ({ x: scrollX, y: scrollY })
    };
}

afterEach(() => {
    vi.unstubAllGlobals();
});

describe('lockDocumentScroll', () => {
    it('pins the document body and restores pre-existing inline styles and scroll offset on release', () => {
        const dom = setupFakeDom({
            scrollX: 12,
            scrollY: 420,
            bodyStyle: {
                position: 'relative',
                top: '4px',
                width: '95%',
                overflow: 'auto'
            },
            htmlOverflow: 'scroll'
        });

        const release = lockDocumentScroll();

        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.bodyStyle.top).toBe('-420px');
        expect(dom.bodyStyle.width).toBe('100%');
        expect(dom.bodyStyle.overflow).toBe('hidden');
        expect(dom.htmlStyle.overflow).toBe('hidden');
        expect(dom.scrollTo).not.toHaveBeenCalled();

        release();

        expect(dom.bodyStyle.position).toBe('relative');
        expect(dom.bodyStyle.top).toBe('4px');
        expect(dom.bodyStyle.width).toBe('95%');
        expect(dom.bodyStyle.overflow).toBe('auto');
        expect(dom.htmlStyle.overflow).toBe('scroll');
        expect(dom.scrollTo).toHaveBeenCalledTimes(1);
        expect(dom.scrollTo).toHaveBeenCalledWith(12, 420);
        expect(dom.getScroll()).toEqual({ x: 12, y: 420 });
    });

    it('keeps the page pinned across LIFO nested locks and restores only when the outermost releases', () => {
        const dom = setupFakeDom({ scrollX: 8, scrollY: 510 });

        const releaseFirst = lockDocumentScroll();
        const releaseSecond = lockDocumentScroll();

        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.bodyStyle.top).toBe('-510px');

        releaseSecond();

        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.bodyStyle.top).toBe('-510px');
        expect(dom.bodyStyle.overflow).toBe('hidden');
        expect(dom.htmlStyle.overflow).toBe('hidden');
        expect(dom.scrollTo).not.toHaveBeenCalled();

        releaseFirst();

        expect(dom.bodyStyle.position).toBe('');
        expect(dom.bodyStyle.top).toBe('');
        expect(dom.bodyStyle.width).toBe('');
        expect(dom.bodyStyle.overflow).toBe('');
        expect(dom.htmlStyle.overflow).toBe('');
        expect(dom.scrollTo).toHaveBeenCalledTimes(1);
        expect(dom.scrollTo).toHaveBeenCalledWith(8, 510);
    });

    it('restores original styles rather than pinned styles on FIFO / out-of-order release (#1228)', () => {
        const dom = setupFakeDom({ scrollX: 0, scrollY: 640 });

        const releaseRecord = lockDocumentScroll();
        // Second overlay opens while the first still holds the lock (e.g. DetectionModal -> VideoPlayer).
        const releaseVideo = lockDocumentScroll();

        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.bodyStyle.top).toBe('-640px');

        // First overlay unmounts while the second stays open.
        releaseRecord();

        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.bodyStyle.top).toBe('-640px');
        expect(dom.bodyStyle.width).toBe('100%');
        expect(dom.bodyStyle.overflow).toBe('hidden');
        expect(dom.htmlStyle.overflow).toBe('hidden');
        expect(dom.scrollTo).not.toHaveBeenCalled();

        // Second overlay closes: body must return to its original unpinned state, not stay fixed.
        releaseVideo();

        expect(dom.bodyStyle.position).toBe('');
        expect(dom.bodyStyle.top).toBe('');
        expect(dom.bodyStyle.width).toBe('');
        expect(dom.bodyStyle.overflow).toBe('');
        expect(dom.htmlStyle.overflow).toBe('');
        expect(dom.scrollTo).toHaveBeenCalledTimes(1);
        expect(dom.scrollTo).toHaveBeenCalledWith(0, 640);
    });

    it('handles three overlapping locks released out of order without leaking pinned styles', () => {
        const dom = setupFakeDom({ scrollY: 320 });

        const releaseA = lockDocumentScroll();
        const releaseB = lockDocumentScroll();
        const releaseC = lockDocumentScroll();

        releaseB();
        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.scrollTo).not.toHaveBeenCalled();

        releaseA();
        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.scrollTo).not.toHaveBeenCalled();

        releaseC();
        expect(dom.bodyStyle.position).toBe('');
        expect(dom.bodyStyle.top).toBe('');
        expect(dom.scrollTo).toHaveBeenCalledTimes(1);
        expect(dom.scrollTo).toHaveBeenCalledWith(0, 320);
    });

    it('treats duplicate release calls as safe no-ops without decrementing other active locks', () => {
        const dom = setupFakeDom({ scrollY: 250 });

        const releaseFirst = lockDocumentScroll();
        const releaseSecond = lockDocumentScroll();

        releaseFirst();
        releaseFirst();

        // The second lock is still active despite the first release being called twice.
        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.bodyStyle.top).toBe('-250px');
        expect(dom.scrollTo).not.toHaveBeenCalled();

        releaseSecond();
        expect(dom.bodyStyle.position).toBe('');
        expect(dom.scrollTo).toHaveBeenCalledTimes(1);
        expect(dom.scrollTo).toHaveBeenCalledWith(0, 250);

        // Mutate body style after full unlock and verify a repeated release leaves it alone.
        dom.bodyStyle.position = 'static';
        releaseSecond();
        releaseFirst();
        expect(dom.bodyStyle.position).toBe('static');
        expect(dom.scrollTo).toHaveBeenCalledTimes(1);
    });

    it('captures fresh scroll offsets for sequential non-overlapping locks', () => {
        const dom = setupFakeDom({ scrollX: 0, scrollY: 180 });

        const releaseFirst = lockDocumentScroll();
        expect(dom.bodyStyle.top).toBe('-180px');
        releaseFirst();
        expect(dom.scrollTo).toHaveBeenLastCalledWith(0, 180);

        dom.setScroll(20, 910);
        const releaseSecond = lockDocumentScroll();
        expect(dom.bodyStyle.position).toBe('fixed');
        expect(dom.bodyStyle.top).toBe('-910px');
        releaseSecond();
        expect(dom.bodyStyle.position).toBe('');
        expect(dom.bodyStyle.top).toBe('');
        expect(dom.scrollTo).toHaveBeenCalledTimes(2);
        expect(dom.scrollTo).toHaveBeenLastCalledWith(20, 910);
    });

    it('returns a safe no-op release when called outside a browser environment', () => {
        vi.stubGlobal('document', undefined);
        vi.stubGlobal('window', undefined);

        const release = lockDocumentScroll();
        expect(() => release()).not.toThrow();
    });
});

describe('shared document scroll-lock ownership across components', () => {
    it('routes DetectionModal and VideoPlayer through the shared helper with no component-local body pinning', () => {
        const detectionModal = svelteSources['../components/DetectionModal.svelte'];
        const videoPlayer = svelteSources['../components/VideoPlayer.svelte'];

        expect(detectionModal).toContain("import { lockDocumentScroll } from '../utils/document-scroll-lock';");
        expect(videoPlayer).toContain("import { lockDocumentScroll } from '../utils/document-scroll-lock';");

        for (const [path, source] of Object.entries(svelteSources)) {
            expect(source, `${path} should use lockDocumentScroll() instead of mutating body.style.position directly`).not.toMatch(/body\.style\.position\s*=/);
        }
    });
});
