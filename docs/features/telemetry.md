# Telemetry & Usage Metrics

YA-WAMF includes an optional telemetry system designed to help the project understand how the software is used. The project follows a strict **privacy-first** philosophy.

## Default State: Disabled
Telemetry is **disabled by default**. No data is sent unless you explicitly turn it on in the Settings.

Health diagnostics are controlled separately by **Anonymous health diagnostics**. They are also disabled by default and are sent to a separate Cloudflare D1 database from the aggregate usage telemetry.

## Philosophy
Open-source software should be transparent. Only high-level aggregate data is collected, to help answer questions like:
- "Which identification models are most popular (EVA-02, ConvNeXt, or MobileNet)?"
- "Is the BirdNET integration widely used?"
- "What platforms (ARM/x86) should I prioritize for optimization?"
- "Which inference providers, runtimes, and image variants need the most testing?"

## What is Collected?
When enabled, the system sends a lightweight "heartbeat" JSON payload once every 24 hours.

### The Payload
| Field | Example | Purpose |
|-------|---------|---------|
| **Installation ID** | `a1b2c3d4-e5f6...` | A random UUID generated on first run. Allows counting unique active installations without identifying *who* you are. |
| **App Version** | `2.3.0+a0736ed` | Tracks adoption of new releases. |
| **Platform** | `Linux-x86_64` | Informs which Docker architectures to prioritise. |
| **Configuration** | `{ "model_type": "eva02", "birdnet": true }` | Shows which features are most popular. |
| **Runtime** | `{ "inference_provider_active": "intel_cpu", "model_runtime": "onnx" }` | Shows which inference paths are actually in use. |
| **Hardware Capability** | `{ "cuda_available": false, "intel_gpu_available": true }` | Helps prioritize GPU/runtime support without storing device serials or host details. |
| **Deployment** | `{ "mode": "monolith", "image_flavor": "intel", "image_arch": "x86_64" }` | Tracks whether the install runs the single image (`monolith`) or the legacy separate backend and frontend images (`split`, stopped after `v2.26.5`), and which packaged runtime family and architecture are active. Branch and Git identity are separate deployment fields. |

## Anonymous Health Diagnostics

When enabled, YA-WAMF sends a second daily report only if backend diagnostics contain warning, error, or critical events. This report is grouped and deduplicated before upload.

Health diagnostics may include:

- issue fingerprints
- component and reason codes
- severity and occurrence counts
- coarse runtime settings such as configured inference provider and execution mode
- enabled integration flags
- sanitized context fields such as queue depth, timeout seconds, provider names, and pressure level

Health diagnostics are stored separately from aggregate telemetry so recurring failures can be grouped without mixing them into feature-adoption metrics.

A system snapshot is separate from both opt-in reports. **Health → System snapshot** builds an
owner-requested file with current server evidence when you ask for it. It does not automatically
upload that file to the project. Read the file before attaching it publicly; its operational
context has a different scope from anonymous aggregate telemetry. See [Diagnostics](../troubleshooting/diagnostics.md#capture-current-evidence-for-a-report).

## The About page's install count

The About page quotes how many installs reported to the telemetry service in the last week.
That number comes from the worker's public summary (`/stats/summary`), read by the backend at most
once an hour with no payload, the same host the update check reads. It follows the
update-check opt-out (`SYSTEM__UPDATE_CHECK_ENABLED=false`): an install that has turned update checks off never contacts the
worker for this either, and the count is simply absent. It is listed under "What leaves your
network" on the About page.

A malformed custom update address leaves the app running. About shows **Could not check for
updates** if the request fails. The failure log gives the server and a reason such as a timeout,
an invalid address, or an HTTP status. It omits URL credentials, paths, query strings and the
HTTP client's raw error text.

## What the anonymous reports never collect

These limits describe usage telemetry and anonymous health reports. Separately enabled image AI,
notification attachments and observation submissions can send media to their configured external
services; those are deliberate integrations, not telemetry.
- ❌ **Your Images or Videos:** Bird images and camera feeds are never transmitted.
- ❌ **Detection Data:** No species names, times, or locations.
- ❌ **Credentials:** No passwords, tokens, or API keys.
- ❌ **Network Info:** No local IP addresses or network topology.
- ❌ **Raw Diagnostics Bundles:** Health diagnostics do not upload owner notes, full logs, camera names, media paths, event IDs, URLs, or raw stack traces.

## User Interface & Transparency

When you turn on **Anonymous usage statistics** or **Anonymous health diagnostics** in **Settings → Access & privacy → Telemetry**, a "Transparency" list appears. This shows you:
1. Your unique Installation ID.
2. The runtime/device/deployment data points being sent.

You can toggle this feature off at any time, and the background reporting service will stop immediately.

## Public dashboard

The aggregated, anonymised results are published at
**[yawamf-telemetry.pownet.uk/dashboard](https://yawamf-telemetry.pownet.uk/dashboard)**
(also linked from the Transparency list in **Settings → Access & privacy → Telemetry**).
It shows only fleet-wide aggregates (install counts, versions, accelerators, and
health-issue reason codes grouped by component/severity) with no per-install data,
payloads, or identifiers. Figures are cached for a few minutes.

The daily charts show completed UTC days only. Today's reports are still arriving and
are omitted until the day ends; the selected-window count beside the usage chart is
a rolling count through the present. "Reporting installs seen in last 90 days" counts
the latest retained heartbeat rows, not every installation that has ever run YA-WAMF.
In **Health Data**, issue groups and accepted report batches use the selected window. Older
clients send lifetime issue counters, so an event total that includes those clients is labelled
as such and must not be read as new events during that window.
