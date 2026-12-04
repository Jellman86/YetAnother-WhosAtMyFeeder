import { afterEach, describe, expect, it, vi } from 'vitest';
import { markerName, markerPopup } from './map-popup';

interface FakeElement {
    tag: string;
    className: string;
    textContent: string;
    href: string;
    target: string;
    rel: string;
    children: FakeElement[];
    append: (...nodes: FakeElement[]) => void;
}

function installFakeDocument() {
    const createElement = (tag: string): FakeElement => {
        const node: FakeElement = {
            tag,
            className: '',
            textContent: '',
            href: '',
            target: '',
            rel: '',
            children: [],
            append(...nodes: FakeElement[]) {
                this.children.push(...nodes);
            }
        };
        return node;
    };
    vi.stubGlobal('document', { createElement });
}

function findAnchor(root: FakeElement | null): FakeElement | null {
    if (!root) return null;
    if (root.tag === 'a') return root;
    for (const child of root.children) {
        const found = findAnchor(child);
        if (found) return found;
    }
    return null;
}

afterEach(() => {
    vi.unstubAllGlobals();
});

/** A map pin is a button; a button with no name is announced as nothing but "button". */
describe('markerName', () => {
    it('uses the pin’s own title', () => {
        expect(markerName({ lat: 1, lng: 2, title: 'Rutland Water' }, 'Sighting location')).toBe('Rutland Water');
    });

    it('falls back to the first line of its popup', () => {
        expect(markerName({ lat: 1, lng: 2, popupLines: ['Seen 3 times', 'Yesterday'] }, 'Sighting location')).toBe('Seen 3 times');
    });

    it('never leaves a pin unnamed', () => {
        expect(markerName({ lat: 1, lng: 2 }, 'Sighting location')).toBe('Sighting location');
        expect(markerName({ lat: 1, lng: 2, title: '  ' }, 'Sighting location')).toBe('Sighting location');
    });
});

describe('markerPopup', () => {
    it('renders a safe https checklist link with noopener noreferrer', () => {
        installFakeDocument();
        const node = markerPopup({
            lat: 43.23,
            lng: -86.06,
            title: 'Muskegon Wastewater System',
            popupLines: ['2026-12-03 14:15', 'Present'],
            popupLink: { href: 'https://ebird.org/checklist/S414118369', label: 'View checklist on eBird' }
        }) as unknown as FakeElement | null;
        expect(node).not.toBeNull();
        const link = findAnchor(node);
        expect(link?.href).toBe('https://ebird.org/checklist/S414118369');
        expect(link?.target).toBe('_blank');
        expect(link?.rel).toBe('noopener noreferrer');
        expect(link?.textContent).toBe('View checklist on eBird');
    });

    it('ignores non-https popup links', () => {
        installFakeDocument();
        for (const badHref of ['javascript:alert(1)', 'http://ebird.org/checklist/S123', 'data:text/html,hi']) {
            const node = markerPopup({
                lat: 43.23,
                lng: -86.06,
                title: 'Muskegon Wastewater System',
                popupLink: { href: badHref, label: 'View checklist on eBird' }
            }) as unknown as FakeElement | null;
            expect(findAnchor(node)).toBeNull();
        }
    });
});
