<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchCaptureDiagnosticLog, type CaptureDiagnosticKind, type CaptureDiagnosticLog } from '../api/capture-diagnostics';
    import { downloadJson } from '../health/download-json';
    import { captureLogFilename, diagnosticFailure, diagnosticJson, type DiagnosticFailure } from '../utils/capture-diagnostics-format';
    import { formatTime } from '../utils/datetime';
    import { lockDocumentScroll } from '../utils/document-scroll-lock';
    import { getErrorMessage } from '../utils/error-handling';
    import { trapFocus } from '../utils/focus-trap';
    import { logger } from '../utils/logger';
    import { registerModalHistory } from '../utils/modal-history';
    import { portal } from '../utils/portal';
    import CaptureDiagnosticTimeline from './capture-diagnostics/CaptureDiagnosticTimeline.svelte';
    import HighlightedJson from './capture-diagnostics/HighlightedJson.svelte';
    import { failureWords, traceWords } from './capture-diagnostics/diagnostic-log-words';
    import DialogHeader from './ui/DialogHeader.svelte';
    import StateBlock from './ui/StateBlock.svelte';
    import StatusChip from './ui/StatusChip.svelte';

    /**
     * Everything the server knows about how one capture was handled, over the record it was opened
     * from: a clean step timeline and the full JSON, with copy, download and refresh as icon buttons.
     * It reads the log once when it opens and again only when asked.
     */
    interface Props {
        kind: CaptureDiagnosticKind;
        captureId: string;
        onclose: () => void;
    }
    let { kind, captureId, onclose }: Props = $props();

    type View = 'timeline' | 'json';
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
        { id: 'json', label: $_('capture_diagnostics.view.json', { default: 'Formatted JSON' }) }
    ]);
    const trace = $derived(log ? traceWords(log.trace_source, $_) : null);
    const copyLabel = $derived(
        copy === 'copied'
            ? $_('capture_diagnostics.copied', { default: 'Copied' })
            : $_('capture_diagnostics.copy', { default: 'Copy JSON' })
    );
    const downloadLabel = $derived($_('capture_diagnostics.download', { default: 'Download JSON' }));
    const refreshLabel = $derived(
        reading
            ? $_('capture_diagnostics.refreshing', { default: 'Refreshing…' })
            : $_('common.refresh', { default: 'Refresh' })
    );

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
            // Browsers refuse the clipboard on a page without HTTPS; the file can still be downloaded.
            logger.warn('capture_diagnostic_log_copy_refused', { message: getErrorMessage(error) });
            copy = 'failed';
        }
    }

    function downloadLog(): void {
        if (!log) return;
        downloadJson(log, captureLogFilename(kind, captureId, log.generated_at));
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
        class="dialog-surface flex h-full w-full max-w-3xl flex-col overflow-hidden rounded-none sm:max-h-sheet sm:rounded-2xl"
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
            startOnClose
            closeData={{ 'data-capture-diagnostic-close': true }}
        >
            {#snippet details()}
                {#if log && trace}
                    <div class="flex flex-wrap items-center gap-2 pt-1">
                        <StatusChip tone="neutral" label={trace.label} title={trace.hint} data-diagnostic-trace={log.trace_source} />
                        {#if log.trace_truncated}
                            <span class="text-xs font-semibold text-ink" data-diagnostic-truncated>{$_('capture_diagnostics.truncated', { default: 'This log was shortened, so some steps or details are missing.' })}</span>
                        {/if}
                    </div>
                {/if}
            {/snippet}
            {#snippet actions()}
                {#if log}
                    <button
                        type="button"
                        class="btn btn-ghost min-h-11 min-w-11 rounded-full p-0"
                        aria-label={copyLabel}
                        title={copyLabel}
                        onclick={() => void copyJson()}
                        data-diagnostic-copy
                    >
                        {#if copy === 'copied'}
                            <svg class="h-5 w-5 text-status-ok" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                <polyline points="20 6 9 17 4 12" />
                            </svg>
                        {:else}
                            <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                <rect x="9" y="9" width="13" height="13" rx="2" />
                                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                            </svg>
                        {/if}
                    </button>
                    <button
                        type="button"
                        class="btn btn-ghost min-h-11 min-w-11 rounded-full p-0"
                        aria-label={downloadLabel}
                        title={downloadLabel}
                        onclick={downloadLog}
                        data-diagnostic-download
                    >
                        <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                            <polyline points="7 10 12 15 17 10" />
                            <line x1="12" y1="15" x2="12" y2="3" />
                        </svg>
                    </button>
                    <button
                        type="button"
                        class="btn btn-ghost min-h-11 min-w-11 rounded-full p-0"
                        aria-label={refreshLabel}
                        title={refreshLabel}
                        aria-disabled={reading}
                        onclick={refresh}
                        data-diagnostic-refresh
                    >
                        <svg class="h-5 w-5 {reading ? 'motion-safe:animate-spin' : ''}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                            <path d="M21 12a9 9 0 1 1-2.64-6.36" />
                            <polyline points="21 3 21 9 15 9" />
                        </svg>
                    </button>
                {/if}
            {/snippet}
        </DialogHeader>

        {#if log}
            <div class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line-soft px-4 py-2 sm:px-5">
                <div bind:this={tabList} class="flex w-full gap-1 rounded-xl bg-surface-raised p-1 sm:w-auto" role="tablist" aria-label={$_('capture_diagnostics.view.label', { default: 'View of the log' })}>
                    {#each tabs as tab (tab.id)}
                        <button
                            type="button"
                            role="tab"
                            id="{id}-{tab.id}"
                            aria-selected={view === tab.id}
                            aria-controls="{id}-panel"
                            tabindex={view === tab.id ? 0 : -1}
                            class="tab-button min-w-0 grow px-3 py-2 sm:grow-0 {view === tab.id ? 'tab-button-active font-semibold' : 'tab-button-inactive'}"
                            onclick={() => (view = tab.id)}
                            onkeydown={moveTab}
                            data-diagnostic-view={tab.id}
                        >
                            <span class="min-w-0 wrap-break-word">{tab.label}</span>
                        </button>
                    {/each}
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
                {:else}
                    <HighlightedJson value={log} />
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
