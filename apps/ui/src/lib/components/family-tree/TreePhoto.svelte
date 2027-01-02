<script lang="ts">
    import type { NodeLight } from '../../taxonomy/tree-choice';
    import type { DrawnTaxon } from '../../taxonomy/visitor-tree';

    /**
     * One animal's round photograph in the tree, the fan and the list. Without one it is a marker
     * whose shape says what the words beside it say: solid for a visitor with no photograph yet,
     * an open ring for a bird that was only heard, a dashed ring for one never recorded here. A
     * photograph that fails to load leaves the marker, and nothing moves.
     */
    interface Props {
        record: DrawnTaxon['record'];
        url: string | null;
        /** How it stands out in the drawing; absent in the panel, where nothing is lit or dimmed. */
        light?: NodeLight;
        /** In rem, so it grows with the reader's text size. */
        size: number;
    }

    let { record, url, light, size }: Props = $props();

    let failed = $state<string | null>(null);
    const shown = $derived(url !== null && url !== failed && record === 'seen' ? url : null);
    const edge = $derived(
        light?.chosen === 'first'
            ? 'outline-3 outline-offset-2 outline-accent-line'
            : light?.chosen === 'second'
              ? 'outline-3 outline-dashed outline-offset-2 outline-series-3'
              : ''
    );
    const marker = $derived(
        record === 'seen'
            ? 'border border-line bg-surface-raised'
            : record === 'heard'
              ? `${light?.dimmed ? 'border' : 'border-2'} border-line-strong bg-surface`
              : 'border-2 border-dashed border-line-strong bg-surface'
    );
</script>

<span
    class="relative grid shrink-0 place-items-center overflow-hidden rounded-full {marker} {edge}"
    style:width="{size}rem"
    style:height="{size}rem"
    aria-hidden="true"
    data-tree-photo={shown ? 'photo' : record}
>
    {#if shown}
        <img
            src={shown}
            alt=""
            loading="lazy"
            decoding="async"
            class="h-full w-full object-cover transition-opacity motion-reduce:transition-none {light?.dimmed ? 'opacity-40' : ''}"
            onerror={() => (failed = shown)}
        />
    {:else if record === 'seen'}
        <span class="h-1/3 w-1/3 rounded-full {light?.dimmed ? 'bg-line-strong' : 'bg-muted'}"></span>
    {:else if record === 'heard'}
        <svg class="h-1/2 w-1/2 {light?.dimmed ? 'text-subtle' : 'text-muted'}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M2 7v2M5 4.5v7M8 2v12M11 5v6M14 7v2" /></svg>
    {/if}
</span>
