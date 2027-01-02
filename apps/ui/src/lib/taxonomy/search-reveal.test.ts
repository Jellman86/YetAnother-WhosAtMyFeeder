import { describe, expect, it } from 'vitest';
import { createSearchRevealController } from './search-reveal';

function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason?: unknown) => void;
    const promise = new Promise<T>((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

describe('createSearchRevealController', () => {
    it('ignores a slower first answer when a second search hit is chosen before it arrives', async () => {
        const controller = createSearchRevealController();
        const first = deferred<string>();
        const second = deferred<string>();
        const signals: AbortSignal[] = [];
        const applied: string[] = [];
        const focused: string[] = [];
        const errors: unknown[] = [];

        const runFirst = controller.reveal({
            load: (signal) => {
                signals.push(signal);
                return first.promise;
            },
            apply: (value) => {
                applied.push(value);
                return true;
            },
            focus: (value) => {
                focused.push(value);
            },
            onError: (error) => errors.push(error)
        });

        const runSecond = controller.reveal({
            load: (signal) => {
                signals.push(signal);
                return second.promise;
            },
            apply: (value) => {
                applied.push(value);
                return true;
            },
            focus: (value) => {
                focused.push(value);
            },
            onError: (error) => errors.push(error)
        });

        expect(signals[0].aborted).toBe(true);
        expect(signals[1].aborted).toBe(false);

        second.resolve('second');
        await runSecond;
        expect(applied).toEqual(['second']);
        expect(focused).toEqual(['second']);

        first.resolve('first');
        await runFirst;
        expect(applied).toEqual(['second']);
        expect(focused).toEqual(['second']);
        expect(errors).toEqual([]);
    });

    it('drops a slow answer and suppresses its error when cleared before it settles', async () => {
        const controller = createSearchRevealController();
        const pending = deferred<string>();
        const failing = deferred<string>();
        const applied: string[] = [];
        const focused: string[] = [];
        const errors: unknown[] = [];

        const runPending = controller.reveal({
            load: () => pending.promise,
            apply: (value) => {
                applied.push(value);
                return true;
            },
            focus: (value) => {
                focused.push(value);
            },
            onError: (error) => errors.push(error)
        });

        controller.cancel();
        pending.resolve('stale');
        await runPending;
        expect(applied).toEqual([]);
        expect(focused).toEqual([]);

        const runFailing = controller.reveal({
            load: () => failing.promise,
            apply: () => true,
            focus: () => {},
            onError: (error) => errors.push(error)
        });

        controller.cancel();
        failing.reject(new Error('network failed late'));
        await runFailing;
        expect(errors).toEqual([]);
    });

    it('does not steal focus when superseded while ancestor branches are still loading', async () => {
        const controller = createSearchRevealController();
        const branchLoad = deferred<void>();
        const focused: string[] = [];

        const runFirst = controller.reveal({
            load: async () => 'first',
            apply: async () => {
                await branchLoad.promise;
                return true;
            },
            focus: (value) => {
                focused.push(value);
            },
            onError: () => {}
        });

        // Wait a microtask so `first` enters `apply`.
        await Promise.resolve();

        const runSecond = controller.reveal({
            load: async () => 'second',
            apply: () => true,
            focus: (value) => {
                focused.push(value);
            },
            onError: () => {}
        });

        await runSecond;
        expect(focused).toEqual(['second']);

        branchLoad.resolve();
        await runFirst;
        expect(focused).toEqual(['second']);
    });

    it('reports errors for a request that is still current', async () => {
        const controller = createSearchRevealController();
        const errors: unknown[] = [];

        await controller.reveal({
            load: async () => {
                throw new Error('offline');
            },
            apply: () => true,
            focus: () => {},
            onError: (error) => errors.push(error)
        });

        expect(errors).toHaveLength(1);
    });
});
