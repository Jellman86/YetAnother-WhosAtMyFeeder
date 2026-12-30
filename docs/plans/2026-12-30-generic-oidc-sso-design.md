# Generic OpenID Connect (OIDC) Owner SSO Design

**Date:** 2026-12-30
**Scope:** Optional generic OpenID Connect (OIDC) single sign-in for YA-WAMF owner access, supporting Authentik, Authelia, Pocket ID, Keycloak, Zitadel, Kanidm, Microsoft Entra ID, and any standard OIDC provider on top of the existing Google and GitHub SSO architecture.

## 1. Threat Model & Invariants

YA-WAMF has a single privileged **Owner** role. Extending SSO to arbitrary owner-configured OpenID Connect providers introduces discovery SSRF, token forgery, algorithm confusion, and claim-splicing risks beyond fixed Google/GitHub endpoints.

Key threats and enforced mitigations:

1. **SSRF & unsafe URLs on owner-configured issuer and discovered endpoints:**
   - `auth.sso_oidc_issuer_url` accepts only `https://` or `http://` (HTTPS strongly recommended in production; HTTP is permitted for local/LAN testing). Embedded credentials, query strings, fragments, control characters, lone UTF-16 surrogates, and `/.well-known/openid-configuration` suffixes are rejected at Settings save (`422`), backup import (`422`), and runtime.
   - Hostnames are normalized through Unicode dot translation and IDNA/ASCII encoding before validation (blocking tricks such as `169。254。169。254`). Cloud metadata and link-local targets are strictly refused on both the configured issuer URL and every discovered endpoint (`authorization_endpoint`, `token_endpoint`, `jwks_uri`, `userinfo_endpoint`): IPv4 link-local `169.254.0.0/16` (including `169.254.169.254`), Alibaba Cloud metadata `100.100.100.200`, IPv6 link-local `fe80::/10`, AWS IPv6 IMDS `fd00:ec2::254`, IPv4-mapped (`::ffff:...`), NAT64 (`64:ff9b::/96`, `64:ff9b:1::/48`), 6to4 (`2002::/16`), and Teredo embedded equivalents, unspecified (`0.0.0.0`, `::`), multicast, obfuscated integer/hex/octal IPv4 forms, and known cloud metadata hostnames (`metadata.google.internal`, `metadata.goog`, `instance-data`).
   - Before every outbound OIDC HTTP call, `sso_service.py` resolves the target hostname via `getaddrinfo` and rejects any response containing a blocked metadata/link-local IP. This stops static DNS-to-metadata entries before `httpx` connects (note that because `httpx` performs its own connection resolution, short-TTL DNS rebinding between the pre-connect check and connect remains a standard TOCTOU boundary unless blocked at the network egress layer).
   - All outbound OIDC discovery, JWKS, token, and UserInfo HTTP calls send `Accept-Encoding: identity`, set `follow_redirects=False`, stream responses through `aiter_bytes()` while enforcing byte caps (`64 KiB` discovery, `256 KiB` JWKS/token/UserInfo) so compressed payloads cannot expand unboundedly in memory, and enforce an overall `asyncio.wait_for` wall-clock deadline.
   - Discovered endpoints from an `https://` issuer must also use `https://` (no scheme downgrade).
   - Discovery enforces strict RFC 8414 / OpenID Connect Discovery 1.0 §4.3 exact issuer equality (`discovery["issuer"] == configured_issuer`), preserving trailing slashes so providers such as Authentik (`/application/o/<slug>/`) match strictly without loosening verification.
2. **ID token cryptographic verification & algorithm confusion:**
   - Every OIDC login cryptographically verifies `id_token` against JWKS fetched from `jwks_uri` (cached with a 5-minute TTL and bounded size, with a single cooldown-guarded refresh on unknown `kid` for key rotation).
   - Only explicit asymmetric JWS algorithms are permitted: `RS256`, `RS384`, `RS512`, `ES256`, `ES384`, `ES512`, `PS256`, `PS384`, `PS512`, and `EdDSA`. Unsigned `alg: "none"`, symmetric `HS*` algorithms, and `kty: "oct"` or non-signature (`use != "sig"`) JWKs are rejected unconditionally.
   - Claims follow OpenID Connect Core 1.0 §3.1.3.7: signature, `exp` (with 60-second leeway), `nbf` (when present), exact `iss` match, `sub` presence, `aud` containing `client_id`, `azp == client_id` whenever `aud` has multiple audiences (or whenever `azp` is present), and constant-time `nonce` match against the 256-bit `nonce` stored in `SsoState` at authorization start.
   - Token endpoint failures log only the HTTP status code and a strict regex-sanitized OAuth `error` code (`^[A-Za-z0-9_.-]{1,64}$`), never `error_description` or credentials.
3. **UserInfo supplementation & subject binding:**
   - When the verified `id_token` already satisfies an allow-list rule (for example a matching `sub:<id>`, `group:<name>`, or verified email), YA-WAMF skips UserInfo entirely so providers returning JWT-encoded UserInfo or `email_verified: false` (such as Authentik 2025.10+) do not break valid group or subject logins.
   - Otherwise, when `userinfo_endpoint` is present and UserInfo can still fill a missing verified email or group claim required by the allow-list, YA-WAMF fetches UserInfo with the ephemeral `access_token` and strictly requires `userinfo["sub"] == id_token["sub"]` (failing closed on mismatch or missing `sub`).
   - `email` and `email_verified: true` are never spliced across different claim sources. Provider access, refresh, and ID tokens are never persisted.
4. **Fail-closed owner identity binding, prefix isolation & revocation:**
   - OIDC SSO is off by default (`auth.sso_oidc_enabled = False`) and keeps the local owner password enabled as a recovery fallback.
   - Enabling or modifying OIDC in Settings requires `auth.enabled`, `auth.password_hash`, a valid `issuer_url`, a non-empty `client_id`, valid scopes containing `openid`, a valid `group_claim`, a non-empty `sso_oidc_allowed_identities` allow-list, and a configured public base URL (`notifications.instance_url`, `public_access.external_base_url`, or `notifications.email.dashboard_url`). Saving unrelated settings (such as `retention_days`) is never blocked if an environment variable left OIDC incomplete, while runtime endpoints continue to fail closed. `sso_oidc_client_secret` is optional so both confidential clients (Authentik, Authelia, Keycloak, Entra ID) and PKCE-only public clients (Pocket ID, Kanidm) work.
   - Standard identity claims (`email`, `email_verified`, `preferred_username`, `sub`, `name`, `given_name`, `family_name`, `nickname`, `picture`, `upn`) are rejected as `sso_oidc_group_claim` so `group:` rules can never alias onto unverified identity attributes.
   - Allow-list entries are strictly partitioned by type (`email`, `sub:`, `group:`, `id:`) and email claims are validated with `is_valid_email_address` before lowercasing so forged claims like `email="sub:owner-uuid"` or Unicode Kelvin-sign folding (`\u212aate@example.com`) can never match across types or fold onto another ASCII email. All comparisons use surrogate-safe UTF-8 `secrets.compare_digest`.
   - Changing `sso_oidc_issuer_url`, `sso_oidc_client_id`, `sso_oidc_group_claim`, removing or changing allow-list entries, or disabling `sso_oidc_enabled` increments `auth.session_version`, revoking existing sessions and in-flight SSO flows.
   - Authorize re-checks OIDC readiness, public base URL, `session_version`, and OIDC binding stability after discovery completes before issuing state; callback and `POST /api/auth/sso/exchange` re-check them again after outbound calls complete.
5. **Secret redaction, issuer-change clearing & status disclosure hygiene:**
   - `sso_oidc_client_secret` is redacted as `"***REDACTED***"` in `GET /api/settings`, preserved across unrelated partial saves, excluded from redacted backups and unsaved Settings drafts, and scrubbed by `diagnostic_redaction.py`.
   - Changing `sso_oidc_issuer_url` without providing a new secret automatically clears any stored `sso_oidc_client_secret` so a secret saved for one provider is never transmitted to another host. Owners can also explicitly clear a saved secret (`auth_sso_oidc_clear_client_secret: true` / **Clear saved secret** button) to switch back to a PKCE-only public client.
   - `GET /api/auth/status` returns `sso_oidc_display_name` only when `"oidc"` is enabled and ready, avoiding disclosure of private provider labels when OIDC is off.

## 2. Module Layout & Outbound Disclosures

- `backend/app/services/sso_policy.py`: pure OIDC setting normalization, URL/SSRF guard, group extraction, allow-list matching, readiness, and revocation policy.
- `backend/app/services/oidc_protocol.py`: pure discovery document validation, asymmetric-only `id_token` verification, and UserInfo claim merging.
- `backend/app/services/sso_service.py`: bounded TTL discovery and JWKS caches, PKCE public and confidential (`client_secret_basic` with `client_secret_post` fallback) token exchange, and conditional UserInfo fetch.
- `backend/app/services/sso_state.py`: stores a 256-bit OIDC `nonce` alongside CSRF `state`, PKCE verifier, `redirect_uri`, and `session_version`.
- `backend/outbound_requests.json` and About disclosures across all 9 locales document browser redirects and server token/JWKS/UserInfo calls to the owner-configured OIDC provider.
