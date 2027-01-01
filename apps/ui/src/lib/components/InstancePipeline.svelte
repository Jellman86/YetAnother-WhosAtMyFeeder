<script lang="ts">
    import { onMount } from 'svelte';
    import { readCameraStatuses, readClassifierStatus } from '../api';
    import type { CameraStatusResponse, ClassifierStatus } from '../api';
    import { fetchSystemDebug, type SystemDebugResponse } from '../api/system';
    import { detectionsStore } from '../stores/detections.svelte';
    import { settingsStore } from '../stores/settings.svelte';
    import { authStore } from '../stores/auth.svelte';
    import { systemStatusStore, verdictFor } from '../stores/system_status.svelte';
    import { serviceConnectionsStore } from '../stores/service_connections.svelte';
    import { getErrorMessage, isTransientRequestError } from '../utils/error-handling';
    import { logger } from '../utils/logger';
    import { describeRuntime } from '../utils/instance-facts';
    import { pipelineClassifierStep } from '../utils/pipeline-classifier-state';
    import { identificationModelLabel } from '../settings/identification-models';
    import { readinessLabel, reportedModelId } from '../settings/model-readiness';
    import { modelActivityStore } from '../stores/model_activity.svelte';
    import { _ } from 'svelte-i18n';

    /**
     * The pipeline every install has, annotated with what this one is actually doing.
     * A step whose status cannot be read says so; it never claims to be healthy.
     */

    type Tone = 'ok' | 'off' | 'unknown';

    const translate = (key: string, options?: { default?: string; values?: Record<string, string | number> }): string => $_(key, options);

    interface Step {
        key: string;
        detail: string;
        state: string | null;
        tone: Tone;
        /** A muted second line under the detail, such as the runtime a model runs on. */
        note?: string | null;
        /** A second reading beside the state, such as inference health; never part of the state. */
        health?: string | null;
    }

    let cameraStatus = $state<CameraStatusResponse | null>(null);
    let cameraFailed = $state(false);
    let classifier = $state<ClassifierStatus | null>(null);
    let classifierFailed = $state(false);
    let dbStatus = $state<SystemDebugResponse['db'] | null>(null);
    let dbFailed = $state(false);
    let cameraRequested = false;
    let dbRequested = false;

    // Camera status is an owner reading: guests would only collect a 403, so the
    // request waits for owner access instead of firing and failing on every visit.
    $effect(() => {
        if (!authStore.hasOwnerAccess || cameraRequested) return;
        cameraRequested = true;
        const controller = new AbortController();

        void (async () => {
            try {
                cameraStatus = await readCameraStatuses(controller.signal);
            } catch (error) {
                if (controller.signal.aborted) return;
                cameraFailed = true;
                if (isTransientRequestError(error)) {
                    logger.warn('Camera status unavailable', { message: getErrorMessage(error) });
                } else {
                    logger.error('Failed to fetch camera status', error);
                }
            }
        })();

        return () => controller.abort();
    });

    // The database probe is owner-only too: guests see Owner only without triggering a 403.
    $effect(() => {
        if (!authStore.hasOwnerAccess || dbRequested) return;
        dbRequested = true;
        const controller = new AbortController();

        void (async () => {
            try {
                const info = await fetchSystemDebug(controller.signal);
                if (controller.signal.aborted) return;
                dbStatus = info.db ?? null;
                if (!info.db) dbFailed = true;
            } catch (error) {
                if (controller.signal.aborted) return;
                dbFailed = true;
                if (isTransientRequestError(error)) {
                    logger.warn('Database probe unavailable', { message: getErrorMessage(error) });
                } else {
                    logger.error('Failed to fetch database probe', error);
                }
            }
        })();

        return () => controller.abort();
    });

    onMount(() => {
        const controller = new AbortController();

        const readClassifier = async (): Promise<void> => {
            try {
                classifier = await readClassifierStatus();
                classifierFailed = false;
            } catch (error) {
                if (controller.signal.aborted) return;
                classifierFailed = true;
                if (isTransientRequestError(error)) {
                    logger.warn('Classifier status unavailable', { message: getErrorMessage(error) });
                } else {
                    logger.error('Failed to fetch classifier status', error);
                }
            }
        };
        void readClassifier();
        // Work on the model is the server's to report, and only an owner may read it. When a
        // download or check ends, the model's own report is read again.
        const stopWatching = isGuestView ? null : modelActivityStore.watch(() => void readClassifier());

        return () => {
            controller.abort();
            stopWatching?.();
        };
    });

    const unknown = $_('about.pipeline.unknown', { default: 'Unknown' });
    const noReading = $_('about.pipeline.no_reading', { default: 'no reading from here' });
    // Steps with no health endpoint to probe. Saying so beats an empty space that reads as a fault.
    const notChecked = $_('about.pipeline.not_checked', { default: 'Not checked' });
    // Readings the backend reserves for the owner. Guests see whose reading it is,
    // not an "unknown" that looks like a fault in a healthy install.
    const ownerOnly = $_('about.pipeline.owner_only', { default: 'Owner only' });
    const ownerOnlyDetail = $_('about.pipeline.owner_only_detail', {
        default: 'reading visible to the owner'
    });

    const isGuestView = $derived(authStore.statusLoaded && !authStore.hasOwnerAccess);

    const birdnetEnabled = $derived(
        settingsStore.settings?.birdnet_enabled ?? authStore.birdnetEnabled ?? false
    );

    const notificationsEnabled = $derived(
        Boolean(
            settingsStore.settings?.notifications_discord_enabled ||
                settingsStore.settings?.notifications_telegram_enabled ||
                settingsStore.settings?.notifications_pushover_enabled ||
                settingsStore.settings?.notifications_email_enabled
        )
    );

    const cameraSummary = $derived.by(() => {
        if (isGuestView) return { detail: ownerOnlyDetail, state: ownerOnly, tone: 'off' as Tone };
        if (cameraFailed) {
            // The camera list failing is not a reading; Frigate measured as not answering is.
            const frigateDown = serviceConnectionsStore.connections?.frigate.state === 'unreachable';
            return frigateDown
                ? { detail: noReading, state: $_('status.state_not_connected', { default: 'Not connected' }), tone: 'off' as Tone }
                : { detail: noReading, state: unknown, tone: 'unknown' as Tone };
        }
        if (!cameraStatus) return { detail: '…', state: null, tone: 'unknown' as Tone };
        const cameras = cameraStatus.cameras ?? [];
        const online = cameras.filter((camera) => camera.status === 'online').length;
        return {
            detail: $_('about.pipeline.cameras_count', {
                values: { online, total: cameras.length },
                default: '{online} of {total} cameras online'
            }),
            state:
                cameras.length > 0 && online === cameras.length
                    ? $_('status.state_connected', { default: 'Connected' })
                    : $_('about.pipeline.degraded', { default: 'Check' }),
            tone: (cameras.length > 0 && online === cameras.length ? 'ok' : 'off') as Tone
        };
    });

    const classifierSummary = $derived.by(() => {
        if (classifierFailed) return { detail: noReading, state: unknown, tone: 'unknown' as Tone };
        if (!classifier) return { detail: '…', state: null, tone: 'unknown' as Tone };
        // The model's names as the Models tab and Model evaluation give them. Its file id belongs in the issue report.
        const catalogueName = classifier.effective_model_name?.trim() || null;
        const modelId = reportedModelId(classifier);
        const modelName = modelId
            ? identificationModelLabel({ id: modelId, name: catalogueName }, translate)
            : catalogueName;
        const runtime = describeRuntime(classifier)?.runtime ?? null;
        // The model's state by the rule every other surface uses, with work this app started on it.
        const step = pipelineClassifierStep(classifier, modelActivityStore.phase(reportedModelId(classifier)));
        return {
            detail: modelName ?? runtime ?? noReading,
            note: modelName ? runtime : null,
            health: step.health === 'unhealthy'
                ? $_('about.pipeline.inference_unhealthy', { default: 'Recent photos could not be named' })
                : step.health === 'degraded'
                  ? $_('about.pipeline.inference_degraded', { default: 'Some recent photos could not be named' })
                  : null,
            state: readinessLabel(step.readiness, $_),
            tone: step.tone as Tone,
            readiness: step.readiness
        };
    });

    const audioListening = $derived(serviceConnectionsStore.connections?.mqtt.state === 'connected');
    const audioUnlinked = $derived(verdictFor(systemStatusStore.snapshot, 'audio')?.cause === 'hearing_unlinked');

    // The broker session as the server measured it; guests are not told, and an owner's
    // unread state stays "not checked" rather than borrowing a neighbour's green.
    const mqttSummary = $derived.by((): { state: string; tone: Tone } => {
        if (isGuestView) return { state: ownerOnly, tone: 'off' };
        const state = serviceConnectionsStore.connections?.mqtt.state;
        if (state === 'connected') return { state: $_('status.state_connected', { default: 'Connected' }), tone: 'ok' };
        if (state === 'disconnected' || state === 'not_configured' || state === 'stopped') {
            return { state: $_('status.state_not_connected', { default: 'Not connected' }), tone: 'off' };
        }
        return { state: notChecked, tone: 'unknown' };
    });

    const storeSummary = $derived.by((): { detail: string; state: string | null; tone: Tone } => {
        const detail = $_('about.pipeline.store_detail', { default: 'one file in your data folder' });
        if (isGuestView) return { detail, state: ownerOnly, tone: 'off' };
        if (dbFailed) return { detail, state: unknown, tone: 'unknown' };
        if (!dbStatus) return { detail, state: null, tone: 'unknown' };
        if (dbStatus.ok) {
            return { detail, state: $_('status.state_connected', { default: 'Connected' }), tone: 'ok' };
        }
        return { detail, state: $_('about.pipeline.degraded', { default: 'Check' }), tone: 'off' };
    });

    const steps = $derived<Step[]>([
        {
            key: 'frigate',
            detail: cameraSummary.detail,
            state: cameraSummary.state,
            tone: cameraSummary.tone
        },
        {
            key: 'mqtt',
            detail: $_('about.pipeline.mqtt_detail', { default: 'frigate/events' }),
            state: mqttSummary.state,
            tone: mqttSummary.tone
        },
        {
            key: 'classifier',
            detail: classifierSummary.detail,
            note: 'note' in classifierSummary ? classifierSummary.note : null,
            health: 'health' in classifierSummary ? classifierSummary.health : null,
            state: classifierSummary.state,
            tone: classifierSummary.tone
        },
        {
            key: 'audio',
            detail: $_('about.pipeline.audio_detail', { default: 'matches calls to visits' }),
            // The sidebar's own words for the same reading: on is only "Listening" while the broker is connected.
            state: !birdnetEnabled
                ? $_('status.state_off', { default: 'Off' })
                : !audioListening
                  ? $_('status.state_not_listening', { default: 'Not listening' })
                  : audioUnlinked
                    ? $_('status.state_no_camera_linked', { default: 'No camera linked' })
                    : $_('status.state_listening', { default: 'Listening' }),
            tone: (birdnetEnabled && audioListening && !audioUnlinked ? 'ok' : 'off') as Tone
        },
        {
            key: 'store',
            detail: storeSummary.detail,
            state: storeSummary.state,
            tone: storeSummary.tone
        },
        {
            key: 'notify',
            // Notification channels are only reported in owner settings; a guest
            // reading "off" would be a guess presented as a measurement.
            detail: isGuestView
                ? ownerOnlyDetail
                : notificationsEnabled
                  ? $_('about.pipeline.notify_on', { default: 'at least one channel configured' })
                  : $_('about.pipeline.notify_off', { default: 'nothing configured' }),
            state: isGuestView
                ? ownerOnly
                : notificationsEnabled
                  ? $_('status.state_on', { default: 'On' })
                  : $_('status.state_off', { default: 'Off' }),
            tone: (isGuestView ? 'off' : notificationsEnabled ? 'ok' : 'off') as Tone
        },
        {
            key: 'browser',
            detail: $_('about.pipeline.browser_detail', { default: 'updates as they happen' }),
            // "Live" is a claim about camera events; this step measures only the page's own stream.
            state: detectionsStore.connected
                ? $_('status.state_connected', { default: 'Connected' })
                : $_('status.state_not_connected', { default: 'Not connected' }),
            tone: (detectionsStore.connected ? 'ok' : 'off') as Tone
        }
    ]);

    function toneClass(tone: Tone): string {
        if (tone === 'ok') return 'text-status-ok';
        if (tone === 'off') return 'text-muted';
        return 'text-muted';
    }

    /** The dot beside the state word: filled when measured working, a ring otherwise. The word carries the meaning. */
    function toneDot(tone: Tone): string {
        return tone === 'ok' ? 'bg-status-ok' : 'border border-line-strong';
    }
</script>

<div class="@container space-y-4" data-about-pipeline>
    <ol class="grid grid-cols-1 gap-2 @lg:grid-cols-2 @2xl:grid-cols-4 @6xl:grid-cols-7">
        {#each steps as step, index (step.key)}
            <li
                class="pipeline-step relative overflow-hidden rounded-xl border border-line-soft p-3"
                style="--flow-index: {index}"
                data-pipeline-step={step.key}
            >
                <!-- The pulse sweeps each card in turn, so the eye is carried along the chain in the
                     direction the data actually moves. Decorative: the order is already in the DOM. -->
                <span class="pipeline-flow pointer-events-none absolute inset-0" aria-hidden="true"></span>
                {#if index > 0}
                    <span
                        class="pipeline-arrow absolute -left-2.5 top-1/2 hidden -translate-y-1/2 text-subtle @6xl:block"
                        aria-hidden="true"
                    >
                        <svg class="h-3 w-3" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6">
                            <path stroke-linecap="round" stroke-linejoin="round" d="m4 2 4 4-4 4" />
                        </svg>
                    </span>
                {/if}
                {#if step.state}
                    <!-- One card style for every step: the state is a dot and a word, never a border. -->
                    <span class="relative flex items-center gap-1.5 text-3xs font-bold wrap-anywhere {toneClass(step.tone)}">
                        <i class="h-1.5 w-1.5 shrink-0 rounded-full {toneDot(step.tone)}" aria-hidden="true"></i>
                        {step.state}
                    </span>
                {/if}
                <span class="relative mt-0.5 block text-sm font-semibold text-strong wrap-anywhere">
                    {$_(`about.pipeline.${step.key}`)}
                </span>
                <span class="relative mt-0.5 block text-2xs leading-snug text-muted wrap-anywhere">
                    {step.detail}
                </span>
                {#if step.note}
                    <span class="relative block text-2xs leading-snug text-muted wrap-anywhere" data-pipeline-note>{step.note}</span>
                {/if}
                {#if step.health}
                    <span class="relative block text-2xs font-medium leading-snug text-ink wrap-anywhere" data-pipeline-health>{step.health}</span>
                {/if}
            </li>
        {/each}
    </ol>

    <p class="text-2xs text-muted">
        {$_('about.pipeline.legend_note', { default: 'What leaves your network is listed below.' })}
    </p>

</div>

<style>
    /*
     * Svelte scopes @keyframes to the component, so a name referenced from a class that Tailwind
     * or an inline style also touches resolves to nothing. -global- keeps the animation findable.
     *
     * One cycle carries a single sweep across all seven steps and then rests, so the page is calm
     * when you are reading it and only moves when you glance back.
     */
    @keyframes -global-pipeline-flow {
        /*
         * Peak opacity is pinned to the frame where the sheen is centred on the card. Ramping it
         * earlier made the first card fade up while its gradient was still off the left edge, so
         * the sweep only became legible two cards in and looked like it began at the wrong step.
         */
        0% { opacity: 0; transform: translateX(-115%); }
        5% { opacity: 0.9; }
        13% { opacity: 1; transform: translateX(0%); }
        22% { opacity: 0; transform: translateX(115%); }
        100% { opacity: 0; transform: translateX(115%); }
    }

    /* The border blooms as the pulse passes, so plain-bordered steps register the flow as
       strongly as the brand-tinted local ones. */
    @keyframes -global-pipeline-edge {
        0%, 100% { box-shadow: 0 0 0 0 rgb(var(--brand-400) / 0); }
        13% { box-shadow: 0 0 0 1.5px rgb(var(--brand-400) / 0.5); }
        24% { box-shadow: 0 0 0 0 rgb(var(--brand-400) / 0); }
    }

    .pipeline-step {
        animation: pipeline-edge var(--flow-duration) ease-in-out infinite;
        animation-delay: calc(var(--flow-index, 0) * var(--flow-stagger));
    }

    @keyframes -global-pipeline-arrow {
        0%, 100% { opacity: 0.5; }
        13% { opacity: 1; }
    }

    [data-about-pipeline] {
        /* One clock for the sweep, the border bloom and the arrows, so they cannot drift apart. */
        --flow-duration: 9s;
        --flow-stagger: 0.62s;
    }

    .pipeline-flow {
        background: linear-gradient(
            90deg,
            transparent 0%,
            rgb(var(--brand-500) / 0.16) 45%,
            rgb(var(--brand-400) / 0.22) 55%,
            transparent 100%
        );
        opacity: 0;
        /* Delay per step is what makes the sweep read as direction rather than a blink. */
        animation: pipeline-flow var(--flow-duration) cubic-bezier(0.4, 0, 0.2, 1) infinite;
        animation-delay: calc(var(--flow-index, 0) * var(--flow-stagger));
        will-change: opacity, transform;
    }

    .pipeline-arrow {
        animation: pipeline-arrow var(--flow-duration) ease-in-out infinite;
        animation-delay: calc(var(--flow-index, 0) * var(--flow-stagger));
    }

    :global(.dark) .pipeline-flow {
        background: linear-gradient(
            90deg,
            transparent 0%,
            rgb(var(--brand-400) / 0.20) 45%,
            rgb(var(--brand-300) / 0.26) 55%,
            transparent 100%
        );
    }

    @media (prefers-reduced-motion: reduce) {
        .pipeline-flow { animation: none; opacity: 0; }
        .pipeline-step { animation: none; box-shadow: none; }
        .pipeline-arrow { animation: none; opacity: 1; }
    }
</style>
