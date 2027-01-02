# YA-WAMF API Documentation

This document is a practical map of the YA-WAMF API surface.

## Swagger / OpenAPI docs

Swagger UI (`/docs`) is served directly by the FastAPI process. How you access it depends on your deployment:

| Deployment | Swagger URL |
|---|---|
| **Monolithic container** (recommended) | Not proxied through nginx; access via `docker exec` or a temporary port-forward. From inside the container: `http://127.0.0.1:8000/docs` |
| **Split deployment (legacy)** | `http://localhost:8946/docs` (backend bound to localhost by default) |
| **Direct backend process** | `http://localhost:8000/docs` |

To inspect the schema from a monolith install without modifying docker-compose:

```bash
docker exec yawamf-monalithic curl -fsS http://127.0.0.1:8000/openapi.json | python3 -m json.tool | head -40
```

## Base URLs

- Monolithic container (via nginx): `http://localhost:9852` (maps to internal port 8080)
- Split deployment backend: `http://localhost:8946` (bound to localhost by default)
- Direct backend process: `http://<host>:8000`

All application endpoints are under `/api` except:

- `GET /health`
- `GET /ready`
- `GET /metrics`

## Authentication

Guest media requests return `503` with `Retry-After: 5` when a database error prevents checking
the owner's visibility rules. No cached or upstream media is served before that check succeeds.

YA-WAMF supports:

1. JWT bearer tokens (recommended)
2. Legacy API key (`YA_WAMF_API_KEY`) via `X-API-Key` header or `api_key` query param

### JWT flow

1. Login:

```http
POST /api/auth/login
Content-Type: application/json

{
  "username": "admin",
  "password": "your-password"
}
```

2. Use token:

```bash
# Monolithic deployment (host port 9852):
curl -fsS -H "Authorization: Bearer <token>" http://localhost:9852/api/events
# Legacy split deployment (backend exposed on 8946):
# curl -fsS -H "Authorization: Bearer <token>" http://localhost:8946/api/events
```

### Common responses

| Status | Meaning |
|---|---|
| `401` | Authentication is missing, invalid or expired. |
| `403` | The authenticated role cannot perform this action. |
| `404` | The accessible resource or retained artifact does not exist. |
| `409` | The action conflicts with current state, for example an active model, an incomplete install or an already running evaluation. |
| `422` | The request does not match its schema or allowed values. |
| `429` | A rate limit or upstream AI quota was reached; respect `Retry-After` when present. |
| `503` | Startup, database admission or a required upstream/runtime is temporarily unavailable. |

See each endpoint for additional statuses. A `200` response can still carry a documented
`no_result` or test failure state; automation must inspect the body rather than infer
that an identification was accepted.

Changing owner credentials or toggling authentication revokes previously issued login tokens,
media cookies and unused stream tickets after the settings save succeeds. Existing live streams
close before their next delivery or heartbeat. Unrelated settings changes and ordinary upgrades
preserve sessions. Revocation persists across restarts, including with an environment-provided
signing key, and does not rotate OAuth encryption keys or legacy API keys.

Integration failure responses retain their status and useful reason while redacting configured
credentials and recognized credential-bearing URLs. SMTP and router error logs apply the same
redaction. Successful responses are unaffected.

### Session cookie for media

`<img>`, `<video>` and `<audio>` cannot set an `Authorization` header. The app uses a session
cookie for media requests to keep the session token out of URLs and proxy request logs.

Instead, `POST /api/auth/login` (and first-run setup) also sets an `HttpOnly`, `SameSite=Lax`
cookie named `yawamf_session`, scoped to `/api`, `Secure` when the request arrived over HTTPS,
with the session's own lifetime. **Only read-only media routes and the live stream honour it**:
snapshots, thumbnails, clips, recording clips, clip-thumbnail sprites and VTT, snapshot
candidates, the camera live frame, audio spectrograms and clips, Garden snapshots and saved
crops, manual-observation media, showcase images and videos, and `GET /api/sse`. The cookie
cannot authorise other routes or state-changing requests. Use a Bearer header for authenticated
API calls. `POST /api/auth/logout` clears the cookie.

- `POST /api/auth/session-cookie` (owner, **Bearer only**): attaches the caller's existing session
  as the cookie. The app calls it once on load for a browser that signed in before the cookie
  existed. The cookie itself is not accepted here, so a media-scoped cookie can never widen its
  own reach.
- The deprecated `api_key` query parameter still works on media routes until it is removed in 3.0.

### Stream ticket

`EventSource` cannot set an `Authorization` header. The app exchanges its session for a
single-use stream ticket, keeping the session token out of the URL. A client can open the
stream with a ticket as follows:

```bash
TICKET=$(curl -fsS -X POST -H "Authorization: Bearer <token>" \
  http://localhost:9852/api/auth/stream-ticket | python3 -c 'import sys,json; print(json.load(sys.stdin)["ticket"])')
curl -N "http://localhost:9852/api/sse?ticket=$TICKET"
```

- A ticket is **single-use** and expires **60 seconds** after issue. An unredeemed ticket
  exposed in a log remains usable until it expires.
- It inherits the session's expiry, so the stream still ends when the session would have.
- Only a signed-in session is issued one (`403` for a guest, `401` with no session). A guest does
  not need one: with public access on, the bare `/api/sse` already opens as a guest.
- The server keeps only a hash of each outstanding ticket, bounded to 256 at a time.
- Clients that can send a Bearer header may skip the exchange. The stream also accepts the
  session cookie described above.

### Auth status

- `GET /api/auth/status`: returns auth/public-access capability flags used by the frontend,
  including `password_reset_available` (true only when auth, Email notifications, and a recovery
  email are configured), `sso_providers` (list of configured and enabled SSO providers:
  `google`, `github`, `oidc`), and `sso_oidc_display_name` (sanitized custom OIDC button label when
  `oidc` is enabled and ready, otherwise `null`). For the owner it also carries `avatar_version`
  (null without a profile picture).
- `GET /api/auth/avatar` (owner): the profile picture, a 256 px square JPEG; 404 without one.
- `PUT /api/auth/avatar` (owner, multipart `image`): replaces it. The upload is decoded, turned
  upright, centre-cropped and re-encoded, so no metadata (location included) is kept; 400 for a
  file that is not an image, 413 above 8 MB or 40 megapixels. Returns `avatar_version`.
- `DELETE /api/auth/avatar` (owner): removes it; the account shows its initial again.

### Password reset and OAuth2 SSO

- `POST /api/auth/password-reset/request` (unauthenticated, rate-limited `3/minute`, `10/hour`):
  accepts `{"identifier": "<username or recovery email>"}`. Always returns a uniform `200` message
  immediately without revealing whether the account exists or whether email is configured; matching
  and email dispatch run in a background task with a 60-second per-account cooldown. When the
  identifier matches the owner and Email notifications plus `auth.recovery_email` are configured,
  emails a 15-minute single-use token (stored in SQLite only as its SHA-256 hash, bound to the
  current `session_version`). A clickable link is included only when a configured public base URL
  (`notifications.instance_url`, `public_access.external_base_url`, or
  `notifications.email.dashboard_url`) is set; otherwise a code-only email is sent with no URL.
- `POST /api/auth/password-reset/confirm` (unauthenticated, rate-limited `5/minute`, `20/hour`):
  accepts `{"token": "...", "new_password": "..."}`. Enforces the owner password policy (`422` on
  violation), atomically consumes a valid unexpired token matching the current `session_version`
  (`400` on invalid, expired, superseded, or reused token), updates the password hash, and revokes
  all prior owner sessions.
- `GET /api/auth/sso/{provider}/authorize` (`google`, `github`, or `oidc`, unauthenticated,
  rate-limited): returns `{"authorization_url": "..."}` with PKCE S256, random CSRF `state` (plus a
  256-bit `nonce` for `oidc` after OIDC discovery), and sets a short-lived `HttpOnly` browser nonce
  cookie (`yawamf_sso_nonce`) scoped to `<base-path>/api/auth/sso` from the configured public base
  URL. Returns `400` if the provider is disabled, missing credentials or an
  allow-list, or no configured public base URL is set, and `502` if OIDC discovery cannot reach or
  verify the configured issuer.
- `GET /api/auth/sso/{provider}/callback` (browser redirect from Google, GitHub, or the configured
  OIDC provider): validates the CSRF `state`, browser nonce cookie, and `session_version`, exchanges
  the authorization code with PKCE (and cryptographically verifies the `id_token` against JWKS plus
  optional `sub`-checked UserInfo supplementation for `oidc`), re-checks provider readiness,
  `session_version`, and `auth.sso_<provider>_allowed_identities` after the provider exchange, and
  redirects back to `<base-path>/#sso_code=...` (or `<base-path>/#sso_error=<slug>` on failure)
  with a 60-second single-use cookie-bound exchange code. Turning sign-in off via `POST /api/settings`
  (`{"auth_enabled": false}`) automatically turns off active SSO provider switches so no hidden
  provider state blocks later saves or reopens when sign-in is re-enabled.
- `POST /api/auth/sso/exchange` (unauthenticated, cookie-bound): accepts `{"code": "..."}` together
  with the `yawamf_sso_exchange` cookie set by the callback, re-verifies provider readiness,
  `session_version`, and allow-list membership, consumes the one-time code, sets the media session
  cookie, and returns the owner bearer JWT (`LoginResponse`).

## Health, Readiness, Version, Streaming

- `GET /health`: process + classifier health. The response is not cacheable. It answers `200` to
  everyone, so container checks and uptime monitors need no sign-in, but only the owner gets the full
  report described here (send the bearer token, or run with sign-in off). Anyone else gets `status`,
  `service`, `version`, `startup_warnings`, `startup_instance_id` and `startup_started_at`, and
  nothing about how busy the computer is.
  `video_classifier` includes `pending_by_source`, `oldest_pending_age_seconds_by_source`,
  `active_by_source`, and `active_by_phase`. Source maps
  distinguish `live`, `manual`, and `maintenance`; an empty source has a `null` waiting age.
  `scheduler_pressure` reports cumulative observed pressure/wait seconds and start, relief-start,
  and finish counts. Counters reset with the process and update independently of health polling.
  A finish can include failure or cancellation. These are scheduler observations, not exact
  accelerator utilization or live-request latency; short bursts between checks can be missed.
  `garden_motion_decode` reports how Garden motion recordings decode: `state` (`vaapi`,
  `not_packaged`, `no_render_node`, `probe_failed`, `decode_failed`, or `not_checked` before the
  first check), `decoder` (`vaapi` or `software`), the render `device`, a plain-language `message`,
  `consecutive_fallbacks`, and `software_cameras`: cameras whose recordings decode on the CPU by
  design (B-frames or edit lists) while the GPU works. CPU decode never sets `status=degraded`.
  Existing maintenance-specific fields remain available. See [video queue behaviour](features/video-analysis.md#settings).
  `mqtt.connection_state` is the broker session as measured (`connecting`, `connected`,
  `disconnected`, `not_configured` or `stopped`), and `frigate_api` carries `state`
  (`reachable`, `unreachable` or `unchecked`) and `last_failure` from the latest request made to
  Frigate. `status` is `degraded` while the broker is `disconnected` or `not_configured`, or while
  Frigate's latest request went unanswered: no new detection can arrive or be saved then. It is
  also `degraded` while a startup phase has a warning, the classifier (`ml`) or its live image
  runtime is unhealthy or recovering, the database pool is degraded, the media folder cannot be
  written, the event pipeline is not `ok`, the notification dispatcher has dropped jobs, or MQTT
  handling is backed up or recovering from a stall. A `degraded` report still answers HTTP `200`,
  so read `status` from the body rather than the HTTP code.
  `event_pipeline.snapshot_misses_common` is present when the pipeline is running. It is `true`
  once at least 20 events have started and missing or timed-out snapshots account for at least 5
  drops and 15% of started events since process startup. Health uses this flag to decide when an
  unavailable snapshot becomes an open issue. Timeouts count as faults from the first occurrence.
  `video_classifier.media_misses_common` says the same for automatic video analysis: it is `true`
  once at least 15 of the last 50 automatic runs (live and background, not ones the owner started)
  are measured and Frigate had no event or clip (`event_not_found`, `clip_not_found`,
  `clip_not_retained` or `clip_unavailable`) for at least 5 of them and a quarter or more.
  `video_classifier.media_miss_count` and `video_classifier.media_attempts` give the figures.
  Every automatic run that finishes counts once, whatever its result. The window forgets older
  runs, so the flag turns `false` again once Frigate keeps clips. While automatic video analysis
  is turned off, only background runs are judged. `GET /health` is not typed in the OpenAPI
  document; the same three fields are typed on `AnalysisStatusResponse`, which
  `GET /api/maintenance/analysis/status` returns.
- `GET /ready`: startup readiness (returns `503` until ready, and while a startup warning stands).
  The `503` body is the same report, so `startup_started_at` is still readable from it. This exact
  public path is proxied through the monolithic deployment (and the legacy split frontend, which stopped at `v2.26.5`) and is not cacheable.
- `GET /api/version`: app version metadata.
- `GET /api/update-status` (owner): whether a newer YA-WAMF release exists. A notification only;
  YA-WAMF never updates itself, and the check honours the `system.update_check_enabled` opt-out.
  `checked_at` is the time of the last check that succeeded, or null when none has since the app
  started. When the latest check failed, `error` is `fetch_failed` and `latest_version` and
  `update_available` still come from that last successful check; the app logs the reason (for
  example `timeout`) when the failures start or the reason changes.
- `GET /api/system-telemetry` (owner): one live host-utilization sample. Not cacheable. Visitors are
  refused with `403`, because the figures say how busy the computer is. The sidebar's meters are the
  owner's alone and draw the same figures from the `telemetry` part of the pushed status instead
  (`GET /api/status`).
- `GET /api/system-telemetry/history` (owner): the last thirty minutes of host CPU and accelerator
  load, sampled every five seconds while the app runs, with what this container's own processes
  (the app, each classifier worker, any ffmpeg it spawned) took of it by CPU and memory. Anything
  else on the host is reported only as the remainder and is never named. Not cacheable.
  `accelerators` lists every device that was found, each with a `scope` saying what its number
  covers: `device` is every user of it (an Intel NPU busy counter), `app` is only the work this
  app submitted (GPU engine time, which a container can read for its own processes and no
  others). A device that is present but publishes no readable counter carries `unreadable`
  instead of a number. Each point's `accelerators` map holds one percentage per device id;
  `accelerator` and `accelerator_percent` remain as the single series the sidebar graph draws.
- `GET /api/sse`: Server-Sent Events stream. Opens with a Bearer header, with a single-use
  `?ticket=` from `POST /api/auth/stream-ticket`, or as a guest when public access is on. The
  session token is **not** accepted in the query string; see [Stream ticket](#stream-ticket).
  An owner stream sends the status snapshot as `{"type": "status", "data": <snapshot>}` right
  after `connected`, again within about a second of any change, and otherwise every 15 s with
  fresh figures. The snapshot is the body of `GET /api/status`. Guests never receive it. A
  stream that falls so far behind that the server stops queueing messages for it is closed, so
  the page reconnects and starts again from a fresh snapshot instead of trusting heartbeats alone;
  the UI also treats a status as out of date once 90 s pass without one (counted from the
  last accepted snapshot, or from sign-in before the first), says so, and reads `GET /api/status`
  until one arrives. Reconnecting does not restart that count.
- `GET /api/status` (owner): the one status reading the shell, Health, the Dashboard and
  Settings › Identifying birds all show, so none of them can disagree. Not cacheable. It holds:
  - `overall`: `state` (`ok`, `degraded` or `unknown`, the same judgement as `/health`'s
    `status`) and `cause`, the first thing to fix, with the `subsystem` it belongs to.
  - `subsystems`: one verdict each for `mqtt`, `frigate`, `classifier`, `finder`, `audio`,
    `storage` and `notifications`, with `state` (`ok`, `degraded`, `error`, `off` for a part
    switched off, `unknown` for one not yet measured) and a `cause` code the page words, such as
    `disconnected`, `unreachable`, `cameras_offline`, `cpu_fallback`, `not_writable`,
    `nothing_heard` or `none_enabled`. A chosen identification model whose files are not on the
    install is `classifier` `error` `model_missing` (the same rule as the Models status line,
    `identification_readiness`), even before the runtime has reported; it makes `overall`
    `degraded` with that cause. A chosen bird finder that is not downloaded is `finder`
    `degraded` `not_downloaded`, judged on the chosen finder even when an installed one stands in
    (`crop_detector.chosen_installed` in the classifier status). A finder is optional and never
    bundled, so this cause alone leaves `overall` as it was. `audio` is `ok` `hearing_unlinked` when
    calls arrive but no watched camera is linked to a microphone, so no call can confirm a visit; it
    is a notice and never changes `overall`.
  - `jobs_summary`: the prominent work as one count (`running`, `queued`, from the lane totals,
    which count every job) and `progress`, set only when every running job counts the same unit
    towards a known total; the banner shows these counts. `jobs` is the
    `GET /api/jobs` snapshot (100 newest items, lane totals over every item) and `analysis` the
    `GET /api/maintenance/analysis/status` reading.
  - `model`: the model in use, the chosen and the running inference provider, whether the chosen
    one fell back, the accelerator check's state, and a `revision` that changes whenever any of
    those or the runtime changes.
  - `connections` (as `GET /api/diagnostics/connections`, addresses and errors redacted),
    `cameras` (per-camera health from Frigate's stats, read at most once a minute; null while
    Frigate does not answer), `telemetry` (the latest host sample), `version`,
    `startup_instance_id`, a `revision` that rises with every material change,
    `diagnostics_revision`, which moves when the server records a fault, `incident_revision`,
    which moves whenever an incident can open or close (a verdict, a recorded fault, a video
    breaker opening or closing, the finder or live classifier recovering; every owner page reads
    the incident workspace again when it moves), and `health_revision`, which also follows the
    pipeline's running totals (Health reads its workspace again when it changes; the totals alone
    do not cause a push).
  The snapshot carries no secret: every field is a declared state, count, model name or redacted
  address, and free text (a job's phase and error, the queue's message, the provider's fallback
  reason) is cleaned of configured secrets, credential URLs and `name=value` tokens. The same
  cleaning applies to `GET /api/jobs`. The server reads it only while a stream is open, so an idle install with no page open
  does no extra work.

## Endpoint Map

This is the current route map (grouped). Use OpenAPI for full schemas.

### Authentication

- `POST /api/auth/login`
- `GET /api/auth/status`
- `POST /api/auth/initial-setup`: available only while
  `auth.initial_setup_complete=false` and no password exists. Enabling auth requires a
  password and returns `access_token`, `token_type`, `username`, and
  `expires_in_hours` so the first-run UI can continue across the newly protected API
  boundary. Skipping auth returns those session fields as `null`. Once either choice
  succeeds, later calls are rejected and authentication changes use the owner-only
  Settings API.
- `POST /api/auth/logout`
- `POST /api/auth/password-reset/request`
- `POST /api/auth/password-reset/confirm`
- `GET /api/auth/sso/{provider}/authorize`
- `GET /api/auth/sso/{provider}/callback`
- `POST /api/auth/sso/exchange`
- `POST /api/auth/stream-ticket` (owner): single-use, 60-second ticket that opens `GET /api/sse`; see [Stream ticket](#stream-ticket).
- `POST /api/auth/session-cookie` (owner, Bearer only): sets the media session cookie for an already-signed-in browser; see [Session cookie for media](#session-cookie-for-media).

### Guided setup

- `GET /api/setup/state` (owner; also reachable before auth is enabled): returns
  `ok`, `attention`, or `optional` states for account, connection,
  cameras, classifier, snapshot quality, and integrations. These are saved
  configuration/credential readiness, with three exceptions: running without a password is
  `optional` (`account_auth_disabled`), never `ok`; the connection section reads the
  measured broker and Frigate state from [`GET /api/diagnostics/connections`](#debug-owner);
  and the classifier section reads the model's measured readiness (below).
  Saved values that could not be reached are `attention` with `detail_code`
  `connection_unreachable` and `detail_values.items` (`mqtt`, `frigate`); values measured working
  are `ok` with `connection_connected`; values not measured yet keep `connection_ready`.

  The classifier (`model`) section is derived from the classifier's runtime report, the one
  [`GET /api/classifier/status`](#classifier-and-models) returns, not from the saved model name or from a
  weights file being on disk. The report is read as one of seven readiness states, and a model is
  called ready or running only on positive evidence:

  | Readiness | Meaning | `status` | `detail_code` |
  |---|---|---|---|
  | `checking` | No report could be read yet | `ok` | `model_selected`, or `model_fallback` for the bundled model |
  | `missing` | The model's files are not on this install | `attention` | `model_missing` |
  | `failed` | Installed, and it could not be loaded | `attention` | `model_failed` |
  | `loading` | Installed, and an in-app runtime is still loading it | `optional` | `model_loading` |
  | `ready` | Installed; workers start with the first detection | `ok` | `model_ready` |
  | `running` | Loaded in the app, or running in workers | `ok` | `model_running` |
  | `unknown` | A report arrived and gave no evidence either way | `ok` | `model_selected`, or `model_fallback` |

  `model_selected` and `model_fallback` therefore mean "chosen, not measured": a client should not
  present them as a working model. `detail_values.model` carries the model's name where one is
  known. Two findings come before readiness and are always `attention`: `model_retired` (the saved
  classifier has been retired) and `model_wrong_kind` (a crop detector is saved as the classifier).

### Events

Public event-history and media windows use UTC calendar days. Custom `0` starts at
00:00 UTC and excludes the next midnight; custom `N` starts at midnight UTC `N` days
ago. Public audio, AI access, filter counts, About photographs and leaderboard portraits
use the corresponding shared history/media bounds. A guest's window is intersected with any
dates the request names, so a date or `today` can narrow it but never widen it.
One UTC calendar day is captured per HTTP response, so nested queries, totals and audio
projection cannot switch to another day's evidence midway through a request. The calendar
is released when the response body completes; later requests and background work use a
fresh day. This does not cache sharing preferences.

#### Calendar days and `today`

`start_date` and `end_date` on `GET /api/events`, `GET /api/events/count`, `GET /api/visits`
and `GET /api/visits/{visit_id}/captures` take an ISO date (`2026-11-17`) or the keyword
`today`. Both are calendar days in one zone, chosen in this order:

1. the IANA zone the request's `X-Timezone` header names (`Europe/Madrid`); the web interface
   sends the browser's zone, so its dates are the viewer's days;
2. otherwise the container's `TZ` environment variable, so curl and Home Assistant, which send
   no header, get the instance's day;
3. otherwise UTC.

A header or `TZ` that does not name a real zone is ignored (and logged once), never an error.
Every other day, hour and weekday the API buckets by uses the same zone: `daily-summary`'s
`window=today` and its hour buckets, the review queue's `window=today`, the leaderboard's `span=today`, the timeline's buckets, both activity heatmaps, the
species stats distributions, custom backfill dates and the local time an AI analysis is given.
So a client with no header gets hours in the instance's zone that agree with its day. In a zone
whose offset is not a whole hour (Asia/Kolkata, UTC+5:30), the Leaderboard's timeline and heatmap
group each capture into its own local hour, and the timeline's hour `bucket_start` keeps its
minutes (`2034-03-10T18:30:00Z` is midnight in Kolkata). A half-hour clock change (Lord Howe
Island) leaves a short local hour that starts at the change. A guest's
shared window is applied after the zone is resolved, so no header can widen it. A day runs from local midnight
to the last instant before the next local midnight, so a capture at 23:30 local time belongs to
that day even when it is already the next day in UTC, and a day that changes the clock is 23 or
25 hours long. Both bounds are inclusive. The end day may be at most 365 days after the start
day, so a range holds up to 366 calendar days: a whole calendar year, leap years included. A
longer range is rejected with `400`. Any other word is rejected with `422`.

#### Exact instants

The same four endpoints also take `start_time` and `end_time`: exact instants written as an ISO 8601
date and time with `Z` or a `±HH:MM` offset (`2026-11-24T10:15:30Z`, `2026-11-24T11:15:30+01:00`,
up to six fraction digits), for a window no calendar day states, such as the last 24 hours. A date
alone, a time with no offset, a Unix timestamp or anything else is rejected with `422`, because each
would be read on a clock the caller never named. So is a component out of its range (an hour of 24,
an offset of `+01:60` or `+24:00`) and an instant with no UTC date, such as
`0001-01-01T00:00:00+05:00`. Remember to encode `+` as `%2B` in a URL.

An instant outranks the day on the same side, so `start_time` replaces `start_date` and `end_time`
replaces `end_date`. Both bounds are inclusive, as with days, and keep microseconds. The window is
checked as the caller sent it, before a guest's shared window narrows it: an end before the start,
or an end more than 365 days (of elapsed time, whatever the viewer's zone) after the start, is
rejected with `400`. When one bound is a day and the other an instant, the days are counted on the
viewer's clock instead, so the longest range of days can also be read up to an instant of its last
day. A well-formed window that lies outside a guest's shared window reads nothing:
`GET /api/events` and `GET /api/visits` answer `200` with an empty list, and `GET /api/events/count`
answers `200` with a count of `0`. `GET /api/visits/{visit_id}/captures` answers `404` instead,
because the visit is not available in the window that remains. The Explorer's "Last 24 hours" fixes one pair of instants for each read and sends
it to the visits, the captures, their count, Garden and the heard calls, so every list on the page
covers the same 24 hours.

```bash
# With an owner token, request the first page of today's captures, then the first page of visits.
curl -fsS -H "Authorization: Bearer <token>" \
  "http://localhost:9852/api/events?start_date=today&end_date=today&sort=oldest&limit=500"
curl -fsS -H "Authorization: Bearer <token>" \
  "http://localhost:9852/api/visits?start_date=today&end_date=today&limit=500"
# The captures and their count over an exact 24 hours.
curl -fsS "http://localhost:9852/api/events?start_time=2026-11-24T10:00:00Z&end_time=2026-11-25T10:00:00Z"
curl -fsS "http://localhost:9852/api/events/count?start_time=2026-11-24T10:00:00Z&end_time=2026-11-25T10:00:00Z"
```

When sign-in and public access are both enabled, requests without credentials use guest access.
Guests get at most 50 results per request from `GET /api/events` and `GET /api/visits`. Use `offset`
to read more pages. With sign-in off, requests have owner access. With sign-in on and public
access off, requests without credentials return `401`.

For a day's totals in one request, use `GET /api/stats/daily-summary?window=today`. It counts
visits, captures and species across the full effective window, including any limits set by the
guest history settings. It has no page size limit, and each `top_species` row includes
`last_seen`. See [Statistics](#statistics).

- `GET /api/events` Returns one page of events (`limit` 1 to 500, 50 by default; `offset` skips
  that many). While more events match, the response carries an `X-Next-Offset` header with the
  `offset` for the next page; the last page has none. Guests get at most 50 per page. Captures
  saved in the same instant keep one order (by id). To collect a day while birds are still
  arriving, page with `sort=oldest`: new captures only add to the end, whereas newest-first pages
  shift by one for each capture that arrives between requests.
- `GET /api/events/count` Counts every event matching the same filters, for clients that want
  the total before paging. With `with_visit_count=true` the response also has `visit_count`: the
  visits those captures belong to, grouped by the shared visit rule over every camera and counted
  in the same statement as `count`, so it is never more than `count`. It is `null` when not asked
  for, and with `include_hidden` (hidden and visible records are grouped apart). Grouping the
  period makes it slower than the plain count on a long history: the Explorer's Captures view asks
  for both, draws its list with the plain count, and says "107 captures in 94 visits" when this
  one lands.

Every detection carries `illuminance_lux`: the light level in lux that a configured
[Home Assistant illuminance entity](integrations/home-assistant.md#illuminance-entity) measured
when the detection was first saved, or `null` when nothing was measured. It is a stored
measurement, never derived, and is not rewritten later. Live `detection` and
`detection_updated` stream events carry the same field.

#### Captures held for review

`held_for_review` is `true` on a capture of a species the owner always holds for review, until the
owner confirms, renames or hides it. Such a capture is left out of every list, count, facet, export
and statistic in this document, for owners and guests, except `GET /api/events/review-queue`, the
owner's `unresolved_count`, and an owner's request for that one capture by its `event_id`. A guest's
request for it answers `404`, as for a hidden capture. Live `detection` and `detection_updated`
events carry the field on the owner's stream, so an open page can take the capture out of its lists;
guests receive no name or detail of it. Cleanup and the missing-media policy do not delete it, and it
cannot be sent to iNaturalist (`409`). The species are chosen with
`PUT /api/species/{species_name}/hold-for-review` or `held_species` in `POST /api/settings`.

- `GET /api/explorer/search?q=` searches species, genera, families and orders with
  visible history. It matches scientific names, common names in the reader's language
  and English, and owner name overrides. Matching ignores case, accents and name
  separators. `q` must contain 1 to 100 characters, including at least one non-space
  character; control characters are rejected. `limit` defaults to 8, with a maximum
  of 20. Results contain `taxa`, `truncated` and an optional `record` for an exact
  Frigate event ID or Garden capture ID. Each taxon includes its catalogue `taxon_id`,
  rank, scientific/common names, and separate species and capture counts for birds
  and Garden animals. Closer name matches come first, then more frequent visitors.
  Only confirmed Garden captures in the shared history window are searchable by
  guests. Garden results are absent while the beta is off. Hidden detections are
  absent from species counts; an owner can still find one by its exact event ID.
  Hidden, older private and unavailable records all return `record: null` for
  guests. Camera names are omitted when sharing them is off. The response is
  private and cannot be cached; switching public access off rejects guest searches.
  Search reads the local catalogue and history without external lookups or inference.
- `GET /api/visits` Groups the accessible history before pagination. Accepts `limit` (1 to 500,
  24 by default; guests at most 50), `offset`, `start_date`/`end_date` (calendar days, above) or
  exact UTC `start_time`/`end_time`, which take precedence, `species`, `camera`, `favorites`,
  `audio_confirmed_only`, `only_hidden`, `multiple_species_only`, `owner_confirmed_only` and `sort`
  (`newest`, `oldest`, `confidence`). Returns `visits`, `total` (every matching visit, so a client can tell how many
  pages remain), `capture_total` (every capture those matching visits hold, the sum of their
  `capture_count`s, read in the same statement as `total` and so never fewer) and `gap_seconds`, the visit gap these visits were grouped with. Frigate is asked about each visit's `representative` capture
  only, at most one call per visit on the page. `latest` and `peak_capture` report the photo and
  clip this server holds, with `frigate_event_check: "not_checked"`. Each visit includes
  `visit_id` (its first accessible capture ID), start/end, full `capture_count`, best score, review/audio/owner-confirmation
  state, representative/latest records and owner-only busiest counted capture. Grouping uses
  canonical species, actual camera and an inactivity gap of `visit_gap_seconds` (the owner's
  setting, 60 by default) after the running latest verified event end; historical captures without bounds use capture time. Unknown and manual
  records remain separate. It does not identify individual birds. `owner_confirmed`
  aggregates explicit owner species confirmations from accessible visit members,
  independently of model confidence and matching audio. Another favourite may represent
  the visit. Unresolved names and captures excluded by the active visibility filters
  do not establish confirmation. Access/date/hidden scope is
  applied before grouping; species, favourite, audio and multiple-species matching selects the
  whole accessible visit. A sharing window or correction can change membership and the first id.
- `GET /api/visits/{visit_id}/captures` Rechecks access and history window on every read. Accepts
  the same date/time and hidden scope, plus `limit` (20 by default, maximum 50) and `offset`.
  Returns chronological `captures` and `total`; unavailable visits return 404.

Fresh databases return an empty visit list until captures are saved. Live ingest and backfill
retain valid Frigate event bounds. Backfill can arrive out of order: visit membership and totals
are calculated from saved captures, so earlier captures or longer verified ends can join groups
as an import progresses. Repeated imports preserve original capture IDs and valid stored bounds.
Visit IDs can change when an earlier capture arrives or groups join during backfill.
Grouping and filtering add no model inference. Upgrading existing history does not rescan media;
captures without verified bounds continue to use their stored capture time.

`GET /api/events`, `GET /api/events/count` and `GET /api/visits` accept the owner-only
`multiple_species_only=true` filter. It matches at least two distinct resolved, named species
among visible counted birds in a capture. Aliases of one species and unknown/excluded birds do
not satisfy it. A visit matches if one of its captures qualifies, and under the flag its
`peak_capture` is a qualifying capture (the most counted one), so a client can open the capture
that holds the species. Guest requests ignore the flag.

The same three reads accept the owner-only `owner_confirmed_only=true` filter. A capture matches
when it has `manual_tagged` set and a named species. An owner's species pick or confirmation and
an owner-confirmed upload set it. An owner-requested reclassification does not, and it clears the
flag when the model names a different species. A capture tagged Unknown Bird (or any label shown
as Unknown Bird) confirms nothing. It is the rule the visit's
`owner_confirmed` badge uses. A visit matches when any of its accessible captures in the window
qualifies, and expanding it returns all of its accessible captures. The visit is matched as a
whole, so with `favorites=true` one capture may be the favourite and another the confirmed one.
`GET /api/events` and `GET /api/events/count` judge each capture on its own. Guest requests
ignore the flag and receive the ordinary guest view.

`GET /api/events`, `GET /api/events/count`, `GET /api/visits`,
`GET /api/garden/timeline`, `GET /api/garden/visits` and
`GET /api/garden/visits/{visit_id}/captures` also accept `taxon`, a positive catalogue
taxon ID from the search response. It narrows results to that taxon and the species
beneath it, together with the existing date, camera and access filters. An unknown
taxon or one without matching history returns no matches. This is the catalogue ID,
not an iNaturalist taxon ID. The parameter is optional; existing requests keep their
current behaviour.

- `GET /api/events/filters` Species and camera options, each counted as choosing it would show,
  plus totals for the favourites, audio-matched, video-analysed and (owner) hidden facets. The
  options are every species and camera in the viewer's visible history; with `only_hidden` (owner)
  they are the ones hidden records hold. The counts follow the window (`start_date`/`end_date` or
  `start_time`/`end_time`, as on `GET /api/visits`) and the filters `species`, `taxon`, `camera`,
  `favorites`, `audio_confirmed_only`, `multiple_species_only`, `owner_confirmed_only` and
  `only_hidden`. A facet is never narrowed by its own choice: species counts ignore `species` and
  `taxon`, camera counts ignore `camera`, and each flag total counts the results with that flag
  turned on. Each species is counted with the filter its option's `value` applies, so its count is
  the `total` of `GET /api/visits` or the `count` of `GET /api/events/count` for that `species`
  over the same window and filters. `unit=visits` counts visits by the shared visit rule and reports
  the `gap_seconds` used; `unit=captures` (the default) counts single captures. Counts exclude
  hidden detections unless `only_hidden` is set. For public guests the counts keep the guest's
  history window and never count hidden records, owner-only filters, or cameras and audio not
  shared with guests, so filter metadata cannot reveal older private visits. Counts under a `unit`,
  a window or a filter are read afresh on every request, as the results are. Only an owner's request
  with none of them is kept for up to a minute, as before; the species and camera lists behind every
  answer are kept for up to a minute too. `force_refresh=true` reads both again.
- `GET /api/events/hidden-count` (owner)
- `GET /api/events/new-species` (owner): species that appeared recently with no confirmed
  history, each represented by its latest sighting. Blocked species and species recorded before
  `window_days` in sealed daily totals or lost captures are excluded.
  `max_sightings` (default 3, counting distinct calendar days) and `window_days` (default 14)
  bound what still counts as new, so a single-day burst of misidentifications stays queued as
  one item until reviewed.
- `GET /api/events/review-queue` (owner): everything waiting on a person, for the dashboard's
  **Needs your call**: visible, undecided detections with no species or a score below the naming
  threshold in the window, plus each new species' latest sighting, plus every capture
  [held for review](#captures-held-for-review) whatever its age. `window=rolling` (the default) is
  the last `window_hours` (default 24); `window=today` runs from local midnight (in the zone chosen
  as in [Calendar days](#calendar-days-and-today)) to now. The captures counted are the ones
  `GET /api/stats/daily-summary` counts as `unresolved_count` for the same `window`, over the same
  half-open interval, and `window_start` and `window_end` name the window used. A new species waits
  whenever it was first seen in the last `window_days` and before `window_end` (a sighting at or
  after it is the next read's), in either window, and counts once when it is also a capture waiting
  in the window. Lists the first `limit` (default 12, up to 500), each with its `reason`
  (`unknown_species`, `low_score`, `new_species` or `always_review`), and
  `total` counts everything however many were listed. `unresolved_count` counts captures waiting
  in the window and `additional_new_species_count` counts the remaining new-species entries. Both
  counts come from the same reading and ignore the list limit. `max_sightings`, `window_days`
  and blocked species work as they do for new species.
  The list puts the entries nobody has skipped first, oldest first, then the skipped ones in the
  order they were last skipped (see `defer-review` below). A skipped entry is still counted.
- `POST /api/events/{event_id}/defer-review` (owner): **Skip for now**; send a waiting capture to
  the back of the review queue, on every device. Answers `{"event_id": "…", "deferred": true}`.
  Skipping again moves it behind the captures skipped since. A decided or hidden capture, one dated
  in the future, or one older than the longest supported queue lookback stays unchanged and answers
  `"deferred": false`. A missing capture returns `404`. Deciding, hiding or deleting the capture
  clears the skip, and `undo-decision` restores it with the rest of the capture.
- `POST /api/events/{event_id}/block-species` (owner): block the species shown for one capture.
  Send `expected_category_name` from that capture. On success, the response is the capture as
  **Unknown bird**, waiting for a name. Its media and rejected classification are preserved.
  Captures outside the selected Dashboard window can be opened in Explorer. Other captures
  keep their names. A stale decision returns `409` with the current identification, as does a
  capture that is hidden, named by a person or already unknown. `404` means the capture is gone.
  Removing the block in Settings allows future identifications of the species and leaves the
  capture's current name as saved. The response also carries `undo_token`.
- `POST /api/events/{event_id}/undo-decision` (owner): put a capture back exactly as it was
  before a decision in Needs your call, or a block made from its record. Body:
  `{"undo_token": "…"}`, the `undo_token` that `PATCH /api/events/{event_id}`,
  `POST /api/events/{event_id}/hide` or
  `POST /api/events/{event_id}/block-species` answered with. Only what the decision changed is
  written back: the names and identity, `manual_tagged`, the audio fields, `is_hidden`,
  `video_result_blocked`, the skip the decision cleared and the owner's species choice. A skip made
  after the decision is kept and does not count as a change that refuses the undo. The correction feedback and the rejection
  record the decision added are removed, and so is the blocked-species entry when that block added
  it (a species that was already blocked stays blocked, and so does one a later block of another
  capture relies on). A counted bird renamed with the pick (sent
  with the same `undo_token`) gets its name back. Returns the capture. `409`
  (`code: "decision_changed"`) when anything changed the capture after the decision, such as
  another tab or a finished video result; `410` (`code: "undo_unavailable"`) when the token was
  already used, belongs to another capture, or was lost when the app restarted. Neither writes
  anything. Tokens live in memory and each works once.
- `GET /api/events/{event_id}/classification-status` (owner)
- `PATCH /api/events/{event_id}` (owner). Returns `undo_token`, or `null` when an uploaded video's
  photo followed the corrected species, which an undo could not put back.
- `PATCH /api/events/bulk/manual-tag` (owner)
- `DELETE /api/events/{event_id}` (owner)
- `POST /api/events/{event_id}/hide` (owner). Hides or shows a detection again; returns `undo_token`.
  Send `{"hidden": true}` or `{"hidden": false}` to set that state: when the detection already reads
  that way nothing changes, `status` is `unchanged` and `undo_token` is `null`, so a repeated or stale
  request never flips it back. Needs your call always sends `{"hidden": true}`. Without a body the
  hidden status toggles.
- `POST /api/events/{event_id}/move-to-garden` (owner) records a detection of a declared
  domestic bird (see `garden_domestic_birds`) as a confirmed Garden capture of that bird, with
  the detection's label, score and id as `domestic_route` evidence, and hides the detection in the
  same transaction. It is not deleted: showing it again restores the bird record. Returns
  `{"event_id", "capture_id"}`. `404` for an unknown detection; `409` when Garden is off, the
  detection is hidden, its species is not a declared domestic bird, or Garden already holds the
  Frigate event. Exports already sent for the detection are not withdrawn.
- `POST /api/events/{event_id}/favorite` (owner)
- `DELETE /api/events/{event_id}/favorite` (owner). Both return `archive_state`.
- `GET /api/events/{event_id}/archive` (owner). What the favourite's archive holds: `state`,
  `snapshot_state`, `clip_state`, `bytes`, `error`, `retry_at`.
- `POST /api/events/{event_id}/archive/retry` (owner). Retries a failed archive now.
- `POST /api/events/{event_id}/reclassify` (owner)
- `POST /api/events/{event_id}/second-opinion` (owner). Runs an on-demand second-opinion bird model on the capture's saved snapshot in an isolated worker process without mutating the stored detection. Accepts an optional JSON body `{"model_id": "..."}` or query parameter `model_id` (defaulting to `classification.secondary_model_id`). Returns `event_id`, `model_id`, `model_name`, `runtime`, `provider`, `latency_ms`, `cold_start`, `agrees`, `current_species`, and up to three taxonomy-enriched `candidates` (`label`, `display_name`, `scientific_name`, `common_name`, `taxa_id`, `score`) localized to `Accept-Language`. Pass `Accept: application/x-ndjson` to stream newline-delimited progress frames (`{"type": "stage", "stage": "preparing" | "loading_model" | "classifying" | "comparing", "warm"?: bool}`) followed by a final `{"type": "result", "data": ...}` or `{"type": "error", "status": ..., "detail": ...}` frame; cancelling the stream stops the isolated worker immediately. Returns `400` when no second-opinion model is configured or it matches the active model, `404` when the event is unknown, `409` when the model is not installed on disk, and `503` if the isolated worker fails or times out.
- `POST /api/events/{event_id}/classify-wildlife` (owner)

For owners, each full event row from `GET /api/events` (default, `fields=detail`, or a custom
field list naming them) and each detection nested inside `GET /api/visits` and
`GET /api/visits/{visit_id}/captures` carries model provenance for the current species name:
`model_id`, `model_name`, `model_artifact_id`, and `model_output_index`. `model_id` is the
classifier identifier (for example `bioclip25_inat9025` or `small_birds/eu`), `model_name` is its
human-readable name (falling back to `model_id` for retired or custom models), `model_artifact_id`
is the species catalogue artifact row id when the model was registered in the catalogue, and
`model_output_index` is the raw class index. Historical detections written before this field was
recorded still resolve `model_id` and `model_name` from `model_artifact_id` when present. All four
fields are `null` when the species did not come from a YA-WAMF classifier (for example manual
uploads, Frigate sub-label fallbacks, audio fallbacks, rejected species, or captures the owner
renamed to a different species). Confirming the model's existing species preserves them, and
undoing a rename restores them. Guests never receive these fields (`null` on full rows and stripped
from custom `fields=` projections).

For owners, each event row from `GET /api/events` (default, `fields=detail`, `fields=list`, or a
custom field list naming it) carries `bird_summary`: the localized birds stored for that capture,
read in one batched query per page. `counted` excludes birds the owner excluded, `unknown` counts
counted birds classified as unknown under the configured label policy (including noncanonical taxa),
`excluded` counts exclusions, `species` groups
the counted named birds by their stored (owner-corrected) species, and `hint_only` is true when
every bird came from Frigate's tracked box. Repeated species stay separate observations; they are
birds located in one analysed frame, not unique animals. `null` means no observations are stored,
which is not a measured zero. Guests never receive the field. Other routes that return detections
leave it unset. Each `species` entry carries its catalogue `common_name`, `scientific_name` and
`species_id` when its label resolves, and `null` otherwise. A detection's own `species_id` is the
same catalogue identity, so a client compares the two ids, not labels, to tell whether a counted
bird is the capture's own species.

`PATCH /api/events/{event_id}` accepts `{"display_name": "Blue Tit"}`. A successful response
always includes `manual_tagged: true` and the retained taxonomy fields. If the requested name is
the current species or another known name for the same taxon, `status` is `unchanged`: YA-WAMF
records the human confirmation but preserves the stored display, scientific and common names and
does not create correction feedback. A different species returns `status: "updated"` after the
canonical taxonomy and manual tag have been committed.

A request may also carry `expected_category_name`: the stored identification (`category_name`) the
owner was shown, as the review queue sends it. The change then applies only while the detection
still carries that identification, checked in the same conditional `UPDATE`, so a correction made
elsewhere in the meantime is never overwritten. If the detection already moved to the same species
the owner picked (for example, after background classification finished), YA-WAMF confirms that
identification (`status: "unchanged"`, `manual_tagged: true`) instead of refusing it. Otherwise the
answer is `409` with `detail: {"code": "identification_changed", "message": "This visit was changed
elsewhere. It now reads …", "current": {"display_name", "category_name", "scientific_name",
"common_name", "manual_tagged"}}` and nothing is written. The OpenAPI schema declares this body as
`IdentificationChangedResponse`, so generated clients type it. Without the field, the last write
wins as before; the record's own species picker and `PATCH /api/events/bulk/manual-tag` do not send
it.

An optional `model_id` may be supplied when applying a suggestion produced by a model (such as a
second-opinion check). YA-WAMF stores it as the capture's model provenance and returns the resulting
`model_id`, `model_name`, `model_artifact_id`, and `model_output_index` fields on the response; when
omitted on a rename, prior model provenance is cleared as before.

Event rows and `GET /api/events/{event_id}/classification-status` expose
`video_classification_input_source` when YA-WAMF knows which representation produced the retained
analysis result. Current video values are `full_frame`, `frigate_hint_crop`, `model_crop`, or
`provided_crop`. Snapshot fallbacks use their cache/media source, such as `high_quality_snapshot`,
`high_quality_bird_crop`, `frigate_snapshot`, or `frigate_snapshot_cropped`; an additional
model-driven crop is reported as `snapshot_model_crop` or `snapshot_frigate_hint_crop`. The field is
`null` for historical results that predate provenance tracking; clients must not infer crop state
from image dimensions. A trusted upstream label that won because local image evidence did not
clear policy is reported as `frigate_sublabel` rather than as snapshot or video inference.

For current video runs, event rows and the classification-status endpoint can also expose
`video_classification_diagnostics`. Version 3 records sampled/decoded frame counts, the number of
temporally independent moments, minimum per-frame confidence, final outcome/reason, and per-source
evaluated/confident counts, `confident_coverage_ratio`, `required_supporting_frames`, confident
`top_candidates`, and separate all-score `top_observations`. It also identifies the sparse top-k
median aggregation, five-moment pool limit, and 250 ms de-correlation interval. The matching
requirement is calculated from confident independent votes, not every decoded frame. It is `null`
while work is pending, after a successful result, and for historical runs that predate retained
diagnostics. Candidate evidence explains an abstention; clients must not present it as an accepted
identification. Clients should continue to tolerate version 1 and 2 summaries already stored in the
detections database.

An HQ baseline built from Frigate's regular ended-event snapshot because the clean copy was absent
uses `hq_candidate_frigate_snapshot_fallback`. It is treated conservatively as already cropped: the
ended-event API ignores crop query overrides, so YA-WAMF must not run localisation a second time.

`POST /api/events/{event_id}/reclassify` returns `status: "success"` and `updated: true` only after
the selected result has been persisted. A snapshot strategy with no promotable species returns HTTP
200 with `status: "no_result"`, `updated: false`, and a bounded reason such as
`no_confident_result`, `below_threshold`, `low_confidence`, `blocked_label`, `abstention_label`, or
`invalid_score`, or `non_bird`; the existing species and score are returned unchanged. Media-fetch, decode, and
inference faults remain non-2xx errors.

With `strategy=video`, the request performs temporal analysis whenever a usable video exists. The
source order is complete cached recording, decodable partial cached recording, cached event clip,
then the live Frigate event clip. A snapshot does not short-circuit an available video, but becomes
the final evidence route when video is unavailable, temporal sources abstain, or the consensus
candidate does not clear the configured promotion threshold. The SSE stream emits
`reclassification_strategy_changed` before that fallback.

Video progress arrives as `reclassification_progress` events. `current_frame` of `total_frames` counts
the sampled frames, which is the run's progress; `frame_index` of `clip_total` is where that frame sits
in the clip. `top_label` is the classifier's own label. `top_label_names` names it for a reader, with a
`label`, a `scientific_name` and `common_names` keyed by language code. One event reaches every reader,
so each client picks its own language. A placeholder such as `Unknown` or `Background` has the label
`Unknown Bird` and no names. `top_label_names` is `null` when no local source knows the label or naming
was not possible in time; clients then show `top_label`. Each result in `reclassification_completed`
carries the same object as `label_names`, beside its raw `label`. When the saved record names a
species or an unknown bird, `reclassification_completed` also carries `display_name_names` in the
same shape beside `display_name`, so browser notifications follow each reader's language and naming
preference while custom manual tags keep `display_name` verbatim. After a successful run the first
result is the reading that was saved; a video reading does not always rename the record.

Video `reclassification_completed` events are emitted after photograph work settles. A successful
run can include `photo_outcome`, such as `replaced`, `matching_photo_preserved`,
`manual_selection_preserved`, `owner_identification_preserved`, `primary_identity_preserved`,
`storage_evicted`, `blocked_species`, `media_cache_disabled`, `snapshot_caching_disabled`,
`media_cache_unavailable`, `bird_presence_unconfirmed`, `detector_error`, `classifier_error`,
`inference_deferred`, `frame_extract_failed`, `photo_set_aside` (the photo an interrupted cleanup
set aside is being put back, so the video's photo waits), or `snapshot_replace_failed`. Owner, identity, storage and failure outcomes also enter processing
diagnostics; routine replacements and matching photographs do not. Species success does not imply
a photograph was replaced; existing owner choices remain protected. `bird_presence_unconfirmed`
means no suitable photo had sufficiently confident detector localization inside its bounds.
The current photo remains available, including when the crop detector is absent or disabled.
Species confidence alone is not bird-presence evidence. Photographs are always kept, so
`media_cache_unavailable`, a media folder that cannot be written, is the one storage outcome. Builds
before #622 also reported `media_cache_disabled` and `snapshot_caching_disabled` for the retired
switches, and older builds the combined `disabled_or_no_evidence`, which alone cannot identify the
cause.

A prior photograph retained during replacement can appear among snapshot candidates with
`source_mode: "retained_photo"`, `clip_variant: "retained_snapshot"`, and no frame offset or
classifier prediction. Its `frame_index: 0` is a storage placeholder, not evidence of clip timing.
Regular proxy-fetched JPEGs use `frigate_snapshot_unverified` provenance because camera settings
can change their framing. Full-frame Frigate coordinates must not be reapplied to those bytes.

- `POST /api/events/bulk/delete` (owner): **irreversibly** deletes several detections by Frigate
  event ID in one request. Duplicate and empty IDs are dropped, and an empty list is a `400`. The
  response separates the IDs actually deleted from those that did not exist. This is a hard delete:
  the rows and their cached media are gone. Use `POST /api/events/{event_id}/hide` when you want a
  recoverable soft delete instead.

### Garden animal review

Garden routes use `private, no-store`. All of them require owner access except the read-only
history and photo routes (`visits`, `visits/{visit_id}/captures`, `timeline`, `captures/{capture_id}`,
`{capture_id}/snapshot` and `{capture_id}/crop`). With public access on, a guest reads those under the bird detection rules.
A guest sees confirmed captures only, within the public history window. Camera names read `Hidden`
when they are not shared. `review_token` and `automatic_check` are null. Snapshot, crop and
`clip_event` are null outside the public media window or when photographs or video are not shared.
Photo requests outside those rules return `404`, and guest requests are rate-limited. `GET
/api/auth/status` reports `garden_animals_enabled`. The Frigate clip proxy admits a confirmed Garden
capture's Frigate event as it does a bird detection's, and serves its kept clip first when one
exists. A pending or dismissed Garden Frigate-event capture's clip is streamed from Frigate and never
written to the clip cache. Motion captures expose a synthetic `clip_event` (`garden_<capture_id>`)
when `frigate.clips_enabled` is true, stream or keep the Frigate recording segment (using the
**Full clips** before/after padding when enabled, checked against Frigate person events) with
`Cache-Control: private, no-store`, and are **strictly owner-only**: guests receive
`clip_event: null`, `404` on proxy clip routes, and `403` on `POST /api/video-share`. Capture
responses include `photo_kept` and `clip_kept`: whether YA-WAMF holds its own
checksummed copy of the full photograph or Frigate clip (false for a guest when that media is not
shared). A domestic bird's kept photograph may be YA-WAMF's own copy of the whole frame its bird
model classified, kept when Frigate holds no snapshot for the event; a kept clip is always Frigate's. See [Kept photographs and clips](features/garden-animals.md#kept-photographs-and-clips). Presence and
species identification have separate reviews; `frigate_label` remains an upstream suggestion.

- `GET /api/garden`: `status=pending|confirmed|dismissed`, `limit=1..128` (default 20),
  `offset>=0`; returns `items`, `total`, `limit`, `offset`. Pending items and totals
  omit captures whose photos are known to be unavailable, without changing their
  stored reviews. Confirmed and dismissed history still include them.
  `automatic_check` records a new capture's automatic SpeciesNet assessment:
  `animal|bird|non_animal|uncertain|unavailable`, check time, model/package/photo
  checksums, exact normalized crop, actual CPU device and complete probability
  mass for birds, non-human/non-bird animals, humans, blank/vehicle and other.
  Confident bird or blank/vehicle checks move an untouched pending capture to
  dismissed; person evidence removes it under the existing privacy rules.
  Unknown results and failures stay pending. Owner review/restore overrides
  automation permanently for that capture (`automatic_check_overridden=true`).
  Pre-update captures are not rechecked. With `garden_automatic_naming` on, an
  `animal` check whose top crop prediction reaches `garden_naming_threshold` and whose tracked
  crop has at least 64 pixels on its longest edge (at the 1280-pixel reference frame scale) also
  confirms the capture and saves an accepted `identification` with `automatic=true`,
  in one transaction. Undersized crops that reach the threshold instead record
  `decision_reason="crop_too_small"` and stay `pending` in Needs your call without automatic
  naming. `reviewed_at` stays `null` because no owner reviewed it.
- Garden capture responses name a standing identification from the species catalogue in the
  `Accept-Language` language, falling back to English. A lowercase model name is cased like a
  catalogue name (`domestic dog` becomes `Domestic Dog`); an owner's cased rename is kept as written.
  `scientific_name` is the catalogue's scientific name for that identification, or null.
- `GET /api/garden/visits` returns Garden entries, grouped before pagination.
  `start`/`end`, `camera` and `status` (`reviewable`, `pending`, `needs_review`, `confirmed`, `dismissed`)
  scope eligible captures. `order` is `newest` or `oldest`; `limit` (1–200) and `offset`
  count groups. The response has `visits`, group `total`, `capture_total`, `limit`,
  `offset` and `awaiting_check`. A motion candidate with no automatic check yet, on a camera
  whose checks have progressed within the last 30 minutes, observed within the last 30 minutes,
  is left out of `reviewable` and `pending` (here, in
  `/api/garden/timeline` and in a visit's captures) until its check decides, unless the owner
  has already acted on it. `awaiting_check` counts those held candidates in scope; it is 0 for
  guests. Each visit includes `id`, `kind` (`visit` or `position`), start/end,
  `capture_count` and its latest `representative`. Canonical identity, camera and
  review state separate timed stays; a gap longer than the bird visit gap (`visit_gap_seconds`,
  measured from the previous capture's end time) starts another stay.
  Pending motion proposals retain fixed-anchor position stacks instead of joining by time.
  Optional `page_start`/`page_end` select whole groups by latest capture time after grouping,
  for mixed bird pages. Newest order uses [start,end); oldest order uses (start,end].
- `GET /api/garden/visits/{visit_id}/captures` rechecks the same history scope and
  returns capture `items`, `total`, `limit` and `offset`, newest photo first. `limit`
  is 1–128. Membership is recomputed after reviews, expiry and privacy revocation;
  an unavailable group returns 404. Reads never change reviews. Visit identifiers
  are the first eligible capture and can change when membership changes.
- `GET /api/garden/timeline`: the Explorer's Garden view and review states. Optional `start` and `end` (ISO 8601;
  a time without an offset is UTC; `422` when `start` is after `end`), `camera`,
  `status=reviewable|pending|needs_review|confirmed|dismissed` (default `reviewable`, meaning confirmed plus
  pending with an available photo; blocked captures are never listed),
  `order=newest|oldest` (default newest), `limit=1..200` (default 48) and `offset>=0`. Returns
  the same `items`, `total`, `limit`, `offset` page as `GET /api/garden`. Read-only.
- `POST /api/garden/review-batch`: explicit `ids` (1..128 hexadecimal capture IDs)
  and `action` (`dismiss` or `restore`). Dismiss changes only pending captures;
  Restore changes only dismissed captures with available photos. Returns `updated_ids`
  in request order and `skipped_count` (unique IDs not changed). Confirmed, blocked,
  missing or concurrently changed reviews are skipped. Never confirms presence or
  identification, deletes photos, or applies to future captures.
- `POST /api/garden/{capture_id}/confirm`: move to confirmed history; no body.
  A known unavailable photo returns `409` without changing the review.
- `POST /api/garden/dismiss-captures`: owner-only explicit dismissal, including confirmed
  captures. Send `captures: [{"id": "<32 hex characters>", "review_token": "<64 hex characters>"}]`,
  with 1–128 unique IDs and the opaque `review_token` from each capture response.
  Only unchanged pending or confirmed reviews are dismissed; changed, blocked, missing
  and already-dismissed captures are skipped. Returns `updated_ids` in request order and
  `skipped_count`. Later arrivals are unaffected. History and original model results
  remain, with species review marked dismissed; saved crop previews are removed as on
  single-capture dismissal. A successful change refreshes other owner sessions after commit.
  Returning these captures through `review-batch` with `restore` means pending review,
  not reconfirmed presence or species. No batch confirmation is offered.
- `POST /api/garden/{capture_id}/dismiss`: dismiss a false detection; no body.
- `POST /api/garden/{capture_id}/restore`: return to pending review; no body.
  Frigate captures require an advertised snapshot; motion captures require an
  unexpired stored photo. Known unavailable photos return `409`.
- `GET /api/garden/{capture_id}/snapshot`: a confirmed capture's kept photograph when its bytes
  still match the recorded checksum, otherwise the Frigate or retained motion photograph, `404` when
  missing or rejected. The exact read-only route accepts the owner session cookie
  and uses `private, no-store`; review writes still require an authorization header.

- `GET /api/garden/species?q=fox`: owner-only, beta-gated local species search.
  `q` is 1–120 characters; returns up to 20 `{species_id, name, scientific_name}`
  choices. Searches common/scientific names with the reader's locale and English
  fallback. No model or external service runs. Only complete animal species from
  the pinned Garden catalogue are offered; human/background/higher taxa are excluded.
- `PUT /api/garden/{capture_id}/species`: save an owner species choice for one confirmed
  or pending capture. Body: `{"species_id": 123, "review_token": "<64 hex characters>"}`.
  On a pending capture with an available photo, this confirms presence and saves the owner's
  species in one step (and collects kept media/crops). Use the opaque token from the capture
  response. A stale token, dismissed record, or pending record without a photo returns `409`;
  missing/blocked returns `404`; an unsupported species returns `422`; an unavailable catalogue
  returns `503`. Retained crops or an expired original do not prevent renaming an already
  confirmed capture. The response includes nullable `owner_identification`
  (`species_id`, `name`, `scientific_name`, `changed_at`) separately from unchanged
  model `identification`; `scientific_name` describes the current owner identity.
  No score, model or execution is assigned to the owner's choice. The new identity
  controls visit grouping, marks automation overridden and emits the private history
  refresh after commit. No alert is scheduled or replayed by this action.
- `POST /api/garden/{capture_id}/second-opinion`: owner-only, non-mutating on-demand check
  for a pending or confirmed capture. Body: `{"source": "speciesnet_4.0.3a"|"speciesnet_4.0.3b"|"ai", "provider": "cpu"}`.
  Runs the chosen SpeciesNet model or the configured vision LLM (passing both the animal crop
  and full frame when available) without modifying the capture, returning a summary (for AI)
  and ranked species candidates resolved against the local Garden catalogue (`species_id` when
  matched) so the owner can apply a candidate in one step.
- `DELETE /api/garden/{capture_id}/species?review_token=<64 hex characters>`: remove
  the correction using the current token, returning to the stored model identity
  without inference. Automation remains overridden. Both write routes require header
  authentication; the media cookie cannot authorize them. Ordinary dismissal retains
  owner identity with history, while person revocation and retention purge it.

- `GET /api/garden/notifications`: owner-only, beta-gated delivery status. Returns
  `enabled`, `use_bird_channels`, the explicitly chosen `channels`, `delivery_channels`
  (where an alert would go now from the saved settings), `include_photo`,
  credential-presence booleans in `configured`, and aggregate `attempts` counts
  (`attempted`, `sent`, `failed`, `skipped`). No secrets or message contents are
  returned; private/no-store headers apply. `sent` means provider acceptance, not
  recipient acknowledgement. Reading status sends nothing.
- `GET /api/garden/captures/{capture_id}`: one capture's record, as a Garden alert
  links to it (`capture_id` is 32 hexadecimal characters; anything else returns `422`).
  The owner reads any capture that is not blocked. A visitor reads a confirmed capture
  inside the public history window only, with the same redactions as the timeline;
  anything else returns `404`, and `403` once public access is off. Rate-limited for
  guests; private/no-store headers apply.
- `GET /api/garden/motion`: enabled cameras, catalogue and detector availability,
  shared busy state, `animal_confidence`, collection state/message, last attempted scan/outcome and
  interval/photo limits. `interval_seconds` reports the selected minimum spacing between scan starts:
  five seconds after a completed window with more footage queued, for at most 30 scans in any
  ten minutes, otherwise ten seconds.
  Processing is included, long scans leave at least one second of rest and failures back off
  thirty seconds. This is not a promised capture rate. `catchup_seconds` (600) bounds recording age;
  older footage is skipped, not scanned late; `queue_limit`
  caps each rebuilt camera queue. `queued_windows`, `queue_camera` and
  `queue_checked_at` describe the latest inspected camera, not a live total across
  all cameras. More footage may remain when the queue is full. Refresh to read
  progress; it does not initiate a scan.
- `POST /api/garden/motion/install`: atomically download and checksum-verify the
  101 MB Cedar ONNX detector; no body. `409` if another garden operation is running,
  `503` if the catalogue, download or worker cleanup is unavailable.

- `GET /api/garden/domestic-birds`: the domestic birds an owner can declare: each `key`,
  whether it is `declared`, the catalogue `scientific_names` that stand for it and those names
  resolved to catalogue `species_ids`, so a bird record is matched by exact identity.
- `POST /api/garden/domestic-birds/{bird}/keep` (owner): declares `bird` under Domestic birds
  you keep, when it is not already, and moves that bird's visible bird records to Garden through
  the same path as `POST /api/events/{event_id}/move-to-garden`: each record is hidden, not deleted,
  in the transaction that creates its capture. One request moves at most 500 records, oldest first.
  Returns `{"bird", "declared", "moved", "skipped", "remaining"}`: `declared` is true when this
  request added the bird, `skipped` counts matching records that could not move and stay in bird
  history, and `remaining` counts matches beyond the limit, so repeat the request to move them.
  `422` for a bird that is not a supported domestic bird; `409` when Garden is off.
- `GET /api/garden/identification`: catalogue availability, normalised ISO-3 country,
  per-variant model download status, busy state, `automatic_message` and any worker cleanup error.
  Automatic checks download/verify the tracked-crop model when needed and run
  on the Detection device preference after a host-bound CPU agreement check, with
  CPU fallback and bird/camera priority. Missing boxes never use whole-image inference
  to reject a capture. Unavailable checks retry no sooner than five minutes later.
- `POST /api/garden/models/{variant}/install`: atomically download and verify
  `4.0.3a` or `4.0.3b`; no body. Both files are about 224 MB.
- `POST /api/garden/{capture_id}/check-photo`: body
  `{"image_sha256":"<displayed motion photo SHA-256>","provider":"intel_npu"}`.
  Uses installed `4.0.3a` on an enabled camera's pending retained motion photo;
  no country is required and no download or review write is performed. Returns
  a `bird`, `mammal`, `uncertain` or `unavailable` advisory bound to the photo,
  normalized XYWH crop, model/package checksums, provider, actual devices and
  frame size. Complete bird/non-human-mammal/human/blank/other probability mass
  accompanies usable assessments; human evidence returns `unavailable` with
  `mass: null`. Stale/reviewed/expired/disabled captures and bird priority return
  `404` or `409`; model/provider/deadline/cleanup failures return `503`.
- `POST /api/garden/{capture_id}/identify`: body `{"variant":"4.0.3b","provider":"cpu"}`.
  Providers: `cpu`, `intel_cpu`, `intel_gpu`, `intel_npu`, `cuda`. Requires confirmed
  animal presence, an enabled garden camera, installed model and recognised country.
  Returns the capture with an unreviewed suggestion or unknown result. `409` covers
  bird priority, unavailable prerequisites or a changed capture; `503` covers
  a failed provider, model verification, timeout or worker cleanup.
- `POST /api/garden/{capture_id}/identification/{action}`: `accept` or `dismiss`,
  no body. Acceptance requires an unreviewed identity and the unchanged source photo.
  Group-level identities retain their rank; unknown results cannot be accepted.

Identification metadata includes the canonical `species_id`, model/package/photo
checksums, raw winning `output_index`, country, requested provider, actual devices,
input kind, optional normalized XYWH box, frame size and review state. This belongs
only to garden history. Manual suggestions require acceptance; automatic naming
confirms a bound animal identity at the configured threshold without an owner click.
It does not change the owner's provider preference.


Completed model execution evidence uses `model_id`, `provider`, optional
`requested_provider`, `devices`, `checked_at` and optional `fallback_reason`.
Finder evidence is exposed as `crop_detector.last_execution` in classifier status
and comes from successful in-process inference or an accepted worker result bound
to its current lease. Records for another selected finder are withheld. Garden
checks include optional `execution`, `policy_version`, `decision_reason`,
`domestic_candidate`, `naming_score` and `naming_threshold`; old stored JSON remains readable.
A `below_threshold` decision soft-dismisses an `uncertain` photo without marking it as an owner
review; an `animal` the check is confident is present stays pending for review instead.
`bird_camera` (a bird on a camera watched for birds) and `wild_bird` (a bird the owner does not
keep, on a Garden-only camera) also dismiss. `domestic_candidate` names an undeclared domestic
bird SpeciesNet's top result stands for. Owner overrides, person vetoes and atomic result
comparisons remain in force.

Captures include optional `domestic_route` when the capture is a declared domestic bird:
`domestic_bird`, `origin` (`bird_detection`, `garden_check` or `moved_from_birds`),
`source_label`, `source_scientific_name`, `source_score`, `source_model`, `detection_id` and
`routed_at`. Guests receive it without `source_model` and `detection_id`.


Captures include `source_kind=frigate_event|motion`. Motion captures have no Frigate
event ID. Their `motion_source` binds the requested recording window, returned frame
index/offset, model/input/frame/clip/photo hashes and normalized detector box. The
windows describe the requested Frigate interval; Frigate starts the returned clip at the
keyframe before the requested start, so it can begin up to one 10-second recording segment
early. Samples are taken inside the requested window after that pre-roll, `frame_offset` is
measured from the requested start, person checks include five seconds of padding and displayed
observation times are approximate. A recording that cannot be read (invalid metadata, pixel or
duration limit, over 48 MiB (`size_limit`), a sample that will not decode, an unbounded frame or a
photo too large to keep)
is skipped with its reason and counted per camera for the last hour in
`unreadable_recordings`; it is never retried in a loop and keeps no photo. These
are detector proposals, including possible birds and false positives. Confirmation
requires an unexpired stored photo. The 128-photo budget is capped at 512 KiB per
photo. A new candidate at capacity reclaims the oldest dismissed photos in the same
transaction as storage; duplicate or failed writes preserve them. Pending and
confirmed photos are protected. Reclaimed captures retain dismissed metadata until
expiry and return `snapshot_url=null`; confirm and restore return `409` without
changing the review or identification. Restore remains available while the photo is stored.
The photo budget remains 64 MiB. Clips are temporary; photos expire after three
days and unconfirmed motion captures are removed. Confirmed history survives photo expiry.

`garden_motion_confidence` is a saved settings value from 0.5 to 0.95 (default 0.5).
The equivalent environment override is `FRIGATE__GARDEN_MOTION_CONFIDENCE`.
`garden_automatic_naming` (default `true`, `FRIGATE__GARDEN_AUTOMATIC_NAMING`) and
`garden_naming_threshold` (0.7 to 0.99, default 0.8, `FRIGATE__GARDEN_NAMING_THRESHOLD`)
control automatic naming. Uncertain results below the species threshold are soft
dismissed and restorable; a present animal below it stays pending; failures remain pending for
retry. `garden_domestic_birds` (default `[]`, `FRIGATE__GARDEN_DOMESTIC_BIRDS` as a JSON list)
lists the domestic birds this install keeps: any of `chicken`, `domestic_duck`, `domestic_goose`,
`turkey`, `guinea_fowl`, `peafowl`, `domestic_pigeon` and `quail`. While Garden is on, a declared
bird is a Garden animal on every camera and never a bird detection. Older pending results
without owner overrides are reconsidered once under this policy. Bird and person
thresholds remain separate.
It affects new Cedar animal proposals only, leaving bird and person thresholds intact.
`motion_source.animal_confidence` records the threshold used; legacy photos default
this provenance value to the previous fixed 0.5. A changed threshold interrupts a
pending scan before its proposal or completion cursor is saved.

Settings use `garden_cameras` (default `[]`), `garden_motion_cameras` (default `[]`) and `garden_labels` (default
`["cat", "dog"]`), persisted under `frigate` in the configuration. These are
independent of `cameras`, `camera_roles` and bird `frigate_ingest_labels`.
Motion cameras must also be enabled garden cameras; otherwise they are inactive. When a settings
write includes `garden_cameras` or `garden_motion_cameras`, the server drops any motion camera that
is not a Garden camera before saving.
Motion collection ignores animal event labels and does not perform species identification.
Garden notification settings use flat settings API fields
`garden_notifications_enabled` (default `false`),
`garden_notifications_use_bird_channels` (default `true`: send on the bird channels
that are switched on and configured), `garden_notification_channels` (default `[]`;
`discord`, `telegram`, `pushover`, `email`; used while
`garden_notifications_use_bird_channels` is `false`) and
`garden_notifications_include_photo` (default `true`). A saved configuration without
`garden_notifications_use_bird_channels` keeps its explicit channels when it chose
some and follows the bird channels when it chose none. Only confirmed captures whose
name was accepted in the last five minutes, for sightings up to two hours old,
qualify. See [Garden notification rules](features/garden-animals.md#send-garden-notifications)
for freshness, photos, privacy and durable per-visit attempt semantics.

Garden captures have no bird detection ID and cannot be submitted by bird export APIs.
See [Garden animals](features/garden-animals.md) for retention and prototype limits.

### Manual observations

- `POST /api/manual-observations` (owner; multipart `media`; images up to 25 MiB, videos up to
  250 MiB; returns `202`)
- `GET /api/manual-observations/{draft_id}` (owner)
- `POST /api/manual-observations/{draft_id}/retry` (owner; returns `202`)
- `POST /api/manual-observations/{draft_id}/confirm` (owner)
- `DELETE /api/manual-observations/{draft_id}` (owner; unsaved drafts only)
- `GET /api/manual-observations/{draft_id}/preview` (owner; also supports `HEAD`)
- `GET /api/manual-observations/{draft_id}/media` (owner; also supports `HEAD` and byte ranges)
- `GET /api/manual-observations/{draft_id}/species/{position}/{view}` (owner; `view` is `photo` or
  `scene`; also supports `HEAD`; `404` when no frame localised that suggestion)

These exact read routes accept the owner HttpOnly session cookie so browser image and
video elements can load the draft without tokens in their URLs. Draft identifiers must be
32 lowercase hexadecimal characters. Cookie authentication does not authorize draft status,
upload, retry, confirmation or deletion. Guests cannot read draft media. Preview responses
are private; original media sends `Cache-Control: private, no-store`.

Upload and retry responses expose durable status, progress, model alternatives, inference
provider/model/input provenance, common/scientific taxonomy names, optional extracted GPS
coordinates, and local preview/media URLs. For a video, each suggestion the analysis localised in
a frame also carries `photo_url` (that species' best frame, cropped to the bird), `scene_url` (the
whole frame) and `frame_offset_seconds`; they are null otherwise. The confirmation body accepts optional `latitude` and
`longitude` together plus `location_source` (`image_metadata`, `manual_pin`, or `none` to clear an
extracted location).

Draft responses also carry `captured_at` (UTC ISO-8601, or null) and `captured_at_source`
(`exif`, `video_metadata`, or `none`): when the file itself says it was taken. A photo's time comes
from EXIF `DateTimeOriginal`, then `DateTime`, using `OffsetTimeOriginal`/`OffsetTime` when present.
An EXIF time with no offset is read as local time in the server's configured `TZ` (UTC when unset).
An MP4 or MOV time comes from the movie header's creation time, which the format defines as UTC.
Times before 1990 or more than ten minutes in the future are ignored. The confirmation body's
optional `observed_at` wins; without it the detection uses `captured_at`, and only then the save
time.

Uploading a file the server already holds returns `409` with
`detail: { message, draft_id, event_id }`. `event_id` is the saved observation's ID (open it at
`/events?event={event_id}`), or null while the earlier upload is still an unsaved draft that can be
continued with `GET /api/manual-observations/{draft_id}`.

Confirmation creates a normal
detection with `observation_source: "manual_upload"`; its owner-confirmed species stays distinct
from the retained top classifier result. A saved video's photo is the confirmed species' best frame
when the analysis localised one, and the video's first frame otherwise. A later species correction
through `PATCH /api/events/{event_id}` moves the photo the same way and reports `photo_changed`. Detection responses expose confirmed location as
`observation_latitude`, `observation_longitude`, and `observation_location_source`. Manual media is
served through the canonical snapshot, thumbnail, and clip routes but is excluded from Frigate
reconciliation and BirdNET-Go context lookup.

Reverse proxies must permit a 256 MiB request envelope on the exact upload route to accommodate
multipart overhead and should stream the request body. The backend remains authoritative for the
per-file limits above.

Owner event responses expose nullable `classification_input` and `initial_classification_input`.
Each records `source`, optional `is_cropped`, pixel LTRB `box`, `frame_size` (width, height),
`frame_time` (recording timestamp), `frame_sha256` and `supporting_frames` when known. The current
input follows an accepted replacement; the initial input is immutable. A photograph choice never
rewrites either. Old records remain null. `fields=list` includes current input and `manual_tagged`;
guest projections exclude input evidence. Whole-view names follow the same confidence threshold as
other identifications for `needs_review`, and are excluded from personalization feedback and reranking.

Owner event details also expose nullable `reading_agreement`: whether the capture's video reading
named the same bird as its snapshot reading, compared by catalogue species when the video reading
finishes (#804). It is `agree`, `disagree` or `cannot_compare`; the last covers a reading that names
no catalogued bird, a different video name below the naming floor (the lower of `min_confidence` and
the naming threshold), a species one of the two models cannot name, a first name borrowed from
Frigate's sub-label, and a model the catalogue does not hold. `null` means the stored result has
no comparison. This includes results recorded before this field existed and jobs that finished using
only the fallback snapshot. Scoring a snapshot directly does not replace a stored video result.
Whenever a capture has a non-empty `video_classification_label`, `video_reading` gives the video
reading as `label` (as the model gave it, or `Unknown Bird` for hidden/unknown placeholders),
`scientific_name`, `common_name` and `score` (#1302). When `reading_agreement` is `disagree`,
`snapshot_reading` gives the snapshot reading in the same shape; otherwise `snapshot_reading` is
`null`. The names come from the owner's manual override, the name already held for records of that
species, the species catalogue, local eBird names, or the bundled IOC reference in the reader's
language, so a reading and the record's heading name one species alike (#1321); a reading that
cannot be resolved keeps its stored names (the snapshot, or the event's names on `agree`) or none,
and is shown by its label.
The comparison is evidence for the record. Naming still uses its usual rules. To read
these fields, request an exact `event_id`, use `fields=detail`, or select the fields explicitly.
Guest responses and list projections omit all three.

### Media Proxy and Share Links

- `GET /api/frigate/{event_id}/snapshot.jpg`: YA-WAMF's stored photo of the detection first, so a
  detection Frigate did not retain (`frigate_status: not_retained`) or no longer has still shows
  the photo YA-WAMF classified; Frigate is asked only when YA-WAMF holds none.
- `GET /api/frigate/{event_id}/snapshot/status` (owner; reports the effective best-available policy)
- `GET /api/frigate/{event_id}/snapshot/candidates` (owner)
  - `candidates` leaves out a `model_crop` in which neither model recognised a visitor: its
    `crop_confidence` is below 0.25 and the species model abstained or named nothing it could rely
    on ([the exact rule](features/model-accuracy.md)). The current photo, every protected choice and
    the crop of a counted bird are always included. The crops left out stay stored as evidence, and
    their image routes still work.
  - `current_candidate_id` identifies the saved candidate. `as_recorded_current` is true when
    the original photo is in use. When the current choice is uncertain, the ID is null and
    `as_recorded_current` is false. `current_source` describes provenance and can be shared by
    multiple choices.
  - `protected_photo_choice_ids` contains every choice that the server will refuse to remove as
    the photo in use. It includes `as-recorded` when the original is current or cannot be ruled
    out. An ambiguous choice has no definite current ID, and every possible match stays protected.
    While the camera's own photo is current, an earlier copy holding exactly the same image is not
    protected: the saved photo keeps those pixels, so the copy can be removed.
  - The listing checks the named owner choice against the saved image. Older records use a
    selected row verified against the image, then matching image content, then a single plausible
    candidate with the saved source. When only an archived photo is available, it can still
    protect matching choices. A definite current choice remains visible when an older dismissal
    exists. The listing leaves that dismissal and the saved image intact.
  - `image_url` and `thumbnail_url` are nullable independently when the corresponding cached
    file is missing or empty. Candidate choices and counted bird records remain available.
    Retained media URLs use stable file revisions: reading an unchanged image does not
    change its URL, while replacing it changes its revision. A file can still expire between
    listing and loading; clients must keep a working saved photo and handle media failures.
  - Candidate rows include optional `crop_strategy` provenance (`native`, `frigate_guided`,
    `sliced_2x2`, or `fast_native`) for model-generated crops, and `frigate_final_box` for the
    completed-track clean-snapshot baseline.
  - `birds` lists the individual observations counted from one analyzed full frame. Each row
    includes its box, suggested or corrected species, detector confidence when available, and
    `is_hidden`, and server-derived `is_unknown`. The unknown decision uses the same configured
    label and noncanonical-taxon policy as `bird_summary`, including after an owner correction.
    Names include optional `common_name` and `scientific_name`. `identity_source` is `crop`,
    `visit`, or `manual`; `identity_score` describes that identification and is null for an
    owner-named identity. `classifier_score` describes the retained candidate crop used for that bird.
    A successful contextual retry references its own candidate with `source_mode: model_observation`;
    its `crop_box` describes the classified image, while the bird's box remains the localized detector box.
    An uncertain bird can use the accepted visit identification
    only when its own species guess agrees and the persisted classifier box uniquely matches
    it in the exact retained source frame. Known whole-view input cannot supply this association.
    Legacy records without input evidence retain their existing Frigate-hint association. Known common/scientific aliases share one effective species count;
    ambiguous names remain unresolved. Reads do not rewrite stored crop evidence.
    The eight classified photo crops per frame do not limit the number of counted
    detector boxes. In Intensive scan mode, large high-resolution frames are also scanned in overlapping tiles so distant
    birds occupy more detector pixels. Frigate supplies one tracked-object hint per event; a
    hint-only count can miss other birds, and local detector results can include false positives.
    A fresh snapshot scan can make up to four serial regional detector rechecks for weak crops
    supported by a matching, confidently identified crop within ten seconds in the same clip.
    Rechecks reuse existing frames. Only new same-frame detector evidence changes the count.
    Each confirmed uncertain bird can receive one serial contextual classification attempt, with
    an 80% margin on each side and no overlapping distinct localized bird. The result must agree
    with the original canonical bird species and meet the 65% naming threshold. Its exact scored
    crop is retained under a separate candidate ID. A timeout or disagreement preserves the
    original crop identity and recovered count. These evidence candidates cannot be applied as
    photograph choices or change the main visit identification; original photo scores stay unchanged.
- `GET /api/frigate/{event_id}/birds/scan?candidate_id=...` (owner): scan state for one
  retained whole-frame candidate. Returns `status` (`not_scanned`, `queued`, `running`,
  `completed`, `failed`), `available`, `unavailable_reason`, `error`, nullable `result_count`,
  `retained_previous` and `updated_at`, with `event_id` and `candidate_id`. Reading status does
  not start inference. `completed` with `result_count: 0` means the scan finished without usable
  birds; `not_scanned` is not a zero count. Existing observations may remain after an empty retry.
  Conflicting whole-bird and bird-part regions return `failed` with
  `error: "ambiguous_localization"` and `result_count: null`, preserving all existing
  observations. A species prediction from shared crop context does not resolve that count.
  `count_status` says how far the count is confirmed: `complete` (every detector box was counted
  or ruled out), `incomplete` (`result_count` is a lower bound and `unconfirmed_regions` lists
  boxes that were not counted), or `legacy` (counted by the earlier rule, which counts every
  usable detector box; scans from before this field, and scans by a finder not validated for
  confirmed counts). Each region has `candidate_id`, source-pixel `box`, nullable
  `detector_confidence` and `reason` (for example `shares_counted_pixels`,
  `individuality_unresolved` or `confirmation_unavailable`). `excluded_regions` lists boxes
  checked and judged not a bird. Uncounted regions are never stored as counted birds.
- `POST /api/frigate/{event_id}/birds/scan` (owner): body
  `{"candidate_id": "retained-whole-frame-id", "expected_media_version": "image-revision", "force": false}`. Returns 202 with the same
  status shape. `expected_media_version` is the `v` query value in that candidate's `image_url`;
  an outdated displayed image is rejected rather than scanning replacement pixels. Identical active requests are coalesced; completed identical input is reused
  unless `force` is true. One worker processes the durable queue, capped at 100 pending scans.
  Requires an available bird detector and the exact retained whole frame, never a thumbnail
  or cropped Frigate fallback. The photo and primary species are unchanged; owner-corrected and
  excluded birds keep their existing protection. Returns 404 for a missing capture, 409 for
  unavailable/changed media, a conflicting active scan or reviewed birds on another frame, and
  429 when the queue is full. Changed media is rechecked before publication. Interrupted jobs
  resume after restart. Automatic scans use `media_cache_automatic_multi_bird_scan` (default
  `false`); manual scans work while it is off. Both use `media_cache_bird_scan_mode` effort.
- `PATCH /api/frigate/{event_id}/birds/{bird_id}` (owner): correct one counted bird's `species`
  or set `is_hidden` to exclude or restore it. Send exactly one field per request. A correction
  stays attached to the matched box when HQ candidates are regenerated.
  A species must be a complete known common or scientific name. Partial or ambiguous names return
  HTTP 400. Send the selected `id` from `/api/species/search` to preserve canonical identity.
  With `undo_token` from the capture's species pick, undoing that pick restores this bird too.
- `PATCH /api/frigate/{event_id}/snapshot/candidates/{candidate_id}` (owner). Body:
  `{"dismissed": true}` removes a photo choice; `false` restores it. Pass `candidate_id = "as-recorded"`
  to remove or restore the original Frigate snapshot option. Returns the updated candidate
  list with `photo_hidden` flags and `as_recorded_dismissed`. Source images and bird evidence remain intact. The current chosen
  photo returns 409 until another is chosen; missing choices return 404. Applying a removed choice
  (including `mode: "revert_original"` while `"as-recorded"` is dismissed) returns 409 until restored. Dismissals are tied to image content, so regeneration keeps an
  unchanged removed image excluded while a genuinely changed image can become a new choice.
  - Optional `companion_candidate_ids` (up to 16) names the other framings behind the same
    displayed choice, for example a frame's detector crop, camera crop and whole scene. They are
    removed or restored with `candidate_id` in one transaction. When `dismissed` is `true` and any
    named choice is currently in `protected_photo_choice_ids`, including `as-recorded`, the
    request returns 409 without changing the choices. Every named candidate must be a photo choice
    of the same frame (`clip_variant` and `frame_index`) of this capture. Empty
    strings in `companion_candidate_ids` and lists of more than 16 companions return 422; a
    whitespace-only or repeated ID, a candidate of another frame, an evidence-only
    `model_observation` candidate, and companions for `"as-recorded"` or an earlier photograph
    (`retained_photo`) return 400; a candidate of another capture returns 404. Omitting the field
    behaves as before.
  - Optional `expected_content_identities` (restore only; up to 17 entries) maps every candidate ID
    named in the request (`candidate_id` plus any `companion_candidate_ids`) to the
    `content_identity` its removal was bound to. Restoring then clears only a removal of those
    pixels, so an Undo never clears a later removal of replacement pixels. Empty strings or more
    than 17 entries return 422; sending the field with `dismissed: true`, or sending an empty,
    partial, or extra-key map, returns 400. Omitting the field performs an unconditional restore.
    Restoring a candidate that is not removed succeeds and changes nothing.
  - The response adds `changed_dismissals`: the `{candidate_id, content_identity}` removals this
    request created, or cleared when restoring. A removal that already stood is not listed, so
    restoring exactly these undoes the request and leaves earlier removals in place.
- `GET /api/frigate/{event_id}/snapshot/candidates/{candidate_id}/thumbnail.jpg` (owner): the
  small chooser thumbnail for one candidate.
- `GET /api/frigate/{event_id}/snapshot/candidates/{candidate_id}/image.jpg` (owner): the retained
  full-resolution candidate, for the large preview.
- `POST /api/frigate/{event_id}/snapshot/apply` (owner): makes one photograph the capture's main
  photograph. The body is `{mode, candidate_id}`: `mode: "candidate"` with a `candidate_id` from the
  candidates list, or `mode: "revert_original"` for the photograph as recorded (Frigate's snapshot,
  or the uploaded photo of a manual observation). The chosen image is read and decoded before it
  replaces the cached snapshot. Success returns the snapshot status with `status: "applied"`,
  `applied_mode` and `applied_candidate_id` (`null` for `revert_original`).
  - `400`: the event ID is not valid.
  - `404`: the candidate is not listed for this capture, or the original photograph is no longer
    available (Frigate no longer returns it, or the upload is missing).
  - `409`: the choice was removed and must be restored first; the candidate's retained image is
    missing; the image cannot be decoded; or the replacement could not be saved. The missing and
    undecodable cases are refused before the cached snapshot is touched. When saving fails, the
    previous photograph and its owner-choice marking are left as they were.
  - Once the save starts it finishes, with the capture's selected candidate, even if the request is
    cancelled. The owner-choice marking is written before the new photograph, so an interrupted save
    never leaves the new photograph unprotected.
  - The applied photograph is held as the owner's choice. Automatic snapshot writes, the
    per-species limit, the storage limit and age cleanup keep it (its clips, previews and other
    photo choices can still be removed) until the owner chooses again or a regeneration replaces it.
    Deleting the capture from history removes it.
- `GET /api/frigate/{event_id}/snapshot/original.jpg` (owner)
- `POST /api/frigate/{event_id}/snapshot/hq-bird-crop` (owner; legacy route name, generates the best available HQ image)
  accepts `regenerate=true` to rebuild frame choices even when an HQ crop already exists. It also recounts localized birds when
  `media_cache_automatic_multi_bird_scan` is enabled. A
  successful replacement releases the previous protected owner photo choice. A newer choice
  made while regeneration runs stays protected. Empty regeneration preserves saved candidates
  and the chosen photo; unavailable media returns an error rather than claiming success.
  When the photo is kept rather than replaced, `status` says why: `existing_crop_preserved` (no
  reliable new crop), `manual_selection_preserved` (a newer owner choice was kept),
  `photo_settings_unreadable` (the photo's sidecar could not be read, so it is kept as the owner's
  choice; choosing a photo for the capture replaces it) or `photo_set_aside` (the photo an
  interrupted cleanup set aside is being put back; try again once Health no longer lists it).
- `GET /api/frigate/{event_id}/clip.mp4`
- `GET /api/frigate/{event_id}/recording-clip.mp4`
- `GET /api/frigate/{event_id}/hls/{asset}`
- `GET /api/frigate/{event_id}/recording-hls/{asset}`
- `POST /api/frigate/{event_id}/recording-clip/fetch`
- `GET /api/frigate/{event_id}/thumbnail.jpg`
- `GET /api/frigate/{event_id}/clip-thumbnails.vtt`
- `GET /api/frigate/{event_id}/clip-thumbnails.jpg`
- `GET /api/frigate/cameras/status` (owner; normalized camera health from Frigate stats, never cached)
- `GET /api/frigate/camera/{camera}/latest.jpg` (owner; current frame, never cached)
- `GET /api/frigate/test` (owner): accepts an optional `url` query override for testing
  the value currently being edited without saving it. Stored Frigate credentials are
  forwarded only when the normalized override matches the saved Frigate base URL. The
  returned `frigate_url` is reduced to `scheme://host[:port]`.
- `GET /api/frigate/config` (owner)
- `GET /api/frigate/recording-clip-capability` (owner)
- `POST /api/video-share`
- `GET /api/video-share/{event_id}`
- `GET /api/video-share/{event_id}/links`
- `PATCH /api/video-share/{event_id}/links/{link_id}`
- `POST /api/video-share/{event_id}/links/{link_id}/revoke`

When Frigate cannot be reached, these media and Frigate routes answer `502`. A guest's message
names no address. An owner's message names the Frigate address reduced to `scheme://host[:port]`,
so credentials, tokens or path segments in the configured URL never appear in a response.

The HQ snapshot worker also publishes `crop_policy`, queued final-refresh count, selected-source
counts, outcomes, and recovered job totals under `GET /health` → `high_quality_snapshots`. Its retry state is persisted independently
from species identity, with bounded 5/15/45-minute backoff and a terminal fourth failure; successful
explicit or automatic generation clears the failure state. Queue intent is saved before admission;
overflow is recovered from disk, and a final-event revision cannot be consumed by an older live
pass finishing later. `durable_pending` reports saved pending/retry work, and **Notifications → Jobs**
includes disk overflow. Missing historical selected/count-scene files can be recovered in bounded
pages. Media deliberately evicted by retention or limits stays evicted until explicit regeneration.

Snapshot-candidate `frame_offset_seconds` values are temporal evidence, not presentation metadata.
Automatic crop selection/refinement requires supporting offsets to be at least 250 ms apart;
neighbouring decode fallbacks never become additional votes. Event-clip Frigate boxes are translated
to the nearest timestamped path point. Recording clips never reuse one static event box across
sampled frames; a Frigate crop is available only when `path_data` aligns it within the 0.75-second
tolerance. Full-frame and detector-crop evidence remain available when tracking data is absent.

Notes:
- Browser playback first requests `hls/master.m3u8`, or `recording-hls/master.m3u8` for a promoted
  full clip. YA-WAMF proxies only Frigate's expected relative playlist, init-fragment and media-
  fragment names; it carries a share token or legacy API key into those relative asset URLs but
  never forwards browser query strings to Frigate. A Frigate version without VOD HLS returns 404
  and the player falls back to the canonical MP4 route.
- `GET /api/frigate/{event_id}/clip.mp4` is the canonical YA-WAMF clip route. When a persisted recording exists for the event, this route serves it before falling back to the shorter Frigate event clip. Recording responses expose `X-YAWAMF-Clip-Variant: recording`, `X-YAWAMF-Recording-Clip-State: complete|partial`, and the measured `X-YAWAMF-Recording-Clip-Duration` when available.
- `GET` and `HEAD /api/frigate/{event_id}/recording-clip.mp4` remain available as explicit full clip routes and use the same persisted `{event_id}_recording.mp4` cache file. `X-YAWAMF-Recording-Clip-Ready` is `cached` for a complete file and `partial` for a usable shorter file.
- `POST /api/frigate/{event_id}/recording-clip/fetch` remains available as a manual recovery/warm endpoint. Its response reports `status: ready|partial` and `recording_state: complete|partial`; with recording clips enabled and writable local media storage, YA-WAMF also generates and upgrades full clips automatically for eligible completed detections.

### Species and Leaderboard

- `GET /api/species`: every species with its all-time `count`. Days sealed by cleanup count
  from their daily totals instead of the few captures kept from them, and captures Frigate lost
  from live days count too, so the count does not fall when cleanup removes old captures. A
  species seen only on sealed days keeps its row, with `first_seen`, `last_seen`, confidence and
  `camera_count` empty, because a daily total has no capture times or scores. Those fields, and
  the rolling `count_1d`, `count_7d`, `count_30d`, `days_seen_*` and `trend_*` figures, still
  describe stored captures only. A guest takes no sealed day that began before the shared window.
- `GET /api/species/search` With an empty `q`, returns only the species this installation has
  recorded on a visible capture, most captures first, up to `limit`; Unknown bird and blocked
  species are left out, and a guest gets an empty list. It no longer adds classifier labels never
  recorded here. A non-empty `q` searches classifier labels and cached or stored taxa as before.
  A result's `common_name` is in the request language;
  `canonical_common_name` is the name the taxonomy cache holds for the species, the same in every
  language, and is what Settings saves for a blocked species. A name no lookup resolved comes back
  with `scientific_name` empty rather than the searched text.
- `GET /api/species/{species_name}/stats` On days sealed by cleanup, `total_sightings`,
  `daily_distribution` and `monthly_distribution` count the species' daily totals instead of
  the few captures kept from those days, so nothing is counted twice; captures Frigate lost from
  live days count there too. `hourly_distribution` counts every stored capture, kept ones on
  sealed days included, and `cameras`, confidence and `recent_sightings` come from stored captures
  only. Totals are matched by catalogue identity, so a renamed species keeps its sealed days. A
  species seen only on sealed days returns its totals with `first_seen`, `last_seen` and
  `recent_sightings` empty. `history_first_day` is the first day counted either way, and
  `daily_totals` reports coverage as below, only when this species has sealed days. See
  [Daily totals](features/favourites.md#daily-totals-keep-the-counts).
- `GET /api/species/{species_name}/info` returns cached reference metadata. Known Wikimedia
  JPEG/PNG originals and oversized reference thumbnails use a supported 960-pixel rendition;
  smaller renditions and other providers retain their URLs. This also applies to older cache
  rows without a catalogue refresh or database write.
  An optional `scientific_name` (1–200 characters) binds a reference to that exact
  taxon. Garden uses this to avoid ambiguous common-name bird searches. These
  lookups use Wikipedia and iNaturalist and have a separate language/identity cache.
  They never reuse name-only cached articles. If neither source matches, text
  and photographs stay unavailable. `refresh=true` bypasses either cache.
  Whenever the taxon is known (a `scientific_name` was given, or the taxonomy knows the bird's),
  the Wikipedia description is the article that the exact active iNaturalist taxon links to
  (`wikipedia_url`), asked for by its title; in another language it is the article Wikipedia's own
  language link leads to, and when that language has no article, the linked one. The linked
  article is read and verified first, and only a verified article's language link is followed.
  `summary_language` is the language the description is actually in (a Wikipedia edition code such
  as `en`, read from the summary's own address; null for other sources), which can differ from
  the language asked for. The summary's
  text is not consulted for these, because Wikipedia's REST summary leaves the scientific name
  out. If Wikipedia answers the linked title with another title (a redirect), the article is
  accepted only when that title is a name the species catalogue records for the taxon, or when the
  article has the exact scientific name as its subject; otherwise it is unverified and not used.
  Cached Wikipedia descriptions are served only when their taxon was checked this way when they
  were saved; older rows are looked up again on first read. Only a taxon with no linked article is looked for by
  title and search, and what is found is then accepted only when the taxon is the subject of its
  title or opening sentence; a host, prey, parasite or subspecies mention is refused.
  `extract` and `description` are readable plain text: provider HTML, comments,
  scripts and styles are removed, entities are decoded and paragraph breaks are
  retained. This also applies when reading older cached summaries, without a
  cache refresh or database rewrite.
  `conservation_status` is the IUCN Red List's global category (`DD`, `LC`, `NT`, `VU`, `EN`, `CR`,
  `EW` or `EX`) as iNaturalist records it, or null when there is no global assessment; a regional
  list or another authority never stands in. For a `scientific_name` lookup iNaturalist is asked for
  it even when Wikipedia supplied the text and photograph.
  With `scientific_name`, an optional `rank` of `family` or `order` describes that group instead of
  a species. Only the one active iNaturalist taxon with exactly that name and rank is accepted (two,
  as with a homonym across kingdoms, describe nothing); without its own summary, the Wikipedia page
  that taxon links to is used only when it names the group. A group is never looked up by a name
  search, and its lookups are cached apart from species lookups. `conservation_status` is null for a
  group.
- `GET /api/species/{species_name}/range`
- `GET /api/species/common-name-override?scientific_name=...` (owner): the species' names. It answers
  for any scientific name, also a bird only heard or only reported nearby. `manual_common_name` is the
  owner's name, or null; `original_common_name` is what the species is called without it, in the
  request's language; `provider_common_name` is the reference source's English name
- `PUT /api/species/common-name-override` (owner; body `scientific_name` and `common_name`): the name
  stands in every language and wherever the species is named, under any scientific name the species
  catalogue ties to it: records, the Leaderboard, calls heard and eBird reports
- `DELETE /api/species/common-name-override?scientific_name=...` (owner; each language names the species
  by its original name again)
- `GET /api/species/{species_name}/hold-for-review` (owner): `{"held_for_review": true}` when new
  captures of the species wait in Needs your call. Any name or synonym of the species finds it.
- `PUT /api/species/{species_name}/hold-for-review` (owner; body `{"held_for_review": true}` or
  `false`): always hold the species, or stop. Answers with the saved state, and repeating it changes
  nothing. It applies to new captures: captures in history stay there, and captures already held stay
  in the queue. **Unknown bird** answers `422`.
- `DELETE /api/species/{species_name}/cache` (owner)
- `GET /api/leaderboard/species` (per species: window and previous-window counts, confirmed and
  call-matched detections in the window; `history_start` and `previous_window_complete` say whether
  the previous window was fully recorded; with eBird configured, `reported_nearby` per species and
  the `nearby_radius_km` / `nearby_days_back` of that check; `nearby_check` says whether that check
  ran: `checked` (a report measured within the six-hour cache), `off` (eBird or the feeder location
  is not set up) or `unavailable` (set up, but the lookup failed: `reported_nearby` is null, or comes
  from an expired report kept after a failed refresh and during its 15-minute back-off, which is not a
  current check); `window_visit_count` and
  `window_prev_visit_count` fold captures of one canonical species on one camera with the visit gap (`visit_gap_seconds`), as the
  dashboard does, while `window_count` stays frames). A sealed day that lies wholly inside the
  window, or wholly inside the previous window, counts from its daily totals (captures and visits)
  instead of the captures kept from it; a window that opens part way through a sealed day keeps
  that day's stored captures and does not take its total. Captures Frigate lost count on their
  live day. So the week and month boards, which open at a local midnight, keep their counts after
  cleanup. Days are sealed on the instance's clock, so a viewer in another zone can still lose the
  captures cleanup removed from the part-day at the start of their window. First and last seen,
  confidence, cameras and the confirmed counts describe stored captures only:
  `window_avg_confidence` is null for a species known only from daily totals. `history_start`
  reaches back to the first sealed day or the oldest lost capture when either is older than every
  stored capture. A capture corrected or added after its day was sealed does not change that day's
  counts, here or in `GET /api/species`. One that was
  [held for review](#captures-held-for-review) is the exception: it was not in the total, so the
  owner's decision adds it, and undoing the decision takes it out.
- Leaderboard periods. `GET /api/leaderboard/species`, `GET /api/audio/species`,
  `GET /api/leaderboard/portraits`, `GET /api/stats/detections/timeline` and
  `GET /api/stats/detections/activity-heatmap` take the same `span`: `today` (local midnight to
  now, in the zone of [Calendar days and `today`](#calendar-days-and-today)), `day` (the last 24
  hours: this local hour so far and the 23 before it, kept under that name for existing links),
  `week` (the last 7 days: today so far and the 6 whole local days before it), `month` (the last 30
  days: today so far and the 29 whole local days before it), `all` (the whole history a viewer may
  see) and `custom` (inclusive local calendar days from `start_date` through `end_date`, both required and validated with `start_date <= end_date`
  and at most 365 days apart, else `422`). Seen and heard counts for one `span` and
  one zone cover the same window. On the two rankings `all` has an empty previous window, so its
  previous counts are 0 and `previous_window_complete` is false; `/api/leaderboard/species`
  counts its visits with the same visit rule as the other spans, in one pass over the history, so
  its cost grows with the number of stored captures. `today` is compared with yesterday from local midnight up to the
  same local time; `day`, `week` and `month` with the same elapsed length 1, 7 or 30 days earlier, so
  a part-finished day is compared with a day that had got as far (where a clock change makes the
  window longer than the days before it hold, with the same length ending where it opens); and
  `custom` with the preceding equal number of local calendar days (or yesterday so far when
  `start_date` and `end_date` are both today). The timeline buckets `today` and `day` by the hour,
  `week` and `month` by the day, and `custom` by the hour for 1 day, by day for 2 to 90 days, and by
  month for longer ranges. `day`, `week` and `month` have 24, 7 and 30 buckets, fewer only where a
  guest's shared window is shorter. `today` never counts a sealed day from its daily total, even one that lies
  wholly inside a day lengthened by a clock change, so its rankings agree with its hourly chart;
  captures Frigate lost still count on their live day in both. The other spans count a sealed day
  from its total only when the whole day lies inside the window. Today's and `custom` portraits come from
  captures inside that window only, and their `window_start` names the start they were chosen for. A guest's window is the requested
  one intersected with the shared window (in today-only sharing, the UTC day, ending before the
  next UTC midnight). On the two rankings, `window_start` is the start actually counted and
  `window_shortened` is true when the shared window moved it later than the span asks for.
  `previous_window_mismatch` says why the two windows are no fair comparison, whatever the
  history holds: `clock_change` (today so far and yesterday so far differ in length, or the same
  time yesterday was skipped or repeated by a clock change), `shared_window` (the shared window
  cuts either one) or, on `/api/leaderboard/species`, `cleanup` (a compared window takes in part of
  a sealed day, or for `today` any of one, so it counts only the captures cleanup kept). It is
  null when they are comparable. `previous_window_complete` is false whenever it is set, as it is
  when the history does not reach back over the whole previous window, so no trend is claimed.

### Taxonomy

Catalogue data only, the same for every reader. Birds take order, family and genus from the pinned
IOC World Bird List release and the ranks above Aves from Catalogue of Life; non-bird species and
Garden animal classes take their higher-rank lineages from the same pinned Catalogue of Life
release; each taxon says which in `source`. Intermediate ranks a source records (such as
subphylum, infraphylum, parvphylum, megaclass, subclass, and suborder) are returned with
`principal: false` so compact views may collapse them while tree navigation follows actual parent
edges. A taxon id is the catalogue identity: for a species it is the same `species_id` detections
carry.

- `GET /api/taxonomy/search`: search taxa in the catalogue by common name (in the reader's
  language or English), scientific name, or recorded synonym so common and scientific queries reach
  the same `taxon_id`. Query: `q` (1 to 100 characters, required), `root_id` (optional subtree root
  id to scope matches inside an open tree), and `limit` (1 to 50, default 20). Returns `query`,
  `results` (each with `taxon`, `matched_name`, and `matched_kind`: `common`, `scientific`, or
  `synonym`), and `truncated`. Sets `Cache-Control: private, no-store` and returns 403 for guests
  when public access is switched off.
- `GET /api/taxonomy/{taxon_id}/lineage`: the taxon and every taxon above it, root first, each
  with rank, scientific name, localized common name where one exists, source and `species_count`,
  the species beneath it. 404 when the catalogue does not hold the taxon.
- `GET /api/taxonomy/lineage?scientific_name=`: the same lineage for a taxon named by its
  scientific name. Defaults to species-only resolution (synonyms included). Pass optional `rank`
  (such as `genus`, `family`, `order`, `class`, or `kingdom`) and optional `kingdom` (such as
  `Animalia` to disambiguate cross-kingdom homonyms) to resolve coarser-than-species
  identifications at their own rank. Returns 404 when the catalogue does not hold an unambiguous
  match.
- `GET /api/taxonomy/{taxon_id}/children`: the taxa directly beneath one in the source's order
  (IOC sequence for birds, alphabetical by scientific name for Catalogue of Life branches), each
  with `species_count`. Query: `limit` (1 to 5000, default 500).
- `GET /api/taxonomy/{taxon_id}/beneath`: everything the catalogue holds beneath one group,
  recorded here or not, parents first and siblings in the source's order, in one read. The family
  tree page uses it to show every species of a group. Returns `parent_id` and `taxa`; an id the
  catalogue does not hold, or a species, has none. 422 for a group of more than 1000 taxa.

Every taxon in these responses also carries what this feeder has seen beneath it: `seen_species`
(distinct species) and `seen_count` (visible detections plus confirmed Garden captures while Garden
animals are on). The owner sees the whole history; a guest sees the window public access allows, as
everywhere else. `authorship` is the accepted concept's authority and year exactly as the catalogue
stores it (parentheses included when the source writes them), or null when unrecorded.

- `GET /api/taxonomy/visitors`: everything recorded here as one tree, in one read: every taxon at or
  above a species that was seen or heard, parents first and siblings in the source's order. Each
  entry carries the fields above plus `visits`, `species_seen`, `first_seen`, `last_seen`, `heard`,
  `last_heard` and `sources`, decided by the same rules as `/facts` below, and `stopped_here` (with
  `visits`, `first_seen`, `last_seen` and `sources`) for visits identified as exactly that group and
  no further. `scope` and `shared_days` are those of `/facts`; `kept_days` is how long a record is
  kept before cleanup removes it, or null when records are kept for good; `catalogue_ready` is false
  when the species catalogue could not be read, and `taxa` is then empty. Photographs are not in it:
  ask `/facts` for those. Sets `Cache-Control: private, no-store`, and a visitor gets 403 while
  public access is off.
- `GET /api/taxonomy/facts?ids=`: what this install recorded of each of a list of taxa in one
  request. `ids` repeats, 1 to 100 catalogue ids (422 outside that); repeats
  are answered once and an id the catalogue does not hold is left out. Per taxon: `visits` (bird
  visits by the shared visit rule plus confirmed Garden visits, 0 when none),
  `species_seen` (species at or beneath it with a visit), `first_seen`, `last_seen` (the most recent
  visit), `heard` and `last_heard` (visible BirdNET-Go detections; `heard` is null when audio is not
  shared with the reader), `sources` (`camera`, `garden`) and `photo`. A group rolls these up over
  the species beneath it. Hidden detections, unknown birds and unconfirmed Garden captures never
  count. `photo` is the newest stored crop the reader may load (the leaderboard's rule: a camera
  crop through `/api/about/showcase/{event}.jpg` or a Garden crop through
  `/api/garden/{capture_id}/crop`, whichever is newer); a group shows its most-seen member's, and
  `photo.species_id`, `photo.scientific_name` and `photo.name` (in the reader's language) say whose it is. `scope` is `all` for the owner, `shared` for a visitor with
  `shared_days` the shared window's length; a visitor reads that window only, gets `photo` only while
  photographs are shared and inside the photograph window, and gets 403 while public access is off.
  Results are reused for up to a minute (photographs two), keyed by the sharing settings, so a
  settings change applies at once.
- `GET /api/taxonomy/{taxon_id}/names`: the taxon's common names in the catalogue's other
  languages (the reader's own language left out), ordered by language with the preferred name first
  in each, repeats that differ only in case removed. `languages` counts the languages among all of
  them and `truncated` says the list was cut. Query: `limit` (1 to 100, default 40). 404 when the
  catalogue does not hold the taxon.
- `GET /api/taxonomy/catalogue/status` (owner): returns the active species catalogue release,
  recorded release history (`active` and `retired`), last seed release offer outcome, and per-model
  structural readiness (`structural_ready`, `activation_verdict`, `rows_present`, `mapped_outputs`,
  `declared_non_species`, `unresolved_outputs`, `taxonomy_complete`).
- `POST /api/taxonomy/catalogue/refresh` (owner): transactionally offers the shipped seed catalogue
  bundle to `/data/species_catalog.db`, refreshes live resolver and status caches, reloads the
  active bird classifier when a release was imported, missing mapping rows were repaired, or the
  active classifier was previously refused, unloaded, or substituted (`classifier_reloaded` is
  `true` only when the post-reload classifier is healthy), and reports `imported`,
  `already_imported`, or `no_seed`. Returns `409` if bundle validation or import fails, or `503` if
  the live catalogue database is absent, corrupt, locked, or unreadable.
- `POST /api/taxonomy/catalogue/rollback/{release_id}` (owner): switches the active release pointer
  back to a retired catalogue release's metadata and refreshes live caches; additive species
  concepts, vernacular names, aliases, and model mappings remain in SQLite so detection history
  and owner name overrides are never disrupted. Returns `409` if `release_id` is not a retired
  release, or `503` if the live catalogue database is absent, corrupt, locked, or unreadable.

### Statistics

- `GET /api/stats/daily-summary` Covers the last 24 hours by default (`window=rolling`). Identical
  reads of the same window, language and viewer share one computation and a saved answer for
  10 seconds. Naming, hiding, deleting or otherwise changing a capture drops that answer.
  With
  `window=today` it covers today so far: from local midnight (in the zone chosen as in
  [Calendar days](#calendar-days-and-today)) to now. The response names the window it used in
  `window`, `window_start` and `window_end` (UTC). The window is half-open, from `window_start`
  up to but not including `window_end`, so a capture stamped at `window_end` is counted by the next
  read. A guest's history window still applies, start and end, so `window_start` can be later than
  midnight. Every count below covers that window, and
  `hourly_distribution` puts each capture in the local hour it was made in, also in zones a half or
  three quarters of an hour off UTC. It
  includes `counted_birds` (visible child observations) and
  `counted_captures` (captures with at least one stored bird observation) for the same daily
  window. These counts cover analyzed captures and may count the same bird in later captures.
  Visits for the same window use the leaderboard's rule (a frame opens a visit unless the
  same canonical species was on the same camera within the visit gap, `visit_gap_seconds`, of the running latest verified event end, or capture time when the end is unavailable): `visit_count`, `hourly_visits`
  (24 hour buckets by when each visit began), `camera_visits` (visits and last sighting per
  camera; `null` for a guest who may not see camera names) and `visit_count` on each `top_species`
  entry, which is now ordered by visits. `unknown_visit_count` is how many of `visit_count` are
  Unknown birds. An Unknown bird is usually its own visit until it is named, and once named it can
  join a visit of the same species on the same camera within the visit gap, so `visit_count` can
  fall while `total_count` does not. Each visit is judged by its own first capture, with the rule
  that shows a bird as "Unknown bird" everywhere: an Unknown or configured unknown label, a legacy
  group label from an older model ("Great tit and allies"), an Unknown category behind a kept species
  name, or no name at all. Visits, `unknown_visit_count` and every `top_species` row come from one
  read of the window's captures: the captures of an Unknown visit are counted only in the row named
  "Unknown Bird", even when they kept a species' catalogue id or scientific name, so the rows'
  `visit_count` values add up to `visit_count` and the Unknown row's equals `unknown_visit_count`.
  From the same read, `species_count` is the number of named species: the `top_species` rows other
  than "Unknown Bird", because an Unknown bird is not a species (the Dashboard's **Species**). And
  `capture_count` is every visible capture those visits were folded from, the sum of the rows'
  `count`, so it is never below `visit_count`. `total_count` stays the hourly capture total, read
  separately.
  The captures of named visits are grouped by catalogue key into buckets, and buckets that are the
  same bird (same taxon, or same name when a taxon is missing) are merged into one row. A capture
  shown as Unknown bird inside a named visit never makes a bucket of its own: it joins its key's
  bucket when named captures fill it, and otherwise the bucket of its visit's first capture. Names
  and taxonomy come only from named captures: within a bucket, from its newest named capture, with a
  missing taxon or common name taken from its other named captures when they agree. A merge keeps
  the name of the bucket with more captures (ties by catalogue key), so a row can carry another
  bucket's name. A row's `latest_event` is its newest capture of any kind, and `last_seen` is when
  that capture was made (UTC, written like `window_start`), so the photo and the last sighting are
  always the same capture. A hidden capture never counts, and for a guest only captures inside the
  shared window do. Rows are ordered by visits, then captures.
  A legacy group label is grouped like a species by the visit rule, so naming one of its captures
  can split its visit instead, and a record added by hand stays its own visit even once named. `unresolved_count` counts visible undecided captures inside
  the same effective window (unknown species or scored below the naming threshold, excluding manually
  tagged captures) for both owners and guests, respecting a guest's shared history cutoff. For the
  owner it also counts every capture held for review, whatever its age.
  `total_count` and `hourly_distribution` still count frames.
  The hour buckets of `hourly_visits` and `hourly_distribution` are hours in the same zone as
  `window=today` (see [Calendar days and `today`](#calendar-days-and-today)).
- `GET /api/stats/detections/daily` A day that has lost captures, to cleanup or because Frigate
  dropped the event, keeps the count it had: a held capture decided later is not added to it here,
  though the Leaderboard and the timeline count it.
- `GET /api/stats/detections/timeline` With day or month buckets, sealed days are counted from
  their daily totals (and compare lines from each species' totals, matched by catalogue
  identity), and `span=all` starts at the first sealed day (or the oldest capture Frigate lost) when that is older than every stored
  capture. Stored captures inside a sealed day's exact range are left out; captures Frigate lost
  from live days are counted. Hour buckets never use daily totals. `daily_totals` reports
  `totals_through` (the last day counted from totals, or `null`), `partial` (some of those days
  began before daily totals were kept, so they may be low) and `complete_from` (the first day
  whose total is whole, when `partial`). Guests get no sealed day that began before their shared
  window.
  For the owner it also carries `refills`, up to the 500 newest feeder refills inside its window,
  listed oldest first with `id`, `refilled_at`, `camera_name` and `note`. `latest_refill` gives
  the newest refill up to `window_end`, including when there is no capture history. Both fields
  are `null` for a guest, since refill times show when someone was in the garden (see
  [Feeder refills](#feeder-refills)). The response uses `Cache-Control: no-store`.
- `GET /api/stats/detections/activity-heatmap` (optional `species` limits the grid to one species)
- `GET /api/stats/uptime` (owner) Availability over a recent window, derived from heartbeat rows
  written every 5 minutes. Buckets with no heartbeat report `down`; buckets from before the first
  heartbeat ever recorded report `unknown`, because a fresh install has no history and that is not
  an outage. Query: `hours` (1 to 168, default 24), `bucket_minutes` (5 to 240, default 60).

### Classifier and Models

- `GET /api/classifier/quarantine/revalidation` (owner only, no-store): current exact profile, eligibility and latest process-local attempt.
- `POST /api/classifier/quarantine/revalidation/prepare` (owner only): reserve a client UUID `attempt_id` with a current 64-character `profile_fingerprint`. No native work starts; the upload reservation expires after five minutes.
- `POST /api/classifier/quarantine/revalidation/{attempt_id}/inputs` (owner only): multipart `images` (exactly three distinct photos, each up to 25 MiB) and `video` (one clip up to 32 MiB). Total stream limit includes 1 MiB multipart overhead. A current reservation, unchanged profile and unchanged incidents are required. Starts one bounded disposable-process diagnostic; returns status immediately after input acceptance.
- `POST /api/classifier/quarantine/revalidation/{attempt_id}/cancel` (owner only): cancels a reservation or waits for diagnostic child cleanup. Never clears retained crash evidence. States are `idle`, `uploading`, `checking`, `running`, `restoring`, `succeeded`, `failed`, `cancelled`, `superseded`. A passed owner check is saved across restarts for the exact unchanged profile and crash evidence; any new crash or profile change withdraws it. See [Hardware acceleration](setup/hardware-acceleration.md) for the current recovery behavior and [the original safety contract](reviews/2026-10-19-owner-native-profile-revalidation.md) for the design history.

Native quarantine retains a stable primary model/provider/runtime block across
video-frame and crop/wildlife artifact changes; saved approval across restarts
remains bound to the full checked profile and unchanged crash evidence. Existing incident files are retained. Failure
status/audit messages use allow-listed input, output, crop, provider or device
causes where available, with recognised GPU device codes only. Raw child stderr,
exception details and uploaded paths are not returned. Unreadable/malformed or
excessive saved evidence makes the profile ineligible for owner revalidation.
See the [evidence identity and failure-report contract](reviews/2026-10-21-native-quarantine-evidence-and-failure-reports.md).

- `GET /api/classifier/provider-validation` (owner only): automatic accelerator recovery state, model, provider, reason and check time. States are `idle`, `running`, `succeeded`, `failed`, `interrupted` and `superseded`.
- `GET /api/classifier/status`: an owner caller (or any caller when sign-in is disabled) receives the full report (image flavor, packaged providers, host probes, worker counts, queues, timings, and personalization summary). When sign-in is enabled and public access is enabled, unauthenticated guest callers receive only the allow-listed model/runtime summary (`visitor_classifier_status()` in `backend/app/models/classifier_status.py`), without queues, timings, load, hardware probes, or image details. When sign-in is enabled and public access is disabled, unauthenticated callers receive `401`.
- `GET /api/classifier/labels`
- `GET /api/classifier/wildlife/status`
- `GET /api/classifier/wildlife/labels`
- `GET /api/classifier/debug` (owner)
- `POST /api/classifier/test` (owner): upload limits below apply
- `POST /api/classifier/classify` (owner)
- `POST /api/classifier/probe` (owner)

Image uploads to the test, classify, probe and wildlife test endpoints are
bounded: files over 25 MB, or images over 80 megapixels once decoded, are
refused with `413` before any classification work runs.
- `GET /api/classifier/wildlife/debug` (owner)
- `POST /api/classifier/wildlife/test` (owner)
- `POST /api/classifier/wildlife/download` (owner)
- `POST /api/classifier/download` (owner): downloads and SHA-256 verifies the pinned default MobileNet weights (`model.tflite`) using the species catalogue for output labels rather than fetching `labels.txt`; fails closed if the catalogue mapping is absent or the checksum mismatches.
- `GET /api/models/available` (owner)
- `GET /api/models/installed` (owner): each installed model, with `bundled: true` when it ships
  inside the image rather than being downloaded (a model that is not on disk is not listed).
- `GET /api/models/families/resolved` (owner)
- `POST /api/models/{model_id}/download` (owner)
- `GET /api/models/download-status/{model_id}` (owner)
- `GET /api/models/activity` (owner): returns `activity`, each model with work in progress on the server
  and its phase, `downloading` or `validating`; a model with none is absent. This is the server's
  account, whichever page or browser tab started the work, and the SPA reconciles every surface
  that states a model's readiness against it. Garden's automatic check model is reported as
  `garden-speciesnet-4.0.3a`.
- `POST /api/models/{model_id}/validate` (owner): trial-activates a classifier, validates every globally safe or reviewed candidate provider in the running image/host/model intersection in isolated processes, compares accelerator output with a CPU baseline, records schema-4 artifact/runtime/hardware-bound eligibility and median inference latency, orders passing providers by measured latency, and restores the previously active model. Crop-detector artifacts are rejected with `409`.
- `POST /api/models/{model_id}/activate` (owner): rejected with `409` if the artifact is a crop detector, the classifier has not been validated for this artifact/runtime/install (unless it is bundled or already active), or a supported registry classifier fails installed weight SHA-256 verification or structural species catalogue verification (`unavailable`, `unregistered`, `incomplete_rows`, or `checksum_mismatch`; `width_mismatch` is enforced at model load when the runtime inspects tensor output width); after activation succeeds, applies the first still-eligible provider and never carries an explicit provider from the previous model.
- `DELETE /api/models/{model_id}` (owner): removes an installed model's files and reports `bytes_freed`. Irreversible: the model must be downloaded again. Refused with `409` when the model is active or mid-download, and `404` when it is not installed. The id may contain a slash for a region variant, for example `medium_birds/eu`.

MogaNet-S EU, ConvNeXt-V1 Tiny EU, RegNet-Y-8G EU, and UniFormer-S EU are retired from the
current catalogue. Download, validation, and activation requests for those IDs return `410 Gone`.
Their existing release files remain available to pre-3.0 application versions during the
compatibility window; current releases neither list nor run them.

`GET /api/classifier/status` has a generated operational response contract for
runtime source, effective model, inference health, worker pools and crop detection.
Worker/crop sections are optional. The `loaded`, `error` and `enabled` fields
describe a model resident in this process. When classification runs only in
isolated workers these fields remain absent; absence does not mean classification
is inactive. Diagnostic extension fields are retained.

A visitor gets only what About shows them: the execution mode, the active and effective model, the
label count, whether the model is installed and loaded (with `error` and `enabled`), the runtime
source, provider and backend, the fallback reason, `worker_in_process_fallback.active` and
`inference_health.status`. Queues, timings, worker pools, hardware probes and crop detection need
the owner's sign-in.

The status separates packaging, hardware availability, and the active model session. Important deployment fields are:

| Field | Meaning |
|---|---|
| `image_flavor` | Image-owned runtime family: `full`, `cpu`, `intel`, `cuda`, `rpi`, or `unknown` outside a published image. |
| `packaged_inference_providers` | Providers the image is designed to contain. This does not claim a host device works. |
| `image_flavor_warning` | `selected_provider_not_packaged` when the saved explicit provider is outside this image; otherwise `null`. |
| `active_model_id` | Model saved in persistent configuration. Its files may be unavailable after an image or storage change. |
| `effective_model_id` | Model whose files and preprocessing contract the current runtime actually resolved, including the bundled MobileNet fallback. |
| `effective_model_name` | That model's name as the model list shows it, or `null` when it has no registry entry. Settings names the model in use with it. |
| `active_model_installed` | Whether that model's weights are on disk. `false` when the configured model and the bundled fallback are both missing, so nothing can identify birds until a model is downloaded; `null` when it could not be resolved. |
| `runtime` | Active TFLite implementation (`litert`, `tflite-runtime`, `tensorflow`, or `unavailable`); ONNX session details remain in `inference_backend`. |
| `host_available_providers` | Providers packaged in this image whose runtime/device probe passed, before applying a model-specific compatibility filter. Used when choosing a different model. |
| `available_providers` | Providers packaged in this image whose runtime/device probe passed and which the active model supports, ordered with the active recovery path first and other valid manual choices afterwards. |
| `provider_preference_order` | The active provider followed by the concrete providers the current runtime will try if inference recovery is required. This is a subset of `available_providers`. |
| `active_model_candidate_providers` | Reviewed global candidates that this model's isolated compatibility sweep may probe. A candidate is not automatically selectable. |
| `active_model_validated_providers` | Providers that passed current artifact/runtime/install validation for the active model. |
| `validated_provider_preference_order` | Passing providers ordered by this installation's measured latency. |
| `selected_provider` | Saved preference from configuration. An image mismatch does not rewrite it. |
| `active_provider` / `inference_backend` | Provider and backend resolved for the runtime; inspect `runtime_source` before claiming a loaded worker. |
| `runtime_source` | `worker` is a worker-reported loaded session; `in_process` or `in_process_fallback` describes a loaded parent session. `planned` and `default` do not prove inference has run. |
| `labels_count` | Number of ordered catalogue outputs for this artifact, or legacy label-file entries if no complete catalogue mapping is available. It is independent of whether the parent process holds the model. |
| `fallback_reason` | Why the active session differs from the selected provider, when known. |
| `personalization_manual_feedback_rows` | Owner-only count of active manual correction rows (`source = 'manual_tag'`) stored for personalized reranking. |
| `personalization_video_feedback_rows` | Owner-only count of active video-taught correction rows (`source = 'video_consensus'`) stored for personalized reranking. |
| `personalization_video_feedback_weight` | Relative weight applied to each `video_consensus` row compared with `1.0` for `manual_tag` (default `0.35`). |

Use these fields together. For example, an Intel image can legitimately report
`intel_gpu` as packaged but omit it from `available_providers` when `/dev/dri`
was not passed through or the active model does not support that provider.
See [Hardware Acceleration](setup/hardware-acceleration.md) for the complete
image/provider contract.

The owner-only model-evaluation API accepts `sweep_devices`, `compat_only`,
`sweep_all_models`, `discover_providers`, and an optional `model_ids` list on
`POST /api/diagnostics/model-eval/runs`. The setup wizard sends its selected installed
model as the sole `model_ids` entry; Diagnostics defaults to installed models and can
opt into downloading the full registry. Compatibility runs publish their normal
summary plus `GET /api/diagnostics/model-eval/runs/{run_id}/{artifact}` with
`artifact=device_matrix.json`. Its provider matrix records image flavor, baseline,
compile/finite-output status, real-image agreement, eligibility, and inference latency.
Each compatibility summary row has `requested_provider: "validation_sweep"`. Its accuracy fields
are zero placeholders, not measurements, and its `mean_latency_ms`, `p50_latency_ms` and
`p95_latency_ms` all hold the best provider's median inference latency. Clients should use the
marker, not a zero score, to tell such a row from a measured one.
Compatibility-only clients should label the run **Provider check only**, omit accuracy/mean/p95
claims, and read measured provider medians from `device_matrix.json`.
Compatibility summaries also expose `validated_providers` and `failed_providers` per model; the
measured passing order becomes the current-install activation and `Auto` recommendation.
`discover_providers=true` also probes packaged, host-visible providers omitted by current
model metadata. Passing undeclared rows are reported as `declared: false` and under
`discovered_providers`; they do not widen runtime eligibility until the registry is reviewed.

### AI

- `POST /api/events/{event_id}/analyze` (owner to generate)
- `GET /api/events/{event_id}/conversation`
- `POST /api/events/{event_id}/conversation` (owner)
- `GET /api/leaderboard/analysis` (owner)
- `POST /api/leaderboard/analyze` (owner)

All supported providers use the same failure contract for analysis, charts and chat.
Provider rate limits and temporary unavailability preserve `429`/`503` and a numeric
`Retry-After` header when supplied. Timeouts, malformed replies and empty answers return
an error rather than successful analysis text. Failed replies are not cached or added as
assistant conversation turns, and do not replace an existing successful analysis. A failed
chat request retains the owner's question. Retrying requires a new explicit request.

Forced analysis regeneration clears the conversation only when the new analysis is
successfully saved, in the same database transaction. A changed analysis or new
conversation turn during provider work returns `409` and preserves the newer state.
A late chat reply also returns `409` if its question was cleared or its analysis
changed. The prompt and its revision are read together; a concurrent change to the
stored capture identity, displayed species, time, temperature or weather also
returns `409`. Unrelated favourite changes do not reject completion. Refresh before
retrying; the server does not repeat a paid provider call.

### Range filter

Owner only; guests receive `401` or `403`. See [Range filter](features/range-filter.md) for the
rules. The switch itself is `range_filter_enabled` and the finest region is
`range_filter_region_level` (`county`, `state` or `country`) on `GET`/`POST /api/settings`.

- `GET /api/range-filter/status`: whether new detections are being range-checked right now
  (`filtering`) and, in one `reason`, why not: `active`, `ready` (list present, switch off),
  `needs_location`, `needs_ebird_key`, `waiting_for_list`, `lookup_failed`, `location_changed`,
  `list_stale` or `list_unusable`, with `problem` naming the failure. Also the region used and
  why it is coarser than the setting (`region.note`), the species counts, BirdNET-Go species heard
  in the last year, when the list was refreshed and goes stale, and how the active model's labels
  fall against the list (`model.out_of_range`, `model.unmatched`).
- `POST /api/range-filter/refresh`: starts a background fetch of the regional list and returns
  the status with `refreshing: true`. Poll the status to see it finish.
- `GET /api/range-filter/preview`: read-only: species recorded here in the last 90 days that the
  list treats as out of range, with detection counts, then how many species the active model can
  name that would be set aside, with examples. `available` is false without a current list.
- `GET /api/range-filter/skips?limit=`: detections set aside as out of range, newest first
  (`limit` 1–100, default 20), so a vagrant can be found and recorded by hand.
- `GET /api/range-filter/decisions/{frigate_event}`: what the filter changed for one detection:
  `{"decision": null}` when nothing, or the original label and score and the in-range label kept.

A detection set aside is dropped with reason `filter_out_of_range`, and `POST
/api/events/{event_id}/reclassify` can answer `no_result` with reason `out_of_range`.

### Feeder refills

Refill times show when someone was in the garden. When authentication is enabled, every request
requires an owner bearer token. Guests receive `403`, and unauthenticated requests to a private
instance receive `401`. A refill is a marker beside the detection history (#946).
Each refill has `id`, `refilled_at` (UTC), `camera_name` (a camera YA-WAMF watches, or null),
`source` (`manual` when recorded in YA-WAMF, `api` when sent by an automation, `mqtt` when it
arrived on the opt-in refill topic; see [Feeder refills over MQTT](integrations/feeder-refills-mqtt.md)), `note` (one line of plain text; show it as text, never as markup),
`source_event_id` and `created_at`.

- `GET /api/refills?start=&end=&limit=&offset=`: refills in a window, newest first, with `total`
  and the window used. `start` and `end` are exact times with an offset (`2026-11-28T09:15:00Z`);
  `end` defaults to now and `start` to 30 days before `end`, with a floor of 1 January, year 1
  (UTC). A window longer than 400 days, or one that ends before it starts, returns `422`.
  `limit` is 1–500 (default 100), and `offset` is 0–100,000 (default 0).
  `latest` is the newest refill at or before `end`, inside the window or not, or `null`.
  The response uses `Cache-Control: no-store`.
- `GET /api/refills/cameras`: the cameras a refill may name, as the record dialog offers them:
  `{"cameras": ["birdcam"], "source": "frigate"}`. `source` is `chosen` when cameras are chosen
  under **Settings → Cameras & connection → Cameras to watch**, `frigate` when none are chosen, so
  every Frigate camera is watched and the list is Frigate's own, or `frigate_unreadable` when none
  are chosen and Frigate's camera list could not be read; then `cameras` is empty and only a refill
  without a camera can be recorded. The response uses `Cache-Control: no-store`.
- `POST /api/refills`: record a refill. Every field is optional:
  `{"refilled_at": "2026-11-28T09:15:00+01:00", "camera_name": "birdcam", "source": "api",
  "note": "Sunflower hearts", "source_event_id": "ha-feeder-door-1732785300"}`. Without
  `refilled_at` the refill is recorded now. Returns `201` with `outcome: "recorded"`. A repeat
  returns `200` with the existing refill. The outcome is `same_event` when the same event ID was
  sent before, or `within_cooldown` when the same camera (or no camera) already has a refill
  within 15 minutes of this one. Event IDs from cooldown repeats are remembered until the
  associated refill is deleted. Future times, cameras not in `GET /api/refills/cameras` (with
  every Frigate camera watched, YA-WAMF reads Frigate's list when a camera is named, keeps a list
  it read for a minute, and refuses the camera when that list cannot be read), notes over 280 characters, and
  event IDs that are empty, over 128 characters, have surrounding whitespace, or contain
  non-printable characters return `422`. A blank camera name means no camera. Line breaks and
  tabs in a note become spaces. `source` accepts `manual` or `api` (the default).
- `DELETE /api/refills/{refill_id}`: delete a refill permanently; it cannot be restored. Returns
  `{"id": 3, "deleted": true}`, `404` when no refill has that ID, or `422` when the ID is outside
  the positive SQLite integer range. YA-WAMF remembers up to 500 event IDs from deleted refills,
  including IDs from cooldown repeats. It refuses an MQTT message while its ID is remembered.
  An automation retrying through `POST /api/refills` after a delete records the refill again.

### Settings and Maintenance

- `GET /api/settings` (owner)
- `GET /api/settings/public`: the display preferences a viewer needs, served identically to a
  guest and to an owner. Deliberately unauthenticated, and an allowlist rather than a filtered
  copy: a setting is public because it is named in `backend/app/models/public_settings.py`, so a
  new one is public or owner-only by decision rather than by whether anyone remembered.
  `bird_counting_enabled` says whether new captures are analysed to count birds (high-quality
  snapshots on, with clips available), so the Dashboard can hold its counted-birds figure while
  the day loads. `visit_gap_seconds` is the visit gap, so a guest's page groups captures into the
  same visits as the owner's.
- `POST /api/settings` (owner)
- `GET /api/settings/blocked-species/leftovers` (owner): the saved blocked species and older
  blocked labels that visible captures are still named as. Blocking stops a species being named
  again; it does not rename captures already saved, and those are not offered for review anywhere
  else. Each item carries the blocked entry, `capture_count` and `explorer_species`, the
  `species` filter value that lists those captures (`GET /api/events?species=…`). Entries with
  no such capture are left out. Matching is the same as for new identifications; hidden captures
  and **Unknown bird** captures are not counted. Read-only.
- `POST /api/settings/species-names` (owner): names saved species entries (blocked species,
  notification species filters) in the request language. The body is `{"entries": [...]}` (up to
  500, each with `scientific_name`, `common_name` and `taxa_id` as saved); the answer is
  `{"names": [...]}`, one per entry in the same order. An entry is named by its taxon id, else by a
  scientific name the taxonomy cache or the species catalogue resolves; it is `null` where neither
  exists, and the page then shows the saved common name, then the scientific name. A name the
  taxonomy cache does not hold in that language is asked of iNaturalist, at most 12 per request and
  4 at a time; the answer is cached, so a long list is named over a few reads. Saves nothing: the
  saved common name is what blocking matches on.

Settings writes are partial and use the flat API field names, rather than the nested
`config.json` layout. `visit_gap_seconds` (stored as `visits.gap_seconds`, 5 to 300, default 60,
environment override `VISITS__GAP_SECONDS`) sets the visit gap: captures of one species on one camera no further apart than this are one visit,
for birds and Garden animals. It applies to the next query, with no restart. Days already sealed
into daily totals keep the visit counts they were sealed with. Omitted fields stay unchanged.
`blocked_species` and `blocked_labels` replace the saved list unless the save also sends
`blocked_species_base` or `blocked_labels_base`, the list as the client last read it. Then only the
entries added or removed since are applied to the list saved now, so a block made by **Block this
species**, its **Undo**, or another tab after the client read the list is kept. Case changes and
different names for the same taxon ID do not add another block. A removal takes off the entry
the client originally read. Settings sends a blocked list only when the owner edited it, each with
its base, so a save of other settings leaves both lists alone. `held_species`, the species always
held for review, takes the same entries and works the same way with `held_species_base`.
`notify_on_held_species` (default `false`) lets a held capture send an alert. Empty or redacted secrets retain
the saved value; they do not clear it. A provider or execution-mode change reloads
the classifier, as does a saved-coordinate change. Invalid requests are rejected
before changing any settings, including public-access controls. Every refusal a form save can
meet is a `422` whose `detail` is a list of errors, each naming its field in `loc`
(`["body", "<field>"]`), so the UI can mark that field: Pydantic's own checks, an instance address
without `http://` or `https://`, and turning on sign-in without a password. A refusal never echoes
the rejected value. For example:

```http
POST /api/settings
Authorization: Bearer <token>
Content-Type: application/json

{
  "classification_threshold": 0.7,
  "inference_provider": "auto",
  "location_latitude": null,
  "location_longitude": null
}
```

Here both explicit `null` coordinates clear the saved feeder location; omitting them
keeps it. Location-aware DINOv2 receives either a complete valid coordinate pair or
neutral metadata, including in subprocess workers. It receives no date or uncertainty.
Use `/api/classifier/status` after reload to distinguish saved preference from the
worker-reported runtime.

`GET /api/classifier/status` includes `crop_detector.device_check` with `state`,
`reason`, `reason_code`, `checked_at`, `model_id` and checked accelerator `providers`.
`reason_code` is a stable nullable enum: `mismatch`, `unfinished`, `no_photos`,
`driver_changed`, `no_positive_baseline`, `superseded`, `interrupted`, `passed`,
`gpu_recovery`, `no_accelerator` (no NPU or GPU could be opened; final for that
runtime), `no_full_frames` (the saved photos are crops or too small to judge a
wide-frame finder; the check waits for at least three full camera frames without
spending an attempt) or `ledger_unreadable` (the record of earlier checks is damaged, so automatic
checks pause until an owner-run **Check devices** starts a new record). Consumers should prefer it over parsing the human-readable
`reason`; the existing mismatch and unfinished sentences remain compatible.
Legacy saved reports acquire a code when their state or known sentence identifies
one; an unknown old failure keeps a null code.
`runtime_current: false` means this is the last result from a different runtime,
not current passing device evidence. `last_result` retains the most recent completed
check, with the same fields and its own `runtime_current` flag, while a new check
is running or waiting for photos. Legacy ledger results without runtime identity
are reported as historical. None of these status fields authorizes a device;
selection still requires current provider eligibility. `attempt_count` and
`next_retry_at` describe capped automatic retries: inconclusive checks retry after
one hour then four hours, up to three attempts per context. A missing positive CPU
baseline waits for a changed saved photo set and a wait that starts at four hours and
doubles after each further empty baseline, up to once a day. A `checked_at` later
than the current time, from a clock that ran ahead, counts as due. An owner-run
device sweep is recorded too, so the automatic check does not repeat it: a pass or
mismatch on the current runtime settles the context, and an unfinished owner sweep
delays the automatic one by an hour.

`crop_detector.active_provider` is the provider from its most recent completed
execution, or null before an execution. `planned_provider` is the current selection
for the next load; `last_execution` includes the provider, devices and timestamp of
actual inference. RF-DETR's saved NPU preference can therefore report GPU in use.
The Settings finder card states `planned_provider` for the running finder before
any first frame, so it names the same device the backend will load.

`crop_detector.cpu_fallback` reports `active`, `model_id`, `provider`, `reason_code`,
`reason` and `action` for last-resort RF-DETR CPU use. `/health` and the diagnostics
workspace expose the same condition as `ml.bird_finder`, so `ml.bird_finder.active` is true
only while the finder is on that CPU fallback; `false` means it is not on the fallback, not
that the finder is off; an active condition
degrades health and records a `bird_finder` / `rfdetr_cpu_fallback` warning only
when an Intel accelerator is packaged and present and the saved preference is
neither `cpu` nor `intel_cpu`. A device check that passed after the last frame
outranks that frame's provider, so the condition clears before the next bird is
seen. Incident identity is the model, the provider and the fixed condition
`rfdetr_cpu_fallback`, so one ongoing CPU condition is one incident while the
check's own reason code moves through retries.
The Health incident and System status attention count resolve when that condition
clears. RF-DETR prefers a verified NPU, then GPU, before CPU; its saved NPU
preference permits a verified GPU recovery route.

`bird_crop_inference_provider` independently selects the accurate bird finder's
device: `auto` (default), `cpu`, `intel_cpu`, `intel_gpu`, `intel_npu`, or `cuda`.
New explicit accelerator choices require current validation for the selected finder,
artifact and host; otherwise the write returns 409 before changing settings. Send
both fields together to select RF-DETR on an already validated NPU without first
activating its automatic recommendation:

```json
{"bird_crop_accurate_detector": "rfdetr_nano", "bird_crop_inference_provider": "intel_npu"}
```

Changing either field reloads the classifier workers. If a saved explicit device
later loses its validation or fails, the accurate finder uses CPU instead of another
accelerator. An unchanged stale preference can remain in an unrelated settings save.
The fast fallback finder still chooses its own validated device automatically.

`recording_frame_delay_seconds` is an owner-only number from 1 to 120 (default 12).
It controls the initial wait for new `classification_image_source: recording_snapshot`
events, including when notifications can first be sent. Later tracked snapshot metadata
received during the wait is used. Omitted values stay unchanged; invalid or null values
return 422. It does not reclassify saved detections or wait indefinitely for an event end.

- `POST /api/settings/birdnet/test` (owner): synchronously proves a mock detection can
  enter the audio-correlation buffer and complete a database insert/delete; returns `502`
  rather than a false success when persistence or cleanup fails. The synthetic row and buffer
  entry are removed so the test cannot affect history or audio confirmation.
- `GET /api/settings/birdnet/reachability` (owner): checks that BirdNET-Go answers over
  HTTP; accepts an optional credential-free HTTP(S) `url` query override so an edited
  value can be tested without saving it. The message names the address as
  `scheme://host[:port]` only.
- `POST /api/settings/mqtt/test-publish` (owner): JSON body accepts optional `server`,
  `port`, `auth`, `username`, and `password` overrides. Send `{}` to test saved values.
  Empty/redacted passwords retain the stored secret; the probe uses an isolated,
  time-bounded MQTT client and never replaces the live ingest connection.
- A failed reachability or test-publish answer (502 or 504) carries, beside `status` and an
  English `message`, a stable `cause` (`host_not_found`, `refused`, `timeout`,
  `not_authorised` or `unreachable`), the `service` (`mqtt` or `birdnet`) and an `address`
  reduced to `host[:port]`, or `scheme://host[:port]` when it was given as a URL, so a client can
  word the cause in its own language. It never carries a user, password, path or query.
- `POST /api/settings/notifications/test` (owner): sends one test message through `platform`
  (`discord`, `pushover` or `telegram`), with optional typed credentials that are used for this
  send only. It answers `200` with `status: "ok"` only when the channel accepted the message. A
  message that was not delivered answers `502` with `status: "error"`, the `channel`, a `cause`
  (`no_answer`, `timeout`, `refused`, `unexpected_reply`, `rate_limited` or `provider_error`) and the same thing as an
  English `message` with the next step; a channel with no credentials answers `400` with
  `cause: "not_configured"`. No answer ever carries the webhook address, a token or the
  provider's own text.
- `POST /api/settings/birdweather/test` (owner)
- `POST /api/settings/ha-weather/test` (owner): fetches a live reading from the configured
  Home Assistant weather source so the settings page can prove the URL, token, and entities work.
  The JSON body accepts optional `base_url`, `access_token`, `weather_entity` and
  `illuminance_entity` overrides, so edited values can be tested before saving, and `scope`
  (`all`, `weather` or `illuminance`) to read one part alone. The response carries `readings`
  (weather only), `weather` (`ok`, `error` or `not_configured`) and `illuminance`: `null` when no
  illuminance entity is set, otherwise `entity_id`, `status`, the measured `lux`, or a `reason`
  when there is none (`invalid_entity_id`, `unreachable`, `not_illuminance`, `unavailable`,
  `not_numeric` or `out_of_range`). `status` is `ok` only when every part that was read
  answered. A request that reads an illuminance entity answers `200` with these fields even
  when a part failed; a weather-only read that returns nothing still answers `502`.
- `POST /api/settings/llm/test` (owner): returns structured AI diagnostic metadata (`provider`,
  `model`, `frame_count`, `failure_stage`, `retryable`, and optional `retry_after_seconds`) for the
  Settings multi-stage test panel. Provider 429 and 503 statuses are preserved.
- `GET /api/settings/export` (owner): downloads `/config/config.json` as one JSON backup envelope.
  Installation-bound keys (`auth.session_secret`, `auth.oauth_token_secret`, `auth.session_version`,
  `telemetry.installation_id`, and env-only `api_key`) are never exported. Pass
  `include_secrets=false` for a file of preferences you can share (with a `-redacted.json` filename).
  It leaves out everything that belongs to one install: passwords, API keys and tokens, server and
  web addresses, MQTT topics, camera names, location, sign-in, guest access, telemetry, notification
  channels, and the eBird, iNaturalist, BirdWeather, Home Assistant and AI service connections. AI
  prompts and species lists are included as you wrote them. With the default `include_secrets=true`, **the export contains your secrets in the
  clear** so it can restore them on a new install; treat the file like a password.
- `POST /api/settings/import` (owner): restores a settings backup envelope (or raw config JSON).
  Unknown envelope `format` or unsupported `format_version` values are refused (`422`), legacy
  config migrations run before validation, and the same URL, MQTT topic, range, enum, and
  second-opinion checks as `POST /api/settings` apply. Host-bound keys (`auth.session_secret`,
  `auth.oauth_token_secret`, `telemetry.installation_id`, and `api_key`) are always preserved. A
  file with `includes_secrets: false`, or with any value still `"***REDACTED***"`, changes
  preferences only: everything the shareable export leaves out keeps this install's value, whatever
  the file says, so stored credentials are never paired with another server's address. `warnings`
  says so, and also says when a backup turns sign-in off or shortens how long history is kept. Enabling authentication requires a valid bcrypt `password_hash`
  and valid `username` (`422` otherwise) so a redacted or corrupted backup cannot lock out the
  owner. If the imported `classification.model` is installed on disk it is activated via the model
  manager (`active_model.json`); otherwise the current active model is kept with a warning.
  Unavailable accelerator providers fall back to `"auto"` with a warning. Post-import hooks refresh
  telemetry, localized names, range filtering, MQTT connections, classifier reloads, second-opinion
  state, and camera health monitoring. Returns `changed_fields`, `reauth_required`,
  `restart_required_fields`, `env_overridden_fields`, and `warnings`.
- `GET /api/maintenance/taxonomy/status` (owner)
- `POST /api/maintenance/taxonomy/sync` (owner)
- `GET /api/maintenance/last-runs` (owner): the newest recorded run of each Maintenance job, so
  Settings › Storage & upkeep can say when each one last ran and what it found. `runs` holds one entry
  per job that has run: `kind` (`taxonomy`, `timezone_scan`, `timezone_repair`, `analyze_unknowns`,
  or the backfill kinds `detections` and `weather`), `status` (`completed`, `failed`, or for a
  backfill also `running` or `cancelled`), `started_at` where recorded, `finished_at`, `checked`
  (records looked at), `changed` (records repaired, found or queued) and `unchecked` (records it
  looked at but could not check, such as timezone lookups Frigate did not answer, or backfill
  errors). A scan with `unchecked` above zero is not an all-clear. A job with no entry has no
  recorded run. Runs are kept in the maintenance job history, so they survive a restart.
- `GET /api/maintenance/stats` (owner): total detections, the oldest one, the saved
  `retention_days`, and `detections_to_cleanup`: how many the saved retention deletes at the next
  cleanup. `kept_newest_per_species` is the per-species floor and `automatic_cleanup` says whether
  the scheduled cleanup runs (on start, then every 24 hours). The optional `retention_days` query
  parameter (0 to 36500) previews another window without changing anything:
  `preview_detections_to_cleanup` is how many detections that window would delete, counted with the
  cleanup's own rule (hidden detections count; favourites, the per-species floor and captures held
  for review are kept), and
  `preview_retention_days` echoes the window. Both are `null` without the parameter.
- `POST /api/maintenance/cleanup` (owner): runs the scheduled age cleanup now: deletes detections
  older than `retention_days` (favourites, the per-species floor and captures held for review are
  kept) and BirdNET-Go audio older than the same cutoff. Each day is sealed into daily totals before its captures are deleted,
  so species stats and the detection timeline keep counting it. If sealing fails nothing is deleted and the answer is
  `503`. With `retention_days` at 0 (unlimited) it answers `status: "skipped"`.
- `POST /api/maintenance/favorites/clear` (owner)
- `POST /api/maintenance/purge-missing-clips` (owner)
- `POST /api/maintenance/purge-missing-snapshots` (owner)
- `POST /api/maintenance/purge-missing-media` (owner): applies your configured missing-media
  policy to every detection whose Frigate event or media has gone. With the policy set to `delete`
  this **permanently removes** those detections, except one whose photo YA-WAMF still holds, or a
  favourite: those are marked missing instead. `mark_missing` and `keep` remove nothing.
  All three missing-media scan endpoints return an `errors` count for unsuccessful event checks.
  Timeouts, authentication/server errors and unusable responses leave the existing detection
  and its media state unchanged. Only confirmed absence applies the missing-media policy.
- `GET /api/maintenance/timezone-repair/preview` (owner): reports which legacy detections have a
  timestamp shift, validated against Frigate, and changes nothing.
- `POST /api/maintenance/timezone-repair/apply` (owner): applies those repairs. Requires
  `{"confirm": true}`; anything else is a `400`. Returns `409` while another maintenance job holds
  the lane.
- `POST /api/maintenance/video-classification/reset-circuit` (owner): reopens the live and
  maintenance video-analysis circuit breakers after a transient Frigate outage. Queued and running
  jobs are preserved, not discarded.
- `POST /api/maintenance/analyze-unknowns` (owner)
- `GET /api/maintenance/analysis/status` (owner): the video analysis queue. `pending` is the
  memory queue (at most `pending_capacity`). `durable_backlog` counts the jobs waiting in the
  database behind it, and `durable_backlog_by_origin` splits them by who started them (`auto`,
  `manual`, `batch`); both are as of `durable_backlog_counted_at`, refreshed about once a minute.
  `restore_page_size` is how many waiting jobs are moved into memory at a time, and
  `automatic_backlog_max_age_hours` how old an automatic job's capture may be before it is settled
  as not analysed. `settled_jobs_by_reason` counts jobs settled without running since startup, by
  the code kept on the capture: `auto_video_off`, `auto_video_backlog_expired` or `stale_timeout`.
  `GET /health` reports the same fields under `video_classifier`.
- `DELETE /api/maintenance/feedback/clear` (owner). Optional query parameter `source`
  (`all`, `manual_tag`, or `video_consensus`; defaults to `all`) deletes all personalization
  feedback or only one source, returning `status`, `message`, `deleted_count`, and `source`.
- `GET /api/cache/measurement` (owner, `no-store`). Without `measurement_id`,
  starts a read-only storage measurement or joins the one already running.
  Returns `id`, `status` (`running`, `completed`, `failed`), `started_at`,
  `completed_at`, `stats` (the cache-stats shape only on success), and `error`.
  Poll with the returned `measurement_id`; polling never starts a new scan.
  Up to 16 process-local results are retained. A missing/expired id or restart
  returns `404`; start a new measurement to recover. Each id has a 120-second
  deadline on the server. An id whose measurement finished before its deadline
  stays `completed`; one whose measurement had not finished by then reports
  `failed` from then on, even if that measurement finishes later, so no poll
  waits forever on a walk that never returns. A request without
  `measurement_id` then gets a new id with its own deadline: while the earlier
  measurement is still running the new id waits on it rather than starting a
  second one, and once it has ended a new measurement starts. The UI bounds each request to ten seconds and the polling session
  to ten minutes, retaining the pending id for Retry; after ten seconds of
  measuring it says a large media folder can take a few minutes, and a `failed`
  id shows **Couldn't load** with **Retry**. Slow filesystem I/O continues
  independently of the request.
- `GET /api/cache/stats` (owner). Includes `storage_available` (false when the media folder cannot
  be written, so nothing is being kept), `archive_count`, `archive_size_bytes` and the favourite
  counts by archive state. `garden_count`, `garden_size_bytes` and `garden_size_mb` describe the kept
  photos and clips of confirmed Garden animals; they are included in `total_size_bytes`. `cache_enabled` and `cache_snapshots` were removed with their settings.
- `GET /api/leaderboard/portraits?span=&limit=` (guest-rate-limited). This feeder's newest stored
  crop of each leading species, for the leaderboard's reel and spotlight; a species without one is
  absent. `film_url` is set once a film of that visit is made; for the six leading species a film
  not made yet is asked for in the background. Guests get films only when clips are shared.
- `GET /api/about/showcase?limit=` (guest-rate-limited). One recent crop per species, newest first;
  guests see the public media window, and nothing when snapshots are not shared.
- `GET /api/about/showcase/{event_id}.jpg?size=` (guest-rate-limited). The visit photograph at card
  size (`size=card`, the default, 480 px on its longer edge) or at the size of one cell in a wall
  of many (`size=tile`, 240 px), under the same access rules as `snapshot.jpg`. Checks local cache,
  favourite archive, manual-upload preview (for `manual_` visits, never contacting Frigate), and
  eligible cached thumbnails first; for known detections whose local copy was evicted by cache limits,
  falls back read-only to Frigate's cropped snapshot and caches only the resized JPEG in memory
  (never re-writing evicted visits to disk). Any other `size` is a 422; a missing or unusable photo
  is a 404; transient Frigate unavailability returns 503 with `Retry-After`.
- `GET /api/about/showcase/{event_id}.webm` (guest-rate-limited). A visit film: four silent seconds
  of 640x360 VP8 WebM cut from Frigate's recording around the visit's best snapshot and framed on
  the bird, under the same access rules as the clip. Answers byte ranges and is never cached. A film
  not made yet is asked for and answered 404 with `X-Film-Status: pending`; a full work queue also
  returns `pending` so a later request can try again. `unavailable` means the film cannot be made
  now, including an unwritable media folder, expired recording, non-Frigate visit or a retry delay.
  Generation admits at most eight jobs and renders one at a time. Missing recordings for active
  or very recent visits can be retried after 30 seconds; other temporary failures wait six hours.
  Failure records are bounded to 256 entries. The newest 40 films are kept under the media cache
  directory in `films/`. Each photo revision has an immutable film filename, so a delayed
  response cannot read a different revision published after its access check.
  A film requires image-bound recording timing and crop coordinates. New crops from Frigate's
  final snapshot retain this alignment, including a manually selected crop of another bird in
  that snapshot. Historical photos and video-derived choices without a proven recording moment
  keep their photograph. Each film is bound to its photo revision; changing the photograph
  invalidates it, including when that change happens during rendering. Legacy films without
  matching provenance are not served.
- `GET /api/about/portrait?utc_offset_minutes=` (guest-rate-limited). This feeder in a few facts:
  `started_at`, `visits` (the shared visit rule), `detections`, `species`,
  `busiest_day` (the viewer's calendar day, from the offset), `newest_arrival` (seen at least three
  times or confirmed) and `latest_visit` (with `film_url` once made). `scope` is `shared` for a
  guest, whose facts cover only the shared window of `shared_days`.
- `GET /api/about/community` (guest-rate-limited). The telemetry service's active install count,
  cached for an hour; `enabled` is false when update checks are off.
- `POST /api/cache/cleanup` (owner): applies age retention, removes cached media that no longer
  belongs to a capture (with the same locks as the background storage sweep) and enforces optional
  `media_cache_per_species_maximum` and `media_cache_max_size_mb` limits. Garden's kept media
  follows the same age retention and storage limit. Limits preserve detection history and
  favourites' media. Owner-confirmed captures and captures whose photograph the owner chose keep
  their main photograph while their clips, previews and alternate photo choices are still removed.
  Media is never removed to meet `media_cache_max_size_mb` when it is protected, so space used can
  stay above the limit. `snapshots_deleted`, `clips_deleted`, `previews_deleted` and `bytes_freed`
  include the media removed for no longer belonging to a capture.
  `media_cache_bird_scan_mode` accepts `standard` or `intensive`.

Published ordinary cache files left after a capture deletion are retried on startup
and hourly when optional limits are off, or by the background limit check when limits
are on. That check runs every five minutes while new media is saved, hourly when none is,
and after a check of 5 seconds or longer waits 120 times its duration, up to an hour. It
runs within five minutes of a limit being lowered, and early when new media fills the space
left under `media_cache_max_size_mb` and adds up to at least 2% of it. Between checks the
cache can pass that limit by 2% plus what is saved before the next check may start, and a
species can pass `media_cache_per_species_maximum` for up to an hour
([when limits are applied](setup/configuration.md#data)). Photographs and generated visit media no
longer have an enable/disable cache switch. Active media
writers and current parent records protect their files; failed local cleanup is retried
on the next pass. Favourite archives and hidden temporary files are outside this sweep.
Local atomic publication/deletion finishes before cancellation releases its coordination;
a stalled filesystem can therefore delay shutdown.

Archived favourite media is resolved before Frigate availability/context checks for MP4 and HEAD
requests. Byte ranges and the existing access/download permissions apply. HLS requests for
archived videos return 404 so the player uses the retained MP4; no archive transcoding is required.

### Backfill

- `POST /api/backfill` (owner): synchronously imports retained Frigate bird events.
- `POST /api/backfill/async` (owner): starts the same import as a background job.
- `GET /api/backfill/status` (owner): returns the latest detection or weather job; `kind` can be
  `detections` or `weather`.
- `GET /api/backfill/status/{job_id}` (owner): returns one retained job status, including persisted summaries after restart.
- `POST /api/backfill/weather` (owner): synchronously fills historical weather fields.
- `POST /api/backfill/weather/async` (owner): starts weather enrichment as a background job.
- `GET /api/backfill/reset/preview` (owner): returns `detection_count`, every detection a reset would
  delete now, hidden ones included. This is the number the confirmation states.
- `DELETE /api/backfill/reset` (owner): irreversibly deletes all detections and cached media after
  cancelling and awaiting in-process backfill work. With `?expected_count=N` it deletes only if `N`
  is still the number of detections once ingest has stopped; otherwise it answers 409 with
  `{"detail": {"code": "reset_count_changed", "detection_count": <current>}}` and deletes nothing.
  The count and the delete run in one write-locked transaction. A reset requested while another is
  under way also answers 409, with a sentence in `detail`.

Backfill accepts `day`, `week`, `month`, or `custom`. Custom `start_date` and `end_date` values are
calendar dates in the zone `X-Timezone` names, else the container's `TZ`, else UTC, and the final
day is inclusive. Detection import is idempotent by Frigate event ID: a stronger image result
can update classification fields, but it preserves existing audio confirmation, weather, same-species taxonomy, the strongest Frigate score,
and sublabel evidence. Backfill applies the same confidence, abstention, blocked-species, and trusted-
sublabel rules as live ingest. Completed snapshots are requested explicitly without a crop and valid,
aligned Frigate box/region metadata restores Frigate's tracked-object crop locally before that shared
gate, independent of the selected classifier's own detector-crop policy. Already-cropped and
temporally unaligned cached images do not receive those coordinates. Taxonomy from a replaced species
is cleared rather than attached to the new identity. Missing cached snapshots can still be repaired
for an existing row. Frigate history fetch or pagination failures fail the job explicitly; partial
history is never reported as a completed empty import. The `new_detections` count includes only
inserted rows; `updated` counts existing detections whose automatic classification improved.
Skipped and error counts are separate. Job status includes `last_progress_at`,
structured skip/error reason counts, and a terminal message. A completed detection import queues an
only-missing weather pass when the maintenance lane becomes available.

### Jobs

- `GET /api/jobs` (owner): returns the current server-owned background-work snapshot. The UI
  reads it from the pushed status (`GET /api/status`) rather than calling this.

The response keeps each workload in its own lane: `auto_video`, `video_analysis`,
`high_quality_snapshot`, `full_visit`, `backfill`, and `weather_backfill`. Each item includes its
event ID when applicable, status, current phase, progress counters and unit, timestamps, and an
application route. Lane summaries report queued/running/terminal counts, queue capacity,
`durable_backlog` (for the video lanes, the jobs waiting in the database behind the memory queue;
a video lane with only waiting jobs is listed as `queued`), `durable_backlog_counted_at` (for the
video lanes, when that database backlog count was last refreshed; `null` for non-video lanes),
configured and effective worker
concurrency, and a machine-readable blocker such as
`paused_after_failures`, `waiting_for_live_detections`, or `waiting_for_capacity`. A video
analysis that is waiting for Frigate to answer before it reads its event (as restored work does
after a restart) reports the phase `waiting_for_frigate` until Frigate answers.

`include_routine=false` omits automatic per-detection media work while retaining prominent
owner-triggered work. `limit` controls returned item detail (`1`–`500`); lane totals are calculated
before that item limit so capacity reporting remains accurate. This endpoint is a no-cache status
snapshot, not a destructive queue-control API.

### Integrations

- Audio:
  - `GET /api/audio/recent`
  - `GET /api/audio/history`: persisted BirdNET detections; `matched_visual_event_id` identifies a
    completed automatic video classification that agrees by species, time window, and source mapping;
    `scientific_name` is the species heard, or null when BirdNET-Go sent none
  - `GET /api/audio/summary`. Its `hourly_counts` is **deprecated**: it counts calls by UTC hour, the
    UI no longer reads it, and `GET /api/audio/activity-heatmap` gives calls by the viewer's local
    weekday and hour instead. It stays in the response so existing clients keep working. Each
    `top_species` row carries its `scientific_name` (null when the calls were stored without one):
    `species` is translated, so the scientific name is what asks the activity grid for that species.
    `daily_counts` counts calls per calendar day in the zone `X-Timezone` names, else the container's
    `TZ`, else UTC, so a call is filed under the viewer's own date. `window_start` and `window_end`
    state the window counted: a guest's window is the requested one narrowed to the public history,
    so a client can tell when the start of its day was left out. Each `sources` entry is one
    BirdNET-Go source, identified by its `sourceId` and node rather than its name, so a source
    renamed in BirdNET-Go is one entry under its newest `source_name` with all of its calls.
    `source_id` is BirdNET-Go's id for it, which tells apart two sources that share a name (a
    stream whose address changed gets a new id); it is null for calls from before BirdNET-Go sent
    ids. `source_node` is the BirdNET-Go install the source belongs to, null when its calls name none.
    Install and id are compared exactly as sent, case included, after trimming whitespace at either
    end. A call whose id was refused is listed with no id and no name, on its own install.
    `source_count` counts these sources. A guest's sources, labels and source filters are read from
    the shared window only. With `only_hidden`, sources are read from hidden calls
  - The `source` filter of `GET /api/audio/history`, `GET /api/audio/summary` and
    `GET /api/audio/activity-heatmap`, and `search` where it covers sources, also find every call of
    a source whose id or any name it has carried contains the text, so filtering by a source's old
    or new name finds its whole history. As before, the text also matches a call whose own stored
    sensor or payload contains it, so a filter can return calls of more than one listed source
  - The `species` filter and `search` of the same three endpoints match the name BirdNET-Go stored
    and the scientific name, and also the name a call is shown under in the request's language when
    that name comes from the species catalogue or the eBird name store (a species only ever heard),
    so a search for the name on screen finds it. From three characters they also match the species
    catalogue's other names for a heard species: its names in every language the catalogue holds,
    its recorded scientific synonyms, and the names recorded under those synonyms (so
    `Eurasian Jackdaw` finds calls of *Coloeus monedula*). A text found in the other names of more
    than 20 heard species is too common to be a name, and then only the shown name is matched. The
    shown and catalogue names are compared case-insensitively in any script; the stored name and the
    scientific name are compared by SQLite, which ignores case for ASCII letters only. All of it is
    read from local files
  - `GET /api/audio/history`, `GET /api/audio/summary` and `GET /api/audio/activity-heatmap` take
    `days` (1 to 3650, default 30), counted on the local clock of the zone `X-Timezone` names, else
    `TZ`, else UTC, as the Leaderboard's spans are. `days=1` is the last 24 hours: this local hour so
    far and the 23 before it, the same window as `span=day`. `days=2` or more is that many local
    calendar days, today so far included, opening at local midnight: `days=7` and `days=30` cover
    the same calls as `GET /api/audio/species` with `span=week` and `span=month`, and `daily_counts`
    never has more than `days` entries (two for `days=1`, whose 24 hours can touch two dates).
    `days` counts back from `end_date` when only that is given. An exact instant stands in for now,
    so a client that makes several reads can name one `end_date` and have them all count the same
    window even when an hour or midnight passes between them. A calendar day is counted whole, as
    the last of the `days` days, and `days=1` is then that whole day. A `start_date` replaces `days`
  - The same three endpoints read an explicit `start_date`/`end_date` pair in place of `days`. Each bound accepts either an ISO 8601
    timestamp or a calendar day (`YYYY-MM-DD` or `today`, expanded to inclusive local day bounds in
    the zone `X-Timezone` names, else `TZ`, else UTC). Inverted ranges (`start_date > end_date`)
    or custom pairs longer than 365 days return `422`. Both requested ends are inclusive: a
    call at exactly `start_date` or exactly `end_date` is counted. A guest's window is then cut to the
    public history. Its start is an inclusive UTC midnight; in today-only mode its end is the next UTC
    midnight and is exclusive, so a call at exactly that midnight is never shared, whatever `end_date`
    asks for. `window_end` then reports that exclusive cutoff, and the summary's `window_shortened` is
    true when the shared history begins later than the window asked for. Audio history settles its
    window once per load and sends it to all three: **Today** the viewer's local midnight and the
    moment of the load, both in UTC; **Last 7 days** to **Last 365 days** the first calendar day and
    the moment of the load; **Last 24 hours** `days=1` and the moment of the load; and **Custom**
    `YYYY-MM-DD` calendar days
  - `GET /api/audio/activity-heatmap`: calls heard by weekday and hour, in the zone the
    `X-Timezone` header names, else the container's `TZ`, else UTC. It takes the summary's window
    (`days`, or `start_date`/`end_date`) and filters (`species`, `source`, `min_confidence`), so its
    `total_count` always equals the summary's `total`. Cells have the camera grid's shape
    (`day_of_week` 0 for Sunday, `hour`, `count`) with `max_cell_count`, and `window_start` and
    `window_end` state the window counted. Optional `scientific_name` limits it to one species exactly
    (case-insensitive); `species` is a search over the stored common name and finds every name
    containing the text. A guest gets the public window, and a `source` filter is
    ignored when camera names are private
  - `GET /api/audio/heard-groups?start_date=&end_date=`: BirdNET-Go calls in a window of at most
    93 days. A call that supports a visit the pipeline confirmed (same species, a microphone mapped
    to that camera, within the visit widened by the correlation window) is counted on that visit in
    `matched_visits`, call by call. The rest fold per species into bouts across silences of up to
    `gap_seconds` (300): first and last call, call count, strongest confidence and the BirdNET-Go id
    of the strongest servable call for the spectrogram. Guests get the public window, no visit older
    than it, and no source names when camera names are private; `truncated` says the window held
    more than 20,000 calls
  - `GET /api/audio/species`
  - `GET /api/audio/context`
  - `GET /api/audio/context/event/{event_id}`: nearby BirdNET detections for one persisted visual
    event, using the configured correlation window and camera-to-audio-source mapping. Both retain
    their established array response. The `X-YAWAMF-Audio-Suppressed-By-Mapping` response header
    counts detections that fell inside the correlation window but were excluded by the mapping, so
    clients can distinguish "nothing was heard" from "something was heard on an unmapped microphone"
    without breaking consumers of the response body. Event-scoped rows expose `scientific_name` and
    `matches_visual`; the latter checks canonical `species_id` first (falling back to normalized
    species names) and is true when the row independently confirms the persisted visual species,
    including audio that arrived after initial event processing.
  - `GET /api/audio/fusion/event/{event_id}`: explainable audio+visual confidence fusion for one
    persisted visual event. Preserves raw `visual_score` and `audio_score` unchanged and returns
    `fused_score`, `score_delta`, `agreement_state` (`agreement`, `disagreement`, `no_audio`,
    `unmapped_sensor`, `unknown_visual`, `owner_confirmed`), `admission_policy` (`visual_only`),
    `explanation_code`, `explanation`, `selected_call`, and structured `factors` (visual gate,
    temporal weight, sensor link quality, correlation quality, match basis, boost cap reason, and
    mapping-suppressed count). Enforces `show_audio` for guests, hides hidden or out-of-window
    events and calls, redacts sensor identifiers when `show_camera_names` is off, and never adjusts
    `manual_tagged` owner confirmations.
  - `GET /api/audio/sources` (owner only; guests receive `403`): the BirdNET-Go sources a camera
    can be linked to, one entry per stream on each install, newest first (`limit`, `1`–`100`,
    default `20`). Each entry has `mapping_value` (the stream's `source_id`, or for a source that
    sends no id the name exactly as its calls carry it), its current `source_name`, `source_node`
    (the install), `installs_sharing_id` (every install sending the same id, decided before `limit`;
    empty unless more than one), `last_seen` (the newest visible call carrying `mapping_value`) and `names`: every
    name it carried, in the spelling its calls carried, current first, each with `last_seen` (null
    when only hidden calls carry it), `current`, and `offer_link_by_id`, true for an earlier name
    only this stream has carried, in one spelling, no source carries now, and last heard (hidden
    calls included) before the current name (the spelling is read from each stored name's oldest
    and newest call, so a variant used only in between is not seen),
    decided from every kept call before `limit` applies. Read by index seeks on
    the stored history's source columns, so a stream heard long ago is listed beside a busy one.
  - `GET /api/audio/spectrogram/{birdnet_id}`: proxies the BirdNET-Go spectrogram PNG so no
    BirdNET-Go host or token reaches the browser. `width` is `64`–`1600` (default `400`).
  - `GET /api/audio/clip/{birdnet_id}`: proxies the matched audio clip, forwarding the client's
    `Range` header so `<audio controls>` can seek.

  Both honour **Share audio with guests**: with it off, a guest gets no audio at all.

`GET /api/events` accepts `event_id` for an exact Frigate event lookup. It retains the same guest
history, hidden-event, and camera-privacy restrictions as the paginated event list.
- eBird:
  - `GET /api/ebird/export` (owner only; guests receive `403`). Exports precise configured location, camera names and non-hidden history in the selected date range. Local CSV export does not require enabling eBird or configuring its API key. Supported legacy owner authentication and auth-disabled owner-equivalent access are preserved.
  - `GET /api/ebird/nearby`: recent eBird sightings around the feeder. A request with
    `species_code`, `species_name` or `scientific_name` includes provisional sightings.
    `species_code` is an eBird code (3 to 12 lowercase letters and digits, as a Notable nearby
    report carries it) and is used before the names; anything else is refused with `422`. A
    subspecies group, such as Fox Sparrow (Red), is searched as its species, named by `reportAs`
    in eBird's taxonomy, because eBird answers this read per species; `species_code` in the
    response is the code searched. If no code is given and neither name can be resolved, the
    response contains general sightings and a warning. Each sighting includes eBird's validity and
    review flags (`obs_valid`, `obs_reviewed`) and, when valid, its `checklist_id` (`subId`,
    matching `^S[0-9]{1,20}$`) and `location_id` (`locId`, matching `^L[0-9]{1,20}$`); missing or
    malformed IDs serialize as `null`. The UI uses these IDs to group reports by place and link
    directly to eBird checklists.
  - `GET /api/ebird/notable`: recent rare or unusual reports around the feeder, using the same
    sighting shape including `checklist_id` and `location_id`.

  Both are public reads when public access is on, held to the guest rate limit, because each one
  spends the owner's eBird key. A guest's search always centres on the location at the precision the
  owner shares (approximate unless **exact** is chosen). The owner may pass both `lat` and `lng`
  to search another place. The routes validate `lat` (`-90` to `90`) and `lng` (`-180` to `180`)
  before making any eBird requests. Valid coordinates supplied by a guest have no effect on the search.
- iNaturalist:
  - `GET /api/inaturalist/status`
  - `GET /api/inaturalist/oauth/authorize`
  - `GET /api/inaturalist/oauth/callback`
  - `DELETE /api/inaturalist/oauth/disconnect`
  - `POST /api/inaturalist/draft`
  - `POST /api/inaturalist/submit`: both answer `409` for a capture
    [held for review](#captures-held-for-review), and nothing is sent. Confirm it or give it another
    species first.
  - `GET /api/inaturalist/seasonality`
- Location:
  - `GET /api/location/reverse-geocode`: resolves `lat` and `lon` to a state, country, and place
    guess, used to fill the location fields the eBird export needs. Returns `502` when the upstream
    geocoder cannot be reached.
- Email OAuth and testing:
  - `GET /api/email/oauth/gmail/authorize`
  - `GET /api/email/oauth/gmail/callback`
  - `GET /api/email/oauth/outlook/authorize`
  - `GET /api/email/oauth/outlook/callback`
  - `DELETE /api/email/oauth/{provider}/disconnect`
  - `POST /api/email/test`: answers `200` only when the mail was accepted. A send that was not
    accepted answers `502`, and one that got no answer in 30 seconds `504`, each with a `detail`
    that says what to check; the mail server's own words stay in the log. A test email that could
    not be built answers `500` and does not point at the mail settings.

OAuth authorization, disconnection and submission require owner authentication. Only the three
exact GET callback routes accept a provider redirect without a login header. They require a
provider-bound, single-use state issued by the owner authorization route, expiring after ten
minutes. Invalid, expired or replayed state returns `400` before contacting the provider.
Pending flows are held in memory (at most 256); after a restart, start the connection again.
The callback exception grants no owner role and does not expand cookie authentication.

### Debug (owner)

- `GET /api/debug/config`: the full settings dump with secrets hidden. Passwords,
  tokens, signing and encryption secrets and password hashes are replaced by
  `***REDACTED***`; keys whose names look secret-bearing are hidden too, so a
  newly added secret cannot appear in the dump.
- `GET /api/debug/db/stats`
- `GET /api/debug/connectivity`
- `GET /api/debug/fs/models`
- `GET /api/debug/system`: host platform, Python version, `/data` disk usage, and a bounded
  SQLite `db` probe (`ok`, `latency_ms`, `error`) used by the About pipeline Database step.
- `GET /api/diagnostics/errors`
  Diagnostic entries redact credential-shaped fields, known configured secret values
  and common credential URLs at collection and export. Context is copied and bounded
  (2,048 characters per string, 64 items per collection, depth eight and 512 nodes
  per payload field); truncation is marked. Source/correlation fields remain present.
  Failed redaction-context lookup drops details rather than interrupting ingestion.
  Repeats of one fault are one entry: events with the same `source`, `component`,
  `reason_code` and `severity`, whose messages differ only in tokens containing digits
  (event ids, counts, durations), share an entry carrying `count`, `first_seen` and
  `last_seen`. `timestamp` equals `last_seen`, `id` stays the first occurrence's, and the
  other fields are the newest occurrence's. `total_events` counts entries;
  `total_occurrences` counts every recorded occurrence held. The same shape is used for
  `backend_diagnostics.events` in the workspace and bundle responses.

- `GET /api/diagnostics/workspace` *(deprecated)*: deprecated in favor of `GET /api/diagnostics/health`,
  `GET /api/diagnostics/snapshot`, `GET /api/diagnostics/captures/recent`, and
  `GET /api/diagnostics/errors`. Focused video failure candidates include
  warning, error and critical events, excluding circuit summaries and successful
  CPU recovery or successful snapshot fallback. Routine photo updates and cache
  reuse remain in recent activity.
  Failure candidates are selected from the bounded diagnostic snapshot before
  recent activity is limited to eight events; an older failure can remain visible.
  The newest failure or circuit cause supplies `likely_last_error`, so an older
  circuit cannot override a newer failure. CPU recovery events identify their
  worker pool at the top level.
- `GET /api/diagnostics/bundle`: the whole owner diagnostics bundle as one exportable JSON
  payload, with the recorded backend history. Health no longer downloads it: its **System
  snapshot** reads `GET /api/diagnostics/snapshot` instead. `limit` is `1`–`1000`
  (default `200`). Each request gathers fresh server health, classifier, queues and
  bounded recent diagnostics even when no local UI error exists. The response includes
  `generated_at`, `schema_version` and `server.startup_instance_id` to identify its capture.
  It is a support snapshot, not a restorable configuration/history backup.
  Workspace and bundle responses also include optional `system_telemetry` evidence
  in the `/api/system-telemetry/history` response shape. The owner-only `drm_diagnostics`
  field retains the last two timestamped probe summaries: read/error and client-turnover
  counts, and at most 64 allow-listed counter observations each. Counter observations
  include current/previous busy and total values, units and measurement-state codes;
  arbitrary driver/engine text, raw procfs, client IDs and exception messages are excluded.
  It reads the existing bounded history without sampling or inference; unmeasured accelerator values remain null.
  The workspace also carries `connections`, in the shape of `GET /api/diagnostics/connections`,
  measured before `health` so the two agree.
- `GET /api/diagnostics/connections`: the broker session and Frigate's API as last measured, for
  the Health page and the sidebar's live tile. `mqtt` has `state` (`connecting`, `connected`,
  `disconnected`, `not_configured`, `stopped`), `server`, `port`, `connected_since`,
  `last_attempt_at`, `last_failure_at`, `last_error` (the broker client's own words) and
  `last_error_cause`, the cause read from that failure as a code the page words in its own language
  (`host_not_found`, `refused`, `timeout`, `not_authorised`, `unreachable`; null while connected or
  before any failure). `frigate`
  has `state` (`reachable`, `unreachable`, `unchecked`), `url`, `checked_at`, `last_success_at`,
  `last_failure_at`, `last_failure` (`timeout`, `connection`, `unauthorized`, `server_error`) and
  `availability` (what Frigate last announced on its MQTT availability topic, `unknown` without the
  broker). `server` and `url` are reduced to `scheme://host[:port]`: userinfo, path, query and
  fragment are never returned, since any of them can carry a credential (a reverse-proxy token in
  the path, for example). `last_error` keeps the client's wording with every address in it reduced
  the same way and `name=value` credentials replaced by `***REDACTED***`. The same applies to the
  workspace, the diagnostics bundle and the log lines for these connections.
  Every Frigate request the app makes updates the reading; one older than a minute is
  refreshed with a single `api/version` request (5 s timeout) before it is returned. A state change
  is pushed to owners over `GET /api/sse` as `{"type": "service_connections_changed"}` with no
  payload; guests never receive it.
- `POST /api/diagnostics/clear` *(deprecated)*: deprecated legacy workspace control (migrate callers to
  `GET /api/diagnostics/health`, `GET /api/diagnostics/snapshot`, `GET /api/diagnostics/captures/recent`,
  and `GET /api/diagnostics/errors`). Removes every backend history entry, and every dismissal with it.
- `POST /api/diagnostics/dismissals` *(deprecated)*: deprecated legacy workspace control (migrate callers to
  `GET /api/diagnostics/health`, `GET /api/diagnostics/snapshot`, `GET /api/diagnostics/captures/recent`,
  and `GET /api/diagnostics/errors`). Hides backend history entries on Health for everyone (owner
  only). The body is `{"entries": [{"id": "<entry id>", "count": <the entry's count>}]}`, 1 to 200
  entries, `count` an integer of at least 1. Each dismissal covers the entry up to the number of
  occurrences the owner saw, never past the occurrences the entry has; any occurrence recorded
  after those ends the dismissal. Occurrences are counted rather than timed, so a clock that steps
  back cannot keep a repeat hidden. The answer is `{"dismissed": [{id, component, reason_code,
  dismissed_count, dismissed_at}], "missing": [ids]}`, where `missing` names entries no longer in
  the history. Dismissals are not persisted: they live in memory beside the history, which is in
  memory too, so a clear or a restart removes both together.
- `POST /api/diagnostics/dismissals/restore` *(deprecated)*: deprecated legacy workspace control (migrate callers to
  `GET /api/diagnostics/health`, `GET /api/diagnostics/snapshot`, `GET /api/diagnostics/captures/recent`,
  and `GET /api/diagnostics/errors`). Shows dismissed entries again (owner only). The body
  is `{"ids": [...]}`, 1 to 200; the answer is `{"restored": [ids that had a dismissal]}`.
  In `GET /api/diagnostics/errors`, the workspace and the bundle, every event carries `dismissed`
  and, while it is true, `dismissal` (`dismissed_count`, `dismissed_at`); the snapshot counts
  `dismissed_events`, and the bundle summary repeats that count.
- `GET /api/diagnostics/health`: owner-only live subsystem health (`DiagnosticsHealthDetailResponse`)
  returning `generated_at`, sanitized live `health` readings, measured `connections`
  (`GET /api/diagnostics/connections` shape), and `measured_problems` derived strictly from current
  measured live state (never from historical `error_diagnostics_history` entries). Always responds
  with `Cache-Control: private, no-store` and redacts secrets, URL credentials, and host paths.
- `GET /api/diagnostics/snapshot`: owner-only sanitized support snapshot (`SupportSnapshotResponse`,
  schema `2026-12-20.system-support-snapshot.v1`) returning `generated_at`, `app_version`, sanitized
  live `health`, `connections`, `measured_problems`, full `system_telemetry` history (preserving
  DRM/GPU/CPU/memory diagnostics), and the latest 20 bounded `recent_captures`. Always responds with
  `Cache-Control: private, no-store`, does not trigger Frigate video sample probes, and excludes
  historical incident workspace sprawl.
- `GET /api/diagnostics/captures/recent`: owner-only bounded list of recent bird and Garden captures
  (`RecentCaptureDiagnosticsResponse`) with query parameters `limit` (`1`–`100`, default `25`) and
  optional `kind` (`bird` or `garden`). Always responds with `Cache-Control: private, no-store`.
  Reads bounded candidates directly from `detections` and `garden_captures` (enriched with one
  indexed batch trace summary query), merges and sorts deterministically by
  `(observed_at DESC, capture_kind ASC, capture_id DESC)`, excludes blocked Garden captures and
  orphan traces, and includes soft-hidden birds with `outcome="hidden"` because this endpoint is
  strictly owner-only diagnostics. Performs no filesystem/media checks or upstream Frigate requests.
- `GET /api/diagnostics/captures/bird/{event_id}`: owner-only per-capture diagnostic timeline and
  sanitized subsystem evidence for a bird detection (`CaptureDiagnosticLogResponse`, schema
  `2026-12-20.capture-diagnostic-log.v1`). Always responds with `Cache-Control: private, no-store`
  and returns `404` when the detection does not exist. Merges bounded recorded pipeline trace steps
  (up to 64 steps per capture, 8 KiB serialized `data` per step, 14-day retention) with rich
  reconstructed steps and evidence from `detections`, `snapshot_candidates`, `audio_detections`,
  and local media/archive state without making upstream network calls. All credentials, URL
  userinfo/query tokens, and container filesystem paths are redacted.
- `GET /api/diagnostics/captures/garden/{capture_id}`: owner-only per-capture diagnostic timeline
  and sanitized subsystem evidence for a Garden capture (`CaptureDiagnosticLogResponse`, schema
  `2026-12-20.capture-diagnostic-log.v1`). Always responds with `Cache-Control: private, no-store`
  and returns `404` when the capture does not exist or has been blocked/revoked. Combines recorded
  SpeciesNet, media-retention, and owner-action trace steps with reconstructed evidence from
  `garden_captures`, `garden_motion_sources`, `garden_automatic_checks` (including effective crop
  long-edge pixel detail against the 64 px auto-naming floor), `garden_identifications`,
  `garden_owner_identifications`, `garden_domestic_routes`, `garden_saved_crops`, and
  `garden_kept_media`. Revoked/human-rejected captures never retain trace rows.

### Model evaluation (owner)

Runs labelled-image accuracy evaluation or a compatibility-only device sweep.
Installed classifiers are the default accuracy scope. A compatibility run also
checks installed crop detectors. `model_ids` narrows both groups to the requested
installed, ready artifacts; crop-only requests require both `compat_only=true`
and `sweep_devices=true`. A missing requested artifact fails rather than checking
an unrelated model. `sweep_all_models=true` can download the registry. Evaluation temporarily switches the
active model and attempts to restore it afterwards. Avoid competing model changes
during a run and verify the selected model/provider when it finishes.
See [Model evaluation](features/model-evaluation.md).

- `POST /api/diagnostics/model-eval/runs`: start a run.
- `GET /api/diagnostics/model-eval/runs`: list runs.
- `GET /api/diagnostics/model-eval/runs/{run_id}`: one run's status and results, in the declared
  shape `ModelEvalRunResponse`; a field the run's summary file holds beyond that shape is not
  answered. `available_artifacts` lists the result files this run wrote, in the order
  `summary.json`, `confusions.csv`, `runtime.json`, `results.jsonl`, `device_matrix.json`; clients
  offer those and no others. It is empty, and `in_progress` is true, while a run has not written
  its first summary.
  - `error_code` says why a run stopped early: `no_models`, `models_not_ready`,
    `finder_needs_provider_check`, `no_test_birds`, `no_test_photos`, `network`, or `unexpected`
    for anything else, including runs recorded before codes existed. It is `null` otherwise. The
    text of what was raised is written to the server log only and is never part of an answer.
    `GET …/runs` (`ModelEvalListResponse`) carries the same `error_code` per row.
  - `skipped_models[].reason` is `activation_failed` or `reload_failed`, with no free text.
  - In `device_matrix.json`, a model that could not be checked has `error` set to
    `activation_failed` or `provider_sweep_failed`. Files written before codes were recorded may carry text after
    the code; clients read the code before the first `:` and treat anything else as unknown.
  - Clients translate these codes; a `warnings[].message` is diagnostic text for the summary file,
    not copy to display.
- `GET /api/diagnostics/model-eval/runs/{run_id}/{artifact}`: download an existing run
  artifact with owner authorization. Compatibility-only runs normally write `summary.json`
  and `device_matrix.json`; accuracy/per-image files are not implied. An allowed filename
  that this run did not write returns `404`. The media-only session cookie does not authorize
  these downloads; browser clients use the owner API client, then download the fetched blob.
- `POST /api/diagnostics/model-eval/runs/{run_id}/cancel`: stop a run in progress.
- `DELETE /api/diagnostics/model-eval/runs/{run_id}`: delete a run and its artifacts.

A minimal compatibility-only request for one installed classifier is:

```http
POST /api/diagnostics/model-eval/runs
Authorization: Bearer <token>
Content-Type: application/json

{
  "sweep_devices": true,
  "compat_only": true,
  "model_ids": ["dinov2_b14_inat21_metadata_336"]
}
```

The response is `{"run_id": "<run-id>"}`. Poll that run's status, then fetch the
artifacts appropriate to its mode. A successful sweep proves compatible execution on the tested
inputs, not accuracy at a new feeder. Deleting a run permanently removes its evidence
and files; download evidence you need before deleting it.

To check only RF-DETR Nano without activating an identification model, use:

```json
{
  "sweep_devices": true,
  "compat_only": true,
  "model_ids": ["bird_crop_detector_accurate_rfdetr_nano"]
}
```

This still fetches the evaluation image panel and runs disposable native probes.
It records host-specific crop eligibility and recommendations. Loaded crop
sessions adopt a changed recommendation on their next use; an unchanged failed
accelerator keeps its CPU fallback rather than retrying every frame.

### AI Usage Stats (owner)

- `GET /api/stats/ai/usage`
- `DELETE /api/stats/ai/usage`

`estimated_cost_usd` is an estimate only for usage that has a rate in the pricing registry. A
breakdown row for a model with no rate has `priced: false` and `estimated_cost_usd: null`, never
`0`. The total covers the priced rows only, and `priced_calls`, `unpriced_calls`, `priced_tokens`,
`unpriced_tokens` and `unpriced_models` say what it leaves out; the total is `null` when there was
usage and none of it had a price. A rate of zero that the owner entered is a price.

## Rate Limiting

- Login endpoint has strict per-IP limits.
- Guest/public endpoints are rate-limited by public-access settings.
- Video share-link creation is rate-limited.

The public `/api/auth/status` response advertises `public_access_rate_limit_per_minute`
so clients can pace history refreshes. Limits apply per endpoint and client address;
the field is pacing metadata and grants no extra access.

## Compression

The bundled nginx gzips `application/json` responses of 1 KiB or more under `/api/`, including
`GET /api/classifier/labels` (about 214 kB uncompressed and 72 kB compressed). Compression is
off for `/api/sse`, video clips and HLS, and images and audio are never compressed. JSON
responses carry no secret beside reflected request input, and JSON reads authenticate with a
Bearer header that a cross-site page cannot send, so compression does not create a BREACH
length oracle.

## Best Practices

1. Prefer JWT auth over legacy API key.
2. Use HTTPS in production.
3. Put YA-WAMF behind a reverse proxy with explicit trusted proxy hosts.
4. Treat Swagger/OpenAPI as canonical for integration code generation.

5. Use SSE (`/api/sse`) for realtime UI updates instead of short polling. Owner streams
   carry detailed messages. `garden_history_changed` is an owner-only invalidation
   emitted after an automatic Garden result is committed, including removal for person
   evidence. It contains no capture ID or metadata; reread the owner-only Garden history
   with the current filters. `audio_detected` is an owner-only invalidation sent when a new
   BirdNET-Go call is stored (not for a redelivered call or a diagnostic); it carries no
   detection, so reread `GET /api/audio/recent` or `GET /api/audio/summary`. `status` carries the
   whole owner status snapshot (see `GET /api/status`), so a page follows jobs, connections,
   cameras, the model and host load without polling. Guest streams carry only the
   `public_history_changed`, `public_history_narrowed` and `public_access_changed` invalidations,
   in addition to connection/heartbeat frames; none carries an ID or any other field. Fetch
   allowed data through the public HTTP API and refresh sharing preferences.
   `public_history_narrowed` means records left the shared history (a delete, including an
   automatic false-positive removal, or a detection or audio call that was just hidden). Discard answers
   requested before the signal and use the next scheduled refresh to reread within the guest rate
   limit. `public_history_changed` covers new captures, other detection updates and restored audio
   calls. Clients can keep earlier answers until that refresh.

## See Also

- [Getting Started](setup/getting-started.md)
- [Configuration](setup/configuration.md)
- [Authentication & Access](features/authentication.md)
- [Troubleshooting](troubleshooting/diagnostics.md)

### Local audio visibility

- `PATCH /api/audio/history/{detection_id}` (owner): set `{ "hidden": true }` to hide a local
  audio detection, or `false` to restore its history row. Returns `{ "id": 123, "hidden": true }`;
  unknown IDs return 404. Hiding removes buffered evidence and excludes the row from history,
  summaries and future correlation. This does not write to BirdNET-Go.


### Saved Garden animal crops

Garden capture responses include nullable `crop_url` and `crop` evidence alongside
`snapshot_url`. A crop is a separate saved preview, never a replacement for the full
photo used by identification. `crop_url` is emitted only for a confirmed capture with
saved pixels. Its evidence records source kind/checksum, frame and crop dimensions,
normalized XYWH box, source time window, aligned Frigate frame time when applicable,
and the saved JPEG checksum.

- `GET /api/garden/{capture_id}/crop` returns the private JPEG, `404` when unavailable
  or no longer confirmed, and `409` if its checksum differs from the evidence.
  Signed-in browsers may use their owner media session cookie for this read-only
  image request. With public access on, a guest reads it under the same rules as the
  Garden snapshot (a confirmed capture inside the public history and media windows, with
  photographs shared), rate-limited; anything else is `404`.
- `GET /api/garden/crops/storage` (owner) returns `count`, `bytes`, `limit` and
  `max_bytes_per_crop` for the bounded preview store. Storage statistics and review actions
  require API authentication; the media cookie does not authorize them.

Both endpoints require the Garden beta. Media responses
use `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.
Person revocation, dismissal and history cleanup remove saved pixels. Preview
reclamation retains capture/name metadata; crops do not make expired originals
confirmable, restorable or usable as full-frame model input.
