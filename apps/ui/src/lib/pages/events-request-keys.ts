/**
 * Cancellation keys owned by the Explorer page. A keyed request aborts the earlier request
 * with the same key, so these are distinct from the dashboard store's keys: the page and the
 * shared store each cancel only their own reads, never each other's.
 */
export const EVENTS_PAGE_REQUEST_KEYS = {
    visits: 'events-page:visits',
    list: 'events-page:list',
    /** Re-reads only media flags after the first paint's background Frigate checks. */
    availability: 'events-page:availability',
    count: 'events-page:count',
    /** The Captures view's visit count, read after its list so the list never waits for it. */
    pair: 'events-page:pair',
    deepLink: 'events-page:deep-link'
} as const;
