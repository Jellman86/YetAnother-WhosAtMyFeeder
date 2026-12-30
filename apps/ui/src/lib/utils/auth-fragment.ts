export type SsoErrorSlug = 'cancelled' | 'invalid_state' | 'provider_error' | 'not_authorized' | 'disabled';

const ALLOWED_SSO_ERRORS: ReadonlySet<string> = new Set<SsoErrorSlug>([
    'cancelled',
    'invalid_state',
    'provider_error',
    'not_authorized',
    'disabled'
]);

export interface AuthCallbackParams {
    ssoCode: string | null;
    ssoError: SsoErrorSlug | null;
    resetToken: string | null;
    cleanHash: string;
    cleanSearch: string;
    hadAuthParams: boolean;
}

/**
 * Extract one-time auth callback tokens or error slugs from the URL fragment/query
 * and return cleaned URL parts so secrets never remain in browser history.
 */
export function consumeAuthCallbackParams(hash: string, search: string): AuthCallbackParams {
    let ssoCode: string | null = null;
    let ssoError: SsoErrorSlug | null = null;
    let resetToken: string | null = null;
    let hadAuthParams = false;

    const rawHash = hash.startsWith('#') ? hash.slice(1) : hash;
    let cleanHash = hash;
    if (rawHash && (rawHash.includes('sso_code=') || rawHash.includes('sso_error=') || rawHash.includes('reset_token='))) {
        const hashParams = new URLSearchParams(rawHash);
        const code = hashParams.get('sso_code')?.trim() || null;
        const err = hashParams.get('sso_error')?.trim() || null;
        const token = hashParams.get('reset_token')?.trim() || null;
        if (code || err || token || hashParams.has('sso_code') || hashParams.has('sso_error') || hashParams.has('reset_token')) {
            hadAuthParams = true;
            if (code) ssoCode = code;
            if (err && ALLOWED_SSO_ERRORS.has(err)) ssoError = err as SsoErrorSlug;
            else if (err) ssoError = 'provider_error';
            if (token) resetToken = token;
            hashParams.delete('sso_code');
            hashParams.delete('sso_error');
            hashParams.delete('reset_token');
            const remainingHash = hashParams.toString();
            cleanHash = remainingHash ? `#${remainingHash}` : '';
        }
    }

    const rawSearch = search.startsWith('?') ? search.slice(1) : search;
    let cleanSearch = search;
    if (rawSearch && rawSearch.includes('reset_token=')) {
        const searchParams = new URLSearchParams(rawSearch);
        const queryToken = searchParams.get('reset_token')?.trim() || null;
        if (searchParams.has('reset_token')) {
            hadAuthParams = true;
            if (!resetToken && queryToken) resetToken = queryToken;
            searchParams.delete('reset_token');
            const remainingSearch = searchParams.toString();
            cleanSearch = remainingSearch ? `?${remainingSearch}` : '';
        }
    }

    return {
        ssoCode,
        ssoError,
        resetToken,
        cleanHash,
        cleanSearch,
        hadAuthParams
    };
}
