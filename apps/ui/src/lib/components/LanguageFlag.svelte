<script lang="ts">
    import type { SupportedLocale } from '../i18n/languages';

    // Crisp inline SVG flags render consistently across Windows, macOS, and Linux
    // (Windows renders Unicode flag emoji as raw two-letter codes). `overflow-hidden`
    // clips each flag cleanly without clipPath IDs that would collide across repeated
    // instances. `aria-hidden="true"` keeps each option's accessible name its exact endonym.
    let { code, class: className = 'h-3.5 w-5' }: { code: SupportedLocale; class?: string } = $props();
</script>

<svg
    class="shrink-0 overflow-hidden rounded-xs {className}"
    viewBox="0 0 20 14"
    aria-hidden="true"
    focusable="false"
>
    {#if code === 'en'}
        <!-- United Kingdom (Union Jack) -->
        <rect width="20" height="14" fill="#012169" />
        <path d="M0 0L20 14M20 0L0 14" stroke="#FFFFFF" stroke-width="2.8" />
        <path d="M0 0L20 14M20 0L0 14" stroke="#C8102E" stroke-width="1.4" />
        <path d="M10 0V14M0 7H20" stroke="#FFFFFF" stroke-width="4.4" />
        <path d="M10 0V14M0 7H20" stroke="#C8102E" stroke-width="2.6" />
    {:else if code === 'de'}
        <!-- Germany -->
        <rect width="20" height="4.67" y="0" fill="#111111" />
        <rect width="20" height="4.67" y="4.67" fill="#DD0000" />
        <rect width="20" height="4.67" y="9.33" fill="#FFCE00" />
    {:else if code === 'es'}
        <!-- Spain -->
        <rect width="20" height="3.5" y="0" fill="#AA151B" />
        <rect width="20" height="7" y="3.5" fill="#F1BF00" />
        <rect width="20" height="3.5" y="10.5" fill="#AA151B" />
        <rect x="4.5" y="5.1" width="2.4" height="3.4" rx="0.5" fill="#AA151B" opacity="0.85" />
        <rect x="5" y="5.7" width="1.4" height="2" rx="0.2" fill="#F1BF00" opacity="0.85" />
    {:else if code === 'fr'}
        <!-- France -->
        <rect width="6.67" height="14" x="0" fill="#002395" />
        <rect width="6.67" height="14" x="6.67" fill="#FFFFFF" />
        <rect width="6.67" height="14" x="13.33" fill="#ED2939" />
    {:else if code === 'it'}
        <!-- Italy -->
        <rect width="6.67" height="14" x="0" fill="#009246" />
        <rect width="6.67" height="14" x="6.67" fill="#FFFFFF" />
        <rect width="6.67" height="14" x="13.33" fill="#CE2B37" />
    {:else if code === 'ja'}
        <!-- Japan -->
        <rect width="20" height="14" fill="#FFFFFF" />
        <circle cx="10" cy="7" r="4" fill="#BC002D" />
    {:else if code === 'pl'}
        <!-- Poland -->
        <rect width="20" height="7" y="0" fill="#FFFFFF" />
        <rect width="20" height="7" y="7" fill="#DC143C" />
    {:else if code === 'pt'}
        <!-- Brazil (pt locales use Brazilian Portuguese) -->
        <rect width="20" height="14" fill="#009B3A" />
        <polygon points="10,1.6 18.2,7 10,12.4 1.8,7" fill="#FEDF00" />
        <circle cx="10" cy="7" r="3.1" fill="#002776" />
        <path d="M7.1 6.3A5.2 5.2 0 0 1 12.9 7.8" stroke="#FFFFFF" stroke-width="0.9" fill="none" />
    {:else if code === 'ru'}
        <!-- Russia -->
        <rect width="20" height="4.67" y="0" fill="#FFFFFF" />
        <rect width="20" height="4.67" y="4.67" fill="#0039A6" />
        <rect width="20" height="4.67" y="9.33" fill="#D52B1E" />
    {:else if code === 'zh'}
        <!-- China -->
        <rect width="20" height="14" fill="#DE2910" />
        <polygon
            points="4.2,2.1 4.7,3.7 6.4,3.7 5.0,4.7 5.5,6.3 4.2,5.3 2.9,6.3 3.4,4.7 2.0,3.7 3.7,3.7"
            fill="#FFDE00"
        />
        <circle cx="8.1" cy="2.0" r="0.55" fill="#FFDE00" />
        <circle cx="9.2" cy="3.2" r="0.55" fill="#FFDE00" />
        <circle cx="9.2" cy="4.9" r="0.55" fill="#FFDE00" />
        <circle cx="8.1" cy="6.1" r="0.55" fill="#FFDE00" />
    {/if}
    <!-- Drawn on top of every flag fill (CSS inset box-shadow paints behind SVG rects). -->
    <rect x="0.25" y="0.25" width="19.5" height="13.5" rx="1.75" fill="none" stroke="rgb(var(--line))" stroke-width="0.5" />
</svg>
