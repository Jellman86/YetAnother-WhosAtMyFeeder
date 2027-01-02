<script lang="ts">
    import { _ } from 'svelte-i18n';

    /** Draws every species of a group, recorded here or not, and puts the tree back again. */
    interface Props {
        total: number;
        opened: boolean;
        onopen: () => Promise<void>;
        onclose: () => void;
    }

    let { total, opened, onopen, onclose }: Props = $props();

    let reading = $state<'idle' | 'busy' | 'failed'>('idle');

    async function open(): Promise<void> {
        reading = 'busy';
        try {
            await onopen();
            reading = 'idle';
        } catch {
            reading = 'failed';
        }
    }
</script>

{#if opened}
    <button type="button" class="btn btn-secondary" onclick={onclose} data-tree-close-group>
        {$_('taxonomy.page.show_recorded', { default: 'Show only what was recorded here' })}
    </button>
{:else}
    <button type="button" class="btn btn-secondary" onclick={() => void open()} disabled={reading === 'busy'} aria-busy={reading === 'busy' || undefined} data-tree-open-group>
        {$_('taxonomy.page.show_every', { values: { total }, default: 'Show all {total}' })}
    </button>
    {#if reading === 'failed'}
        <p class="basis-full text-sm text-status-fail" role="status">{$_('taxonomy.page.show_every_failed', { default: 'The other species could not be loaded. Try again.' })}</p>
    {/if}
{/if}
