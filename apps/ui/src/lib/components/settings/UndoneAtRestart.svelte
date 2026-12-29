<script lang="ts">
    import { _ } from 'svelte-i18n';
    import StatusIcon from '../ui/StatusIcon.svelte';

    /**
     * Saved choices the container's own environment will undo. The stock Compose file sets the
     * Frigate and broker addresses, and what it sets wins at every start, so an address corrected
     * here works until the next update and is then gone unless it is changed there too.
     */
    let { variables }: { variables: readonly string[] } = $props();
</script>

{#if variables.length > 0}
    <div role="status" class="flex items-start gap-3 rounded-xl border border-status-attention-line bg-status-attention-soft px-3 py-2 text-sm text-status-attention" data-undone-at-restart>
        <span class="mt-0.5 shrink-0"><StatusIcon tone="attention" class="h-5 w-5" /></span>
        <p class="min-w-0 wrap-anywhere">
            {$_('settings.undone_at_restart', {
                values: { variables: variables.join(', ') },
                default: 'Your saved values will be lost when the YA-WAMF container restarts, because your Compose file or .env also sets: {variables}. Change them there too.'
            })}
        </p>
    </div>
{/if}
