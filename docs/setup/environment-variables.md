# Environment variables

Reference for deployment settings read by the configuration loader, plus the
operator controls listed below. Many settings also have controls in **Settings**;
[UI/file-only settings](#uifile-only-settings) have no environment override.
Use documentation from the same application release as your image when configuring
a stable installation.

## How overrides work

- **Precedence:** environment variable → `config/config.json` (what the UI writes)
  → built-in default. **If an env var is set, it wins and the matching field
  becomes read-only-in-effect**: editing it in the UI won't stick across a
  restart because the env value is re-applied on load.
- **Naming:** `SECTION__FIELD`, upper-case, with a **double underscore** between
  the section and the field (and again for nested notification channels, e.g.
  `NOTIFICATIONS__DISCORD__WEBHOOK_URL`).
- **Booleans** are the strings `true` / `false` (case-insensitive). **Numbers**
  are plain digits. **Lists** are comma-separated.
- **Pass them to the container** under `environment:` in your Compose file. A
  `.env` file supplies Compose interpolation values; it does not inject every
  variable into the container. The supplied Compose file maps names such as
  `MQTT_SERVER` to `FRIGATE__MQTT_SERVER`. Add an explicit `environment:` entry
  for an application variable not already mapped there.
- **Secrets** (tokens, passwords, API keys, webhook URLs) are redacted as
  `***REDACTED***` in the ordinary Settings API and never logged. A settings save or
  configuration export can still contain the effective secret: protect `/config`
  and exported backups. Environment variables are not a secret vault.

---

## Compose image selection and container metadata

These values choose or identify the container itself; they are not application
settings and do not follow the `SECTION__FIELD` precedence rules above.

| Variable | Default | Description |
| --- | --- | --- |
| `YAWAMF_MONALITHIC_IMAGE` | `ghcr.io/jellman86/yawamf-monalithic` | Compose-only image repository override. The established `MONALITHIC` spelling is retained for compatibility. |
| `YAWAMF_MONALITHIC_TAG` | `latest` | Compose-only channel/flavor tag. Unsuffixed tags use the full compatibility image; optional `-cpu`, `-intel`, and `-cuda` suffixes select smaller runtime families. Change only this value when switching flavors; the established `MONALITHIC` spelling is retained for compatibility. See [Hardware acceleration](hardware-acceleration.md). |
| `YAWAMF_IMAGE_FLAVOR` | built into the image | Read-only image identity shown in runtime diagnostics and telemetry (`full`, `cpu`, `intel`, `cuda`, or `rpi`). Do not override it: changing the value does not install a runtime. |

---

## Core & general

| Variable | Default | Description |
| --- | --- | --- |
| `YA_WAMF_API_KEY` | _(unset)_ | Deprecated owner API-key authentication, accepted via `X-API-Key` (counts as owner even while public access is on as of `v2.27.0`; removed in `v3.0`). Prefer the owner login; public/auth routes follow their own access rules. |
| `CONFIG_FILE` | `/config/config.json` | Path to the persisted config file. |
| `DB_PRE_MIGRATION_BACKUP_RETENTION` | `10` | Number of newest automatic pre-migration backups to keep for each database (`speciesid.db` and `species_catalog.db`); values below `1` still retain one restore point. Manual backups are unaffected. |
| `DB_POOL_SIZE` | `5` | Database connections shared by every request. Each carries its own SQLite page cache (`DB_CACHE_SIZE_KB`, 64 MB by default), so raising this costs memory. |
| `DB_CACHE_SIZE_KB` | `64000` | Per-connection SQLite page cache in kilobytes (`2000`–`262144`). Lower this when raising `DB_POOL_SIZE` on memory-constrained hardware so the pool stays within RAM limits. |
| `YAWAMF_READ_CACHE` | `1` | Short-lived in-process single-flight read cache for repeated dashboard summary, visit-list, and event-list queries. Set to `0` to disable when diagnosing or benchmarking uncached reads. |
| `DB_POOL_ACQUIRE_TIMEOUT_SECONDS` | `60` | How long a request waits for a free connection before being refused with `503`. Unless set explicitly, derives twice `DB_BUSY_TIMEOUT_MS` in seconds; an overloaded request may still exhaust that wait. Detection ingest always waits regardless of this setting. `0` waits indefinitely. |
| `DB_POOL_SLOW_HOLD_WARN_MS` | `1000` | Log a warning naming any code that keeps a connection longer than this. Use the label to investigate slow queries or work held inside a connection. |
| `DB_POOL_SLOW_ACQUIRE_WARN_MS` | `250` | Log a warning when a request waits longer than this for a connection. |
| `DB_BUSY_TIMEOUT_MS` | `30000` | How long SQLite waits for the database lock before giving up on a statement. |
| `MAINTENANCE__MEDIA_INTEGRITY_SCAN_ENABLED` | `false` | Periodically re-check detections against Frigate and apply `MAINTENANCE__FRIGATE_MISSING_BEHAVIOR`. Off until you turn it on. |
| `MAINTENANCE__MEDIA_INTEGRITY_SCAN_MEDIA` | `any` | What must be absent upstream to count as missing: `any`, `clip`, `snapshot`. |
| `MAINTENANCE__MEDIA_INTEGRITY_SCAN_INTERVAL_HOURS` | `6` | Hours between scans. |
| `MAINTENANCE__MEDIA_INTEGRITY_SCAN_BATCH_SIZE` | `1000` | Detections re-checked per scan. Raise it to drain a large history faster, at the cost of more requests to Frigate per run. |
| | | A detection already marked missing is not re-checked by the schedule; use the manual scan in Settings to revisit one. |
| `CONTAINER_LOG_MAX_SIZE` | `10m` | Compose-only size at which the monolithic container's JSON log rotates. |
| `CONTAINER_LOG_MAX_FILES` | `3` | Compose-only number of rotated monolithic container log files to retain. |
| `APPEARANCE__EXPLORER_VIEW` | `cards` | How the Explorer lists detections: `cards` shows a snapshot each, `list` shows one compact row each with the times aligned for scanning. |
| `VISITS__GAP_SECONDS` | `60` | The visit gap: captures of one species on one camera no more than this many seconds apart are one visit, for birds and Garden animals. `5` to `300`; a value outside that range is ignored with a warning and `60` is used. Set in **Settings → Identifying birds → Counting visits**. |
| `SPECIES_INFO__SOURCE` | `auto` | Species info source: `auto`, `inat`, `wikipedia`. |
| `DISPLAY__DATE_FORMAT` | `locale` | Date format: `locale`, `mdy`, `dmy`, `ymd`. |
| `DISPLAY__TIME_FORMAT` | `locale` | Clock format: `locale`, `12h`, `24h`. `locale` follows the browser. |

## Frigate & MQTT (Connection)

| Variable | Default | Description |
| --- | --- | --- |
| `FRIGATE__FRIGATE_URL` | `http://frigate:5000` | Frigate base URL for snapshots/clips. |
| `FRIGATE__FRIGATE_EXTERNAL_URL` | _(empty)_ | Browser-facing Frigate URL for the detection's "open in Frigate" link. Falls back to `FRIGATE__FRIGATE_URL`. |
| `FRIGATE__FRIGATE_AUTH_TOKEN` | _(unset)_ | Bearer token if Frigate requires auth. |
| `FRIGATE__MAIN_TOPIC` | `frigate` | Frigate MQTT base topic; events arrive on `<topic>/events`. |
| `FRIGATE__CLASSIFICATION_IMAGE_SOURCE` | `frigate_snapshot` | Live input source: `frigate_snapshot` or `recording_snapshot`. Recording input requires retained recording coverage; see [Frigate setup](frigate-config.md). |
| `FRIGATE__RECORDING_FRAME_DELAY_SECONDS` | `12` | Initial recording-frame identification delay, 1 to 120 seconds. Later tracked snapshot metadata received during the wait is used. No effect in detection-snapshot mode. |
| `FRIGATE__MQTT_SERVER` | `mqtt` | MQTT broker host. |
| `FRIGATE__MQTT_PORT` | `1883` | MQTT broker port. |
| `FRIGATE__MQTT_AUTH` | `false` | Enable MQTT username/password auth. |
| `FRIGATE__MQTT_USERNAME` | _(empty)_ | MQTT username. |
| `FRIGATE__MQTT_PASSWORD` | _(empty)_ | MQTT password. |
| `FRIGATE__CLIPS_ENABLED` | `true` | Fetch event clips from Frigate. |
| `FRIGATE__RECORDING_CLIP_ENABLED` | `false` | Build clips from Frigate recordings. |
| `FRIGATE__RECORDING_CLIP_BEFORE_SECONDS` | `30` | Seconds of recording before the event. |
| `FRIGATE__RECORDING_CLIP_AFTER_SECONDS` | `90` | Seconds of recording after the event. |
| `FRIGATE__BIRDNET_ENABLED` | `true` | Enable the BirdNET-Go audio integration. |
| `FRIGATE__AUDIO_TOPIC` | `birdnet/text` | MQTT topic BirdNET-Go publishes to. |
| `FRIGATE__REFILL_TOPIC` | _(empty)_ | MQTT topic on which an automation records feeder refills; empty is off. See [Feeder refills over MQTT](../integrations/feeder-refills-mqtt.md). |
| `FRIGATE__BIRDNET_URL` | _(empty)_ | Backend URL for spectrograms (e.g. Docker address). |
| `FRIGATE__BIRDNET_EXTERNAL_URL` | _(empty)_ | Browser-facing BirdNET-Go URL for dashboard links. |

## Detection (Classification)

| Variable | Default | Description |
| --- | --- | --- |
| `CLASSIFICATION__INFERENCE_PROVIDER` | `auto` | `auto`, `cpu`, `cuda`, `intel_gpu`, `intel_cpu`, `intel_npu`. This authoritative deployment override wins over the value saved by Settings; omit it when users should be able to change providers in the UI. |
| `CLASSIFICATION__USE_CUDA` | _(legacy)_ | Legacy boolean; mapped to `cuda`/`cpu` when the provider is unset. |
| `CLASSIFICATION__IMAGE_EXECUTION_MODE` | `subprocess` | `subprocess` (isolated: inference runs in worker processes the app can restart) or `in_process` (one model copy shared with the app; less memory, but heavy inference competes with the interface). If an in-process call exceeds its lease, YA-WAMF quarantines that runtime and routes subsequent work to supervised workers until restart. |
| `CLASSIFIER_RUNTIME_BENCHMARK_ENABLED` | `false` | Opt in to a synthetic accelerated-versus-CPU comparison during startup. Routine model activation validation and runtime health checks do not require it. |
| `CLASSIFIER_IMAGE_MAX_CONCURRENT` | `2` | Image executor concurrency. In subprocess mode, admitted live/background capacity follows the worker counts below; unset worker counts resolve to one each. The Pi example uses `1`. |
| `CLASSIFIER_IMAGE_ADMISSION_TIMEOUT_SECONDS` | `0.5` | Maximum time background image work waits for classifier capacity before it fails conservatively. The Pi example uses `1.0`. |
| `CLASSIFIER_ACCEL_PROBE_TTL_SECONDS` | `900` | How long a hardware-capability reading stays fresh before the background scheduler re-detects it. Detection spawns short-lived child processes, so raise this on a CPU-constrained host; recheck after changing hardware, drivers or device access. |
| `CLASSIFICATION__WRITE_FRIGATE_SUBLABEL` | `true` | Write the identified species back to Frigate as a sub-label. |
| `CLASSIFICATION__PERSONALIZED_RERANK_ENABLED` | `false` | Learn per-camera/model ranking from manual tags. |
| `CLASSIFICATION__STRICT_NON_FINITE_OUTPUT` | `true` | Reject all-non-finite classifier output (also `CLASSIFIER_STRICT_NON_FINITE_OUTPUT`). |
| `CLASSIFICATION__BIRD_CROP_SOURCE_PRIORITY` | `frigate_hints_first` | Legacy classifier crop-source order; does not override automatic best-available HQ snapshots. |
| `CLASSIFICATION__MAX_CLASSIFICATION_RESULTS` | `5` | Top-N species kept per detection. |
| `CLASSIFICATION__AI_PRICING_JSON` | `[]` | Token pricing registry for cost estimates. |
| `CLASSIFICATION__AUTO_VIDEO_CLASSIFICATION` | `false` | Analyse video frames after a detection. |
| `CLASSIFICATION__VIDEO_CLASSIFICATION_DELAY` | `30` | Seconds to wait before video analysis. |
| `CLASSIFICATION__VIDEO_CLASSIFICATION_FRAMES` | `15` | Frames sampled per video. |
| `CLASSIFICATION__VIDEO_CLASSIFICATION_MAX_RETRIES` | `3` | Retries for a failed video job. |
| `CLASSIFICATION__VIDEO_CLASSIFICATION_RETRY_INTERVAL` | `15` | Seconds between video retries. |
| `CLASSIFICATION__VIDEO_CLASSIFICATION_MAX_CONCURRENT` | _(ignored)_ | Legacy. Video-job concurrency now follows `CLASSIFICATION__BACKGROUND_WORKER_COUNT` (one image per worker). |
| `CLASSIFICATION__VIDEO_CLASSIFICATION_TIMEOUT_SECONDS` | `180` | Per-video timeout. |
| `CLASSIFICATION__VIDEO_CLASSIFICATION_STALE_MINUTES` | `15` | Age after which a queued video is dropped. |
| `CLASSIFICATION__VIDEO_FAILURE_THRESHOLD` | `5` | Failures before the video circuit opens. |
| `CLASSIFICATION__VIDEO_FAILURE_WINDOW_MINUTES` | `10` | Window for counting video failures. |
| `CLASSIFICATION__VIDEO_FAILURE_COOLDOWN_MINUTES` | `15` | Cooldown while the video circuit is open. |
| `CLASSIFICATION__LIVE_WORKER_COUNT` | _(one)_ | Live-inference worker processes; unset means one. Each worker holds its own copy of the model, so raising this buys parallelism at one model copy per worker; scale it deliberately. Admission capacity always equals the worker count. |
| `CLASSIFICATION__BACKGROUND_WORKER_COUNT` | _(one)_ | Background-inference worker processes; unset means one. |
| `CLASSIFICATION__LIVE_EVENT_COALESCING_ENABLED` | `true` | Coalesce rapid live events. |
| `CLASSIFICATION__LIVE_EVENT_STALE_DROP_SECONDS` | `30.0` | Drop live events older than this. |
| `CLASSIFICATION__WORKER_HEARTBEAT_TIMEOUT_SECONDS` | `5.0` | Image worker heartbeat timeout. A live or background worker silent for longer is replaced. |
| `CLASSIFICATION__VIDEO_WORKER_HEARTBEAT_TIMEOUT_SECONDS` | `30.0` | Video worker heartbeat timeout (`1.0`–`300.0`). A video analysis is one long native job, so its worker is allowed a longer silence; the video hard deadline still ends a hung one. |
| `CLASSIFICATION__WORKER_HARD_DEADLINE_SECONDS` | `35.0` | Live worker hard deadline, in seconds (`1.0`–`300.0`). |
| `CLASSIFICATION__BACKGROUND_WORKER_HARD_DEADLINE_SECONDS` | `120.0` | Background worker hard deadline, in seconds (`1.0`–`600.0`). |
| `CLASSIFICATION__WORKER_READY_TIMEOUT_SECONDS` | `60.0` | Worker start-up readiness timeout. Start-up includes hardware probes and, on an accelerator, a model compile. |
| `CLASSIFICATION__WORKER_RESTART_WINDOW_SECONDS` | `60.0` | Window for counting worker restarts. |
| `CLASSIFICATION__WORKER_RESTART_THRESHOLD` | `3` | Restarts before the worker breaker trips. |
| `CLASSIFICATION__WORKER_BREAKER_COOLDOWN_SECONDS` | `60.0` | Cooldown after the worker breaker trips. |

## Media cache & maintenance (Data)

| Variable | Default | Description |
| --- | --- | --- |
| `MEDIA_CACHE__CACHE_CLIPS` | `false` | Keep copies of Frigate's event clips. Photographs, full clips and previews are always kept. |
| `MEDIA_CACHE__HIGH_QUALITY_EVENT_SNAPSHOTS` | `false` | Derive the clearest recorded frame and strongest reliable crop automatically. |
| `MEDIA_CACHE__HIGH_QUALITY_EVENT_SNAPSHOT_BIRD_CROP` | `false` | Deprecated compatibility flag; crop attempts are automatic whenever HQ snapshots are enabled. |
| `MEDIA_CACHE__HIGH_QUALITY_EVENT_SNAPSHOT_JPEG_QUALITY` | `90` | JPEG quality for high-quality snapshots. These are full-resolution frames, often several MB each. |
| `MEDIA_CACHE__RETENTION_DAYS` | `0` | Days to keep cached media; `0` follows `MAINTENANCE__RETENTION_DAYS`, whose default is unlimited. |
| `MEDIA_CACHE__PER_SPECIES_MINIMUM` | `0` | Protect the newest N detections of each species and their photographs from age cleanup (`0` disables the floor; `0`–`10000`). Clips are not protected by this floor. |
| `MEDIA_CACHE__PER_SPECIES_MAXIMUM` | `0` | Maximum cached captures per species, excluding favourites (`0` is unlimited; `0`–`10000`). Removes media, preserving history. |
| `MEDIA_CACHE__MAX_SIZE_MB` | `0` | Ordinary media budget in MiB (`0` is unlimited; `0`–`1048576`). Removes oldest non-favourite media; archived favourites and models are excluded. |
| `MEDIA_STORAGE_LIMIT_SWEEP_INTERVAL_SECONDS` | `300` | Seconds between background checks of the media limits while new media is saved (`30` to `86400`). A check of 5 seconds or longer waits longer before the next one, up to an hour, so the limits can be passed for that long. See [when limits are applied](configuration.md#data). |
| `MEDIA_CACHE__AUTOMATIC_MULTI_BIRD_SCAN` | `false` | Scan retained whole frames for additional birds automatically. Off by default, including upgrades; manual **Find more birds** remains available. |
| `MEDIA_CACHE__BIRD_SCAN_MODE` | `intensive` | `standard` or `intensive` additional-bird search. Controls scan effort, not an upper limit on the bird count. |
| `MAINTENANCE__RETENTION_DAYS` | `0` | Days to keep detection history (`0` = keep forever). |
| `MAINTENANCE__CLEANUP_ENABLED` | `true` | Run the periodic cleanup job. |
| `MAINTENANCE__MAX_CONCURRENT` | `1` | Per-kind maintenance capacity (`1`–`8`). Different kinds can overlap within the total limit; see [Jobs at once](configuration.md#jobs-at-once). |
| `MAINTENANCE__AUTO_DELETE_MISSING_CLIPS` | `false` | Prune records whose Frigate clip is gone. Legacy: while `MAINTENANCE__FRIGATE_MISSING_BEHAVIOR` is unset it selects `delete`, so a record whose photo YA-WAMF still holds is marked missing instead. |
| `MAINTENANCE__FRIGATE_MISSING_BEHAVIOR` | `mark_missing` | How to treat a detection whose Frigate event or media has gone: `mark_missing` (flag it, keep the row), `keep` (do nothing), or `delete` (**permanently remove** the detection, unless YA-WAMF still holds its photo or it is a favourite, in which case it is marked missing). |

`MEDIA_CACHE__ENABLED` and `MEDIA_CACHE__CACHE_SNAPSHOTS` were removed (#622): photographs and visit
media are always kept, within the retention and size limits. Either variable is still read once, on
upgrade: if it was `false`, best-available snapshots (and, for `MEDIA_CACHE__ENABLED`, full
clips) are turned off once unless their current environment overrides explicitly enable them.
Review those options afterwards. The migration marker is persisted on the next settings save. A
startup warning says where a retired switch is still set: delete an environment variable from your
compose file, and save settings once to remove the old keys from `config.json`.

Age cleanup permanently deletes history outside the configured retention window,
except protected favourites and the per-species floor. Audio history follows
detection retention. The media budget and maximum can evict non-favourite media
even when the age floor would protect it. A disabled cleanup schedule does not
turn off the separate background orphan and size-limit sweep. See
[Data settings](configuration.md#data) before setting limits.

## Integrations

| Variable | Default | Description |
| --- | --- | --- |
| `BIRDWEATHER__ENABLED` | `false` | Enable BirdWeather reporting. |
| `BIRDWEATHER__STATION_TOKEN` | _(unset)_ | BirdWeather station token. |
| `EBIRD__ENABLED` | `false` | Enable eBird hotspot lookups. |
| `EBIRD__API_KEY` | _(unset)_ | eBird API key. |
| `EBIRD__DEFAULT_RADIUS_KM` | `25` | Default hotspot search radius, always in kilometres (1-50) regardless of the display unit system. |
| `EBIRD__DEFAULT_DAYS_BACK` | `14` | Default hotspot look-back window. |
| `EBIRD__MAX_RESULTS` | `25` | Max hotspot results. |
| `EBIRD__LOCALE` | `en` | eBird common-name locale. |
| `HA_WEATHER__ENABLED` | `false` | Take each visit's weather from your own Home Assistant instead of the forecast provider. |
| `HA_WEATHER__BASE_URL` | _(unset)_ | Home Assistant base URL, e.g. `http://homeassistant:8123`. |
| `HA_WEATHER__ACCESS_TOKEN` | _(unset)_ | Home Assistant long-lived access token. Redacted in the API and never logged. |
| `HA_WEATHER__WEATHER_ENTITY` | _(unset)_ | The `weather.*` entity to read. The individual temperature/wind/cloud/precipitation entity overrides are UI/file-only. |
| `INATURALIST__ENABLED` | `false` | Enable iNaturalist integration. |
| `INATURALIST__CLIENT_ID` | _(unset)_ | iNaturalist OAuth client ID. |
| `INATURALIST__CLIENT_SECRET` | _(unset)_ | iNaturalist OAuth client secret. |
| `ENRICHMENT__MODE` | `per_enrichment` | `per_enrichment` (one source per question) or `single` (one source for everything, named by `ENRICHMENT__SINGLE_PROVIDER`). |
| `ENRICHMENT__SINGLE_PROVIDER` | `wikipedia` | Provider when in single-provider mode. |
| `ENRICHMENT__SUMMARY_SOURCE` | `wikipedia` | Source for species summaries. |
| `ENRICHMENT__TAXONOMY_SOURCE` | `inaturalist` | Source for taxonomy. |
| `ENRICHMENT__SIGHTINGS_SOURCE` | `disabled` | Source for recent sightings. |
| `ENRICHMENT__SEASONALITY_SOURCE` | `disabled` | Source for seasonality. |
| `ENRICHMENT__RARITY_SOURCE` | `disabled` | Source for rarity. |
| `ENRICHMENT__LINKS_SOURCES` | `wikipedia,inaturalist` | Comma-separated link sources. |

## AI (LLM)

| Variable | Default | Description |
| --- | --- | --- |
| `LLM__ENABLED` | `false` | Enable LLM behavioural analysis / chat. |
| `LLM__PROVIDER` | `gemini` | `gemini`, `openai`, `claude`, `openrouter`. |
| `LLM__API_KEY` | _(unset)_ | Provider API key. |
| `LLM__MODEL` | _(provider default)_ | Model ID. |
| `LLM__ANALYSIS_PROMPT_TEMPLATE` | _(built-in)_ | Behavioural-analysis prompt. |
| `LLM__CONVERSATION_PROMPT_TEMPLATE` | _(built-in)_ | Conversation prompt. |
| `LLM__CHART_PROMPT_TEMPLATE` | _(built-in)_ | Chart-analysis prompt. |

## Notifications

Global:

| Variable | Default | Description |
| --- | --- | --- |
| `NOTIFICATIONS__MODE` | `standard` | `silent`, `final`, `standard`, `realtime`, `custom`. |
| `NOTIFICATIONS__NOTIFY_ON_INSERT` | `true` | Notify on a new detection. |
| `NOTIFICATIONS__NOTIFY_ON_UPDATE` | `false` | Notify on an updated detection. |
| `NOTIFICATIONS__DELAY_UNTIL_VIDEO` | `false` | Hold until video analysis completes. |
| `NOTIFICATIONS__VIDEO_FALLBACK_TIMEOUT` | `45` | Seconds to wait for video before sending anyway. |
| `NOTIFICATIONS__NOTIFICATION_COOLDOWN_MINUTES` | `0` | Global cooldown between notifications. |
| `NOTIFICATIONS__NOTIFICATION_LANGUAGE` | `en` | Notification language. |
| `NOTIFICATIONS__INSTANCE_URL` | _(unset)_ | Public address of this install. When set, every notification links to the detection at `<address>/events?event=<id>`. |
| `NOTIFICATIONS__LINK_TARGET` | `yawamf` | `yawamf` links to the detection here; `frigate` links to `<FRIGATE__FRIGATE_EXTERNAL_URL>/explore?event_id=<id>` (Frigate 0.15+). |

Discord / Pushover / Telegram / Email:

| Variable | Default | Description |
| --- | --- | --- |
| `NOTIFICATIONS__DISCORD__ENABLED` | `false` | Enable Discord. |
| `NOTIFICATIONS__DISCORD__WEBHOOK_URL` | _(unset)_ | Discord webhook URL. |
| `NOTIFICATIONS__DISCORD__USERNAME` | `YA-WAMF` | Webhook display name. |
| `NOTIFICATIONS__DISCORD__INCLUDE_SNAPSHOT` | `true` | Attach a snapshot. |
| `NOTIFICATIONS__PUSHOVER__ENABLED` | `false` | Enable Pushover. |
| `NOTIFICATIONS__PUSHOVER__USER_KEY` | _(unset)_ | Pushover user key. |
| `NOTIFICATIONS__PUSHOVER__API_TOKEN` | _(unset)_ | Pushover API token. |
| `NOTIFICATIONS__PUSHOVER__PRIORITY` | `0` | Message priority (`-2`…`2`). |
| `NOTIFICATIONS__PUSHOVER__INCLUDE_SNAPSHOT` | `true` | Attach a snapshot. |
| `NOTIFICATIONS__TELEGRAM__ENABLED` | `false` | Enable Telegram. |
| `NOTIFICATIONS__TELEGRAM__BOT_TOKEN` | _(unset)_ | Telegram bot token. |
| `NOTIFICATIONS__TELEGRAM__CHAT_ID` | _(unset)_ | Telegram chat ID. |
| `NOTIFICATIONS__TELEGRAM__INCLUDE_SNAPSHOT` | `true` | Attach a snapshot. |
| `NOTIFICATIONS__EMAIL__ENABLED` | `false` | Enable email. |
| `NOTIFICATIONS__EMAIL__ONLY_ON_END` | `false` | Only email once a visit ends. |
| `NOTIFICATIONS__EMAIL__USE_OAUTH` | `false` | Use Gmail/Outlook OAuth instead of SMTP. |
| `NOTIFICATIONS__EMAIL__OAUTH_PROVIDER` | _(unset)_ | `gmail` or `outlook`. |
| `NOTIFICATIONS__EMAIL__GMAIL_CLIENT_ID` | _(unset)_ | Gmail OAuth client ID. |
| `NOTIFICATIONS__EMAIL__GMAIL_CLIENT_SECRET` | _(unset)_ | Gmail OAuth client secret. |
| `NOTIFICATIONS__EMAIL__OUTLOOK_CLIENT_ID` | _(unset)_ | Outlook OAuth client ID. |
| `NOTIFICATIONS__EMAIL__OUTLOOK_CLIENT_SECRET` | _(unset)_ | Outlook OAuth client secret. |
| `NOTIFICATIONS__EMAIL__SMTP_HOST` | _(unset)_ | SMTP host. |
| `NOTIFICATIONS__EMAIL__SMTP_PORT` | `587` | SMTP port. |
| `NOTIFICATIONS__EMAIL__SMTP_USERNAME` | _(unset)_ | SMTP username. |
| `NOTIFICATIONS__EMAIL__SMTP_PASSWORD` | _(unset)_ | SMTP password. |
| `NOTIFICATIONS__EMAIL__SMTP_USE_TLS` | `true` | Use STARTTLS. |
| `NOTIFICATIONS__EMAIL__FROM_EMAIL` | _(unset)_ | From address. |
| `NOTIFICATIONS__EMAIL__TO_EMAIL` | _(unset)_ | To address. |
| `NOTIFICATIONS__EMAIL__INCLUDE_SNAPSHOT` | `true` | Attach a snapshot. |
| `NOTIFICATIONS__EMAIL__DASHBOARD_URL` | _(unset)_ | Older name for `NOTIFICATIONS__INSTANCE_URL`; still honoured when the newer one is unset. |

## Security: Authentication & Public access

| Variable | Default | Description |
| --- | --- | --- |
| `AUTH__ENABLED` | `false` | Require login for owner access. |
| `AUTH__USERNAME` | `admin` | Owner username. |
| `AUTH__PASSWORD_HASH` | _(unset)_ | Pre-hashed owner password. |
| `AUTH__SESSION_SECRET` | _(auto-generated)_ | Session signing secret; set to keep it stable across restarts. Changing it signs everyone out and invalidates every previously issued token. |
| `AUTH__OAUTH_TOKEN_SECRET` | _(auto-generated)_ | Encryption key for stored OAuth tokens. |
| `AUTH__SESSION_EXPIRY_HOURS` | `168` | Session lifetime in hours. |
| `AUTH__INITIAL_SETUP_COMPLETE` | `false` | Marks first-run setup as done. |
| `AUTH__RECOVERY_EMAIL` | _(unset)_ | Optional owner recovery email address for self-service password reset links (requires Email enabled under Notifications). |
| `AUTH__SSO_GOOGLE_ENABLED` | `false` | Enable optional Google OAuth2 owner sign-in. Requires client ID, client secret, allowed identities, and a configured public base URL (`NOTIFICATIONS__INSTANCE_URL`, `PUBLIC_ACCESS__EXTERNAL_BASE_URL`, or `NOTIFICATIONS__EMAIL__DASHBOARD_URL`). |
| `AUTH__SSO_GOOGLE_CLIENT_ID` | _(unset)_ | Google OAuth2 client ID for owner SSO. |
| `AUTH__SSO_GOOGLE_CLIENT_SECRET` | _(unset)_ | Google OAuth2 client secret for owner SSO (redacted in Settings API and never logged). |
| `AUTH__SSO_GOOGLE_ALLOWED_IDENTITIES` | _(empty)_ | Comma-separated verified Google emails or `sub:<id>` values allowed to sign in as owner. |
| `AUTH__SSO_GITHUB_ENABLED` | `false` | Enable optional GitHub OAuth2 owner sign-in. Requires client ID, client secret, allowed identities, and a configured public base URL (`NOTIFICATIONS__INSTANCE_URL`, `PUBLIC_ACCESS__EXTERNAL_BASE_URL`, or `NOTIFICATIONS__EMAIL__DASHBOARD_URL`). |
| `AUTH__SSO_GITHUB_CLIENT_ID` | _(unset)_ | GitHub OAuth2 client ID for owner SSO. |
| `AUTH__SSO_GITHUB_CLIENT_SECRET` | _(unset)_ | GitHub OAuth2 client secret for owner SSO (redacted in Settings API and never logged). |
| `AUTH__SSO_GITHUB_ALLOWED_IDENTITIES` | _(empty)_ | Comma-separated verified GitHub emails or `id:<numeric_id>` values allowed to sign in as owner. |
| `AUTH__SSO_OIDC_ENABLED` | `false` | Enable optional generic OpenID Connect (OIDC) owner sign-in. Requires `AUTH__ENABLED=true`, an owner password, issuer URL, client ID, allowed identities, and a configured public base URL. |
| `AUTH__SSO_OIDC_DISPLAY_NAME` | `OpenID Connect` | Custom sign-in button label for the OIDC provider (up to 60 characters, e.g. `Authentik` or `Authelia`). |
| `AUTH__SSO_OIDC_ISSUER_URL` | _(unset)_ | OIDC provider issuer URL (without `/.well-known/openid-configuration`; HTTPS strongly recommended; preserve any trailing slash emitted by the provider). |
| `AUTH__SSO_OIDC_CLIENT_ID` | _(unset)_ | OIDC client ID for owner SSO. |
| `AUTH__SSO_OIDC_CLIENT_SECRET` | _(unset)_ | Optional OIDC client secret for confidential clients (leave unset for PKCE-only public clients; redacted in Settings API and never logged). |
| `AUTH__SSO_OIDC_SCOPES` | `openid email profile` | Space-separated OIDC scopes; must include `openid` (add `groups` when binding by group). |
| `AUTH__SSO_OIDC_GROUP_CLAIM` | `groups` | Claim name read from the ID token or UserInfo for `group:<name>` allowed identities. |
| `AUTH__SSO_OIDC_ALLOWED_IDENTITIES` | _(empty)_ | Comma-separated (or JSON array) verified emails, `sub:<subject_id>`, or `group:<group_name>` entries allowed to sign in as owner. |
| `PUBLIC_ACCESS__ENABLED` | `false` | Allow read-only guest access. |
| `PUBLIC_ACCESS__SHOW_CAMERA_NAMES` | `true` | Show camera names to guests. |
| `PUBLIC_ACCESS__SHOW_AI_CONVERSATION` | `false` | Expose the AI chat to guests. |
| `PUBLIC_ACCESS__ALLOW_CLIP_DOWNLOADS` | `false` | Let guests download clips. |
| `PUBLIC_ACCESS__HISTORICAL_DAYS_MODE` | `retention` | `retention` (follow `MAINTENANCE__RETENTION_DAYS`) or `custom` history window for guests. |
| `PUBLIC_ACCESS__SHOW_HISTORICAL_DAYS` | `7` | Guest history window in days (when the mode is `custom`). `0` means today only. |
| `PUBLIC_ACCESS__MEDIA_DAYS_MODE` | `retention` | `retention` or `custom` media window for guests. |
| `PUBLIC_ACCESS__MEDIA_HISTORICAL_DAYS` | `7` | Guest media window in days (when the mode is `custom`). `0` means today only. |
| `PUBLIC_ACCESS__RATE_LIMIT_PER_MINUTE` | `30` | Per-IP guest request limit. |
| `PUBLIC_ACCESS__EXTERNAL_BASE_URL` | _(unset)_ | Public base URL for guest links. |

## System

| Variable | Default | Description |
| --- | --- | --- |
| `SYSTEM__DEBUG_UI_ENABLED` | `false` | Show the developer tools: a troubleshooting switch under **Settings → Identifying birds → More options → Hardware → Memory and isolation** and the iNaturalist submission preview. |
| `SYSTEM__BETA_GARDEN_ANIMALS` | `false` | Turn on the Garden animals beta feature. |
| `FRIGATE__GARDEN_MOTION_CONFIDENCE` | `0.5` | Minimum animal score for a new motion review photo, `0.5` to `0.95`. Shown in Settings as **Suggest a motion photo when this sure it shows an animal**. |
| `FRIGATE__GARDEN_AUTOMATIC_NAMING` | `true` | Name a Garden animal automatically when the automatic check's species score reaches the naming threshold. |
| `FRIGATE__GARDEN_NAMING_THRESHOLD` | `0.8` | Garden naming threshold, `0.7` to `0.99`. Shown in Settings as **Name an animal when this sure which one it is**. |
| `FRIGATE__GARDEN_DOMESTIC_BIRDS` | `[]` | JSON list of domestic birds you keep, for example `["chicken"]`. They are recorded as Garden animals on every camera, never as bird detections. |
| `FRIGATE__GARDEN_NOTIFICATIONS_ENABLED` | `false` | Opt in to separate Garden alerts while the beta is enabled. |
| `FRIGATE__GARDEN_NOTIFICATIONS_USE_BIRD_CHANNELS` | _(derived)_ | `true` sends Garden alerts on the bird channels that are switched on and configured; `false` uses `FRIGATE__GARDEN_NOTIFICATION_CHANNELS`. Unset, a saved choice wins, otherwise it is `true` unless channels were chosen. |
| `FRIGATE__GARDEN_NOTIFICATION_CHANNELS` | `[]` | Explicit JSON channel array, for example `["telegram"]`; supports `discord`, `telegram`, `pushover`, `email`. Reuses saved credentials independently of bird switches. |
| `FRIGATE__GARDEN_NOTIFICATIONS_INCLUDE_PHOTO` | `true` | Attach the saved animal crop, or the capture photo, to Garden alerts. |
| `SYSTEM__UPDATE_CHECK_ENABLED` | `true` | Check for new releases. |
| `SYSTEM__TRUSTED_PROXY_HOSTS` | _(built-in list)_ | Comma-separated trusted reverse-proxy hosts. |
| `SYSTEM__BROADCASTER_MAX_QUEUE_SIZE` | `100` | SSE broadcaster queue size. |
| `SYSTEM__BROADCASTER_MAX_CONSECUTIVE_FULL` | `10` | Consecutive full-queue drops before a client is dropped. |

## Telemetry, Accessibility & Appearance

| Variable | Default | Description |
| --- | --- | --- |
| `TELEMETRY__ENABLED` | `false` | Opt in to anonymous usage stats. |
| `TELEMETRY__HEALTH_ENABLED` | `false` | Opt in to anonymous health reports. |
| `TELEMETRY__URL` | _(hosted worker)_ | Heartbeat endpoint. |
| `TELEMETRY__HEALTH_URL` | _(hosted worker)_ | Health-issue endpoint. |
| `TELEMETRY__INSTALLATION_ID` | _(auto)_ | Stable anonymous install ID. |
| `ACCESSIBILITY__HIGH_CONTRAST` | `false` | High-contrast theme. |
| `ACCESSIBILITY__DYSLEXIA_FONT` | `false` | Dyslexia-friendly font. |
| `ACCESSIBILITY__REDUCED_MOTION` | `false` | Reduce animation. |
| `ACCESSIBILITY__LIVE_ANNOUNCEMENTS` | `true` | Screen-reader live announcements. |
| `APPEARANCE__FONT_THEME` | `classic` | Font theme. |
| `APPEARANCE__COLOR_THEME` | `bluetit` | Colour theme (`default` or `bluetit`). |

---

## UI/file-only settings

These are stored in `config/config.json` (written by the UI) and have **no env
override**: they're per-install data rather than deployment config:

- **Location:** latitude, longitude, auto-detect, weather unit system.
- **Detection tuning:** confidence threshold, minimum-confidence floor, blocked
  species / blocked labels, region override, camera↔audio sensor mapping.
- **Notification filters:** species allow/block lists, per-camera filters,
  minimum confidence, audio-confirmed-only.
- **Bird model region override** and the **active model** selection.
- **Per-medium guest sharing:** `show_audio`, `show_snapshots`, `show_clips`, and
  `location_precision` under `public_access`. The other `PUBLIC_ACCESS__*` values
  above do have env overrides; these four do not.
- **Home Assistant weather entity overrides:** the individual temperature, wind
  speed, wind direction, cloud cover, precipitation, rain, and snowfall entities
  under `ha_weather`, and the optional `illuminance_entity`. `ENABLED`, `BASE_URL`, `ACCESS_TOKEN`, and `WEATHER_ENTITY`
  are env-configurable; the per-measurement overrides are not.
- **Selected cameras**, their feeder/nest roles, Frigate ingest labels, and the audio source mapping.
- **Garden cameras**, motion review cameras and Garden animal labels (`garden_cameras`,
  `garden_motion_cameras` and `garden_labels` under `frigate`).
- **Audio tuning:** correlation window, buffer age and minimum audio confidence.
- **Maintenance tuning:** total concurrency, per-kind capacities and automatic unknown-bird analysis.
- **Text size:** a per-browser preference rather than a server environment setting.

If you need one of these fixed at deploy time, set it once in the UI (it persists
to `config.json`) or open an issue. The env surface above is what the loader
(`backend/app/config_loader.py`) currently reads.
