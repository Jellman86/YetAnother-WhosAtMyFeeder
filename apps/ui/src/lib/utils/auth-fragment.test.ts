import { describe, expect, it } from 'vitest';
import { consumeAuthCallbackParams } from './auth-fragment';

describe('consumeAuthCallbackParams', () => {
    it('extracts and strips sso_code from the URL fragment while keeping unrelated params', () => {
        const result = consumeAuthCallbackParams('#sso_code=abc123&view=dashboard', '?foo=bar');
        expect(result).toEqual({
            ssoCode: 'abc123',
            ssoError: null,
            resetToken: null,
            cleanHash: '#view=dashboard',
            cleanSearch: '?foo=bar',
            hadAuthParams: true
        });
    });

    it('extracts allowed sso_error slugs and normalizes unknown errors to provider_error', () => {
        expect(consumeAuthCallbackParams('#sso_error=not_authorized', '')).toMatchObject({
            ssoCode: null,
            ssoError: 'not_authorized',
            cleanHash: '',
            hadAuthParams: true
        });

        expect(consumeAuthCallbackParams('#sso_error=arbitrary_untrusted_text', '')).toMatchObject({
            ssoCode: null,
            ssoError: 'provider_error',
            cleanHash: '',
            hadAuthParams: true
        });
    });

    it('extracts reset_token from fragment or query and strips it cleanly', () => {
        expect(consumeAuthCallbackParams('#reset_token=tok_frag_123', '')).toEqual({
            ssoCode: null,
            ssoError: null,
            resetToken: 'tok_frag_123',
            cleanHash: '',
            cleanSearch: '',
            hadAuthParams: true
        });

        expect(consumeAuthCallbackParams('', '?reset_token=tok_query_456&tab=1')).toEqual({
            ssoCode: null,
            ssoError: null,
            resetToken: 'tok_query_456',
            cleanHash: '',
            cleanSearch: '?tab=1',
            hadAuthParams: true
        });
    });

    it('prefers fragment reset_token over query reset_token and strips both', () => {
        const result = consumeAuthCallbackParams('#reset_token=from_hash', '?reset_token=from_query');
        expect(result.resetToken).toBe('from_hash');
        expect(result.cleanHash).toBe('');
        expect(result.cleanSearch).toBe('');
        expect(result.hadAuthParams).toBe(true);
    });

    it('leaves normal routes untouched', () => {
        const result = consumeAuthCallbackParams('#section-top', '?species=robin');
        expect(result).toEqual({
            ssoCode: null,
            ssoError: null,
            resetToken: null,
            cleanHash: '#section-top',
            cleanSearch: '?species=robin',
            hadAuthParams: false
        });
    });
});
