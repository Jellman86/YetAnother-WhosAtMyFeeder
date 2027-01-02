<script lang="ts">
    import { _ } from 'svelte-i18n';
    import { isPlainClick } from '../../app/add-observation';
    import { pointerMayPrefetch } from '../../app/route-prefetch';
    import { toAppPath } from '../../app/url-base';
    import { familyTreePath } from '../../taxonomy/family-tree-query';

    /**
     * A way to the family tree: a real link, so it can open in a new tab, handled in place on a plain
     * click. In a page's toolbar it names the page; on a record it opens the tree at that bird or animal.
     */
    interface Props {
        /** The taxon to open the tree at. */
        taxonId?: number | null;
        onNavigate?: (path: string) => void;
        onPrefetch?: (path: string) => void;
        class?: string;
    }

    let { taxonId = null, onNavigate, onPrefetch, class: className = '' }: Props = $props();

    const path = $derived(familyTreePath(taxonId ?? undefined));

    function open(event: MouseEvent): void {
        if (!onNavigate || !isPlainClick(event)) return;
        event.preventDefault();
        onNavigate(path);
    }
</script>

<a
    href={toAppPath(path)}
    class="btn btn-secondary min-h-11 {className}"
    data-family-tree-link={taxonId ?? 'page'}
    onclick={open}
    onpointerenter={(event) => { if (onPrefetch && pointerMayPrefetch(event.pointerType)) onPrefetch(path); }}
    onfocus={() => onPrefetch?.(path)}
>
    <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M4 12h5M9 5v14M9 5h5M9 19h5M9 12h5" /><circle cx="17" cy="5" r="2" /><circle cx="17" cy="12" r="2" /><circle cx="17" cy="19" r="2" />
    </svg>
    <span>{taxonId === null ? $_('taxonomy.small_heading', { default: 'Family tree' }) : $_('taxonomy.open', { default: 'Open the family tree' })}</span>
</a>
