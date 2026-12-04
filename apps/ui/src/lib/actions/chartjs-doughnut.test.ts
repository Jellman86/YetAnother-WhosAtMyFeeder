import { describe, expect, it } from 'vitest';
import { doughnutInsightPlugin } from './chartjs-doughnut';

describe('doughnutInsightPlugin', () => {
    it('picks dark ink on light slices (such as dark and high-contrast Unknown bird) and white ink on dark slices, with a solid backing pill behind each label', () => {
        const drawn: Array<{ text: string; fillStyle: string }> = [];
        const pills: Array<{ fillStyle: string }> = [];
        const ctx = {
            fillStyle: '',
            font: '',
            textAlign: '',
            textBaseline: '',
            save() {},
            restore() {},
            beginPath() {},
            closePath() {},
            moveTo() {},
            lineTo() {},
            quadraticCurveTo() {},
            fill() {
                pills.push({ fillStyle: this.fillStyle });
            },
            measureText: (text: string) => ({ width: text.length * 7 }),
            fillText(text: string) {
                drawn.push({ text, fillStyle: this.fillStyle });
            },
        };
        const plugin = doughnutInsightPlugin('test-doughnut', [60, 25, 15], 'Visits', true);
        const chart = {
            ctx,
            chartArea: { left: 0, right: 200, top: 0, bottom: 200 },
            data: {
                datasets: [{ backgroundColor: ['#64748b', '#7b8ca2', '#c8c8c8'] }],
            },
            getDataVisibility: () => true,
            getDatasetMeta: () => ({
                data: [
                    { getCenterPoint: () => ({ x: 10, y: 10 }) },
                    { getCenterPoint: () => ({ x: 20, y: 20 }) },
                    { getCenterPoint: () => ({ x: 30, y: 30 }) },
                ],
            }),
        };

        plugin.afterDraw?.(chart as never, {} as never, {} as never);

        expect(pills).toEqual([
            { fillStyle: '#64748b' },
            { fillStyle: '#7b8ca2' },
            { fillStyle: '#c8c8c8' },
        ]);
        expect(drawn.slice(-3)).toEqual([
            { text: '60%', fillStyle: '#ffffff' },
            { text: '25%', fillStyle: '#000000' },
            { text: '15%', fillStyle: '#000000' },
        ]);
    });
});
