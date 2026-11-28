import { API_BASE, apiFetchJson } from './core';
import type { components } from './generated/openapi';

const REFILL_TIMEOUT_MS = 15_000;

/** A feeder refill as the timeline carries it, and as the page keeps one it recorded (#946). */
export type TimelineRefill = components['schemas']['DetectionsTimelineRefill'];
export type FeederRefill = components['schemas']['FeederRefill'];
export type FeederRefillCreate = components['schemas']['FeederRefillCreate'];
export type FeederRefillRecorded = components['schemas']['FeederRefillRecorded'];

export function asTimelineRefill(refill: FeederRefill): TimelineRefill {
    return { id: refill.id, refilled_at: refill.refilled_at, camera_name: refill.camera_name, note: refill.note };
}

/** Record a refill. A repeat of one already stored records nothing and returns that one. */
export function recordRefill(input: FeederRefillCreate): Promise<FeederRefillRecorded> {
    return apiFetchJson<FeederRefillRecorded>(`${API_BASE}/refills`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(input),
        timeoutMs: REFILL_TIMEOUT_MS
    });
}

/** Delete a refill for good. */
export async function deleteRefill(id: number): Promise<void> {
    await apiFetchJson<unknown>(`${API_BASE}/refills/${encodeURIComponent(String(id))}`, {
        method: 'DELETE',
        timeoutMs: REFILL_TIMEOUT_MS
    });
}

/** The newest refill up to now, however long ago it was, or null when none has been recorded. */
export async function fetchLatestRefill(): Promise<FeederRefill | null> {
    const page = await apiFetchJson<components['schemas']['FeederRefillPage']>(`${API_BASE}/refills?limit=1`, {
        timeoutMs: REFILL_TIMEOUT_MS
    });
    return page.latest ?? null;
}
