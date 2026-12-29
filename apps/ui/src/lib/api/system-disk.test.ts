import { beforeEach, describe, expect, it, vi } from 'vitest';

const { fetchSystemDisk } = vi.hoisted(() => ({ fetchSystemDisk: vi.fn() }));

vi.mock('./system', () => ({ fetchSystemDisk }));

import { readDisk, resetDiskReading, SYSTEM_DISK_MIN_INTERVAL_MS } from './system-disk';

describe('the shared disk reading', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-12-10T12:00:00Z'));
        fetchSystemDisk.mockReset();
        resetDiskReading();
    });

    it('asks once a minute and hands the same reading to every surface on screen', async () => {
        fetchSystemDisk.mockResolvedValue({ disk_usage: [100, 20, 60] });

        const [sidebar, health] = await Promise.all([readDisk(), readDisk()]);
        expect(sidebar).toEqual({ total: 100, free: 60 });
        expect(health).toEqual(sidebar);
        expect(fetchSystemDisk).toHaveBeenCalledTimes(1);

        // Still inside the minute: the cached reading, no second request.
        await readDisk();
        expect(fetchSystemDisk).toHaveBeenCalledTimes(1);

        vi.setSystemTime(Date.now() + SYSTEM_DISK_MIN_INTERVAL_MS);
        await readDisk();
        expect(fetchSystemDisk).toHaveBeenCalledTimes(2);
    });

    it('keeps the last reading when a later read fails', async () => {
        fetchSystemDisk.mockResolvedValueOnce({ disk_usage: [100, 20, 60] });
        await readDisk();

        vi.setSystemTime(Date.now() + SYSTEM_DISK_MIN_INTERVAL_MS);
        fetchSystemDisk.mockRejectedValueOnce(new Error('timeout'));
        expect(await readDisk()).toEqual({ total: 100, free: 60 });
    });

    it('treats a filesystem it cannot measure as no reading', async () => {
        fetchSystemDisk.mockResolvedValue({ disk_usage: [0, 0, 0] });
        expect(await readDisk()).toBeNull();
    });

    it('forgets the reading and the throttle when the surface stops being seen', async () => {
        fetchSystemDisk.mockResolvedValue({ disk_usage: [100, 20, 60] });
        await readDisk();

        resetDiskReading();
        await readDisk();
        expect(fetchSystemDisk).toHaveBeenCalledTimes(2);
    });
});
