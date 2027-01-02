<script lang="ts">
    import { onMount, untrack } from 'svelte';
    import { MediaQuery } from 'svelte/reactivity';
    import { _, locale } from 'svelte-i18n';
    import type { Taxon, TaxonVisitor } from '../api/taxonomy';
    import FamilyTreeDrawing from '../components/family-tree/FamilyTreeDrawing.svelte';
    import FamilyTreeFootBar from '../components/family-tree/FamilyTreeFootBar.svelte';
    import FamilyTreePanel from '../components/family-tree/FamilyTreePanel.svelte';
    import FamilyTreeSearch from '../components/family-tree/FamilyTreeSearch.svelte';
    import FamilyTreeTrunk from '../components/family-tree/FamilyTreeTrunk.svelte';
    import type { TreeMode } from '../components/family-tree/tree-node-view';
    import LazyModal from '../components/LazyModal.svelte';
    import { loadSpeciesDetailModal } from '../components/lazy-dialogs';
    import FilterSheet from '../components/ui/FilterSheet.svelte';
    import Segmented from '../components/ui/Segmented.svelte';
    import StateBlock from '../components/ui/StateBlock.svelte';
    import { rereadWhenNamesChange } from '../i18n/api-language.svelte';
    import { pageRefreshAction } from '../stores/page_refresh_action.svelte';
    import { comparisonSentence } from '../taxonomy/comparison-words';
    import { parseFamilyTreeQuery, writeFamilyTreeQuery } from '../taxonomy/family-tree-query';
    import { currentNamingStyle } from '../taxonomy/naming-style';
    import { canTellWhoIsNew, newThisMonth } from '../taxonomy/new-this-month';
    import { taxonNames } from '../taxonomy/nomenclature';
    import { createSearchRevealController } from '../taxonomy/search-reveal';
    import { choose, compareTaxa, lightTree, NOTHING_CHOSEN, settleChoice, type TreeChoice } from '../taxonomy/tree-choice';
    import { layoutTree } from '../taxonomy/tree-layout';
    import { alignColumns } from '../taxonomy/visitor-geometry';
    import { VisitorReading } from '../taxonomy/visitor-reading.svelte';
    import { drawVisitors, indexVisitors, isAnimal, recordOf, summariseVisitors, type TreeShow } from '../taxonomy/visitor-tree';
    import { formatDay, formatTime } from '../utils/datetime';
    import { logger } from '../utils/logger';
    import { handleModalPopState, noteHistoryUrlReplaced } from '../utils/modal-history';
    import { TaxonFactsStore } from '../utils/taxon-facts.svelte';

    /**
     * The family tree: everything recorded here on one tree, where an animal can be picked out and
     * two can be compared. This page holds what is chosen and switched on, and its address; what is
     * drawn, lit and said is decided in `lib/taxonomy` and shown by the drawing and the panel.
     */
    interface Props {
        onNavigate?: (path: string) => void;
    }

    let { onNavigate }: Props = $props();

    const MODE_KEY = 'yawamf_family_tree_mode';
    const SHEET_ID = 'family-tree-sheet';

    const opening = parseFamilyTreeQuery(window.location.search);
    let choice = $state.raw<TreeChoice>(opening.choice);
    let show = $state<TreeShow>(opening.show);
    let freshOn = $state(opening.fresh);
    let heard = $state(opening.heard);
    /** Until the tree has been read, the address is a wish: it is not written back. */
    let settled = $state(false);

    const reading = new VisitorReading();
    const facts = new TaxonFactsStore();
    const wide = new MediaQuery('min-width: 1024px', true);
    /** Beside the panel, the tree needs this much window before its animals come into view. */
    const roomy = new MediaQuery('min-width: 1280px', true);
    let mode = $state<TreeMode>('tree');
    let drawing = $state<FamilyTreeDrawing | null>(null);
    let sheetOpen = $state(false);
    let detailsFor = $state.raw<TaxonVisitor | null>(null);
    let notice = $state<string | null>(null);
    let readNow = $state.raw(new Date());

    const index = $derived(indexVisitors(reading.visitors?.taxa ?? [], reading.added));
    const newcomersKnown = $derived(reading.visitors !== null && canTellWhoIsNew(reading.visitors));
    const summary = $derived(summariseVisitors(index, newcomersKnown));
    const freshIds = $derived(newcomersKnown ? newThisMonth(reading.visitors?.taxa ?? [], readNow) : null);
    const shownIn = (taxonId: number): boolean => show === 'all' || (show === 'birds') === index.isBird(taxonId);
    const freshShown = $derived([...(freshIds ?? [])].filter(shownIn).length);
    const heardShown = $derived(index.taxa.filter((taxon) => taxon.rank === 'species' && recordOf(taxon) === 'heard' && shownIn(taxon.taxon_id)).length);

    const chosenIds = $derived(new Set([choice.first, choice.second].filter((id) => id !== null)));
    const drawn = $derived(drawVisitors(index, { show, heard, chosen: chosenIds, opened: reading.opened }));
    const layout = $derived(drawn.root ? alignColumns(layoutTree(drawn.root), drawn.junction) : null);
    /** The line over the drawing ends with the point the classes meet at, which is named nowhere else. */
    const trunk = $derived(drawn.junction && drawn.root?.data.kind === 'taxon' ? [...drawn.trunk, drawn.root.data.taxon] : drawn.trunk);
    const lights = $derived(
        lightTree(layout?.nodes ?? [], new Set(trunk.map((taxon) => taxon.taxon_id)), choice, freshOn && freshIds && freshShown > 0 ? freshIds : null)
    );

    const first = $derived(choice.first === null ? null : (index.get(choice.first) ?? null));
    const second = $derived(choice.second === null ? null : (index.get(choice.second) ?? null));
    const comparison = $derived.by(() => {
        if (!first || !second) return null;
        const drawnIds = new Set((layout?.nodes ?? []).flatMap((node) => (node.data.kind === 'taxon' ? [node.data.taxon.taxon_id] : [])));
        return compareTaxa(index.lineage(first.taxon_id), index.lineage(second.taxon_id), (id) => drawnIds.has(id));
    });
    const sentence = $derived(
        first && second && comparison ? comparisonSentence(comparison, first, second, currentNamingStyle(), $locale ?? 'en', $_) : ''
    );

    const summaryLine = $derived.by(() => {
        const { animals, birds, others } = summary;
        if (animals === 0) return null;
        const counted =
            birds > 0 && others > 0
                ? $_('taxonomy.page.summary', {
                      values: { animals, birds, others },
                      default: '{animals, plural, one {# kind of animal} other {# kinds of animal}} seen here: {birds, plural, one {# bird} other {# birds}} and {others, plural, one {# other} other {# others}}.'
                  })
                : birds > 0
                  ? $_('taxonomy.page.summary_birds', { values: { birds }, default: '{birds, plural, one {# kind of bird} other {# kinds of bird}} seen here.' })
                  : $_('taxonomy.page.summary_others', { values: { others }, default: '{others, plural, one {# kind of animal} other {# kinds of animal}} seen here, and no birds.' });
        if (!summary.newest?.first_seen) return counted;
        const newest = $_('taxonomy.page.newest', {
            values: { name: taxonNames(summary.newest, currentNamingStyle()).primary.text, day: formatDay(summary.newest.first_seen) },
            default: 'Newest: {name}, {day}.'
        });
        return `${counted} ${newest}`;
    });

    /** Takes a choice an address or a link made, reading where a taxon sits when it was never recorded here. */
    async function settle(wanted: TreeChoice): Promise<void> {
        await Promise.all(
            [wanted.first, wanted.second].map(async (id) => {
                if (id === null) return;
                try {
                    await reading.locate(id);
                } catch (error) {
                    logger.debug('The address names a taxon the catalogue does not hold', { taxon: id, error });
                }
            })
        );
        const held = (id: number): TaxonVisitor | undefined => index.get(id);
        take(settleChoice(wanted, (id) => held(id) !== undefined, (id) => isAnimal(held(id) as TaxonVisitor)));
        settled = true;
        if (choice.first !== null) void drawing?.reveal(choice.first);
    }

    /** What is chosen is always drawn, so a switch that would hide it gives way. */
    function take(next: TreeChoice): void {
        choice = next;
        if ([next.first, next.second].some((id) => id !== null && !shownIn(id))) show = 'all';
    }

    function pick(taxonId: number): void {
        notice = null;
        take(choose(choice, taxonId, (id) => {
            const taxon = index.get(id);
            return taxon !== undefined && isAnimal(taxon);
        }));
        facts.request([taxonId]);
    }

    /** Chooses from the panel and brings the taxon into view; one already chosen stays chosen. */
    function pickAndShow(taxonId: number): void {
        if (!chosenIds.has(taxonId)) choice = NOTHING_CHOSEN;
        if (choice.first !== taxonId) pick(taxonId);
        void drawing?.reveal(taxonId);
    }

    const finding = createSearchRevealController();
    function stopFinding(): void {
        finding.cancel();
        notice = null;
    }

    async function pickFound({ taxon_id: taxonId }: Taxon): Promise<void> {
        notice = null;
        await finding.reveal({
            load: (signal) => reading.locate(taxonId, signal),
            apply: () => {
                if (!chosenIds.has(taxonId)) pick(taxonId);
                return true;
            },
            focus: () => drawing?.reveal(taxonId, { focus: true }),
            onError: (error) => {
                logger.warn('Family tree search target unavailable', { taxon: taxonId, error });
                notice = $_('taxonomy.search_failed', { default: 'Search could not load.' });
            }
        });
    }

    function clear(): void {
        stopFinding();
        choice = NOTHING_CHOSEN;
        sheetOpen = false;
    }

    function setShow(next: TreeShow): void {
        show = next;
        const kept = [choice.first, choice.second].filter((id): id is number => id !== null && shownIn(id));
        choice = { first: kept[0] ?? null, second: kept[1] ?? null };
    }

    function setMode(next: TreeMode): void {
        mode = next;
        try {
            localStorage.setItem(MODE_KEY, next);
        } catch {
            // A private window keeps the choice for this visit only.
        }
        if (choice.first !== null) void drawing?.reveal(choice.first);
    }

    function openAddress(): void {
        const query = parseFamilyTreeQuery(window.location.search);
        show = query.show;
        freshOn = query.fresh;
        heard = query.heard;
        void settle(query.choice);
    }

    /** A dialog over this page that opens the family tree lands on the page already here. */
    function navigate(path: string): void {
        sheetOpen = false;
        detailsFor = null;
        if (!path.startsWith('/family-tree')) {
            onNavigate?.(path);
            return;
        }
        void settle(parseFamilyTreeQuery(path.slice(path.indexOf('?') + 1)).choice);
    }

    async function refresh(): Promise<void> {
        await reading.read();
        readNow = new Date();
    }

    // The address follows what is chosen, and never the other way round without a Back or a link.
    $effect(() => {
        const query = writeFamilyTreeQuery(untrack(() => window.location.search), { choice, show, fresh: freshOn && freshIds !== null, heard });
        if (!settled) return;
        const next = `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`;
        if (next === `${window.location.pathname}${window.location.search}${window.location.hash}`) return;
        window.history.replaceState(window.history.state, '', next);
        noteHistoryUrlReplaced(next);
    });

    // The tree is drawn first and its photographs follow, for what is on it.
    $effect(() => {
        const wanted = (layout?.nodes ?? []).flatMap((node) =>
            node.data.kind === 'taxon' && node.data.animal && node.data.record === 'seen' ? [node.data.taxon.taxon_id] : []
        );
        const chosen = [...chosenIds];
        untrack(() => facts.request([...wanted, ...chosen]));
    });

    $effect(() => pageRefreshAction.register(refresh));
    rereadWhenNamesChange(() => void refresh());

    onMount(() => {
        try {
            const saved = localStorage.getItem(MODE_KEY);
            if (saved === 'tree' || saved === 'fan' || saved === 'outline') mode = saved;
            else if (!roomy.current) mode = 'outline';
        } catch {
            if (!roomy.current) mode = 'outline';
        }
        const path = window.location.pathname;
        void refresh().then(() => {
            if (reading.visitors) return settle(opening.choice);
        });
        const reread = (event: PopStateEvent): void => {
            if (handleModalPopState(event) || window.location.pathname !== path) return;
            openAddress();
        };
        window.addEventListener('popstate', reread);
        return () => {
            window.removeEventListener('popstate', reread);
            finding.cancel();
            reading.stop();
        };
    });

    // Heard on the document: the shell's own shortcuts take every Escape that reaches the window.
    function onkeydown(event: KeyboardEvent): void {
        if (event.key !== 'Escape' || event.defaultPrevented || choice.first === null) return;
        // A dialog over the page takes Escape for itself.
        if (document.querySelector('[aria-modal="true"]')) return;
        clear();
    }

    const actions = {
        onchoose: pickAndShow,
        onletgo: pick,
        onnavigate: navigate,
        ondetails: (taxon: TaxonVisitor) => {
            sheetOpen = false;
            detailsFor = taxon;
        },
        onopen: (taxonId: number) => reading.open(taxonId),
        onclosegroup: (taxonId: number) => reading.close(taxonId)
    };
</script>

<svelte:document {onkeydown} />

{#snippet panel(onclear?: () => void)}
    {#if reading.visitors}
        <FamilyTreePanel {first} {second} {sentence} {index} {summary} reading={reading.visitors} {facts} fresh={freshIds ?? new Set()} opened={reading.opened} {onclear} {...actions} />
    {/if}
{/snippet}

<div class="space-y-4 {first && !wide.current ? 'pb-36' : ''}" data-family-tree-page={reading.state}>
    {#if reading.state === 'loading'}
        <StateBlock state="loading" cause={$_('taxonomy.loading', { default: 'Loading the family tree' })} />
        <div class="card-base h-96 animate-pulse motion-reduce:animate-none" aria-hidden="true"></div>
    {:else if reading.state === 'refused'}
        <StateBlock state="off" cause={$_('taxonomy.page.refused', { default: 'This feeder does not share its history with guests, so there is no tree to show. Sign in to see it.' })} />
    {:else if reading.state === 'failed' || !reading.visitors}
        <StateBlock
            state="failed"
            cause={$_('taxonomy.page.failed', { default: 'The family tree could not be loaded.' })}
            action={{ label: $_('taxonomy.facts.retry', { default: 'Try again' }), onclick: () => void refresh().then(() => settle(opening.choice)) }}
        />
    {:else if !reading.visitors.catalogue_ready}
        <StateBlock
            state="failed"
            title={$_('taxonomy.page.catalogue_title', { default: 'The species catalogue is missing' })}
            cause={$_('taxonomy.page.catalogue', { default: 'The tree is drawn from the species catalogue, which could not be read. Restart YA-WAMF to restore it, then try again.' })}
            action={{ label: $_('taxonomy.facts.retry', { default: 'Try again' }), onclick: () => void refresh() }}
        />
    {:else}
        <div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
            {#if summaryLine}<p class="text-base text-muted" data-tree-summary>{summaryLine}</p>{/if}
            <Segmented
                value={mode}
                options={[
                    { value: 'tree', label: $_('taxonomy.layout_tree', { default: 'Tree' }) },
                    { value: 'fan', label: $_('taxonomy.layout_fan', { default: 'Fan' }) },
                    { value: 'outline', label: $_('taxonomy.layout_list', { default: 'List' }) }
                ]}
                onchange={setMode}
                label={$_('taxonomy.layouts', { default: 'Layout' })}
                width="content"
                size="sm"
                class="lg:ml-auto"
                optionAttribute="data-tree-mode"
            />
        </div>
        {#if reading.staleSince}
            <StateBlock
                state="stale"
                compact
                cause={$_('taxonomy.page.stale', { values: { time: formatTime(reading.staleSince) }, default: 'The tree could not be refreshed. It shows what was read at {time}.' })}
                action={{ label: $_('taxonomy.facts.retry', { default: 'Try again' }), onclick: () => void refresh() }}
            />
        {/if}

        <div class="flex flex-wrap items-center gap-x-5 gap-y-2">
            <div class="min-w-0 max-w-xl flex-1 basis-72">
                <FamilyTreeSearch recordOf={(id) => { const taxon = index.get(id); return taxon ? recordOf(taxon) : 'none'; }} onpick={(taxon) => void pickFound(taxon)} oncancel={stopFinding} />
            </div>
            <Segmented
                value={show}
                options={[
                    { value: 'all', label: $_('taxonomy.page.show_all', { default: 'Everything' }) },
                    { value: 'birds', label: $_('taxonomy.page.show_birds', { default: 'Birds' }) },
                    { value: 'animals', label: $_('taxonomy.page.show_animals', { default: 'Other animals' }) }
                ]}
                onchange={setShow}
                label={$_('taxonomy.page.show_label', { default: 'Show' })}
                width="content"
                size="sm"
                optionAttribute="data-tree-show"
            />
            {#if heardShown > 0 || freshShown > 0}
                <div class="flex flex-wrap items-center gap-x-5">
                    {#if freshIds && freshShown > 0}
                        <label class="flex min-h-11 cursor-pointer items-center gap-2 text-sm text-ink">
                            <input type="checkbox" class="h-4 w-4 rounded-sm accent-accent focus-ring" bind:checked={freshOn} data-tree-fresh />
                            {$_('taxonomy.page.fresh', { values: { count: freshShown }, default: 'New this month ({count})' })}
                        </label>
                    {/if}
                    {#if heardShown > 0}
                        <label class="flex min-h-11 cursor-pointer items-center gap-2 text-sm text-ink">
                            <input type="checkbox" class="h-4 w-4 rounded-sm accent-accent focus-ring" bind:checked={heard} data-tree-heard />
                            {$_('taxonomy.page.heard', { values: { count: heardShown }, default: 'Heard only ({count})' })}
                        </label>
                    {/if}
                </div>
            {/if}
        </div>
        {#if notice}<p class="text-sm text-status-fail" role="status" data-family-tree-search-notice>{notice}</p>{/if}

        <div class="tree-columns gap-6">
            <section class="card-base min-w-0 p-3 sm:p-5" aria-label={$_('taxonomy.small_heading', { default: 'Family tree' })} data-tree-canvas>
                {#if layout}
                    <div class="mb-2"><FamilyTreeTrunk taxa={trunk} {choice} sharedId={comparison?.shared?.taxon_id ?? null} onchoose={pick} /></div>
                    <FamilyTreeDrawing
                        bind:this={drawing}
                        {layout}
                        {mode}
                        junction={drawn.junction}
                        {lights}
                        {choice}
                        fresh={freshIds ?? new Set()}
                        {facts}
                        onchoose={pick}
                    />
                {:else if summary.animals === 0 && heardShown === 0}
                    <StateBlock
                        state="empty"
                        cause={$_('taxonomy.page.empty', { default: 'The tree fills in as birds and other animals visit. Until then you can search it for any bird or animal.' })}
                    />
                {:else if show === 'animals'}
                    <StateBlock state="empty" cause={$_('taxonomy.page.empty_animals', { default: 'No other animals have been recorded here.' })} />
                {:else}
                    <StateBlock state="empty" cause={$_('taxonomy.page.empty_heard', { default: 'No birds have been seen here. Turn on Heard only to see the ones that were heard.' })} />
                {/if}
            </section>
            {#if wide.current}
                <aside class="tree-panel card-base scrollbar-thin self-start p-5" aria-label={$_('taxonomy.page.panel_label', { default: 'About your choice' })} data-tree-panel>
                    {@render panel(clear)}
                </aside>
            {/if}
        </div>
        <p class="sr-only" aria-live="polite" data-tree-live>{sentence}</p>
    {/if}
</div>

{#if !wide.current && reading.visitors && first}
    <FamilyTreeFootBar chosen={second ? [first, second] : [first]} {sentence} {facts} expanded={sheetOpen} sheetId={SHEET_ID} ondetails={() => (sheetOpen = true)} onclear={clear} />
    {#if sheetOpen}
        <FilterSheet
            id={SHEET_ID}
            title={second ? $_('taxonomy.page.comparing', { default: 'Comparing' }) : taxonNames(first, currentNamingStyle()).primary.text}
            onclose={() => (sheetOpen = false)}
            data-tree-sheet
        >
            {@render panel()}
        </FilterSheet>
    {/if}
{/if}

{#if detailsFor}
    <LazyModal loader={loadSpeciesDetailModal} onclose={() => (detailsFor = null)}>
        {#snippet children(SpeciesDetailModal)}
            {#if detailsFor}
                <SpeciesDetailModal speciesName={detailsFor.name ?? detailsFor.scientific_name} scientificName={detailsFor.scientific_name} onNavigate={navigate} onclose={() => (detailsFor = null)} />
            {/if}
        {/snippet}
    </LazyModal>
{/if}

<style>
    /* The tree takes what the panel leaves. The panel stays beside it as the tree scrolls, and scrolls
       in itself when it is taller than the window. */
    @media (min-width: 1024px) {
        .tree-columns {
            display: grid;
            grid-template-columns: minmax(0, 1fr) 20rem;
        }

        .tree-panel {
            position: sticky;
            top: 1rem;
            max-height: calc(100dvh - 2rem);
            overflow-y: auto;
        }
    }

    @media (min-width: 1440px) {
        .tree-columns {
            grid-template-columns: minmax(0, 1fr) 22rem;
        }
    }
</style>
