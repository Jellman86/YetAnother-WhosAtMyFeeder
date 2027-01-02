<script lang="ts">
    import { onMount } from 'svelte';
    import { elbowPath } from '../../taxonomy/tree-layout';
    import { branchPlan, type MeasureLabel } from '../../taxonomy/visitor-geometry';
    import TaxonNameText from '../TaxonNameText.svelte';
    import TreeNode from './TreeNode.svelte';
    import TreePhoto from './TreePhoto.svelte';
    import TreeWords from './TreeWords.svelte';
    import type { TreeLayoutEvents, TreeNodeView } from './tree-node-view';

    /**
     * The branches: classes, orders and families in line, and every animal in the last column with its
     * photograph. A group's name sits on its own branch, which passes behind it. Short of room the
     * drawing scrolls sideways inside itself; the page never does.
     */
    interface Props extends TreeLayoutEvents {
        nodes: TreeNodeView[];
        links: readonly { from: string; to: string }[];
        columns: readonly string[];
        rows: number;
        /** The width there is, in rem, and one rem in pixels. */
        room: number;
        unit: number;
        tabStop: string | null;
    }

    let { nodes, links, columns, rows, room, unit, tabStop, onchoose, onfocus }: Props = $props();

    /** Room for a name on two lines with its visits beneath, and never under a 44px target. */
    const rowHeight = $derived(Math.max(3.5, 46 / unit));

    // Names are measured in the typeface and the text size the reader chose, whatever the language.
    // Bold, because the ones on a lit branch are, and lighting one must not move it.
    let sample = $state<HTMLElement | null>(null);
    let typefaces = $state(0);
    onMount(() => {
        const remeasure = (): void => void (typefaces += 1);
        document.fonts.addEventListener('loadingdone', remeasure);
        return () => document.fonts.removeEventListener('loadingdone', remeasure);
    });
    const measure = $derived.by((): MeasureLabel => {
        void typefaces;
        const pen = document.createElement('canvas').getContext('2d');
        const drawn = sample ? getComputedStyle(sample) : null;
        const widthAt = (weight: number) => (text: string): number => {
            if (!pen || !drawn) return text.length * 0.45;
            pen.font = `${weight} ${drawn.fontSize} ${drawn.fontFamily}`;
            return pen.measureText(text).width / unit;
        };
        return { name: widthAt(700), detail: widthAt(400) };
    });
    const plan = $derived(
        branchPlan(
            columns,
            nodes.map(({ id, parentId, column, tip, names, counted, words }) => ({ id, parentId, column, tip, name: names.primary.text, detail: counted ? words.join(', ') : null })),
            room,
            measure
        )
    );
    const height = $derived(rows * rowHeight);
    const byId = $derived(new Map(nodes.map((node) => [node.id, node])));

    const NOWHERE = { x: 0, parts: 0, width: 0 };
    const place = (node: TreeNodeView) => plan.places.get(node.id) ?? NOWHERE;
    const y = (row: number): number => (row + 0.5) * rowHeight;

    interface Branch {
        id: string;
        d: string;
        path: TreeNodeView['light']['path'];
        dimmed: boolean;
    }

    const branches = $derived.by((): Branch[] => {
        // Where the trunk meets the drawing: halfway between the first branch and the last.
        const tops = nodes.filter((node) => node.parentId === null);
        const trunkRow = tops.length > 0 ? (tops[0].row + tops[tops.length - 1].row) / 2 : 0;
        const drawn = links.flatMap(({ from, to }): Branch[] => {
            const child = byId.get(to);
            if (!child) return [];
            const parent = byId.get(from);
            const start = parent ? { x: place(parent).x, y: y(parent.row) } : { x: 0.25, y: y(trunkRow) };
            const junction = parent ? place(parent).parts - start.x : 0;
            const end = { x: place(child).x, y: y(child.row) };
            return [{ id: to, d: elbowPath(start, end, junction), path: child.light.path, dimmed: child.light.dimmed }];
        });
        // Lit branches are drawn last, so a quiet one never crosses over them.
        return drawn.sort((a, b) => Number(a.path !== null) - Number(b.path !== null));
    });

    const stroke = (branch: Branch): string =>
        branch.path === 'first' ? 'stroke-accent-line' : branch.path === 'second' ? 'stroke-series-3' : branch.path === 'both' ? 'stroke-strong' : branch.dimmed ? 'stroke-line' : 'stroke-line-strong';
</script>

<!-- Room for the focus ring and the chosen ring, which the scrolling frame would otherwise cut. -->
<div class="relative overflow-x-auto overscroll-x-contain p-1" data-tree-scroller>
    <span bind:this={sample} class="invisible absolute text-xs" aria-hidden="true"></span>
    <div class="relative" style:width="{plan.width}rem" style:height="{height}rem">
        <svg class="pointer-events-none absolute inset-0 h-full w-full" viewBox="0 0 {plan.width} {height}" fill="none" aria-hidden="true">
            {#each branches as branch (branch.id)}
                <path
                    d={branch.d}
                    class={stroke(branch)}
                    stroke-width={branch.path ? 0.18 : 0.1}
                    stroke-dasharray={branch.path === 'second' ? '0.5 0.3' : undefined}
                    stroke-linejoin="round"
                    data-tree-branch={branch.path ?? 'plain'}
                />
            {/each}
        </svg>
        {#each nodes as node (node.id)}
            {@const { light } = node}
            {#if node.tip}
                <TreeNode
                    {node}
                    {tabStop}
                    {onchoose}
                    {onfocus}
                    class="absolute flex min-h-11 -translate-y-1/2 items-center gap-2.5 rounded-xl bg-surface py-0.5 pr-2 hover:bg-surface-raised"
                    style="left:{place(node).x}rem;top:{y(node.row)}rem;width:{place(node).width}rem"
                >
                    <TreePhoto record={node.item.record} url={node.photo} {light} size={2.75} />
                    <span class="flex min-w-0 flex-col">
                        <TaxonNameText name={node.names.primary} class="line-clamp-2 text-sm leading-tight {light.chosen ? 'font-bold text-strong' : light.dimmed ? 'text-muted' : 'font-medium text-strong'}" />
                        <TreeWords {node} class="truncate text-xs" />
                    </span>
                </TreeNode>
            {:else}
                <TreeNode
                    {node}
                    {tabStop}
                    {onchoose}
                    {onfocus}
                    class="absolute flex min-h-11 -translate-y-1/2 items-center rounded-lg"
                    style="left:{place(node).x}rem;top:{y(node.row)}rem;max-width:{place(node).width}rem"
                >
                    <span
                        class="flex flex-col rounded-lg px-1.5 py-0.5
                            {light.chosen ? 'bg-accent-soft outline-2 outline-accent-line' : light.shared ? 'bg-surface outline-3 outline-strong' : 'bg-surface hover:bg-surface-raised'}"
                    >
                        <TaxonNameText
                            name={node.names.primary}
                            class="text-xs leading-tight wrap-break-word {light.dimmed ? 'text-muted' : light.path || node.item.taxon.rank === 'class' ? 'font-bold text-strong' : 'font-medium text-ink'}"
                        />
                        {#if node.counted}<TreeWords {node} class="whitespace-nowrap text-xs leading-tight" />{/if}
                    </span>
                </TreeNode>
            {/if}
        {/each}
    </div>
</div>
