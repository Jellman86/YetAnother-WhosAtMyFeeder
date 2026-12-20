<script lang="ts">
    import { splitDiagnosticData } from '../../utils/capture-diagnostics-format';
    import HighlightedJson from './HighlightedJson.svelte';

    /** Saved data under the names the server uses: single values as a list, anything deeper as JSON. */
    let { data }: { data: unknown } = $props();

    const parts = $derived(splitDiagnosticData(data));
</script>

<div class="space-y-3">
    {#if parts.facts.length > 0}
        <dl class="space-y-1.5 text-xs">
            {#each parts.facts as [name, value] (name)}
                <div class="flex flex-wrap justify-between gap-x-3 gap-y-0.5">
                    <dt class="min-w-0 wrap-anywhere text-muted">{name}</dt>
                    <dd class="min-w-0 max-w-full font-mono wrap-anywhere text-ink">{value}</dd>
                </div>
            {/each}
        </dl>
    {/if}
    {#if parts.nested !== null}
        <div class="rounded-lg border border-line-soft bg-surface-sunken p-3"><HighlightedJson value={parts.nested} /></div>
    {/if}
</div>
