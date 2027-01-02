<script lang="ts">
    import Separator from './Separator.svelte';
    import DialogHeader from './ui/DialogHeader.svelte';
    import Segmented from './ui/Segmented.svelte';
    import { onMount, tick } from 'svelte';
    import { _ } from 'svelte-i18n';
    import {
        fetchTaxonChildren,
        fetchTaxonLineage,
        fetchTaxonSearch,
        type Taxon,
        type TaxonSearchHit
    } from '../api/taxonomy';
    import { buildTreeLineage, extractSearchHighlight } from '../taxonomy/lineage-model';
    import { currentNamingStyle } from '../taxonomy/naming-style';
    import { taxonNames, type NamePart, withRecordName } from '../taxonomy/nomenclature';
    import { createSearchRevealController } from '../taxonomy/search-reveal';
    import { elbowPath, fanLinkPath, fanPoint, layoutTree, type PlacedNode } from '../taxonomy/tree-layout';
    import { nodeMarker, visibleTree, type BranchState, type NodeMarker, type TreeItem } from '../taxonomy/tree-model';
    import { heardCount, ownPhoto } from '../taxonomy/taxon-facts';
    import { outlineGuides, treeKeyAction } from '../taxonomy/tree-navigation';
    import type { TaxonFactsStore } from '../utils/taxon-facts.svelte';
    import { portal } from '../utils/portal';
    import { registerModalHistory } from '../utils/modal-history';
    import { isHoverPointer, isKeyboardFocus, TaxonPeek } from '../utils/taxon-peek.svelte';
    import TaxonCard from './TaxonCard.svelte';
    import TaxonMarker from './TaxonMarker.svelte';
    import TaxonNameText from './TaxonNameText.svelte';
    import { logger } from '../utils/logger';

    /**
     * The full family tree for one bird or animal, drawn as a cladogram: each rank in its own column,
     * named at the top, and right-angled branches. The fan and an indented outline are other views of
     * the same data, and all three are one ARIA tree that the arrow keys move through.
     *
     * It opens on the path from the class down to the subject (at whatever rank it was identified),
     * every rank on it expanded. An open branch shows the taxa on that path, any active search match's
     * path, and those seen at this feeder, and sums the rest in one node that opens them all. Branches
     * load as they open, so the catalogue never loads at once. Searching by common, scientific, or
     * synonym name expands the match's branch and highlights it without losing the selected bird.
     */
    interface Props {
        /** The subject's lineage, root first, as the lineage route returns it. */
        lineage: Taxon[];
        /** What this install recorded of each taxon, shared with the record that opened the tree. */
        facts: TaxonFactsStore;
        /** A Garden animal: its catalogue is the model's animals, so a group's size is not a worldwide count. */
        subject?: 'bird' | 'animal';
        onclose: () => void;
    }

    let { lineage, facts, subject = 'bird', onclose }: Props = $props();

    onMount(() => registerModalHistory(() => onclose()));

    type Mode = 'tree' | 'fan' | 'outline';
    const MODE_KEY = 'yawamf_family_tree_mode';
    let mode = $state<Mode>('tree');

    const style = $derived(currentNamingStyle());
    const treeLineage = $derived(buildTreeLineage(lineage));
    const root = $derived(treeLineage.root);
    const above = $derived(treeLineage.above);
    const pathTaxa = $derived(treeLineage.pathTaxa);
    const path = $derived(new Set(pathTaxa.map((taxon) => taxon.taxon_id)));
    const current = $derived(treeLineage.current);
    const currentNames = $derived(current ? taxonNames(current, style) : null);

    let branches = $state.raw<Map<number, BranchState>>(new Map());
    let expanded = $state.raw<Set<number>>(new Set());
    let failed = $state(false);
    // One card for the whole tree: a species' reference photo, any group's size and what was seen of it.
    const peek = new TaxonPeek();

    // In-tree search state: highlights a matched taxon and expands its path without replacing `current`.
    let searchQuery = $state('');
    let searchOpen = $state(false);
    let searchLoading = $state(false);
    let searchError = $state<string | null>(null);
    let searchResults = $state.raw<TaxonSearchHit[]>([]);
    let searchTruncated = $state(false);
    let activeResultIndex = $state(-1);
    let highlightedId = $state<number | null>(null);
    let highlightedPath = $state.raw<ReadonlySet<number>>(new Set());
    let highlightedTaxon = $state.raw<Taxon | null>(null);
    let searchNotice = $state<string | null>(null);
    let searchInput = $state<HTMLInputElement | null>(null);
    let searchBox = $state<HTMLElement | null>(null);
    let lastSearchPointer = { x: -1, y: -1 };
    const searchReveal = createSearchRevealController();
    const highlightedNames = $derived(highlightedTaxon ? taxonNames(highlightedTaxon, style) : null);

    function setBranch(id: number, change: Partial<BranchState>): void {
        const next = new Map(branches);
        next.set(id, { children: null, showAll: false, loading: false, ...next.get(id), ...change });
        branches = next;
    }

    async function load(id: number): Promise<void> {
        if (branches.get(id)?.children || branches.get(id)?.loading) return;
        setBranch(id, { loading: true });
        try {
            const response = await fetchTaxonChildren(id);
            // A branch arrives with the catalogue's names. The bird this tree is about keeps the name
            // its record gave it, in the node as in the title, so one bird is never named two ways.
            const children = current ? [...withRecordName(response.children, current.scientific_name, current.name)] : response.children;
            setBranch(id, { children, loading: false });
            // The facts of what the branch shows when it opens; the rest when "more" opens it all.
            facts.request(
                response.children
                    .filter(
                        (child) =>
                            path.has(child.taxon_id) ||
                            highlightedPath.has(child.taxon_id) ||
                            (child.seen_species ?? 0) > 0 ||
                            (child.seen_count ?? 0) > 0
                    )
                    .map((child) => child.taxon_id)
            );
        } catch (error) {
            logger.warn('Family tree branch unavailable', { taxon: id, error });
            setBranch(id, { loading: false });
            failed = true;
        }
    }

    function toggle(taxon: Taxon): void {
        if (taxon.rank === 'species') return;
        const next = new Set(expanded);
        if (next.has(taxon.taxon_id)) {
            next.delete(taxon.taxon_id);
        } else {
            next.add(taxon.taxon_id);
            void load(taxon.taxon_id);
        }
        expanded = next;
    }

    $effect(() => {
        const trimmed = searchQuery.trim();
        const scopeRoot = root?.taxon_id ?? null;
        if (!trimmed) {
            searchResults = [];
            searchTruncated = false;
            searchLoading = false;
            searchError = null;
            activeResultIndex = -1;
            return;
        }
        const controller = new AbortController();
        searchLoading = true;
        searchError = null;
        searchResults = [];
        searchTruncated = false;
        activeResultIndex = -1;
        const timer = setTimeout(() => {
            fetchTaxonSearch(trimmed, { rootId: scopeRoot, limit: 15, signal: controller.signal })
                .then((response) => {
                    if (controller.signal.aborted) return;
                    searchResults = response.results;
                    searchTruncated = response.truncated;
                    activeResultIndex = response.results.length > 0 ? 0 : -1;
                    searchLoading = false;
                })
                .catch((error) => {
                    if (controller.signal.aborted) return;
                    logger.warn('Family tree search unavailable', { query: trimmed, error });
                    searchResults = [];
                    searchTruncated = false;
                    searchLoading = false;
                    searchError = $_('taxonomy.search_failed', { default: 'Search could not load.' });
                });
        }, 250);
        return () => {
            clearTimeout(timer);
            controller.abort();
        };
    });

    async function revealSearchHit(hit: TaxonSearchHit): Promise<void> {
        const rootId = root?.taxon_id;
        if (rootId == null) return;
        peek.close();
        searchOpen = false;
        searchNotice = null;
        await searchReveal.reveal({
            load: async (signal) => {
                const response = await fetchTaxonLineage(hit.taxon.taxon_id, signal);
                return extractSearchHighlight(response.lineage, rootId);
            },
            apply: async (highlight) => {
                if (!highlight) {
                    searchNotice = $_('taxonomy.search_outside_tree', {
                        default: 'That taxon belongs to another branch outside this tree.'
                    });
                    return false;
                }
                highlightedId = highlight.targetId;
                highlightedPath = highlight.pathIds;
                highlightedTaxon = hit.taxon;
                const nextExpanded = new Set(expanded);
                for (const ancestorId of highlight.ancestorsToExpand) {
                    nextExpanded.add(ancestorId);
                }
                expanded = nextExpanded;
                facts.request([...highlight.pathIds]);
                await Promise.all(highlight.ancestorsToExpand.map((ancestorId) => load(ancestorId)));
                await tick();
                return true;
            },
            focus: async (highlight) => {
                if (!highlight) return;
                const targetNodeId = `taxon:${highlight.targetId}`;
                centreOnNode(targetNodeId);
                await focusNode(targetNodeId);
            },
            onError: (error) => {
                logger.warn('Family tree search target unavailable', { taxon: hit.taxon.taxon_id, error });
                searchNotice = $_('taxonomy.search_failed', { default: 'Search could not load.' });
            }
        });
    }

    function clearSearchInput(): void {
        searchReveal.cancel();
        searchQuery = '';
        searchResults = [];
        searchTruncated = false;
        searchError = null;
        searchNotice = null;
        searchOpen = false;
        activeResultIndex = -1;
        searchInput?.focus();
    }

    function clearHighlight(): void {
        searchReveal.cancel();
        highlightedId = null;
        highlightedPath = new Set();
        highlightedTaxon = null;
        searchNotice = null;
    }

    async function returnToSelected(): Promise<void> {
        searchReveal.cancel();
        if (!current) return;
        const ancestors = pathTaxa.slice(0, -1).map((taxon) => taxon.taxon_id);
        const missing = ancestors.filter((id) => !expanded.has(id));
        if (missing.length > 0) {
            const nextExpanded = new Set(expanded);
            for (const id of missing) nextExpanded.add(id);
            expanded = nextExpanded;
            await Promise.all(missing.map((id) => load(id)));
            await tick();
        }
        const targetNodeId = `taxon:${current.taxon_id}`;
        centreOnNode(targetNodeId);
        await focusNode(targetNodeId);
    }

    function moveSearchSelection(step: number): void {
        if (searchLoading || searchResults.length === 0) return;
        searchOpen = true;
        const count = searchResults.length;
        const base = activeResultIndex < 0 ? (step > 0 ? -1 : 0) : activeResultIndex;
        activeResultIndex = (base + step + count) % count;
        void tick().then(() => {
            document
                .getElementById(`family-tree-search-option-${activeResultIndex}`)
                ?.scrollIntoView({ block: 'nearest' });
        });
    }

    function onSearchKey(event: KeyboardEvent): void {
        if (event.key === 'Escape') {
            if (searchOpen) {
                event.preventDefault();
                event.stopPropagation();
                searchOpen = false;
            }
            return;
        }
        if (event.key === 'ArrowDown') {
            if (!searchLoading && searchResults.length > 0) {
                event.preventDefault();
                moveSearchSelection(1);
            }
            return;
        }
        if (event.key === 'ArrowUp') {
            if (!searchLoading && searchResults.length > 0) {
                event.preventDefault();
                moveSearchSelection(-1);
            }
            return;
        }
        if (event.key === 'Enter' && searchOpen) {
            if (event.isComposing || event.keyCode === 229) return;
            event.preventDefault();
            if (!searchLoading && searchResults.length > 0) {
                const chosen = searchResults[activeResultIndex >= 0 ? activeResultIndex : 0];
                if (chosen) void revealSearchHit(chosen);
            }
        }
    }

    const layout = $derived(
        root
            ? layoutTree(
                  visibleTree({
                      root,
                      branches,
                      expanded,
                      path,
                      currentId: current?.taxon_id ?? null,
                      highlightedId,
                      highlightedPath
                  })
              )
            : null
    );
    const nodes = $derived(layout?.nodes ?? []);
    const byId = $derived(new Map(nodes.map((node) => [node.id, node])));
    // A node with branches leaving it; the rest are tips, labelled beyond their node.
    const branching = $derived(new Set((layout?.links ?? []).map((link) => link.from)));
    const guides = $derived(outlineGuides(nodes));
    const navigable = $derived(
        nodes.map((node) => ({
            id: node.id,
            parentId: node.parentId,
            depth: node.depth,
            expandable: node.data.kind === 'taxon' && node.data.expandable,
            expanded: node.data.kind === 'taxon' && node.data.expanded
        }))
    );

    // Geometry in rem, drawn at the root size, so the tree grows with the reader's text size.
    let unit = $state(16);
    const COLUMN = 18.5;
    const ROW = 4.75;
    const JUNCTION = 1;
    // Room left of the root for its label, above the first row for the rank headings, and right
    // of the deepest tips for theirs.
    const LEAD = 17;
    const HEADING = 2.25;
    const INSET = 2.6;
    const TIP = 18;
    const RING = 8;
    const FAN_LABEL = 13;

    const treeSize = $derived(
        layout
            ? { width: (LEAD + layout.depth * COLUMN + TIP) * unit, height: (HEADING + INSET * 2 + (layout.rows - 1) * ROW) * unit }
            : { width: 0, height: 0 }
    );
    const fanRadius = $derived(layout ? (layout.depth * RING + 2) * unit : 0);
    const fanCentre = $derived({ x: fanRadius + FAN_LABEL * unit, y: fanRadius });
    // A few open branches would splay round the whole circle; the fan widens as rows are added.
    const fanSweep = $derived(Math.min(Math.PI * 1.6, Math.max(Math.PI * 0.6, (layout?.rows ?? 1) * 0.3)));

    function position(node: { depth: number; row: number }): { x: number; y: number } {
        if (mode === 'fan' && layout) {
            const point = fanPoint(node, layout.rows, RING * unit, fanSweep);
            return { x: fanCentre.x + point.x, y: fanCentre.y + point.y };
        }
        return { x: (LEAD + node.depth * COLUMN) * unit, y: (HEADING + INSET + node.row * ROW) * unit };
    }

    function onPath(node: PlacedNode<TreeItem> | undefined): boolean {
        return node?.data.kind === 'taxon' && node.data.onPath;
    }

    function onHighlighted(node: PlacedNode<TreeItem> | undefined): boolean {
        return node?.data.kind === 'taxon' && node.data.onHighlightedPath;
    }

    // Branches off the path first, highlighted path above plain, and current bird's path on top.
    const links = $derived(
        [...(layout?.links ?? [])].sort((a, b) => {
            const aNode = byId.get(a.to);
            const bNode = byId.get(b.to);
            const aWeight = onPath(aNode) ? 2 : onHighlighted(aNode) ? 1 : 0;
            const bWeight = onPath(bNode) ? 2 : onHighlighted(bNode) ? 1 : 0;
            return aWeight - bWeight;
        })
    );

    function linkPath(fromId: string, toId: string): string {
        const from = byId.get(fromId);
        const to = byId.get(toId);
        if (!from || !to || !layout) return '';
        if (mode === 'fan') return fanLinkPath(from, to, layout.rows, RING * unit, fanSweep, fanCentre);
        return elbowPath(position(from), position(to), JUNCTION * unit);
    }

    // The rank each column holds, named once at its head instead of beside every node.
    const columnHeadings = $derived(
        Array.from({ length: (layout?.depth ?? -1) + 1 }, (_unused, depth) => {
            const ranks = [...new Set(nodes.filter((node) => node.depth === depth && node.data.kind === 'taxon').map((node) => (node.data.kind === 'taxon' ? node.data.taxon.rank : '')))];
            return { depth, label: ranks.map((rank) => $_(`taxonomy.rank.${rank}`, { default: rank })).join(' / ') };
        })
    );

    function markerFor(item: TreeItem): NodeMarker {
        return nodeMarker(item, true);
    }

    // A thumbnail that failed to load leaves the node as a marker alone.
    let brokenPhotos = $state.raw<ReadonlySet<string>>(new Set());
    function photoFor(taxon: Taxon): string | null {
        if (taxon.rank !== 'species') return null;
        const photo = ownPhoto(facts.get(taxon.taxon_id));
        return photo && !brokenPhotos.has(photo.url) ? photo.url : null;
    }
    function broke(url: string): void {
        brokenPhotos = new Set([...brokenPhotos, url]);
    }

    function heardHere(taxon: Taxon): boolean {
        return taxon.rank === 'species' && heardCount(facts.get(taxon.taxon_id)) !== null;
    }

    function rankLabel(rank: string): string {
        return $_(`taxonomy.rank.${rank}`, { default: rank });
    }

    /**
     * The same count on every node: a group's size and what was seen of it, a species' visits once
     * its facts arrive. An animal's group is counted only by what was seen: its catalogue is the
     * model's animals, not the world's.
     */
    function countText(taxon: Taxon): string | null {
        if (taxon.rank === 'species') {
            const entry = facts.get(taxon.taxon_id);
            const visits = entry?.state === 'ready' ? entry.facts.visits : 0;
            return visits > 0 ? $_('taxonomy.visits_count', { values: { count: visits }, default: '{count, plural, one {# visit} other {# visits}}' }) : null;
        }
        if ((taxon.seen_species ?? 0) === 0 && (taxon.seen_count ?? 0) > 0) {
            const entry = facts.get(taxon.taxon_id);
            const visits = entry?.state === 'ready' && entry.facts.visits > 0 ? entry.facts.visits : (taxon.seen_count ?? 0);
            return $_('taxonomy.visits_count', { values: { count: visits }, default: '{count, plural, one {# visit} other {# visits}}' });
        }
        if (subject === 'animal') {
            return (taxon.seen_species ?? 0) > 0
                ? $_('taxonomy.animal_seen', { values: { seen: taxon.seen_species }, default: '{seen, plural, =0 {None seen here} one {# seen here} other {# seen here}}' })
                : null;
        }
        if (taxon.species_count == null) return null;
        return $_('taxonomy.node_counts', {
            values: { total: taxon.species_count, seen: taxon.seen_species ?? 0 },
            default: '{total, plural, one {# species} other {# species}}, {seen} seen here'
        });
    }

    function moreLabel(hidden: number): string {
        return $_('taxonomy.more', { values: { count: hidden }, default: '{count} more' });
    }

    function ariaFor(item: TreeItem): string {
        if (item.kind === 'more') return moreLabel(item.hidden);
        const names = taxonNames(item.taxon, style);
        const parts = [names.primary.text, rankLabel(item.taxon.rank)];
        if (names.secondary) parts.splice(1, 0, names.secondary.text);
        const counts = countText(item.taxon);
        if (counts) parts.push(counts);
        if (heardHere(item.taxon)) parts.push($_('taxonomy.heard_node_aria', { default: 'heard by BirdNET' }));
        if (item.current) {
            parts.push(subject === 'animal'
                ? $_('taxonomy.this_animal', { default: 'this animal' })
                : $_('taxonomy.this_bird', { default: 'this bird' }));
        } else if (item.highlighted) {
            parts.push($_('taxonomy.search_match_aria', { default: 'search match' }));
        }
        return parts.join(', ');
    }

    // Roving focus: one node of the tree takes Tab, and the arrow keys move it.
    let focusedId = $state<string | null>(null);
    const tabStop = $derived.by(() => {
        if (focusedId && byId.has(focusedId)) return focusedId;
        const bird = current ? `taxon:${current.taxon_id}` : null;
        if (bird && byId.has(bird)) return bird;
        return nodes[0]?.id ?? null;
    });

    let scroller = $state<HTMLElement | null>(null);
    let dialog = $state<HTMLElement | null>(null);

    async function focusNode(id: string): Promise<void> {
        focusedId = id;
        await tick();
        const el = scroller?.querySelector<HTMLElement | SVGElement>(`[data-tree-id="${CSS.escape(id)}"]`);
        el?.focus();
        if (mode === 'outline' && el instanceof HTMLElement) {
            el.scrollIntoView({ block: 'nearest' });
        }
    }

    /** The card points at a node's marker, not at its whole click target, which reaches out over the label. */
    function cardAnchor(node: Element): Element {
        return node.querySelector('[data-tree-anchor]') ?? node;
    }

    function activate(node: PlacedNode<TreeItem>, element: Element, fromKeyboard: boolean): void {
        const item = node.data;
        if (item.kind === 'more') {
            const before = new Set(nodes.map((each) => each.id));
            setBranch(item.parentId, { showAll: true });
            facts.request((branches.get(item.parentId)?.children ?? []).map((child) => child.taxon_id));
            // The "more" node is gone once the branch is open, so focus moves to the first taxon it held.
            if (fromKeyboard) {
                void tick().then(() => {
                    const first = nodes.find((each) => !before.has(each.id));
                    if (first) void focusNode(first.id);
                });
            }
        } else if (item.taxon.rank === 'species') {
            // A species has nothing beneath it to open, so selecting it shows its card.
            peek.toggle(item.taxon, item.current, cardAnchor(element));
        } else {
            peek.close();
            toggle(item.taxon);
        }
    }

    function onNodeKey(event: KeyboardEvent, node: PlacedNode<TreeItem>): void {
        if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            activate(node, event.currentTarget as Element, true);
            return;
        }
        const action = treeKeyAction(navigable, node.id, event.key);
        if (!action) return;
        event.preventDefault();
        if (action.kind === 'focus') {
            void focusNode(action.id);
            return;
        }
        const target = byId.get(action.id)?.data;
        if (target?.kind === 'taxon') toggle(target.taxon);
    }

    function peekHover(event: PointerEvent, item: TreeItem): void {
        if (searchOpen) return;
        if (item.kind === 'taxon' && isHoverPointer(event)) peek.hover(item.taxon, item.current, cardAnchor(event.currentTarget as Element));
    }

    function peekFocus(event: FocusEvent, node: PlacedNode<TreeItem>): void {
        focusedId = node.id;
        if (node.data.kind === 'taxon' && isKeyboardFocus(event.currentTarget)) peek.focus(node.data.taxon, node.data.current, cardAnchor(event.currentTarget as Element));
    }

    function centreOnNode(id: string): void {
        if (!scroller || !layout) return;
        const node = byId.get(id);
        if (!node) return;
        if (mode === 'outline') {
            const el = scroller.querySelector<HTMLElement>(`[data-tree-id="${CSS.escape(id)}"]`);
            el?.scrollIntoView({ block: 'center' });
            return;
        }
        const point = position(node);
        scroller.scrollTo({ left: Math.max(0, point.x - scroller.clientWidth / 2), top: Math.max(0, point.y - scroller.clientHeight / 2) });
    }

    function centreOnBird(): void {
        if (!current) return;
        centreOnNode(`taxon:${current.taxon_id}`);
    }

    function setMode(next: Mode): void {
        peek.close();
        mode = next;
        try {
            localStorage.setItem(MODE_KEY, next);
        } catch {
            // A private window keeps the choice for this visit only.
        }
        void tick().then(() => {
            if (highlightedId !== null) centreOnNode(`taxon:${highlightedId}`);
            else centreOnBird();
        });
    }

    function onKey(event: KeyboardEvent): void {
        if (event.key === 'Escape') {
            event.stopPropagation();
            // Search dropdown closes first, then an open card, then the tree.
            if (searchOpen) searchOpen = false;
            else if (peek.anchor) peek.close();
            else onclose();
        }
    }

    function onOutsidePointer(event: PointerEvent): void {
        if (!searchOpen) return;
        const target = event.target;
        if (target instanceof Node && searchBox?.contains(target)) return;
        searchOpen = false;
    }

    function measureUnit(): void {
        unit = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    }

    onMount(() => {
        measureUnit();
        try {
            const saved = localStorage.getItem(MODE_KEY);
            if (saved === 'tree' || saved === 'fan' || saved === 'outline') mode = saved;
            // A phone has no room for a sideways tree: until the reader picks a layout, it opens as the outline.
            else if (window.matchMedia('(max-width: 639px)').matches) mode = 'outline';
        } catch {
            // Default view.
        }
        expanded = new Set(pathTaxa.filter((taxon) => taxon.rank !== 'species').map((taxon) => taxon.taxon_id));
        facts.request(pathTaxa.map((taxon) => taxon.taxon_id));
        void Promise.all([...expanded].map((id) => load(id))).then(() => tick().then(centreOnBird));
        dialog?.focus();
        window.addEventListener('keydown', onKey, true);
        window.addEventListener('resize', measureUnit);
        document.addEventListener('pointerdown', onOutsidePointer, true);
        return () => {
            searchReveal.cancel();
            window.removeEventListener('keydown', onKey, true);
            window.removeEventListener('resize', measureUnit);
            document.removeEventListener('pointerdown', onOutsidePointer, true);
        };
    });

    const MODES: Mode[] = ['tree', 'fan', 'outline'];
    function modeLabel(value: Mode): string {
        if (value === 'tree') return $_('taxonomy.layout_tree', { default: 'Tree' });
        if (value === 'fan') return $_('taxonomy.layout_fan', { default: 'Fan' });
        return $_('taxonomy.layout_outline', { default: 'Outline' });
    }

    const LEGEND_MARKERS: Record<'current' | 'highlighted' | 'path' | 'seen' | 'closed', NodeMarker> = {
        current: { tone: 'current', closed: false },
        highlighted: { tone: 'highlighted', closed: false },
        path: { tone: 'path', closed: false },
        seen: { tone: 'seen', closed: false },
        closed: { tone: 'plain', closed: true }
    };
</script>

{#snippet htmlMarker(marker: NodeMarker)}
    <svg class="h-4 w-4 shrink-0 overflow-visible" viewBox="-8 -8 16 16" aria-hidden="true"><TaxonMarker {marker} unit={16} /></svg>
{/snippet}

<div
    use:portal
    class="fixed inset-0 z-80 flex items-center justify-center bg-media/70 p-0 sm:p-4"
    role="presentation"
    onclick={(event) => {
        if (event.target === event.currentTarget) onclose();
    }}
>
    <div
        bind:this={dialog}
        class="flex h-dvh w-full max-w-6xl flex-col overflow-hidden bg-surface sm:h-[90dvh] sm:rounded-2xl sm:border sm:border-line"
        role="dialog"
        aria-modal="true"
        aria-labelledby="family-tree-title"
        tabindex="-1"
        data-family-tree
    >
        <DialogHeader
            title={$_('taxonomy.title', { values: { name: currentNames?.primary.text ?? '' }, default: 'Family tree of {name}' })}
            titleId="family-tree-title"
            onClose={onclose}
            closeData={{ 'data-family-tree-close': true }}
        >
            {#snippet details()}
                {#if currentNames?.secondary}
                    <p class="text-sm text-muted" data-family-tree-subtitle><TaxonNameText name={currentNames.secondary} /></p>
                {/if}
                {#if above.length > 0}
                    <ol class="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs text-muted" aria-label={$_('taxonomy.breadcrumb_label', { default: 'Ranks above the class' })} data-family-tree-breadcrumb>
                        {#each above as taxon, index (taxon.taxon_id)}
                            {@const names = taxonNames(taxon, style)}
                            <li class="flex items-baseline gap-1.5">
                                {#if index > 0}<span class="text-muted" aria-hidden="true">›</span>{/if}
                                <span class="taxon-rank">{rankLabel(taxon.rank)}</span>
                                <span><TaxonNameText name={names.primary} /></span>
                            </li>
                        {/each}
                    </ol>
                {:else if treeLineage.missingHigherRanks}
                    <p class="text-xs text-muted" data-family-tree-missing-higher>
                        {$_('taxonomy.higher_ranks_not_recorded', { default: 'Higher ranks are not recorded in this catalogue.' })}
                    </p>
                {/if}
                <!-- Placed inside DialogHeader before the close button so Tab from the close button still lands on the bird. -->
                {#if root}
                    <div bind:this={searchBox} class="relative mt-2 flex flex-wrap items-center gap-2" data-family-tree-search>
                        <div class="relative min-w-0 flex-1 basis-52 max-w-sm">
                            <input
                                bind:this={searchInput}
                                type="search"
                                class="input-base min-h-11 w-full pr-11 text-sm [&::-webkit-search-cancel-button]:hidden"
                                role="combobox"
                                aria-label={$_('taxonomy.search_label', { default: 'Search inside the family tree' })}
                                aria-autocomplete="list"
                                aria-expanded={searchOpen && searchQuery.trim().length > 0}
                                aria-controls="family-tree-search-results"
                                aria-activedescendant={searchOpen && activeResultIndex >= 0 ? `family-tree-search-option-${activeResultIndex}` : undefined}
                                placeholder={$_('taxonomy.search_placeholder', { default: 'Search common or scientific name…' })}
                                bind:value={searchQuery}
                                onfocus={() => {
                                    peek.close();
                                    if (searchQuery.trim()) searchOpen = true;
                                }}
                                oninput={() => {
                                    peek.close();
                                    searchNotice = null;
                                    searchOpen = searchQuery.trim().length > 0;
                                }}
                                onkeydown={onSearchKey}
                                data-family-tree-search-input
                            />
                            {#if searchQuery}
                                <button
                                    type="button"
                                    class="btn btn-ghost absolute right-0 top-0 h-11 w-11 p-0"
                                    aria-label={$_('taxonomy.search_clear', { default: 'Clear search' })}
                                    onclick={clearSearchInput}
                                    data-family-tree-search-clear
                                >
                                    <svg class="h-4 w-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true">
                                        <path d="M4.5 4.5l7 7m0-7-7 7" />
                                    </svg>
                                </button>
                            {/if}

                            {#if searchOpen && searchQuery.trim().length > 0}
                                <div
                                    id="family-tree-search-results"
                                    role="listbox"
                                    aria-label={$_('taxonomy.search_label', { default: 'Search inside the family tree' })}
                                    class="absolute left-0 right-0 top-full z-90 mt-1 max-h-72 overflow-y-auto rounded-xl border border-line bg-surface shadow-lg"
                                    data-family-tree-search-results
                                >
                                    {#if searchLoading}
                                        <p class="px-3 py-2.5 text-xs text-muted">{$_('taxonomy.search_loading', { default: 'Searching…' })}</p>
                                    {:else if searchError}
                                        <p class="px-3 py-2.5 text-xs text-status-attention">{searchError}</p>
                                    {:else if searchResults.length === 0}
                                        <p class="px-3 py-2.5 text-xs text-muted" data-family-tree-search-empty>
                                            {$_('taxonomy.search_no_matches', { default: 'No matching taxa in this tree.' })}
                                        </p>
                                    {:else}
                                        {#each searchResults as hit, index (hit.taxon.taxon_id)}
                                            {@const hitNames = taxonNames(hit.taxon, style)}
                                            {@const isActive = index === activeResultIndex}
                                            <button
                                                type="button"
                                                id="family-tree-search-option-{index}"
                                                role="option"
                                                aria-selected={isActive}
                                                class="flex min-h-11 w-full items-center justify-between gap-2 px-3 py-2 text-left text-sm transition-colors {isActive ? 'bg-surface-raised' : 'hover:bg-surface-raised'}"
                                                onclick={() => void revealSearchHit(hit)}
                                                onpointermove={(event) => {
                                                    if (event.clientX === lastSearchPointer.x && event.clientY === lastSearchPointer.y) return;
                                                    lastSearchPointer = { x: event.clientX, y: event.clientY };
                                                    activeResultIndex = index;
                                                }}
                                                data-family-tree-search-option={hit.taxon.taxon_id}
                                            >
                                                <span class="min-w-0 flex-1">
                                                    <span class="block truncate font-medium text-strong">
                                                        <TaxonNameText name={hitNames.primary} />
                                                    </span>
                                                    <span class="block truncate text-2xs text-muted">
                                                        {#if hitNames.secondary}<TaxonNameText name={hitNames.secondary} />{/if}
                                                        {#if hit.matched_kind === 'synonym'}
                                                            {#if hitNames.secondary}<Separator spaced />{/if}
                                                            <span>{$_('taxonomy.matched_synonym', { values: { name: hit.matched_name }, default: 'Synonym: {name}' })}</span>
                                                        {/if}
                                                    </span>
                                                </span>
                                                <span class="taxon-rank shrink-0">{rankLabel(hit.taxon.rank)}</span>
                                            </button>
                                        {/each}
                                        {#if searchTruncated}
                                            <p class="border-t border-line-soft px-3 py-1.5 text-2xs text-muted">
                                                {$_('taxonomy.search_truncated', {
                                                    values: { count: searchResults.length },
                                                    default: '{count, plural, one {Showing the closest # match. Type more to narrow.} other {Showing the closest # matches. Type more to narrow.}}'
                                                })}
                                            </p>
                                        {/if}
                                    {/if}
                                </div>
                            {/if}
                        </div>

                        {#if highlightedTaxon && highlightedId !== current?.taxon_id && highlightedNames}
                            <div class="flex flex-wrap items-center gap-1.5 text-xs" data-family-tree-highlight-bar>
                                <span class="inline-flex items-center gap-1.5 rounded-lg border border-accent-line bg-accent-soft px-2 py-1 font-medium text-accent-ink">
                                    {@render htmlMarker(LEGEND_MARKERS.highlighted)}
                                    <TaxonNameText name={highlightedNames.primary} />
                                </span>
                                {#if currentNames}
                                    <button
                                        type="button"
                                        class="btn btn-secondary min-h-11 px-3 text-xs"
                                        onclick={() => void returnToSelected()}
                                        data-family-tree-return-current
                                    >
                                        {$_('taxonomy.return_to_selected', {
                                            values: { name: currentNames.primary.text },
                                            default: 'Back to {name}'
                                        })}
                                    </button>
                                {/if}
                                <button
                                    type="button"
                                    class="btn btn-ghost min-h-11 px-2.5 text-xs"
                                    onclick={clearHighlight}
                                    data-family-tree-clear-highlight
                                >
                                    {$_('taxonomy.clear_highlight', { default: 'Clear match' })}
                                </button>
                            </div>
                        {/if}

                        {#if searchNotice}
                            <p class="w-full text-xs text-muted" role="status" data-family-tree-search-notice>{searchNotice}</p>
                        {/if}
                    </div>
                {/if}
            {/snippet}
            {#snippet actions()}
                <Segmented
                    value={mode}
                    options={MODES.map((value) => ({ value, label: modeLabel(value) }))}
                    onchange={setMode}
                    label={$_('taxonomy.layouts', { default: 'Layout' })}
                    width="content"
                    optionAttribute="data-family-tree-mode"
                />
            {/snippet}
        </DialogHeader>

        <div class="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 pt-3 text-2xs text-muted sm:px-6" data-family-tree-legend>
            <span class="inline-flex items-center gap-1.5">{@render htmlMarker(LEGEND_MARKERS.current)}{subject === 'animal'
                ? $_('taxonomy.legend_this_animal', { default: 'This animal' })
                : $_('taxonomy.legend_this_bird', { default: 'This bird' })}</span>
            {#if highlightedId !== null && highlightedId !== current?.taxon_id}
                <span class="inline-flex items-center gap-1.5" data-family-tree-legend-match>{@render htmlMarker(LEGEND_MARKERS.highlighted)}{$_('taxonomy.legend_match', { default: 'Search match' })}</span>
            {/if}
            <span class="inline-flex items-center gap-1.5">{@render htmlMarker(LEGEND_MARKERS.path)}{subject === 'animal'
                ? $_('taxonomy.legend_path_animal', { default: 'Path to this animal' })
                : $_('taxonomy.legend_path', { default: 'Path to this bird' })}</span>
            <span class="inline-flex items-center gap-1.5">{@render htmlMarker(LEGEND_MARKERS.seen)}{subject === 'animal'
                ? $_('taxonomy.legend_seen_animal', { default: 'Seen here' })
                : $_('taxonomy.legend_seen', { default: 'Seen at this feeder' })}</span>
            <span class="inline-flex items-center gap-1.5">{@render htmlMarker(LEGEND_MARKERS.closed)}{$_('taxonomy.legend_closed', { default: 'Closed group, select to open' })}</span>
            <span class="text-muted">{$_('taxonomy.legend_open', { default: 'Select a group to open or close it' })}</span>
            <span class="hidden text-muted sm:inline">{$_('taxonomy.legend_keys', { default: 'Arrow keys move through the tree.' })}</span>
            {#if facts.scope}
                <span class="text-muted" data-family-tree-scope>{facts.scope.scope === 'all'
                    ? $_('taxonomy.facts.scope_all', { default: 'Counts cover all history' })
                    : $_('taxonomy.facts.scope_shared', { values: { days: facts.scope.shared_days ?? 0 }, default: '{days, plural, =0 {Counts cover today, as shared with visitors} one {Counts cover the last day shared with visitors} other {Counts cover the last # days shared with visitors}}' })}</span>
            {/if}
        </div>

        <div bind:this={scroller} class="relative min-h-0 flex-1 overflow-auto px-2 py-2 sm:px-4" data-family-tree-canvas>
            {#if !layout}
                <p class="p-6 text-sm text-muted">{$_('taxonomy.loading', { default: 'Loading the family tree' })}</p>
            {:else if mode === 'outline'}
                <div class="py-2" role="tree" aria-label={$_('taxonomy.outline_label', { default: 'Family tree outline' })} data-family-tree-outline>
                    {#each nodes as node (node.id)}
                        {@const item = node.data}
                        {@const names = item.kind === 'taxon' ? taxonNames(item.taxon, style) : null}
                        {@const counts = item.kind === 'taxon' ? countText(item.taxon) : null}
                        {@const isHighlighted = item.kind === 'taxon' && item.highlighted && !item.current}
                        <div
                            class="flex min-h-11 cursor-pointer items-stretch rounded-lg pr-2 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus {isHighlighted ? 'bg-accent-soft/70 ring-1 ring-inset ring-accent-line' : 'hover:bg-surface-raised'}"
                            role="treeitem"
                            tabindex={tabStop === node.id ? 0 : -1}
                            aria-level={node.depth + 1}
                            aria-setsize={node.setSize}
                            aria-posinset={node.positionInSet}
                            aria-expanded={item.kind === 'taxon' && item.expandable ? item.expanded : undefined}
                            aria-current={item.kind === 'taxon' && item.current ? 'true' : undefined}
                            aria-selected={item.kind === 'taxon' && (item.current || item.highlighted)}
                            aria-label={ariaFor(item)}
                            onclick={(event) => activate(node, event.currentTarget, false)}
                            onkeydown={(event) => onNodeKey(event, node)}
                            onpointerenter={(event) => peekHover(event, item)}
                            onpointerleave={() => peek.leave()}
                            onfocus={(event) => peekFocus(event, node)}
                            onblur={() => peek.leave()}
                            data-taxon-peek-trigger
                            data-tree-id={node.id}
                            data-family-tree-node={item.kind === 'taxon' ? item.taxon.taxon_id : `more:${item.parentId}`}
                            data-family-tree-highlighted={item.kind === 'taxon' && item.highlighted ? 'true' : undefined}
                        >
                            {#each guides.get(node.id) ?? [] as guide, index (index)}
                                <span class="relative w-5 shrink-0" aria-hidden="true">
                                    {#if guide === 'line' || guide === 'tee'}
                                        <span class="absolute inset-y-0 left-1/2 border-l border-line"></span>
                                    {:else if guide === 'last'}
                                        <span class="absolute left-1/2 top-0 h-1/2 border-l border-line"></span>
                                    {/if}
                                    {#if guide === 'tee' || guide === 'last'}
                                        <span class="absolute -right-2 left-1/2 top-1/2 border-t border-line"></span>
                                    {/if}
                                </span>
                            {/each}
                            <span class="relative flex w-5 shrink-0 items-center justify-center" aria-hidden="true">
                                {#if branching.has(node.id)}
                                    <span class="absolute bottom-0 left-1/2 top-1/2 border-l border-line"></span>
                                {/if}
                                <span class="relative">{@render htmlMarker(markerFor(item))}</span>
                            </span>
                            {#if item.kind === 'more'}
                                <span class="flex items-center pl-2 text-sm text-muted">{moreLabel(item.hidden)}</span>
                            {:else if names}
                                {@const photo = photoFor(item.taxon)}
                                {#if photo}
                                    <img src={photo} alt="" class="ml-2 h-8 w-8 shrink-0 self-center rounded-full object-cover ring-1 ring-line" loading="lazy" onerror={() => broke(photo)} data-family-tree-photo />
                                {/if}
                                <span class="flex min-w-0 flex-1 flex-col justify-center py-1 pl-2">
                                    <span class="flex min-w-0 items-baseline gap-2">
                                        <TaxonNameText
                                            name={names.primary}
                                            class="truncate text-sm leading-5 {item.current ? 'font-bold text-strong' : isHighlighted ? 'font-bold text-accent-ink' : 'font-medium text-strong'}"
                                        />
                                        <span class="taxon-rank shrink-0">{rankLabel(item.taxon.rank)}</span>
                                    </span>
                                    {#if names.secondary || counts || heardHere(item.taxon)}
                                        <span class="truncate text-2xs leading-4 text-muted">
                                            {#if names.secondary}<TaxonNameText name={names.secondary} />{/if}{#if names.secondary && counts}<Separator spaced />{/if}{#if counts}<span class="tabular-nums" data-family-tree-counts>{counts}</span>{/if}{#if heardHere(item.taxon)}{#if names.secondary || counts}<Separator spaced />{/if}<span data-family-tree-heard>{$_('taxonomy.heard_word', { default: 'heard' })}</span>{/if}
                                        </span>
                                    {/if}
                                </span>
                            {/if}
                        </div>
                    {/each}
                </div>
            {:else}
                {@const size = mode === 'fan' ? { width: fanCentre.x * 2, height: fanRadius * 2 } : treeSize}
                <div class="flex min-h-full min-w-full">
                    <svg
                        width={size.width}
                        height={size.height}
                        class="block shrink-0 {mode === 'fan' ? 'm-auto' : 'mx-auto'}"
                        role="tree"
                        aria-label={$_('taxonomy.tree_label', { default: 'Classification tree' })}
                        data-family-tree-svg={mode}
                    >
                        <defs><clipPath id="family-tree-photo-clip" clipPathUnits="objectBoundingBox"><circle cx="0.5" cy="0.5" r="0.5" /></clipPath></defs>
                        {#snippet svgName(parts: NamePart[])}{#each parts as part, index (index)}<tspan font-style={part.italic ? 'italic' : 'normal'}>{part.text}</tspan>{/each}{/snippet}
                        {#if mode === 'tree'}
                            {#each columnHeadings as heading (heading.depth)}
                                <text
                                    x={position({ depth: heading.depth, row: 0 }).x}
                                    y={1.25 * unit}
                                    text-anchor="middle"
                                    class="fill-muted text-3xs font-semibold "
                                    aria-hidden="true"
                                    data-family-tree-rank-heading
                                >{heading.label}</text>
                            {/each}
                        {/if}
                        {#each links as link (link.to)}
                            {@const toNode = byId.get(link.to)}
                            {@const strong = onPath(toNode)}
                            {@const accent = !strong && onHighlighted(toNode)}
                            <path
                                d={linkPath(link.from, link.to)}
                                fill="none"
                                class={strong ? 'stroke-ink ' : accent ? 'stroke-accent-line ' : 'stroke-line-strong '}
                                stroke-width={strong || accent ? 2 : 1}
                                stroke-linejoin="miter"
                                aria-hidden="true"
                            />
                        {/each}
                        {#each nodes as node (node.id)}
                            {@const item = node.data}
                            {@const point = position(node)}
                            {@const names = item.kind === 'taxon' ? taxonNames(item.taxon, style) : null}
                            {@const counts = item.kind === 'taxon' ? countText(item.taxon) : null}
                            {@const before = mode === 'fan' ? point.x < fanCentre.x - 1 : branching.has(node.id)}
                            {@const photo = mode === 'tree' && item.kind === 'taxon' && !before ? photoFor(item.taxon) : null}
                            {@const labelX = (before ? -0.75 : photo ? 3.25 : 0.75) * unit}
                            {@const isHighlighted = item.kind === 'taxon' && item.highlighted && !item.current}
                            <g
                                transform="translate({point.x},{point.y})"
                                role="treeitem"
                                tabindex={tabStop === node.id ? 0 : -1}
                                aria-level={node.depth + 1}
                                aria-setsize={node.setSize}
                                aria-posinset={node.positionInSet}
                                aria-expanded={item.kind === 'taxon' && item.expandable ? item.expanded : undefined}
                                aria-current={item.kind === 'taxon' && item.current ? 'true' : undefined}
                                aria-selected={item.kind === 'taxon' && (item.current || item.highlighted)}
                                aria-label={ariaFor(item)}
                                class="tree-node cursor-pointer focus:outline-hidden"
                                onclick={(event) => activate(node, event.currentTarget, false)}
                                onkeydown={(event) => onNodeKey(event, node)}
                                onpointerenter={(event) => peekHover(event, item)}
                                onpointerleave={() => peek.leave()}
                                onfocus={(event) => peekFocus(event, node)}
                                onblur={() => peek.leave()}
                                data-taxon-peek-trigger
                                data-tree-id={node.id}
                                data-family-tree-node={item.kind === 'taxon' ? item.taxon.taxon_id : `more:${item.parentId}`}
                                data-family-tree-highlighted={item.kind === 'taxon' && item.highlighted ? 'true' : undefined}
                            >
                                {#if mode === 'tree'}
                                    <!-- The whole row is the target, label and gap included, at least 44px tall. -->
                                    <rect x={(before ? -17 : -0.9) * unit} y={(-ROW / 2) * unit} width={17.9 * unit} height={ROW * unit} class="fill-transparent" data-family-tree-hit />
                                {/if}
                                <circle r={0.875 * unit} class="focus-ring fill-transparent stroke-accent-line" stroke-width="2" data-tree-anchor />
                                <TaxonMarker marker={markerFor(item)} {unit} />
                                {#if photo}
                                    <!-- This install's own photograph of the species, beside its marker. The card names it. -->
                                    <image
                                        href={photo}
                                        x={0.75 * unit}
                                        y={-1 * unit}
                                        width={2 * unit}
                                        height={2 * unit}
                                        preserveAspectRatio="xMidYMid slice"
                                        clip-path="url(#family-tree-photo-clip)"
                                        aria-hidden="true"
                                        onerror={() => broke(photo)}
                                        data-family-tree-photo
                                    />
                                    <circle cx={1.75 * unit} r={1 * unit} class="fill-none stroke-line" stroke-width="1" aria-hidden="true" />
                                {/if}
                                {#if item.kind === 'more'}
                                    <text x={labelX} y={0.3 * unit} text-anchor={before ? 'end' : 'start'} class="tree-label fill-muted text-xs font-medium ">{moreLabel(item.hidden)}</text>
                                {:else if names}
                                    {@const hasSecondary = Boolean(names.secondary)}
                                    {@const hasMeta = Boolean(counts) || heardHere(item.taxon)}
                                    {@const isSeen = (item.taxon.seen_species ?? 0) > 0 || (item.taxon.seen_count ?? 0) > 0}
                                    <!-- Primary name above the branch, scientific subtitle below it, and counts on a separate third line. -->
                                    <text
                                        x={labelX}
                                        y={-0.45 * unit}
                                        text-anchor={before ? 'end' : 'start'}
                                        class="tree-label text-xs {item.current ? 'font-bold fill-strong ' : isHighlighted ? 'font-bold fill-accent-ink ' : 'font-semibold fill-strong '}"
                                        data-family-tree-label
                                    >{@render svgName(names.primary.parts)}</text>
                                    {#if mode === 'fan'}
                                        <text
                                            x={labelX}
                                            y={0.9 * unit}
                                            text-anchor={before ? 'end' : 'start'}
                                            class="tree-label fill-muted text-3xs "
                                        ><tspan class="font-semibold ">{rankLabel(item.taxon.rank)}</tspan>{#if counts}<tspan>{' · '}</tspan><tspan class="tabular-nums {isSeen ? 'fill-status-ok ' : ''}">{counts}</tspan>{/if}{#if heardHere(item.taxon)}<tspan>{' · '}</tspan><tspan data-family-tree-heard>{$_('taxonomy.heard_word', { default: 'heard' })}</tspan>{/if}</text>
                                    {:else}
                                        {#if hasSecondary}
                                            <text
                                                x={labelX}
                                                y={0.85 * unit}
                                                text-anchor={before ? 'end' : 'start'}
                                                class="tree-label fill-muted text-3xs "
                                            >{@render svgName(names.secondary!.parts)}</text>
                                        {/if}
                                        {#if hasMeta}
                                            <text
                                                x={labelX}
                                                y={(hasSecondary ? 2.05 : 0.85) * unit}
                                                text-anchor={before ? 'end' : 'start'}
                                                class="tree-label fill-muted text-3xs "
                                            >{#if counts}<tspan class="tabular-nums {isSeen ? 'fill-status-ok ' : ''}">{counts}</tspan>{/if}{#if heardHere(item.taxon)}{#if counts}<tspan>{' · '}</tspan>{/if}<tspan data-family-tree-heard>{$_('taxonomy.heard_word', { default: 'heard' })}</tspan>{/if}</text>
                                        {/if}
                                    {/if}
                                {/if}
                            </g>
                        {/each}
                    </svg>
                </div>
            {/if}
        </div>

        <div class="border-t border-line-soft px-4 py-2 text-2xs text-muted sm:px-6" data-family-tree-source>
            {#if failed}
                <span class="mr-2 font-semibold text-status-attention">{$_('taxonomy.branch_failed', { default: 'Part of the tree could not load. Open it again to retry.' })}</span>
            {/if}
            {subject === 'animal'
                ? $_('taxonomy.source_note_animal', { default: 'Classification from SpeciesNet and the Catalogue of Life (CC BY) for Garden animals. It shows how species are grouped, not when they diverged.' })
                : $_('taxonomy.source_note', { default: 'Classification from the IOC World Bird List for birds and the Catalogue of Life above them. It shows how species are grouped, not when they diverged.' })}
        </div>
    </div>
</div>

<TaxonCard {peek} {facts} {subject} />

<style>
    /* A halo in the canvas colour, so a branch passing behind a label never strikes it through. */
    .tree-label {
        paint-order: stroke;
        stroke: rgb(var(--surface));
        stroke-width: 4px;
        stroke-linejoin: round;
    }
    .tree-node .focus-ring {
        opacity: 0;
    }
    .tree-node:focus-visible .focus-ring {
        opacity: 1;
    }
</style>
