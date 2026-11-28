import { API_BASE, apiFetch, handleResponse } from './core';
import type { components } from './generated/openapi';

/** A feeder refill as the timeline carries it, and as the page keeps one it recorded (#946). */
export type TimelineRefill = components['schemas']['DetectionsTimelineRefill'];
export type FeederRefill = components['schemas']['FeederRefill'];
export type FeederRefillCreate = components['schemas']['FeederRefillCreate'];
export type FeederRefillRecorded = components['schemas']['FeederRefillRecorded'];

export function asTimelineRefill(refill: FeederRefill): TimelineRefill {
    return { id: refill.id, refilled_at: refill.refilled_at, camera_name: refill.camera_name, note: refill.note };
}

/** Record a refill. A repeat of one already stored records nothing and returns that one. */
export async function recordRefill(input: FeederRefillCreate): Promise<FeederRefillRecorded> {
    const response = await apiFetch(`${API_BASE}/refills`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(input)
    });
    return handleResponse<FeederRefillRecorded>(response);
}

/** Delete a refill for good. */
export async function deleteRefill(id: number): Promise<void> {
    await handleResponse<unknown>(await apiFetch(`${API_BASE}/refills/${encodeURIComponent(String(id))}`, { method: 'DELETE' }));
}

/** The newest refill up to now, however long ago it was, or null when none has been recorded. */
export async function fetchLatestRefill(): Promise<FeederRefill | null> {
    const page = await handleResponse<components['schemas']['FeederRefillPage']>(await apiFetch(`${API_BASE}/refills?limit=1`));
    return page.latest ?? null;
}
