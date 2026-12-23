<script lang="ts">
    import { locale, _ } from 'svelte-i18n';
    import { onMount, tick } from 'svelte';
    import { setAppLocale } from '../i18n';
    import { apiLanguage } from '../i18n/api-language.svelte';
    import { LANGUAGE_CHOICES } from '../i18n/language-choices';
    import type { SupportedLocale } from '../i18n/languages';
    import { filterLocales } from '../i18n/locale-search';
    import LanguageFlag from './LanguageFlag.svelte';

    const MAX_MENU_HEIGHT = 480;
    const languageNames: Record<string, string> = Object.fromEntries(LANGUAGE_CHOICES.map(({ code, name }) => [code, name]));

    let { dropUp = false, compact = false }: { dropUp?: boolean; compact?: boolean } = $props();
    const listId = $props.id();

    let showDropdown = $state(false);
    let query = $state('');
    let measuredUp = $state(false);
    let opensUp = $derived(dropUp || measuredUp);
    let root: HTMLDivElement | undefined = $state();
    let trigger: HTMLButtonElement | undefined = $state();
    let menu: HTMLDivElement | undefined = $state();
    let list: HTMLDivElement | undefined = $state();
    let searchInput: HTMLInputElement | undefined = $state();
    let menuLeft = $state(0);
    let menuMaxHeight = $state(MAX_MENU_HEIGHT);
    let positioned = $state(false);
    let currentLocaleValue = $state<SupportedLocale>('en');
    let languageChanging = $state(false);
    let languageError = $state(false);

    const filteredLocales = $derived(filterLocales(LANGUAGE_CHOICES, query));
    const currentLabel = $derived(languageNames[currentLocaleValue || 'en'] || 'English');

    onMount(() => {
        return locale.subscribe((value) => {
            const match = LANGUAGE_CHOICES.find((choice) => choice.code === value);
            currentLocaleValue = match ? match.code : 'en';
        });
    });

    $effect(() => {
        if (!showDropdown) return;

        function closeOnOutsidePointer(event: PointerEvent): void {
            if (root && !root.contains(event.target as Node)) close({ refocus: false });
        }

        function closeOnEscape(event: KeyboardEvent): void {
            if (event.isComposing || event.key !== 'Escape') return;
            event.preventDefault();
            close({ refocus: true });
        }

        function handleResize(): void {
            positionMenu(true);
        }

        // Direction is locked on open and resize so filtering fewer rows never flips the popover
        // mid-search; horizontal position follows any ongoing sidebar collapse animation.
        let frame = requestAnimationFrame(function follow() {
            if (positioned) positionMenu(false);
            frame = requestAnimationFrame(follow);
        });

        document.addEventListener('pointerdown', closeOnOutsidePointer);
        document.addEventListener('keydown', closeOnEscape);
        window.addEventListener('resize', handleResize);
        return () => {
            cancelAnimationFrame(frame);
            document.removeEventListener('pointerdown', closeOnOutsidePointer);
            document.removeEventListener('keydown', closeOnEscape);
            window.removeEventListener('resize', handleResize);
        };
    });

    function positionMenu(remeasureDirection: boolean): void {
        if (!trigger || !menu || !root) return;
        const triggerRect = trigger.getBoundingClientRect();
        const spaceBelow = window.innerHeight - triggerRect.bottom;
        const spaceAbove = triggerRect.top;
        if (remeasureDirection) {
            const desired = Math.min(menu.scrollHeight, MAX_MENU_HEIGHT);
            measuredUp = spaceBelow < desired + 8 && spaceAbove > spaceBelow;
        }
        const openUpward = dropUp || measuredUp;
        menuMaxHeight = Math.max(0, Math.min(MAX_MENU_HEIGHT, (openUpward ? spaceAbove : spaceBelow) - 8));
        if (compact) {
            const width = menu.offsetWidth;
            const left = Math.max(8, Math.min(triggerRect.left + (triggerRect.width - width) / 2, window.innerWidth - width - 8));
            menuLeft = left - root.getBoundingClientRect().left;
        }
        positioned = true;
    }

    // While a language loads the options are aria-disabled, not disabled: a disabled button drops
    // keyboard focus to the page, and an option stays focusable when it cannot be chosen.
    async function setLanguage(lang: SupportedLocale): Promise<void> {
        if (languageChanging) return;
        languageChanging = true;
        languageError = false;
        const changed = await setAppLocale(lang);
        languageChanging = false;
        languageError = !changed;
        if (changed) close({ refocus: true });
    }

    async function open(): Promise<void> {
        showDropdown = true;
        query = '';
        languageError = false;
        menuMaxHeight = MAX_MENU_HEIGHT;
        positioned = false;
        await tick();
        positionMenu(true);
        await tick();
        searchInput?.focus();
    }

    function close({ refocus }: { refocus: boolean }): void {
        showDropdown = false;
        query = '';
        if (refocus) trigger?.focus();
    }

    function focusOptionAt(index: number): void {
        const target = filteredLocales[index];
        if (!target) return;
        list?.querySelector<HTMLButtonElement>(`[data-locale="${target.code}"]`)?.focus();
    }

    function clearSearch(): void {
        query = '';
        searchInput?.focus();
    }

    function handleFocusOut(event: FocusEvent): void {
        if (showDropdown && root && !root.contains(event.relatedTarget as Node | null)) {
            close({ refocus: false });
        }
    }

    function onTriggerKeydown(event: KeyboardEvent): void {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            void open();
        }
    }

    function handleSearchKeydown(event: KeyboardEvent): void {
        if (event.isComposing) return;
        if (event.key === 'ArrowDown') {
            if (filteredLocales.length === 0) return;
            event.preventDefault();
            focusOptionAt(0);
        } else if (event.key === 'ArrowUp') {
            if (filteredLocales.length === 0) return;
            event.preventDefault();
            focusOptionAt(filteredLocales.length - 1);
        } else if (event.key === 'Home' && query.length === 0) {
            if (filteredLocales.length === 0) return;
            event.preventDefault();
            focusOptionAt(0);
        } else if (event.key === 'End' && query.length === 0) {
            if (filteredLocales.length === 0) return;
            event.preventDefault();
            focusOptionAt(filteredLocales.length - 1);
        } else if (event.key === 'Enter' && filteredLocales.length > 0) {
            event.preventDefault();
            void setLanguage(filteredLocales[0].code);
        }
    }

    function onOptionKeydown(event: KeyboardEvent, index: number): void {
        if (event.key === 'ArrowDown') {
            event.preventDefault();
            focusOptionAt(Math.min(index + 1, filteredLocales.length - 1));
        } else if (event.key === 'ArrowUp') {
            event.preventDefault();
            if (index === 0) searchInput?.focus();
            else focusOptionAt(index - 1);
        } else if (event.key === 'Home') {
            event.preventDefault();
            focusOptionAt(0);
        } else if (event.key === 'End') {
            event.preventDefault();
            focusOptionAt(filteredLocales.length - 1);
        }
    }
</script>

<div class="relative" bind:this={root} onfocusout={handleFocusOut}>
    <button
        bind:this={trigger}
        type="button"
        onclick={() => (showDropdown ? close({ refocus: false }) : void open())}
        onkeydown={onTriggerKeydown}
        class={compact
            ? 'btn btn-ghost min-h-11 min-w-11 p-2.5 rounded-xl hover:bg-surface-raised text-muted transition-all duration-200 focus-ring'
            : 'btn btn-ghost min-h-11 min-w-11 flex items-center gap-2 px-3 py-2 rounded-xl hover:bg-surface-raised text-muted transition-all duration-200 focus-ring'}
        aria-label={currentLabel}
        title={compact ? currentLabel : undefined}
        aria-haspopup="listbox"
        aria-expanded={showDropdown}
        aria-controls={showDropdown ? listId : undefined}
    >
        {#if compact}
            <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 5h12M9 3v2m1.048 9.5A18.022 18.022 0 016.412 9m6.088 9h7M11 21l5-10 5 10M12.751 5C11.783 10.77 8.07 15.61 3 18.129" />
            </svg>
        {:else}
            <LanguageFlag code={currentLocaleValue} />
            <span class="text-xs font-bold truncate">{currentLabel}</span>
            <svg class="h-3.5 w-3.5 shrink-0 text-muted transition-transform {showDropdown ? 'rotate-180' : ''}" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
            </svg>
        {/if}
    </button>

    {#if showDropdown}
        <div
            bind:this={menu}
            class="absolute {compact ? '' : 'right-0'} w-56 bg-surface rounded-2xl shadow-2xl border border-line z-60 flex flex-col overflow-hidden p-1.5 {opensUp ? 'bottom-full mb-2' : 'top-full mt-2'}"
            style:left={compact ? `${menuLeft}px` : undefined}
            style:max-width="calc(100vw - 1rem)"
            style:max-height={`${menuMaxHeight}px`}
            style:visibility={positioned ? 'visible' : 'hidden'}
        >
            <div class="border-b border-line mb-1 shrink-0 pb-1">
                <div class="relative flex items-center">
                    <svg class="pointer-events-none absolute left-2.5 h-4 w-4 text-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-4.35-4.35M17 11a6 6 0 11-12 0 6 6 0 0112 0z" />
                    </svg>
                    <input
                        bind:this={searchInput}
                        bind:value={query}
                        type="text"
                        role="searchbox"
                        autocomplete="off"
                        spellcheck="false"
                        aria-label={$_('common.language_search_placeholder', { default: 'Search languages…' })}
                        aria-controls={listId}
                        placeholder={$_('common.language_search_placeholder', { default: 'Search languages…' })}
                        class="min-h-11 w-full rounded-xl border-0 bg-transparent py-2 pl-9 text-sm text-ink outline-none placeholder:text-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus {query ? 'pr-11' : 'pr-3'}"
                        onkeydown={handleSearchKeydown}
                    />
                    {#if query}
                        <button
                            type="button"
                            class="btn btn-ghost absolute right-0 min-h-11 min-w-11 rounded-xl p-0 text-muted hover:bg-surface-raised hover:text-ink focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
                            aria-label={$_('common.language_clear_search', { default: 'Clear search' })}
                            onclick={clearSearch}
                        >
                            <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                            </svg>
                        </button>
                    {/if}
                </div>
            </div>

            <div
                bind:this={list}
                id={listId}
                role="listbox"
                tabindex="-1"
                aria-label={$_('settings.language_selector', { default: 'Language' })}
                class="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-0.5"
            >
                {#each filteredLocales as { code, name }, index (code)}
                    <button
                        type="button"
                        role="option"
                        aria-selected={currentLocaleValue === code}
                        aria-disabled={languageChanging || undefined}
                        data-locale={code}
                        tabindex="-1"
                        onclick={() => void setLanguage(code)}
                        onkeydown={(event) => onOptionKeydown(event, index)}
                        class="btn min-h-11 min-w-11 w-full justify-between gap-2 px-3 py-2 text-left text-sm font-bold rounded-xl transition-all focus-ring aria-disabled:cursor-wait aria-disabled:opacity-70
                               {currentLocaleValue === code
                                   ? 'bg-accent text-accent-fg'
                                   : 'text-muted hover:bg-surface-raised'}"
                    >
                        <span class="flex min-w-0 items-center gap-2.5">
                            <LanguageFlag {code} />
                            <span class="truncate">{name}</span>
                        </span>
                        {#if currentLocaleValue === code}
                            <svg class="h-4 w-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" data-language-check>
                                <path d="M3.5 8.5l3 3 6-7" />
                            </svg>
                        {/if}
                    </button>
                {/each}
            </div>

            <!-- Always mounted outside the listbox so screen readers hear loading and empty states cleanly. -->
            <p
                role="status"
                data-language-changing
                class={apiLanguage.changingTo || filteredLocales.length === 0 ? 'px-3 py-2 text-center text-xs font-medium leading-5 text-muted' : 'sr-only'}
            >
                {#if apiLanguage.changingTo}
                    {$_('common.language_changing', { default: 'Changing to {language}…', values: { language: languageNames[apiLanguage.changingTo] } })}
                {:else if filteredLocales.length === 0}
                    {$_('common.language_no_matches', { default: 'No languages match "{query}".', values: { query: query.trim() } })}
                {/if}
            </p>

            {#if languageError}
                <p class="px-3 py-2 text-xs font-medium leading-5 text-status-attention" role="alert" data-language-error>
                    {$_('common.language_load_error', { default: 'That language could not be loaded. Check your connection and try again.' })}
                </p>
            {/if}
        </div>
    {/if}
</div>
