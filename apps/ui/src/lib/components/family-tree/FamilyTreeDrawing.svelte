<script lang="ts">
    import { onMount, tick } from 'svelte';
    import { MediaQuery } from 'svelte/reactivity';
    import { _ } from 'svelte-i18n';
    import { settingsScrollBehaviour } from '../../settings/scroll-behaviour';
    import type { TaxonFactsStore } from '../../utils/taxon-facts.svelte';
    import type { NodeLight, TreeChoice } from '../../taxonomy/tree-choice';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import { treeKeyTarget } from '../../taxonomy/tree-navigation';
    import { nodeWords } from '../../taxonomy/tree-words';
    import type { DrawnTaxon } from '../../taxonomy/visitor-tree';
    import type { AlignedLayout } from '../../taxonomy/visitor-geometry';
    import { photoOfItself } from '../../taxonomy/taxon-facts';
    import FamilyTreeBranches from './FamilyTreeBranches.svelte';
    import FamilyTreeFan from './FamilyTreeFan.svelte';
    import FamilyTreeList from './FamilyTreeList.svelte';
    import type { TreeNodeView, TreeMode } from './tree-node-view';

    /**
     * Everything recorded here, drawn as branches, as a fan or as a list. The three share one ARIA
     * tree: one tab stop, arrow keys, Home and End to move, Enter or Space to choose. What they
     * draw, what is lit and where it stands is decided before it gets here.
     */
    interface Props {
        layout: AlignedLayout;
        mode: TreeMode;
        /** The root only joins what is beneath it, so it is named above the drawing and not in it. */
        junction: boolean;
        lights: ReadonlyMap<string, NodeLight>;
        choice: TreeChoice;
        fresh: ReadonlySet<number>;
        facts: TaxonFactsStore;
        onchoose: (taxonId: number) => void;
    }

    let { layout, mode, junction, lights, choice, fresh, facts, onchoose }: Props = $props();

    const style = $derived(currentNamingStyle());
    /** The list has room for the scientific name beside the common one, except on a phone. */
    const beyondPhone = new MediaQuery('min-width: 640px', true);
    const bothNames = $derived(mode === 'outline' && beyondPhone.current);
    const UNLIT: NodeLight = { path: null, chosen: null, shared: false, dimmed: false };

    /** A parent's tips and groups, its place among its siblings, and every word it shows or says. */
    const nodes = $derived.by((): TreeNodeView[] => {
        const views: TreeNodeView[] = [];
        const level = new Map<string, number>();
        const parents = new Set(layout.nodes.map((node) => node.parentId));
        for (const node of layout.nodes) {
            const item = node.data;
            const above = node.parentId === null ? 0 : (level.get(node.parentId) ?? 0);
            if (item.kind === 'life' || (junction && node.parentId === null)) {
                level.set(node.id, above);
                continue;
            }
            level.set(node.id, above + 1);
            const isNew = item.animal && !item.stopped && fresh.has(item.taxon.taxon_id);
            const names = taxonNames(item.taxon, style);
            const words = nodeWords(item, isNew, $_);
            const rank = item.animal ? null : $_(`taxonomy.rank.${item.taxon.rank}`, { default: item.taxon.rank });
            views.push({
                id: node.id,
                parentId: node.parentId !== null && (level.get(node.parentId) ?? 0) > 0 ? node.parentId : null,
                item,
                names,
                words,
                isNew,
                counted: item.species > 1,
                // The words on screen come first and in their order, so that saying them finds the node.
                label: [names.primary.text, bothNames && item.animal ? names.secondary?.text : null, ...words, rank].filter(Boolean).join(', '),
                light: lights.get(node.id) ?? UNLIT,
                photo: photoOfItself(facts.get(item.taxon.taxon_id), item.taxon.taxon_id)?.url ?? null,
                tip: !parents.has(node.id),
                level: above + 1,
                setSize: node.setSize,
                positionInSet: node.positionInSet,
                column: node.depth,
                row: node.row
            });
        }
        return views;
    });

    let tree = $state<HTMLElement | null>(null);
    let focusedId = $state<string | null>(null);
    const tabStop = $derived.by(() => {
        if (focusedId !== null && nodes.some((node) => node.id === focusedId)) return focusedId;
        const chosen = nodes.find((node) => node.light.chosen === 'first');
        return (chosen ?? nodes[0])?.id ?? null;
    });

    function elementFor(id: string): HTMLElement | null {
        return tree?.querySelector<HTMLElement>(`[data-tree-node="${CSS.escape(id)}"]`) ?? null;
    }

    function choose(item: DrawnTaxon, id: string): void {
        focusedId = id;
        onchoose(item.taxon.taxon_id);
    }

    function onkeydown(event: KeyboardEvent): void {
        const current = tabStop;
        if (current === null || event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.key === 'Enter' || event.key === ' ') {
            const node = nodes.find((entry) => entry.id === current);
            if (!node) return;
            event.preventDefault();
            choose(node.item, node.id);
            return;
        }
        const target = treeKeyTarget(nodes.map((node) => ({ id: node.id, parentId: node.parentId, depth: node.level })), current, event.key);
        if (target === null) return;
        event.preventDefault();
        focusedId = target;
        void tick().then(() => {
            const element = elementFor(target);
            element?.focus({ preventScroll: true });
            element?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        });
    }

    /** Brings a taxon into view, as choosing it in the search or opening it from a record does. */
    export async function reveal(taxonId: number, { focus = false }: { focus?: boolean } = {}): Promise<void> {
        await tick();
        const element = elementFor(`taxon:${taxonId}`);
        if (!element) return;
        if (focus) {
            focusedId = `taxon:${taxonId}`;
            await tick();
            element.focus({ preventScroll: true });
        }
        element.scrollIntoView({ block: 'center', inline: 'center', behavior: settingsScrollBehaviour() });
    }

    // One rem in pixels: the drawing is laid out in rem and its room is measured in pixels.
    let unit = $state(16);
    let width = $state(0);
    /** The scrolling frame keeps a little space on each side for the rings round what is chosen. */
    const FRAME = 0.25;
    const room = $derived(width / unit - 2 * FRAME);
    onMount(() => {
        const measure = (): void => {
            unit = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
        };
        measure();
        window.addEventListener('resize', measure);
        return () => window.removeEventListener('resize', measure);
    });
    // The text size is set on the document and resizes nothing by itself, but it changes this width's rems.
    $effect(() => {
        void width;
        unit = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    });
</script>

<div bind:clientWidth={width} class="min-w-0" data-family-tree-drawing={mode}>
    {#if width > 0}
        <!-- Focus lives on the nodes: the tree itself is never a tab stop. -->
        <!-- svelte-ignore a11y_interactive_supports_focus -->
        <div
            bind:this={tree}
            role="tree"
            aria-label={$_('taxonomy.page.tree_label', { default: 'Everything recorded here, by classification' })}
            aria-multiselectable="true"
            {onkeydown}
        >
            {#if mode === 'outline'}
                <FamilyTreeList {nodes} {tabStop} {bothNames} comparing={choice.second !== null} onchoose={choose} onfocus={(id) => (focusedId = id)} />
            {:else if mode === 'fan'}
                <FamilyTreeFan {nodes} links={layout.links} columns={layout.columns} rows={layout.rows} {room} {tabStop} onchoose={choose} onfocus={(id) => (focusedId = id)} />
            {:else}
                <FamilyTreeBranches {nodes} links={layout.links} columns={layout.columns} rows={layout.rows} {room} {unit} {tabStop} onchoose={choose} onfocus={(id) => (focusedId = id)} />
            {/if}
        </div>
    {/if}
</div>
