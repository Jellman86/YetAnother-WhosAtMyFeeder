/**
 * Feeder refills on the Leaderboard's timeline (#946): where each one is drawn, which ones the
 * page shows after the owner records or deletes one, and how long ago the last one was.
 *
 * Only the owner's timeline carries refills; a guest's carries none, so every helper here treats a
 * missing list as an empty one.
 */

type Timed = { refilled_at: string };
type Identified = Timed & { id: number };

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

function compareRefills(a: Identified, b: Identified): number {
    return compareRefillTimes(a, b) || a.id - b.id;
}

export type RefillMarker<T extends Timed> = {
    /** The bucket the refill falls in, as the chart's index. */
    index: number;
    /** How far across that bucket it falls, from 0 at its start towards 1 at its end. */
    fraction: number;
    refill: T;
};

/**
 * Each refill inside the window, on the bucket it falls in. A bucket runs to the next one's start;
 * the last runs as long as the one before it, because the chart draws it whole even while it is
 * still filling. A refill outside the window, or with a time that cannot be read, is not drawn.
 */
export function placeRefills<T extends Timed>(
    bucketStarts: readonly string[],
    windowStart: string,
    windowEnd: string,
    refills: readonly T[]
): RefillMarker<T>[] {
    const starts = bucketStarts.map(instantMicros);
    const opens = instantMicros(windowStart);
    const closes = instantMicros(windowEnd);
    if (!starts.length || !starts.every((start) => start !== null) || opens === null || closes === null) {
        return [];
    }
    const markers: RefillMarker<T>[] = [];
    for (const refill of refills) {
        const at = instantMicros(refill.refilled_at);
        if (at === null || at < opens || at > closes || at < starts[0]) continue;
        let index = 0;
        while (index + 1 < starts.length && starts[index + 1] <= at) index += 1;
        const end = index + 1 < starts.length
            ? starts[index + 1]
            : index > 0 ? starts[index] + (starts[index] - starts[index - 1]) : closes;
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

/** What the owner changed on this page since the timeline was read. */
export type RefillEdits<T extends Identified> = { added: readonly T[]; removed: readonly number[] };

/**
 * The refills the timeline carried, with those recorded here added and those deleted here taken
 * away, inside the timeline's own window and oldest first. A recorded refill outside the window
 * is not one of this chart's.
 */
export function refillsShown<T extends Identified>(
    carried: readonly T[] | null | undefined,
    edits: RefillEdits<T>,
    windowStart: string,
    windowEnd: string
): T[] {
    const opens = instantMicros(windowStart);
    const closes = instantMicros(windowEnd);
    if (opens === null || closes === null) return [];
    const byId = new Map<number, T>();
    for (const refill of [...(carried ?? []), ...edits.added]) {
        const at = instantMicros(refill.refilled_at);
        if (edits.removed.includes(refill.id) || at === null || at < opens || at > closes) continue;
        byId.set(refill.id, refill);
    }
    return [...byId.values()].sort(compareRefills);
}

/** The later of two refills, or whichever one there is. */
export function newerRefill<T extends Identified>(a: T | null | undefined, b: T | null | undefined): T | null {
    if (!a) return b ?? null;
    if (!b) return a;
    return compareRefills(b, a) > 0 ? b : a;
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

/** The cameras a refill can name, each once, and the one to start on: the only camera, if there is one. */
export function camerasToOffer(configured: readonly string[] | null | undefined): { options: string[]; preselected: string } {
    const options = [...new Set((configured ?? []).map((name) => name.trim()).filter(Boolean))];
    return { options, preselected: options.length === 1 ? options[0] : '' };
}
