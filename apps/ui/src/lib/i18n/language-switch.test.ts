import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { switchLanguageTogether, type LanguageSwitchSteps } from './language-switch';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

/** A page with requests a test sends and answers by hand, recording each step the switch takes. */
function page() {
    const steps: string[] = [];
    const activity = { onTheirWay: 0, started: 0 };
    const switchSteps: LanguageSwitchSteps = {
        loadWords: async (language) => { steps.push(`words ${language}`); },
        askIn: (language) => { steps.push(`ask ${language}`); },
        show: (language) => { steps.push(`show ${language}`); },
        requestActivity: () => ({ ...activity })
    };
    return {
        steps,
        switchSteps,
        send(): () => void {
            activity.onTheirWay += 1;
            activity.started += 1;
            return () => { activity.onTheirWay -= 1; };
        }
    };
}

it('loads the words, asks in the new language, and shows it once the reads have answered', async () => {
    const feeder = page();
    const switching = switchLanguageTogether('ru', feeder.switchSteps);
    await vi.advanceTimersByTimeAsync(0);
    expect(feeder.steps).toEqual(['words ru', 'ask ru']);

    // The views read again in the new language as soon as it is asked in.
    const answer = feeder.send();
    await vi.advanceTimersByTimeAsync(600);
    expect(feeder.steps).not.toContain('show ru');

    answer();
    await vi.advanceTimersByTimeAsync(300);
    expect(feeder.steps).toEqual(['words ru', 'ask ru', 'show ru']);
    await expect(switching).resolves.toBeUndefined();
});

it('waits for a read that starts just after the language is asked in', async () => {
    const feeder = page();
    void switchLanguageTogether('ru', feeder.switchSteps);
    await vi.advanceTimersByTimeAsync(20);
    const answer = feeder.send();
    await vi.advanceTimersByTimeAsync(400);
    expect(feeder.steps).not.toContain('show ru');

    answer();
    await vi.advanceTimersByTimeAsync(300);
    expect(feeder.steps).toContain('show ru');
});

it('shows the new language within the bound when the reads are slow', async () => {
    const feeder = page();
    const switching = switchLanguageTogether('ru', feeder.switchSteps, { boundMs: 2000 });
    await vi.advanceTimersByTimeAsync(0);
    feeder.send();

    await vi.advanceTimersByTimeAsync(1900);
    expect(feeder.steps).not.toContain('show ru');
    await vi.advanceTimersByTimeAsync(150);
    expect(feeder.steps).toContain('show ru');
    await expect(switching).resolves.toBeUndefined();
});

it('shows the new language at once when nothing needs reading again', async () => {
    const feeder = page();
    void switchLanguageTogether('ru', feeder.switchSteps);
    await vi.advanceTimersByTimeAsync(300);
    expect(feeder.steps).toEqual(['words ru', 'ask ru', 'show ru']);
});

it('keeps the language on screen when its words cannot be loaded', async () => {
    const feeder = page();
    feeder.switchSteps.loadWords = async () => { throw new Error('chunk failed'); };

    const switching = switchLanguageTogether('ru', feeder.switchSteps);

    await expect(switching).rejects.toThrow('chunk failed');
    expect(feeder.steps).toEqual([]);
});
