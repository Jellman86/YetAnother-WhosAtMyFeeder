interface MapMarkerLink {
    href: string;
    label: string;
}

export interface MapMarker {
    lat: number;
    lng: number;
    title?: string;
    popupLines?: string[];
    popupLink?: MapMarkerLink | null;
    isCenter?: boolean;
}

function safeHttpsHref(href: string | null | undefined): string | null {
    if (typeof href !== 'string') return null;
    try {
        const parsed = new URL(href.trim());
        return parsed.protocol === 'https:' ? parsed.toString() : null;
    } catch {
        return null;
    }
}

/** What a pin is called: its own title, else the first thing its popup says, else the generic name given. */
export function markerName(marker: MapMarker, fallback: string): string {
    return marker.title?.trim() || marker.popupLines?.find((line) => line.trim())?.trim() || fallback;
}

export function markerPopup(marker: MapMarker): HTMLElement | null {
    const safeHref = safeHttpsHref(marker.popupLink?.href);
    const linkLabel = marker.popupLink?.label?.trim() || '';
    if (!marker.title && !marker.popupLines?.length && !(safeHref && linkLabel)) return null;
    const content = document.createElement('div');
    content.className = 'font-sans';
    if (marker.title) {
        const title = document.createElement('p');
        title.className = 'font-bold text-sm mb-1';
        title.textContent = marker.title;
        content.append(title);
    }
    for (const [index, line] of (marker.popupLines ?? []).entries()) {
        const row = document.createElement('p');
        row.className = index === 0 ? 'text-xs opacity-75' : 'text-xs font-bold mt-1';
        row.textContent = line;
        content.append(row);
    }
    if (safeHref && linkLabel) {
        const row = document.createElement('p');
        row.className = 'text-xs font-semibold mt-2';
        const link = document.createElement('a');
        link.href = safeHref;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.className = 'underline underline-offset-2';
        link.textContent = linkLabel;
        row.append(link);
        content.append(row);
    }
    return content;
}
