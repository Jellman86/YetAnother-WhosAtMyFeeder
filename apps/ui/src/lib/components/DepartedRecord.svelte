<script lang="ts">
    /**
     * Stands in for a record that was hidden or deleted while it was on screen. The card beneath it is
     * out of sight and out of reach but still holds its place, so no other card moves (#1390).
     */
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';

    /** In the list the rows share one outline; a card has its own. */
    let { row = false }: { row?: boolean } = $props();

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
    {$_('events.live.record_left', { default: 'This capture was hidden or deleted.' })}
</p>
