import { describe, expect, it } from 'vitest';
import speciesSource from '../pages/Species.svelte?raw';
import enLeaderboard from '../i18n/locales/en/leaderboard.json';
import { timelineTooltipFooter } from './timeline-tooltip';

describe('timelineTooltipFooter (#1285)', () => {
    const format = (total: number) => `Total captures: ${Math.round(total).toLocaleString()}`;

    it('sums visible stacked species bars for the hovered bucket', () => {
        const footer = timelineTooltipFooter(
            [
                { dataset: { type: 'bar' }, parsed: { y: 12 } },
                { dataset: { type: 'bar' }, parsed: { y: 7 } },
                { dataset: { type: 'bar' }, parsed: { y: 3 } }
            ],
            true,
            format
        );
        expect(footer).toBe('Total captures: 22');
    });

    it('reports zero when every visible bar segment in the hovered bucket is zero', () => {
        const footer = timelineTooltipFooter(
            [
                { dataset: { type: 'bar' }, parsed: { y: 0 } },
                { dataset: { type: 'bar' }, parsed: { y: 0 } }
            ],
            true,
            format
        );
        expect(footer).toBe('Total captures: 0');
    });

    it('ignores non-bar overlay lines and non-finite values when summing', () => {
        const footer = timelineTooltipFooter(
            [
                { dataset: { type: 'bar' }, parsed: { y: 8 } },
                { dataset: { type: 'bar' }, parsed: { y: Number.NaN } },
                { dataset: { type: 'bar' }, parsed: { y: null } },
                { dataset: { type: 'line' }, parsed: { y: 99 } }
            ],
            true,
            format
        );
        expect(footer).toBe('Total captures: 8');
    });

    it('omits a duplicate footer on non-stacked single-series charts', () => {
        const footer = timelineTooltipFooter(
            [{ dataset: { type: 'bar' }, parsed: { y: 15 } }],
            false,
            format
        );
        expect(footer).toBe('');
    });

    it('wires the tooltip footer callback into the Captures over time chart', () => {
        expect(speciesSource).toContain("import { timelineTooltipFooter } from '../leaderboard/timeline-tooltip';");
        expect(speciesSource).toContain('footer: (items) => timelineTooltipFooter(');
        expect(speciesSource).toContain("$_('leaderboard.tooltip_total_captures'");
        expect(enLeaderboard.tooltip_total_captures).toBe('Total captures: {count}');
    });
});
