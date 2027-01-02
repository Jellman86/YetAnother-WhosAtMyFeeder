import { describe, expect, it } from 'vitest';
import appSource from '../../App.svelte?raw';
import loginSource from './Login.svelte?raw';
import resetFormSource from './PasswordResetForm.svelte?raw';
import authSettingsSource from './settings/AuthenticationSettings.svelte?raw';
import settingsPageSource from '../pages/Settings.svelte?raw';

describe('self-service password reset UI', () => {
    it('enforces the shared password policy client-side before confirming a reset', () => {
        expect(resetFormSource).toContain('validateAuthPasswordPolicy');
        expect(resetFormSource).toContain('AUTH_PASSWORD_REQUIREMENTS');
        expect(resetFormSource).toContain('confirmPasswordReset(trimmedToken, newPassword)');
        expect(resetFormSource).toContain('requestPasswordReset(trimmed)');
        expect(resetFormSource).not.toContain('err.message');
    });

    it('only shows Forgot password on Login when the backend reports reset is available', () => {
        expect(loginSource).toContain('{#if authStore.passwordResetAvailable}');
        expect(loginSource).toContain('data-forgot-password-button');
        expect(loginSource).toContain('<PasswordResetForm');
    });

    it('clears resetCode and initial token when switching back to request stage', () => {
        expect(resetFormSource).toContain('onClearInitialToken');
        expect(resetFormSource).toContain("resetCode = ''");
        expect(resetFormSource).toContain('tokenLockedFromLink = false');
    });

    it('distinguishes reset-code 422 errors from password-rule errors so short codes name the code', () => {
        expect(resetFormSource).toContain('auth.reset_code_invalid');
        expect(resetFormSource).toContain("validationFields.includes('token')");
    });

    it('focuses the confirm password field when passwords do not match', () => {
        expect(resetFormSource).toContain('let confirmPasswordInput = $state<HTMLInputElement | null>(null);');
        expect(resetFormSource).toContain('bind:this={confirmPasswordInput}');
        expect(resetFormSource).toContain('confirmPasswordInput?.focus()');
    });

    it('strips reset_token and sso_code on load and hashchange via replaceState', () => {
        expect(appSource).toContain('consumeAuthCallbackParams(window.location.hash, window.location.search)');
        expect(appSource).toContain('window.history.replaceState(');
        expect(appSource).toContain('authStore.completeSsoLogin(authCallback.ssoCode)');
        expect(appSource).toContain('authStore.openPasswordReset(authCallback.resetToken)');
        expect(appSource).toContain("window.addEventListener('hashchange'");
        expect(appSource).toContain("window.removeEventListener('hashchange'");
    });
});

describe('optional SSO UI and Settings', () => {
    it('renders Google, GitHub, and OpenID Connect buttons only when advertised by /auth/status', () => {
        expect(loginSource).toContain("{#if authStore.ssoProviders.includes('google')}");
        expect(loginSource).toContain("{#if authStore.ssoProviders.includes('github')}");
        expect(loginSource).toContain("{#if authStore.ssoProviders.includes('oidc')}");
        expect(loginSource).toContain('authStore.ssoOidcDisplayName');
        expect(loginSource).toContain('startSsoLogin(provider)');
        expect(loginSource).toContain('auth.sso_not_authorized');
    });

    it('uses SecretInput for OAuth/OIDC client secrets, shows base-URL guidance without fabricating origin, and reveals provider fields only when toggled on', () => {
        expect(authSettingsSource).toContain('id="auth-sso"');
        expect(authSettingsSource).toContain('{#if authSsoGoogleEnabled}');
        expect(authSettingsSource).toContain('{#if authSsoGithubEnabled}');
        expect(authSettingsSource).toContain('{#if authSsoOidcEnabled}');
        expect(authSettingsSource).toContain('id="auth-sso-google-client-secret"');
        expect(authSettingsSource).toContain('id="auth-sso-github-client-secret"');
        expect(authSettingsSource).toContain('id="auth-sso-oidc-client-secret"');
        expect(authSettingsSource).toContain('data-oidc-clear-secret');
        expect(authSettingsSource).toContain('data-oidc-keep-secret');
        expect(authSettingsSource).toContain('authSsoOidcClearClientSecret');
        expect(authSettingsSource).toContain('field="auth_sso_google_allowed_identities"');
        expect(authSettingsSource).toContain('field="auth_sso_github_allowed_identities"');
        expect(authSettingsSource).toContain('field="auth_sso_oidc_issuer_url"');
        expect(authSettingsSource).toContain('field="auth_sso_oidc_allowed_identities"');
        expect(authSettingsSource).toContain("ssoCallbackUrl('oidc')");
        expect(authSettingsSource).toContain('data-recovery-email-ready');
        expect(authSettingsSource).toContain('data-recovery-email-needs-smtp');
        expect(authSettingsSource).toContain('data-sso-needs-base-url');
        expect(authSettingsSource).not.toContain('window.location.origin');
    });

    it('turns off all three SSO switches whenever Sign-in is off in Settings dirty tracking, save payload, and toggle handler', () => {
        expect(settingsPageSource).toContain("field: 'auth_sso_google_enabled', draft: authEnabled ? authSsoGoogleEnabled : false");
        expect(settingsPageSource).toContain("field: 'auth_sso_github_enabled', draft: authEnabled ? authSsoGithubEnabled : false");
        expect(settingsPageSource).toContain("field: 'auth_sso_oidc_enabled', draft: authEnabled ? authSsoOidcEnabled : false");
        expect(settingsPageSource).toContain('auth_sso_google_enabled: authEnabled ? authSsoGoogleEnabled : false');
        expect(settingsPageSource).toContain('auth_sso_github_enabled: authEnabled ? authSsoGithubEnabled : false');
        expect(settingsPageSource).toContain('auth_sso_oidc_enabled: authEnabled ? authSsoOidcEnabled : false');
        expect(authSettingsSource).toContain('authSsoGoogleEnabled = false');
        expect(authSettingsSource).toContain('authSsoGithubEnabled = false');
        expect(authSettingsSource).toContain('authSsoOidcEnabled = false');
    });
});
