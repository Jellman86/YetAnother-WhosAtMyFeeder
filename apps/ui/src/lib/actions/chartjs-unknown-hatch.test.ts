import { describe, expect, it, vi } from 'vitest';
import { unknownBarHatchPlugin, unknownDoughnutHatchPlugin } from './chartjs-unknown-hatch';

function mockCanvasContext() {
    const calls: Array<{ op: string; args: unknown[] }> = [];
    const pattern = { __pattern: true } as unknown as CanvasPattern;
    const ctx = {
        fillStyle: '' as string | CanvasPattern,
        strokeStyle: '',
        lineWidth: 0,
        save: () => calls.push({ op: 'save', args: [] }),
        restore: () => calls.push({ op: 'restore', args: [] }),
        beginPath: () => calls.push({ op: 'beginPath', args: [] }),
        closePath: () => calls.push({ op: 'closePath', args: [] }),
        moveTo: (...args: unknown[]) => calls.push({ op: 'moveTo', args }),
        lineTo: (...args: unknown[]) => calls.push({ op: 'lineTo', args }),
        quadraticCurveTo: (...args: unknown[]) => calls.push({ op: 'quadraticCurveTo', args }),
        arc: (...args: unknown[]) => calls.push({ op: 'arc', args }),
        rect: (...args: unknown[]) => calls.push({ op: 'rect', args }),
        clip: () => calls.push({ op: 'clip', args: [] }),
        stroke: () => calls.push({ op: 'stroke', args: [] }),
        fillRect: (...args: unknown[]) => calls.push({ op: 'fillRect', args }),
        createPattern: () => pattern,
    };
    return { ctx, calls };
}

function stubOffscreenTile() {
    const tileCtx = { strokeStyle: '', lineWidth: 0, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {} };
    const originalDocument = globalThis.document;
    vi.stubGlobal('document', {
        createElement: () => ({ width: 0, height: 0, getContext: () => tileCtx }),
    });
    return () => vi.stubGlobal('document', originalDocument);
}

describe('unknownBarHatchPlugin', () => {
    it('reads current-frame geometry (final=false) and never paints into destination coordinates while animating', () => {
        const restoreDoc = stubOffscreenTile();
        try {
            const { ctx, calls } = mockCanvasContext();
            const getPropsCalls: boolean[] = [];
            const bar = {
                getProps(_names: readonly string[], final = false) {
                    getPropsCalls.push(final);
                    // Mid-animation: bar is currently 20px tall (y=180..200), destination is 100px tall (y=100..200).
                    return final
                        ? { x: 50, y: 100, base: 200, width: 20 }
                        : { x: 50, y: 180, base: 200, width: 20 };
                },
            };
            const chart = {
                ctx,
                chartArea: { left: 10, right: 300, top: 10, bottom: 200 },
                isDatasetVisible: () => true,
                getDatasetMeta: () => ({ data: [bar] }),
            };

            const plugin = unknownBarHatchPlugin(0, 'rgba(0,0,0,0.3)');
            plugin.afterDatasetsDraw?.(chart as never, {} as never, {} as never, {} as never);

            expect(getPropsCalls).toEqual([false]);
            const fillRect = calls.find((call) => call.op === 'fillRect');
            expect(fillRect?.args).toEqual([40, 180, 20, 20]);
            expect(calls.some((call) => call.op === 'rect' && JSON.stringify(call.args) === JSON.stringify([10, 10, 290, 190]))).toBe(true);
        } finally {
            restoreDoc();
        }
    });
});

describe('unknownDoughnutHatchPlugin', () => {
    it('reads current-frame arc angles (final=false) so hatch never spills onto named slices during animation', () => {
        const restoreDoc = stubOffscreenTile();
        try {
            const { ctx, calls } = mockCanvasContext();
            const getPropsCalls: boolean[] = [];
            const arc = {
                getProps(_names: readonly string[], final = false) {
                    getPropsCalls.push(final);
                    // Mid-animation: current sweep is 0.2..0.6 rad; final sweep is 0.2..1.8 rad (which currently holds a named slice).
                    return final
                        ? { x: 100, y: 100, startAngle: 0.2, endAngle: 1.8, innerRadius: 50, outerRadius: 90 }
                        : { x: 100, y: 100, startAngle: 0.2, endAngle: 0.6, innerRadius: 50, outerRadius: 90 };
                },
            };
            const chart = {
                ctx,
                getDataVisibility: () => true,
                getDatasetMeta: () => ({ data: [arc] }),
            };

            const plugin = unknownDoughnutHatchPlugin(0, 'rgba(0,0,0,0.3)');
            plugin.afterDatasetsDraw?.(chart as never, {} as never, {} as never, {} as never);

            expect(getPropsCalls).toEqual([false]);
            const arcs = calls.filter((call) => call.op === 'arc');
            expect(arcs).toHaveLength(2);
            expect(arcs[0].args[3]).toBe(0.2);
            expect(arcs[0].args[4]).toBe(0.6);
        } finally {
            restoreDoc();
        }
    });
});
