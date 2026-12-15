interface WebCryptoLike {
    randomUUID?: () => string;
    getRandomValues?: (bytes: Uint8Array) => Uint8Array;
}

/**
 * A version 4 UUID for a client-side attempt id.
 *
 * `crypto.randomUUID` exists only in a secure context, and this app is commonly served over plain
 * HTTP on a LAN address, where the browser exposes no such method (#1282). `crypto.getRandomValues`
 * is available there, so the id is assembled from sixteen random bytes; the plain JavaScript
 * fallback covers an environment with no Web Crypto at all.
 */
export function randomUuid(): string {
    const source = (globalThis as { crypto?: WebCryptoLike }).crypto;
    if (typeof source?.randomUUID === 'function') return source.randomUUID();

    const bytes = new Uint8Array(16);
    if (typeof source?.getRandomValues === 'function') source.getRandomValues(bytes);
    else for (let index = 0; index < bytes.length; index += 1) bytes[index] = Math.floor(Math.random() * 256);

    // Version 4 and the RFC 4122 variant, so the backend's UUID field accepts the id.
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;

    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
