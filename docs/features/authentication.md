# Authentication & Access Control

Enable authentication to protect your settings and history with an owner login. You can also
turn on a separate read-only public view to share your detections.

## Overview

- **Owner:** Full access to settings, management, reclassification, and AI tools.
- **Guest (Public):** Read-only access to the dashboard and events (if enabled). No access to settings or actions that incur cost (like AI analysis).
- **Disabled:** Full access for everyone (default for backward compatibility, but not recommended for exposed instances).

## Enabling Authentication

By default, authentication is **disabled** to allow easy first-time setup. To enable it:

1.  Navigate to **Settings → Access & privacy**.
2.  Set a strong password.
3.  Turn on **Sign-in** (the switch in the card's header).
4.  (Optional) Turn on **Public access** (the switch in its card's header) if you want to share your dashboard.

On a fresh installation, YA-WAMF opens the guided setup automatically because
`auth.initial_setup_complete` is false and no password exists. The account step
lets you create the owner account or explicitly continue without authentication
on a trusted network. You do not need to set `AUTH__ENABLED=true` to display the
wizard. Creating a password signs that browser in immediately. Either choice completes first-run
account setup, which cannot later be claimed through the unauthenticated setup endpoint. Reopen
the non-destructive section map from **Settings → Setup wizard**.

The password needs at least 8 characters, with at least one letter and one number, and no more than
72 bytes. Accented and non-Latin letters take more than one byte each. The account fields offer a
password manager the new owner login; the MQTT fields in the connection step do not, so the browser
never fills the owner login in as broker credentials.

With authentication on, an owner who is signed out sees **Sign in**. When public access is also on,
**Continue without signing in** returns to the guest view.

## Changing your login

Changing the owner password or username signs existing sessions out. Sign in again with the new
credentials. Media cookies and unused stream tickets from the old login also stop working;
an already-open live stream closes before delivering another update or heartbeat. Toggling
authentication also revokes previous login sessions. Legacy API keys remain independent.

Ordinary upgrades and unrelated settings saves preserve your login. Connected email and
OAuth integrations keep their encryption keys, so changing your password does not disconnect them.
Importing a configuration backup through Settings cannot restore previously revoked login sessions.

On POSIX systems, saved configuration and newly generated installation secrets use owner-only
file permissions. Saves use an exclusive temporary file and atomic replacement; failed writes
leave the previous configuration intact. Downloaded backups still contain secrets and need
private storage.

## Password Reset

### Self-service password reset (email)

When authentication is enabled, you can opt in to email-based password recovery without needing
shell access to the server:

1. Configure and turn on **Email** under **Settings → Notifications** (either Traditional SMTP or
   Gmail/Outlook OAuth).
2. In **Settings → Access & privacy → Sign-in**, enter a **Recovery email** address and click
   **Save changes**.
3. If you forget your password, open **Forgot password?** on the sign-in screen and enter your
   owner username or recovery email.

Security properties of self-service reset:

- **Non-enumerating, constant-time response:** requesting a reset dispatches matching and SMTP
  delivery in a background task and always returns the same generic `200` message immediately,
  regardless of whether the username or email matches.
- **Short-lived, single-use, hashed tokens:** reset tokens are 32 bytes of OS randomness valid for
  15 minutes, stored in SQLite only as SHA-256 digests bound to the current `session_version`, and
  invalidated as soon as one is redeemed, a new reset is issued, or the owner changes their
  password or recovery email.
- **Password policy and session revocation:** the replacement password must satisfy the owner
  password policy (at least 8 characters, at least one letter and one number, at most 72 UTF-8
  bytes). Completing a reset revokes all existing owner JWTs, media cookies, and unused stream
  tickets across restarts.
- **Rate limits and cooldown:** reset requests are limited to 3 per minute and 10 per hour per
  client address plus a 60-second per-account cooldown; reset confirmations are limited to 5 per
  minute and 20 per hour.
- **Link base URL (Host-header safe):** reset links are included only when a configured public base
  URL (`notifications.instance_url`, `public_access.external_base_url`, or
  `notifications.email.dashboard_url`) is set. When no public base URL is configured, YA-WAMF
  sends a code-only email with no URL so client-supplied `Host` headers can never poison reset
  links; paste the one-time code under **Forgot password? → Enter a reset code** on your feeder's
  sign-in screen.

### Manual recovery fallback (`config.json`)

If email is not configured or cannot be delivered, you can still reset the owner password directly
from the server file system:

1. Access your server through SSH or direct access.
2. Stop YA-WAMF so it cannot overwrite the file while you edit it.
3. Back up the mapped `config/config.json` file.
4. In the `auth` object, set `password_hash` to `null` and
   `initial_setup_complete` to `false`.
5. Start YA-WAMF again.
6. Open the web UI. The setup wizard will ask you to create a new owner password.

Both fields are required. Clearing only `password_hash` on an installation that
has already completed setup does not reopen the wizard.

**Example `config.json` edit:**

```json
{
  "auth": {
    "enabled": true,
    "username": "admin",
    "password_hash": null,
    "initial_setup_complete": false
  }
}
```

## Single Sign-In (Google, GitHub & OpenID Connect)

Optional single sign-in is **off by default** and keeps your local owner password enabled as a
recovery fallback. YA-WAMF supports Google, GitHub, and any standard OpenID Connect (OIDC) provider
such as Authentik, Authelia, Pocket ID, Keycloak, Zitadel, Kanidm, or Microsoft Entra ID.

### Setup (Google & GitHub)

1. Set your feeder's public base URL (**Instance address** under **Settings → Notifications → More
   options**, or **Share Link Base URL** under **Public access**). Single sign-in requires a
   configured `http://` or `https://` base URL without credentials, query strings, or fragments so
   redirect URIs never depend on client-supplied `Host` headers. Sub-path deployments (such as
   `https://example.com/birds`) are supported; single sign-in cookies are scoped to
   `<base-path>/api/auth/sso`.
2. Create an OAuth 2.0 Web application in Google Cloud Console and/or a GitHub OAuth App.
3. Register the exact authorized redirect URI shown under **Settings → Access & privacy → Sign-in →
   Single sign-in**:
   - Google: `<your-base-url>/api/auth/sso/google/callback`
   - GitHub: `<your-base-url>/api/auth/sso/github/callback`
4. In **Settings → Access & privacy → Sign-in → Single sign-in**, enable the provider, paste the
   **Client ID** and **Client secret**, and add at least one allowed owner identity.
5. Click **Save changes**. The **Sign in with Google** and/or **Sign in with GitHub** buttons then
   appear on the sign-in screen.

### Setup (Generic OpenID Connect / OIDC)

1. Set your feeder's public base URL (**Instance address** under **Settings → Notifications → More
   options**, or **Share Link Base URL** under **Public access**).
2. Create an OIDC / OAuth2 client in your identity provider using **Authorization Code** flow with
   **PKCE (S256)** and register the exact redirect URI:
   - `<your-base-url>/api/auth/sso/oidc/callback`
3. In **Settings → Access & privacy → Sign-in → Single sign-in**, turn on **Sign in with OpenID
   Connect** and fill in:
   - **Provider display name:** label shown on the sign-in button (for example `Authentik`,
     `Authelia`, or `Pocket ID`; defaults to `OpenID Connect`).
   - **Issuer URL:** base issuer URL of your provider without
     `/.well-known/openid-configuration`. Strongly prefer `https://` in production. Preserve the
     exact trailing slash your provider emits in its discovery `issuer` field (for example,
     Authentik includes a trailing slash).
   - **OIDC client ID:** client ID issued by your provider.
   - **OIDC client secret (optional):** set this for confidential clients (Authentik, Authelia,
     Keycloak, Microsoft Entra ID), or leave it blank for PKCE-only public clients (Pocket ID,
     Kanidm). To switch a saved confidential client back to PKCE-only mode, click **Clear saved
     secret** and save. Changing **Issuer URL** without entering a new secret automatically clears
     the previously stored secret so it is never sent to a different provider (unless
     `AUTH__SSO_OIDC_CLIENT_SECRET` is set in the container environment, in which case update or
     remove that environment variable before restarting).
   - **OIDC scopes:** defaults to `openid email profile` (must include `openid`). Add `groups` when
     matching by `group:<name>`.
   - **Group claim name:** defaults to `groups` (checked in the ID token and, if still needed to
     satisfy an allow-list rule, in UserInfo). Standard identity and token claims (`aud`, `azp`,
     `email`, `email_verified`, `family_name`, `given_name`, `iss`, `mail`, `name`, `nickname`,
     `picture`, `preferred_username`, `sub`, `unique_name`, `upn`, `username`) cannot be used as
     the group claim name.
   - **Allowed OIDC accounts:** comma-separated verified email addresses (`owner@example.com`),
     subject IDs (`sub:<subject>`), or group names (`group:<group_name>`).
4. Click **Save changes**. The sign-in screen then shows **Sign in with \<display name\>**.

#### Common OIDC provider examples

- **Authentik:** Create an **OAuth2/OpenID Provider** (Confidential, signing key selected,
  Redirect URI `<your-base-url>/api/auth/sso/oidc/callback`). Copy the **OpenID Configuration
  Issuer** URL including its trailing slash, such as
  `https://auth.example.com/application/o/yawamf/`. Authentik 2025.10 and newer send
  `email_verified: false` by default unless you explicitly configure verified email attributes in
  Authentik, so Authentik owners should prefer `group:<group>` (for example
  `group:authentik Admins` or a dedicated feeder group, with scope `openid email profile groups`
  and group claim `groups`) or `sub:<subject_id>` in **Allowed OIDC accounts**.
- **Authelia:** Register a client under `identity_providers.oidc.clients` with
  `authorization_policy: two_factor` (or `one_factor`), `redirect_uris:
  ['<your-base-url>/api/auth/sso/oidc/callback']`, `scopes: ['openid', 'email', 'profile',
  'groups']`, and `require_pkce: true`. Set **Issuer URL** to `https://auth.example.com` (no
  trailing slash) and allow your verified email or `group:<authelia-group>`. Both
  `client_secret_basic` (Authelia's default) and `client_secret_post` work.
- **Pocket ID:** Create an OIDC client with callback URL
  `<your-base-url>/api/auth/sso/oidc/callback`. Enable **Public client (PKCE)** if you want a
  secret-free setup, leave **OIDC client secret** blank in YA-WAMF, set **Issuer URL** to
  `https://id.example.com` (no trailing slash), and add your verified email, `sub:<id>`, or
  `group:<pocket-id-group>` (with scope `openid email profile groups`).
- **Keycloak:** Create an **OpenID Connect** client with **Standard flow** and **PKCE Code
  Challenge Method: S256**, valid redirect URI `<your-base-url>/api/auth/sso/oidc/callback`. Set
  **Issuer URL** to `https://keycloak.example.com/realms/<realm>` (no trailing slash). If matching
  by group, attach a Group Membership protocol mapper emitting claim `groups` (or set **Group claim
  name** to match your mapper).

### Owner identity binding (fail-closed)

YA-WAMF has a single owner role, so configuring OAuth or OIDC credentials alone never lets an
arbitrary account sign in:

- **Explicit allow-list required:** turning on Google, GitHub, or OpenID Connect SSO fails
  validation unless at least one allowed identity is configured. If the allow-list is empty at
  runtime, callbacks fail closed.
- **Google allowed identities:** verified email addresses (`owner@example.com`, requiring
  `email_verified: true` from Google) or stable Google subject IDs (`sub:1234567890`).
- **GitHub allowed identities:** verified email addresses (`owner@example.com`, checked via
  GitHub `/user/emails` with `verified: true`) or immutable numeric GitHub user IDs
  (`id:123456`). Mutable GitHub usernames are never accepted on their own.
- **OpenID Connect allowed identities:** verified email addresses (`owner@example.com`, requiring
  strict boolean `email_verified: true`), explicit subject IDs (`sub:<subject_id>`), or group
  membership (`group:<group_name>` checked against string or list-of-strings values in the
  configured group claim).
- **Cryptographic OIDC verification:** OIDC callbacks verify `id_token` signatures against the
  provider's JWKS using explicit asymmetric algorithms only (`RS256/384/512`, `ES256/384/512`,
  `PS256/384/512`, `EdDSA`), rejecting `alg: none` and symmetric `HS*` tokens. YA-WAMF enforces
  exact `iss`, `aud` (and `azp` when multiple audiences are present), `exp`/`nbf`, and a 256-bit
  per-login `nonce`. When the verified `id_token` already satisfies an allow-list rule (for
  example `sub:<id>`, `group:<name>`, or a verified email), YA-WAMF skips calling UserInfo; when
  UserInfo is needed, `userinfo.sub` must match `id_token.sub` or login fails closed. Cloud
  metadata and link-local addresses (checked both syntactically after IDNA normalization and
  against DNS-resolved IPs before connecting) and HTTPS-to-HTTP endpoint downgrades are blocked.
- **CSRF, PKCE, and token handling:** authorize requests generate a 32-byte random `state` bound
  to an `HttpOnly` browser cookie and PKCE S256 verifier. Callbacks issue a 60-second single-use,
  cookie-bound exchange code delivered in the URL fragment (`#sso_code=`) and swapped via
  `POST /api/auth/sso/exchange`, so session JWTs never appear in URLs or server access logs.
  Provider tokens are used ephemerally in memory and never persisted.
- **Secret redaction and session revocation:** client secrets are returned as `***REDACTED***` in
  Settings API responses, preserved on unrelated partial saves, automatically cleared if you change
  the OIDC issuer URL without entering a new secret, and never written to logs. Turning **Sign-in**
  off automatically turns off Google, GitHub, and OpenID Connect single sign-in so hidden switches
  cannot block later saves or silently reopen when sign-in is turned back on. Disabling an SSO
  provider, removing an entry from its allowed identities, or changing OIDC `issuer_url`,
  `client_id`, or `group_claim` revokes existing owner sessions.

## Public Access (the guest view)

Public Access lets anyone with the link browse your detections while the settings and every
management action stay behind your login.

![Settings → Access & privacy: the Sign-in card switched on, with the profile picture, the owner user name and the new password fields, then Public access switched off](../images/settings-security.png)

- **Enable:** in **Settings → Access & privacy**, turn on **Public access** with the switch in
  its card's header. Sign-in must be on first.
- Guests cannot change settings, delete, hide, or reclassify detections, or start new AI
  Naturalist analysis. They can read analysis you have already run.
- Guests are rate-limited (default **30 requests per minute**) to prevent abuse.

### What a guest can see

Each switch is enforced at the server so a guest cannot bypass it through the API, and a guest is told a
medium is not shared rather than shown a broken image or an error.

| Control | Default | What it decides |
|---|---|---|
| **Show camera names** | On | Guests see each camera's name. Off shows a generic label instead. |
| **Share audio with guests** | On | BirdNET-Go detections, spectrograms, and audio clips. Off means no audio surfaces at all. |
| **Share photographs with guests** | On | Snapshots and thumbnails. Off means visitors see placeholders instead of images. |
| **Share video with guests** | On | Clip playback. Off hides the play button on every record, Explorer card and row, field log row and Garden capture, wherever it is opened. |
| **Allow clip downloads** | **Off** | Whether a guest can save a clip file, rather than only stream it. |
| **Show AI conversation threads** | **Off** | Whether guests can read the AI Naturalist conversation in addition to the summary. |
| **History window (days)** | **Same as retention policy** | How far back the public detection list reaches, capped at 365 days. In custom mode, `0` means today only. |
| **Media window (days)** | **Same as retention policy** | How far back snapshots and clips are served, capped at 365 days. In custom mode, `0` means today only. |
| **Location shown to guests** | **Approximate** | How precisely guest-facing features may use your configured location. |

While the **Garden animals** beta is on, guests also see confirmed Garden animals, under the same
switches and windows as bird detections. Captures waiting for review, dismissed captures and every
Garden review action stay owner-only.

Public history and media windows use **UTC calendar days**, regardless of the server’s `TZ`
setting. “Today only” starts at 00:00 UTC and excludes the next midnight; a custom `N`-day
window starts at 00:00 UTC `N` days ago. Capture times can still be displayed in your local
timezone. Photographs in About and leaderboard portraits follow the same media calendar.

**With the default Keep everything retention policy, both public windows cover 365 days.**
The stored seven-day values apply only when you select custom windows. Check both windows
before sharing your URL.

Location precision defaults to **Approximate**. Choose **Exact** only if you want
guest-facing features to use your precise feeder location.

Live Health readings, system snapshots, per-capture diagnostic logs, legacy diagnostics bundles
and model-evaluation artifacts require owner access even when public viewing is enabled. A shared
history or media window does not grant access to these operational reports. Saved credentials remain
redacted in API responses and are preserved when you save other settings.

Guests get no sign of how busy the computer is. The CPU, accelerator (GPU/NPU) and Disk meters in the sidebar are the
owner's alone, `/api/system-telemetry` and `/api/update-status` refuse anyone else, and without the owner's sign-in `/health`
and `/api/classifier/status` leave out queues, timings and load.

Guests can never request the current live frame from a camera. Header camera previews and
`/api/frigate/camera/{camera}/latest.jpg` always require owner access, even when camera names and
historical media are shared.

### Before you share the link

1. **Enable authentication** even though public access is read-only. Without it, everyone is an
   owner.
2. **Limit the history and media windows** to the shortest span you are happy to publish.
3. **Turn off Show camera names** unless you want them public.
4. **Leave clip downloads off** unless someone actually needs the files.
5. **Set Trusted proxy hosts** so `X-Forwarded-*` headers cannot be spoofed.
6. **Keep the instance behind a single reverse proxy** with HTTPS.
7. **Read your AI output** before publishing it. It is generated text on a public page.

To check the result, open your public URL in a private browser window. A guest session is labelled
**Public view** at the foot of the sidebar, with a **Sign in** button beside it, so you can tell at
a glance which view you are looking at.

### Guest view: troubleshooting

- **Guests see nothing:** confirm **Public access** is on and there are detections within
  the history window. A custom window of `0` shows only today’s detections.
- **Guests see settings:** authentication is disabled. Enable it and set a password.
- **Guests see grey placeholders instead of birds:** **Share photographs with guests** is off, or
  the detection is older than the media window.
- **HTTPS warning appears:** make sure your reverse proxy passes `X-Forwarded-Proto`, and set
  **Trusted proxy hosts** (below).

## Reverse Proxy & Trusted Hosts

If you run YA-WAMF behind a reverse proxy (e.g., Nginx or Cloudflare Tunnel), you should **explicitly set Trusted proxy hosts** in **Settings → Access & privacy → Sign-in → Session & reverse proxy**.

- This tells YA-WAMF which proxy IPs, CIDR ranges, or hostnames/container names are allowed to set `X-Forwarded-*` headers.
- The default is permissive (trusts all proxies) for compatibility with existing installs.
- For Docker setups, container DNS names (e.g., `nginx-rp`, `cloudflare-tunnel`) work when services share a network.
- Hostnames are resolved to IPs at startup. If your proxy IPs change, prefer a stable container name.
- For Cloudflare DNS proxy (no tunnel), use Cloudflare IP ranges and keep them updated.

See [Reverse Proxy Configuration](../setup/reverse-proxy.md) for monolithic, Cloudflare Tunnel and
legacy split examples. Keep a single controlled proxy boundary and confirm HTTPS detection before
sharing the instance.

## Technical Details

Guest history limits apply before paging and counts, including statistics, leaderboards and audio.
Media requests recheck visibility and sharing switches. Hidden or unavailable evidence is not made
public through a cached annotation or upstream fetch. When you hide or delete a record, an open
guest Explorer drops its results, Garden captures and filter counts at once, and shows them loading
until the next scheduled history refresh reads them again. That takes about 11 seconds at the default
limit of 30 requests a minute, and up to about 5 minutes when idle at 1 a minute; a refresh already
running or a retry can make it longer. A record or Garden link still being read then is cancelled
and dropped: it does not open and is not read again. The record search drops its answer and keeps
the guest's text: the guest presses Enter or types to search again, so a narrowing spends none of
their request limit on it. A new capture discards nothing when it arrives: at the next scheduled
refresh the Explorer checks its page while the guest keeps reading, takes out anything no longer
shared, and offers new captures with **Show new captures**. If the guest's live connection
dropped, a removal may have been missed, so a refresh is scheduled when it is back, and that refresh
clears the page before it reads. A refresh that cannot tell whether every capture on the page is
still shared clears and reads the page in the same way. Other guest pages, such as the Dashboard, catch up at that refresh. A
failed refresh clears stale guest rows; very low request limits or several visitors sharing an
address may require a later manual refresh.
Signing out clears owner detail caches. Already downloaded data cannot be recalled from a browser.

- **Token Storage:** Authentication uses JWT (JSON Web Tokens) stored in your browser's Local Storage.
- **Media:** the browser sends the session in an `HttpOnly` cookie for images, clips, and audio.
  The app keeps the session token out of media URLs so it is not copied into URL logs. Only
  read-only media routes and the live stream accept this cookie; it cannot authorise settings
  changes or other writes. The app uses a Bearer header for those requests.
- **Live stream:** the browser's `EventSource` cannot send headers, so the live-update stream is
  opened with a single-use ticket exchanged from the session (`POST /api/auth/stream-ticket`),
  never with the session token in the URL. A ticket expires after 60 seconds and can be redeemed
  once. An unredeemed ticket exposed in a log remains usable until it expires. The stream also
  accepts the session cookie or a Bearer header.
- **Session Expiry:** Sessions are valid for 7 days by default (configurable).
- **Rate Limiting:** Login attempts are limited to 5 per minute and 20 per hour per client address.
- **Legacy API Key:** Older `YA_WAMF_API_KEY` authentication still works (and counts as owner even
  while public access is on as of `v2.27.0`), but it is deprecated and scheduled for removal in `v3.0`.

Guest audio confirmation uses currently visible evidence from the camera's mapped microphones.
Location precision also applies to saved manual-observation pins; owners keep the original coordinates.
