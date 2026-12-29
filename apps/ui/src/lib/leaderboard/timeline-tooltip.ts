export interface TimelineTooltipItemLike {
    dataset?: { type?: string };
    parsed?: { y?: number | null };
}

/**
 * Formats the total captures footer line for a hovered bar on the "Captures over time" chart (#1285).
 * Stacked species bars sum only the visible bar segments; single-series charts already display the
 * total directly on their primary row and omit a redundant footer.
 */
export function timelineTooltipFooter(
    items: readonly TimelineTooltipItemLike[],
    isStacked: boolean,
    formatTotal: (total: number) => string
): string {
    if (!isStacked || items.length === 0) return '';
    const barItems = items.filter((item) => item.dataset?.type !== 'line');
    if (barItems.length === 0) return '';
    const total = barItems.reduce((sum, item) => {
        const value = item.parsed?.y;
        return typeof value === 'number' && Number.isFinite(value) && value > 0 ? sum + value : sum;
    }, 0);
    return formatTotal(total);
}
