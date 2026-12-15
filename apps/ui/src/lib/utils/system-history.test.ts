import { describe, expect, it } from 'vitest';
import {
    acceleratorLoad,
    chartSeries,
    cpuLoad,
    formatBytes,
    formatMemberNames,
    formatPercent,
    isolatedMarkers,
    markerFor,
    pointAt,
    seriesSegments,
    sampleTable,
    shareRows,
    timeTicks,
    SERIES_STYLES,
    undrawnAccelerators,
    unreadableAccelerators,
    windowSummary,
    type Accelerator,
    type HistoryPoint,
    type ProcessLoad
} from './system-history';

function point(at: number, cpu: number | null, npu: number | null = null, app: number | null = null): HistoryPoint {
    return {
        at,
        cpu_percent: cpu,
        accelerator_percent: npu,
        app_cpu_percent: app,
        other_cpu_percent: cpu !== null && app !== null ? Math.max(0, cpu - app) : null,
        accelerators: npu === null ? {} : { accel0: npu }
    };
}

function accelerator(overrides: Partial<Accelerator> = {}): Accelerator {
    return { id: 'accel0', kind: 'npu', label: 'NPU', scope: 'device', unreadable: null, ...overrides };
}

function load(role: ProcessLoad['role'], label: string, cpu: number | null, rss: number | null): ProcessLoad {
    return { pid: 1, role, label, detail: null, cpu_percent: cpu, rss_bytes: rss, accelerator: null };
}

describe('system history chart geometry', () => {
    it('places the newest sample at the right edge and scales percent to the height', () => {
        const points = [point(100, 0), point(200, 50), point(300, 100)];
        const [segment] = seriesSegments(points, cpuLoad, 200, 200, 100);
        expect(segment).toBe('0.0,100.0 100.0,50.0 200.0,0.0');
    });

    it('breaks the line where the host could not be measured, rather than drawing zero', () => {
        const points = [point(0, 10), point(5, null), point(10, 30), point(15, 40)];
        const segments = seriesSegments(points, cpuLoad, 15, 150, 100);
        expect(segments).toHaveLength(2);
        expect(segments[0]).toBe('0.0,90.0');
        expect(segments[1]).toBe('100.0,70.0 150.0,60.0');
    });

    it('returns point markers only for isolated measured readings so a first 0% or lone point is visible', () => {
        expect(isolatedMarkers([point(0, null, null)], acceleratorLoad('accel0'), 15, 150, 100)).toEqual([]);
        expect(isolatedMarkers([point(15, 20, 0)], acceleratorLoad('accel0'), 15, 150, 100)).toEqual([
            { x: 150, y: 100 }
        ]);
        // Two consecutive measured points are connected by a polyline and need no isolated dot.
        expect(isolatedMarkers([point(10, 20, 0), point(15, 25, 10)], acceleratorLoad('accel0'), 15, 150, 100)).toEqual([]);
        // A lone reading bounded by nulls gets its own dot.
        expect(
            isolatedMarkers([point(0, 10, null), point(5, 20, 0), point(10, 30, null), point(15, 40, 20)], acceleratorLoad('accel0'), 15, 150, 100)
        ).toEqual([
            { x: 50, y: 100 },
            { x: 150, y: 80 }
        ]);
    });

    it('spaces time ticks across the window and finds the nearest sample to a position', () => {
        const points = [point(1000, 1), point(1300, 2), point(1600, 3)];
        const ticks = timeTicks(points, 600, 3, 600);
        expect(ticks).toEqual([
            { at: 1000, x: 0 },
            { at: 1300, x: 300 },
            { at: 1600, x: 600 }
        ]);
        expect(pointAt(points, 320, 600, 600)?.index).toBe(1);
        expect(pointAt([], 10, 600)).toBeNull();
    });

    it('summarises the window as an average and a dated peak', () => {
        const points = [point(10, 10), point(20, 70), point(30, null), point(40, 40)];
        expect(windowSummary(points, cpuLoad)).toEqual({ average: 40, peak: 70, peakAt: 20 });
        expect(windowSummary(points, acceleratorLoad('accel0'))).toBeNull();
    });
});

describe('who is using the host', () => {
    it("groups this app's processes by what they are, then the rest of the host, then idle", () => {
        const rows = shareRows({
            points: [point(1, 40, 0, 30.5)],
            processes: [
                load('main', 'YA-WAMF', 3, 1000),
                load('video_worker', 'video-0', 25.5, 400),
                load('live_worker', 'live-0', 2, 300),
                load('live_worker', 'live-1', null, 300)
            ]
        });
        expect(rows.map((row) => row.role)).toEqual(['main', 'live_worker', 'video_worker', 'other_host', 'idle']);
        const live = rows.find((row) => row.role === 'live_worker');
        expect(live).toEqual({
            role: 'live_worker',
            members: ['live-0', 'live-1'],
            cpuPercent: 2,
            rssBytes: 600,
            acceleratorLabels: []
        });
        expect(rows.find((row) => row.role === 'other_host')?.cpuPercent).toBe(9.5);
        expect(rows.find((row) => row.role === 'idle')?.cpuPercent).toBe(60);
    });

    it('shows the actual accelerator runtime reported by a worker pool', () => {
        const worker = load('video_worker', 'video-0', 4, 400);
        worker.accelerator = { kind: 'npu', label: 'NPU' };
        const rows = shareRows({ points: [], processes: [worker] });
        expect(rows[0].acceleratorLabels).toEqual(['NPU']);
    });

    it('leaves out roles this app has no process for and never invents a remainder', () => {
        expect(shareRows({ points: [], processes: [load('main', 'YA-WAMF', 1, 1)] }).map((row) => row.role)).toEqual([
            'main'
        ]);
    });

    it('formats bytes and percentages, and says nothing for an unmeasured value', () => {
        expect(formatBytes(1_358_540_800)).toBe('1.27\u00a0GB');
        expect(formatBytes(62 * 1024 * 1024)).toBe('62\u00a0MB');
        expect(formatBytes(1_358_540_800, 'de')).toBe('1,27\u00a0GB');
        expect(formatBytes(null)).toBeNull();
        expect(formatPercent(16.3)).toBe('16.3%');
        expect(formatPercent(undefined)).toBeNull();
    });

    it('collapses repeated member process names with counts in first-seen order (#1253)', () => {
        expect(formatMemberNames(['crop worker', 'crop worker', 'crop worker'])).toBe('crop worker \u00d73');
        expect(formatMemberNames(['crop worker', 'garden motion worker', 'crop worker'])).toBe(
            'crop worker \u00d72, garden motion worker'
        );
        expect(formatMemberNames(['live-0', 'live-1'])).toBe('live-0, live-1');
        expect(formatMemberNames(['python3.13'])).toBe('python3.13');
        expect(formatMemberNames([])).toBe('');
    });
});

describe('the lines the panel draws', () => {
    it('draws the host CPU, then one line per readable accelerator', () => {
        const points = [point(10, 40, 12)];
        const series = chartSeries(
            { points, accelerators: [accelerator(), accelerator({ id: 'gpu-0', kind: 'gpu', label: 'Intel GPU', scope: 'app' })] },
            'CPU, whole host'
        );

        expect(series.map((line) => line.id)).toEqual(['cpu', 'accel0', 'gpu-0']);
        expect(series[0].scope).toBe('host');
        expect(series[1].latest).toBe(12);
        expect(series[2].scope).toBe('app');
        // Two lines never depend on colour alone to be told apart.
        expect(new Set(series.map((line) => line.dash)).size).toBe(series.length);
    });

    it('gives every line its own fixed colour, and never the accent or a status tone', () => {
        const series = chartSeries(
            {
                points: [point(10, 40, 12)],
                accelerators: [
                    accelerator(),
                    accelerator({ id: 'gpu-0', kind: 'gpu', label: 'Intel GPU', scope: 'app' }),
                    accelerator({ id: 'gpu-1', kind: 'gpu', label: 'Intel GPU 2', scope: 'app' })
                ]
            },
            'CPU'
        );

        expect(series.map((line) => line.colour)).toEqual(['series-1', 'series-2', 'series-3', 'series-4']);
        for (const part of ['colour', 'stroke', 'fill', 'marker', 'dash'] as const) {
            expect(new Set(series.map((line) => line[part])).size, part).toBe(series.length);
        }
        const classes = series.flatMap((line) => [line.stroke, line.fill, line.marker]);
        for (const name of classes) {
            // A series token only: the theme's accent would clash with one line in one theme, and a
            // status colour would claim a state (amber needs a person, green is healthy, rose failed).
            expect(name).toMatch(/^(?:stroke|bg|text)-series-[1-4]$/);
            expect(name).not.toMatch(/accent|brand|status|success|attention|danger|amber|green|emerald|red|rose|blue|teal/);
        }
    });

    it('keeps the colours whatever the order of the devices, the sidebar\'s accelerator first', () => {
        const npu = accelerator();
        const gpu = accelerator({ id: 'gpu-0', kind: 'gpu', label: 'Intel GPU', scope: 'app' });
        const series = chartSeries({ points: [], accelerators: [gpu, npu] }, 'CPU');

        // The server shows a whole-device counter in the sidebar before an app-scoped one, so the NPU
        // wears the second colour here too.
        expect(series.map((line) => [line.id, line.colour])).toEqual([
            ['cpu', 'series-1'],
            ['accel0', 'series-2'],
            ['gpu-0', 'series-3']
        ]);
    });

    it('never swaps two lines\' colours when one device misses a reading', () => {
        const first = accelerator({ id: 'card0', kind: 'gpu', label: 'GPU', scope: 'app' });
        const second = accelerator({ id: 'card1', kind: 'gpu', label: 'GPU', scope: 'app' });
        const colours = (latest: Record<string, number | null>) =>
            chartSeries({ points: [{ ...point(0, 10), accelerators: latest }], accelerators: [first, second] }, 'CPU')
                .map((line) => [line.id, line.colour]);

        const bothRead = colours({ card0: 40, card1: 20 });
        expect(colours({ card0: null, card1: 20 })).toEqual(bothRead);
        expect(bothRead).toEqual([['cpu', 'series-1'], ['card0', 'series-2'], ['card1', 'series-3']]);
    });

    it('draws at most three accelerators rather than recycling a colour, and names the rest', () => {
        const devices = ['a', 'b', 'c', 'd'].map((id) => accelerator({ id, label: `GPU ${id}`, kind: 'gpu', scope: 'app' }));
        const history = { points: [], accelerators: devices };

        expect(chartSeries(history, 'CPU')).toHaveLength(SERIES_STYLES.length);
        expect(undrawnAccelerators(history).map((device) => device.id)).toEqual(['d']);
        expect(undrawnAccelerators({ points: [], accelerators: devices.slice(0, 3) })).toEqual([]);
    });

    it('gives no line to a device whose counter cannot be read, and names it instead', () => {
        const history = {
            points: [point(10, 40)],
            accelerators: [accelerator({ id: 'nvidia-0', kind: 'gpu' as const, label: 'NVIDIA GPU', unreadable: 'nvidia_no_counter' })]
        };

        expect(chartSeries(history, 'CPU').map((line) => line.id)).toEqual(['cpu']);
        expect(unreadableAccelerators(history).map((device) => device.label)).toEqual(['NVIDIA GPU']);
    });

    it('puts a marker on the inspected sample, and none where the series has no value', () => {
        const points = [point(0, 10, null), point(10, 50, 20)];
        expect(markerFor(points, 1, cpuLoad, 10, 100, 100)).toEqual({ x: 100, y: 50 });
        expect(markerFor(points, 0, acceleratorLoad('accel0'), 10, 100, 100)).toBeNull();
        expect(markerFor(points, 7, cpuLoad, 10, 100, 100)).toBeNull();
    });
});

describe('the chart as a table of samples', () => {
    const series = chartSeries({ points: [], accelerators: [accelerator()] }, 'CPU');
    const timeOf = (at: number) => `t${at}`;

    it('lists each sample once, at its own time, and invents none for the axis ticks', () => {
        // Right after start-up there is one sample; the axis still names four times across 30 minutes.
        const rows = sampleTable([point(1000, 12.5, 3)], series, timeOf, 'Not measured');
        expect(rows).toEqual([['t1000', '12.5%', '3.0%']]);
    });

    it('keeps every sample, so a peak between two axis ticks is in the table', () => {
        const points = [point(0, 10, 1), point(5, 97, 1), point(10, 11, 1)];
        const rows = sampleTable(points, series, timeOf, 'Not measured');
        expect(rows.map((row) => row[0])).toEqual(['t0', 't5', 't10']);
        expect(rows[1][1]).toBe('97.0%');
    });

    it('says a missing reading in words rather than as a number or a blank', () => {
        const rows = sampleTable([point(0, null, null), point(5, 20, null)], series, timeOf, 'Not measured');
        expect(rows).toEqual([
            ['t0', 'Not measured', 'Not measured'],
            ['t5', '20.0%', 'Not measured']
        ]);
    });

    it('is empty when nothing has been sampled', () => {
        expect(sampleTable([], series, timeOf, 'Not measured')).toEqual([]);
    });
});
