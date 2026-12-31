import { beforeEach, describe, expect, it, vi } from 'vitest';

const { apiFetchMock } = vi.hoisted(() => ({
    apiFetchMock: vi.fn()
}));

vi.mock('./core', () => ({
    API_BASE: '/api',
    apiFetch: apiFetchMock,
    handleResponse: vi.fn()
}));

import { exportEbirdCsv, fetchEbirdNearby, fetchEbirdNotable, fetchSpeciesHold, fetchSpeciesInfo, setSpeciesHold } from './species';

it('binds Garden references to the scientific identity rather than a name-only bird search', async () => {
    apiFetchMock.mockReset();
    const controller = new AbortController();
    await fetchSpeciesInfo('Domestic Dog', controller.signal, 'Canis familiaris');
    expect(apiFetchMock).toHaveBeenCalledWith('/api/species/Domestic%20Dog/info?scientific_name=Canis+familiaris', {
        signal: controller.signal, timeoutMs: 15_000, waitForLanguageApart: expect.any(Function)
    });
});

it('reads and saves whether a species is held under the name shown, whatever is in it (#1389)', async () => {
    apiFetchMock.mockReset();
    await fetchSpeciesHold('Finch / Siskin');
    await setSpeciesHold('Finch / Siskin', true);
    expect(apiFetchMock.mock.calls).toEqual([
        ['/api/species/Finch%20%2F%20Siskin/hold-for-review'],
        ['/api/species/Finch%20%2F%20Siskin/hold-for-review', {
            method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: '{"held_for_review":true}'
        }]
    ]);
});

describe('fetchEbirdNearby', () => {
    beforeEach(() => {
        apiFetchMock.mockReset();
    });

    it('sends the eBird code a Notable nearby report carried, beside the names (#1173)', async () => {
        await fetchEbirdNearby('Fox Sparrow (Red)', undefined, 'foxsp1');
        expect(apiFetchMock).toHaveBeenCalledWith('/api/ebird/nearby?species_name=Fox+Sparrow+%28Red%29&species_code=foxsp1');
    });

    it('sends only the names when no code is known', async () => {
        await fetchEbirdNearby('Fox Sparrow', 'Passerella iliaca');
        expect(apiFetchMock).toHaveBeenCalledWith('/api/ebird/nearby?species_name=Fox+Sparrow&scientific_name=Passerella+iliaca');
    });
});

describe('fetchEbirdNotable', () => {
    beforeEach(() => {
        apiFetchMock.mockReset();
    });

    it('sends the radius and day window shown by the detection modal', async () => {
        await fetchEbirdNotable({ distKm: 40, daysBack: 21 });

        expect(apiFetchMock).toHaveBeenCalledWith('/api/ebird/notable?dist_km=40&days_back=21');
    });

    it('keeps the endpoint query-free when no scope override is supplied', async () => {
        await fetchEbirdNotable();

        expect(apiFetchMock).toHaveBeenCalledWith('/api/ebird/notable');
    });
});

describe('exportEbirdCsv', () => {
    beforeEach(() => {
        apiFetchMock.mockReset();
        apiFetchMock.mockResolvedValue({
            ok: true,
            blob: vi.fn().mockResolvedValue(new Blob(['csv']))
        });

        vi.stubGlobal('URL', {
            createObjectURL: vi.fn(() => 'blob:test'),
            revokeObjectURL: vi.fn()
        });
        vi.stubGlobal('window', {
            URL: {
                createObjectURL: vi.fn(() => 'blob:test'),
                revokeObjectURL: vi.fn()
            }
        });
        vi.stubGlobal('document', {
            createElement: vi.fn(() => ({
                href: '',
                download: '',
                click: vi.fn()
            })),
            body: {
                appendChild: vi.fn(),
                removeChild: vi.fn()
            }
        });
    });

    it('requests range-scoped export when from and to dates are provided', async () => {
        await exportEbirdCsv({ from: '2026-03-12', to: '2026-03-14' });

        expect(apiFetchMock).toHaveBeenCalledWith('/api/ebird/export?from=2026-03-12&to=2026-03-14');
    });

    it('requests open-ended export when only from is provided', async () => {
        await exportEbirdCsv({ from: '2026-03-12' });

        expect(apiFetchMock).toHaveBeenCalledWith('/api/ebird/export?from=2026-03-12');
    });

    it('requests open-ended export when only to is provided', async () => {
        await exportEbirdCsv({ to: '2026-03-14' });

        expect(apiFetchMock).toHaveBeenCalledWith('/api/ebird/export?to=2026-03-14');
    });

    it('requests full export when no date is provided', async () => {
        await exportEbirdCsv();

        expect(apiFetchMock).toHaveBeenCalledWith('/api/ebird/export');
    });
});
