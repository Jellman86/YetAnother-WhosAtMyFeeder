import { API_BASE, apiFetchJson } from './core';
import type { components } from './generated/openapi';

const REFILL_TIMEOUT_MS = 15_000;

/** A feeder refill as the owner's timeline carries it (#946). */
export type TimelineRefill = components['schemas']['DetectionsTimelineRefill'];
type FeederRefillCreate = components['schemas']['FeederRefillCreate'];
export type FeederRefillRecorded = components['schemas']['FeederRefillRecorded'];
type RefillCameraList = components['schemas']['RefillCameraList'];

/** The cameras a refill may name: those chosen in Settings, or Frigate's when every camera is watched. */
export function fetchRefillCameras(signal?: AbortSignal): Promise<RefillCameraList> {
    return apiFetchJson<RefillCameraList>(`${API_BASE}/refills/cameras`, { signal, timeoutMs: REFILL_TIMEOUT_MS });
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
