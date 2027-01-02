<script lang="ts">
    import type { Snippet } from 'svelte';
    import type { TreeLayoutEvents, TreeNodeView } from './tree-node-view';

    /** The part every layout shares: one tree item, chosen by a click and named in full. */
    interface Props extends TreeLayoutEvents {
        node: TreeNodeView;
        tabStop: string | null;
        class?: string;
        style?: string;
        children: Snippet;
    }

    let { node, tabStop, class: className = '', style, children, onchoose, onfocus }: Props = $props();
</script>

<!-- Keys are read by the tree that holds the item, as the ARIA tree pattern has it. -->
<!-- svelte-ignore a11y_click_events_have_key_events -->
<div
    role="treeitem"
    aria-level={node.level}
    aria-setsize={node.setSize}
    aria-posinset={node.positionInSet}
    aria-selected={node.light.chosen !== null}
    aria-label={node.label}
    tabindex={node.id === tabStop ? 0 : -1}
    class="cursor-pointer focus-ring {className}"
    {style}
    title={node.names.secondary?.text}
    onclick={() => onchoose(node.item, node.id)}
    onfocus={() => onfocus(node.id)}
    data-tree-node={node.id}
    data-tree-state={node.light.chosen ?? node.light.path ?? (node.light.dimmed ? 'dimmed' : 'plain')}
    data-tree-shared={node.light.shared || undefined}
>
    {@render children()}
</div>
