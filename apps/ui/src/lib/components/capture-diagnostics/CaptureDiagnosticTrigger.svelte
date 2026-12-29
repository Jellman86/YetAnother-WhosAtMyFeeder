<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { CaptureDiagnosticKind } from '../../api/capture-diagnostics';
    import { loadCaptureDiagnosticModal } from '../lazy-dialogs';
    import LazyModal from '../LazyModal.svelte';

    /**
     * The button in a record's header that opens the capture's diagnostic log. The viewer's code and
     * the log itself are asked for only once it is pressed. The record renders it for the owner alone.
     */
    let { kind, captureId }: { kind: CaptureDiagnosticKind; captureId: string } = $props();

    let open = $state(false);
    const label = $derived($_('capture_diagnostics.open', { default: 'Open the diagnostic log' }));

    /** Escape closes the log alone; the record under it closes on the next one. */
    function closeOnEscape(event: KeyboardEvent): void {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        event.stopPropagation();
        open = false;
    }

    // Capture phase, so it is heard before the record's own handlers: while the viewer loads focus is
    // still inside the record, and the Garden record listens on the window.
    $effect(() => {
        if (!open) return;
        window.addEventListener('keydown', closeOnEscape, true);
        return () => window.removeEventListener('keydown', closeOnEscape, true);
    });
</script>

<button
    type="button"
    class="btn btn-ghost min-h-11 min-w-11 rounded-full p-0"
    aria-label={label}
    title={label}
    aria-haspopup="dialog"
    aria-expanded={open}
    onclick={() => (open = true)}
    data-capture-diagnostic-trigger
>
    <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M7 3.5h7l4 4v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1Z" />
        <path d="M14 3.5v4h4M9 12h6M9 15h6M9 18h3.5" />
    </svg>
</button>

{#if open}
    <LazyModal loader={loadCaptureDiagnosticModal} onclose={() => (open = false)}>
        {#snippet children(CaptureDiagnosticModal)}
            <CaptureDiagnosticModal {kind} {captureId} onclose={() => (open = false)} />
        {/snippet}
    </LazyModal>
{/if}
