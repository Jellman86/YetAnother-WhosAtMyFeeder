<script lang="ts">
    import type { TreeNodeView } from './tree-node-view';

    /** The small line beside a name: what was recorded, with "new" set apart by weight and a mark. */
    interface Props {
        node: TreeNodeView;
        class?: string;
    }

    let { node, class: className = '' }: Props = $props();
</script>

<span class="tabular-nums text-muted {className}">{#each node.words as word, index (index)}{#if index > 0}{', '}{/if}{#if index === 0 && node.isNew}<span class="font-semibold text-accent-ink" data-tree-new><svg class="mr-1 inline-block h-2 w-2 align-baseline" viewBox="0 0 8 8" fill="currentColor" aria-hidden="true"><path d="M4 0 8 4 4 8 0 4Z" /></svg>{word}</span>{:else}{word}{/if}{/each}</span>
