<script lang="ts">
    /**
     * Says that the list on screen has news, and brings it in when its reader asks (#1390). It sits
     * beside the count, or on a phone in the space already kept beneath it, so it coming and going
     * moves nothing, and it states no figure: how many visits the new captures make is only known
     * once they are read.
     */
    import { _ } from 'svelte-i18n';
    import { explanation } from '../utils/explanation';
    import type { LiveNotice } from '../utils/explorer-live';

    interface Props {
        news: LiveNotice;
        /** The reader is on the first page, where new captures belong. */
        firstPage: boolean;
        onshow: () => void;
    }
    let { news, firstPage, onshow }: Props = $props();

    const announcement = $derived(
        news === 'new'
            ? $_('events.live.new_ready', { default: 'New captures are ready to show.' })
            : news === 'changed'
              ? $_('events.live.changed', { default: 'The list may have changed.' })
              : ''
    );
    const hint = $derived(
        news === 'new' && !firstPage
            ? $_('events.live.hint_first_page', { default: 'New captures are on the first page. This page stays as it is until you choose this.' })
            : $_('events.live.hint', { default: 'The list stays as it is until you choose this.' })
    );
</script>

<span class="sr-only" role="status" data-explorer-live-status>{announcement}</span>
{#if news !== 'none'}
    <button
        type="button"
        class="absolute left-0 top-full inline-flex min-h-6 items-center whitespace-nowrap rounded-sm text-sm font-semibold text-accent-ink underline underline-offset-2 focus-ring before:absolute before:-top-2 before:bottom-0 before:inset-x-0 lg:relative lg:top-0 lg:-my-1 lg:shrink-0"
        use:explanation={hint}
        onclick={onshow}
        data-explorer-live-updates={news}
    >
        {news === 'new' ? $_('events.live.show_new', { default: 'Show new captures' }) : $_('events.live.refresh', { default: 'Refresh list' })}
    </button>
{/if}
