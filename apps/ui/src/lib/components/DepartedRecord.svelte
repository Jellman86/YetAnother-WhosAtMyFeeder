<script lang="ts">
    /**
     * Stands in for a record that was hidden or deleted, or began to wait for the owner (#1389), while it
     * was on screen. The card beneath it is out of sight and out of reach but still holds its place, so
     * no other card moves (#1390).
     */
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';

    interface Props {
        /** In the list the rows share one outline; a card has its own. */
        row?: boolean;
        /** It now waits in Needs your call. */
        waiting?: boolean;
    }

    let { row = false, waiting = false }: Props = $props();

    let tile = $state<HTMLElement>();

    // Someone reading that card by keyboard stays where they were in the list.
    onMount(() => {
        if (tile?.parentElement?.contains(document.activeElement)) tile.focus({ preventScroll: true });
    });
</script>

<p
    bind:this={tile}
    class="absolute inset-0 flex items-center justify-center bg-surface px-4 text-center text-sm text-muted focus-ring {row ? '' : 'rounded-2xl border border-dashed border-line'}"
    tabindex="-1"
    data-explorer-departed
>
    {waiting
        ? $_('events.live.record_waits', { default: 'This capture now waits in Needs your call.' })
        : $_('events.live.record_left', { default: 'This capture was hidden or deleted.' })}
</p>
