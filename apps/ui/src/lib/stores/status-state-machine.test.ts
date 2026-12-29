import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchSystemStatus } from '../api/status';
import type { SystemStatus } from '../api/status';
import { READ_RETRY_MS, createRetryingReader } from '../app/retrying-reader';
import type { PollDocument } from '../app/visible-poll';
import { STATUS_STALE_AFTER_MS, SystemStatusStore } from './system_status.svelte';
import { fetchDiagnosticsHealth } from '../api/diagnostics';
import { HealthReading } from '../health/health-reading.svelte';

/**
 * Random sequences of what the status store and the retrying reader live through, checked after
 * every step against the rules they promise. A failing seed is printed; rerun it to replay.
 */

function rng(seed: number): () => number {
    let state = seed >>> 0;
    return () => {
        state = (state + 0x6d2b79f5) >>> 0;
        let t = state;
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

const visibleTab: PollDocument = { hidden: false, addEventListener: () => undefined, removeEventListener: () => undefined };

function snapshot(revision: number): SystemStatus {
    return {
        revision, generated_at: 't', startup_instance_id: 'machine', version: 'v',
        overall: { state: 'ok', cause: 'ok', subsystem: null }, subsystems: [],
        jobs_summary: { running: 0, queued: 0, progress: null },
        jobs: { captured_at: 't', items: [], lanes: [] },
        analysis: { pending: 0, active: 0, circuit_open: false },
        model: { state: 'ok', cause: 'ready', revision: 'm' },
        connections: { mqtt: { state: 'connected', server: 'm', port: 1 }, frigate: { state: 'reachable', url: 'f' }, generated_at: 't' },
        diagnostics_revision: 0, incident_revision: 'i', health_revision: 'h'
    };
}

/** A read the test can answer; `settle` says whether a body was actually delivered. */
interface Pending { settle: (ok: boolean) => boolean; old: boolean }

// A fixed starting instant, so every run of a seed sees the same timestamps.
const START = new Date('2026-11-16T12:00:00Z');

beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(START);
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
});

describe('the status store, under random sequences', () => {
    it('is stale exactly when no snapshot was accepted for the threshold, reads one at a time, and is still after clear', async () => {
        for (let seed = 1; seed <= 60; seed += 1) {
            const random = rng(seed);
            let revision = 0;
            let inFlight = 0;
            let pending: Pending | null = null;
            // Recorded, not thrown: the store catches whatever its read throws.
            const violations: string[] = [];
            // The network as fetch behaves: headers at once, then a body that stays open until the test
            // settles it, and that errors only when the request itself is aborted. Reads go through the
            // real API client, so a cancel or timeout that stops short of the body shows up here.
            const network = vi.fn((_url: RequestInfo | URL, init?: RequestInit) => {
                const signal = init?.signal ?? new AbortController().signal;
                inFlight += 1;
                if (inFlight > 1) violations.push(`seed ${seed}: two reads in flight`);
                let finished = false;
                const finish = (): void => {
                    if (finished) return;
                    finished = true;
                    inFlight -= 1;
                };
                const body = new ReadableStream<Uint8Array>({
                    start(controller) {
                        signal.addEventListener('abort', () => {
                            finish();
                            controller.error(new DOMException('The operation was aborted.', 'AbortError'));
                        });
                        pending = {
                            old: false,
                            settle: (ok) => {
                                // A read already timed out or cancelled has nothing left to deliver.
                                if (finished) return false;
                                finish();
                                if (ok) {
                                    controller.enqueue(new TextEncoder().encode(JSON.stringify(snapshot(++revision))));
                                    controller.close();
                                } else {
                                    controller.error(new TypeError('network error'));
                                }
                                return ok;
                            }
                        };
                    }
                });
                return Promise.resolve(new Response(body, { status: 200, headers: { 'Content-Type': 'application/json' } }));
            });
            vi.stubGlobal('fetch', network);
            const fetch = (signal: AbortSignal) => fetchSystemStatus(signal);
            const store = new SystemStatusStore({ fetch, tab: visibleTab });
            let freshSince = Date.now();
            store.start();

            for (let step = 0; step < 80; step += 1) {
                const action = Math.floor(random() * 7);
                const current = pending as Pending | null;
                if (action === 0) store.setStreamLive(true);
                else if (action === 1) store.setStreamLive(false);
                else if (action === 2) {
                    store.ingest(snapshot(++revision));
                    freshSince = Date.now();
                } else if (action === 3 && current) {
                    pending = null;
                    const before = store.snapshot;
                    const delivered = current.settle(true);
                    await vi.advanceTimersByTimeAsync(0);
                    if (current.old) expect(store.snapshot, `seed ${seed}: a read from before clear changes nothing`).toBe(before);
                    else if (delivered) freshSince = Date.now();
                } else if (action === 4 && current) {
                    pending = null;
                    current.settle(false);
                    await vi.advanceTimersByTimeAsync(0);
                } else if (action === 5) {
                    // An access change: everything read for the old session is dropped, then following restarts.
                    if (current) current.old = true;
                    store.clear();
                    expect(store.snapshot).toBeNull();
                    expect(store.stale).toBe(false);
                    store.start();
                    freshSince = Date.now();
                } else {
                    const before = Date.now();
                    await vi.advanceTimersByTimeAsync(Math.floor(random() * 40_000) + 1);
                    // A read the deadline started during the wait, answered at once, counts from its answer.
                    if (pending && Date.now() - before > 0 && random() < 0.3) {
                        const answered = pending as Pending;
                        pending = null;
                        const delivered = answered.settle(true);
                        await vi.advanceTimersByTimeAsync(0);
                        if (!answered.old && delivered) freshSince = Date.now();
                    }
                }
                expect(store.stale, `seed ${seed} step ${step}`).toBe(Date.now() - freshSince >= STATUS_STALE_AFTER_MS);
                expect(violations, `seed ${seed} step ${step}`).toEqual([]);
            }
            store.clear();
            const stray = pending as Pending | null;
            if (stray) stray.settle(true);
            await vi.advanceTimersByTimeAsync(STATUS_STALE_AFTER_MS * 3);
            expect(store.snapshot, `seed ${seed}: nothing updates after clear`).toBeNull();
            expect(store.stale).toBe(false);
        }
    });

    it('goes stale on reconnects that never bring a snapshot, and reads again', async () => {
        const fetch = vi.fn(async () => { throw new Error('HTTP 502'); });
        const store = new SystemStatusStore({ fetch, tab: visibleTab });
        store.start();
        for (let cycle = 0; cycle < 10; cycle += 1) {
            store.setStreamLive(true);
            await vi.advanceTimersByTimeAsync(20_000);
            store.setStreamLive(false);
            await vi.advanceTimersByTimeAsync(1_000);
        }
        expect(store.stale).toBe(true);
        expect(fetch.mock.calls.length).toBeGreaterThan(1);
        store.clear();
    });
});

describe('the retrying reader, driving Health\'s live reads under random sequences', () => {
    it('reads one at a time, never sooner than the backoff after a failure or a stall, and nothing from before a cancel', async () => {
        const WORKSPACE_TIMEOUT_MS = 15_000;
        for (let seed = 1; seed <= 60; seed += 1) {
            const random = rng(seed * 7919);
            let inFlight = 0;
            let wanted = true;
            let failures = 0;
            let earliestNext = 0;
            let generation = 0;
            let requestedSinceCancel = true;
            let pending: Pending | null = null;
            let openSince: number | null = null;
            // Recorded, not thrown: the reader catches whatever its read throws.
            const violations: string[] = [];
            const failed = (mine: number): void => {
                if (mine !== generation || !wanted) return;
                earliestNext = Date.now() + READ_RETRY_MS[Math.min(failures, READ_RETRY_MS.length - 1)];
                failures += 1;
            };
            // The network as fetch behaves: headers at once, a body that stays open until the test
            // answers it or the request is aborted (by the 15 s timeout, or by a cancel).
            vi.stubGlobal('fetch', vi.fn((_url: RequestInfo | URL, init?: RequestInit) => {
                const now = Date.now();
                const mine = generation;
                const signal = init?.signal ?? new AbortController().signal;
                inFlight += 1;
                if (inFlight > 1) violations.push(`two reads in flight at ${now}`);
                if (now < earliestNext) violations.push(`read at ${now}, before the retry deadline ${earliestNext}`);
                if (!requestedSinceCancel) violations.push(`read at ${now} after a cancel, without a request`);
                openSince = now;
                let finished = false;
                const finish = (): boolean => {
                    if (finished) return false;
                    finished = true;
                    inFlight -= 1;
                    openSince = null;
                    return true;
                };
                const body = new ReadableStream<Uint8Array>({
                    start(controller) {
                        signal.addEventListener('abort', () => {
                            if (finish()) failed(mine);
                            controller.error(new DOMException('The operation was aborted.', 'AbortError'));
                        });
                        pending = {
                            old: false,
                            settle: (ok) => {
                                if (!finish()) return false;
                                if (ok) {
                                    if (mine === generation) {
                                        failures = 0;
                                        earliestNext = 0;
                                    }
                                    controller.enqueue(new TextEncoder().encode(JSON.stringify({ generated_at: 't', health: { status: 'ok' }, connections: {}, measured_problems: [] })));
                                    controller.close();
                                } else {
                                    failed(mine);
                                    controller.error(new TypeError('network error'));
                                }
                                return ok;
                            }
                        };
                    }
                });
                return Promise.resolve(new Response(body, { status: 200, headers: { 'Content-Type': 'application/json' } }));
            }));
            const store = new HealthReading((signal) => fetchDiagnosticsHealth(signal));
            const reader = createRetryingReader({ read: (signal) => store.refresh(signal), active: () => wanted });

            for (let step = 0; step < 80; step += 1) {
                const action = Math.floor(random() * 7);
                const current = pending as Pending | null;
                if (action === 0 || action === 1) {
                    // A new revision, or the first status after sign-in.
                    requestedSinceCancel = true;
                    reader.request();
                    await vi.advanceTimersByTimeAsync(0);
                } else if (action === 2 && current) {
                    current.settle(random() < 0.5);
                    pending = null;
                    await vi.advanceTimersByTimeAsync(0);
                } else if (action === 3) {
                    // The page closes, or access changes: the reader and the reading both let go.
                    generation += 1;
                    failures = 0;
                    earliestNext = 0;
                    requestedSinceCancel = false;
                    reader.cancel();
                    store.stop();
                    pending = null;
                    await vi.advanceTimersByTimeAsync(0);
                } else if (action === 4) {
                    wanted = random() < 0.8;
                } else if (action === 5) {
                    // A body that never comes: only the timeout can end the read.
                    await vi.advanceTimersByTimeAsync(WORKSPACE_TIMEOUT_MS + 1);
                } else {
                    await vi.advanceTimersByTimeAsync(Math.floor(random() * 20_000) + 1);
                }
                // A body that stalls is ended by the read's own timeout, never left holding the reader.
                if (openSince !== null && Date.now() - openSince > WORKSPACE_TIMEOUT_MS) {
                    violations.push(`a read open since ${openSince} outlived its ${WORKSPACE_TIMEOUT_MS} ms timeout`);
                }
                expect(violations, `seed ${seed} step ${step}`).toEqual([]);
            }
            reader.cancel();
            store.stop();
            await vi.advanceTimersByTimeAsync(0);
            expect(inFlight, `seed ${seed}: nothing left open after a cancel`).toBe(0);
        }
    });
});
