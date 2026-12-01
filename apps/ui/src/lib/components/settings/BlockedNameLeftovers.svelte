<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { toAppPath } from '../../app/url-base';
    import { fetchBlockedSpeciesLeftovers, type BlockedSpeciesEntry, type BlockedSpeciesLeftovers } from '../../api/settings';
    import { blockedNameLeftoverLines, blockedNameReviewPath } from '../../settings/blocked-name-leftovers';

    // Blocking stops a species being named again; it does not rename what is already saved. Those
    // captures have a name, so nothing else asks about them: this is the one place they are counted.
    let {
        blockedSpecies,
        blockedLabels,
        shownName
    }: {
        blockedSpecies: BlockedSpeciesEntry[];
        blockedLabels: string[];
        /** The name a blocked entry's chip shows in the language on screen, so each line matches it. */
        shownName: (entry: BlockedSpeciesEntry) => string | null;
    } = $props();

    let report = $state.raw<BlockedSpeciesLeftovers | null>(null);
    let failed = $state(false);

    const lines = $derived(report ? blockedNameLeftoverLines(blockedSpecies, blockedLabels, report, shownName) : []);

    onMount(async () => {
        try {
            report = await fetchBlockedSpeciesLeftovers();
        } catch (error) {
            console.error('Could not read captures that still use a blocked name', error);
            failed = true;
        }
    });
</script>

{#if failed}
    <p role="status" class="text-sm text-muted" data-blocked-leftovers-failed>
        {$_('settings.detection.blocked_leftovers_failed', { default: 'Could not check whether saved captures still use a blocked name. Reload the page to check again.' })}
    </p>
{:else if lines.length > 0}
    <section aria-labelledby="blocked-leftovers-title" class="space-y-2" data-blocked-leftovers>
        <p id="blocked-leftovers-title" class="text-sm font-semibold text-strong">
            {$_('settings.detection.blocked_leftovers_title', { default: 'Saved before the block' })}
        </p>
        <ul class="divide-y divide-line-soft rounded-xl border border-line-soft">
            {#each lines as line}
                <li class="flex items-baseline gap-2 px-3 py-1" data-blocked-leftover>
                    <span class="attention-dot -translate-y-0.5" aria-hidden="true"></span>
                    <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-4">
                        <span class="min-w-0 flex-1 basis-64 py-2 text-sm text-ink">
                            <span class="font-semibold text-strong">{$_('settings.detection.blocked_leftover_name', { values: { name: line.name }, default: '{name}:' })}</span>
                            {$_('settings.detection.blocked_leftover_count', {
                                values: { count: line.captureCount },
                                default: '{count, plural, one {# capture still uses this name.} other {# captures still use this name.}}'
                            })}
                        </span>
                        <a
                            class="focus-ring inline-flex min-h-11 shrink-0 items-center rounded-sm text-sm font-semibold text-accent-ink underline underline-offset-2"
                            href={toAppPath(blockedNameReviewPath(line.explorerSpecies))}
                            aria-label={$_('settings.detection.blocked_leftover_review_named', {
                                values: { name: line.name },
                                default: 'Review in Explorer: {name}'
                            })}
                        >
                            {$_('settings.detection.blocked_leftover_review', { default: 'Review in Explorer' })}
                        </a>
                    </div>
                </li>
            {/each}
        </ul>
        <p class="text-xs text-muted">
            {$_('settings.detection.blocked_leftovers_help', { default: 'Blocking a species does not rename captures that were already saved. Open each one in Explorer to choose its species or hide it.' })}
        </p>
    </section>
{/if}
