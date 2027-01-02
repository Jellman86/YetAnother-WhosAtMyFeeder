<script lang="ts">
    import { fanLinkPath, fanPoint } from '../../taxonomy/tree-layout';
    import { FAN_SWEEP, fanPlan } from '../../taxonomy/visitor-geometry';
    import TaxonNameText from '../TaxonNameText.svelte';
    import TreeNode from './TreeNode.svelte';
    import TreePhoto from './TreePhoto.svelte';
    import type { TreeLayoutEvents, TreeNodeView } from './tree-node-view';

    /**
     * The fan: the same tree bent round its root, with every animal on the rim and its name running
     * outwards. A group is a dot on its own ring. The first ring is named; another group is named when
     * it is chosen, when it is where two animals meet, and under the pointer or the focus, because all
     * of them at once could not be read.
     */
    interface Props extends TreeLayoutEvents {
        nodes: TreeNodeView[];
        links: readonly { from: string; to: string }[];
        columns: readonly string[];
        rows: number;
        room: number;
        tabStop: string | null;
    }

    let { nodes, links, columns, rows, room, tabStop, onchoose, onfocus }: Props = $props();

    /** A name takes two lines where its neighbours leave it the room, and otherwise one long one. */
    const TWO_LINES = { label: 8, spacing: 2.5 };
    const ONE_LINE = { label: 12 };
    const broken = $derived(fanPlan({ rows, room, label: TWO_LINES.label }).spacing >= TWO_LINES.spacing);
    const label = $derived(broken ? TWO_LINES.label : ONE_LINE.label);
    const plan = $derived(fanPlan({ rows, room, label }));
    const ring = $derived(plan.radius / Math.max(1, columns.length - 1));
    const photo = $derived(Math.min(3, plan.spacing - 0.25));
    const byId = $derived(new Map(nodes.map((node) => [node.id, node])));
    const centre = $derived({ x: plan.size / 2, y: plan.size / 2 });
    const at = (node: TreeNodeView) => fanPoint({ depth: node.column, row: node.row }, rows, ring, FAN_SWEEP);

    // A fan too wide for its frame opens on its middle, where the root is.
    let frame = $state<HTMLElement | null>(null);
    $effect(() => {
        void plan.size;
        if (frame) frame.scrollLeft = (frame.scrollWidth - frame.clientWidth) / 2;
    });

    /** The gap at the foot holds no animal, so the frame stops at the lowest one. */
    const height = $derived(
        Math.min(plan.size, centre.y + Math.max(2, ...nodes.map((node) => at(node).y * (node.tip ? (plan.radius + label) / Math.max(1, plan.radius) : 1))) + 1.5)
    );

    const branches = $derived(
        links
            .flatMap(({ from, to }) => {
                const child = byId.get(to);
                if (!child) return [];
                const parent = byId.get(from);
                const start = { depth: parent?.column ?? 0, row: parent?.row ?? child.row };
                return [
                    {
                        id: to,
                        d: fanLinkPath(start, { depth: child.column, row: child.row }, rows, ring, FAN_SWEEP, centre),
                        path: child.light.path,
                        dimmed: child.light.dimmed
                    }
                ];
            })
            .sort((a, b) => Number(a.path !== null) - Number(b.path !== null))
    );
    const stroke = (path: TreeNodeView['light']['path'], dimmed: boolean): string =>
        path === 'first' ? 'stroke-accent-line' : path === 'second' ? 'stroke-series-3' : path === 'both' ? 'stroke-strong' : dimmed ? 'stroke-line' : 'stroke-line-strong';
    const dot = (light: TreeNodeView['light']): string =>
        light.chosen
            ? 'bg-accent-line outline-3 outline-offset-2 outline-accent-line'
            : light.shared
              ? 'bg-strong outline-3 outline-offset-2 outline-strong'
              : light.path === 'first'
                ? 'bg-accent-line'
                : light.path === 'second'
                  ? 'border-2 border-dashed border-series-3 bg-surface'
                  : light.path === 'both'
                    ? 'bg-strong'
                    : light.dimmed
                      ? 'border border-line-strong bg-surface'
                      : 'bg-line-strong';

    /** A name on the left of the fan is turned over, so none is read upside down. */
    function tipStyle(node: TreeNodeView): { outer: string; upright: string; left: boolean } {
        const point = at(node);
        const left = Math.cos(point.angle) < 0;
        const turn = left ? point.angle + Math.PI : point.angle;
        const half = photo / 2;
        const place = `left:${centre.x + point.x}rem;top:${centre.y + point.y}rem;max-width:${label + half}rem`;
        const origin = left ? `calc(100% - ${half}rem) 50%` : `${half}rem 50%`;
        const shift = left ? `translate(calc(-100% + ${half}rem),-50%)` : `translate(-${half}rem,-50%)`;
        return { outer: `${place};transform-origin:${origin};transform:${shift} rotate(${turn}rad)`, upright: `transform:rotate(${-turn}rad)`, left };
    }
</script>

<div bind:this={frame} class="overflow-x-auto overscroll-x-contain p-1" data-tree-scroller>
    <div class="relative mx-auto" style:width="{plan.size}rem" style:height="{height}rem">
        <svg class="pointer-events-none absolute inset-0 h-full w-full" viewBox="0 0 {plan.size} {height}" fill="none" aria-hidden="true">
            {#each branches as branch (branch.id)}
                <path
                    d={branch.d}
                    class={stroke(branch.path, branch.dimmed)}
                    stroke-width={branch.path ? 0.18 : 0.1}
                    stroke-dasharray={branch.path === 'second' ? '0.5 0.3' : undefined}
                    data-tree-branch={branch.path ?? 'plain'}
                />
            {/each}
        </svg>
        {#each nodes as node (node.id)}
            {@const { light } = node}
            {#if node.tip}
                {@const placed = tipStyle(node)}
                <TreeNode {node} {tabStop} {onchoose} {onfocus} class="absolute flex items-center gap-1.5 rounded-full {placed.left ? 'flex-row-reverse text-right' : ''}" style={placed.outer}>
                    <span style={placed.upright}><TreePhoto record={node.item.record} url={node.photo} {light} size={photo} /></span>
                    <TaxonNameText name={node.names.primary} class="{broken ? 'line-clamp-2' : 'truncate'} px-1 text-xs leading-tight {light.chosen ? 'font-bold text-strong' : light.dimmed ? 'text-muted' : 'text-ink'}" />
                </TreeNode>
            {:else}
                {@const point = at(node)}
                <TreeNode
                    {node}
                    {tabStop}
                    {onchoose}
                    {onfocus}
                    class="group absolute grid h-6 w-6 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full hover:z-10 focus-visible:z-10 {light.chosen || light.shared ? 'z-10' : ''}"
                    style="left:{centre.x + point.x}rem;top:{centre.y + point.y}rem"
                >
                    <span class="h-2.5 w-2.5 rounded-full {dot(light)}"></span>
                    <span
                        class="pointer-events-none absolute left-1/2 w-max max-w-40 -translate-x-1/2 rounded-md border border-line bg-surface px-1.5 py-0.5 text-center text-2xs font-semibold text-strong shadow-sm
                            {point.y > 0 ? 'top-full mt-0.5' : 'bottom-full mb-0.5'}
                            {light.chosen || light.shared || node.level === 1 ? '' : 'hidden group-hover:block group-focus-visible:block'}"
                        data-tree-fan-label
                    >
                        <TaxonNameText name={node.names.primary} />
                    </span>
                </TreeNode>
            {/if}
        {/each}
    </div>
</div>
