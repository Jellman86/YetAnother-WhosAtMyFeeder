<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { IucnCategory } from '../../taxonomy/taxon-facts';

    /** Calls heard here and the IUCN category, each in words. Nothing at all when neither is known. */
    interface Props {
        /** BirdNET-Go calls, or null when there are none, audio is not shared, or it is not known yet. */
        calls: number | null;
        conservation: IucnCategory | null;
    }

    let { calls, conservation }: Props = $props();
</script>

{#if calls !== null || conservation}
    <ul class="flex flex-wrap gap-1.5" data-taxon-card-badges>
        {#if calls !== null}
            <li class="inline-flex items-center gap-1 rounded-md border border-line px-1.5 py-0.5 text-2xs text-ink" data-taxon-card-heard>
                <svg class="h-3 w-3" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><path d="M2 7v2M5 4.5v7M8 2v12M11 5v6M14 7v2" /></svg>
                <span class="font-semibold">{$_('taxonomy.heard', { default: 'Heard' })}</span>
                <span class="tabular-nums">{$_('taxonomy.heard_calls', { values: { count: calls }, default: '{count, plural, one {# call} other {# calls}}' })}</span>
            </li>
        {/if}
        {#if conservation}
            <li class="inline-flex items-center gap-1 rounded-md border border-line px-1.5 py-0.5 text-2xs text-ink" data-taxon-card-iucn>
                <span class="font-semibold">{$_('taxonomy.iucn_label', { default: 'IUCN' })}</span>
                <span>{$_(`taxonomy.iucn.${conservation}`, { default: conservation })} ({conservation})</span>
            </li>
        {/if}
    </ul>
{/if}
