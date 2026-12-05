/**
 * Feeder refills on the Leaderboard's timeline (#946): where each one is drawn, how long ago the
 * last one was, and which camera the dialog starts on. Which refills exist is always the server's
 * answer; nothing here adds to or takes from it.
 */

type Timed = { refilled_at: string };

function instantMicros(value: string): bigint | null {
    const millis = Date.parse(value);
    if (!Number.isFinite(millis)) return null;
    // The API preserves up to six fractional digits, but Date.parse keeps only three.
    const tail = value.match(/:\d{2}\.\d{3}(\d{1,3})(?:Z|[+-]\d{2}:\d{2})$/)?.[1] ?? '';
    return BigInt(millis) * 1000n + BigInt(tail.padEnd(3, '0'));
}

function compareRefillTimes(a: Timed, b: Timed): number {
    return Number((instantMicros(a.refilled_at) ?? 0n) - (instantMicros(b.refilled_at) ?? 0n));
}

export type RefillMarker<T extends Timed> = {
    /** The bucket the refill falls in, as the chart's index. */
    index: number;
    /** How far across that bucket it falls, from 0 at its start towards 1 at its end. */
    fraction: number;
    refill: T;
};

/**
 * Each refill inside the window, on the bucket it falls in. A bucket runs to the next one's start,
 * and the last to `lastBucketEnd`, its own end in the calendar (see `nextBucketStart`), because the
 * chart draws it whole even while it is still filling. A refill outside the window, or with a time
 * that cannot be read, is not drawn.
 */
export function placeRefills<T extends Timed>(
    bucketStarts: readonly string[],
    windowStart: string,
    windowEnd: string,
    lastBucketEnd: string,
    refills: readonly T[]
): RefillMarker<T>[] {
    const starts = bucketStarts.map(instantMicros);
    const opens = instantMicros(windowStart);
    const closes = instantMicros(windowEnd);
    const lastEnd = instantMicros(lastBucketEnd);
    if (!starts.length || !starts.every((start) => start !== null) || opens === null || closes === null || lastEnd === null) {
        return [];
    }
    const markers: RefillMarker<T>[] = [];
    for (const refill of refills) {
        const at = instantMicros(refill.refilled_at);
        if (at === null || at < opens || at > closes || at < starts[0]) continue;
        let index = 0;
        while (index + 1 < starts.length && starts[index + 1] <= at) index += 1;
        const end = index + 1 < starts.length ? starts[index + 1] : lastEnd;
        const length = end - starts[index];
        const fraction = length > 0n ? Math.min(Math.max(Number(at - starts[index]) / Number(length), 0), 0.999) : 0;
        markers.push({ index, fraction, refill });
    }
    return markers.sort((a, b) => compareRefillTimes(a.refill, b.refill));
}

/** The refills of each bucket, in time order, for the chart's table. */
export function refillsPerBucket<T extends Timed>(markers: readonly RefillMarker<T>[], bucketCount: number): T[][] {
    const buckets: T[][] = Array.from({ length: bucketCount }, () => []);
    for (const marker of markers) buckets[marker.index]?.push(marker.refill);
    return buckets;
}

export type TimelineBucket = 'hour' | 'halfday' | 'day' | 'month';

/** The wall-clock reading of an instant in a zone, as if that reading were UTC. */
function wallClock(instant: number, formatter: Intl.DateTimeFormat): number {
    const parts = Object.fromEntries(
        formatter.formatToParts(new Date(instant)).map((part) => [part.type, Number(part.value)])
    );
    return Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
}

/**
 * When the bucket that starts at `start` ends, in the calendar of the zone the server bucketed in
 * (the browser's, which every request names): an hour later, twelve local hours later, the next
 * local midnight (23 or 25 hours on when the clocks change) or the first of the next month.
 */
export function nextBucketStart(start: string, bucket: TimelineBucket, timeZone: string): number | null {
    const instant = Date.parse(start);
    if (!Number.isFinite(instant)) return null;
    if (bucket === 'hour') return instant + 3_600_000;
    const formatter = new Intl.DateTimeFormat('en-GB', {
        timeZone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit'
    });
    const wall = new Date(wallClock(instant, formatter));
    if (bucket === 'halfday') {
        wall.setUTCHours(wall.getUTCHours() + 12);
    } else {
        // A skipped midnight can come back from the server as 01:00 local.
        wall.setUTCHours(0, 0, 0, 0);
        if (bucket === 'day') wall.setUTCDate(wall.getUTCDate() + 1);
        else wall.setUTCMonth(wall.getUTCMonth() + 1);
    }

    const target = wall.getTime();
    const day = 86_400_000;
    const before = target - day;
    const after = target + day;
    const withEarlierOffset = target + before - wallClock(before, formatter);
    const withLaterOffset = target + after - wallClock(after, formatter);
    // The server's ZoneInfo default uses the earlier offset for gaps and repeated midnights.
    if (withEarlierOffset === withLaterOffset || wallClock(withEarlierOffset, formatter) === target) {
        return withEarlierOffset;
    }
    return wallClock(withLaterOffset, formatter) === target ? withLaterOffset : withEarlierOffset;
}

export type RefillAge = { unit: 'minutes' | 'hours' | 'days'; count: number };

/** How long ago a refill was, in the largest whole unit; a moment ahead of this clock is now. */
export function refillAge(refilledAt: string, now: number): RefillAge | null {
    const at = Date.parse(refilledAt);
    if (!Number.isFinite(at)) return null;
    const minutes = Math.max(0, Math.floor((now - at) / 60_000));
    if (minutes < 60) return { unit: 'minutes', count: minutes };
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return { unit: 'hours', count: hours };
    return { unit: 'days', count: Math.floor(hours / 24) };
}

/** Where the record dialog stands on the camera list it asked YA-WAMF for. */
export type RefillCameraRead =
    | { state: 'reading' }
    | { state: 'failed' }
    | { state: 'read'; list: { cameras: readonly string[]; source: 'chosen' | 'frigate' | 'frigate_unreadable' } };

/** Why the dialog can offer only No camera, or null when it offers cameras. */
type CameraUnavailable = 'reading' | 'failed' | 'frigate_unreadable' | 'no_cameras';

export type CameraOffer = { options: string[]; preselected: string; unavailable: CameraUnavailable | null };

/**
 * The cameras a refill can name, each once, and the one to start on: the only camera, if there is
 * one. With none to offer, it says why, so the dialog can tell the owner what to do.
 */
export function camerasToOffer(read: RefillCameraRead): CameraOffer {
    if (read.state !== 'read') return { options: [], preselected: '', unavailable: read.state };
    const options = [...new Set(read.list.cameras.map((name) => name.trim()).filter(Boolean))];
    if (options.length === 0) {
        return { options, preselected: '', unavailable: read.list.source === 'frigate_unreadable' ? 'frigate_unreadable' : 'no_cameras' };
    }
    return { options, preselected: options.length === 1 ? options[0] : '', unavailable: null };
}
