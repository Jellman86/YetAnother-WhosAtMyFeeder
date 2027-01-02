<script lang="ts">
    import { _, locale } from 'svelte-i18n';
    import { sameLocalDay } from '../../taxonomy/taxon-facts';
    import { formatDay } from '../../utils/datetime';

    /**
     * Visits, and the days of the first and the last, label above figure as the day bar sets its
     * figures: the eye reads across one row. A group states its last visit only.
     */
    interface Props {
        visits: number;
        firstSeen: string;
        lastSeen: string;
        group?: boolean;
    }

    let { visits, firstSeen, lastSeen, group = false }: Props = $props();
</script>

{#snippet fact(label: string, value: string, key: string, strong = false)}
    <div class="min-w-0">
        <dt class="taxon-rank">{label}</dt>
        <dd class="mt-0.5 tabular-nums {strong ? 'font-display text-base font-bold text-strong' : 'text-xs text-ink'}" data-fact={key}>{value}</dd>
    </div>
{/snippet}

<dl class="grid grid-cols-3 gap-x-3" data-taxon-card-visits>
    {@render fact($_('taxonomy.facts.visits', { default: 'Visits' }), visits.toLocaleString($locale ?? undefined), 'visits', true)}
    {#if group}
        {@render fact($_('taxonomy.facts.last_visit', { default: 'Last visit' }), formatDay(lastSeen), 'last')}
    {:else if sameLocalDay(firstSeen, lastSeen)}
        {@render fact($_('taxonomy.facts.seen_on', { default: 'Seen' }), formatDay(lastSeen), 'last')}
    {:else}
        {@render fact($_('taxonomy.facts.first_seen', { default: 'First seen' }), formatDay(firstSeen), 'first')}
        {@render fact($_('taxonomy.facts.last_seen', { default: 'Last seen' }), formatDay(lastSeen), 'last')}
    {/if}
</dl>
