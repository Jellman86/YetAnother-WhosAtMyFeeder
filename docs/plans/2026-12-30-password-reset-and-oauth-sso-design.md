# Self-Service Password Reset and Optional OAuth2 SSO Design

**Date:** 2026-12-30
**Scope:** Multi-user authentication follow-ups (self-service owner password reset via configured Email/SMTP, plus opt-in Google and GitHub OAuth2 owner sign-in).

## 1. Threat Model & Invariants

YA-WAMF has a single privileged role (**Owner**) and an optional read-only **Guest** view. Any compromise of password recovery or SSO grants full control over settings, credentials, deletions, and history.

Key threats and required mitigations:

1. **Account / email enumeration on password reset:** An unauthenticated caller probing usernames or recovery email addresses must not learn whether an identifier exists, whether a recovery email is set, or whether SMTP delivery succeeded.
   - `POST /api/auth/password-reset/request` always returns HTTP 200 with the same generic response body.
   - Identifier comparisons against `auth.username` and `auth.recovery_email` use `secrets.compare_digest`.
2. **Token theft, replay, and brute force:**
   - Reset tokens are generated with `secrets.token_urlsafe(32)` (256 bits of entropy), expire after 15 minutes, and are persisted in SQLite (`password_reset_tokens`) strictly as SHA-256 hex digests (`token_hash TEXT NOT NULL UNIQUE`). Plaintext tokens are never written to disk or logs.
   - Issuing a new reset token invalidates prior unused tokens.
   - Reset links deliver the token in the URL fragment (`/#reset_token=<token>`) rather than a query parameter so reverse-proxy access logs and `Referer` headers never record it. The SPA extracts the token into memory and strips it from `window.location` via `history.replaceState`.
   - Confirming a reset consumes the token atomically (`UPDATE ... WHERE token_hash = ? AND username = ? AND used_at IS NULL AND expires_at > ?`) paired with the config write through `persist_alongside` under `settings_update_lock`. Concurrent confirmations cannot both succeed; if persisting `config.json` fails, the token is not spent and live settings are untouched.
   - Password confirmation enforces the same password policy as initial setup and Settings (`>= 8` characters, at least one ASCII letter and digit, `<= 72` UTF-8 bytes for bcrypt).
   - Successful password reset increments `auth.session_version`, revoking all previously issued owner JWTs, media cookies, unused stream tickets, and open SSE streams.
   - Strict IP rate limits apply to request (`3/minute;10/hour`) and confirm (`5/minute;20/hour`).
3. **Arbitrary Google / GitHub user takeover (critical SSO access-control invariant):**
   - Configuring OAuth client credentials alone must never let any arbitrary Google or GitHub user sign in as Owner.
   - SSO is **off by default** for both providers (`sso_google_enabled = False`, `sso_github_enabled = False`).
   - Explicit owner-configured identity binding is mandatory:
     - **Google:** `sso_google_allowed_identities` accepts verified email addresses (`user@example.com`, matched case-insensitively only when Google userinfo returns `email_verified is True`) or explicit subject IDs (`sub:<google_sub>`).
     - **GitHub:** `sso_github_allowed_identities` accepts verified email addresses (matched only against entries from `GET /user/emails` where `verified is True`, never the unverified profile `email` field) or explicit numeric user IDs (`id:<numeric_id>`). Bare GitHub usernames are rejected because handles can be renamed or recycled.
   - **Fail closed:** If `auth.enabled` is false, `password_hash` is unset, provider is disabled, client ID/secret is missing, allow-list is empty, or the returned email is unverified, SSO fails closed at status discovery, authorization start, and callback.
   - Disabling an SSO provider or removing any identity from its allow-list increments `auth.session_version` to revoke existing owner sessions.
4. **OAuth2 CSRF, Login CSRF, code interception, and open redirects:**
   - Each SSO start generates a 256-bit CSRF `state`, an RFC 7636 PKCE S256 `code_verifier`/`code_challenge` pair, and a random browser nonce stored in an `HttpOnly`, `SameSite=Lax`, `Path=/api/auth/sso` cookie (`yawamf_sso_nonce`, `Secure` over HTTPS, 5-minute TTL).
   - Pending SSO flows are stored in a dedicated, bounded (128 entries), monotonic-TTL (5-minute) in-memory store keyed by `(provider, sha256(state))`, isolated from email/iNaturalist `oauth_states`.
   - `redirect_uri` is always derived server-side from the owner-configured public base URL (`notifications.instance_url`, then `public_access.external_base_url`, then `request.base_url`) and fixed to `/api/auth/sso/{provider}/callback`. Client-supplied redirect URIs are never accepted.
   - Provider access tokens are used ephemerally in memory to read identity and are never persisted.
   - On verified identity match, the callback never puts a JWT in a URL. Instead, it mints a single-use, 60-second exchange code (stored hashed in memory, bound to `session_version` and an `HttpOnly` `yawamf_sso_exchange` cookie) and redirects with HTTP 303 to `/#sso_code=<code>`. The SPA strips the fragment and exchanges the code via `POST /api/auth/sso/exchange` to receive the owner JWT and `yawamf_session` media cookie.
   - Callback failures clear the nonce cookie and redirect with HTTP 303 to `/#sso_error=<fixed_slug>` without reflecting upstream error prose or leaking allow-list contents.
5. **Secret hygiene & redaction:**
   - `sso_google_client_secret` and `sso_github_client_secret` are redacted as `"***REDACTED***"` in `GET /api/settings`, preserved on partial or placeholder `POST /api/settings` saves via `should_update_secret()`, excluded from redacted backups (`OWN_INSTALL_PATHS` covers `auth`), excluded from Settings in-memory unsaved drafts (`SECRET_FIELDS`), and scrubbed by `diagnostic_redaction.py`.
   - Audit logs (`AUTH_AUDIT`) record password reset requests/confirmations/failures and SSO start/success/rejection events without logging tokens, hashes, passwords, or client secrets.

## 2. Database Migration

Single-head, idempotent, reversible Alembic migration `f4a9c2e8b1d0_add_password_reset_tokens.py` revising `e7a1c3b9d2f4`:

- `password_reset_tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash TEXT NOT NULL UNIQUE, username TEXT NOT NULL, expires_at TIMESTAMP NOT NULL, used_at TIMESTAMP NULL, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, requested_ip TEXT NULL)`
- Index `idx_password_reset_tokens_expires_at` on `(expires_at)`.
- Expired tokens are purged on new reset creation and during scheduled `run_cleanup()`.

## 3. Endpoints & Contracts

- `GET /api/auth/status`: adds non-sensitive capability flags `password_reset_available: bool` and `sso_providers: list["google" | "github"]`.
- `POST /api/auth/password-reset/request`: uniform 200 response; rate limited `3/minute;10/hour`.
- `POST /api/auth/password-reset/confirm`: validates password policy, consumes hashed token atomically, updates password hash and `session_version`; rate limited `5/minute;20/hour`.
- `GET /api/auth/sso/{provider}/authorize`: returns `OAuthAuthorizeResponse`, sets `yawamf_sso_nonce` cookie; rate limited `5/minute;20/hour`.
- `GET /api/auth/sso/{provider}/callback`: verifies state + cookie nonce, exchanges code with PKCE `code_verifier`, enforces verified identity allow-list, redirects 303 to `/#sso_code=...` or `/#sso_error=...`.
- `POST /api/auth/sso/exchange`: validates single-use exchange code + `yawamf_sso_exchange` cookie + current `session_version`, sets `yawamf_session` cookie, returns `LoginResponse`.

## 4. Fallback & Privacy Disclosures

- Manual `config.json` password reset remains documented as the offline fallback when Email/SMTP is not configured.
- Outbound hosts (`github.com`, `api.github.com`) and new modules (`app/services/sso_service.py`, `app/services/password_reset_service.py`) are registered in `backend/outbound_requests.json`, with matching disclosure updates in About across all 9 locales.
