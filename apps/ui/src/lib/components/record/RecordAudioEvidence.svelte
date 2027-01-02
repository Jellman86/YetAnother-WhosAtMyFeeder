<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { AudioConfidenceFusion, AudioContextDetection } from '../../api';
    import { withAuthParams } from '../../api/core';
    import { appApiPath } from '../../app/url-base';
    import Disclosure from '../ui/Disclosure.svelte';
    import StatusChip from '../ui/StatusChip.svelte';
    import type { Tone } from '../ui/tone';

    /**
     * What was heard around the visit: the explainable audio+visual score breakdown, the matching
     * call as a spectrogram that plays and seeks, and every call in the window behind one
     * disclosure. Raw visual and audio scores stay explicit beside the fused score so provenance is
     * never hidden. The parent remounts it for each record, so a playing clip never carries over.
     */
    type Props = {
        confirmed: boolean;
        nearbySummary: string;
        /** The call to show and play: the match, or the closest heard one. */
        entry: AudioContextDetection | null;
        calls: AudioContextDetection[];
        loading: boolean;
        loaded: boolean;
        error: string | null;
        /** Calls heard on a microphone this camera is not mapped to. */
        suppressed: number;
        /** Explainable audio+visual confidence fusion breakdown for this capture. */
        fusion?: AudioConfidenceFusion | null;
        fusionLoading?: boolean;
        fusionError?: string | null;
        /** Whether the current viewer has owner privileges (controls Settings guidance). */
        isOwner?: boolean;
    };

    let {
        confirmed,
        nearbySummary,
        entry,
        calls,
        loading,
        loaded,
        error,
        suppressed,
        fusion = null,
        fusionLoading = false,
        fusionError = null,
        isOwner = true
    }: Props = $props();

    const fusionHeadingId = $props.id();

    // The spectrogram picture and the clip cannot send auth headers, so the token rides as a query
    // parameter, as Frigate media URLs do.
    const spectrogramUrl = $derived(entry?.birdnet_id != null ? withAuthParams(`${appApiPath(`/audio/spectrogram/${entry.birdnet_id}`)}?width=600`) : null);
    const clipUrl = $derived(entry?.birdnet_id != null ? withAuthParams(appApiPath(`/audio/clip/${entry.birdnet_id}`)) : null);

    /** The picture that failed, so its box keeps the quiet placeholder until another call is shown. */
    let failedSpectrogramUrl = $state<string | null>(null);
    let currentTime = $state(0);
    let duration = $state(0);
    let paused = $state(true);
    let audioElement = $state<HTMLAudioElement | null>(null);
    const progress = $derived(duration > 0 ? Math.min(100, Math.max(0, (currentTime / duration) * 100)) : 0);

    function clipTime(seconds: number): string {
        if (!isFinite(seconds) || seconds < 0) return '0:00';
        const total = Math.floor(seconds);
        return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
    }

    function offsetLabel(offsetSeconds: number): string {
        if (offsetSeconds === 0) return '0s';
        const abs = Math.abs(offsetSeconds);
        const minutes = Math.floor(abs / 60);
        return `${offsetSeconds > 0 ? '+' : '-'}${minutes > 0 ? `${minutes}m` : `${abs % 60}s`}`;
    }

    function percentLabel(score: number): string {
        return `${Math.round(score * 100)}%`;
    }

    function deltaLabel(currentFusion: AudioConfidenceFusion): string | null {
        const absDelta = Math.abs(currentFusion.score_delta);
        const sign = currentFusion.score_delta > 0 ? '+' : '-';
        if (absDelta >= 0.005) {
            return `${sign}${Math.round(absDelta * 100)}%`;
        }
        const roundedFused = Math.round(currentFusion.fused_score * 100);
        const roundedVisual = Math.round(currentFusion.visual_score * 100);
        if (absDelta > 0 && roundedFused !== roundedVisual) {
            const pct = absDelta * 100;
            return pct < 0.05 ? `${sign}<0.1%` : `${sign}${pct.toFixed(1)}%`;
        }
        return null;
    }

    function deltaPoints(delta: number): number {
        return Math.max(1, Math.round(Math.abs(delta) * 100));
    }

    function subpointDeltaText(delta: number): string {
        const pct = Math.abs(delta) * 100;
        return pct < 0.05 ? '<0.1%' : `${pct.toFixed(1)}%`;
    }

    function formatOffsetPhrase(offsetSeconds: number | null | undefined): string {
        if (offsetSeconds == null || offsetSeconds === 0) {
            return $_('audio.fusion.offset_same_moment', { default: 'at the same moment' });
        }
        const abs = Math.abs(offsetSeconds);
        if (abs < 60) {
            return $_('audio.fusion.offset_seconds', {
                values: { seconds: abs },
                default: '{seconds}\u00a0s away'
            });
        }
        const minutes = Math.floor(abs / 60);
        const seconds = abs % 60;
        if (seconds === 0) {
            return $_('audio.fusion.offset_minutes', {
                values: { minutes },
                default: '{minutes}\u00a0min away'
            });
        }
        return $_('audio.fusion.offset_minutes_seconds', {
            values: { minutes, seconds },
            default: '{minutes}\u00a0min {seconds}\u00a0s away'
        });
    }

    const fusionTone = $derived.by((): Tone => {
        if (!fusion) return 'neutral';
        switch (fusion.agreement_state) {
            case 'agreement':
            case 'owner_confirmed':
                return 'ok';
            case 'disagreement':
                return 'info';
            default:
                return 'neutral';
        }
    });

    const fusionStateLabel = $derived.by((): string => {
        if (!fusion) return '';
        if (fusion.explanation_code === 'no_audio_other_sensors') {
            return $_('audio.fusion.state_other_sensors', { default: 'Other microphone' });
        }
        switch (fusion.agreement_state) {
            case 'agreement':
                return $_('audio.fusion.state_agreement', { default: 'Supported by audio' });
            case 'disagreement':
                return $_('audio.fusion.state_disagreement', { default: 'Other species heard' });
            case 'no_audio':
                return $_('audio.fusion.state_no_audio', { default: 'No calls heard' });
            case 'unmapped_sensor':
                return $_('audio.fusion.state_unmapped_sensor', { default: 'No linked microphone' });
            case 'unknown_visual':
                return $_('audio.fusion.state_unknown_visual', { default: 'Visual species unknown' });
            case 'owner_confirmed':
                return $_('audio.fusion.state_owner_confirmed', { default: 'Owner confirmed' });
        }
    });

    const fusionSensorLinkLabel = $derived.by((): string => {
        if (!fusion) return '';
        switch (fusion.factors.sensor_link_quality) {
            case 'explicit':
                return $_('audio.fusion.link_explicit', { default: 'Linked microphone' });
            case 'wildcard':
                return $_('audio.fusion.link_wildcard', { default: 'Any microphone (*)' });
            case 'unmapped':
                return $_('audio.fusion.link_unmapped', { default: 'Not linked' });
        }
    });

    const fusionExplanation = $derived.by((): string => {
        if (!fusion) return '';
        const species = fusion.selected_call?.species ?? '';
        const offset = formatOffsetPhrase(fusion.factors.time_delta_seconds);
        const delta = deltaPoints(fusion.score_delta);
        switch (fusion.explanation_code) {
            case 'owner_confirmed':
                return $_('audio.fusion.explain_owner_confirmed', {
                    default: 'The owner confirmed this species, so audio does not change the model score.'
                });
            case 'owner_confirmed_with_match':
                return $_('audio.fusion.explain_owner_confirmed_with_match', {
                    values: { species, offset },
                    default: 'The owner confirmed this species, so the visual score stays unchanged. A matching {species} call was heard {offset}.'
                });
            case 'owner_confirmed_with_other':
                return $_('audio.fusion.explain_owner_confirmed_with_other', {
                    values: { species, offset },
                    default: 'The owner confirmed this species, so the visual score stays unchanged. Nearby audio heard {species} {offset}.'
                });
            case 'unknown_visual':
                return $_('audio.fusion.explain_unknown_visual', {
                    default: 'The camera could not name this bird, so audio cannot confirm or change the score.'
                });
            case 'unknown_visual_with_audio':
                return $_('audio.fusion.explain_unknown_visual_with_audio', {
                    values: { species },
                    default: 'The camera could not name this bird, so nearby {species} audio is shown as context only and does not raise the score.'
                });
            case 'unmapped_sensor':
                return $_('audio.fusion.explain_unmapped_sensor', {
                    default: 'No microphone is linked to this camera, so the visual score stays unchanged.'
                });
            case 'unmapped_sensor_with_suppressed':
                return $_('audio.fusion.explain_unmapped_sensor_with_suppressed', {
                    default: 'No microphone is linked to this camera, so the visual score stays unchanged. Nearby calls were heard on unlinked microphones.'
                });
            case 'no_audio':
                return $_('audio.fusion.explain_no_audio', {
                    default: 'No calls were heard inside the correlation window. Silence is neutral, so the visual score stays unchanged.'
                });
            case 'no_audio_other_sensors':
                return $_('audio.fusion.explain_no_audio_other_sensors', {
                    default: 'No calls were heard on this camera’s linked microphone inside the correlation window. Nearby calls were heard only on other microphones, so the visual score stays unchanged.'
                });
            case 'agreement_boosted':
                if (Math.abs(fusion.score_delta) >= 0.005) {
                    return $_('audio.fusion.explain_agreement_boosted', {
                        values: { species, offset, delta },
                        default: 'A matching {species} call heard {offset} supports the visual score, adding {delta, plural, one {# percentage point} other {# percentage points}} within the cap.'
                    });
                }
                if (deltaLabel(fusion) !== null && fusion.score_delta > 0) {
                    return $_('audio.fusion.explain_agreement_boosted_small', {
                        values: { species, offset, delta: subpointDeltaText(fusion.score_delta) },
                        default: 'A matching {species} call heard {offset} supports the visual score, adding {delta} within the cap.'
                    });
                }
                return $_('audio.fusion.explain_agreement_edge_of_window', {
                    values: { species, offset },
                    default: 'A matching {species} call was heard {offset}, too far in time or too weak to raise the visual score.'
                });
            case 'agreement_visual_floor':
                return $_('audio.fusion.explain_agreement_visual_floor', {
                    values: { species, offset },
                    default: 'A matching {species} call was heard {offset}, but the visual score is too low for audio to raise it.'
                });
            case 'agreement_edge_of_window':
                if (deltaLabel(fusion) !== null && fusion.score_delta > 0) {
                    return $_('audio.fusion.explain_agreement_boosted_small', {
                        values: { species, offset, delta: subpointDeltaText(fusion.score_delta) },
                        default: 'A matching {species} call heard {offset} supports the visual score, adding {delta} within the cap.'
                    });
                }
                return $_('audio.fusion.explain_agreement_edge_of_window', {
                    values: { species, offset },
                    default: 'A matching {species} call was heard {offset}, too far in time or too weak to raise the visual score.'
                });
            case 'agreement_at_ceiling':
                return $_('audio.fusion.explain_agreement_at_ceiling', {
                    values: { species, offset },
                    default: 'A matching {species} call heard {offset} supports this visit. The visual score is already near or at the upper cap.'
                });
            case 'disagreement_discounted':
                if (Math.abs(fusion.score_delta) >= 0.005) {
                    return $_('audio.fusion.explain_disagreement_discounted', {
                        values: { species, offset, delta },
                        default: 'Nearby audio heard {species} {offset} rather than this species. The visual species stays unchanged with a small caution adjustment of {delta, plural, one {# point} other {# points}}.'
                    });
                }
                if (deltaLabel(fusion) !== null && fusion.score_delta < 0) {
                    return $_('audio.fusion.explain_disagreement_discounted_small', {
                        values: { species, offset, delta: subpointDeltaText(fusion.score_delta) },
                        default: 'Nearby audio heard {species} {offset} rather than this species. The visual species stays unchanged with a small caution adjustment of {delta}.'
                    });
                }
                return $_('audio.fusion.explain_disagreement_neutral', {
                    values: { species, offset },
                    default: 'Nearby audio heard {species} {offset} rather than this species, too far in time or at a score limit to change the score. The visual species stays unchanged.'
                });
            case 'disagreement_neutral':
                if (deltaLabel(fusion) !== null && fusion.score_delta < 0) {
                    return $_('audio.fusion.explain_disagreement_discounted_small', {
                        values: { species, offset, delta: subpointDeltaText(fusion.score_delta) },
                        default: 'Nearby audio heard {species} {offset} rather than this species. The visual species stays unchanged with a small caution adjustment of {delta}.'
                    });
                }
                return $_('audio.fusion.explain_disagreement_neutral', {
                    values: { species, offset },
                    default: 'Nearby audio heard {species} {offset} rather than this species, too far in time or at a score limit to change the score. The visual species stays unchanged.'
                });
        }
    });

    const fusionDeltaText = $derived(fusion ? deltaLabel(fusion) : null);

    function togglePlayback(): void {
        if (!audioElement) return;
        if (audioElement.paused) audioElement.play().catch(() => {});
        else audioElement.pause();
    }

    function seekFromSpectrogram(event: MouseEvent): void {
        if (!audioElement || !audioElement.duration || !isFinite(audioElement.duration)) return;
        const picture = (event.currentTarget as HTMLElement).querySelector('img');
        const rect = picture?.getBoundingClientRect();
        if (!rect || rect.width <= 0) return;
        audioElement.currentTime = (Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))) * audioElement.duration;
        if (audioElement.paused) audioElement.play().catch(() => {});
    }
</script>

<section data-detection-audio-section class="space-y-3 border-t border-line pt-5">
    <div class="min-w-0">
        <h3 class="text-xs font-semibold text-muted">
            {confirmed ? $_('detection.audio_match_evidence', { default: 'The matching call' }) : $_('detection.audio_context')}
        </h3>
        {#if !confirmed}
            {#if nearbySummary}
                <p class="text-sm font-bold text-ink wrap-break-word">
                    {$_('detection.audio_nearby', { values: { species: nearbySummary }, default: 'Nearby audio: {species}' })}
                </p>
            {:else if loading}
                <p class="text-xs text-muted" role="status">
                    {$_('detection.audio_context_loading', { default: 'Loading audio context…' })}
                </p>
            {:else if error || !loaded}
                <p class="text-xs text-muted">
                    {$_('common.unavailable', { default: 'Unavailable' })}
                </p>
            {:else if suppressed > 0}
                <p class="text-sm font-bold text-ink wrap-break-word">
                    {$_('audio.fusion.nearby_other_microphones', { default: 'Calls heard only on other microphones' })}
                </p>
            {:else}
                <p class="text-sm font-bold text-ink wrap-break-word">
                    {$_('detection.audio_no_match_desc', { default: 'No nearby BirdNET species in the matching window' })}
                </p>
            {/if}
        {/if}
    </div>

    {#if fusion}
        <div
            data-record-audio-fusion
            data-fusion-state={fusion.agreement_state}
            role="group"
            aria-labelledby={fusionHeadingId}
            class="space-y-2.5 rounded-xl border border-line-soft bg-surface-raised p-3"
        >
            <div class="flex flex-wrap items-center justify-between gap-2">
                <h4 id={fusionHeadingId} class="text-xs font-semibold text-muted">
                    {$_('audio.fusion.heading', { default: 'Audio and visual score' })}
                </h4>
                <StatusChip tone={fusionTone} label={fusionStateLabel} />
            </div>

            <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                <span class="text-base font-bold tabular-nums text-strong" data-record-audio-fusion-score>
                    {percentLabel(fusion.fused_score)}
                </span>
                <span
                    class="text-xs font-semibold tabular-nums {fusionDeltaText && fusion.score_delta > 0 ? 'text-status-ok' : 'text-muted'}"
                    data-record-audio-fusion-delta
                >
                    {fusionDeltaText ?? $_('audio.fusion.unchanged', { default: 'Unchanged' })}
                </span>
            </div>

            <p class="text-xs leading-relaxed text-ink" data-record-audio-fusion-explanation>
                {fusionExplanation}
            </p>

            <dl class="divide-y divide-line-soft border-y border-line-soft text-xs" data-record-audio-fusion-factors>
                <div class="flex items-baseline justify-between gap-3 py-1.5">
                    <dt class="text-muted">{$_('audio.fusion.factor_visual', { default: 'Visual score' })}</dt>
                    <dd class="font-semibold tabular-nums text-strong">{percentLabel(fusion.visual_score)}</dd>
                </div>
                <div class="flex items-baseline justify-between gap-3 py-1.5">
                    <dt class="text-muted">{$_('audio.fusion.factor_audio', { default: 'Audio score' })}</dt>
                    <dd class="min-w-0 text-right font-semibold tabular-nums text-strong wrap-break-word">
                        {#if fusion.audio_score != null}
                            {percentLabel(fusion.audio_score)}{#if fusion.selected_call?.species}{` · ${fusion.selected_call.species}`}{/if}
                        {:else}
                            <span class="font-normal text-muted">{$_('audio.fusion.none', { default: 'None' })}</span>
                        {/if}
                    </dd>
                </div>
                {#if fusion.factors.time_delta_seconds != null}
                    <div class="flex items-baseline justify-between gap-3 py-1.5">
                        <dt class="text-muted">{$_('audio.fusion.factor_time_offset', { default: 'Call timing' })}</dt>
                        <dd class="font-semibold tabular-nums text-strong">
                            {offsetLabel(fusion.factors.time_delta_seconds)}{` · ${percentLabel(fusion.factors.temporal_weight)}`}
                        </dd>
                    </div>
                {/if}
                <div class="flex items-baseline justify-between gap-3 py-1.5">
                    <dt class="text-muted">{$_('audio.fusion.factor_correlation', { default: 'Correlation quality' })}</dt>
                    <dd class="min-w-0 text-right font-semibold tabular-nums text-strong wrap-break-word">
                        {percentLabel(fusion.factors.correlation_quality)}{` · ${fusionSensorLinkLabel}`}
                    </dd>
                </div>
            </dl>

            {#if fusion.agreement_state === 'agreement' && (fusion.factors.other_species_heard_count ?? 0) > 0}
                <p class="text-xs text-muted">
                    {$_('audio.fusion.other_species_heard', {
                        values: { count: fusion.factors.other_species_heard_count ?? 0 },
                        default: '{count, plural, one {# other species also heard nearby} other {# other species also heard nearby}}'
                    })}
                </p>
            {/if}

            <p class="text-xs text-muted">
                {$_('audio.fusion.policy_note', {
                    default: 'Naming and admission still use the visual score alone.'
                })}
            </p>
        </div>
    {:else if fusionLoading}
        <p class="text-xs text-muted" role="status" data-record-audio-fusion-loading>
            {$_('audio.fusion.loading', { default: 'Checking audio and visual evidence…' })}
        </p>
    {:else if fusionError}
        <p class="text-xs text-muted" data-record-audio-fusion-error>
            {$_('audio.fusion.unavailable', {
                default: 'Combined score could not be read from YA-WAMF. The visual score above still stands.'
            })}
        </p>
    {/if}

    {#if spectrogramUrl}
        <figure class="group/spec overflow-hidden rounded-xl border border-line-soft bg-media-raised">
            <!-- One fixed box whether the picture arrives or not: time runs across the width, as in the
                 call player, so a failed picture never collapses the row or spills its alt text. -->
            <div class="relative h-32 sm:h-40" data-record-spectrogram>
                <button
                    type="button"
                    class="relative m-0 block h-full w-full border-0 bg-transparent p-0 {clipUrl ? 'cursor-crosshair' : 'cursor-default'}"
                    onclick={clipUrl ? seekFromSpectrogram : undefined}
                    disabled={!clipUrl}
                    aria-label={$_('detection.audio_seek_spectrogram_aria', { default: 'Click to seek the audio clip' })}
                >
                    {#if failedSpectrogramUrl !== spectrogramUrl}
                        <img
                            src={spectrogramUrl}
                            alt={$_('detection.audio_spectrogram_alt', { default: 'BirdNET-Go spectrogram of the matching call' })}
                            loading="lazy"
                            class="pointer-events-none absolute inset-0 block h-full w-full select-none object-fill"
                            onerror={() => { failedSpectrogramUrl = spectrogramUrl; }}
                        />
                    {/if}
                    {#if clipUrl && duration > 0}
                        <!-- A short trail behind the playhead, so the eye follows it. -->
                        <div
                            class="playhead pointer-events-none absolute top-0 bottom-0 w-12 max-w-1/6 bg-linear-to-r from-transparent to-on-media/30"
                            style="left: calc({progress}% - 3rem);"
                            aria-hidden="true"
                        ></div>
                        <div class="playhead pointer-events-none absolute top-0 bottom-0 w-px bg-on-media" style="left: {progress}%" aria-hidden="true"></div>
                    {/if}
                    {#if clipUrl}
                        <!-- Dimmed while paused, so the play button reads as the thing to press. -->
                        <div class="pointer-events-none absolute inset-0 transition-opacity duration-200 {paused ? 'bg-media/30 opacity-100 group-hover/spec:opacity-60' : 'opacity-0'}" aria-hidden="true"></div>
                    {/if}
                </button>
                {#if failedSpectrogramUrl === spectrogramUrl}
                    <p class="pointer-events-none absolute inset-x-0 bottom-0 px-3 py-2 text-xs text-on-media/80" data-record-spectrogram-unavailable>
                        {$_('detection.audio_spectrogram_unavailable', { default: 'No spectrogram for this call. It can still be played.' })}
                    </p>
                {/if}
                {#if clipUrl}
                    <!-- A sibling of the seek button, not inside it, so there is no button in a button. -->
                    <button
                        type="button"
                        onclick={(event) => { event.stopPropagation(); togglePlayback(); }}
                        class="absolute top-1/2 left-1/2 flex h-12 w-12 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border border-on-media/25 bg-media-raised/80 text-on-media shadow-lg transition-opacity duration-150 hover:bg-media-raised focus-ring {paused ? 'opacity-95' : 'opacity-0 group-hover/spec:opacity-90 focus-visible:opacity-100'}"
                        aria-label={paused ? $_('detection.audio_play', { default: 'Play audio clip' }) : $_('detection.audio_pause', { default: 'Pause audio clip' })}
                    >
                        {#if paused}
                            <svg class="ml-0.5 h-5 w-5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z" /></svg>
                        {:else}
                            <svg class="h-5 w-5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 4h4v16H6zM14 4h4v16h-4z" /></svg>
                        {/if}
                    </button>
                    {#if duration > 0}
                        <div class="pointer-events-none absolute right-2 bottom-1.5 rounded-md bg-media-raised/90 px-1.5 py-0.5 text-xs font-semibold tabular-nums text-on-media">
                            {clipTime(currentTime)} / {clipTime(duration)}
                        </div>
                    {/if}
                {/if}
            </div>
            {#if clipUrl}
                <!-- Drives the playhead, trail and time; the buttons above are its controls. -->
                <audio
                    bind:this={audioElement}
                    bind:currentTime
                    bind:duration
                    bind:paused
                    preload="metadata"
                    src={clipUrl}
                    class="hidden"
                    aria-label={$_('detection.audio_clip_aria', { default: 'BirdNET-Go audio clip of the matching call' })}
                ></audio>
            {/if}
            {#if entry}
                <figcaption class="flex flex-wrap items-center justify-between gap-x-3 bg-media-raised px-3 py-1.5 text-xs font-semibold text-on-media">
                    <span class="wrap-break-word">{entry.species}</span>
                    <span class="flex shrink-0 items-center gap-2 tabular-nums">
                        <span>{(entry.confidence * 100).toFixed(0)}%</span>
                        <span class="text-on-media/80">{offsetLabel(entry.offset_seconds)}</span>
                    </span>
                </figcaption>
            {/if}
        </figure>
    {:else if confirmed && loaded && calls.length > 0}
        <p class="text-xs text-muted">
            {$_('detection.audio_spectrogram_unavailable', { default: 'No spectrogram for this call. It can still be played.' })}
        </p>
    {/if}

    <Disclosure label={$_('detection.audio_context_all', { default: 'All calls heard around this visit' })} data-detection-audio-calls>
        {#if loading}
            <p class="text-xs text-muted" role="status">{$_('detection.audio_context_loading')}</p>
        {:else if error}
            <p class="text-xs font-semibold text-status-fail">{error}</p>
        {:else if calls.length === 0 && suppressed > 0}
            <p class="text-xs text-muted">
                {isOwner
                    ? $_('detection.audio_context_suppressed', {
                        values: { count: suppressed },
                        default: 'Nearby audio was heard, but on a microphone this camera is not mapped to. Change the sensor mapping in Settings to include it.'
                    })
                    : fusion?.factors.sensor_link_quality === 'unmapped'
                        ? $_('audio.fusion.explain_unmapped_sensor_with_suppressed', {
                            default: 'No microphone is linked to this camera, so the visual score stays unchanged. Nearby calls were heard on unlinked microphones.'
                        })
                        : $_('audio.fusion.guest_suppressed_other_sensors', {
                            default: 'Nearby calls were heard only on other microphones not linked to this camera.'
                        })}
            </p>
        {:else if calls.length === 0}
            <p class="text-xs text-muted">{$_('detection.audio_context_empty')}</p>
        {:else}
            <ul class="divide-y divide-line-soft border-y border-line-soft">
                {#each calls as call, index (call.birdnet_id ?? index)}
                    <li class="flex items-center justify-between gap-3 py-2 text-xs">
                        <div class="min-w-0">
                            <p class="font-semibold text-ink wrap-break-word">{call.species}</p>
                            <p class="text-muted tabular-nums">
                                {(call.confidence * 100).toFixed(0)}%{#if call.sensor_id}{` · ${call.sensor_id}`}{/if}
                            </p>
                        </div>
                        <span class="shrink-0 font-semibold tabular-nums text-muted">{offsetLabel(call.offset_seconds)}</span>
                    </li>
                {/each}
            </ul>
        {/if}
    </Disclosure>
</section>

<style>
    /* The playhead and its trail glide between time updates, and jump where motion is reduced. */
    .playhead {
        transition: left 75ms linear;
    }
    @media (prefers-reduced-motion: reduce) {
        .playhead {
            transition: none;
        }
    }
</style>
