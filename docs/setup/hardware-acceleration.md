# Hardware acceleration

Run bird classification on a supported graphics processor (GPU) or neural processor
(NPU), then compare it with CPU inference on your own model and installation.
An accelerator can reduce CPU work or inference time; it is not always the fastest provider.

## Outcome

You choose an image containing the required runtime, pass the matching device
into the container, and select an inference provider in the UI. YA-WAMF runs the
classifier on that accelerator and falls back to CPU if the device or a specific
model is not usable.

## Validation after updates

Application-only updates keep existing validation. New validation evidence is scoped to each
provider's runtime dependencies, host hardware, kernel, image flavor and model artifact. Updating
an unrelated provider package no longer invalidates a working Intel or CUDA accelerator. Older
validation records remain usable while their original runtime fingerprint still matches.

When the selected GPU or NPU was previously validated but its evidence is no longer current,
YA-WAMF automatically checks that accelerator against a CPU reference once. With **Auto**, it
checks the previously recommended accelerator. The web interface remains available during the
check; ordinary CPU fallback can continue until it succeeds. A successful check reloads the
classifier without changing your selected model or provider.

The Dashboard shows an owner-only warning when the selected provider falls back, plus progress
while automatic validation runs. Use **Review model and provider** to open **Settings → Identifying birds**.
A failed or interrupted check does not retry on every restart: validate the model manually there.
A different runtime or model artifact permits a new automatic attempt. New, never-validated
accelerators still require manual validation.

### CUDA library loading

The crop detector loads ONNX Runtime's packaged CUDA libraries before creating
its own CUDA session. It does not depend on the species classifier having loaded
them first. CPU sessions avoid CUDA preloading, and strict hardware validation
still rejects an unexpected CPU fallback.

## Prerequisites

- A host accelerator YA-WAMF supports: an Intel integrated GPU (`/dev/dri`), an
  Intel Core Ultra NPU / "AI Boost" (`/dev/accel`), or an NVIDIA GPU (CUDA).
- Permission to pass host devices into the container (Docker Compose `devices:`
  and, usually, `group_add:`).

Changing the provider saves an inference preference; it does not rewrite existing
detections. An unavailable accelerator can use a supported CPU fallback with a
diagnostic reason. Invalid model output, missing artifacts or exhausted recovery
can still fail a classification, so verify the active runtime after changing it.

## Choose an image flavor

The default unsuffixed image remains the broad compatibility build. Smaller
provider-family images avoid downloading runtimes your host cannot use:

| Host | Stable tag | Development tag | Packaged providers |
|---|---|---|---|
| Compatibility/testing | `latest` | `dev` | CPU, CUDA, OpenVINO CPU/GPU/NPU |
| CPU only | `latest-cpu` | `dev-cpu` | ONNX CPU |
| Intel | `latest-intel` | `dev-intel` | ONNX CPU, OpenVINO CPU/GPU/NPU |
| NVIDIA | `latest-cuda` | `dev-cuda` | ONNX Runtime CUDA and CPU |

Set the existing tag variable in `.env`; the image repository and Compose file do
not change:

```env
YAWAMF_MONALITHIC_TAG=latest-intel
```

`MONALITHIC` is the established spelling in this public variable. Keep that
spelling so an existing `.env` continues to control the Compose image tag.

Pinned releases use the same suffix, for example `v2.21.1-intel`. Unsuffixed
`latest`, `dev`, `main`, release and commit tags always mean `full`, so existing
installs keep their current runtime. Switching flavor is non-destructive because
every image uses the same `/config` and `/data` volume contract.

An image flavor states what is **packaged**, not what the host can execute. Intel
devices still need device passthrough and host support; NVIDIA still needs its
driver and Container Toolkit. **Settings → Identifying birds → More options → Hardware → Runtime report** is
the source of truth for what is actually available and active.

## Switch safely between flavors

All flavors from one commit contain the same application code and use the same
`/config` and `/data` mounts. Config, detection history, cached media, and models
therefore stay outside the image. A flavor switch must change **only the image
tag**; do not create new mount paths or copy data into the container filesystem.

1. Keep the application version constant while testing. For example, switch
   `dev` → `dev-intel`, or `v2.21.1` → `v2.21.1-intel`. Immutable commit tags are
   even safer for comparisons: `<sha>`, `<sha>-cpu`, `<sha>-intel`, and
   `<sha>-cuda` are built from exactly the same source.
2. Record the current tag. Export a configuration backup with **Export config** in **Settings → Storage & upkeep
   → Configuration backup** and protect it
   like a credential because it contains secrets. This export does not include
   `/data`; use your normal stopped-volume or storage snapshot procedure as an
   additional precaution for production data.
3. Change only `YAWAMF_MONALITHIC_TAG`, pull the selected image, and recreate the
   existing `yawamf` service with the existing Compose project.
4. Check **Settings → Identifying birds → More options → Hardware → Runtime report**. Confirm **Image**,
   **Packaged**, **Selected**, and **Active** before comparing inference.
5. To roll back, restore the recorded tag and recreate the same service. No
   config import or database rollback is required for a same-commit flavor
   switch.

An explicitly selected provider is never rewritten merely because the current
image cannot package it. YA-WAMF reports the mismatch, uses the available CPU
fallback, and keeps the selection intact for the next compatible image. This
full → CPU → full round trip, including byte-identical application config,
model artifact and model sidecar plus SQLite integrity, is a required CI gate
before mutable image tags are promoted.

On a Git-managed deployment platform, make the tag change through that
platform's stack workflow. Do not edit or pull the managed Compose project
directly on the Docker host.

## Providers

Set the provider at **Settings → Identifying birds → More options → Hardware → Identification model runs on**. The values map
to `classification.inference_provider` (`auto|cpu|cuda|intel_gpu|intel_cpu|intel_npu`,
also settable via the `CLASSIFICATION__INFERENCE_PROVIDER` environment variable):

| UI label | Value | Image flavor | Host device | Notes |
|---|---|---|---|---|
| Auto (recommended) | `auto` | any | — | Uses this model/install's measured passing order; without a sweep it stays within the registry's globally safe paths. |
| CPU (ONNX Runtime) | `cpu` | any | none | Always packaged; the safe fallback. |
| NVIDIA CUDA | `cuda` | `full` or `cuda` | NVIDIA GPU | Needs the NVIDIA Container Toolkit on the host. The image ships CUDA 12.9 userspace, so any driver that supports CUDA 12 (the 525 series or newer) works; CUDA 13 is planned for 3.0. |
| Intel GPU (OpenVINO) | `intel_gpu` | `full` or `intel` | `/dev/dri` | Integrated Arc/UHD graphics. |
| Intel CPU (OpenVINO) | `intel_cpu` | `full` or `intel` | none | OpenVINO on the CPU. |
| Intel NPU (OpenVINO) | `intel_npu` | `full` or `intel` | `/dev/accel/accel0` | Core Ultra "AI Boost" NPU. |

`Auto` is recommended unless you have a reason to pin a device.

### Older NVIDIA cards (GTX 10-series and earlier)

The `cuda` and `full` images carry a current cuDNN, which no longer has kernels for Maxwell, Pascal
or Volta cards (compute capability below 7.5: the GTX 900 and GTX 10 series, the Titan V and
similar). On one of those cards YA-WAMF fetches, once, the last cuDNN that supports them
(9.10.2, about 700 MB) from PyPI into `/data/runtime/`, checks it against a fixed checksum, and
uses it in place of the bundled one. Newer cards, and installs without an NVIDIA card, never
download it. Each card's choice is made at startup from the driver, so no setting is involved.

Until the library is in place, birds are identified on the CPU. **Settings → Identifying birds →
More options → Hardware** shows the download's progress, and when it fails, why (not enough free
space in `/data`, which needs about 2.1 GB while unpacking, or `files.pythonhosted.org`
unreachable) and what to do next. Once it is in place the model reloads on the GPU without a
restart. On an install that cannot reach PyPI, copy the `cudnn-9.10.2.21` folder from another
install's `/data/runtime/` into this one's and restart.

The `full` and `intel` images also carry Intel's pinned `legacy1` OpenCL/Level Zero runtime for
Gen8, Gen9, and Gen11 integrated graphics (including Broadwell, Skylake/Kaby Lake, Coffee Lake, and
Ice Lake families). It coexists with the current driver rather than replacing it. Hardware support
still depends on the host kernel/device mapping, so run the normal compatibility sweep before
selecting `intel_gpu`; an enumerated device alone is not treated as validated inference.

The selector is capability-aware. It only offers providers that are included in
the running image, pass the host runtime/device probe, and are safe in the global
model contract or pass that model's current installation sweep. Options begin
with the active provider and its concrete recovery sequence; any remaining valid
manual alternatives follow. The UI prints the recovery sequence separately so
the order is not confused with a list of providers that `Auto` will necessarily try.

The setup wizard applies the same contract to the model currently selected in the
wizard, even before that model is activated. This prevents the previous active
model from hiding a valid accelerator or exposing one the replacement cannot use.

Changing to a narrower image or model does not silently rewrite an explicit saved
choice. That choice remains visible but disabled, with guidance to select `Auto`
or another available provider. This preserves a deliberate device pin across a
temporary image-flavor switch while preventing an unavailable provider from being
selected again.

## Validate this host

The **Setup wizard**, guided Model Manager flow, and **Settings → Identifying birds → More options → Hardware →
Check devices on this host** use the same provider-validation engine. Candidates are the exact
intersection of:

1. providers packaged by the running image;
2. providers whose runtime and device probe succeeds on this host; and
3. providers declared globally safe or reviewed as host-gated candidates for the selected model.

Each candidate is compiled and executed in an isolated child process so a native
CUDA, GPU, or NPU failure cannot restart the application. The compatibility sweep
uses up to 24 taxonomy-verified bird images, requires finite output, compares every
accelerator's top prediction with the CPU baseline, and records median inference
latency. The measured passing order is persisted without treating a merely installed runtime as
working hardware.

When the check finishes, **Settings → Identifying birds** reads the classifier status back from the
backend, so the **Runtime** cell, the runtime report and the Models card show the provider the
workers actually report, not the check's recommendation. Unsaved edits on the page are kept. Until a
worker has loaded the model, the provider is shown as **Planned** and the status line says it loads
with the first visit, rather than showing it as active. If the status cannot be read, the page says so and asks you to reload.
The **Models** card, while it is on screen, also refreshes runtime status every five seconds and when the browser
becomes visible again. This catches a check finishing elsewhere or a worker starting later;
it does not reload your settings. **Models → Refresh** reads the runtime too.

Activating a model saves that model's recommended provider. When the status shows the saved
provider has changed, the **Identification model runs on** field follows it, so saving an unrelated edit
later keeps the new provider. If you have already picked a different provider on the page and
not saved it, your choice is kept. The field shows your saved preference, not the provider the
workers run on: with **Auto** saved it stays **Auto** while the runtime reports, say, Intel NPU.

The resulting matrix is image-aware: `cpu`/`rpi` test CPU, `cuda` tests ONNX CPU and
CUDA, `intel` tests ONNX CPU plus the detected OpenVINO targets, and `full` tests all
applicable targets. In particular, OpenVINO CPU in the full image does not suppress
CUDA validation. Eligibility schema 4 binds each model result to the image flavour, inference
package versions, kernel, visible accelerator identity, architecture, and registry model checksum.
Switching flavours, changing the runtime/kernel, replacing an artifact, or moving the config volume
to different hardware keeps the historical record but requires new proof before a host-gated
provider becomes selectable. Stale Intel, CUDA, or CPU evidence cannot authorize a different
installation.

Published images fail closed when their expected runtime is missing: a bundled live
fallback cannot be mistaken for successful validation of the selected ONNX model.

## Smallest working path (Intel iGPU or NPU)

1. Use the full compatibility image or select the Intel image in `.env`:

   ```env
   YAWAMF_MONALITHIC_TAG=latest-intel
   ```

2. Check which accelerators the host exposes:

   ```bash
   ls -l /dev/dri /dev/accel
   ```

3. In `docker-compose.monolith.yml`, uncomment the device lines for what you have:

   ```yaml
   devices:
     - /dev/dri:/dev/dri                 # Intel GPU  → intel_gpu
     - /dev/accel/accel0:/dev/accel/accel0   # Core Ultra NPU → intel_npu
   group_add:
     - "44"    # video (example)
     - "107"   # render (example — covers both /dev/dri and /dev/accel on most distros)
   ```

   Match the group IDs to your host (`getent group render video`); the numbers
   above are examples.

4. Recreate the container:

   ```bash
   docker compose -f docker-compose.monolith.yml up -d
   ```

5. Open **Settings → Identifying birds**, download the classifier if needed, and run its
   device compatibility check. After it passes, select the supported device under
   **Identification model runs on** (or keep **Auto**) and select **Save changes**.
   Downloading alone does not authorize a host-gated GPU/NPU.

## Expected result

Under **Settings → Identifying birds → More options → Hardware → Runtime report**, the accelerator status pills reflect what YA-WAMF
found. For example **Intel NPU: Auto-detected · verified ✓** means the NPU was
detected and has passed validation for the loaded model. A device that is present
but not yet proven for the current model shows **unverified**.

Select the active model under **Settings → Identifying birds** to inspect it. The status line above the
**Models** card names the device it runs on now, and **Automatic order** lists its verified
fallbacks in the order YA-WAMF will try them. **Best fit** describes the model's
accuracy and use case; it does not claim which device is active.

If it fails, the pill shows **Not available** — recheck the `devices:` and
`group_add:` entries and that the host driver is installed.

## Intel NPU specifics

The NPU is validated per model, not enabled blanket:

- YA-WAMF only runs a model on the NPU when that model is marked NPU-validated
  (compiles, produces finite output, and passes the real-image CPU comparison).
  A passing top prediction does not require every lower-ranked probability to be identical.
  The current Arrow Lake reference includes ConvNeXt Large, RoPE ViT-B14, FocalNet-B, FlexiViT,
  EVA-02 Large, and accurate YOLOX-Tiny. The October DINOv2, RoPE 336, Arabian RoPE
  and BioCLIP additions have host-gated Intel candidates. NaFlex and Parallel ViT
  do not offer Intel NPU. Use the
  [model catalogue](../features/model-catalogue-2026-10.md) for the tested contracts
  and limits; a reference pass does not validate every Intel host.
  Small Birds EU and Medium Birds NA are host-gated NPU candidates. Medium Birds EU disagreed with
  CPU top-1 on one of 24 real images, while Small Birds NA was inconsistent across runs, so those
  two regional routes remain excluded. MogaNet-S, ConvNeXt-V1 Tiny, RegNet-Y-8G, and UniFormer-S
  passed the historical reference sweep but are retired from current application releases.
  Classifiers compare top-k output while crop detectors compare admitted detection presence,
  geometry, and confidence.
- The NPU is stricter than the GPU on some operations, so not every model is
  NPU-viable. When a model cannot compile on the selected device, YA-WAMF keeps
  the model installed and runs inference on the OpenVINO CPU fallback, and the
  Model Manager states which fallback is in use.
- The payoff is power and thermal efficiency (freeing the iGPU/CPU), not
  necessarily lower latency.

The ordinary compatibility check probes only providers declared for the model. A maintainer's
full-registry discovery sweep may probe an undeclared NPU/GPU in an isolated child process to find
stale metadata. A successful discovery is visible in the downloadable matrix but is not selectable
until the registry and release sidecar have been reviewed and updated; a failed or crashing probe
cannot take down the main backend.

The `full` and `intel` images ship OpenVINO and the NPU user-mode (Level-Zero)
driver. If OpenVINO enumerates only `CPU` with `/dev/accel/accel0` passed in,
check the host kernel/driver boundary and container permissions. The `cpu` and
`cuda` images deliberately do not contain OpenVINO.

## NVIDIA CUDA

Set **Identification model runs on** to **NVIDIA CUDA**, install the NVIDIA Container
Toolkit on the host, and pass the GPU per the CUDA example in
`docker-compose.monolith.yml`. Use the `full` or `cuda` image; both include the
CUDA/cuDNN userspace runtime for ONNX Runtime. The `cpu` and `intel` images do
not advertise CUDA and report `selected_provider_not_packaged` if CUDA is
explicitly selected.

On Unraid, use the image-tag and NVIDIA Driver plugin workflow in the dedicated
[Unraid setup guide](unraid.md#nvidia-cuda). Do not translate the Compose-only
`YAWAMF_MONALITHIC_TAG` into a container environment variable; edit the Unraid
Repository tag instead.

### Optional RF-DETR bird finder

RF-DETR Nano is a CUDA candidate in the `full` and `cuda` images. Under
**Settings → Identifying birds → Bird finder**, select RF-DETR Nano, download it and
select **Save changes**, then run **Hardware → Check devices on this host** with it installed.
The crop detector needs its own passing CPU/CUDA box comparison; selecting CUDA
for the species classifier does not validate the bird finder.

Before a passing result, the bird finder uses CPU. Failed checks and stale
artifact, image or CUDA runtime/driver evidence cannot select CUDA. Existing
downloads can keep their model sidecar; the running application's registry
supplies the reviewed candidate list. YOLOX-Tiny remains the default bird finder.

RF-DETR also has Intel GPU and NPU routes in the Intel-capable images. Each needs
its own current host validation; the species classifier's selected device does
not choose the crop detector's device. The compatibility API can check only the
installed RF-DETR artifact using `compat_only`, `sweep_devices` and its `model_ids`
entry, as shown in the [API reference](../api.md#model-evaluation-owner).
The bird finder card's **Check devices for the bird finder** button runs that scoped check.
**Automatic** prefers a verified NPU, then a verified GPU for RF-DETR; other
finders use their fastest passing provider. **Device** can keep a specific device.
RF-DETR may recover from its saved NPU to a verified GPU before using CPU. The
**Runs on** row reports that recovery. Other finders keep the saved explicit
provider or use CPU. Manual **Check devices for the bird finder** checks all supported devices.
Existing worker crop sessions
adopt a changed recommendation on their next use without restarting the worker.
After a kernel, driver or image update, startup re-checks the chosen finder on
its previously checked accelerators, or its explicitly saved accelerator, using at
most 12 of this host's saved full camera frames. A wide-frame finder looks for birds
in whole frames, so the check skips model crops, Frigate-hint crops, retained HQ
snapshots and thumbnails, and any image whose short side is under 480 px or that does
not fully decode. Saved full frames (including final-frame captures) come first, across
every visit, starting with frames where a bird was cropped; an event snapshot is used
only when its sidecar records a confirmed uncropped source and the hash of the exact
image it describes, because HQ processing can replace it with the bird crop. Snapshots
the media proxy saved from a live event (recorded as unverified) can be crops, so they
never count. Snapshots saved
before this release recorded no hash, so only their saved full frames are used. It takes one frame per visit before a second (never more than
two), newest visits first. It reads only regular files, never symlinks or FIFOs, and at
most 256 KB to find an image's size. With fewer than three full frames it waits as
**no full frames**, says so under **Runs on**, and checks again every five minutes
without spending an attempt; the snapshot folder is listed again only after it
changes or after 30 minutes, and not at all while no check is due. **Check devices for the bird finder** uses the same
frames. A missing eligibility list does not
prevent this recovery. The five-minute scheduler waits for photos without spending
an attempt. A completed pass or box mismatch finishes that runtime, artifact,
comparison-policy and device-preference context. Interrupted, unfinished or superseded
checks retry after one hour, then four hours, with at most three attempts in that
context. A panel without reliable CPU bird detections retries when the saved photo
set changes, after four hours, then eight, sixteen and at most once a day, because
a busy feeder changes that set most minutes. Only accelerators the container can
reach are checked (`/dev/accel` for the NPU, `/dev/dri` for the GPU), so an Intel
image on a host without them never runs a CPU-only sweep; a sweep that still opened
no accelerator ends as **no accelerator** and is not retried on that runtime. In
an automatic RF-DETR check, the NPU and GPU are probed only after the CPU baseline
proves usable, and OpenVINO CPU is never probed because it cannot move the finder
off the CPU. **Check devices for the bird finder** allows an owner-run check at any time, and its
result is recorded so the automatic check does not repeat it.
CPU remains eligible when it runs successfully, even if the photos contain no
admitted bird boxes; accelerator approval still requires a positive CPU baseline.
An unavailable CPU baseline is inconclusive and preserves all previous evidence.
RF-DETR also checks its packaged Intel accelerators when no passing history remains.
The check reads the same full frame and tiles as normal inference and matches all
admitted boxes regardless of score ordering. Both sides use the same score floor.
Unmatched proposals within 0.03 of that floor are ignored as threshold jitter;
stronger extra or missing birds fail. Within each production NMS group, equivalent
full-frame and tile proposals can match at IoU 0.85 with score difference at most
0.03, so a small score change that swaps the survivor does not fail the check.
Every pairing includes one device's surviving box: two survivors that only share a
suppressed neighbour do not match, and the reported IoU is the survivors' own.
When overlapping boxes chain (A suppresses B while C survives on one device, and B
suppresses both on the other), a strong box that the other device suppressed into
its group, at IoU 0.85 and within 0.03 of its score, counts as the same bird.
The status API keeps the last result and marks evidence from a different runtime
as historical, including while a new check runs. A structured
`bird_finder_revalidation_result` log records the outcome and each provider's box
counts and worst matched IoU (zero when boxes remain unmatched).
RF-DETR CPU use is a degraded Health condition when an Intel NPU or GPU is
packaged and present and the saved preference is neither CPU nor Intel CPU
(OpenVINO). A structured `bird_finder_cpu_fallback` warning and one Health incident
per ongoing condition name the finder, reason and next action. The System status
indicator counts that open incident; it resolves after current evidence reports an
accelerator in use, including a device check that passed after the last frame.
Provider-check child processes run at nice 19 on POSIX hosts with bounded
numerical-library threads. Only these disposable probes cap CPU inference at two
intra-op threads (one inter-op for ONNX Runtime); production CPU settings keep their
runtime defaults. Automatic and owner-run sweeps for the same finder are serialized.
If an accelerator fails at runtime, a cached recovery provider remains in place
while its recommendation is unchanged. Checks consume compute and may compete
with video processing; a model-forward benchmark does not predict full video throughput.

The reference RTX 4070 container passed real CUDA execution and CPU consistency
checks. This does not qualify every NVIDIA host, sustained workload or two-bird
counting accuracy. See the [validation evidence and limits](../reviews/2026-10-20-rfdetr-cuda-validation.md).

## Next steps

- Confirm the active backend and per-device diagnostics under
  **Settings → Identifying birds → More options → Hardware → Runtime report**.
- See [`configuration.md`](configuration.md) for all detection settings and
  [`../troubleshooting/diagnostics.md`](../troubleshooting/diagnostics.md) if
  inference is falling back unexpectedly.

## Check a quarantined native profile

If saved native crash evidence blocks the selected model/provider, choose a
concrete provider and subprocess image execution, save the settings, then open
**Settings → Identifying birds → Check quarantined profile**. On Linux, an owner can
upload three different bird photos and a short clip, acknowledge the native
execution risk and run a bounded disposable-worker check. Keep the host idle;
classification demand aborts the check. Cancel waits for child cleanup.

A pass permits only the exact checked isolated-worker profile, and it stays
permitted across restarts until that profile crashes again. A new crash withdraws the
approval at once and needs a new check. Saved crash evidence remains. Changing the video frame count
or crop/wildlife weights does not release a failed primary model/provider; the
changed full configuration needs its own successful owner check. Earlier incident
files remain intact and are checked for the same conservative block. Unreadable,
malformed or excessive incident records prevent launch until the evidence can be
verified; inspect `/config/native-crashes` without deleting records to force a retry.

Versions before 2.27.0 could save a crash record for a GPU worker that aborted while YA-WAMF
itself was stopping it, which left identification on the CPU after a restart. When 2.27.0 or later
starts, it moves abort records (`SIGABRT`) saved by those versions into
`/config/native-crashes/set-aside-shutdown-aborts` and gives the profile one new try in an isolated
worker. Nothing is deleted, other faults keep their block, and a profile that aborts again is
blocked again.

If the check fails, its message identifies a safe cause where available: unreadable
inputs, indistinguishable outputs, a failed crop check, provider/artifact mismatch
or a recognised GPU device failure code. Unexpected/native exits retain a generic
failure message. Raw runtime exceptions, uploaded file paths and stderr are not
returned. Correct the stated input/runtime issue before explicitly trying again.
This does not automatically
qualify an excluded provider, reset circuit breakers, rewrite detections or prove
species accuracy. An unavailable provider, failed output check, changed profile
or incomplete cleanup keeps quarantine. See the
[safety and resource limits](../reviews/2026-10-19-owner-native-profile-revalidation.md).


## Automatic Garden checks

Garden's automatic SpeciesNet crop checks follow the Detection device preference, with a separate
CPU-agreement check bound to the Garden model and this host. A bird model's validation does not
qualify SpeciesNet. Auto considers packaged NPU, Intel GPU and CUDA routes; unavailable or failed
routes use CPU and retain their negative evidence. Motion scans remain on CPU. These checks do
not change bird runtime validation or qualify accuracy and sustained live concurrency.

## Garden motion video decode

The Intel image (`latest-intel`, `dev-intel`) also decodes Garden motion recordings on the
Intel GPU through VA-API, using the same `/dev/dri` passthrough and render group as OpenVINO.
It ships a small ffmpeg (`yawamf-ffmpeg`) built only for this and Debian's iHD media driver,
which covers Broadwell and newer. The Cedar detector still runs on CPU. On start, YA-WAMF
decodes a tiny test recording on each render node and uses the first that works.
`GET /health`, read with the owner's [bearer token](../api.md#authentication) when sign-in is on,
reports the result under `garden_motion_decode`:

| `state` | Meaning |
|---|---|
| `vaapi` | Recordings decode on the GPU named in `device`. |
| `not_packaged` | This image has no GPU decoder; recordings decode on the CPU. Expected for every image except `-intel`. |
| `no_render_node` | No `/dev/dri/renderD*` device is visible in the container. Pass `/dev/dri` through. |
| `probe_failed` | The GPU could not decode the test recording. Check the render group (`ls -ln /dev/dri`) and host driver. |
| `decode_failed` | Three recordings in a row fell back to the CPU, so GPU decode stays off until restart. |

The last three states also appear as a warning in **Diagnostics** once motion collection runs.
Decoding falls back to the CPU for one recording at a time, so a GPU problem never stops
collection. A fallback the next recording recovers from is counted as information
(`hardware_decode_fallback`), not a warning. A second fallback in a row records the
`hardware_decode_fallback_repeated` warning, one recording before the third switches GPU
decode off and the state becomes `decode_failed`. A GPU that recovers in between but fails often
records the `hardware_decode_fallback_frequent` warning once 3 of its last 10 GPU decodes have
fallen back; it stays on, since it still decodes most recordings.

The GPU returns the same frames and pixels as CPU decoding, so the detector sees what it
always saw. Each sample is the frame OpenCV's seek would return, worked out from the
recording's packet timestamps; on cameras whose timestamps jitter that can be a frame either
side of the frame number OpenCV reports. Recordings that reorder frames (B-frames), carry
an edit list that drops packets, or whose packet listing cannot be read decode on the CPU.
That is a property of the recording, not a GPU fault, so it never switches GPU decode off;
the log says so once per camera and `garden_motion_decode.software_cameras` lists those
cameras. If YA-WAMF stops or the scan is pre-empted for birds, the decoder process is
killed with it.
