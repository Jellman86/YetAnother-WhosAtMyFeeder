# Issues (Known Gaps)

This document tracks known issues, operational exposure, and testing gaps that
have not been verified end to end by the maintainer.

If you find a bug, open a GitHub issue with the steps to reproduce and any
redacted logs.

Last reviewed against the GitHub issue tracker and the reference install on
**December 30, 2026** (following `v2.27.0`).

## P0: Active Regressions

- None currently confirmed as unresolved in `dev` or `v2.27.0`.

## P1: Active Regressions and Operational Exposure

### REG-2026-09-23-02: Intermittent Intel GPU native crashes during model validation

An Intel image built on OpenVINO 2026.4.0 produced native SIGSEGV/SIGABRT
failures in isolated GPU probes for accurate YOLOX crop, ConvNeXt Large,
FocalNet EU, medium birds EU, and small birds EU/NA. Some reruns pass, so a
single successful compile is not enough evidence. The running NPU configuration
remained healthy.

Containment and recovery landed across `v2.21.0` through `v2.27.0`: exact
launch-profile quarantine persists on `/config`, same-model CPU recovery runs in
an isolated worker, and validated profiles stay active across restarts. In
`v2.27.0`, `#1306` (`#1307`) stopped shutdown `longjmp` aborts from creating
false GPU quarantines, `#1284` (`#1294`) cleared stale CPU recovery status after
a successful revalidation, `#1282` (`#1287`) fixed plain-HTTP profile checks,
`#1283` (`#1286`) raised nginx upload limits so revalidation uploads stop
hitting HTTP 413, and `#1260` improved live worker burst handling across
restarts. The single December 13 crash incident is tracked in `#722` (`#1298`
was closed as retracted after the reporter confirmed there was no second native
crash). Keep this entry open until repeated exact-image hardware checks confirm
the underlying OpenVINO/driver crash cause is resolved. Tracked in the
[broader coverage roadmap](ROADMAP.md#broader-end-to-end-coverage-).

### Post-2.27.0 Follow-Ups

- **Quarantined-profile recheck fails on abstentions (`#722`).** Running
  **Check quarantined profile** against a wide-shot clip where
  `classify_video` abstains (returns no predictions) fails `validate_predictions`
  in `backend/scripts/probe_native_profile.py` with `no_pipeline_result` instead
  of recognizing a clean native inference.
- **Explorer ungrouped list after auto-move to Garden.** When **Individual
  captures** (**Captures**) is selected and no filters are active, a capture the
  app moves to Garden on its own can stay in the list until reload; opening it
  offers a **Move to Garden** button that fails. No data is lost or changed.
- **Guest console `403` on About.** Opening `/about` while signed out still
  requests `/api/stats/uptime?hours=24` and logs a `403` in the browser console.
  No host data is exposed.

## Known Remaining Exposure

- **Temporary `numpy<2.6.0` pin for `cpu` and `cuda` images.** PyPI released
  NumPy 2.6.0 on December 29, 2026, which made `np.issubdtype` a C builtin
  without `__dict__` and crashes `tensorflow-cpu` 2.22.1 during `tf_export` on
  import. The `full` and `intel` images inherit OpenVINO's `numpy<2.6` cap;
  `v2.27.0` (`#1376`/`#1377`) caps `numpy<2.6.0` in
  `backend/requirements-base.txt` and ignores `>=2.6.0` in
  `.github/dependabot.yml` for `cpu` and `cuda`. Lift the cap once
  `tensorflow-cpu` supports NumPy 2.6.
- **The `cuda` and amd64 `full` images stay on ONNX Runtime 1.26.** Version 1.27
  and later ship CUDA 13 userspace, which requires the NVIDIA 580 driver series
  on the host, so the bump is held for `3.0` (`ROADMAP.md`, §1.7). Those two
  images miss the input-validation hardening added in 1.29 for several CUDA
  kernels. Exposure is limited because the runtime only loads owner-installed
  models.
- **Accuracy-fixture provenance and pinned release benchmark.** The hardened
  downloader verifies checksums, preserves metadata, uses content-addressed
  files, and fails incomplete refreshes. Existing private evaluation images are
  not a reviewed release benchmark; curate and pin the corpus before using it to
  set accuracy gates. Tracked in the
  [broader coverage roadmap](ROADMAP.md#broader-end-to-end-coverage-).
- **Broader regression coverage remains incremental.** Full-app recovery browser
  journeys, concurrent notification delivery, the test-wide database-thread
  workaround, retained-video replay, sustained mixed-load checks, and populated
  historical migration replays remain explicit gaps in the
  [testing guide](docs/development/testing.md).
- **Low-level classifier diagnostics keep separate native paths.** Uploaded
  classifications share admission and isolation, but owner-only native
  debug/probe endpoints are not yet covered by the same worker deadline
  contract. Tracked in the
  [inference isolation roadmap](ROADMAP.md#keep-the-web-service-and-ingest-off-the-inference-path-).
- **Long-running native memory curve.** After `#314` (`MALLOC_ARENA_MAX=2`),
  dated October 4 measurements showed the API process around 0.9 GB rising to
  about 2 GB over long runs with flat Python block counts, and multi-day native
  allocator growth between restart and steady state has not yet been fully
  attributed between OpenVINO arenas and image decoding buffers.

## Open on the Tracker (14 Open GitHub Issues)

Open GitHub issues are the source of truth for active bugs and requests.

### Fixed in v2.27.0, awaiting reporter confirmation

- **#1172** Allow "back navigation" on PWA modal popups: shipped in `v2.27.0`;
  left open for the reporter to confirm.
- **#1270** New species review queue drops unconfirmed species after 3
  sightings: shipped in `v2.27.0`; left open for the reporter to confirm.

### Active bugs and operational follow-ups

- **#722** Revalidate a quarantined native profile without discarding crash
  evidence: core revalidation flow and persistent approval across restarts
  shipped in `v2.27.0`; open for the December 13 crash incident details and a
  multi-day `dev-intel` diagnostics bundle (plus the wide-shot abstention
  follow-up above).
- **#734** Crop detector misses two birds and counts feeder hardware in a 4K
  visit.
- **#1139** Follow-ups from `v2.26.0`.
- **#1191** Health Issues: video media misses separated from faults in `v2.26.4`
  (`#1206`) and Health redesigned in `v2.27.0`; open for remaining feedback.
- **#1231** UI Bug: Family tree in Observation Record is only partially
  localized (taxonomic names remain in English): curated 9-locale higher-rank
  names and COL26.7 non-bird lineages landed on `dev` (`#1384`); left open for
  reporter confirmation.
- **#1258** Species statistics ignore birds named by the counted-bird scan
  ("Also in this capture: ...").

### Open enhancements and trackers

- **#769** Track validated security fixes and hardening.
- **#804** Support multiple models: on-demand second-opinion model checks
  shipped in `v2.27.0`; open for further multi-model work.
- **#1153** Translation of YA-WAMF into Polish (`pl` is scaffolded under
  `DRAFT_LANGUAGES` in `apps/ui/src/lib/i18n/languages.ts`; translation in
  progress).
- **#1202** Long-lived read-only API tokens.
- **#1235** Feature request: keep video for each species' newest captures, like
  the photo floor.
- **#1337** Investigate wind/fog/rain motion backoff mode for Garden scanning.

## Recently Closed (Context)

- **#1371** Guest CPU, accelerator (GPU/NPU), and Disk meter visibility: the
  sidebar meters, `/api/system-telemetry`, and `/api/update-status` are now
  owner-only, and `/health` and `/api/classifier/status` omit load and queue
  fields for guests (`v2.27.0`, `#1372`).
- **#1346 / #1348** Covering indexes on detections and audio history, raw RGB
  worker IPC, unchanged-sidecar media cache sweeps, and Dashboard/review read
  caching shipped in `v2.27.0`.
- **#1306 (`#1307`)** Shutdown `longjmp` aborts in GPU workers no longer write
  false crash quarantines on container stop or update (`v2.27.0`).
- **#1282 (`#1287`), #1283 (`#1286`), #1284 (`#1294`)** Plain-HTTP quarantined
  profile checks, nginx upload-size limits, and clearing stale CPU recovery
  status after revalidation shipped in `v2.27.0`.
- **#1260** Live classification burst handling across worker restarts (`v2.27.0`,
  closed December 2026); `#1298` was closed as retracted after the reporter
  confirmed there was no second native crash.
- **#576** Repeated video decoding during photo updates: closed December 19,
  2026.
- **#490** Backfill and live feed fail repeatedly: isolated worker recovery and
  backfill circuit-breaker safeguards shipped; closed November 22, 2026 after no
  further reports (not a confirmed root-cause fix).
- **#755 / #762** Storage measurement timeouts moved to short-request polling
  (`GET /api/cache/measurement`) and leaderboard taxonomy joins indexed in
  October 2026.
- **#641** SpeciesNet garden visitors: shipped as the
  [Garden animals beta](docs/features/garden-animals.md); closed November 7,
  2026.
- **#622** Always-retained photos and visit media: shipped in `v2.22.0`; closed
  October 18, 2026.
- **#643** Identification provenance: shipped and closed October 11, 2026.
- **#481** Thumbnail/species mismatch with multiple birds: closed October 9,
  2026.

## P1: Untested Integrations (Need Community Testing)

Some integrations are implemented but have not been validated end to end across
all edge cases because no real accounts or hardware are available in CI. For a
step-by-step checklist, see `INTEGRATION_TESTING.md`.

### Email Notifications via OAuth2 (Gmail/Outlook)
- Scope: OAuth connect flow, XOAUTH2 SMTP delivery, and token refresh.
- Code: `backend/app/routers/email.py`, `backend/app/services/smtp_service.py`,
  `backend/app/services/notification_service.py`
- Needs testing:
  - OAuth authorize and callback complete and store the token.
  - Token refresh works after expiry.
  - Sending a test email succeeds with and without a snapshot attachment.

### Telegram Notifications (Real Bot API)
- Scope: Real bot token and chat ID, snapshot/no-snapshot paths, HTML escaping,
  and error handling.
- Code: `backend/app/services/notification_service.py`, Settings test endpoint
  in `backend/app/routers/settings.py`
- Needs testing:
  - Real live and final-mode delivery works on the reference install; the
    Settings test action, snapshot-attachment edge cases, and special-character
    escaping still need explicit community verification.

### Pushover Notifications (Real API)
- Scope: Real user key and API token, snapshot/no-snapshot paths, and error
  handling.
- Code: `backend/app/services/notification_service.py`, Settings test endpoint
  in `backend/app/routers/settings.py`
- Needs testing:
  - Settings "Send test notification" succeeds against the real Pushover API.
  - Snapshot attachment path works reliably.
  - Invalid credentials or rate-limit responses surface clear UI and backend
    errors.

### iNaturalist Submissions (OAuth + Draft/Submit Flow)
- Scope: OAuth connect flow and creating/submitting observations from a
  detection.
- Code: `backend/app/routers/inaturalist.py`,
  `backend/app/services/inaturalist_service.py`, UI panel:
  `apps/ui/src/lib/components/record/RecordInaturalist.svelte`
- Needs testing:
  - OAuth authorize and callback complete and store the token.
  - "Draft" loads correctly for a detection.
  - Submitting an observation succeeds or fails with a clear UI error.

### NVIDIA CUDA Inference Provider (Real GPU Validation)
- Scope: End-to-end CUDA provider behaviour for ONNX models on real NVIDIA
  hardware.
- Code: `backend/app/services/classifier_service.py`,
  `backend/app/services/model_manager.py`,
  `apps/ui/src/lib/components/settings/HardwareSettings.svelte`,
  `apps/ui/src/lib/pages/models/ModelManager.svelte`
- Verified on October 4, 2026 with `dev-cuda` on an RTX 4070 (driver 617.14)
  across accurate crop detection, RoPE ViT-B/14 classification, 4K video
  analysis, and 40 serial maintenance video jobs with zero restarts or
  fallbacks.
- Still needs testing:
  - CUDA host/runtime detection reporting unavailable when no NVIDIA GPU is
    present.
  - Model activation through Settings staying on CUDA across a backend restart.
  - Failure paths surfacing clear diagnostics in Settings and backend logs.

## Notes

- Resolved and closed investigation notes live in `CHANGELOG.md`.
- Open GitHub issues are the source of truth for active bug state; this file is
  a maintainer triage summary.
