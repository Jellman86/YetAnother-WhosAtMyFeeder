import { fetchSystemDisk } from './system';

/** A filesystem reading: the size of the mount and what of it is still free. */
export interface SystemDiskReading {
    total: number;
    free: number;
}

/** One disk reading a minute covers every surface that shows it. */
export const SYSTEM_DISK_MIN_INTERVAL_MS = 60_000;

let cached: SystemDiskReading | null = null;
let readAt = 0;
let pending: Promise<SystemDiskReading | null> | null = null;
let generation = 0;

/**
 * The disk reading the sidebar meters and System health share: at most one request a minute and one
 * in flight at a time, so an owner with both on screen costs one request rather than two. A failed
 * read keeps the last reading, because a disk sample that did not arrive is not a fault to report.
 */
export function readDisk(minIntervalMs = SYSTEM_DISK_MIN_INTERVAL_MS): Promise<SystemDiskReading | null> {
    if (pending) return pending;
    if (Date.now() - readAt < minIntervalMs) return Promise.resolve(cached);
    readAt = Date.now();
    const token = generation;
    pending = (async () => {
        try {
            const info = await fetchSystemDisk();
            const [total, , free] = info.disk_usage;
            if (token === generation) cached = total > 0 ? { total, free } : null;
        } catch {
            // Keep the last reading; a failed disk sample is not a fault indicator.
        } finally {
            if (token === generation) pending = null;
        }
        return cached;
    })();
    return pending;
}

/** Forget the reading and its throttle, for a surface that stopped being seen. */
export function resetDiskReading(): void {
    generation += 1;
    cached = null;
    readAt = 0;
    pending = null;
}
