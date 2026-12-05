import { afterEach, describe, expect, it, vi } from 'vitest';
import { markerName, markerPopup } from './map-popup';

interface FakeElement {
    tag: string;
    className: string;
    textContent: string;
    href: string;
    target: string;
    rel: string;
    attributes: Record<string, string>;
    children: FakeElement[];
    append: (...nodes: FakeElement[]) => void;
    setAttribute: (name: string, value: string) => void;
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
            attributes: {},
            children: [],
            append(...nodes: FakeElement[]) {
                this.children.push(...nodes);
            },
            setAttribute(name: string, value: string) {
                this.attributes[name] = value;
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

    it('applies data-ebird-report-taxon to tagged popup lines and rejects non-data attributes', () => {
        installFakeDocument();
        const node = markerPopup({
            lat: 42.948,
            lng: -85.578,
            title: 'Cascade Hills Country Club',
            popupLines: [
                { text: 'Fox Sparrow (Red)', dataAttribute: 'data-ebird-report-taxon' },
                { text: '2026-12-02 15:45', dataAttribute: 'onclick' }
            ]
        }) as unknown as FakeElement | null;
        expect(node).not.toBeNull();
        const paragraphs = node?.children ?? [];
        expect(paragraphs[1]?.textContent).toBe('Fox Sparrow (Red)');
        expect(paragraphs[1]?.attributes).toEqual({ 'data-ebird-report-taxon': '' });
        expect(paragraphs[2]?.textContent).toBe('2026-12-02 15:45');
        expect(paragraphs[2]?.attributes).toEqual({});
    });

    it('renders a shared-tone chip with text and safe data attribute when a popup line sets chip', () => {
        installFakeDocument();
        const node = markerPopup({
            lat: 43.13,
            lng: -85.49,
            title: 'Myers Lake Park',
            popupLines: [
                '2026-12-03 15:00',
                { text: 'Notable', dataAttribute: 'data-ebird-notable', chip: 'info' }
            ]
        }) as unknown as FakeElement | null;
        expect(node).not.toBeNull();
        const chipRow = node?.children[2];
        expect(chipRow?.tag).toBe('p');
        const chip = chipRow?.children[0];
        expect(chip?.tag).toBe('span');
        expect(chip?.attributes).toEqual({ 'data-ebird-notable': '' });
        expect(chip?.className).toContain('bg-status-info-soft');
        expect(chip?.className).toContain('text-status-info');
        expect(chip?.className).toContain('border-status-info-line');
        expect(chip?.children.map((child) => child.textContent).join('')).toBe('Notable');
    });
});
