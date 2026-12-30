# Explainable BirdNET-Go Audio+Visual Confidence Fusion Design

**Date:** 2026-12-30
**Status:** Implemented

## Goal

Give feeder owners and guests an honest, explainable combined confidence reading when BirdNET-Go audio is active alongside visual classification, without overstating certainty or hiding where each score came from.

Four invariants hold everywhere:

1. **Preserve provenance.** Raw visual confidence (`detections.score`) and raw BirdNET-Go confidence (`audio_detections.confidence` / `detections.audio_score`) stay intact in storage and API payloads. Fused confidence is always presented alongside the raw visual and audio inputs, never in place of them.
2. **Stay bounded and honest.** Agreement adds a strictly capped boost scaled by temporal proximity, sensor-camera link quality, and visual credibility. Silence is neutral. Nearby calls of another species never silently replace the visual species or inflate confidence.
3. **Explain every factor.** Both the API and the observation record surface (`RecordAudioEvidence.svelte`) expose the raw visual score, raw audio score, time offset, temporal weight, sensor link quality, agreement state, cap reason, fused score, and plain-language explanation across all 9 published locales.
4. **Protect owner decisions and safety gates.** Owner confirmations (`manual_tagged = True`) are never overridden or adjusted by audio. Naming and admission thresholds (`classification.threshold`, `classification.min_confidence`) and retention remain visual-only; existing `audio_confirmed` Frigate sublabels and opt-in `audio_confirmed_only` notification filters keep working unchanged.

## Why Naive Fusion Overstates Certainty

Three common shortcuts fail badly at a real bird feeder:

- **Noisy-OR (`1 - (1 - v)(1 - a)`):** A 0.20 visual blur paired with a 0.95 Blue Tit singing in the hedge jumps to 0.96, rubber-stamping a garbage visual guess.
- **Repeated-call Bayesian updates:** BirdNET-Go emits a call every few seconds while a bird sings. Multiplying ten correlated calls as if they were independent evidence pushes a borderline 0.55 visual guess past 0.99.
- **Fixed linear blending (`0.7v + 0.3a`):** A strong 0.95 visual frame paired with a modest 0.50 corroborating call drops to 0.815, punishing agreement.

A feeder model has to account for physical reality: gardens often hold multiple species at once, a bird on the feeder often eats silently, and a microphone mapped with `*` may hear a different corner of the yard than the camera sees.

## Mathematical Formulation (Formula v1)

All scoring logic lives in a pure, deterministic module (`backend/app/services/audio/confidence_fusion.py`) with no database, network, or config I/O.

### 1. Inputs

For one visual capture and the visible BirdNET-Go calls inside the configured half-window $W$ (`audio_correlation_window_seconds`, default 300 s):

- Visual score $v = \text{clamp}(\text{score}, 0.0, 1.0)$.
- Visual identity: canonical `species_id`, normalized species aliases (`scientific_name`, `common_name`, `display_name`, `category_name`), and `is_unknown_visual`.
- `manual_tagged`: whether the owner confirmed or chose this species.
- Camera-to-sensor mapping value for `camera_name`, plus `suppressed_by_mapping` (count of calls in $[-W, +W]$ excluded by that mapping).
- Candidate calls $a_i$, each carrying raw confidence $c_i \in [0, 1]$, signed offset $\Delta t_i = t_{\text{audio}, i} - t_{\text{visual}}$ in seconds, `species_id`, `species`, `scientific_name`, `birdnet_id`, and source fields.

### 2. Species Matching (Canonical First)

An audio call $a_i$ matches the visual capture using the following priority:

1. If `is_unknown_visual` is true, no call can match (`match_basis = "none"`).
2. If both visual and audio carry a non-null catalogue `species_id`, they match if and only if `visual_species_id == audio_species_id` (`match_basis = "species_id"`). This links taxonomic renames such as `Corvus monedula` / `Coloeus monedula` and avoids accidental string collisions across distinct taxa.
3. Otherwise, compare normalized name aliases (`scientific_name`, `common_name`, `display_name`, `category_name` against `species` and `scientific_name`), yielding `match_basis = "species_name"` on overlap.

### 3. Temporal Proximity Weight

Temporal proximity uses a raised half-cosine (Hann) taper over the configured correlation window $W$:

$$w_{\text{time}}(\Delta t, W) = \begin{cases}
\dfrac{1 + \cos(\pi \cdot |\Delta t| / W)}{2} & \text{if } W > 0 \text{ and } |\Delta t| \le W \\
1.0 & \text{if } W = 0 \text{ and } \Delta t = 0 \\
0.0 & \text{otherwise}
\end{cases}$$

This curve is flat near $\Delta t = 0$ (small Frigate/BirdNET-Go clock offsets of 5 to 15 seconds keep above 99% weight), hits exactly 0.50 at $W / 2$, decays smoothly to 0.0 at $|\Delta t| = W$ with no boundary cliff, and introduces no extra tuning parameter beyond the user's configured window.

### 4. Sensor-Camera Link Quality and Effective Audio Support

Camera mappings fall into three link qualities:

| Mapping state | `sensor_link_quality` | Weight $q_{\text{link}}$ | Meaning |
|---|---|---|---|
| One or more explicit sensor IDs or names | `explicit` | `1.00` | Camera is tied to specific microphone(s) |
| Wildcard `*` | `wildcard` | `0.65` | Any microphone on the install can correlate, weaker spatial link |
| Unset or empty | `unmapped` | `0.00` | Camera has no linked microphone |

For each candidate call inside the window:

- Correlation quality: $q_i = w_{\text{time}}(\Delta t_i, W) \cdot q_{\text{link}} \in [0, 1]$
- Effective audio evidence: $e_i = c_i \cdot q_i \in [0, 1]$

Only the **single strongest correlated call** (maximizing $e_i$, tie-broken by smallest $|\Delta t_i|$, then highest $c_i$, then presence of `birdnet_id`) drives the score. Matching species take precedence over other species heard in the same window so a second bird singing in the garden does not erase genuine corroboration; non-matching species are still counted in `other_species_heard_count`.

### 5. Decision States and Bounded Score Update

States are evaluated in strict safety order:

1. **`owner_confirmed`** (`manual_tagged = True`): $f = v$, $\Delta = 0.0$. Owner decisions are never adjusted by audio. Correlated calls are still reported for context.
2. **`unknown_visual`** (`is_unknown_visual = True`): $f = v$, $\Delta = 0.0$. Audio cannot fabricate a visual identity or raise an unnamed capture's score.
3. **`unmapped_sensor`** (`sensor_link_quality = "unmapped"`): $f = v$, $\Delta = 0.0$. Unlinked cameras stay neutral while reporting `suppressed_by_mapping` if other microphones heard calls.
4. **`no_audio`** (no visible calls in window on linked sensors): $f = v$, $\Delta = 0.0$. Silence is neutral.
5. **`agreement`** (at least one matching call in window):
   - Visual trustworthiness gate blocks audio from rubber-stamping weak visual guesses:
     $$g(v) = \text{clamp}\!\left(\frac{v - v_{\text{floor}}}{v_{\text{full}} - v_{\text{floor}}},\; 0.0,\; 1.0\right), \quad v_{\text{floor}} = 0.35,\; v_{\text{full}} = 0.65$$
   - Remaining headroom toward the audio-boost ceiling $F_{\text{cap}} = 0.99$:
     $$\text{headroom}(v) = \max(0.0,\; F_{\text{cap}} - v)$$
   - Bounded boost with hard cap $\Delta_{\max} = 0.15$ and headroom factor $\alpha = 0.45$:
     $$\Delta_{\text{agree}}(v, e) = g(v) \cdot e \cdot \min\!\left(\Delta_{\max},\; \alpha \cdot \text{headroom}(v)\right)$$
     $$f = v + \Delta_{\text{agree}}(v, e)$$
6. **`disagreement`** (no matching call, and at least one different-species call in window):
   - Gentle, strictly bounded caution discount ($\beta_{\max} = 0.08$, $\beta = 0.20$) scaled by visual uncertainty $(1 - v)$ and tapering linearly to 0 below $v_{\text{floor}}$ so $f \ge 0$:
     $$\Delta_{\text{disagree}}(v, e) = -\min\!\left(\beta_{\max},\; \beta \cdot (1 - v)\right) \cdot e \cdot \min\!\left(1.0,\; \frac{v}{v_{\text{floor}}}\right)$$
     $$f = v + \Delta_{\text{disagree}}(v, e)$$

### 6. Proven Properties

- **Boundedness:** $f \in [0.0, 1.0]$ for all inputs. Under agreement, $0 \le f - v \le 0.15$ and $f \le \max(v, 0.99)$, so audio alone never claims 100% confidence. Under disagreement, $-0.08 \le f - v \le 0$.
- **Strict monotonicity in visual score $v$:** For any fixed audio evidence $e \in [0, 1]$ and fixed state, $\partial f / \partial v > 0$ on every sub-interval of $[0, 1]$:
  - Agreement: slope is $1$ on $[0, 0.35]$, $1 + 0.5 e$ on $(0.35, 0.65)$, $1$ on $[0.65, 0.6567]$, $1 - 0.45 e \ge 0.55$ on $(0.6567, 0.99)$, and $1$ on $[0.99, 1]$.
  - Disagreement: slope is $1 - (0.08 / 0.35) e \ge 0.771$ on $[0, 0.35]$, $1$ on $(0.35, 0.60]$, and $1 + 0.20 e \ge 1$ on $(0.60, 1]$.
- **Monotonicity in audio strength and proximity:** Stronger audio confidence, smaller $|\Delta t|$, and explicit sensor linking never decrease $f$ under agreement and never increase $f$ under disagreement.
- **Anti-rubber-stamp guard:** For $v \le 0.35$, $g(v) = 0$ so $\Delta_{\text{agree}} = 0.0$ regardless of audio score.
- **Multi-bird garden resilience:** At $v = 0.90$, a loud conflicting call at $\Delta t = 0\text{s}$ trims at most 2 percentage points (and under 1 percentage point at $v = 0.95$).

### 7. Reference Examples ($W = 300\text{ s}$)

| Case | Visual $v$ | Audio $c$ | $\Delta t$ | Link | State | $\Delta$ | Fused $f$ |
|---|---:|---:|---:|---|---|---:|---:|
| Weak blur + strong match | 0.20 | 0.98 | 0 s | explicit | `agreement` (`visual_floor`) | +0.000 | 0.200 |
| Borderline + strong close match | 0.55 | 0.90 | 10 s | explicit | `agreement` (`max_boost_cap`) | +0.090 | 0.640 |
| Solid + strong close match | 0.72 | 0.90 | 15 s | explicit | `agreement` (`headroom_cap`) | +0.109 | 0.829 |
| Solid + distant match | 0.72 | 0.90 | 150 s | explicit | `agreement` (`headroom_cap`) | +0.055 | 0.775 |
| Solid + wildcard mic | 0.72 | 0.90 | 15 s | wildcard | `agreement` (`headroom_cap`) | +0.071 | 0.791 |
| Very high visual + strong match | 0.95 | 0.99 | 0 s | explicit | `agreement` (`headroom_cap`) | +0.018 | 0.968 |
| Silence in window | 0.72 | none | n/a | explicit | `no_audio` | 0.000 | 0.720 |
| Unlinked camera | 0.72 | suppressed | n/a | unmapped | `unmapped_sensor` | 0.000 | 0.720 |
| Uncertain visual + close conflict | 0.50 | 0.95 | 0 s | explicit | `disagreement` | -0.076 | 0.424 |
| Clear photo + nearby other species | 0.90 | 0.95 | 0 s | explicit | `disagreement` | -0.019 | 0.881 |
| Owner-confirmed capture | 0.62 | 0.95 | 5 s | explicit | `owner_confirmed` | 0.000 | 0.620 |

## Dynamic Read Computation vs. Persisted Columns

Fusion is computed on read from the authoritative `detections` and `audio_detections` tables rather than adding duplicate fused columns to `detections`:

- BirdNET-Go messages frequently arrive after the visual ingest path finishes; dynamic evaluation includes late-arriving calls automatically.
- Hiding or restoring a call in Audio history, editing `camera_audio_mapping`, or changing `audio_correlation_window_seconds` takes effect immediately with no stale persisted numbers.
- Existing detection history receives explainable fusion retroactively without a backfill or schema migration risk.
- Guest privacy bounds (`public_access.show_audio`, `public_events_window`, `show_camera_names`) are enforced cleanly at read time without leaking hidden or out-of-window calls.

## API and UI Surface

### Backend

- `GET /api/audio/fusion/event/{event_id}` returns `AudioConfidenceFusionResponse` containing `agreement_state`, `visual_score`, `audio_score`, `fused_score`, `score_delta`, `manual_tagged`, `admission_policy`, `explanation_code`, `explanation`, `selected_call`, and `factors`.
- Shares the exact authentication, guest audio toggle (`require_public_audio`), guest event visibility (`public_event_visible`), guest time-window clamping (`public_events_window`), and camera/sensor redaction (`show_camera_names`) rules used by `GET /api/audio/context/event/{event_id}`.
- Releases the database connection before calling `localize_audio_detections` so no pool slot is held across external taxonomy lookups.
- `GET /api/audio/context/event/{event_id}` retains its established array body unchanged and adopts the same canonical-first `species_id` matching rule for `matches_visual`.

### Frontend

- `apps/ui/src/lib/api/audio.ts` adds `fetchEventAudioFusion(eventId, signal)` typed from the regenerated OpenAPI contract.
- `DetectionModal.svelte` fetches fusion alongside audio context whenever BirdNET-Go is enabled for the current viewer (`birdnetEnabled && !isManualObservation`), keeping raw visual `Species match` untouched at the top of the record.
- `RecordAudioEvidence.svelte` renders the explainable fusion summary: fused score, status chip (using semantic `ok` / `info` / `neutral` tones, never unprompted amber), plain-language localized explanation, and a compact breakdown of raw visual score, raw audio score, time offset, correlation quality, and sensor link state across all 9 locales (`apps/ui/src/lib/i18n/locales/*/audio.json`).

## Non-Goals and Policy Boundaries

- Naming and admission thresholds (`classification.threshold`, `classification.min_confidence`) and retention policies remain strictly visual-only. Existing `audio_confirmed` Frigate sublabel writes and opt-in `audio_confirmed_only` notification filters keep working unchanged and are not altered by `fused_score`.
- No automatic species replacement when audio disagrees with the camera.
- No changes to `GET /api/events` or `GET /api/visits` list payloads so list performance and golden presentation contracts remain untouched.
