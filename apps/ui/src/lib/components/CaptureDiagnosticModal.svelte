<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchCaptureDiagnosticLog, type CaptureDiagnosticKind, type CaptureDiagnosticLog } from '../api/capture-diagnostics';
    import { diagnosticFailure, diagnosticJson, type DiagnosticFailure } from '../utils/capture-diagnostics-format';
    import { formatTime } from '../utils/datetime';
    import { lockDocumentScroll } from '../utils/document-scroll-lock';
    import { getErrorMessage } from '../utils/error-handling';
    import { trapFocus } from '../utils/focus-trap';
    import { logger } from '../utils/logger';
    import { registerModalHistory } from '../utils/modal-history';
    import { portal } from '../utils/portal';
    import CaptureDiagnosticEvidence from './capture-diagnostics/CaptureDiagnosticEvidence.svelte';
    import CaptureDiagnosticTimeline from './capture-diagnostics/CaptureDiagnosticTimeline.svelte';
    import HighlightedJson from './capture-diagnostics/HighlightedJson.svelte';
    import { failureWords, traceWords } from './capture-diagnostics/diagnostic-log-words';
    import DialogHeader from './ui/DialogHeader.svelte';
    import StateBlock from './ui/StateBlock.svelte';
    import StatusChip from './ui/StatusChip.svelte';

    /**
     * Everything the server knows about how one capture was handled, over the record it was opened
     * from: the steps in order, the whole log as JSON, and what each part of the system saved. It
     * reads the log once when it opens and again only when asked.
     */
    interface Props {
        kind: CaptureDiagnosticKind;
        captureId: string;
        onclose: () => void;
    }
    let { kind, captureId, onclose }: Props = $props();

    type View = 'timeline' | 'json' | 'evidence';
    const COPIED_NOTICE_MS = 2500;

    const id = $props.id();
    let dialog = $state<HTMLElement | null>(null);
    let tabList = $state<HTMLElement | null>(null);
    let view = $state<View>('timeline');
    let log = $state.raw<CaptureDiagnosticLog | null>(null);
    let reading = $state(false);
    let failure = $state<DiagnosticFailure | null>(null);
    let copy = $state<'idle' | 'copied' | 'failed'>('idle');
    let copyTimer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | null = null;

    const tabs = $derived<Array<{ id: View; label: string }>>([
        { id: 'timeline', label: $_('capture_diagnostics.view.timeline', { default: 'Timeline' }) },
        { id: 'json', label: $_('capture_diagnostics.view.json', { default: 'Formatted JSON' }) },
        { id: 'evidence', label: $_('capture_diagnostics.view.evidence', { default: 'Evidence' }) }
    ]);
    const trace = $derived(log ? traceWords(log.trace_source, $_) : null);

    async function read(): Promise<void> {
        controller?.abort();
        const current = new AbortController();
        controller = current;
        reading = true;
        try {
            const answer = await fetchCaptureDiagnosticLog(kind, captureId, current.signal);
            if (current.signal.aborted) return;
            log = answer;
            failure = null;
        } catch (error) {
            if (current.signal.aborted) return;
            logger.warn('capture_diagnostic_log_read_failed', { kind, message: getErrorMessage(error) });
            failure = diagnosticFailure(error);
        } finally {
            if (controller === current) reading = false;
        }
    }

    function refresh(): void {
        if (!reading) void read();
    }

    async function copyJson(): Promise<void> {
        if (!log) return;
        clearTimeout(copyTimer);
        try {
            await navigator.clipboard.writeText(diagnosticJson(log));
            copy = 'copied';
            copyTimer = setTimeout(() => (copy = 'idle'), COPIED_NOTICE_MS);
        } catch (error) {
            // Browsers refuse the clipboard on a page without HTTPS; the text can still be selected.
            logger.warn('capture_diagnostic_log_copy_refused', { message: getErrorMessage(error) });
            copy = 'failed';
        }
    }

    /** One tab stop for the set; the arrow keys, Home and End move the choice and the focus together. */
    function moveTab(event: KeyboardEvent): void {
        const at = tabs.findIndex((tab) => tab.id === view);
        const target = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: tabs.length - 1 }[event.key];
        if (target === undefined) return;
        event.preventDefault();
        const next = (target + tabs.length) % tabs.length;
        view = tabs[next].id;
        tabList?.querySelectorAll<HTMLElement>('[role="tab"]')[next]?.focus();
    }

    onMount(() => {
        const releaseHistory = registerModalHistory(() => onclose());
        const releaseScroll = lockDocumentScroll();
        void read();
        return () => {
            controller?.abort();
            clearTimeout(copyTimer);
            releaseHistory();
            releaseScroll();
        };
    });

    $effect(() => {
        if (dialog) return trapFocus(dialog);
    });
</script>

<!-- Its keys stop here: the record under it listens on the window for the arrow keys. Escape is taken by
     the button that opened the log, before anything else hears it. -->
<div
    use:portal
    class="fixed inset-0 z-50 flex items-center justify-center dialog-scrim p-0 sm:p-4"
    role="presentation"
    onclick={(event) => { if (event.target === event.currentTarget) onclose(); }}
    onkeydown={(event) => event.stopPropagation()}
>
    <div
        bind:this={dialog}
        class="dialog-surface flex h-full w-full max-w-4xl flex-col overflow-hidden rounded-none sm:max-h-sheet sm:rounded-2xl"
        role="dialog"
        aria-modal="true"
        aria-labelledby="capture-diagnostic-title"
        aria-busy={reading}
        tabindex="-1"
        data-capture-diagnostic-modal
    >
        <DialogHeader
            title={$_('capture_diagnostics.title', { default: 'Capture diagnostic log' })}
            titleId="capture-diagnostic-title"
            subtitle={[log?.summary.camera, captureId].filter(Boolean).join(' · ')}
            onClose={onclose}
            closeData={{ 'data-capture-diagnostic-close': true }}
        >
            {#snippet details()}
                {#if log && trace}
                    <div class="flex flex-wrap items-center gap-x-2 gap-y-1 pt-1 text-xs text-muted">
                        <StatusChip tone="neutral" label={trace.label} data-diagnostic-trace={log.trace_source} />
                        {#if trace.hint}<span>{trace.hint}</span>{/if}
                    </div>
                    {#if log.trace_truncated}
                        <p class="text-xs font-semibold text-ink" data-diagnostic-truncated>{$_('capture_diagnostics.truncated', { default: 'This log was shortened, so some steps or details are missing.' })}</p>
                    {/if}
                {/if}
            {/snippet}
        </DialogHeader>

        {#if log}
            <div class="flex shrink-0 flex-col gap-2 border-b border-line-soft px-4 py-2 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between sm:px-5">
                <div bind:this={tabList} class="flex gap-1 rounded-xl bg-surface-raised p-1" role="tablist" aria-label={$_('capture_diagnostics.view.label', { default: 'View of the log' })}>
                    {#each tabs as tab (tab.id)}
                        <button
                            type="button"
                            role="tab"
                            id="{id}-{tab.id}"
                            aria-selected={view === tab.id}
                            aria-controls="{id}-panel"
                            tabindex={view === tab.id ? 0 : -1}
                            class="tab-button min-w-0 grow px-3 py-2 {view === tab.id ? 'tab-button-active font-semibold' : 'tab-button-inactive'}"
                            onclick={() => (view = tab.id)}
                            onkeydown={moveTab}
                            data-diagnostic-view={tab.id}
                        >
                            <span class="min-w-0 wrap-break-word">{tab.label}</span>
                        </button>
                    {/each}
                </div>
                <div class="flex gap-2">
                    <button type="button" class="btn btn-secondary grow px-3 sm:grow-0" onclick={() => void copyJson()} data-diagnostic-copy>
                        {copy === 'copied' ? $_('capture_diagnostics.copied', { default: 'Copied' }) : $_('capture_diagnostics.copy', { default: 'Copy JSON' })}
                    </button>
                    <button type="button" class="btn btn-secondary grow px-3 sm:grow-0" onclick={refresh} aria-disabled={reading} data-diagnostic-refresh>
                        {reading ? $_('capture_diagnostics.refreshing', { default: 'Refreshing…' }) : $_('common.refresh', { default: 'Refresh' })}
                    </button>
                </div>
                <p class={copy === 'failed' ? 'w-full text-xs text-status-fail' : 'sr-only'} role="status" data-diagnostic-copy-status>
                    {#if copy === 'copied'}
                        {$_('capture_diagnostics.copied', { default: 'Copied' })}
                    {:else if copy === 'failed'}
                        {$_('capture_diagnostics.copy_failed', { default: 'The browser did not allow copying. Open Formatted JSON, select the text and copy it there.' })}
                    {/if}
                </p>
            </div>
            <div
                id="{id}-panel"
                role="tabpanel"
                aria-labelledby="{id}-{view}"
                tabindex="0"
                class="focus-ring min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain p-4 ring-inset sm:p-5"
                data-diagnostic-panel={view}
            >
                {#if failure && !reading}
                    <StateBlock
                        state="stale"
                        compact
                        cause={$_('capture_diagnostics.stale', { default: 'The log could not be read again. This copy was read at {time}.', values: { time: formatTime(log.generated_at) } })}
                        action={{ label: $_('common.retry', { default: 'Retry' }), onclick: () => void read() }}
                    />
                {/if}
                {#if view === 'timeline'}
                    <CaptureDiagnosticTimeline {log} />
                {:else if view === 'json'}
                    <HighlightedJson value={log} />
                {:else}
                    <CaptureDiagnosticEvidence evidence={log.evidence} />
                {/if}
            </div>
        {:else}
            <div class="min-h-0 flex-1 overflow-y-auto p-4 sm:p-5">
                {#if failure && !reading}
                    <StateBlock
                        state="failed"
                        cause={failureWords(failure, $_)}
                        action={{ label: $_('common.retry', { default: 'Retry' }), onclick: () => void read() }}
                    />
                {:else}
                    <StateBlock variant="inline" state="loading" cause={$_('capture_diagnostics.loading', { default: 'Reading the diagnostic log…' })} />
                {/if}
            </div>
        {/if}
    </div>
</div>
