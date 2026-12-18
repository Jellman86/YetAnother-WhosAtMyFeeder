<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { RecordBlock } from './record-block';

    /** Says what Block this species did and offers its Undo, in the words Needs your call uses. */
    interface Props {
        block: RecordBlock | null;
        busy: boolean;
        onundo: (button: HTMLElement) => void;
    }
    let { block, busy, onundo }: Props = $props();

    const text = $derived.by((): string => {
        switch (block?.undo) {
            case undefined:
                return '';
            case 'undone':
                return $_('dashboard.review_session.decision_undone', { default: 'Undone. This capture is back as it was.' });
            case 'failed':
                return $_('dashboard.review_session.undo_failed', { default: "Couldn't undo. Check the connection and try again." });
            case 'refused':
                return block?.refusal ?? '';
            default:
                return $_('dashboard.review_session.decision_blocked', { values: { species: block?.species ?? '' }, default: 'Blocked {species}.' });
        }
    });
</script>

<!-- The status is always present, so a screen reader hears the block and its undo as they happen. -->
<div class={text ? 'flex flex-wrap items-center gap-x-1' : 'sr-only'} data-detection-block-decision={text ? block?.undo : undefined}>
    <p id="detection-block-status" class="min-w-0 py-1 text-sm text-ink wrap-anywhere" role="status" aria-live="polite">{text}</p>
    {#if block?.undoToken}
        <button
            type="button"
            class="btn btn-ghost min-h-11 shrink-0 px-3 text-sm"
            disabled={busy}
            aria-describedby="detection-block-status"
            onclick={(event) => onundo(event.currentTarget)}
        >
            {$_('common.undo', { default: 'Undo' })}
        </button>
    {/if}
</div>
