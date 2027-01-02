<script lang="ts">
    import { _ } from 'svelte-i18n';
    import { currentNamingStyle } from '../taxonomy/naming-style';
    import { taxonNames } from '../taxonomy/nomenclature';
    import { heardCount, sameLocalDay, visitsView } from '../taxonomy/taxon-facts';
    import { placeCard, type Box } from '../taxonomy/card-placement';
    import type { TaxonFactsStore } from '../utils/taxon-facts.svelte';
    import type { TaxonPeek } from '../utils/taxon-peek.svelte';
    import { TaxonReferenceReader } from '../utils/taxon-reference.svelte';
    import { portal } from '../utils/portal';
    import TaxonBadges from './taxon/TaxonBadges.svelte';
    import TaxonFigure from './taxon/TaxonFigure.svelte';
    import TaxonHeading from './taxon/TaxonHeading.svelte';
    import TaxonNotes from './taxon/TaxonNotes.svelte';
    import TaxonVisits from './taxon/TaxonVisits.svelte';

    /**
     * The card a taxon's name opens, set like a specimen label: what it is and who named it, then
     * what this install recorded of it (its own photograph, visits, first and last seen, calls),
     * then the reference detail (IUCN category, a short description, its names in other languages).
     * Portalled and placed in viewport coordinates, so no scrolling container clips it.
     *
     * Every fact has its own loading, absent and failed state, and one that is not known is left
     * out. A pinned card takes Tab into its controls, and Tab past them, or Escape, returns focus
     * to the name that opened it.
     */
    interface Props {
        peek: TaxonPeek;
        /** What this install recorded of each taxon, shared with the surface the card belongs to. */
        facts: TaxonFactsStore;
        /** A Garden animal: its catalogue is the model's animals, so a group's size is not a worldwide count. */
        subject?: 'bird' | 'animal';
    }

    let { peek, facts, subject = 'bird' }: Props = $props();

    const GAP = 8;
    const MARGIN = 8;

    const anchor = $derived(peek.anchor);
    const taxon = $derived(anchor?.taxon ?? null);
    const isSpecies = $derived(taxon?.rank === 'species');
    const names = $derived(taxon ? taxonNames(taxon, currentNamingStyle()) : null);
    const entry = $derived(taxon ? facts.get(taxon.taxon_id) : undefined);
    const visits = $derived(visitsView(entry, sameLocalDay));
    const calls = $derived(heardCount(entry));
    const seenSpecies = $derived(taxon?.seen_species ?? 0);
    const seenCount = $derived(taxon?.seen_count ?? 0);

    let card = $state<HTMLElement | null>(null);
    // Bumped as the page scrolls or resizes, so the card is placed against where its name is now.
    let frame = $state(0);
    let cardHeight = $state(0);
    // Measured rather than assumed: the card is sized in rem, so the reader's text size sets its width.
    let cardWidth = $state(0);

    /** The card stays inside the dialog the name sits in (the family tree, a record), else the window. */
    function container(element: Element): Box {
        const viewport = { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight };
        const dialog = element.closest('[role="dialog"]')?.getBoundingClientRect();
        if (!dialog) return viewport;
        return {
            left: Math.max(viewport.left, dialog.left),
            top: Math.max(viewport.top, dialog.top),
            right: Math.min(viewport.right, dialog.right),
            bottom: Math.min(viewport.bottom, dialog.bottom)
        };
    }

    const position = $derived.by(() => {
        void frame;
        if (!anchor) return null;
        const size = { width: cardWidth || 320, height: cardHeight || (isSpecies ? 420 : 240) };
        return placeCard(anchor.element.getBoundingClientRect(), size, container(anchor.element), GAP, MARGIN);
    });

    // A card taller than its room scrolls inside; a fade at its foot says there is more, until the end.
    // Which card was scrolled to its end, so a new card always starts at its top with the fade showing.
    let endReached = $state<number | null>(null);
    const overflowing = $derived(Boolean(position && cardHeight > position.maxHeight + 1));
    const scrolledToEnd = $derived(taxon !== null && endReached === taxon.taxon_id);
    function measureScroll(event: Event): void {
        const box = event.currentTarget;
        if (!(box instanceof HTMLElement) || !taxon) return;
        endReached = box.scrollTop + box.clientHeight >= box.scrollHeight - 1 ? taxon.taxon_id : null;
    }

    /** The control that opened the card: the name, or the tree node around its marker. */
    function trigger(element: Element): HTMLElement | null {
        const found = element.closest<HTMLElement>('[data-taxon-peek-trigger]');
        return found ?? (element instanceof HTMLElement ? element : null);
    }

    function controls(): HTMLElement[] {
        return card ? [...card.querySelectorAll<HTMLElement>('button, summary')] : [];
    }

    $effect(() => {
        if (!anchor) return;
        const element = anchor.element;
        let pending: number | null = null;
        const follow = () => {
            if (pending !== null) return;
            pending = requestAnimationFrame(() => {
                pending = null;
                const rect = element.getBoundingClientRect();
                // A name scrolled out of sight closes its card: a card pointing at nothing helps no one.
                if (!element.isConnected || rect.bottom < 0 || rect.top > window.innerHeight) peek.close();
                else frame += 1;
            });
        };
        // A tap elsewhere closes a pinned card; another name is a trigger and handles itself.
        const outside = (event: PointerEvent) => {
            const target = event.target;
            if (!(target instanceof Element)) return;
            if (target.closest('[data-taxon-card], [data-taxon-peek-trigger]')) return;
            peek.close();
        };
        const keys = (event: KeyboardEvent) => {
            const active = document.activeElement;
            const inside = Boolean(card && active && card.contains(active));
            // Escape closes the card before anything behind it: the record or the tree stays open.
            if (event.key === 'Escape') {
                event.preventDefault();
                event.stopPropagation();
                if (inside) peek.closeTo(trigger(element));
                else peek.close();
                return;
            }
            if (event.key !== 'Tab' || !anchor.pinned) return;
            const list = controls();
            if (list.length === 0) return;
            const onTrigger = active instanceof Element && (active.contains(element) || element.contains(active));
            if (onTrigger && !event.shiftKey) {
                event.preventDefault();
                list[0].focus();
            } else if (inside) {
                const index = list.indexOf(active as HTMLElement);
                const leaving = event.shiftKey ? index <= 0 : index === list.length - 1;
                if (!leaving) return;
                event.preventDefault();
                const opener = trigger(element);
                if (event.shiftKey) opener?.focus();
                else peek.closeTo(opener);
            }
        };
        window.addEventListener('scroll', follow, true);
        window.addEventListener('resize', follow);
        window.addEventListener('keydown', keys, true);
        document.addEventListener('pointerdown', outside, true);
        return () => {
            if (pending !== null) cancelAnimationFrame(pending);
            window.removeEventListener('scroll', follow, true);
            window.removeEventListener('resize', follow);
            window.removeEventListener('keydown', keys, true);
            document.removeEventListener('pointerdown', outside, true);
        };
    });

    const reader = new TaxonReferenceReader(() => taxon);

    /** The group's size and what was seen of it. An animal's catalogue is the model's, not the world's. */
    function seenLine(): string | null {
        if (!taxon || isSpecies) return null;
        if (seenSpecies === 0 && seenCount > 0) {
            const visitCount = visits.kind === 'seen' ? visits.visits : seenCount;
            return $_('taxonomy.visits_count', {
                values: { count: visitCount },
                default: '{count, plural, one {# visit} other {# visits}}'
            });
        }
        if (subject === 'animal') {
            return $_('taxonomy.animal_seen', { values: { seen: seenSpecies }, default: '{seen, plural, =0 {None seen here} one {# seen here} other {# seen here}}' });
        }
        return $_('taxonomy.group_counts', {
            values: { total: taxon.species_count ?? 0, seen: seenSpecies },
            default: '{total, plural, one {# species} other {# species}} worldwide, {seen} seen here'
        });
    }

    function scopeLine(): string | null {
        const scope = facts.scope;
        if (!scope) return null;
        if (scope.scope === 'all') return $_('taxonomy.facts.scope_all', { default: 'Counts cover all history' });
        return $_('taxonomy.facts.scope_shared', {
            values: { days: scope.shared_days ?? 0 },
            default: '{days, plural, =0 {Counts cover today, as shared with visitors} one {Counts cover the last day shared with visitors} other {Counts cover the last # days shared with visitors}}'
        });
    }
</script>

{#if anchor && taxon && names && position}
    <div
        use:portal
        bind:this={card}
        class="pointer-events-auto fixed z-90 w-80 overflow-hidden rounded-xl border border-line bg-surface text-left shadow-lg"
        style:left="{position.left}px"
        style:top="{position.top}px"
        style:max-width="calc(100vw - {MARGIN * 2}px)"
        role="group"
        aria-label={names.primary.text}
        bind:clientWidth={cardWidth}
        onpointerenter={() => peek.stay()}
        onpointerleave={() => peek.leave()}
        data-taxon-card
    >
        {#key taxon.taxon_id}
            <div
                class="overflow-y-auto overscroll-contain"
                style:max-height="{position.maxHeight}px"
                onscroll={measureScroll}
                data-taxon-card-scroll
            >
                <!-- Measured inside the scroll box, so placement reads the card's natural height, not its clamped one. -->
                <div bind:clientHeight={cardHeight}>
                    <TaxonFigure {taxon} {entry} reference={reader.reference} referenceLoading={reader.loading} />

                    <div class="space-y-3 p-4">
                        <TaxonHeading
                            {taxon}
                            note={!anchor.current
                                ? null
                                : subject === 'animal'
                                  ? $_('taxonomy.legend_this_animal', { default: 'This animal' })
                                  : $_('taxonomy.legend_this_bird', { default: 'This bird' })}
                        />

                        <TaxonBadges {calls} conservation={reader.conservation} />

                        <section class="space-y-1.5 border-t border-line-soft pt-3" aria-label={$_('taxonomy.facts.heading', { default: 'Recorded here' })} data-taxon-card-facts>
                            {#if seenLine()}
                                <p class="text-xs tabular-nums {seenSpecies > 0 || seenCount > 0 ? 'font-semibold text-status-ok' : 'text-muted'}" data-taxon-card-seen>{seenLine()}</p>
                            {/if}
                            {#if visits.kind === 'loading'}
                                <div class="space-y-1.5" aria-busy="true" data-taxon-card-facts-loading>
                                    <span class="sr-only">{$_('taxonomy.facts.loading', { default: 'Loading what was recorded here' })}</span>
                                    <div class="h-3 w-3/4 animate-pulse rounded-sm bg-surface-raised motion-reduce:animate-none" aria-hidden="true"></div>
                                    <div class="h-3 w-1/2 animate-pulse rounded-sm bg-surface-raised motion-reduce:animate-none" aria-hidden="true"></div>
                                </div>
                            {:else if visits.kind === 'failed'}
                                <p class="flex flex-wrap items-center gap-x-2 text-xs text-muted" data-taxon-card-facts-failed>
                                    {$_('taxonomy.facts.failed', { default: 'What was recorded here could not load.' })}
                                    <button type="button" class="btn btn-ghost min-h-11 px-2 text-xs" onclick={() => facts.request([taxon.taxon_id], { retryFailed: true })}>
                                        {$_('taxonomy.facts.retry', { default: 'Try again' })}
                                    </button>
                                </p>
                            {:else if visits.kind === 'none'}
                                <p class="text-xs text-muted" data-taxon-card-visits>{$_('taxonomy.facts.no_visits', { default: 'No visits recorded' })}</p>
                            {:else if visits.kind === 'seen'}
                                <TaxonVisits visits={visits.visits} firstSeen={visits.firstSeen} lastSeen={visits.lastSeen} group={!isSpecies} />
                            {/if}
                            {#if visits.kind === 'seen' || visits.kind === 'none'}
                                {#if scopeLine()}<p class="text-3xs text-muted" data-taxon-card-scope>{scopeLine()}</p>{/if}
                            {/if}
                        </section>

                        <TaxonNotes {reader} {isSpecies} />
                    </div>
                </div>
            </div>
        {/key}
        {#if overflowing && !scrolledToEnd}
            <!-- In the surface colour of either theme, over the last lines, never catching the pointer. -->
            <div class="pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-linear-to-t/srgb from-surface to-transparent" aria-hidden="true" data-taxon-card-more></div>
        {/if}
    </div>
{/if}
