<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { Taxon } from '../../api/taxonomy';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import { ownPhoto, type FactEntry } from '../../taxonomy/taxon-facts';
    import { formatDay } from '../../utils/datetime';
    import type { TaxonReference } from '../../utils/taxon-pictures';

    /**
     * The picture of a taxon: this install's own photograph first, then a reference photograph, then
     * words saying there is neither. A group is pictured only by this install's photograph of one
     * of its members, never by a reference image, and the caption always says which it is.
     */
    interface Props {
        taxon: Taxon;
        /** What this install recorded of it, which holds its own photograph. */
        entry: FactEntry | undefined;
        reference: TaxonReference | null;
        referenceLoading: boolean;
        class?: string;
    }

    let { taxon, entry, reference, referenceLoading, class: className = '' }: Props = $props();

    const isSpecies = $derived(taxon.rank === 'species');
    const own = $derived(ownPhoto(entry));
    const name = $derived(taxonNames(taxon, currentNamingStyle()).primary.text);

    // A photograph that failed to load gives way: an own photo to the reference, a reference to the words.
    let broken = $state.raw<ReadonlySet<string>>(new Set());
    function broke(url: string): void {
        broken = new Set([...broken, url]);
    }

    type Shown =
        | { kind: 'own'; url: string; caption: string; alt: string }
        | { kind: 'reference'; url: string }
        | { kind: 'loading' }
        | { kind: 'none' };

    const shown = $derived.by((): Shown | null => {
        if (own && !broken.has(own.url)) {
            const itself = own.species_id === taxon.taxon_id;
            const pictured = itself
                ? name
                : taxonNames({ rank: 'species', scientific_name: own.scientific_name, name: own.name }, currentNamingStyle()).primary.text;
            return {
                kind: 'own',
                url: own.url,
                caption: itself
                    ? `${$_('taxonomy.your_photo', { default: 'Your photo' })}, ${formatDay(own.taken_at)}`
                    : $_('taxonomy.your_photo_of', { values: { name: pictured }, default: 'Your photo of {name}' }),
                alt: $_('taxonomy.own_photo_alt', { values: { species: pictured }, default: 'Your photograph of {species}' })
            };
        }
        if (!isSpecies) return null;
        // Wait for the facts before showing the reference, so it never flashes before your own photo.
        if (entry === undefined || entry.state === 'loading' || referenceLoading) return { kind: 'loading' };
        if (reference?.state === 'ready' && reference.thumbnail && !broken.has(reference.thumbnail)) {
            return { kind: 'reference', url: reference.thumbnail };
        }
        return { kind: 'none' };
    });
</script>

{#snippet caption(text: string)}
    <span class="photo-chip absolute bottom-1.5 left-1.5 max-w-full truncate rounded-md px-1.5 py-0.5 text-3xs font-medium" data-taxon-card-caption>{text}</span>
{/snippet}

{#if shown}
    <div class="relative aspect-video w-full overflow-hidden bg-surface-raised {className}" data-taxon-card-figure>
        {#if shown.kind === 'own'}
            <img src={shown.url} alt={shown.alt} class="h-full w-full object-cover" onerror={() => broke(shown.url)} data-taxon-card-own-picture />
            {@render caption(shown.caption)}
        {:else if shown.kind === 'reference'}
            <img
                src={shown.url}
                alt={$_('detection.species_reference_alt', { values: { species: name }, default: 'Reference photograph of {species}' })}
                class="h-full w-full object-cover"
                onerror={() => broke(shown.url)}
                data-taxon-card-picture
            />
            {@render caption($_('taxonomy.reference_photo', { default: 'Reference photo' }))}
        {:else if shown.kind === 'loading'}
            <div class="h-full w-full animate-pulse bg-surface-sunken motion-reduce:animate-none" aria-hidden="true"></div>
        {:else}
            <div class="flex h-full w-full flex-col items-center justify-center gap-1 text-muted" data-taxon-card-no-picture>
                <svg class="h-6 w-6" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M4 18 9 13l3 3 2-2 6 6M15 8h.01M5 4h14a1 1 0 0 1 1 1v14H4V5a1 1 0 0 1 1-1Z" stroke-linecap="round" stroke-linejoin="round" /></svg>
                <span class="text-2xs">{$_('taxonomy.no_reference_photo', { default: 'No reference photo' })}</span>
            </div>
        {/if}
    </div>
{/if}
