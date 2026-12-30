<script lang="ts">
    import { tick } from 'svelte';
    import { authStore } from '../stores/auth.svelte';
    import { _ } from 'svelte-i18n';
    import { APP_ICON_192_URL } from '../assets';
    import { signInFailure, type SignInFailure } from '../utils/sign-in-failure';
    import { registerModalHistory } from '../utils/modal-history';
    import { startSsoLogin, type SsoProvider } from '../api';
    import PasswordResetForm from './PasswordResetForm.svelte';

    let username = $state('');
    let password = $state('');
    let failure = $state<SignInFailure | null>(null);
    // Asked for once the form has been submitted, then kept honest as the fields are typed in.
    let submitted = $state(false);
    let isLoading = $state(false);
    let ssoLoading = $state<SsoProvider | null>(null);
    let resetFlowOpen = $state(false);
    let resetSucceeded = $state(false);
    // What the live region says after a submit that could not move focus. Empty between submits.
    let validationSummary = $state('');
    let usernameInput = $state<HTMLInputElement | null>(null);
    let passwordInput = $state<HTMLInputElement | null>(null);

    const showingReset = $derived(resetFlowOpen || authStore.pendingResetToken !== null);

    $effect(() => {
        if (!authStore.publicAccessEnabled || !authStore.forceLogin) return;
        return registerModalHistory(() => {
            if (isLoading) return false;
            authStore.cancelLogin();
            return true;
        });
    });

    const usernameMissing = $derived(submitted && !username.trim());
    const passwordMissing = $derived(submitted && !password);
    // Only a refused username and password pair is something the fields themselves can fix.
    const credentialsRefused = $derived(failure === 'wrong_credentials');

    const error = $derived.by(() => {
        switch (failure) {
            case 'wrong_credentials':
                return $_('auth.login_wrong_credentials', { default: 'That username or password is not right. Check both and try again. Passwords are case sensitive.' });
            case 'rate_limited':
                return $_('auth.login_rate_limited', { default: 'Too many sign-in attempts. Wait a minute, then try again.' });
            case 'unreachable':
                return $_('auth.login_unreachable', { default: 'Could not reach YA-WAMF. Check that it is running and that this device can reach it, then try again.' });
            case 'server':
                return $_('auth.login_server_error', { default: 'YA-WAMF could not check your sign-in. Try again in a moment. If it keeps happening, look at the container logs.' });
            default:
                break;
        }
        switch (authStore.ssoError) {
            case 'cancelled':
                return $_('auth.sso_cancelled', { default: 'Sign-in was cancelled at the provider. Try again or use your password.' });
            case 'invalid_state':
                return $_('auth.sso_expired', { default: 'That sign-in request expired or could not be verified. Start sign-in again.' });
            case 'not_authorized':
                return $_('auth.sso_not_authorized', { default: 'That account is not allowed to sign in to this feeder. Check the allowed owner accounts in Settings and confirm the email is verified.' });
            case 'disabled':
                return $_('auth.sso_disabled', { default: 'Single sign-in is not enabled for that provider.' });
            case 'provider_error':
                return $_('auth.sso_provider_error', { default: 'Could not verify your account with the sign-in provider. Try again in a moment.' });
            default:
                return '';
        }
    });

    async function handleSsoSignIn(provider: SsoProvider) {
        failure = null;
        resetSucceeded = false;
        authStore.setSsoError(null);
        ssoLoading = provider;
        try {
            const { authorization_url } = await startSsoLogin(provider);
            window.location.assign(authorization_url);
        } catch (err) {
            failure = signInFailure(err);
            ssoLoading = null;
        }
    }

    function openForgotPassword() {
        failure = null;
        resetSucceeded = false;
        authStore.setSsoError(null);
        resetFlowOpen = true;
    }

    function closeForgotPassword(completed = false) {
        resetFlowOpen = false;
        authStore.clearPendingResetToken();
        resetSucceeded = completed;
        failure = null;
        if (completed) {
            password = '';
            void tick().then(() => usernameInput?.focus());
        }
    }

    function describedBy(fieldMissing: boolean, fieldError: string): string | undefined {
        if (fieldMissing) return fieldError;
        return credentialsRefused ? 'login-error' : undefined;
    }

    /**
     * Say what is missing exactly once. Moving focus to the field at fault makes a screen reader
     * read that field with its message, so that is the announcement whenever focus can move. When
     * the field already has focus nothing would be spoken, and only then the live region speaks.
     */
    async function announceMissing(field: HTMLInputElement | null, messages: string[]): Promise<void> {
        // Emptied first, so the same words after a second submit are a new announcement.
        validationSummary = '';
        // The messages and their aria-describedby are in the page before focus lands on the field.
        await tick();
        if (!field) return;
        if (document.activeElement === field) {
            validationSummary = messages.join(' ');
            return;
        }
        field.focus();
    }

    async function handleSubmit(e: Event) {
        e.preventDefault();
        submitted = true;
        failure = null;
        resetSucceeded = false;
        authStore.setSsoError(null);
        const missing = [
            ...(!username.trim() ? [$_('auth.username_required', { default: 'Enter your username.' })] : []),
            ...(!password ? [$_('auth.password_required', { default: 'Enter your password.' })] : [])
        ];
        if (missing.length > 0) {
            await announceMissing(!username.trim() ? usernameInput : passwordInput, missing);
            return;
        }
        validationSummary = '';

        isLoading = true;

        try {
            await authStore.login(username.trim(), password);
        } catch (err) {
            failure = signInFailure(err);
            isLoading = false;
            if (failure === 'wrong_credentials') {
                // The likeliest fix is retyping the password, so the cursor goes back there.
                passwordInput?.focus();
                passwordInput?.select();
            }
        }
    }
</script>

{#snippet fieldError(id: string, message: string)}
    <p {id} class="mt-1.5 flex items-start gap-1.5 text-sm font-medium text-rose-700 dark:text-rose-300" data-login-field-error>
        <svg class="mt-0.5 h-4 w-4 shrink-0" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="10" cy="10" r="7.5" /><path stroke-linecap="round" d="M10 6v4.5m0 3v.01" /></svg>
        {message}
    </p>
{/snippet}

<main id="main-content" tabindex="-1" class="flex min-h-screen items-center justify-center px-4 py-10 focus:outline-hidden">
    <div class="card-base w-full max-w-sm p-8">
        <div class="mb-8 text-center">
            <img src={APP_ICON_192_URL} alt="" width="56" height="56" class="mx-auto mb-4 h-14 w-14 object-contain" />
            <h1 class="font-display text-2xl font-bold text-slate-900 dark:text-white">
                {showingReset
                    ? $_('auth.reset_heading', { default: 'Reset password' })
                    : $_('auth.signin_heading', { default: 'Sign in' })}
            </h1>
            {#if !showingReset}
                <p class="mt-2 text-sm text-slate-600 dark:text-slate-400">
                    {$_('auth.signin_desc', { default: 'Sign in to manage your feeder.' })}
                </p>
            {/if}
        </div>

        {#if showingReset}
            <PasswordResetForm
                initialToken={authStore.pendingResetToken}
                onComplete={() => closeForgotPassword(true)}
                onCancel={() => closeForgotPassword(false)}
                onClearInitialToken={() => {
                    resetFlowOpen = true;
                    authStore.clearPendingResetToken();
                }}
            />
        {:else}
        {#if resetSucceeded}
            <p class="mb-5 rounded-xl border border-status-ok-line bg-status-ok-soft p-3 text-sm font-medium text-status-ok" data-reset-success>
                {$_('auth.reset_success_signin', { default: 'Your password has been updated. Sign in with your new password.' })}
            </p>
        {/if}
        <!-- Checked here, not by the browser: its "fill out this field" bubble names one field at a
             time, cannot be styled or translated by the app, and disappears on its own. -->
        <form class="space-y-5" onsubmit={handleSubmit} autocomplete="on" novalidate>
            <div>
                <label for="username" class="mb-1.5 block text-sm font-medium text-slate-700 dark:text-slate-300">{$_('auth.username')}</label>
                <input
                    id="username"
                    name="username"
                    bind:this={usernameInput}
                    aria-invalid={usernameMissing || credentialsRefused ? 'true' : undefined}
                    aria-describedby={describedBy(usernameMissing, 'username-error')}
                    aria-required="true"
                    type="text"
                    autocomplete="username"
                    bind:value={username}
                    class="input-base min-h-11"
                    placeholder={$_('auth.username_placeholder')}
                />
                {#if usernameMissing}{@render fieldError('username-error', $_('auth.username_required', { default: 'Enter your username.' }))}{/if}
            </div>
            <div>
                <label for="password" class="mb-1.5 block text-sm font-medium text-slate-700 dark:text-slate-300">{$_('auth.password')}</label>
                <input
                    id="password"
                    name="password"
                    bind:this={passwordInput}
                    aria-invalid={passwordMissing || credentialsRefused ? 'true' : undefined}
                    aria-describedby={describedBy(passwordMissing, 'password-error')}
                    aria-required="true"
                    type="password"
                    autocomplete="current-password"
                    bind:value={password}
                    class="input-base min-h-11"
                />
                {#if passwordMissing}{@render fieldError('password-error', $_('auth.password_required', { default: 'Enter your password.' }))}{/if}
            </div>

            <!-- The one announcement for a submit that left focus where it was. Always present and
                 empty, so words landing in it are announced; never filled when focus moved. -->
            <p class="sr-only" role="status" data-login-validation-summary>{validationSummary}</p>

            <!-- Always present, so the alert is announced the moment a message lands in it. -->
            <div id="login-error" role="alert" data-login-error>
                {#if error}
                    <p class="rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm font-medium text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-200">
                        {error}
                    </p>
                {/if}
            </div>

            <button type="submit" disabled={isLoading || ssoLoading !== null} aria-busy={isLoading} class="btn btn-primary min-h-11 w-full px-4">
                {#if isLoading}
                    <span class="h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white motion-reduce:animate-none" aria-hidden="true"></span>
                    {$_('auth.verifying')}
                {:else}
                    {$_('auth.signin_button', { default: 'Sign in' })}
                {/if}
            </button>

            {#if authStore.passwordResetAvailable}
                <button
                    type="button"
                    onclick={openForgotPassword}
                    disabled={isLoading || ssoLoading !== null}
                    class="btn btn-ghost min-h-11 w-full px-4 text-sm"
                    data-forgot-password-button
                >
                    {$_('auth.forgot_password', { default: 'Forgot password?' })}
                </button>
            {/if}

            {#if authStore.ssoProviders.length > 0}
                <div class="relative flex items-center py-1">
                    <div class="flex-1 border-t border-line"></div>
                    <span class="px-3 text-xs text-muted">{$_('auth.sso_divider', { default: 'Or continue with' })}</span>
                    <div class="flex-1 border-t border-line"></div>
                </div>
                <div class="space-y-2.5" data-sso-providers>
                    {#if authStore.ssoProviders.includes('google')}
                        <button
                            type="button"
                            onclick={() => handleSsoSignIn('google')}
                            disabled={isLoading || ssoLoading !== null}
                            aria-busy={ssoLoading === 'google'}
                            class="btn btn-secondary min-h-11 w-full px-4"
                            data-sso-button="google"
                        >
                            <svg class="h-4 w-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
                                <path fill="currentColor" d="M21.8 12.2c0-.7-.1-1.4-.2-2H12v3.8h5.5c-.2 1.2-1 2.3-2 3v2.5h3.2c1.9-1.7 3.1-4.3 3.1-7.3zM12 22c2.7 0 5-.9 6.7-2.5l-3.2-2.5c-.9.6-2.1 1-3.5 1-2.7 0-5-1.8-5.8-4.3H2.9v2.6C4.6 19.7 8 22 12 22zM6.2 13.7c-.2-.6-.3-1.1-.3-1.7s.1-1.2.3-1.7V7.7H2.9C2.3 9 2 10.5 2 12s.3 3 .9 4.3l3.3-2.6zM12 5.9c1.5 0 2.8.5 3.9 1.5l2.9-2.9C17 2.8 14.7 2 12 2 8 2 4.6 4.3 2.9 7.7l3.3 2.6C7 7.7 9.3 5.9 12 5.9z" />
                            </svg>
                            {ssoLoading === 'google'
                                ? $_('auth.sso_redirecting', { default: 'Opening sign-in…' })
                                : $_('auth.sso_google', { default: 'Sign in with Google' })}
                        </button>
                    {/if}
                    {#if authStore.ssoProviders.includes('github')}
                        <button
                            type="button"
                            onclick={() => handleSsoSignIn('github')}
                            disabled={isLoading || ssoLoading !== null}
                            aria-busy={ssoLoading === 'github'}
                            class="btn btn-secondary min-h-11 w-full px-4"
                            data-sso-button="github"
                        >
                            <svg class="h-4 w-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
                                <path fill="currentColor" d="M12 2C6.5 2 2 6.6 2 12.2c0 4.5 2.9 8.3 6.8 9.6.5.1.7-.2.7-.5v-1.8c-2.8.6-3.4-1.2-3.4-1.2-.5-1.2-1.1-1.5-1.1-1.5-.9-.6.1-.6.1-.6 1 .1 1.5 1 1.5 1 .9 1.5 2.3 1.1 2.9.8.1-.7.3-1.1.6-1.4-2.2-.3-4.6-1.1-4.6-5 0-1.1.4-2 1-2.7-.1-.3-.4-1.3.1-2.7 0 0 .8-.3 2.8 1a9.4 9.4 0 0 1 5 0c1.9-1.3 2.8-1 2.8-1 .5 1.4.2 2.4.1 2.7.6.7 1 1.6 1 2.7 0 3.9-2.4 4.7-4.6 5 .4.3.7.9.7 1.9v2.8c0 .3.2.6.7.5 4-1.3 6.8-5.1 6.8-9.6C22 6.6 17.5 2 12 2z" />
                            </svg>
                            {ssoLoading === 'github'
                                ? $_('auth.sso_redirecting', { default: 'Opening sign-in…' })
                                : $_('auth.sso_github', { default: 'Sign in with GitHub' })}
                        </button>
                    {/if}
                    {#if authStore.ssoProviders.includes('oidc')}
                        <button
                            type="button"
                            onclick={() => handleSsoSignIn('oidc')}
                            disabled={isLoading || ssoLoading !== null}
                            aria-busy={ssoLoading === 'oidc'}
                            class="btn btn-secondary min-h-11 w-full px-4"
                            data-sso-button="oidc"
                        >
                            <svg class="h-4 w-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                                <path stroke-linecap="round" stroke-linejoin="round" d="M15 7a2 2 0 0 1 2 2m4 0a6 6 0 0 1-7.743 5.743L11 17H9v2H7v2H4a1 1 0 0 1-1-1v-2.586a1 1 0 0 1 .293-.707l5.964-5.964A6 6 0 1 1 21 9z" />
                            </svg>
                            {ssoLoading === 'oidc'
                                ? $_('auth.sso_redirecting', { default: 'Opening sign-in…' })
                                : $_('auth.sso_oidc', {
                                      default: 'Sign in with {provider}',
                                      values: { provider: authStore.ssoOidcDisplayName || 'OpenID Connect' }
                                  })}
                        </button>
                    {/if}
                </div>
            {/if}

            {#if authStore.publicAccessEnabled}
                <button type="button" onclick={() => authStore.cancelLogin()} class="btn btn-secondary min-h-11 w-full px-4">
                    {$_('auth.continue_guest', { default: 'Continue without signing in' })}
                </button>
            {/if}
        </form>
        {/if}
    </div>
</main>
