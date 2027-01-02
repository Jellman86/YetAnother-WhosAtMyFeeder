<script lang="ts">
    import { readVersion, type VersionInfo } from '../api';
    import { docsRefForBranch } from '../app/app-version';
    import { APP_ICON_192_URL } from '../assets';
    import InstancePipeline from '../components/InstancePipeline.svelte';
    import InstanceSummary from '../components/InstanceSummary.svelte';
    import PrivacySummary from '../components/PrivacySummary.svelte';
    import { onMount } from 'svelte';
    import { fetchCommunityStats, fetchEvents, fetchFeederPortrait } from '../api';
    import type { Detection, FeederPortrait as FeederPortraitData } from '../api';
    import FeederPortrait from '../components/FeederPortrait.svelte';
    import FeederPortraitPlaceholder from '../components/FeederPortraitPlaceholder.svelte';
    import LazyModal from '../components/LazyModal.svelte';
    import { loadSpeciesDetailModal } from '../components/lazy-dialogs';
    import RecordDialogs from '../components/RecordDialogs.svelte';
    import type { RecordVideo } from '../components/record-video';
    import { detectionsStore } from '../stores/detections.svelte';
    import { rereadWhenNamesChange } from '../i18n/api-language.svelte';
    import { blockShownSpecies, undoOwnerDecision } from '../utils/species-block';
    import { authStore } from '../stores/auth.svelte';
    import { getErrorMessage, isTransientRequestError } from '../utils/error-handling';
    import { toastStore } from '../stores/toast.svelte';
    import { logger } from '../utils/logger';
    import { _ } from 'svelte-i18n';

    type Props = {
        onNavigate?: (path: string) => void;
    };

    let { onNavigate }: Props = $props();

    type LinkParts = {
        before: string;
        after: string;
    };

    const appVersion = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : 'unknown';
    const appVersionBase = appVersion.includes('+') ? appVersion.split('+')[0] : appVersion;
    let versionInfo = $state<VersionInfo>({
        version: appVersion,
        base_version: appVersionBase,
        git_hash: __GIT_HASH__,
        branch: typeof __APP_BRANCH__ === 'string' ? __APP_BRANCH__ : 'unknown'
    });

    $effect(() => {
        (async () => {
            try {
                const info = await readVersion();
                versionInfo = info;
            } catch {
                // Fall back to build-time version info when runtime fetch fails.
            }
        })();
    });

    // The opener states what this feeder has recorded, not what the software can do, beside
    // its latest visit. The wider count is how many installs reported to telemetry this week.
    let portrait = $state.raw<FeederPortraitData | null>(null);
    // Until the read settles its shape stands in, so the colophon does not move when it lands.
    let portraitFailed = $state(false);
    // With no picture there is no picture column, so the loading shape must know which to hold.
    // The last portrait's shape is remembered per browser; a first visit assumes a picture.
    const PORTRAIT_SHAPE_KEY = 'yawamf.about.portrait_has_picture';
    function rememberedPortraitHasPicture(): boolean {
        try {
            return localStorage.getItem(PORTRAIT_SHAPE_KEY) !== 'false';
        } catch {
            return true;
        }
    }
    function rememberPortraitShape(hasPicture: boolean): void {
        try {
            localStorage.setItem(PORTRAIT_SHAPE_KEY, String(hasPicture));
        } catch {
            // Storage can be refused; the page then holds the picture shape, as on a first visit.
        }
    }
    const expectPortraitPicture = rememberedPortraitHasPicture();
    let communityInstalls = $state<number | null>(null);
    let communityReadEnabled = $state<boolean | null>(null);
    let selectedEvent = $state<Detection | null>(null);
    let video = $state.raw<RecordVideo | null>(null);
    let selectedSpecies = $state<string | null>(null);
    let selectedScientificName = $state<string | null>(null);
    let openingEvent = $state<string | null>(null);
    let portraitRefresh = $state(0);
    let portraitGeneration = 0;

    function openSpecies(name: string, scientificName?: string | null): void {
        selectedSpecies = name;
        selectedScientificName = scientificName ?? null;
    }

    rereadWhenNamesChange(() => {
        portraitRefresh += 1;
    });

    async function openVisit(frigateEvent: string) {
        if (openingEvent) return;
        openingEvent = frigateEvent;
        try {
            const rows = await fetchEvents({ eventId: frigateEvent, limit: 1 });
            const detection = rows[0] ?? null;
            if (!detection) {
                toastStore.error($_('about.portrait.gone', { default: 'That visit is no longer in the history.' }));
                return;
            }
            selectedEvent = detection;
        } catch (error) {
            toastStore.error(getErrorMessage(error) || $_('common.error', { default: 'Action failed' }));
        } finally {
            openingEvent = null;
        }
    }

    async function loadPortrait(signal: AbortSignal, generation: number): Promise<void> {
        try {
            const next = await fetchFeederPortrait(signal);
            if (!signal.aborted && generation === portraitGeneration) {
                portrait = next;
                rememberPortraitShape(Boolean(next.latest_visit));
            }
        } catch (error) {
            if (signal.aborted || generation !== portraitGeneration) return;
            portraitFailed = true;
            // Without the portrait the page is still worth reading; it opens on the prose.
            if (isTransientRequestError(error)) {
                logger.warn('Feeder portrait unavailable', { message: getErrorMessage(error) });
            } else {
                logger.error('Failed to load the feeder portrait', error);
            }
        }
    }

    $effect(() => {
        const publicVersion = authStore.isGuest ? detectionsStore.publicHistoryVersion : 0;
        void publicVersion;
        void portraitRefresh;
        const generation = ++portraitGeneration;
        const controller = new AbortController();
        // A hidden or deleted visit must leave the page, including its downloaded film,
        // before a new public projection arrives. A failed refresh stays clear.
        portrait = null;
        portraitFailed = false;
        void loadPortrait(controller.signal, generation);
        return () => {
            controller.abort();
            if (generation === portraitGeneration) portraitGeneration += 1;
        };
    });

    onMount(() => {
        const controller = new AbortController();
        // Each read degrades on its own: a portrait without the community count, or the
        // count without a portrait, is still an About page.
        void fetchCommunityStats()
            .then((stats) => {
                if (controller.signal.aborted) return;
                communityInstalls = stats.active_installs ?? null;
                communityReadEnabled = stats.enabled;
            })
            .catch((error) => logger.warn('Community count unavailable', { message: getErrorMessage(error) }));
        return () => controller.abort();
    });

    function forgetVisit(frigateEvent: string): void {
        // The latest visit was deleted, hidden or renamed: the facts and the visit beside them move on.
        if (portrait?.latest_visit?.frigate_event === frigateEvent) portraitRefresh += 1;
    }

    const repoUrl = 'https://github.com/Jellman86/YetAnother-WhosAtMyFeeder';
    let docsRefBranch = $derived(docsRefForBranch(versionInfo.branch));

    const linkToken = '{link}';
    const splitLinkTemplate = (text: string): LinkParts => {
        const splitAt = text.indexOf(linkToken);
        if (splitAt === -1) {
            return { before: text, after: '' };
        }
        return {
            before: text.slice(0, splitAt),
            after: text.slice(splitAt + linkToken.length)
        };
    };

    let projectDescription = $derived(splitLinkTemplate($_('about.project_desc_1')));
    let creditsLinks = $derived([
        {
            href: 'https://github.com/mmcc-xx/WhosAtMyFeeder',
            label: 'WhosAtMyFeeder',
            parts: splitLinkTemplate($_('about.credits_list.inspiration'))
        },
        {
            href: 'https://frigate.video',
            label: 'Frigate',
            parts: splitLinkTemplate($_('about.credits_list.frigate'))
        },
        {
            href: 'https://github.com/tphakala/birdnet-go',
            label: 'BirdNET-Go',
            parts: splitLinkTemplate($_('about.credits_list.birdnet'))
        },
        {
            href: 'https://youtu.be/hCQCP-5g5bo',
            label: 'Ben Jordan',
            parts: splitLinkTemplate($_('about.credits_list.benjordan'))
        }
    ]);

    let quickActions = $derived([
        {
            href: `${repoUrl}/tree/${docsRefBranch}/docs`,
            label: $_('about.links.docs')
        },
        {
            href: `${repoUrl}/blob/${docsRefBranch}/CHANGELOG.md`,
            label: $_('about.view_changelog')
        },
        {
            href: `${repoUrl}/issues`,
            label: $_('about.links.issues')
        }
    ]);
</script>

<!-- The page uses the shell width like every other view; only running prose is held to a
     reading measure, so a wide screen gets wider panels rather than longer lines. From 1280 px the
     reference a reader looks up rather than reads through (what it stores and sends, the credits)
     stands in a side column, at about a line's measure. On narrower screens it follows, in reading order. -->
<div class="grid gap-6 xl:grid-cols-12 xl:items-start">
    <div class="min-w-0 space-y-6 xl:col-span-8" data-about-main>
        <!-- Colophon: what this is, in plain sentences -->
        <section id="about-project" aria-labelledby="about-project-heading" class="space-y-4 px-1 pt-2">
            <!-- On a phone the version sits on its own line; from 640px it has a slot of a fixed width
                 beside the title, cut short with the whole version in its title. Either way the
                 version's length (a long branch name in a development build, or the runtime version
                 replacing the build's) can never rewrap the title and move the page beneath it. -->
            <div class="flex flex-wrap items-start gap-x-4 gap-y-2">
                <div class="min-w-0 basis-full sm:basis-0 sm:grow">
                    <!-- The PageHeader already says "About" for owners; repeating it here was the
                         second half of the doubled heading. -->
                    <h2 id="about-project-heading" class="font-display text-3xl font-bold leading-tight text-strong">
                        {$_('app.full_title', { default: 'Yet Another WhosAtMyFeeder' })}
                    </h2>
                </div>
                <div class="flex min-w-0 basis-full sm:w-56 sm:shrink-0 sm:basis-auto sm:justify-end" data-about-version-slot>
                    <a
                        href={`${repoUrl}/blob/${docsRefBranch}/CHANGELOG.md`}
                        target="_blank"
                        rel="noopener noreferrer"
                        class="min-w-0 max-w-full truncate rounded-full border border-line px-3 py-1 font-mono text-xs text-muted transition-colors hover:border-accent-line focus-ring"
                        title={`v${versionInfo.version} · ${$_('about.view_changelog')}`}
                        data-about-version
                    >
                        <!-- The same full version string the footer shows, so the page never names two. -->
                        v{versionInfo.version}
                    </a>
                </div>
            </div>

            {#if portrait}
                <FeederPortrait
                    {portrait}
                    {communityInstalls}
                    {openingEvent}
                    onopenvisit={openVisit}
                    onopenspecies={openSpecies}
                />
            {:else}
                <FeederPortraitPlaceholder failed={portraitFailed} withCommunity={communityInstalls !== null} withPicture={expectPortraitPicture} />
            {/if}

            <div class="max-w-prose space-y-3 text-base leading-7 text-ink">
                <p>{$_('about.project_desc_2')}</p>
                <p>
                    {projectDescription.before}<a href="https://github.com/mmcc-xx/WhosAtMyFeeder" target="_blank" rel="noopener noreferrer" class="font-medium text-accent-ink underline underline-offset-2 focus-ring rounded-sm">WhosAtMyFeeder</a>{projectDescription.after}
                </p>
            </div>
        </section>

        <!-- How it works, annotated with what this instance is doing -->
        <section id="about-workflow" aria-labelledby="about-workflow-heading" class="card-base space-y-4 p-6">
            <div>
                <h2 id="about-workflow-heading" class="font-display text-xl font-bold text-strong">
                    {$_('about.how_it_works')}
                </h2>
                <p class="mt-1 text-sm text-muted">
                    {$_('about.pipeline.subtitle', {
                        default: 'The path a visit takes, and what this instance is doing at each step.'
                    })}
                </p>
            </div>
            <InstancePipeline />
        </section>

        <InstanceSummary {versionInfo} />
    </div>

    <!-- What it keeps, what it sends, who to thank: one closing row, or the side column from 1280 px -->
    <section class="card-base min-w-0 p-6 xl:col-span-4" aria-labelledby="about-close-heading" data-about-side>
        <h2 id="about-close-heading" class="sr-only">
            {$_('about.close.title', { default: 'Data, privacy and credits' })}
        </h2>
        <div class="grid gap-8 md:grid-cols-3 xl:grid-cols-1">
            <PrivacySummary {communityReadEnabled} />

            <section aria-labelledby="about-credits-heading">
                <h3 id="about-credits-heading" class="text-sm font-bold text-strong">
                    {$_('about.reference_thanks', { default: 'Reference & thanks' })}
                </h3>
                <ul class="mt-2 space-y-1.5 text-xs">
                    {#each quickActions as action}
                        <li>
                            <a
                                href={action.href}
                                target="_blank"
                                rel="noopener noreferrer"
                                class="group inline-flex min-h-11 items-center gap-1.5 text-accent-ink focus-ring"
                            >
                                <span class="group-hover:underline">{action.label}</span>
                                <!-- Sized in the icon rather than left to the display font, which
                                     rendered the bare arrow glyph far larger than its label. -->
                                <svg
                                    class="h-2.5 w-2.5 shrink-0 text-muted"
                                    viewBox="0 0 12 12"
                                    fill="none"
                                    stroke="currentColor"
                                    stroke-width="1.6"
                                    aria-hidden="true"
                                >
                                    <path stroke-linecap="round" stroke-linejoin="round" d="M4.25 2.75h5v5" />
                                    <path stroke-linecap="round" stroke-linejoin="round" d="M9.25 2.75 2.75 9.25" />
                                </svg>
                            </a>
                        </li>
                    {/each}
                </ul>

                <p class="mt-4 text-xs font-semibold text-strong">
                    {$_('about.thanks_to', { default: 'Thanks to' })}
                </p>
                <!-- The same ruled rows as "What it stores", each a touch target tall, so the three columns keep one rhythm. -->
                <ul class="mt-2 divide-y divide-line text-xs text-muted">
                    {#each creditsLinks as credit}
                        <li>
                            {credit.parts.before}<a href={credit.href} target="_blank" rel="noopener noreferrer" class="inline-flex min-h-11 items-center font-medium text-accent-ink underline underline-offset-2 focus-ring rounded-sm">{credit.label}</a>{credit.parts.after}
                        </li>
                    {/each}
                    <!-- The rows above are a touch target tall; these match, so the list keeps one rhythm. -->
                    <li class="flex min-h-11 items-center">{$_('about.credits_list.ai_assistants')}</li>
                    <li class="flex min-h-11 items-center">{$_('about.flaticon_credit')}</li>
                </ul>
            </section>
        </div>
    </section>
</div>

<RecordDialogs
    bind:record={selectedEvent}
    bind:video
    onViewSpecies={(species: string, scientificName?: string | null) => openSpecies(species, scientificName)}
    {onNavigate}
    onDeleteSuccess={(frigateEvent: string) => forgetVisit(frigateEvent)}
    onHideSuccess={(frigateEvent: string, _time: string | undefined, isHidden: boolean) => {
        if (isHidden) forgetVisit(frigateEvent);
    }}
    onblock={async (detection) => {
        const blocked = await blockShownSpecies(detection);
        forgetVisit(detection.frigate_event);
        return blocked;
    }}
    onundo={async (detection, undoToken) => {
        const restored = await undoOwnerDecision(detection, undoToken);
        forgetVisit(detection.frigate_event);
        return restored;
    }}
/>
{#if selectedSpecies}
    <LazyModal loader={loadSpeciesDetailModal} onclose={() => { selectedSpecies = null; selectedScientificName = null; }}>
        {#snippet children(SpeciesDetailModal)}
            {#if selectedSpecies}
                <SpeciesDetailModal
                    speciesName={selectedSpecies}
                    scientificName={selectedScientificName}
                    {onNavigate}
                    onclose={() => { selectedSpecies = null; selectedScientificName = null; }}
                />
            {/if}
        {/snippet}
    </LazyModal>
{/if}
