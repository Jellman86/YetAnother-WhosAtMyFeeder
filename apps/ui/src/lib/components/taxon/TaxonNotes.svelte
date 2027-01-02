<script lang="ts">
    import { _, locale } from 'svelte-i18n';
    import { groupOtherNames, languageLabel } from '../../taxonomy/taxon-facts';
    import type { TaxonReferenceReader } from '../../utils/taxon-reference.svelte';

    /**
     * What a reference says of a taxon: a short description with its source, and a species' names in
     * other languages behind a disclosure. Each waits, is absent or fails on its own.
     */
    interface Props {
        reader: TaxonReferenceReader;
        isSpecies: boolean;
    }

    let { reader, isSpecies }: Props = $props();

    const reference = $derived(reader.reference);
    const names = $derived(reader.names);
    const nameGroups = $derived(names?.state === 'ready' ? groupOtherNames(names.names.names, (tag) => languageLabel(tag, $locale ?? 'en')) : []);
</script>

{#if reader.loading}
    <div class="space-y-1.5 border-t border-line-soft pt-3" aria-hidden="true">
        <div class="h-3 w-full animate-pulse rounded-sm bg-surface-raised motion-reduce:animate-none"></div>
        <div class="h-3 w-5/6 animate-pulse rounded-sm bg-surface-raised motion-reduce:animate-none"></div>
    </div>
{:else if reference?.state === 'failed'}
    <p class="border-t border-line-soft pt-3 text-2xs text-muted" data-taxon-card-description-failed>
        {$_('taxonomy.description_failed', { default: 'The description could not load.' })}
    </p>
{:else if reference?.extract}
    <div class="space-y-1 border-t border-line-soft pt-3" data-taxon-card-description>
        <p class="line-clamp-3 text-xs leading-relaxed text-ink">{reference.extract}</p>
        {#if reference.summarySource}
            <p class="text-3xs text-muted" data-taxon-card-description-source>
                {$_('taxonomy.description_from', { values: { source: reference.summarySource }, default: 'From {source}' })}
            </p>
        {/if}
    </div>
{/if}

{#if isSpecies}
    {#if names === null}
        <div class="h-3 w-2/5 animate-pulse rounded-sm bg-surface-raised motion-reduce:animate-none" aria-hidden="true"></div>
    {:else if names.state === 'failed'}
        <p class="text-2xs text-muted" data-taxon-card-names-failed>{$_('taxonomy.names_failed', { default: 'Other names could not load.' })}</p>
    {:else if nameGroups.length > 0}
        <details class="group border-t border-line-soft" data-taxon-card-names>
            <summary class="flex min-h-11 cursor-pointer list-none items-center justify-between gap-2 rounded-md text-xs font-semibold text-ink focus-ring">
                {$_('taxonomy.names_count', { values: { count: nameGroups.length }, default: '{count, plural, one {Names in # language} other {Names in # languages}}' })}
                <svg class="h-4 w-4 shrink-0 text-muted transition-transform group-open:rotate-180 motion-reduce:transition-none" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="m4 6 4 4 4-4" stroke-linecap="round" stroke-linejoin="round" /></svg>
            </summary>
            <dl class="names gap-x-4 gap-y-1 pb-1 text-xs">
                {#each nameGroups as group (group.language)}
                    <dt class="text-muted" lang={$locale ?? undefined}>{group.label}</dt>
                    <dd class="text-ink" lang={group.language}>{group.names.join(', ')}</dd>
                {/each}
            </dl>
            {#if names.names.truncated}
                <p class="pb-1 text-3xs text-muted">{$_('taxonomy.names_truncated', { default: 'The catalogue holds more names than are shown.' })}</p>
            {/if}
        </details>
    {/if}
{/if}

<style>
    .names {
        display: grid;
        grid-template-columns: auto 1fr;
    }

    summary::-webkit-details-marker {
        display: none;
    }
</style>
