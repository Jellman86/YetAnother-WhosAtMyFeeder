import { describe, expect, it } from 'vitest';
import speciesSource from './Species.svelte?raw';

describe('Species request lifecycle', () => {
    it('aborts superseded leaderboard loads and ignores stale results', () => {
        expect(speciesSource).toContain('leaderboardAbortController?.abort();');
        expect(speciesSource).toContain('const loadGeneration = ++leaderboardLoadGeneration;');
        expect(speciesSource).toContain('const superseded = () => loadGeneration !== leaderboardLoadGeneration || controller.signal.aborted;');
        expect(speciesSource.match(/if \(superseded\(\)\) return;/g)?.length ?? 0).toBeGreaterThanOrEqual(2);
        expect(speciesSource).toContain('signal: controller.signal');
    });

    it('cancels in-flight wall and portrait requests immediately when the selected span or custom range changes (#1299, #1305)', () => {
        expect(speciesSource).toContain('let portraitsRequestGeneration = 0;');
        expect(speciesSource).toContain('let wallRequestGeneration = 0;');
        expect(speciesSource.match(/const selectedSpan = span;/g)?.length ?? 0).toBeGreaterThanOrEqual(2);
        expect(speciesSource.match(/const selectedKey = selectedPeriodKey;/g)?.length ?? 0).toBeGreaterThanOrEqual(2);
        expect(speciesSource).toContain('if (requestedSpan !== selectedSpan || requestedKey !== selectedKey) return;');
        expect(speciesSource).toContain("if (requestedSpan === null || requestedSpan !== selectedSpan || requestedKey !== selectedKey || (requestedSpan !== 'all' && range === null))");
        expect(speciesSource).toContain('controller.signal.aborted || requestGeneration !== portraitsRequestGeneration || span !== requestedSpan || selectedPeriodKey !== requestedKey');
        expect(speciesSource).toContain('!controller.signal.aborted && requestGeneration === wallRequestGeneration && span === requestedSpan && selectedPeriodKey === requestedKey');
    });

    // Enrichment fan-out is limited to three at a time at the API client (fanout-is-bounded.test.ts).
    it('reads enrichment through the bounded client and bounds the in-memory species cache', () => {
        expect(speciesSource).toContain('await fetchSpeciesInfo(speciesName, speciesInfoAbortController.signal);');
        expect(speciesSource).toContain('const MAX_SPECIES_INFO_CACHE_ENTRIES = 100;');
        expect(speciesSource).toContain('prunePictureCache(');
    });
});
