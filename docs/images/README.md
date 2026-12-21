# Documentation screenshots

These screenshots illustrate the current UI with controlled example data. They
are documentation figures, not evidence of classification accuracy or a live
server's current health. All 18 earlier figures were refreshed on 11 October
2026 against the UI at `438ed1a`, and eight focused figures were added.

The capture uses the actual Svelte pages and components. HTTP responses are
provided locally at the API boundary; no settings are saved, models evaluated,
or production services contacted. The welcome and account screenshots use
first-run state only inside the local fixture. The DINO wizard screenshot uses
the normal re-run flow, with both location fields blank.

## Reproduce the capture

From the repository root, install the UI dependencies and Chromium once:

```bash
npm --prefix apps/ui ci
cd apps/ui && npx playwright install chromium && cd ../..
```

Start the current UI in one terminal:

```bash
APP_BRANCH=stable npm --prefix apps/ui run dev -- --host 127.0.0.1 --port 4189 --strictPort
```

In another terminal, from the repository root:

```bash
node scripts/capture_docs_screenshots.mjs
# Capture only the garden prototype controls and empty review view:
node scripts/capture_docs_screenshots.mjs --garden-only
# Capture only the Settings figures, for a change to Settings alone:
node scripts/capture_docs_screenshots.mjs --settings-only
```

Port 4189 keeps this capture separate from the browser regression suite. For
matching frontend and fixture version metadata, use the `stable` branch label
shown above; the fixture reads the version from `VERSION`. For
another local port, set `DOCS_UI_URL=http://127.0.0.1:PORT`. The capture script
rejects non-local UI URLs, URL credentials, queries and fragments. A network
guard aborts every request to another origin; local API responses are mocked,
including session-cookie and stream-ticket acknowledgements. All other API writes
are rejected, so no session or application state is written to a server. The script reports
browser page errors and exits unsuccessfully
if any occur. It blocks external font requests and uses the system font fallback.
The example clock is fixed to 11 October 2026, with the Europe/London time zone.

The dashboard overview uses the complete application shell, including the expanded
desktop sidebar and mobile navigation bar. The capture rejects a missing or clipped
desktop sidebar. Its live stream is an empty local fixture, so no live connection
is implied. The isolated [documentation page fixture](../../apps/ui/browser-tests/documentation.ts)
mounts the real Dashboard for focused figures and the Add observation page.
Other captures reuse the existing Settings, wizard, Explorer, review, model-evaluation, audio and species
browser fixtures. The isolated fixtures bypass application background schedulers;
the full application overview's requests are all handled by the same local guard.

## Data and privacy

- Service names are generic Compose names such as `frigate`, `mqtt` and
  `birdnet-go`. The account name is the example `admin`; passwords stay blank or
  redacted. No real credentials or feeder coordinates appear.
- [Model metadata](../../scripts/fixtures/documentation-models.json) is a read-only
  snapshot of the public model catalogue fields on the capture date. It contains
  the DINO, RoPE 336 and MobileNet descriptions and artifact details used by the UI.
- Runtime state, history counts, audio calls and health are representative fixture
  responses. The `example-compatibility` result illustrates the compatibility-only
  report format for one classifier; it is not the owner's complete evaluation.
  Its example NPU median is 120.4 ms. Accuracy was not measured by this figure.
- The feeder photographs in `fixtures/` are the project owner's Dunnock and
  European Robin images, supplied for this project's model work.
  They contain no location metadata in these copies. They are reused as recognition
  images in the example history; the example timestamps and counts do not describe
  the original captures. No third-party stock photographs are used.
- Screenshots are captured directly from the rendered UI, with focused element or
  viewport framing. They are not pixel-edited or assembled into a simulated UI.

## Figure coverage

Use alt text that describes what a reader can learn from each figure. Do not copy
example counts or runtime values into product guarantees.

| File | Visible information |
|---|---|
| `dashboard.png` | Complete desktop sidebar, Last 24 hours, visit field log, review queue and feeder context |
| `dashboard-mobile.png` | Mobile navigation bar with the same dashboard and review flow |
| `dashboard-field-log.png` | Dunnock visit, three captures, confidence and open action |
| `explorer.png` | Visit cards, filter rail and Heard calls between camera visits |
| `explorer-heard-calls.png` | Three Robin calls in a separate heard-between-visits card |
| `explorer-captures.png` | Native capture popover for a three-capture Dunnock visit |
| `leaderboard.png` | Monthly visit photographs, species shares, rankings and activity |
| `audio-history.png` | Listening history, source/confidence filters and audio analytics |
| `detection-detail.png` | Dunnock photograph, identification, record controls and owner diagnostic log button |
| `detection-photo-review.png` | Review sheet with photograph choices and feeder species |
| `add-observation.png` | Upload, Analyse, Review and Save flow before anything is added |
| `settings-garden-cameras.png` | Garden animal settings under Beta features in setup order: steps, the Garden camera summary, labels, proposal threshold, Garden models, domestic birds, and capture outcomes. Refreshed 21 December 2026 |
| `garden-review.png` | Explorer with Garden animals and Needs your call chosen in the filter rail, showing grouped motion candidates waiting for automatic identification. Refreshed 21 December 2026 |
| `garden-record.png` | A Garden record: Red fox, the animal crop, Play clip, two capture thumbnails from its visit, species-review controls and owner diagnostic log button. Refreshed 21 December 2026 |
| `settings-map.png` | The seven Settings sections and the setup-wizard entry point. Refreshed 22 November 2026 |
| `settings-connection.png` | Cameras & connection: Frigate, the MQTT broker with its test, and the Cameras to watch list. Refreshed 22 November 2026 |
| `settings-detection.png` | Identifying birds: the naming threshold card, the status line and the model in use. Refreshed 22 November 2026 |
| `model-manager-dino.png` | The DINO model in use, its memory estimate and location guidance. Refreshed 22 November 2026 |
| `settings-integrations.png` | The BirdNET-Go card in Integrations. Refreshed 22 November 2026 |
| `settings-notifications.png` | Notifications: the delivery sentence and the channels. Refreshed 22 November 2026 |
| `settings-security.png` | Access & privacy: sign-in and public access. Refreshed 22 November 2026 |
| `settings-data.png` | Storage & upkeep: history retention and the Photos and video card with an example measurement. Refreshed 22 November 2026 |
| `settings-media-retention.png` | The Photos and video card in Storage & upkeep, with the per-species limits opened. Refreshed 22 November 2026 |
| `settings-health.png` | Live System status, MQTT and Frigate connections, 30-minute CPU and Intel NPU telemetry chart, Resource use right now, Recent capture logs and folded What happened and System snapshot sections. Refreshed 21 December 2026 |
| `system-snapshot.png` | On-demand System snapshot panel on Health after generating a snapshot, showing Copy JSON, Download JSON, timestamp and formatted JSON viewer. Added 21 December 2026 |
| `capture-diagnostic-log.png` | Simplified Capture diagnostic log modal with Copy JSON, Download JSON and Refresh icon buttons, Timeline and Formatted JSON tabs, summary strip and chronological pipeline steps including a neutral Held back step. Added 21 December 2026 |
| `model-evaluation-compatibility.png` | A provider check only: fastest passing provider, typical time, provider checks in words and the files it wrote |
| `setup-wizard.png` | First-run welcome and setup stages |
| `setup-wizard-account.png` | Admin account, password rules and authentication choice |
| `setup-wizard-dino.png` | DINO provider selection and blank paired feeder coordinates |

After recapturing, visually inspect every changed PNG, check the privacy boundary
above, and run the [documentation validation checklist](../documentation-standard.md#validation-checklist).
