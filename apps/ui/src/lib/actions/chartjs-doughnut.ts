import type { Plugin, VisualElement } from 'chart.js';
import { readableInk } from '../leaderboard/wall';

const HEX_COLOUR = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;

function drawLabelPill(ctx: CanvasRenderingContext2D, x: number, y: number, width: number, height: number, radius: number): void {
    const left = x - width / 2;
    const top = y - height / 2;
    const r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(left + r, top);
    ctx.lineTo(left + width - r, top);
    ctx.quadraticCurveTo(left + width, top, left + width, top + r);
    ctx.lineTo(left + width, top + height - r);
    ctx.quadraticCurveTo(left + width, top + height, left + width - r, top + height);
    ctx.lineTo(left + r, top + height);
    ctx.quadraticCurveTo(left, top + height, left, top + height - r);
    ctx.lineTo(left, top + r);
    ctx.quadraticCurveTo(left, top, left + r, top);
    ctx.closePath();
    ctx.fill();
}

/** Show the count that follows legend filtering and legible shares on larger slices. */
export function doughnutInsightPlugin(id: string, values: number[], totalLabel: string, dark: boolean): Plugin<'doughnut'> {
    return {
        id,
        afterDraw(chart) {
            const { ctx, chartArea } = chart;
            if (!chartArea) return;
            const visibleTotal = values.reduce((sum, value, index) => sum + (chart.getDataVisibility(index) ? value : 0), 0);
            const centerX = (chartArea.left + chartArea.right) / 2;
            const centerY = (chartArea.top + chartArea.bottom) / 2;
            const sliceColours = chart.data.datasets[0]?.backgroundColor;
            ctx.save();
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillStyle = dark ? '#94a3b8' : '#64748b';
            ctx.font = '600 11px sans-serif';
            ctx.fillText(totalLabel, centerX, centerY - 7);
            ctx.fillStyle = dark ? '#e2e8f0' : '#1e293b';
            ctx.font = '700 17px sans-serif';
            ctx.fillText(visibleTotal.toLocaleString(), centerX, centerY + 15);
            if (visibleTotal > 0) {
                ctx.font = '600 11px sans-serif';
                chart.getDatasetMeta(0).data.forEach((arc, index) => {
                    if (!chart.getDataVisibility(index)) return;
                    const share = values[index] / visibleTotal;
                    if (share < 0.08) return;
                    const { x, y } = (arc as unknown as VisualElement).getCenterPoint();
                    if (x === null || y === null) return;
                    const label = `${Math.round(share * 100)}%`;
                    const sliceColour = Array.isArray(sliceColours) ? sliceColours[index] : sliceColours;
                    const hasHex = typeof sliceColour === 'string' && HEX_COLOUR.test(sliceColour);
                    if (hasHex) {
                        // A solid pill in the slice's own colour clears any diagonal hatch behind
                        // the digits so percentage ink keeps its full contrast.
                        const pillWidth = (ctx.measureText?.(label)?.width ?? label.length * 7) + 6;
                        ctx.fillStyle = sliceColour;
                        drawLabelPill(ctx, x, y, pillWidth, 14, 3);
                    }
                    ctx.fillStyle = hasHex ? readableInk(sliceColour) : '#ffffff';
                    ctx.fillText(label, x, y);
                });
            }
            ctx.restore();
        },
    };
}
