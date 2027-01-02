<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { TaxonVisitors } from '../../api/taxonomy';

    /** What the counts cover: everything, or the days shared with visitors, and how long records are kept. */
    interface Props {
        reading: Pick<TaxonVisitors, 'scope' | 'shared_days' | 'kept_days'>;
    }

    let { reading }: Props = $props();
</script>

<p class="text-xs text-muted" data-tree-scope>
    {#if reading.scope === 'shared'}
        {$_('taxonomy.facts.scope_shared', {
            values: { days: reading.shared_days ?? 0 },
            default: '{days, plural, =0 {Counts cover today, as shared with visitors} one {Counts cover the last day shared with visitors} other {Counts cover the last # days shared with visitors}}'
        })}.
    {:else if reading.kept_days}
        {$_('taxonomy.page.kept', {
            values: { days: reading.kept_days },
            default: '{days, plural, one {Records are kept for # day, so first seen means the first record still kept.} other {Records are kept for # days, so first seen means the first record still kept.}}'
        })}
    {:else}
        {$_('taxonomy.facts.scope_all', { default: 'Counts cover all history' })}.
    {/if}
</p>
