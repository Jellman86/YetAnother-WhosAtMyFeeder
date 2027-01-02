<script lang="ts">
    import { tick } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { confirmPasswordReset, requestPasswordReset, ApiRequestError } from '../api';
    import {
        AUTH_PASSWORD_REQUIREMENTS,
        passwordProblemMessage,
        validateAuthPasswordPolicy
    } from '../auth-password-policy';

    interface Props {
        initialToken: string | null;
        onComplete: () => void;
        onCancel: () => void;
        onClearInitialToken?: () => void;
    }

    let { initialToken, onComplete, onCancel, onClearInitialToken }: Props = $props();

    let stage = $state<'request' | 'confirm'>('request');
    let identifier = $state('');
    let resetCode = $state('');
    let tokenLockedFromLink = $state(false);
    let appliedInitialToken = $state<string | null>(null);
    let newPassword = $state('');
    let confirmPassword = $state('');

    let requestSent = $state(false);
    let busy = $state(false);
    let errorMessage = $state('');
    let identifierError = $state('');
    let tokenError = $state('');
    let passwordError = $state('');
    let confirmError = $state('');

    let identifierInput = $state<HTMLInputElement | null>(null);
    let tokenInput = $state<HTMLInputElement | null>(null);
    let passwordInput = $state<HTMLInputElement | null>(null);
    let confirmPasswordInput = $state<HTMLInputElement | null>(null);

    $effect(() => {
        if (initialToken && initialToken !== appliedInitialToken) {
            appliedInitialToken = initialToken;
            resetCode = initialToken;
            tokenLockedFromLink = true;
            stage = 'confirm';
        } else if (!initialToken) {
            appliedInitialToken = null;
        }
    });

    function switchToConfirm() {
        errorMessage = '';
        tokenError = '';
        passwordError = '';
        confirmError = '';
        stage = 'confirm';
        void tick().then(() => {
            (tokenLockedFromLink ? passwordInput : tokenInput)?.focus();
        });
    }

    function switchToRequest() {
        errorMessage = '';
        identifierError = '';
        tokenError = '';
        passwordError = '';
        confirmError = '';
        requestSent = false;
        resetCode = '';
        tokenLockedFromLink = false;
        onClearInitialToken?.();
        stage = 'request';
        void tick().then(() => identifierInput?.focus());
    }

    function mapRequestError(err: unknown): string {
        if (err instanceof ApiRequestError) {
            if (err.status === 429) {
                return $_('auth.reset_rate_limited', {
                    default: 'Too many reset attempts. Wait a few minutes, then try again.'
                });
            }
            return $_('auth.reset_server_error', {
                default: 'YA-WAMF could not process your password reset request. Try again in a moment.'
            });
        }
        return err instanceof TypeError
            ? $_('auth.login_unreachable', {
                  default: 'Could not reach YA-WAMF. Check that it is running and that this device can reach it, then try again.'
              })
            : $_('auth.reset_server_error', {
                  default: 'YA-WAMF could not process your password reset request. Try again in a moment.'
              });
    }

    function mapConfirmError(err: unknown): string {
        if (err instanceof ApiRequestError) {
            if (err.status === 400) {
                return $_('auth.reset_invalid_or_expired', {
                    default: 'That reset link or code is no longer valid. Request a new password reset email.'
                });
            }
            if (err.status === 422) {
                const tokenRejected = err.validationFields.includes('token');
                const passwordRejected = err.validationFields.includes('new_password');
                if (tokenRejected && !passwordRejected) {
                    return $_('auth.reset_code_invalid', {
                        default: 'That reset code is incomplete or invalid. Paste the full reset code from your email, or request a new reset link.'
                    });
                }
                if (passwordRejected && !tokenRejected) {
                    return $_(AUTH_PASSWORD_REQUIREMENTS.key, { default: AUTH_PASSWORD_REQUIREMENTS.default });
                }
                return $_('auth.reset_code_or_password_invalid', {
                    default: 'Check the reset code from your email and make sure your new password meets the password rules.'
                });
            }
            if (err.status === 429) {
                return $_('auth.reset_rate_limited', {
                    default: 'Too many reset attempts. Wait a few minutes, then try again.'
                });
            }
        }
        return err instanceof TypeError
            ? $_('auth.login_unreachable', {
                  default: 'Could not reach YA-WAMF. Check that it is running and that this device can reach it, then try again.'
              })
            : $_('auth.reset_server_error', {
                  default: 'YA-WAMF could not process your password reset request. Try again in a moment.'
              });
    }

    async function handleRequestSubmit(e: Event) {
        e.preventDefault();
        errorMessage = '';
        identifierError = '';
        const trimmed = identifier.trim();
        if (!trimmed) {
            identifierError = $_('auth.reset_identifier_required', {
                default: 'Enter your username or recovery email address.'
            });
            await tick();
            identifierInput?.focus();
            return;
        }
        busy = true;
        try {
            await requestPasswordReset(trimmed);
            requestSent = true;
        } catch (err) {
            errorMessage = mapRequestError(err);
        } finally {
            busy = false;
        }
    }

    async function handleConfirmSubmit(e: Event) {
        e.preventDefault();
        errorMessage = '';
        tokenError = '';
        passwordError = '';
        confirmError = '';

        const trimmedToken = resetCode.trim();
        if (!trimmedToken) {
            if (tokenLockedFromLink) {
                errorMessage = $_('auth.reset_code_required', { default: 'Enter the reset code from your email.' });
            } else {
                tokenError = $_('auth.reset_code_required', { default: 'Enter the reset code from your email.' });
                await tick();
                tokenInput?.focus();
            }
            return;
        }
        if (trimmedToken.length < 16 || trimmedToken.length > 256) {
            const invalidCodeMessage = $_('auth.reset_code_invalid', {
                default: 'That reset code is incomplete or invalid. Paste the full reset code from your email, or request a new reset link.'
            });
            if (tokenLockedFromLink) {
                errorMessage = invalidCodeMessage;
            } else {
                tokenError = invalidCodeMessage;
                await tick();
                tokenInput?.focus();
            }
            return;
        }

        if (!newPassword) {
            passwordError = $_('auth.password_required', { default: 'Enter your password.' });
            await tick();
            passwordInput?.focus();
            return;
        }

        const policyProblem = validateAuthPasswordPolicy(newPassword);
        if (policyProblem) {
            const msg = passwordProblemMessage(policyProblem);
            passwordError = $_(msg.key, { default: msg.default });
            await tick();
            passwordInput?.focus();
            return;
        }

        if (newPassword !== confirmPassword) {
            const msg = passwordProblemMessage('mismatch');
            confirmError = $_(msg.key, { default: msg.default });
            await tick();
            confirmPasswordInput?.focus();
            return;
        }

        busy = true;
        try {
            await confirmPasswordReset(trimmedToken, newPassword);
            onComplete();
        } catch (err) {
            errorMessage = mapConfirmError(err);
            busy = false;
        }
    }
</script>

{#if stage === 'request'}
    <form class="space-y-5" onsubmit={handleRequestSubmit} novalidate data-password-reset-request>
        <p class="text-sm text-muted">
            {$_('auth.reset_request_desc', {
                default: 'Enter your owner username or recovery email. If a recovery email is configured, YA-WAMF will email a one-time reset link.'
            })}
        </p>

        <div>
            <label for="reset-identifier" class="mb-1.5 block text-sm font-medium text-body">
                {$_('auth.reset_identifier_label', { default: 'Username or recovery email' })}
            </label>
            <input
                id="reset-identifier"
                name="identifier"
                bind:this={identifierInput}
                type="text"
                autocomplete="username"
                aria-invalid={identifierError ? 'true' : undefined}
                aria-describedby={identifierError ? 'reset-identifier-error' : undefined}
                bind:value={identifier}
                class="input-base min-h-11"
            />
            {#if identifierError}
                <p id="reset-identifier-error" class="mt-1.5 text-sm font-medium text-status-fail">{identifierError}</p>
            {/if}
        </div>

        {#if requestSent}
            <p class="rounded-xl border border-status-ok-line bg-status-ok-soft p-3 text-sm text-status-ok" data-reset-sent>
                {$_('auth.reset_request_sent', {
                    default: 'If that account has a recovery email configured, a password reset link has been sent. Check your inbox within 15 minutes.'
                })}
            </p>
        {/if}

        <div id="reset-error" role="alert">
            {#if errorMessage}
                <p class="rounded-xl border border-status-fail-line bg-status-fail-soft p-3 text-sm font-medium text-status-fail">
                    {errorMessage}
                </p>
            {/if}
        </div>

        <button type="submit" disabled={busy} aria-busy={busy} class="btn btn-primary min-h-11 w-full px-4">
            {busy
                ? $_('auth.reset_sending', { default: 'Sending reset link…' })
                : $_('auth.reset_send_button', { default: 'Send reset link' })}
        </button>

        <div class="flex flex-col gap-2">
            <button type="button" onclick={switchToConfirm} class="btn btn-secondary min-h-11 w-full px-4">
                {$_('auth.reset_have_code', { default: 'Enter a reset code' })}
            </button>
            <button type="button" onclick={onCancel} class="btn btn-ghost min-h-11 w-full px-4">
                {$_('auth.back_to_signin', { default: 'Back to sign in' })}
            </button>
        </div>
    </form>
{:else}
    <form class="space-y-5" onsubmit={handleConfirmSubmit} novalidate data-password-reset-confirm>
        <p class="text-sm text-muted">
            {$_('auth.reset_confirm_desc', {
                default: 'Choose a new owner password. Completing the reset signs out all existing sessions.'
            })}
        </p>

        {#if !tokenLockedFromLink}
            <div>
                <label for="reset-token" class="mb-1.5 block text-sm font-medium text-body">
                    {$_('auth.reset_code_label', { default: 'Reset code' })}
                </label>
                <input
                    id="reset-token"
                    name="token"
                    bind:this={tokenInput}
                    type="text"
                    autocomplete="one-time-code"
                    aria-invalid={tokenError ? 'true' : undefined}
                    aria-describedby={tokenError ? 'reset-token-error' : undefined}
                    bind:value={resetCode}
                    class="input-base min-h-11"
                />
                {#if tokenError}
                    <p id="reset-token-error" class="mt-1.5 text-sm font-medium text-status-fail">{tokenError}</p>
                {/if}
            </div>
        {/if}

        <div>
            <label for="reset-new-password" class="mb-1.5 block text-sm font-medium text-body">
                {$_('settings.auth.password', { default: 'New password' })}
            </label>
            <input
                id="reset-new-password"
                name="new_password"
                bind:this={passwordInput}
                type="password"
                autocomplete="new-password"
                aria-invalid={passwordError ? 'true' : undefined}
                aria-describedby={passwordError ? 'reset-password-error' : 'reset-password-help'}
                bind:value={newPassword}
                class="input-base min-h-11"
            />
            <p id="reset-password-help" class="mt-1.5 text-xs text-muted">
                {$_(AUTH_PASSWORD_REQUIREMENTS.key, { default: AUTH_PASSWORD_REQUIREMENTS.default })}
            </p>
            {#if passwordError}
                <p id="reset-password-error" class="mt-1.5 text-sm font-medium text-status-fail">{passwordError}</p>
            {/if}
        </div>

        <div>
            <label for="reset-confirm-password" class="mb-1.5 block text-sm font-medium text-body">
                {$_('settings.auth.password_confirm', { default: 'Confirm password' })}
            </label>
            <input
                id="reset-confirm-password"
                name="confirm_password"
                bind:this={confirmPasswordInput}
                type="password"
                autocomplete="new-password"
                aria-invalid={confirmError ? 'true' : undefined}
                aria-describedby={confirmError ? 'reset-confirm-error' : undefined}
                bind:value={confirmPassword}
                class="input-base min-h-11"
            />
            {#if confirmError}
                <p id="reset-confirm-error" class="mt-1.5 text-sm font-medium text-status-fail">{confirmError}</p>
            {/if}
        </div>

        <div id="reset-confirm-error-alert" role="alert">
            {#if errorMessage}
                <p class="rounded-xl border border-status-fail-line bg-status-fail-soft p-3 text-sm font-medium text-status-fail">
                    {errorMessage}
                </p>
            {/if}
        </div>

        <button type="submit" disabled={busy} aria-busy={busy} class="btn btn-primary min-h-11 w-full px-4">
            {busy
                ? $_('auth.reset_saving', { default: 'Updating password…' })
                : $_('auth.reset_confirm_button', { default: 'Update password' })}
        </button>

        <div class="flex flex-col gap-2">
            <button type="button" onclick={switchToRequest} class="btn btn-secondary min-h-11 w-full px-4">
                {$_('auth.reset_request_new', { default: 'Request a new reset link' })}
            </button>
            <button type="button" onclick={onCancel} class="btn btn-ghost min-h-11 w-full px-4">
                {$_('auth.back_to_signin', { default: 'Back to sign in' })}
            </button>
        </div>
    </form>
{/if}
