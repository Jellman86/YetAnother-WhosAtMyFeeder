import { API_BASE, ApiRequestError, apiFetch, setAuthToken } from './core';
import { readApiError, readApiErrorMessage } from './error-message';
import type { paths } from './generated/openapi';

export type AuthStatusResponse = paths['/api/auth/status']['get']['response'];

export type LoginResponse = paths['/api/auth/login']['post']['response'];
export type InitialSetupResponse = paths['/api/auth/initial-setup']['post']['response'];
export type StreamTicketResponse = paths['/api/auth/stream-ticket']['post']['response'];
export type SsoProvider = 'google' | 'github' | 'oidc';
export type SsoAuthorizeResponse = paths['/api/auth/sso/{provider}/authorize']['get']['response'];
export type PasswordResetResponse = paths['/api/auth/password-reset/request']['post']['response'];

export async function fetchAuthStatus(): Promise<AuthStatusResponse> {
    const response = await apiFetch(`${API_BASE}/auth/status`, { timeoutMs: 10_000 });

    if (!response.ok) {
        throw new Error('Failed to fetch auth status');
    }

    return response.json();
}

export async function login(username: string, password: string): Promise<LoginResponse> {
    const response = await apiFetch(`${API_BASE}/auth/login`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({ username, password })
    });

    if (!response.ok) {
        // The status travels with the error: the sign-in screen words its message from it.
        throw new ApiRequestError(await readApiErrorMessage(response, 'Login failed'), response.status);
    }

    const data: LoginResponse = await response.json();
    setAuthToken(data.access_token, data.expires_in_hours);
    return data;
}

export async function logout(): Promise<void> {
    await apiFetch(`${API_BASE}/auth/logout`, { method: 'POST' });
    setAuthToken(null);
}

export async function requestPasswordReset(identifier: string): Promise<PasswordResetResponse> {
    const response = await apiFetch(`${API_BASE}/auth/password-reset/request`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({ identifier })
    });

    if (!response.ok) {
        throw new ApiRequestError(await readApiErrorMessage(response, 'Password reset request failed'), response.status);
    }

    return response.json();
}

export async function confirmPasswordReset(token: string, newPassword: string): Promise<PasswordResetResponse> {
    const response = await apiFetch(`${API_BASE}/auth/password-reset/confirm`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({ token, new_password: newPassword })
    });

    if (!response.ok) {
        const { message, validationFields } = await readApiError(response, 'Password reset failed');
        throw new ApiRequestError(message, response.status, validationFields);
    }

    return response.json();
}

export async function startSsoLogin(provider: SsoProvider): Promise<SsoAuthorizeResponse> {
    const response = await apiFetch(`${API_BASE}/auth/sso/${provider}/authorize`, {
        method: 'GET',
        timeoutMs: 10_000
    });

    if (!response.ok) {
        throw new ApiRequestError(await readApiErrorMessage(response, 'Single sign-in could not start'), response.status);
    }

    return response.json();
}

export async function exchangeSsoCode(code: string): Promise<LoginResponse> {
    const response = await apiFetch(`${API_BASE}/auth/sso/exchange`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({ code })
    });

    if (!response.ok) {
        throw new ApiRequestError(await readApiErrorMessage(response, 'Single sign-in failed'), response.status);
    }

    const data: LoginResponse = await response.json();
    setAuthToken(data.access_token, data.expires_in_hours);
    return data;
}

export async function setInitialPassword(options: {
    username: string;
    password: string | null;
    enableAuth: boolean;
}): Promise<InitialSetupResponse> {
    const response = await apiFetch(`${API_BASE}/auth/initial-setup`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({
            username: options.username,
            password: options.password,
            enable_auth: options.enableAuth
        })
    });

    if (!response.ok) {
        throw new Error(await readApiErrorMessage(response, 'Initial setup failed'));
    }

    const data: InitialSetupResponse = await response.json();
    if (data.access_token) {
        setAuthToken(data.access_token, data.expires_in_hours ?? undefined);
    }
    return data;
}

/**
 * Exchange the current session for a single-use ticket that opens the live stream.
 * The stream cannot carry the session token itself (see `app/stream-url.ts`).
 */
export async function createStreamTicket(): Promise<StreamTicketResponse> {
    const response = await apiFetch(`${API_BASE}/auth/stream-ticket`, { method: 'POST', timeoutMs: 10_000 });

    if (!response.ok) {
        throw new Error(await readApiErrorMessage(response, 'Could not open the live stream'));
    }

    return response.json();
}

/**
 * Attach this browser's existing session to the media cookie.
 *
 * Login and first-run setup set the cookie themselves; this covers a browser that
 * signed in before the cookie existed and still holds only a bearer token, so its
 * images keep loading after the upgrade without a fresh login.
 */
export async function createSessionCookie(): Promise<void> {
    const response = await apiFetch(`${API_BASE}/auth/session-cookie`, { method: 'POST', timeoutMs: 10_000 });

    if (!response.ok) {
        throw new Error(await readApiErrorMessage(response, 'Could not attach the session to media requests'));
    }
}

export type AvatarResponse = paths['/api/auth/avatar']['put']['response'];

/** The owner's profile picture. Fetched with the owner's credentials, so it is never a public URL. */
export async function fetchAvatar(signal?: AbortSignal): Promise<Blob | null> {
    const response = await apiFetch(`${API_BASE}/auth/avatar`, { cache: 'no-store', signal, timeoutMs: 10_000 });
    if (response.status === 404) return null;
    if (!response.ok) throw new Error(await readApiErrorMessage(response, 'Failed to load profile picture'));
    return response.blob();
}

export async function uploadAvatar(file: File): Promise<AvatarResponse> {
    const form = new FormData();
    form.append('image', file);
    const response = await apiFetch(`${API_BASE}/auth/avatar`, { method: 'PUT', body: form, timeoutMs: 30_000 });
    if (!response.ok) throw new Error(await readApiErrorMessage(response, 'Failed to save profile picture'));
    return response.json();
}

export async function deleteAvatar(): Promise<AvatarResponse> {
    const response = await apiFetch(`${API_BASE}/auth/avatar`, { method: 'DELETE', timeoutMs: 10_000 });
    if (!response.ok) throw new Error(await readApiErrorMessage(response, 'Failed to remove profile picture'));
    return response.json();
}
