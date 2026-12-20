<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchSupportSnapshot, type SupportSnapshot } from '../../api/diagnostics';
    import { downloadJson, timestampedJsonName } from '../../health/download-json';
    import {
        forgetLegacyBrowserDiagnostics,
        legacyDiagnosticsDocument,
        readLegacyBrowserDiagnostics,
        type LegacyBrowserDiagnostics
    } from '../../health/legacy-browser-diagnostics';
    import { confirmAction } from '../../stores/confirm_dialog.svelte';
    import { diagnosticJson } from '../../utils/capture-diagnostics-format';
    import { formatDateTime } from '../../utils/datetime';
    import { getErrorMessage } from '../../utils/error-handling';
    import { logger } from '../../utils/logger';
    import HighlightedJson from '../capture-diagnostics/HighlightedJson.svelte';
    import Disclosure from '../ui/Disclosure.svelte';
    import Panel from '../ui/Panel.svelte';
    import StateBlock from '../ui/StateBlock.svelte';

    /**
     * One JSON document for a support request, built by the server only when the owner asks. Health
     * never reads it on its own, so opening the page costs nothing extra.
     */
    const COPIED_NOTICE_MS = 2500;

    let snapshot = $state.raw<SupportSnapshot | null>(null);
    let generating = $state(false);
    let failed = $state(false);
    let copy = $state<'idle' | 'copied' | 'failed'>('idle');
    let legacy = $state.raw<LegacyBrowserDiagnostics | null>(null);
    let legacyRemoveFailed = $state(false);
    let controller: AbortController | null = null;
    let copyTimer: ReturnType<typeof setTimeout> | undefined;

    function browserStorage(): Storage | null {
        try {
            return window.localStorage;
        } catch {
            return null;
        }
    }

    onMount(() => {
        legacy = readLegacyBrowserDiagnostics(browserStorage());
        return () => {
            controller?.abort();
            clearTimeout(copyTimer);
        };
    });

    function generate(): void {
        if (generating) return;
        controller?.abort();
        const current = new AbortController();
        controller = current;
        generating = true;
        failed = false;
        copy = 'idle';
        fetchSupportSnapshot(current.signal)
            .then(
                (answer) => {
                    if (current.signal.aborted) return;
                    snapshot = answer;
                },
                (error: unknown) => {
                    if (current.signal.aborted) return;
                    logger.warn('support_snapshot_unread', { message: getErrorMessage(error) });
                    failed = true;
                }
            )
            .finally(() => {
                if (controller === current) {
                    controller = null;
                    generating = false;
                }
            });
    }

    async function copyJson(): Promise<void> {
        if (!snapshot) return;
        clearTimeout(copyTimer);
        try {
            await navigator.clipboard.writeText(diagnosticJson(snapshot));
            copy = 'copied';
            copyTimer = setTimeout(() => (copy = 'idle'), COPIED_NOTICE_MS);
        } catch (error) {
            // Browsers refuse the clipboard on a page without HTTPS; the file can still be downloaded.
            logger.warn('support_snapshot_copy_refused', { message: getErrorMessage(error) });
            copy = 'failed';
        }
    }

    function downloadSnapshot(): void {
        if (snapshot) downloadJson(snapshot, timestampedJsonName('yawamf-system-snapshot', snapshot.generated_at));
    }

    function downloadLegacy(): void {
        if (legacy) downloadJson(legacyDiagnosticsDocument(legacy), timestampedJsonName('yawamf-saved-diagnostics', new Date().toISOString()));
    }

    async function removeLegacy(): Promise<void> {
        const confirmed = await confirmAction({
            title: $_('health.legacy.confirm_title', { default: 'Remove saved diagnostics?' }),
            message: $_('health.legacy.confirm_message', { default: 'The diagnostics this browser saved before Health read them from the server are deleted. This cannot be undone, so download them first if you may need them.' }),
            confirmLabel: $_('health.legacy.confirm', { default: 'Remove saved diagnostics' }),
            tone: 'danger'
        });
        if (!confirmed) return;
        if (forgetLegacyBrowserDiagnostics(browserStorage())) {
            legacy = null;
            legacyRemoveFailed = false;
        } else {
            legacyRemoveFailed = true;
        }
    }

    function generatedLine(value: SupportSnapshot): string {
        const parsed = Date.parse(value.generated_at);
        return $_('health.snapshot.generated', {
            values: { at: Number.isFinite(parsed) ? formatDateTime(parsed) : value.generated_at, version: value.app_version },
            default: 'Generated at {at} by YA-WAMF {version}'
        });
    }
</script>

<Panel
    title={$_('health.snapshot.title', { default: 'System snapshot' })}
    description={$_('health.snapshot.description', { default: "Everything Health reads, in one JSON file to attach when you ask for help." })}
    data-health-snapshot
>
    <Disclosure class="mt-3" label={$_('health.snapshot.show', { default: 'Generate and view a snapshot' })} data-health-snapshot-disclosure>
        <p class="max-w-prose text-sm text-ink">{$_('health.snapshot.privacy', { default: 'Configured passwords and keys are removed by the server. It still names your cameras and your Frigate and MQTT addresses, so share it only with someone you trust.' })}</p>
        <div class="mt-3 flex flex-wrap items-center gap-2">
            <button type="button" class="btn btn-primary min-h-11 px-4 text-xs" onclick={generate} aria-disabled={generating} data-health-snapshot-generate>
                {generating ? $_('health.snapshot.generating', { default: 'Generating…' }) : $_('health.snapshot.generate', { default: 'Generate fresh snapshot' })}
            </button>
            {#if snapshot}
                <button type="button" class="btn btn-secondary min-h-11 px-4 text-xs" onclick={() => void copyJson()} data-health-snapshot-copy>
                    {copy === 'copied' ? $_('health.snapshot.copied', { default: 'Copied' }) : $_('health.snapshot.copy', { default: 'Copy JSON' })}
                </button>
                <button type="button" class="btn btn-secondary min-h-11 px-4 text-xs" onclick={downloadSnapshot} data-health-snapshot-download>
                    {$_('health.snapshot.download', { default: 'Download JSON' })}
                </button>
            {/if}
        </div>
        <p class={copy === 'failed' ? 'mt-2 text-sm font-semibold text-status-fail' : 'sr-only'} role="status" data-health-snapshot-copy-status>
            {#if copy === 'copied'}
                {$_('health.snapshot.copied', { default: 'Copied' })}
            {:else if copy === 'failed'}
                {$_('health.snapshot.copy_failed', { default: 'The browser did not allow copying. Download the file instead, or select the text below and copy it.' })}
            {/if}
        </p>

        {#if failed && !generating}
            <StateBlock
                class="mt-3"
                state={snapshot ? 'stale' : 'failed'}
                cause={$_('health.snapshot.failed', { default: 'The snapshot could not be generated. Check the connection, then try again.' })}
                action={{ label: $_('common.retry', { default: 'Retry' }), onclick: generate }}
                data-health-snapshot-failed
            />
        {/if}

        {#if snapshot}
            <p class="mt-3 text-xs tabular-nums text-ink" data-health-snapshot-generated>{generatedLine(snapshot)}</p>
            <!-- Scrolls inside the page rather than making it as long as the file; focusable so a keyboard can scroll it. -->
            <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
            <div
                class="focus-ring mt-2 max-h-96 overflow-auto rounded-xl border border-line-soft bg-surface-raised p-3"
                tabindex="0"
                role="region"
                aria-label={$_('health.snapshot.viewer_label', { default: 'Snapshot JSON' })}
                data-health-snapshot-json
            >
                <HighlightedJson value={snapshot} />
            </div>
        {:else if !failed && !generating}
            <p class="mt-3 text-sm text-ink" data-health-snapshot-empty>{$_('health.snapshot.not_generated', { default: 'No snapshot yet. Nothing is read until you generate one.' })}</p>
        {/if}
    </Disclosure>

    {#if legacy}
        <!-- Kept from before Health read its diagnostics from the server: offered, never added to. -->
        <div class="mt-4 border-t border-line-soft pt-3.5" data-health-legacy-diagnostics>
            <p class="max-w-prose text-sm text-ink">{$_('health.legacy.found', { default: 'This browser still holds diagnostics it saved before Health read them from the server. Nothing adds to them any more.' })}</p>
            <div class="mt-2 flex flex-wrap items-center gap-2">
                <button type="button" class="btn btn-secondary min-h-11 px-3 text-xs" onclick={downloadLegacy} data-health-legacy-download>
                    {$_('health.legacy.download', { default: 'Download saved diagnostics' })}
                </button>
                <button type="button" class="btn btn-ghost min-h-11 px-3 text-xs" onclick={() => void removeLegacy()} aria-describedby="health-legacy-remove-effect" data-health-legacy-remove>
                    {$_('health.legacy.remove', { default: 'Remove from this browser' })}
                </button>
                <span id="health-legacy-remove-effect" class="sr-only">{$_('health.legacy.remove_effect', { default: 'Deletes them from this browser. This cannot be undone.' })}</span>
            </div>
            {#if legacyRemoveFailed}
                <p class="mt-2 text-sm font-semibold text-status-fail" role="alert">{$_('health.legacy.remove_failed', { default: 'This browser did not allow removing them, so they are still saved. Reload the page and try again.' })}</p>
            {/if}
        </div>
    {/if}
</Panel>
