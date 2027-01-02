<script lang="ts">
    import { _ } from 'svelte-i18n';
    import SecretInput from './_primitives/SecretInput.svelte';
    import { AUTH_PASSWORD_REQUIREMENTS } from '../../auth-password-policy';
    import SettingsCard from './_primitives/SettingsCard.svelte';
    import SettingsRow from './_primitives/SettingsRow.svelte';
    import SettingsToggle from './_primitives/SettingsToggle.svelte';
    import SettingsInput from './_primitives/SettingsInput.svelte';
    import SettingsSelect from './_primitives/SettingsSelect.svelte';
    import SettingsSegmented from './_primitives/SettingsSegmented.svelte';
    import AdvancedSection from './_primitives/AdvancedSection.svelte';
    import { authStore } from '../../stores/auth.svelte';
    import { avatarStore } from '../../stores/avatar.svelte';
    import { getErrorMessage } from '../../utils/error-handling';
    import { logger } from '../../utils/logger';

    // The profile picture saves the moment it is chosen, not with the page's Save bar, so its
    // buttons say what they do. Checked here for size so a large photo fails before the upload.
    const AVATAR_MAX_BYTES = 8 * 1024 * 1024;
    let avatarInput = $state<HTMLInputElement | null>(null);
    let avatarBusy = $state(false);
    let avatarError = $state<string | null>(null);
    async function chooseAvatar(event: Event): Promise<void> {
        const input = event.currentTarget as HTMLInputElement;
        const file = input.files?.[0];
        input.value = '';
        if (!file) return;
        avatarError = null;
        if (file.size > AVATAR_MAX_BYTES) {
            avatarError = $_('settings.auth.avatar_too_large', { default: 'That file is over 8 MB. Choose a smaller picture.' });
            return;
        }
        avatarBusy = true;
        try {
            await avatarStore.upload(file);
        } catch (error) {
            avatarError = $_('settings.auth.avatar_failed', { default: 'That file could not be used as a picture. Try a JPEG or PNG.' });
            logger.warn('Profile picture upload failed', { message: getErrorMessage(error) });
        } finally {
            avatarBusy = false;
        }
        await authStore.loadStatus();
    }
    async function removeAvatar(): Promise<void> {
        avatarError = null;
        avatarBusy = true;
        try {
            await avatarStore.remove();
            await authStore.loadStatus();
        } catch (error) {
            avatarError = getErrorMessage(error);
        } finally {
            avatarBusy = false;
        }
    }

    let {
        authEnabled = $bindable(false),
        authUsername = $bindable('admin'),
        authHasPassword = $bindable(false),
        authPassword = $bindable(''),
        authPasswordConfirm = $bindable(''),
        authRecoveryEmail = $bindable(''),
        passwordResetEmailReady = false,
        authSsoGoogleEnabled = $bindable(false),
        authSsoGoogleClientId = $bindable(''),
        authSsoGoogleClientSecret = $bindable(''),
        authSsoGoogleClientSecretSaved = $bindable(false),
        authSsoGoogleAllowedIdentities = $bindable(''),
        authSsoGithubEnabled = $bindable(false),
        authSsoGithubClientId = $bindable(''),
        authSsoGithubClientSecret = $bindable(''),
        authSsoGithubClientSecretSaved = $bindable(false),
        authSsoGithubAllowedIdentities = $bindable(''),
        authSsoOidcEnabled = $bindable(false),
        authSsoOidcDisplayName = $bindable('OpenID Connect'),
        authSsoOidcIssuerUrl = $bindable(''),
        authSsoOidcClientId = $bindable(''),
        authSsoOidcClientSecret = $bindable(''),
        authSsoOidcClientSecretSaved = $bindable(false),
        authSsoOidcClearClientSecret = $bindable(false),
        authSsoOidcScopes = $bindable('openid email profile'),
        authSsoOidcGroupClaim = $bindable('groups'),
        authSsoOidcAllowedIdentities = $bindable(''),
        ssoBaseUrl = '',
        authSessionExpiryHours = $bindable(168),
        trustedProxyHosts = $bindable<string[]>([]),
        trustedProxyHostsSuggested = $bindable(false),
        newTrustedProxyHost = $bindable(''),
        publicAccessEnabled = $bindable(false),
        publicAccessShowCameraNames = $bindable(true),
        publicAccessShowAiConversation = $bindable(false),
        publicAccessAllowClipDownloads = $bindable(false),
        publicAccessShowAudio = $bindable(true),
        publicAccessShowSnapshots = $bindable(true),
        publicAccessShowClips = $bindable(true),
        publicAccessLocationPrecision = $bindable<'approximate' | 'exact'>('approximate'),
        publicAccessHistoricalDaysMode = $bindable<'retention' | 'custom'>('retention'),
        publicAccessHistoricalDays = $bindable(7),
        publicAccessMediaDaysMode = $bindable<'retention' | 'custom'>('retention'),
        publicAccessMediaHistoricalDays = $bindable(7),
        publicAccessRateLimitPerMinute = $bindable(30),
        publicAccessExternalBaseUrl = $bindable(''),
        retentionDays = 0,
        addTrustedProxyHost,
        removeTrustedProxyHost,
        acceptTrustedProxySuggestions
    }: {
        authEnabled: boolean;
        authUsername: string;
        authHasPassword: boolean;
        authPassword: string;
        authPasswordConfirm: string;
        authRecoveryEmail: string;
        passwordResetEmailReady?: boolean;
        authSsoGoogleEnabled: boolean;
        authSsoGoogleClientId: string;
        authSsoGoogleClientSecret: string;
        authSsoGoogleClientSecretSaved: boolean;
        authSsoGoogleAllowedIdentities: string;
        authSsoGithubEnabled: boolean;
        authSsoGithubClientId: string;
        authSsoGithubClientSecret: string;
        authSsoGithubClientSecretSaved: boolean;
        authSsoGithubAllowedIdentities: string;
        authSsoOidcEnabled: boolean;
        authSsoOidcDisplayName: string;
        authSsoOidcIssuerUrl: string;
        authSsoOidcClientId: string;
        authSsoOidcClientSecret: string;
        authSsoOidcClientSecretSaved: boolean;
        authSsoOidcClearClientSecret?: boolean;
        authSsoOidcScopes: string;
        authSsoOidcGroupClaim: string;
        authSsoOidcAllowedIdentities: string;
        ssoBaseUrl?: string;
        authSessionExpiryHours: number;
        trustedProxyHosts: string[];
        trustedProxyHostsSuggested: boolean;
        newTrustedProxyHost: string;
        publicAccessEnabled: boolean;
        publicAccessShowCameraNames: boolean;
        publicAccessShowAiConversation: boolean;
        publicAccessAllowClipDownloads: boolean;
        publicAccessShowAudio: boolean;
        publicAccessShowSnapshots: boolean;
        publicAccessShowClips: boolean;
        publicAccessLocationPrecision: 'approximate' | 'exact';
        publicAccessHistoricalDaysMode: 'retention' | 'custom';
        publicAccessHistoricalDays: number;
        publicAccessMediaDaysMode: 'retention' | 'custom';
        publicAccessMediaHistoricalDays: number;
        publicAccessRateLimitPerMinute: number;
        publicAccessExternalBaseUrl: string;
        retentionDays?: number;
        addTrustedProxyHost: () => void;
        removeTrustedProxyHost: (host: string) => void;
        acceptTrustedProxySuggestions: () => void;
    } = $props();

    const capPublicDays = (n: number) => Math.max(0, Math.min(365, Math.floor(n)));
    const effectiveRetentionDays = () => {
        const r = Number(retentionDays ?? 0);
        return capPublicDays(r > 0 ? r : 365);
    };

    const effectiveEventsDays = () =>
        publicAccessHistoricalDaysMode === 'retention' ? effectiveRetentionDays() : capPublicDays(publicAccessHistoricalDays);
    const effectiveMediaDays = () =>
        publicAccessMediaDaysMode === 'retention' ? effectiveRetentionDays() : capPublicDays(publicAccessMediaHistoricalDays);

    const daysOptions = [
        { value: 'retention', label: $_('settings.public_access.window_retention', { default: 'Same as retention policy' }) },
        { value: '0', label: $_('settings.public_access.window_live_only', { default: 'Live only (today)' }) },
        { value: '7', label: '7' },
        { value: '30', label: '30' },
        { value: '90', label: '90' },
        { value: '365', label: '365' }
    ];

    function eventsDaysValue() {
        return publicAccessHistoricalDaysMode === 'retention' ? 'retention' : String(publicAccessHistoricalDays);
    }
    function mediaDaysValue() {
        return publicAccessMediaDaysMode === 'retention' ? 'retention' : String(publicAccessMediaHistoricalDays);
    }
    function setEventsDays(v: string) {
        if (v === 'retention') {
            publicAccessHistoricalDaysMode = 'retention';
            return;
        }
        publicAccessHistoricalDaysMode = 'custom';
        publicAccessHistoricalDays = capPublicDays(parseInt(v, 10));
    }
    function setMediaDays(v: string) {
        if (v === 'retention') {
            publicAccessMediaDaysMode = 'retention';
            return;
        }
        publicAccessMediaDaysMode = 'custom';
        publicAccessMediaHistoricalDays = capPublicDays(parseInt(v, 10));
    }

    const configuredSsoBaseUrl = $derived((ssoBaseUrl || '').trim().replace(/\/+$/, ''));
    const hasConfiguredSsoBaseUrl = $derived(/^https?:\/\//i.test(configuredSsoBaseUrl));

    function ssoCallbackUrl(provider: 'google' | 'github' | 'oidc'): string {
        return `${configuredSsoBaseUrl}/api/auth/sso/${provider}/callback`;
    }
</script>


<div class="space-y-8">
    <SettingsCard
        id="settings-group-auth"
        title={$_('settings.auth.title')}
        description={$_('settings.auth.desc')}
        titleId="security-auth-title"
    >
        <!-- The card's own switch, named by its title, so the title is not repeated as a row below it. -->
        {#snippet actions()}
            <SettingsToggle
                checked={authEnabled}
                labelledBy="security-auth-title"
                srLabel={$_('settings.auth.title')}
                onchange={(v) => {
                    authEnabled = v;
                    if (!v) {
                        authSsoGoogleEnabled = false;
                        authSsoGithubEnabled = false;
                        authSsoOidcEnabled = false;
                    }
                }}
            />
        {/snippet}
        {#if !authEnabled}
            <!-- What "off" means, said plainly: the address is the only lock. -->
            <p class="flex items-start gap-2 text-sm text-attention-800 dark:text-attention-200" role="status" data-auth-off-status>
                <span class="attention-dot mt-2" aria-hidden="true"></span>
                {$_('settings.auth.off_status', { default: 'Sign-in is off, so anyone who can open this address can see everything and change every setting.' })}
            </p>
        {/if}

        {#if authEnabled && authStore.isAuthenticated}
            <SettingsRow
                labelId="setting-auth-avatar"
                label={$_('settings.auth.avatar', { default: 'Profile picture' })}
                description={$_('settings.auth.avatar_desc', {
                    default: 'Shown beside your name in the sidebar. It is stored as a small square picture; nothing else from the file is kept.'
                })}
                layout="stacked"
            >
                <div class="flex flex-wrap items-center gap-3" data-settings-avatar>
                    {#if avatarStore.url}
                        <img src={avatarStore.url} alt={$_('settings.auth.avatar', { default: 'Profile picture' })} class="h-14 w-14 rounded-xl object-cover" />
                    {:else}
                        <span class="grid h-14 w-14 place-items-center rounded-xl bg-brand-100 text-lg font-semibold text-brand-700 dark:bg-brand-900/50 dark:text-brand-300" aria-hidden="true">
                            {(authStore.username?.trim().slice(0, 1) || 'Y').toUpperCase()}
                        </span>
                    {/if}
                    <input
                        bind:this={avatarInput}
                        type="file"
                        accept="image/jpeg,image/png,image/webp,image/gif"
                        class="sr-only"
                        tabindex="-1"
                        aria-hidden="true"
                        onchange={chooseAvatar}
                    />
                    <button type="button" class="btn btn-secondary min-h-11 px-4 text-sm" disabled={avatarBusy} onclick={() => avatarInput?.click()}>
                        {avatarBusy
                            ? $_('settings.auth.avatar_saving', { default: 'Saving…' })
                            : avatarStore.url
                              ? $_('settings.auth.avatar_replace', { default: 'Replace picture' })
                              : $_('settings.auth.avatar_upload', { default: 'Upload picture' })}
                    </button>
                    {#if avatarStore.url}
                        <button type="button" class="btn btn-ghost min-h-11 px-4 text-sm" disabled={avatarBusy} onclick={removeAvatar}>
                            {$_('settings.auth.avatar_remove', { default: 'Remove picture' })}
                        </button>
                    {/if}
                    {#if avatarError}
                        <p class="w-full text-xs text-red-700 dark:text-red-400" role="alert">{avatarError}</p>
                    {/if}
                </div>
            </SettingsRow>
        {/if}

        {#if authEnabled}
            <SettingsRow
            labelId="setting-auth-username"
            label={$_('settings.auth.username')}
            layout="stacked"
        >
            <SettingsInput
                id="auth-username"
                field="auth_username"
                type="text"
                value={authUsername}
                ariaLabel={$_('settings.auth.username')}
                oninput={(v) => (authUsername = v)}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-auth-password"
            label={$_('settings.auth.password')}
            description={$_(AUTH_PASSWORD_REQUIREMENTS.key, { default: AUTH_PASSWORD_REQUIREMENTS.default })}
            layout="stacked"
        >
            <SecretInput
                id="auth-password"
                field="auth_password"
                value={authPassword}
                saved={authHasPassword}
                autocomplete="new-password"
                emptyPlaceholder={$_('settings.auth.password_new')}
                ariaLabel={$_('settings.auth.password')}
                oninput={(v) => (authPassword = v)}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-auth-password-confirm"
            label={$_('settings.auth.password_confirm')}
            layout="stacked"
        >
            <SettingsInput
                id="auth-password-confirm"
                type="password"
                autocomplete="new-password"
                value={authPasswordConfirm}
                placeholder={$_('settings.auth.password_confirm_placeholder')}
                ariaLabel={$_('settings.auth.password_confirm')}
                oninput={(v) => (authPasswordConfirm = v)}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-auth-recovery-email"
            label={$_('settings.auth.recovery_email', { default: 'Recovery email' })}
            description={$_('settings.auth.recovery_email_desc', {
                default: 'Where password reset links are sent when you use Forgot password on the sign-in screen. Leave blank to keep manual server recovery only.'
            })}
            layout="stacked"
        >
            <SettingsInput
                id="auth-recovery-email"
                field="auth_recovery_email"
                type="email"
                autocomplete="email"
                value={authRecoveryEmail}
                placeholder={$_('settings.auth.recovery_email_placeholder', { default: 'owner@example.com' })}
                ariaLabel={$_('settings.auth.recovery_email', { default: 'Recovery email' })}
                oninput={(v) => (authRecoveryEmail = v)}
            />
            {#if passwordResetEmailReady && authRecoveryEmail.trim()}
                <p class="mt-1.5 text-xs text-status-ok" data-recovery-email-ready>
                    {$_('settings.auth.recovery_email_ready', {
                        default: 'Ready to send password reset links through your configured email channel.'
                    })}
                </p>
            {:else}
                <p class="mt-1.5 text-xs text-muted" data-recovery-email-needs-smtp>
                    {$_('settings.auth.recovery_email_needs_email', {
                        default: 'To send reset emails, also configure and turn on Email under Settings → Notifications. Manual config.json recovery remains available.'
                    })}
                </p>
            {/if}
        </SettingsRow>

        <AdvancedSection
            id="auth-sso"
            title={$_('settings.auth.sso_title', { default: 'Single sign-in' })}
        >
            <p class="text-xs text-muted">
                {$_('settings.auth.sso_intro', {
                    default: 'Off by default. Only accounts explicitly listed below with a verified email or provider ID can sign in as owner. Password sign-in stays enabled as your recovery fallback.'
                })}
            </p>

            <SettingsRow
                labelId="setting-auth-sso-google-enabled"
                label={$_('settings.auth.sso_google_enabled', { default: 'Sign in with Google' })}
                description={$_('settings.auth.sso_google_enabled_desc', {
                    default: 'Allow listed Google accounts to sign in as owner.'
                })}
            >
                <SettingsToggle
                    id="auth-sso-google-enabled"
                    checked={authSsoGoogleEnabled}
                    labelledBy="setting-auth-sso-google-enabled"
                    srLabel={$_('settings.auth.sso_google_enabled', { default: 'Sign in with Google' })}
                    onchange={(v) => (authSsoGoogleEnabled = v)}
                />
            </SettingsRow>

            {#if authSsoGoogleEnabled}
                {#if hasConfiguredSsoBaseUrl}
                    <div class="space-y-1 text-xs text-muted">
                        <p>{$_('settings.auth.sso_callback_url', { default: 'Authorized redirect URI' })}</p>
                        <code class="block rounded-lg border border-line bg-surface-raised px-3 py-2 text-xs text-strong break-all select-all">
                            {ssoCallbackUrl('google')}
                        </code>
                    </div>
                {:else}
                    <p class="rounded-lg border border-line bg-surface-raised px-3 py-2 text-xs text-body" data-sso-needs-base-url>
                        {$_('settings.auth.sso_needs_base_url', {
                            default: 'Set your Instance address under Settings → Notifications (or Share Link Base URL under Public access) before turning on single sign-in.'
                        })}
                    </p>
                {/if}

                <SettingsRow
                    labelId="setting-auth-sso-google-client-id"
                    label={$_('settings.auth.sso_google_client_id', { default: 'Google client ID' })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-google-client-id"
                        field="auth_sso_google_client_id"
                        type="text"
                        value={authSsoGoogleClientId}
                        ariaLabel={$_('settings.auth.sso_google_client_id', { default: 'Google client ID' })}
                        oninput={(v) => (authSsoGoogleClientId = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-google-client-secret"
                    label={$_('settings.auth.sso_google_client_secret', { default: 'Google client secret' })}
                    layout="stacked"
                >
                    <SecretInput
                        id="auth-sso-google-client-secret"
                        field="auth_sso_google_client_secret"
                        value={authSsoGoogleClientSecret}
                        saved={authSsoGoogleClientSecretSaved}
                        ariaLabel={$_('settings.auth.sso_google_client_secret', { default: 'Google client secret' })}
                        oninput={(v) => (authSsoGoogleClientSecret = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-google-allowed"
                    label={$_('settings.auth.sso_google_allowed', { default: 'Allowed Google accounts' })}
                    description={$_('settings.auth.sso_google_allowed_desc', {
                        default: 'Required. Comma-separated verified Google email addresses or Google subject IDs (sub:123456). Anyone not listed is refused.'
                    })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-google-allowed"
                        field="auth_sso_google_allowed_identities"
                        type="text"
                        value={authSsoGoogleAllowedIdentities}
                        placeholder={$_('settings.auth.sso_google_allowed_placeholder', { default: 'owner@example.com, sub:123456789' })}
                        ariaLabel={$_('settings.auth.sso_google_allowed', { default: 'Allowed Google accounts' })}
                        oninput={(v) => (authSsoGoogleAllowedIdentities = v)}
                    />
                </SettingsRow>
            {/if}

            <SettingsRow
                labelId="setting-auth-sso-github-enabled"
                label={$_('settings.auth.sso_github_enabled', { default: 'Sign in with GitHub' })}
                description={$_('settings.auth.sso_github_enabled_desc', {
                    default: 'Allow listed GitHub accounts to sign in as owner.'
                })}
            >
                <SettingsToggle
                    id="auth-sso-github-enabled"
                    checked={authSsoGithubEnabled}
                    labelledBy="setting-auth-sso-github-enabled"
                    srLabel={$_('settings.auth.sso_github_enabled', { default: 'Sign in with GitHub' })}
                    onchange={(v) => (authSsoGithubEnabled = v)}
                />
            </SettingsRow>

            {#if authSsoGithubEnabled}
                {#if hasConfiguredSsoBaseUrl}
                    <div class="space-y-1 text-xs text-muted">
                        <p>{$_('settings.auth.sso_callback_url', { default: 'Authorized redirect URI' })}</p>
                        <code class="block rounded-lg border border-line bg-surface-raised px-3 py-2 text-xs text-strong break-all select-all">
                            {ssoCallbackUrl('github')}
                        </code>
                    </div>
                {:else}
                    <p class="rounded-lg border border-line bg-surface-raised px-3 py-2 text-xs text-body" data-sso-needs-base-url>
                        {$_('settings.auth.sso_needs_base_url', {
                            default: 'Set your Instance address under Settings → Notifications (or Share Link Base URL under Public access) before turning on single sign-in.'
                        })}
                    </p>
                {/if}

                <SettingsRow
                    labelId="setting-auth-sso-github-client-id"
                    label={$_('settings.auth.sso_github_client_id', { default: 'GitHub client ID' })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-github-client-id"
                        field="auth_sso_github_client_id"
                        type="text"
                        value={authSsoGithubClientId}
                        ariaLabel={$_('settings.auth.sso_github_client_id', { default: 'GitHub client ID' })}
                        oninput={(v) => (authSsoGithubClientId = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-github-client-secret"
                    label={$_('settings.auth.sso_github_client_secret', { default: 'GitHub client secret' })}
                    layout="stacked"
                >
                    <SecretInput
                        id="auth-sso-github-client-secret"
                        field="auth_sso_github_client_secret"
                        value={authSsoGithubClientSecret}
                        saved={authSsoGithubClientSecretSaved}
                        ariaLabel={$_('settings.auth.sso_github_client_secret', { default: 'GitHub client secret' })}
                        oninput={(v) => (authSsoGithubClientSecret = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-github-allowed"
                    label={$_('settings.auth.sso_github_allowed', { default: 'Allowed GitHub accounts' })}
                    description={$_('settings.auth.sso_github_allowed_desc', {
                        default: 'Required. Comma-separated verified GitHub email addresses or numeric user IDs (id:123456). Usernames alone are not accepted.'
                    })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-github-allowed"
                        field="auth_sso_github_allowed_identities"
                        type="text"
                        value={authSsoGithubAllowedIdentities}
                        placeholder={$_('settings.auth.sso_github_allowed_placeholder', { default: 'owner@example.com, id:123456' })}
                        ariaLabel={$_('settings.auth.sso_github_allowed', { default: 'Allowed GitHub accounts' })}
                        oninput={(v) => (authSsoGithubAllowedIdentities = v)}
                    />
                </SettingsRow>
            {/if}

            <SettingsRow
                labelId="setting-auth-sso-oidc-enabled"
                label={$_('settings.auth.sso_oidc_enabled', { default: 'Sign in with OpenID Connect' })}
                description={$_('settings.auth.sso_oidc_enabled_desc', {
                    default: 'Allow listed accounts from Authentik, Authelia, Pocket ID, Keycloak, or any standard OpenID Connect provider.'
                })}
            >
                <SettingsToggle
                    id="auth-sso-oidc-enabled"
                    checked={authSsoOidcEnabled}
                    labelledBy="setting-auth-sso-oidc-enabled"
                    srLabel={$_('settings.auth.sso_oidc_enabled', { default: 'Sign in with OpenID Connect' })}
                    onchange={(v) => (authSsoOidcEnabled = v)}
                />
            </SettingsRow>

            {#if authSsoOidcEnabled}
                {#if hasConfiguredSsoBaseUrl}
                    <div class="space-y-1 text-xs text-muted">
                        <p>{$_('settings.auth.sso_callback_url', { default: 'Authorized redirect URI' })}</p>
                        <code class="block rounded-lg border border-line bg-surface-raised px-3 py-2 text-xs text-strong break-all select-all">
                            {ssoCallbackUrl('oidc')}
                        </code>
                    </div>
                {:else}
                    <p class="rounded-lg border border-line bg-surface-raised px-3 py-2 text-xs text-body" data-sso-needs-base-url>
                        {$_('settings.auth.sso_needs_base_url', {
                            default: 'Set your Instance address under Settings → Notifications (or Share Link Base URL under Public access) before turning on single sign-in.'
                        })}
                    </p>
                {/if}

                <SettingsRow
                    labelId="setting-auth-sso-oidc-display-name"
                    label={$_('settings.auth.sso_oidc_display_name', { default: 'Provider display name' })}
                    description={$_('settings.auth.sso_oidc_display_name_desc', {
                        default: 'Shown on the sign-in button, for example Authentik or Authelia.'
                    })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-oidc-display-name"
                        field="auth_sso_oidc_display_name"
                        type="text"
                        value={authSsoOidcDisplayName}
                        placeholder="OpenID Connect"
                        ariaLabel={$_('settings.auth.sso_oidc_display_name', { default: 'Provider display name' })}
                        oninput={(v) => (authSsoOidcDisplayName = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-oidc-issuer-url"
                    label={$_('settings.auth.sso_oidc_issuer_url', { default: 'Issuer URL' })}
                    description={$_('settings.auth.sso_oidc_issuer_url_desc', {
                        default: 'Base issuer URL of your OpenID Connect provider without /.well-known/openid-configuration. Use HTTPS in production.'
                    })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-oidc-issuer-url"
                        field="auth_sso_oidc_issuer_url"
                        type="url"
                        value={authSsoOidcIssuerUrl}
                        placeholder="https://auth.example.com/application/o/yawamf/"
                        ariaLabel={$_('settings.auth.sso_oidc_issuer_url', { default: 'Issuer URL' })}
                        oninput={(v) => (authSsoOidcIssuerUrl = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-oidc-client-id"
                    label={$_('settings.auth.sso_oidc_client_id', { default: 'OIDC client ID' })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-oidc-client-id"
                        field="auth_sso_oidc_client_id"
                        type="text"
                        value={authSsoOidcClientId}
                        ariaLabel={$_('settings.auth.sso_oidc_client_id', { default: 'OIDC client ID' })}
                        oninput={(v) => (authSsoOidcClientId = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-oidc-client-secret"
                    label={$_('settings.auth.sso_oidc_client_secret', { default: 'OIDC client secret (optional)' })}
                    description={$_('settings.auth.sso_oidc_client_secret_desc', {
                        default: 'Leave blank for PKCE-only public clients such as Pocket ID or Kanidm.'
                    })}
                    layout="stacked"
                >
                    <SecretInput
                        id="auth-sso-oidc-client-secret"
                        field="auth_sso_oidc_client_secret"
                        value={authSsoOidcClientSecret}
                        saved={authSsoOidcClientSecretSaved && !authSsoOidcClearClientSecret}
                        ariaLabel={$_('settings.auth.sso_oidc_client_secret', { default: 'OIDC client secret (optional)' })}
                        oninput={(v) => {
                            authSsoOidcClientSecret = v;
                            if (v) authSsoOidcClearClientSecret = false;
                        }}
                    />
                    {#if authSsoOidcClientSecretSaved && !authSsoOidcClientSecret}
                        <div class="mt-2 flex flex-wrap items-center gap-3 text-xs">
                            {#if authSsoOidcClearClientSecret}
                                <p class="text-body" data-oidc-clear-secret-pending>
                                    {$_('settings.auth.sso_oidc_clear_secret_pending', {
                                        default: 'The saved client secret will be removed when you save. Sign-in will use PKCE without a client secret.'
                                    })}
                                </p>
                                <button
                                    type="button"
                                    class="btn btn-ghost px-3 py-1.5 text-xs"
                                    data-oidc-keep-secret
                                    onclick={() => (authSsoOidcClearClientSecret = false)}
                                >
                                    {$_('settings.auth.sso_oidc_keep_secret', { default: 'Keep saved secret' })}
                                </button>
                            {:else}
                                <button
                                    type="button"
                                    class="btn btn-secondary px-3 py-1.5 text-xs"
                                    data-oidc-clear-secret
                                    onclick={() => (authSsoOidcClearClientSecret = true)}
                                >
                                    {$_('settings.auth.sso_oidc_clear_secret', { default: 'Clear saved secret' })}
                                </button>
                            {/if}
                        </div>
                    {/if}
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-oidc-scopes"
                    label={$_('settings.auth.sso_oidc_scopes', { default: 'OIDC scopes' })}
                    description={$_('settings.auth.sso_oidc_scopes_desc', {
                        default: 'Space-separated scopes. Must include openid; add groups when using group-based owner rules.'
                    })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-oidc-scopes"
                        field="auth_sso_oidc_scopes"
                        type="text"
                        value={authSsoOidcScopes}
                        placeholder="openid email profile"
                        ariaLabel={$_('settings.auth.sso_oidc_scopes', { default: 'OIDC scopes' })}
                        oninput={(v) => (authSsoOidcScopes = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-oidc-group-claim"
                    label={$_('settings.auth.sso_oidc_group_claim', { default: 'Group claim name' })}
                    description={$_('settings.auth.sso_oidc_group_claim_desc', {
                        default: 'Token or UserInfo claim checked for group:<name> entries below.'
                    })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-oidc-group-claim"
                        field="auth_sso_oidc_group_claim"
                        type="text"
                        value={authSsoOidcGroupClaim}
                        placeholder="groups"
                        ariaLabel={$_('settings.auth.sso_oidc_group_claim', { default: 'Group claim name' })}
                        oninput={(v) => (authSsoOidcGroupClaim = v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-auth-sso-oidc-allowed"
                    label={$_('settings.auth.sso_oidc_allowed', { default: 'Allowed OIDC accounts' })}
                    description={$_('settings.auth.sso_oidc_allowed_desc', {
                        default: 'Required. Comma-separated verified email addresses, subject IDs (sub:<id>), or groups (group:<name>). Anyone not listed is refused.'
                    })}
                    layout="stacked"
                >
                    <SettingsInput
                        id="auth-sso-oidc-allowed"
                        field="auth_sso_oidc_allowed_identities"
                        type="text"
                        value={authSsoOidcAllowedIdentities}
                        placeholder={$_('settings.auth.sso_oidc_allowed_placeholder', { default: 'owner@example.com, sub:user-1, group:feeder-owners' })}
                        ariaLabel={$_('settings.auth.sso_oidc_allowed', { default: 'Allowed OIDC accounts' })}
                        oninput={(v) => (authSsoOidcAllowedIdentities = v)}
                    />
                </SettingsRow>
            {/if}
        </AdvancedSection>

        <AdvancedSection
            id="auth-session-and-proxy"
            title={$_('settings.auth.advanced_title', { default: 'Session & reverse proxy' })}
        >
            <SettingsRow
                labelId="setting-auth-expiry"
                label={$_('settings.auth.session_expiry')}
                layout="stacked"
            >
                <SettingsInput
                    id="auth-expiry"
                    field="auth_session_expiry_hours"
                    type="number"
                    min={1}
                    max={720}
                    value={authSessionExpiryHours}
                    ariaLabel={$_('settings.auth.session_expiry')}
                    oninput={(v) => (authSessionExpiryHours = Number(v) || 0)}
                />
            </SettingsRow>

            <div class="text-xs text-attention-800 dark:text-attention-200">
                {$_('settings.auth.proxy_trust_note', { default: 'Proxy headers are trusted from all hosts by default. If you run behind a reverse proxy, set trusted proxy hosts to prevent spoofed client IPs.' })}
            </div>

            <SettingsRow
                labelId="setting-trusted-proxies"
                label={$_('settings.auth.trusted_proxies')}
                description={$_('settings.auth.trusted_proxies_desc', { default: 'Add your reverse proxy container names or IPs (e.g., nginx-rp, cloudflare-tunnel, 172.19.0.10). Docker DNS names work when services share a network.' })}
                layout="stacked"
            >
                <div class="space-y-3">
                    <div class="flex gap-2">
                        <div class="flex-1">
                            <SettingsInput
                                id="trusted-proxy-hosts"
                                value={newTrustedProxyHost}
                                placeholder={$_('settings.auth.trusted_proxies_placeholder', { default: 'Add proxy host or IP' })}
                                ariaLabel={$_('settings.auth.trusted_proxies')}
                                oninput={(v) => (newTrustedProxyHost = v)}
                                onkeydown={(e) => { if (e.key === 'Enter') addTrustedProxyHost(); }}
                            />
                        </div>
                        <button
                            type="button"
                            onclick={addTrustedProxyHost}
                            disabled={!newTrustedProxyHost.trim()}
                            aria-label={$_('settings.auth.trusted_proxies_add', { default: 'Add trusted proxy host' })}
                            class="btn btn-secondary min-h-11 px-4"
                        >
                            {$_('common.add')}
                        </button>
                    </div>
                    <div class="flex flex-wrap gap-2">
                        {#each trustedProxyHosts as host}
                            <span class="group flex items-center gap-2 px-3 py-1.5 rounded-xl text-xs font-semibold {trustedProxyHostsSuggested ? 'border border-dashed border-slate-300 dark:border-slate-600 bg-slate-50 dark:bg-slate-900/40 text-slate-600 dark:text-slate-400' : 'bg-white dark:bg-slate-800 border border-brand-200 dark:border-brand-700/50 text-slate-700 dark:text-slate-300'}">
                                {host}
                                {#if trustedProxyHostsSuggested}
                                    <span class="px-2 py-0.5 rounded-full text-xs font-semibold bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                        {$_('settings.auth.trusted_proxies_suggested_label', { default: 'Suggested' })}
                                    </span>
                                {:else}
                                    <button
                                        type="button"
                                        onclick={() => removeTrustedProxyHost(host)}
                                        aria-label={$_('settings.auth.trusted_proxies_remove', { default: 'Remove trusted proxy host' })}
                                        class="text-slate-600 dark:text-slate-400 hover:text-red-500 transition-colors"
                                    >
                                        ✕
                                    </button>
                                {/if}
                            </span>
                        {/each}
                        {#if trustedProxyHosts.length === 0}
                            <p class="text-xs text-slate-600 dark:text-slate-400">{$_('settings.auth.trusted_proxies_empty', { default: 'No trusted proxies configured (all proxies trusted).' })}</p>
                        {/if}
                    </div>
                    {#if trustedProxyHostsSuggested}
                        <div class="flex flex-col gap-2 text-xs text-slate-600 dark:text-slate-400">
                            <span>{$_('settings.auth.trusted_proxies_suggested_note', { default: 'These are suggestions only. Save will keep the default (trust all) unless you accept or edit them.' })}</span>
                            <button
                                type="button"
                                onclick={acceptTrustedProxySuggestions}
                                class="btn btn-secondary min-h-11 self-start px-3"
                            >
                                {$_('settings.auth.trusted_proxies_use_suggestions', { default: 'Use suggestions' })}
                            </button>
                        </div>
                    {/if}
                </div>
            </SettingsRow>
            </AdvancedSection>
        {/if}
    </SettingsCard>

    <SettingsCard
        id="settings-group-public-access"
        title={$_('settings.public_access.title')}
        description={$_('settings.public_access.desc')}
        titleId="security-public-title"
    >
        {#snippet actions()}
            <!-- Without sign-in it cannot be turned on, but one already on can always be turned off. -->
            <SettingsToggle
                checked={publicAccessEnabled}
                labelledBy="security-public-title"
                describedBy={authEnabled ? undefined : 'security-public-needs-auth'}
                disabled={!authEnabled && !publicAccessEnabled}
                srLabel={$_('settings.public_access.title')}
                onchange={(v) => (publicAccessEnabled = v)}
            />
        {/snippet}
        {#if !authEnabled}
            <p id="security-public-needs-auth" class="text-sm text-slate-600 dark:text-slate-300" data-public-needs-auth>
                {$_('settings.public_access.needs_auth', { default: 'Guest access only means something once sign-in is on: until then, everyone already has full access. Turn on sign-in first.' })}
            </p>
        {/if}

        {#if publicAccessEnabled}
            <SettingsRow
            labelId="setting-public-show-cameras"
            label={$_('settings.public_access.show_camera_names')}
            description={$_('settings.public_access.show_camera_names_desc')}
        >
            <SettingsToggle
                checked={publicAccessShowCameraNames}
                labelledBy="setting-public-show-cameras"
                srLabel={$_('settings.public_access.show_camera_names')}
                onchange={(v) => (publicAccessShowCameraNames = v)}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-public-show-audio"
            label={$_('settings.public_access.show_audio', { default: 'Share audio with guests' })}
            description={$_('settings.public_access.show_audio_desc', { default: 'BirdNET calls, spectrograms and audio clips. Off means guests see no audio at all.' })}
        >
            <SettingsToggle
                checked={publicAccessShowAudio}
                labelledBy="setting-public-show-audio"
                srLabel={$_('settings.public_access.show_audio', { default: 'Share audio with guests' })}
                onchange={(v) => (publicAccessShowAudio = v)}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-public-show-snapshots"
            label={$_('settings.public_access.show_snapshots', { default: 'Share photographs with guests' })}
            description={$_('settings.public_access.show_snapshots_desc', { default: 'Snapshots and thumbnails. Off means guests see placeholders instead of images.' })}
        >
            <SettingsToggle
                checked={publicAccessShowSnapshots}
                labelledBy="setting-public-show-snapshots"
                srLabel={$_('settings.public_access.show_snapshots', { default: 'Share photographs with guests' })}
                onchange={(v) => (publicAccessShowSnapshots = v)}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-public-show-clips"
            label={$_('settings.public_access.show_clips', { default: 'Share video with guests' })}
            description={$_('settings.public_access.show_clips_desc', { default: 'Video clips and their previews. Off means guests cannot play video at all; the download switch below only controls saving the file.' })}
        >
            <SettingsToggle
                checked={publicAccessShowClips}
                labelledBy="setting-public-show-clips"
                srLabel={$_('settings.public_access.show_clips', { default: 'Share video with guests' })}
                onchange={(v) => (publicAccessShowClips = v)}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-public-location-precision"
            label={$_('settings.public_access.location_precision', { default: 'Location shown to guests' })}
            description={$_('settings.public_access.location_precision_desc', { default: 'Approximate rounds the location to about 10 km before any feature a guest can see uses it, so sharing your feeder does not publish your address.' })}
            layout="stacked"
        >
            <SettingsSegmented
                value={publicAccessLocationPrecision}
                layout="card"
                columns={2}
                labelledBy="setting-public-location-precision"
                onchange={(v) => (publicAccessLocationPrecision = v as 'approximate' | 'exact')}
                options={[
                    {
                        value: 'approximate',
                        label: $_('settings.public_access.location_approximate', { default: 'Approximate' }),
                        sub: $_('settings.public_access.location_approximate_sub', { default: 'About 10 km. The safe default.' })
                    },
                    {
                        value: 'exact',
                        label: $_('settings.public_access.location_exact', { default: 'Exact' }),
                        sub: $_('settings.public_access.location_exact_sub', { default: 'The configured coordinates as-is.' })
                    }
                ]}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-public-show-ai"
            label={$_('settings.public_access.show_ai_conversation')}
            description={$_('settings.public_access.show_ai_conversation_desc')}
        >
            <SettingsToggle
                checked={publicAccessShowAiConversation}
                labelledBy="setting-public-show-ai"
                srLabel={$_('settings.public_access.show_ai_conversation')}
                onchange={(v) => (publicAccessShowAiConversation = v)}
            />
        </SettingsRow>

        <SettingsRow
            labelId="setting-public-clip-download"
            label={$_('settings.public_access.allow_clip_downloads')}
            description={$_('settings.public_access.allow_clip_downloads_desc')}
        >
            <SettingsToggle
                checked={publicAccessAllowClipDownloads}
                labelledBy="setting-public-clip-download"
                srLabel={$_('settings.public_access.allow_clip_downloads')}
                onchange={(v) => (publicAccessAllowClipDownloads = v)}
            />
        </SettingsRow>

        <AdvancedSection
            id="public-access-windows"
            title={$_('settings.public_access.advanced_title', { default: 'History windows & rate limits' })}
        >
            <div class="space-y-4">
                <SettingsRow
                    labelId="setting-public-history-days"
                    label={$_('settings.public_access.history_days')}
                    description={$_('settings.public_access.window_effective', { default: 'Effective: {days} days', values: { days: effectiveEventsDays() } })}
                    layout="stacked"
                >
                    <SettingsSelect
                        id="public-days-mode"
                        value={eventsDaysValue()}
                        ariaLabel={$_('settings.public_access.history_days')}
                        options={daysOptions}
                        onchange={(v) => setEventsDays(v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-public-media-days"
                    label={$_('settings.public_access.media_days')}
                    description={$_('settings.public_access.window_effective', { default: 'Effective: {days} days', values: { days: effectiveMediaDays() } })}
                    layout="stacked"
                >
                    <SettingsSelect
                        id="public-media-days-mode"
                        value={mediaDaysValue()}
                        ariaLabel={$_('settings.public_access.media_days')}
                        options={daysOptions}
                        onchange={(v) => setMediaDays(v)}
                    />
                </SettingsRow>

                <SettingsRow
                    labelId="setting-public-rate-limit"
                    label={$_('settings.public_access.rate_limit')}
                    layout="stacked"
                >
                    <SettingsInput
                        id="public-rate"
                        field="public_access_rate_limit_per_minute"
                        type="number"
                        min={1}
                        max={100}
                        value={publicAccessRateLimitPerMinute}
                        ariaLabel={$_('settings.public_access.rate_limit')}
                        oninput={(v) => (publicAccessRateLimitPerMinute = Number(v) || 0)}
                    />
                </SettingsRow>

                <div class="sm:col-span-2">
                    <SettingsRow
                        labelId="setting-public-share-base-url"
                        label={$_('settings.public_access.share_base_url', { default: 'Share Link Base URL (optional)' })}
                        description={$_('settings.public_access.share_base_url_desc', { default: 'If set, new share links use this public base URL instead of the detected request host.' })}
                        layout="stacked"
                    >
                        <SettingsInput
                            id="public-share-base-url"
                            field="public_access_external_base_url"
                            type="url"
                            value={publicAccessExternalBaseUrl}
                            placeholder={$_('settings.public_access.share_base_url_placeholder', { default: 'https://your-public-domain.example' })}
                            ariaLabel={$_('settings.public_access.share_base_url', { default: 'Share Link Base URL' })}
                            oninput={(v) => (publicAccessExternalBaseUrl = v)}
                        />
                    </SettingsRow>
                </div>
            </div>
            </AdvancedSection>
        {/if}
    </SettingsCard>
</div>
