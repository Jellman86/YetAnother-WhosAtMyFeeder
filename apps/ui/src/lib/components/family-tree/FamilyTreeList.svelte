<script lang="ts">
    import { outlineGuides } from '../../taxonomy/tree-navigation';
    import TaxonNameText from '../TaxonNameText.svelte';
    import TreeNode from './TreeNode.svelte';
    import TreePhoto from './TreePhoto.svelte';
    import TreeWords from './TreeWords.svelte';
    import type { TreeLayoutEvents, TreeNodeView } from './tree-node-view';

    /**
     * The list: the tree from top to bottom, each group stepped in beneath the one that holds it.
     * It fits a phone without scrolling sideways, so it is what a narrow screen opens on.
     */
    interface Props extends TreeLayoutEvents {
        nodes: TreeNodeView[];
        tabStop: string | null;
        comparing: boolean;
        /** Each animal's scientific name beneath its common one. */
        bothNames: boolean;
    }

    let { nodes, tabStop, comparing, bothNames, onchoose, onfocus }: Props = $props();

    const guides = $derived(outlineGuides(nodes.map((node) => ({ id: node.id, parentId: node.parentId, depth: node.level }))));
    const mark = (light: TreeNodeView['light']): string =>
        light.path === 'second'
            ? 'border-2 border-dashed border-series-3 bg-surface'
            : light.path === 'both' && comparing
              ? 'bg-strong'
              : light.path
                ? 'bg-accent-line'
                : 'bg-line-strong';
</script>

<div class="p-1">
    {#each nodes as node (node.id)}
        {@const { light } = node}
        <TreeNode
            {node}
            {tabStop}
            {onchoose}
            {onfocus}
            class="flex items-stretch rounded-lg hover:bg-surface-raised {node.level === 1 ? 'mt-3 first:mt-0' : ''}"
        >
            {#each guides.get(node.id) ?? [] as guide, index (index)}
                <span class="relative w-3.5 shrink-0 sm:w-5" aria-hidden="true">
                    {#if guide !== 'none'}<span class="absolute left-1.5 top-0 border-l border-line-strong {guide === 'last' ? 'h-1/2' : 'h-full'}"></span>{/if}
                    {#if guide === 'tee' || guide === 'last'}<span class="absolute left-1.5 right-0 top-1/2 border-t border-line-strong"></span>{/if}
                </span>
            {/each}
            {#if node.tip}
                <span class="flex min-h-14 min-w-0 flex-1 items-center gap-3 rounded-lg py-1 pl-1 pr-2 {light.chosen ? 'bg-accent-soft' : ''}">
                    <TreePhoto record={node.item.record} url={node.photo} {light} size={2.75} />
                    <span class="flex min-w-0 flex-1 flex-col sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                        <span class="min-w-0 wrap-break-word">
                            <TaxonNameText name={node.names.primary} class="text-sm leading-tight {light.chosen ? 'font-bold text-strong' : light.dimmed ? 'text-muted' : 'font-medium text-strong'}" />
                            {#if bothNames && node.names.secondary}
                                <TaxonNameText name={node.names.secondary} class="block text-xs text-muted" />
                            {/if}
                        </span>
                        <TreeWords {node} class="text-xs sm:shrink-0 sm:text-right" />
                    </span>
                </span>
            {:else}
                <span
                    class="flex min-h-11 min-w-0 flex-1 items-center gap-2 rounded-lg py-1 pl-1 pr-2
                        {light.chosen ? 'bg-accent-soft' : light.shared ? 'outline-3 -outline-offset-3 outline-strong' : ''}"
                >
                    <span class="h-2 w-2 shrink-0 rounded-full {mark(light)}" aria-hidden="true"></span>
                    <span class="flex min-w-0 flex-1 items-baseline justify-between gap-3">
                        <TaxonNameText
                            name={node.names.primary}
                            class="min-w-0 wrap-break-word {node.level === 1 ? 'font-display text-base font-bold' : light.dimmed ? 'text-sm' : 'text-sm font-semibold'} {light.dimmed ? 'text-muted' : 'text-strong'}"
                        />
                        {#if node.counted}<TreeWords {node} class="shrink-0 text-xs" />{/if}
                    </span>
                </span>
            {/if}
        </TreeNode>
    {/each}
</div>
