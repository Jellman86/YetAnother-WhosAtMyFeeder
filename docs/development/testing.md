# Run regression tests without extra hosted services

Run the normal gates before pushing. Browser matrices, downloaded models and long
soaks run on your own machine or a trusted test host, not automatically in GitHub
Actions. This adds no paid testing service, scheduled soak or self-hosted runner
that executes untrusted pull requests. Existing CI and image-build jobs remain;
their total usage still depends on how often you push and build.

## Normal gate

Use Python 3.13 and Node.js 22, matching CI. Install the locked/project dependencies
first. From the repository root:

```bash
source backend/.venv/bin/activate
python -m ruff check .
python -m ruff format --check .
python backend/scripts/run_regression_gate.py
npm --prefix apps/ui run check
npm --prefix apps/ui run lint:dead
npm --prefix apps/ui test
npm --prefix apps/ui run build
npm --prefix apps/telemetry-worker test
python backend/scripts/docs_consistency_check.py
```

CI's backend job also runs the migration smoke tests, the migration path matrix, the
single-head check and the OpenAPI freshness checks
(`python backend/scripts/export_openapi.py --check` and
`python backend/scripts/export_openapi_types.py --check`). Run those too when you change the
schema or the API.

The backend command collects everything in `backend/tests`, including the former
`tests/unit` cases now in `backend/tests/additional`. A regression rejects new
orphaned Python tests under the root `tests` directory. Both PR checks and image
builds use this same command and `backend/.coveragerc`: branch measurement with a
70% total floor. This is a minimum, not evidence that every important path works.

Counting-policy changes also need a frozen, independently labelled object panel.
Follow [bird-count qualification](bird-count-qualification.md); passing unit tests
or matching the number of birds in a few photographs is not that evidence.

It runs two serial processes. Pure decision-logic tests in `backend/tests/pure`
run first, alone, within two minutes: they migrate no database and never import
the FastAPI app, and that subtree's conftest fails any test that opens a database
or imports `app.main`. Every other test then runs against a suite database migrated
once, within fifteen minutes (`TEST_TIMEOUT_SECONDS`, 900 s, in the gate script). Coverage from both lanes is combined into one report.
A printed pass summary does not excuse a teardown hang or a failed coverage report.

Install `backend/requirements-dev.txt` as well as the runtime requirements.
`backend/pytest.ini` gives each test a 120-second timeout using a watchdog thread,
so a blocked event loop also fails. Faulthandler dumps every Python thread after
110 seconds; the timeout then prints the stacks and stops the test process.
These diagnostics apply to direct local `pytest` commands and both gate lanes.
The gate prints each test's name before running it, including async tests whose
suspended coroutine does not appear in a Python thread stack.

A test that needs an empty schema at head takes the `migrated_history_db` fixture,
a private copy of the suite database taken right after migration, instead of
running Alembic again. Tests about a migration itself still run the real chain.
For a quick loop on decision logic, `pytest tests/pure` from `backend/` runs in
seconds because it skips migration and application imports.

Tests own what they open. After every test, once all its fixtures are torn
down, the suite conftest fails that test if it left an aiosqlite connection
open, or left `time.time`, `time.monotonic`, `time.perf_counter`, `time.sleep`
or `asyncio.sleep` patched. A patch of `module.time.time` replaces the clock
for the whole process. A test that needs the application's connection pool
takes the `history_pool` fixture, which opens and closes the pool in that
test's own event loop, instead of calling `init_db()` itself.

The image build also starts and stops the backend with both databases under its
temporary directory. Set `SPECIES_CATALOG_PATH` explicitly when reproducing that
check outside a container; its runtime default is `/data/species_catalog.db`.
Container smoke checks do the same for normal and non-root users and explicitly
require garden catalogue availability, independently of bird readiness.

Telemetry tests build the Worker without deploying it, then use local Miniflare
databases. They do not require credentials or write to production Cloudflare D1.
They now run before merge rather than only during deployment.

## Browser regressions

Pull requests run the complete Chromium fixture suite in CI, split into three parts
that run side by side with Playwright's `--shard`. Failed runs retain screenshots
and traces for seven days, one artifact per part. The same command works locally,
whole or in parts: `npm run test:browser -- --project=chromium` from `apps/ui`, or
add `--shard=1/3`, `--shard=2/3` and `--shard=3/3`.

### Production bundle

The fixture suite above runs on the Vite dev server, which loads every module separately, so
it cannot see how the production build splits code. A second Chromium check serves the built
bundle from `dist` with `vite preview` and replays the same API fixtures. It checks that:
- every page and Settings section draws its own content, and every former Settings tab address
  lands on its section;
- every chunk the build emitted loads;
- the German locale works;
- charts, the map and a record's markdown analysis draw from their lazily loaded code;
- no script fails and the console stays free of errors.

A script that is still loading when the check opens the next page is cancelled, and the browser
reports that before it reports the new page. So an aborted script is excused only between asking
for the next page and its arrival; an abort while the page stays is still a failure. The walk
moves on only when `main [data-route-loading]` is gone, not when only the shell's heading shows.

It runs in CI as **Production bundle (Chromium)**, on one worker, in well under a minute.
Locally, from `apps/ui`:

```bash
npm run build
npm run test:browser:production
```

The frontend job also runs `npm run check:cache`. It builds twice with the same metadata, adding
one line to the About page between the builds, and fails unless only About's chunk and the entry
are renamed. Browsers then keep every other file cached across a release that changes one page.
The build itself fails in two cases (`vite.config.ts`):
- a page needs more than 10 scripts before it draws;
- a chunk imports the entry's code, which would deadlock start-up.

For the wider local matrix:

From `apps/ui`:

```bash
npm ci
npx playwright install chromium webkit
npm run test:browser:smoke
npm run test:browser
```

On Linux, Playwright may request operating-system browser dependencies; install
those on the test host before running the suite. The full command runs Chromium
and WebKit at desktop and mobile sizes. Mobile emulation is not physical iOS
validation.

The config runs two workers. On a shared or small host, add `--workers=1`. If the host cannot
install Playwright's browser dependencies, run the suite in the Playwright container image that
matches `@playwright/test` in `package.json`. Layout tests measure text, so give that container
the fonts CI's Ubuntu runner has (DejaVu and Liberation). Fixtures that replay the recorded
feeder (`browser-tests/accessibility-mock.ts`) name the Classic fonts as Liberation Serif in
WebKit, so WebKit on Linux measures the same letters as Chromium instead of DejaVu Serif, its
stand-in for Georgia. Without Liberation Serif, WebKit falls back as before.

The runner starts and stops its own Vite server on loopback port 4178. An occupied
port fails the run instead of silently testing another build. No live URL or
credentials are required. Browser traces and screenshots from failures stay in
the ignored `apps/ui/playwright-results` directory. Use
`npx playwright show-trace path/to/trace.zip` to inspect a failed interaction.

These are rendered-component regression tests, not full application end-to-end
tests. They mount current production components with real styles and translations, substituting
API and media responses in controlled fixtures. Coverage includes:

- Setup wizard account/model steps, partial Settings writes, provider selection, validation
  failures and late-response cleanup.
- Model compatibility results and runtime refresh after restoring the active model.
- Explorer seen/heard controls and visit/capture review journeys.
- Recorded, filtered and failed detections remain distinguishable.
- Only recorded visits offer **View record**, and it returns the correct event.
- Previews escape a deliberately clipping ancestor and remain inside the viewport.
- Keyboard dismissal, focus, touch activation, unmount cleanup and expired images.
- Loading and empty states, and no horizontal overflow at mobile width.
- Species composition controls, the 168-cell activity grid, initial keyboard
  reading at the busiest slot, arrow/Home/End navigation, Escape and touch dismissal.
- Separate temperature/wind charts with the expected samples, precipitation
  shading only in wet buckets, chart capture for analysis and reduced motion.
- Actual 44 px hit regions for bird corrections, suggestions, mobile header,
  sidebar and language-picker controls at 320 px, with keyboard operation,
  distinct hit regions and no page overflow.
- Counted-bird identities and separate crop confidence, common/scientific species
  searches, explicit selection before saving, stale responses and failed requests.

Unexpected API requests and uncaught JavaScript errors fail the fixture. Its HTML
is a development test entry, not included in the production build. New browser
tests belong in `browser-tests/*.spec.ts`; do not replace interaction assertions
with checks that a source file merely contains a string.

For documentation captures, use the isolated [screenshot recipe](../images/README.md).
It renders current components with safe fixtures and rejects production destinations; captured
figures illustrate controls and do not add hardware-validation evidence.

## Joined backend paths and recovery

For the isolated Garden animals experiment, use the
[retained-footage replay](garden-replay.md). It produces review candidates without
changing the bird pipeline; hardware execution is separate from wildlife accuracy.

`test_issue490_worker_processes.py` injects hangs and exits into real disposable
child processes. It checks that live requests can finish while a background worker
fails, that failed workers are reaped, and that failed CPU recovery is not retried
for every item. `test_native_cpu_recovery.py` also exercises stalled progress
callbacks so progress I/O cannot hold up an inference result. These tests do not
establish the health of a particular GPU or driver.

`test_live_notification_integration.py` sends MQTT payloads through the real
event processor, detection policy, migrated SQLite repositories, notification
queue, notification policy and channel selection. Only external inference,
media, taxonomy, weather and the outbound channel are substituted. It covers
standard/final/silent policy, repeated updates/end events, filtered detections,
missing initial events, delivery retry, expired media, transient inference/media
failure and optional Frigate write-back failure. It never sends Telegram messages.

`test_database_backups.py` now restores real SQLite snapshots, including committed
WAL rows and owner metadata. Uncommitted writes are excluded. Corrupt input, failed
writes, locked databases, filename collisions and clock corrections cannot replace
the previous restore point with a partial copy. Completed snapshots are flushed
through a writable file handle before publication, including on native Windows.

## Hardware and longer checks

Worker lifecycle regressions run without model downloads in
`test_classifier_worker_client.py`, `test_classifier_supervisor.py` and
`test_classifier_subprocess_integration.py`. They distinguish pipe closure from
confirmed process exit, exercise a real POSIX child that ignores termination,
and cover cancellation, bounded escalation and replacement blocked by failed
cleanup. A killed child must have an exit code before its capacity is reused.
The real signal-handler case is POSIX-only; portable lifecycle cases still run
on other platforms. Process waiting follows Python's
[asyncio subprocess contract](https://docs.python.org/3.13/library/asyncio-subprocess.html).

Use the [backfill replay recipe](../reviews/2026-09-23-backfill-test-hardening.md#repeatable-real-model-replay)
with an already installed model and a retained bird crop. Run one accelerator
probe at a time on a busy feeder. The harness owns a temporary migrated database,
checks the actual provider and fails on unexpected fallback. Never point fixture
writes at production detection history or change its model settings for a test.

Read-only fleet telemetry can guide fixtures, but preserve anonymity and use
bounded aggregate queries. A healthy latest heartbeat does not erase historical
fault reports, and cumulative report counters are not incident counts.

### Mandatory local model/provider gate

Use the installed-model gate on a trusted hardware host before certifying a model,
provider or runtime update. From the repository root with runtime dependencies
installed, choose the model directory and providers available on that host:

```bash
python backend/scripts/run_model_hardware_gate.py \
  --models-dir /data/models --output /tmp/yawamf-hardware-validation \
  --provider intel_npu --provider intel_gpu --repeat 2
```

The gate prepares a private species catalogue from the checksum-verified seed before
loading models. Catalogue-only models need no `labels.txt`, and the application’s catalogue is
never opened or changed. Only the image build creates that seed
(`backend/app/assets/species_catalog_seed.db`); a source checkout does not have it, and every probe
then fails with `Hardware probe catalogue is unavailable: initialized_empty`. Run the gate inside
the image, or build the seed first with `python backend/scripts/build_species_catalog_seed.py`.

The output directory must not already exist. On the NVIDIA host, request
`--provider cuda` instead. Use `--model medium_birds/eu` to select an exact
regional artifact. CPU is always run as the comparison baseline. Eight committed
real images are used by default; when running from an image without the test
fixtures, supply retained images with repeated `--image /path/to/image.jpg`
arguments. Missing images or unknown models fail instead of validating a fallback.

Each model/provider/repeat gets a disposable subprocess with a 240-second default
deadline. Native crashes, timeouts, malformed reports, missing image coverage,
non-finite output and CPU disagreement fail the command. Crop detectors use the
production crop service and detection-box comparisons, not species-classifier
tensor/label assumptions. Cold compilation uses a private cache on each repeat;
the production probe also warms up before measured inference. This is not yet a
cross-process warm-cache or sustained-load certification.

The runner records package versions, model/config/label and image hashes, raw probe
reports, process logs and a `summary.json`, including failures. A requested provider
must actually be exercised to pass. Registry-incompatible combinations are explicitly
not applicable; candidate combinations are tested but do not gain supported status
from a single pass. Review every failure, even when another repeat passes.

### Native Windows validation

Install `requirements-base.txt`, `requirements-provider-cuda.txt` and
`requirements-dev.txt` into an isolated Python 3.13 virtual environment. The base
requirements include Windows timezone data, because Windows has no system IANA
database. Run worker lifecycle tests before the installed-model CUDA gate.

Windows workers use bounded binary stdin reads in a thread so heartbeats continue
while waiting for requests. The parent launches the base interpreter directly
with [CPython's virtual environment launcher hint](https://github.com/python/cpython/blob/3.13/Modules/getpath.py), retaining the environment's
packages and ownership of the actual worker process. Runtime discovery probes,
model validation and hardware/regression gates use the same launch helper.
Cancelled crop validation kills and reaps its child before returning, including
a child that exits during cancellation. An explicitly restricted child environment
stays restricted. The same CPU recovery
overrides remain confined to the child. Test small and large messages, readiness,
heartbeats, parent EOF and confirmed termination on the real Windows host.

Missing POSIX process counters or user/group IDs must not prevent native startup.
Process attribution and unavailable IDs remain unmeasured in diagnostics. The
Linux process-counter tests use explicit counters and still verify attribution.

Crash quarantine recognises documented Windows memory/compiler fault statuses
in addition to POSIX fault signals. It preserves the exact launch profile across
restarts and records a readable status without attributing a fault to a specific
library. Ordinary exits, Ctrl+C and memory exhaustion do not establish a native
fault. Synthetic exit-status tests prove recovery handling, not an actual GPU
crash.

Model fingerprints hash recent revisions directly until file timestamps settle.
Stable weights retain the hash cache, and atomic replacement invalidates it through
file identity even when size and timestamps match. This guards rapid same-size
updates on coarse-timestamp filesystems without hashing every settled model on
every request.

### Crop process containment

`backend/tests/test_crop_process_session.py` uses disposable children to inject
SIGABRT, device errors, hangs and repeated cancellation. It verifies child reaping
before CPU fallback, retained quarantine, transient reload, concurrent queue
admission, nonblocking model reset, delayed launch shutdown, cleanup status and
recovery, and bounded numeric tensor exchange. Owner-pipe EOF and a Linux kernel
parent-death test cover loss of the owning API or classifier worker, including native code holding
the Python lock. The test's private subreaper collects every descendant. A tiny embedded ONNX
Identity graph also checks the production CPU child without a model download.
When OpenVINO is installed, the same graph checks its Intel CPU child and the
output ports whose adapter exposes names without dimensions.
The native-exception test aborts if a failed exception is destroyed; the worker
must instead exit immediately with its recognised device-error evidence intact.
These checks do not retry a quarantined production accelerator or establish GPU
hardware qualification. Run them with the normal backend test dependencies:

```bash
PYTHONPATH=backend pytest backend/tests/test_crop_process_session.py -q
```

`backend/tests/pure/test_crop_process_protocol.py` covers the messages themselves: pictures
cross as raw bytes with almost no overhead, values and types are unchanged, and oversized
or malformed messages are refused before any memory is allocated. A truncated one is an error,
never a partial result.

### Native OpenVINO crash reproducer

Verify the application recovery contract separately with real installed weights, from `backend/`:

```bash
PYTHONPATH=. python scripts/smoke_native_cpu_recovery.py \
  --model-dir /data/models/small_birds/eu --model-id small_birds --region eu \
  --image /path/to/retained-bird-crop.jpg
```

This creates disposable config, database, media and compiled-cache paths, seeds a
**synthetic** native-fault record, and checks cold live CPU recovery, background
inference, video progress/abstention and backfill idempotency. It never starts
ingestion or sends notifications. Original weights and the input image are read-only.
The separate Linux supervisor regression exercises a real SIGABRT child; a seeded
record must never be described as reproducing the underlying GPU fault. CPU
recovery remains degraded even after success, and wrong artifacts, native CPU
crashes, cancellation, missed deadlines and failed reaping fail closed.

Run this Linux-only tool serially on a trusted hardware host. It imports OpenVINO
directly, not YA-WAMF services, and uses deterministic synthetic tensors. It tests
runtime stability, not species accuracy or equivalence to the application pipeline.

```bash
python backend/scripts/reproduce_native_gpu_crash.py \
  --model /data/models/small_birds/eu/model.onnx --device GPU \
  --shape 1,3,224,224 --repeat 3 --iterations 10 --cache cold \
  --output /tmp/yawamf-gpu-cold
```

Use the actual shape required by the selected artifact; omit `--shape` for a
model with fully static inputs. Repeat with `--cache warm` and a new output path
to reuse an OpenVINO cache between child processes. `--cache off` disables that
explicit cache. These controls do not flush operating-system caches or certify
that every driver-internal cache is cold. Production caches are never modified.

The parent has a default 240-second deadline per child and retains every exit
code, last reported phase, process log and output hash. A native crash, timeout,
invalid output or incomplete report fails the command even if later repeats pass.
Unreaped children stop further launches. Core dumps are disabled and child
environments exclude application credentials. Keep output private: native library
errors can include local paths. This probe neither changes production settings nor
clears quarantine or marks a provider eligible. Compare retained failures against
the exact image, device and driver packages before filing an upstream runtime issue.

In the installed-model gate, model weights are read-only, configuration/databases/
media paths are disposable, and the runner never writes production eligibility or
changes the active model. Its parent owns scratch directories so a crashing child does not leave compiled
caches behind. Keep hardware runs serial alongside a live feeder and watch its
health; do not run the full model library concurrently with other heavy tests.

`test_model_hardware_installed.py` invokes the same strict gate when the model
library and device are present. On ordinary CI without them, skips describe the
missing prerequisite, not successful hardware validation. Synthetic runner tests
still exercise crash, timeout, empty coverage and invalid-report failures in CI.
Legacy GPU/NPU/CUDA diagnostic tests require
`YAWAMF_LEGACY_HARDWARE_DIAGNOSTICS=1`; they are exploratory, may crash their own
pytest process, and must never be used as a release gate or run in the API process.

Accuracy tests load only the model currently being exercised and discover regional
subdirectories. Detector accuracy remains a separate box/field benchmark. Provider
agreement establishes consistency, not species correctness; the labelled accuracy
corpus still needs pinned, reviewed images and a previous-release baseline.

## Remaining gaps

- Full-app owner/guest authentication, settings save/reload, backfill controls,
  SSE reconnection and detection-modal/media journeys across browsers.
- Concurrent duplicate notification jobs and delivery interrupted between send
  and marking the row notified; sequential replay tests do not prove exactly-once delivery.
- A pinned, reviewed accuracy regression corpus with a previous-release baseline,
  broader retained-video replay, CUDA coverage beyond the tested RoPE/crop pair,
  and sustained mixed-load memory/queue bounds. The October [model evaluation](../reviews/2026-10-10-model-integration-validation.md)
  is scoped evidence, not a universal accuracy or hardware certification.
- Removing the test-wide aiosqlite daemon-thread workaround. Every test is now
  checked for leaked connections, so the next step is one CI run without the
  workaround to prove interpreter exit stays prompt. Two classifier worker tests
  and one crop-process test still leave non-database worker threads running.
- Rows that one API test leaves in the shared suite database. Running some files
  together in an order other than the suite's (for example the events, species and
  stats API files on their own) shows counts from another file's rows.
- Populated historical-schema upgrade/rollback matrices beyond the existing
  migration and runtime-flavour tests, plus restore through the owner workflow.

These remain on the [broader coverage roadmap](../../ROADMAP.md#broader-end-to-end-coverage-).

## Deterministic test boundaries

Diagnostics API fixtures substitute the media-probe boundary, so running next to a
real Frigate cannot change an unavailable-media assertion or fetch real clips.
Media parsing and probe behavior have their own tests.

Route/name-lookup tests track which asyncio task owns each acquired connection and
check ownership when the mocked provider is called. Background tasks inherit context
variables, so a depth flag alone would falsely classify a background task as holding
its parent's connection. A negative-control test deliberately awaits the provider
inside a real hold and proves the guard rejects it. This verifies ownership, not a
latency budget; performance still needs a separately controlled workload.

The species-reference packaging test checks both Git tracking and ignore rules in a
checkout. In a production image without Git metadata it checks that the asset exists
and skips only the source-control assertion; separate runtime tests exercise the
reference database's contents and lookups. Installing Git in a production image is
not necessary to validate its runtime assets.

## Accuracy fixture provenance

`backend/scripts/download_test_fixtures.py` checks each photo's CC0/CC-BY licence
(in addition to the observation licence). iNaturalist documents these as
[separate licences](https://help.inaturalist.org/en/support/solutions/articles/151000175695).
The downloader retains attribution, observation/photo IDs, source URL and SHA-256;
normal reruns verify existing bytes without selecting new popular observations.
It respects manifest exclusions and takes at most one photo per observation.

Use `--force` only for an intentional corpus refresh. Legacy records without full
provenance, missing files and checksum mismatches require that explicit refresh.
New files have content-addressed names, so a refresh does not overwrite previous
images. `--case` preserves other species' metadata. Incomplete refreshes return a
nonzero exit and retain the previous case record; image decoding must succeed
before a newly downloaded file is accepted. Do not run concurrent refresh writers.

This locks the local selection, not a release accuracy benchmark. Labels and image
quality still need review, a portable curated manifest must be committed, and the
same corpus must be compared against a previous release before setting thresholds.

Crop localization evaluation also binds each annotation to `image_sha256` and
requires `annotation_verified: true` after visual review of that exact image.
`eval_crop_detector_accuracy.py` rejects missing checksums, changed bytes and
out-of-frame boxes before loading a detector. It decodes the verified bytes so a
cache replacement cannot change the photograph between checking and inference.
The committed eight-image panel contains corrected visible-bird boxes; these are
previously explored diagnostic controls, not an independent accuracy holdout.

Each case declares `annotation_scope`: `target_only` for reviewed targets without
an exhaustive scene inventory, `exhaustive` after reviewing every visible bird
(including an explicitly bird-free scene), or `unknown` when the scope is not
established. Missing scope defaults to `unknown`; `annotation_verified` alone
does not establish exhaustiveness. The committed panel is `target_only`, including
the Mallard image's foreground-only annotation.

Schema-3 results declare `evaluation_role: diagnostic`. The existing
`recall_at_0_3` and `recall_at_0_5` keys retain their historical best-pair image-hit
meaning: one matched target makes an image a hit. Use `localization_at_0_3` and
`localization_at_0_5` for one-to-one matched/missed targets and target-weighted
recall. A proposal can match at most one bird. Only verified exhaustive cases
score unmatched candidates and `exact_localization`, which requires every target
matched with no extras, rather than equal counts alone. The selected summary evaluates
the single best crop, so cannot demonstrate multi-bird counting performance.

Unknown scope and empty target-only annotations have no target/count score.
Negative-scene rates require verified exhaustive empty annotations; missing
denominators produce JSON `null` and console `unscored`, not a measured zero.
Targets, boxes and unmatched candidates do not establish species identity. The
harness does not run the bird-observation selector or interpret its abstentions.
Case/visit counts describe the submitted panel, not statistical independence;
correlated frames and regions must stay grouped by their actual source visit.
An explored diagnostic panel cannot qualify a replacement model or threshold.

`build_crop_field_manifest.py` records checksums but leaves annotations unverified.
Inspect each positive box and negative region, correct them where needed, then
mark the reviewed cases verified. A Frigate event box or a region outside that box
alone does not establish bird presence or absence in the photograph.
Also set the appropriate scope explicitly; use `exhaustive` only after reviewing
all birds or confirming the entire submitted scene is bird-free.
Generated full frames and regions from the same event share its `visit_id`;
negative-region case IDs remain distinct without inventing an independent visit.
