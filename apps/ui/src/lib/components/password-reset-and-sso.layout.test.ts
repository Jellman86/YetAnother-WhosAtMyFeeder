import { describe, expect, it } from 'vitest';
import appSource from '../../App.svelte?raw';
import loginSource from './Login.svelte?raw';
import resetFormSource from './PasswordResetForm.svelte?raw';
import authSettingsSource from './settings/AuthenticationSettings.svelte?raw';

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

    it('strips reset_token and sso_code from the address bar on load via replaceState', () => {
        expect(appSource).toContain('consumeAuthCallbackParams(window.location.hash, window.location.search)');
        expect(appSource).toContain('window.history.replaceState(');
        expect(appSource).toContain('authStore.completeSsoLogin(authCallback.ssoCode)');
        expect(appSource).toContain('authStore.openPasswordReset(authCallback.resetToken)');
    });
});

describe('optional SSO UI and Settings', () => {
    it('renders Google and GitHub buttons only when advertised by /auth/status', () => {
        expect(loginSource).toContain("{#if authStore.ssoProviders.includes('google')}");
        expect(loginSource).toContain("{#if authStore.ssoProviders.includes('github')}");
        expect(loginSource).toContain('startSsoLogin(provider)');
        expect(loginSource).toContain('auth.sso_not_authorized');
    });

    it('uses SecretInput for OAuth client secrets and reveals provider fields only when toggled on', () => {
        expect(authSettingsSource).toContain('id="auth-sso"');
        expect(authSettingsSource).toContain('{#if authSsoGoogleEnabled}');
        expect(authSettingsSource).toContain('{#if authSsoGithubEnabled}');
        expect(authSettingsSource).toContain('id="auth-sso-google-client-secret"');
        expect(authSettingsSource).toContain('id="auth-sso-github-client-secret"');
        expect(authSettingsSource).toContain('field="auth_sso_google_allowed_identities"');
        expect(authSettingsSource).toContain('field="auth_sso_github_allowed_identities"');
        expect(authSettingsSource).toContain('data-recovery-email-ready');
        expect(authSettingsSource).toContain('data-recovery-email-needs-smtp');
    });
});
