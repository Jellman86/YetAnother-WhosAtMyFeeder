import type { Plugin } from 'chart.js';

type BarProps = { x?: number; y?: number; base?: number; width?: number };
type ArcProps = { x?: number; y?: number; startAngle?: number; endAngle?: number; innerRadius?: number; outerRadius?: number };
type PropsElement<T> = { skip?: boolean; getProps?: (names: readonly string[], final?: boolean) => T };

function createHatchPattern(ctx: CanvasRenderingContext2D, stroke: string): CanvasPattern | null {
    if (typeof document === 'undefined') return null;
    const tile = document.createElement('canvas');
    tile.width = 8;
    tile.height = 8;
    const tctx = tile.getContext('2d');
    if (!tctx) return null;
    tctx.strokeStyle = stroke;
    tctx.lineWidth = 1.5;
    tctx.beginPath();
    tctx.moveTo(-1, 5);
    tctx.lineTo(5, -1);
    tctx.moveTo(3, 9);
    tctx.lineTo(9, 3);
    tctx.stroke();
    return ctx.createPattern(tile, 'repeat');
}

function roundedRectPath(ctx: CanvasRenderingContext2D, x: number, y: number, width: number, height: number, radius: number): void {
    const r = Math.max(0, Math.min(radius, width / 2, height / 2));
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + width - r, y);
    ctx.quadraticCurveTo(x + width, y, x + width, y + r);
    ctx.lineTo(x + width, y + height - r);
    ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
    ctx.lineTo(x + r, y + height);
    ctx.quadraticCurveTo(x, y + height, x, y + height - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
}

/**
 * Layer a subtle diagonal hatch over the Unknown bird bar series using current-frame geometry
 * (`final = false`) clipped to the plot area so hatch never spills outside the bar during
 * animations, while leaving `backgroundColor` and `borderColor` as solid hex strings.
 */
export function unknownBarHatchPlugin(datasetIndex: number, stroke: string): Plugin<'bar' | 'line'> {
    return {
        id: 'leaderboardUnknownBarHatch',
        afterDatasetsDraw(chart) {
            if (datasetIndex < 0 || !chart.isDatasetVisible(datasetIndex)) return;
            const meta = chart.getDatasetMeta(datasetIndex);
            if (!meta?.data?.length) return;
            const pattern = createHatchPattern(chart.ctx, stroke);
            if (!pattern) return;
            const { ctx, chartArea } = chart;
            for (const element of meta.data) {
                const candidate = element as unknown as PropsElement<BarProps>;
                if (candidate.skip) continue;
                const props = candidate.getProps?.(['x', 'y', 'base', 'width'], false);
                const x = props?.x ?? Number.NaN;
                const y = props?.y ?? Number.NaN;
                const base = props?.base ?? Number.NaN;
                const width = props?.width ?? 0;
                const height = Math.abs(base - y);
                if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(base) || width <= 0 || height < 1) continue;
                const left = x - width / 2;
                const top = Math.min(y, base);
                ctx.save();
                if (chartArea) {
                    ctx.beginPath();
                    ctx.rect(chartArea.left, chartArea.top, chartArea.right - chartArea.left, chartArea.bottom - chartArea.top);
                    ctx.clip();
                }
                roundedRectPath(ctx, left, top, width, height, 4);
                ctx.clip();
                ctx.fillStyle = pattern;
                ctx.fillRect(left, top, width, height);
                ctx.restore();
            }
        }
    };
}

/**
 * Layer the same subtle diagonal hatch over the Unknown bird doughnut slice using current-frame
 * arc angles (`final = false`) inset from the slice border so hatch never marks adjacent named
 * slices or transparent plot space during animations.
 */
export function unknownDoughnutHatchPlugin(sliceIndex: number, stroke: string): Plugin<'doughnut'> {
    return {
        id: 'leaderboardUnknownDoughnutHatch',
        afterDatasetsDraw(chart) {
            if (sliceIndex < 0 || !chart.getDataVisibility(sliceIndex)) return;
            const arc = chart.getDatasetMeta(0)?.data?.[sliceIndex];
            if (!arc) return;
            const candidate = arc as unknown as PropsElement<ArcProps>;
            if (candidate.skip) return;
            const props = candidate.getProps?.(
                ['x', 'y', 'startAngle', 'endAngle', 'innerRadius', 'outerRadius'],
                false
            );
            const x = props?.x ?? Number.NaN;
            const y = props?.y ?? Number.NaN;
            const startAngle = props?.startAngle ?? 0;
            const endAngle = props?.endAngle ?? 0;
            const innerRadius = (props?.innerRadius ?? 0) + 1;
            const outerRadius = (props?.outerRadius ?? 0) - 1;
            if (!Number.isFinite(x) || !Number.isFinite(y) || outerRadius <= innerRadius || endAngle - startAngle <= 0.001) return;
            const pattern = createHatchPattern(chart.ctx, stroke);
            if (!pattern) return;
            const { ctx } = chart;
            ctx.save();
            ctx.beginPath();
            ctx.arc(x, y, outerRadius, startAngle, endAngle);
            ctx.arc(x, y, innerRadius, endAngle, startAngle, true);
            ctx.closePath();
            ctx.clip();
            ctx.fillStyle = pattern;
            ctx.fillRect(x - outerRadius, y - outerRadius, outerRadius * 2, outerRadius * 2);
            ctx.restore();
        }
    };
}
