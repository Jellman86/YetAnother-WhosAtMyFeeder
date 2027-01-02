<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { _ } from 'svelte-i18n';
  import { get } from 'svelte/store';
  import ErrorBoundary from './lib/components/ErrorBoundary.svelte';
  import MobileTopBar from './lib/components/MobileTopBar.svelte';
  import Sidebar from './lib/components/Sidebar.svelte';
  import Footer from './lib/components/Footer.svelte';
  import AppPageHeader from './lib/components/AppPageHeader.svelte';
  import UpdateBanner from './lib/components/UpdateBanner.svelte';
  import UpdateIndicator from './lib/components/UpdateIndicator.svelte';
  import Toast from './lib/components/Toast.svelte';
  import ConfirmDialog from './lib/components/ConfirmDialog.svelte';
  import KeyboardShortcuts from './lib/components/KeyboardShortcuts.svelte';
  import ConnectionStatus from './lib/components/ConnectionStatus.svelte';
  import { liveFeedState } from './lib/utils/live-feed-state';
  import type { SummaryRequest } from './lib/utils/system-status';
  import { serviceConnectionsStore } from './lib/stores/service_connections.svelte';
  import BackendStatusScreen from './lib/components/BackendStatusScreen.svelte';
  import LazyRoute from './lib/components/LazyRoute.svelte';
  import LazyModal from './lib/components/LazyModal.svelte';
  import Login from './lib/components/Login.svelte';
  import { setupWizardStore } from './lib/stores/setup_wizard.svelte';
  import { announceSettingsChanged, checkHealth, fetchEventClassificationStatus, invalidateClassifierStatus, setAuthErrorCallback } from './lib/api';
  import { isSystemStatus } from './lib/api/status';
  import { systemStatusStore, verdictFor } from './lib/stores/system_status.svelte';
  import { serverJobsStore } from './lib/stores/server_jobs.svelte';
  import { createStreamTicket } from './lib/api/auth';
  import { resolveStreamUrl } from './lib/app/stream-url';
  import { themeStore } from './lib/stores/theme.svelte';
  import { layoutStore } from './lib/stores/layout.svelte';
import { accessibilityApplied } from './lib/stores/accessibility_applied.svelte';
import { unsavedChanges } from './lib/stores/unsaved-changes';
  import { settingsStore } from './lib/stores/settings.svelte';
  import { publicSettingsStore } from './lib/stores/public_settings.svelte';
  import { detectionsStore } from './lib/stores/detections.svelte';
  import { liveLabelNames } from './lib/live-label-names';
  import { rereadWhenNamesChange } from './lib/i18n/api-language.svelte';
  import { authStore } from './lib/stores/auth.svelte';
  import { notificationCenter } from './lib/stores/notification_center.svelte';
  import { jobProgressStore } from './lib/stores/job_progress.svelte';
  import { analysisQueueStatusStore } from './lib/stores/analysis_queue_status.svelte';
  import { toastStore } from './lib/stores/toast.svelte';
  import { notificationPolicy } from './lib/notifications/policy';
  import { announcer } from './lib/components/Announcer.svelte';
  import { installAnalysisAnnouncements } from './lib/app/install-analysis-announcements';
  import { addObservationEntry } from './lib/app/add-observation';
  import { PHONE_SHELL_QUERY } from './lib/app/shell-breakpoint';
  import Announcer from './lib/components/Announcer.svelte';
  import GlobalProgress from './lib/components/GlobalProgress.svelte';
  import { initKeyboardShortcuts } from './lib/utils/keyboard-shortcuts';
  import { logger } from './lib/utils/logger';
  import { LiveUpdateCoordinator } from './lib/app/live-updates';
  import { newBirdAnnouncement } from './lib/app/live-announcement';
  import { gardenHistory } from './lib/stores/garden_history.svelte';
  import { audioActivity } from './lib/stores/audio_activity.svelte';
  import { guestHistoryRefreshDelayMs } from './lib/app/public-refresh-budget';
  import { createPublicHistoryRefresh } from './lib/app/public-history-refresh';
  import { createDeployRecovery } from './lib/app/deploy-recovery';
  import { lazyComponent } from './lib/app/lazy-component';
  import { settingsSectionFromRoute } from './lib/settings/settings-route';
  import {
      canonicalizeNotificationRouteForAccess,
      getCanonicalNotificationRoute,
      isNotificationRoute
  } from './lib/app/notifications_route';
  import { createReclassifyRecovery } from './lib/app/reclassify_recovery';
  import { createSingleFlightRunner } from './lib/app/single-flight';
  import { refreshCoordinator } from './lib/stores/refresh_coordinator.svelte';
  import { pageRefreshAction } from './lib/stores/page_refresh_action.svelte';
  import type { PageNavigation } from './lib/app/page-navigation';
  import { appApiPath, fromAppPath, toAppPath } from './lib/app/url-base';
  import { documentTitle, routeIdFor, routeOffersRefresh, type RouteId } from './lib/app/route-title';
  import { createRoutePrefetch } from './lib/app/route-prefetch';
  import { applyRouteNavigation, handleModalPopState } from './lib/utils/modal-history';
  import { consumeAuthCallbackParams } from './lib/utils/auth-fragment';

  // Card analyses are spoken once for the page, aggregated, through the shared announcer below.
  installAnalysisAnnouncements();

  const loadDashboardPage = lazyComponent(() => import('./lib/pages/Dashboard.svelte'));
  const loadEventsPage = lazyComponent(() => import('./lib/pages/Events.svelte'));
  const loadSpeciesPage = lazyComponent(() => import('./lib/pages/Species.svelte'));
  const loadAudioHistoryPage = lazyComponent(() => import('./lib/pages/AudioHistory.svelte'));
  const loadFamilyTreePage = lazyComponent(() => import('./lib/pages/FamilyTree.svelte'));
  const loadSettingsPage = lazyComponent(() => import('./lib/pages/Settings.svelte'));
  const loadAboutPage = lazyComponent(() => import('./lib/pages/About.svelte'));
  const loadNotificationsPage = lazyComponent(() => import('./lib/pages/Notifications.svelte'));
  const loadHealthPage = lazyComponent(() => import('./lib/pages/Health.svelte'));
  const loadModelEvaluationPage = lazyComponent(() => import('./lib/pages/ModelEvaluation.svelte'));
  const loadManualObservationPage = lazyComponent(() => import('./lib/pages/ManualObservation.svelte'));
  // The setup wizard runs once per install, so every later visit skips downloading it.
  const loadFirstRunWizard = lazyComponent(() => import('./lib/pages/FirstRunWizard.svelte'));
  const loadWizardShell = lazyComponent(() => import('./lib/components/setup/WizardShell.svelte'));
  // Pointing at a page's link starts loading its code, so the click shows it without a wait.
  const prefetchRoute = createRoutePrefetch({
      dashboard: loadDashboardPage,
      explorer: loadEventsPage,
      add_observation: loadManualObservationPage,
      leaderboard: loadSpeciesPage,
      audio_history: loadAudioHistoryPage,
      family_tree: loadFamilyTreePage,
      settings: loadSettingsPage,
      notifications: loadNotificationsPage,
      health: loadHealthPage,
      model_evaluation: loadModelEvaluationPage,
      about: loadAboutPage
  });

  let isSidebarCollapsed = $derived(layoutStore.sidebarCollapsed);
  let isMobile = $state(false);

  // Router state. The fragment is kept beside the route, not in it, so every route comparison stays
  // on the path; a page that has places inside it (Settings' parts) follows it.
  let currentRoute = $state('/');
  let currentHash = $state('');
  let dashboardRefreshKey = $state(0);
  let dashboardLoadFailed = $state(false);
  let globalProgressHasScrolled = $state(false);

  const routeId = $derived(routeIdFor(currentRoute));
  // Each title is the label its navigation item carries, so the heading names the page you chose.
  let pageTitle = $derived.by(() => {
      switch (routeId) {
          case 'dashboard': return $_('nav.dashboard', { default: 'Dashboard' });
          case 'explorer': return $_('nav.explorer', { default: 'Explorer' });
          case 'add_observation': return $_('nav.add_observation', { default: 'Add observation' });
          case 'leaderboard': return $_('nav.leaderboard', { default: 'Leaderboard' });
          case 'audio_history': return $_('nav.audio_history', { default: 'Audio history' });
          case 'family_tree': return $_('taxonomy.small_heading', { default: 'Family tree' });
          case 'notifications': return $_('nav.notifications', { default: 'Notifications' });
          case 'health': return $_('nav.health', { default: 'Health' });
          case 'settings': return $_('settings.title', { default: 'Settings' });
          case 'model_evaluation': return $_('model_eval.page_title', { default: 'Model evaluation' });
          case 'about': return $_('nav.about', { default: 'About' });
          default: return '';
      }
  });
  let pageSubtitle = $derived.by(() => {
      switch (routeId) {
          case 'dashboard': return $_('page_subtitle.dashboard', { default: 'The last 24 hours at your feeder, and anything waiting on you.' });
          case 'explorer': return $_('page_subtitle.events', { default: 'Browse, filter, and manage every classified visit.' });
          case 'add_observation': return $_('page_subtitle.add_observation', { default: 'Classify your own photo or video, review the evidence, and add it to your history.' });
          case 'leaderboard': return $_('page_subtitle.species', { default: 'Which birds visit most, how often, and when.' });
          case 'audio_history': return $_('page_subtitle.audio_history', { default: 'Calls BirdNET-Go has heard, by species and source.' });
          case 'notifications': return $_('page_subtitle.notifications', { default: 'Visits, alerts and background work, newest first.' });
          case 'health': return $_('page_subtitle.health', { default: 'Whether YA-WAMF is working, what the host is doing, and what happened.' });
          // One line about the open tab, not a list of every tab.
          case 'settings': return $_(`page_subtitle.settings_section.${settingsSectionFromRoute(currentRoute)}`);
          case 'model_evaluation': return $_('page_subtitle.model_evaluation', { default: 'How often each installed model names a bird correctly, and how fast.' });
          case 'about': return $_('page_subtitle.about', { default: 'What this feeder has recorded, how YA-WAMF works, and what it stores and sends.' });
          default: return '';
      }
  });
  // One h1 per page. The Dashboard's day bar carries its own header row (title, period switch,
  // feed status, and the owner's controls), so AppPageHeader renders above other routes only
  // (and as a fallback on Dashboard if its page chunk fails to load); guests still get a named
  // header on their routes without owner controls.
  const GUEST_TITLED_ROUTES: ReadonlySet<RouteId> = new Set(['explorer', 'leaderboard', 'audio_history', 'family_tree', 'about']);
  let showPageHeader = $derived(
      routeId !== null &&
          (routeId !== 'dashboard' || dashboardLoadFailed) &&
          (!authStore.isGuest || dashboardLoadFailed || GUEST_TITLED_ROUTES.has(routeId))
  );
  $effect(() => {
      if (routeId !== 'dashboard') {
          dashboardLoadFailed = false;
      }
  });
  let notFoundTitle = $derived($_('not_found.title', { default: 'This page does not exist' }));

  // The tab names the page too, so a reader with several tabs open can tell them apart.
  $effect(() => {
      document.title = documentTitle(
          requiresLogin
              ? $_('auth.login', { default: 'Sign in' })
              : routeId === null
                ? notFoundTitle
                : pageTitle
      );
  });

  function syncGlobalProgressSticky() {
      if (typeof window === 'undefined') return;
      globalProgressHasScrolled = window.scrollY > 0;
  }

  const GARDEN_REVIEW_ROUTE = '/events?visitors=garden&review=pending';

  function normalizeRouteForCurrentAccess(path: string): string {
      const settingsRoute = normalizeSettingsRoute(path);
      if (settingsRoute !== path) return settingsRoute;
      if (!authStore.statusLoaded) {
          return getCanonicalNotificationRoute(path) ?? path;
      }
      return canonicalizeNotificationRouteForAccess(path, authStore.showSettings);
  }

  function normalizeSettingsRoute(path: string): string {
      // Health was a Settings tab, and before that an errors page; both addresses open the page.
      if (path === '/settings/health' || path.startsWith('/settings/health/') || path === '/settings/errors' || path.startsWith('/settings/errors/')) {
          return '/system-health';
      }
      // Garden review moved into the Explorer; old links open the same work there.
      if (path === '/garden' || path.startsWith('/garden/')) {
          return GARDEN_REVIEW_ROUTE;
      }
      return path;
  }

  // Accessibility Logic. Applied here rather than on the Settings page, so it holds on every
  // route and survives a reload; accessibilityApplied writes the order once (this device, then the
  // defaults being edited, then the saved defaults, then the public payload a guest reads).
  const highContrast = $derived(accessibilityApplied.highContrast);
  const dyslexiaFont = $derived(accessibilityApplied.dyslexiaFont);
  const reducedMotion = $derived(accessibilityApplied.reducedMotion);

  $effect(() => {
      document.documentElement.classList.toggle('high-contrast', highContrast);
      themeStore.setHighContrast(highContrast);
  });
  $effect(() => {
      document.documentElement.classList.toggle('font-dyslexic', dyslexiaFont);
  });
  $effect(() => {
      document.documentElement.classList.toggle('reduced-motion', reducedMotion);
  });

  function navigate(path: string, opts: PageNavigation = {}) {
      const hashAt = path.indexOf('#');
      const fragment = hashAt < 0 ? '' : path.slice(hashAt);
      const targetPath = normalizeRouteForCurrentAccess(hashAt < 0 ? path : path.slice(0, hashAt)) + fragment;
      // A page holding unsaved work is asked before an in-app navigation; nothing has moved yet.
      // Back and Forward are never held: the page keeps its draft for the return instead.
      if (unsavedChanges.warningFor(targetPath)) {
          void unsavedChanges.allowLeaving(targetPath).then((leave) => {
              if (leave) goTo(targetPath, opts);
          });
          return;
      }
      goTo(targetPath, opts);
  }

  function goTo(targetPath: string, opts: PageNavigation) {
      const isDashboardRefresh = targetPath === '/' && currentRoute === '/' && !opts.replace;
      if (isDashboardRefresh) {
          dashboardLoadFailed = false;
          dashboardRefreshKey += 1;
      }
      const hashAt = targetPath.indexOf('#');
      const route = hashAt < 0 ? targetPath : targetPath.slice(0, hashAt);
      const hash = hashAt < 0 ? '' : targetPath.slice(hashAt);
      applyRouteNavigation(toAppPath(route) + hash, {
          replace: opts.replace,
          returnTo: opts.returnTo === undefined ? undefined : toAppPath(opts.returnTo),
          // A page reads its address as it opens, so it opens once the address is its own.
          onapplied: () => {
              currentRoute = route;
              currentHash = hash;
              refreshCoordinator.onNavigate();
          }
      });
  }

  // Setup left unfinished comes back for the owner, who may have had to sign in first.
  $effect(() => {
      return setupWizardStore.registerNavigator(navigate);
  });
  $effect(() => {
      if (authStore.statusLoaded && !authStore.needsInitialSetup && authStore.hasOwnerAccess) {
          untrack(() => setupWizardStore.resumeInterrupted());
      }
  });

  // Route guard: settings page should only be accessible when authenticated
  // (or when auth is disabled entirely).
  $effect(() => {
      if (!authStore.statusLoaded || !authStore.statusHealthy) return;
      if (authStore.needsInitialSetup) return;
      const isOwnerOnly = isNotificationRoute(currentRoute)
          || currentRoute.startsWith('/settings') || currentRoute === '/system-health' || currentRoute.startsWith('/system-health/') || currentRoute.startsWith('/diagnostics/model-eval') || currentRoute.startsWith('/observations/new');
      if (!isOwnerOnly) return;

      if (!authStore.showSettings) {
          authStore.requestLogin();
          navigate('/', { replace: true });
      }
  });

  $effect(() => {
      if (!authStore.statusLoaded) return;
      notificationCenter.filterForAccess(authStore.showSettings);
  });

  $effect(() => {
      if (!authStore.statusLoaded || !authStore.statusHealthy) return;
      if (!currentRoute.startsWith('/notifications') && !currentRoute.startsWith('/jobs')) return;

      const allowedRoute = canonicalizeNotificationRouteForAccess(currentRoute, authStore.showSettings);
      if (allowedRoute !== currentRoute) {
          navigate(allowedRoute, { replace: true });
      }
  });

  // SSE connection management
  let evtSource: EventSource | null = $state(null);
  let reconnectAttempts = $state(0);
  let reconnectTimeout: number | null = $state(null);
  let isReconnecting = $state(false);
  let mobileSidebarOpen = $state(false);
  const BACKEND_STATUS_RETRY_MS = 5_000;
  const STALE_RECLASSIFY_STATUS_POLL_MS = 20_000;

  // Keyboard shortcuts
  let showKeyboardShortcuts = $state(false);

  let appInitialized = $state(false);
  let activeAccessIdentity: string | null = null;
  /** The live stream dropped or failed to open, so nobody was told what changed until it connected. */
  let liveStreamMissedChanges = false;
  let canAccess = $derived(!authStore.authRequired || authStore.publicAccessEnabled || authStore.isAuthenticated);
  // The first-run wizard replaces the whole app until it is finished.
  let showsFirstRunWizard = $derived(
      authStore.statusLoaded
      && (authStore.needsInitialSetup || (setupWizardStore.active && setupWizardStore.mode === 'first_run'))
  );
  let requiresLogin = $derived(
      authStore.statusHealthy && (
          (authStore.authRequired && !authStore.publicAccessEnabled && !authStore.isAuthenticated && !authStore.needsInitialSetup) ||
          (authStore.forceLogin && !authStore.isAuthenticated)
      )
  );

  // Null until the owner's settings are read; a guest never reads them, so a guest is never
  // told notifications are off when nobody has measured that.
  let notificationsActive = $derived.by((): boolean | null => {
      const s = settingsStore.settings;
      if (!s) return null;
      const active = s.notifications_discord_enabled ||
      s.notifications_pushover_enabled ||
      s.notifications_telegram_enabled ||
      s.notifications_email_enabled ||
      s.notifications?.discord?.enabled ||
      s.notifications?.pushover?.enabled ||
      s.notifications?.telegram?.enabled ||
      s.notifications?.email?.enabled;
      return Boolean(active);
  });

  type TranslationValue = string | number | boolean | Date | null | undefined;
  const t = (key: string, values: Record<string, TranslationValue> = {}) => {
      const { default: defaultValue, ...rest } = values;
      return get(_)(key, {
          values: rest,
          ...(typeof defaultValue === 'string' ? { default: defaultValue } : {})
      });
  };

  function shouldNotify() {
      return !authStore.isGuest;
  }

  function applyNotificationPolicy(id: string, signature: string, throttleMs = 0): boolean {
      return notificationPolicy.shouldEmit(id, signature, throttleMs);
  }

  const appVersion = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : 'unknown';
  const deployRecovery = createDeployRecovery({
      appVersion,
      storage: typeof window !== 'undefined' ? window.sessionStorage : null,
      reload: () => window.location.reload(),
      // A failed import reloads only once the server names a different build (deploy-recovery.ts).
      readDeployment: () => checkHealth(),
      warn: (message: string) => {
          toastStore.warning(message, 10_000);
      },
      report: (event) => logger.warn('deploy_recovery', { ...event }),
      warningMessage: get(_)('error.deploy_refresh_required', {
          default: 'YA-WAMF was updated while this tab was open. Refresh the page to load the latest build.'
      }),
      unreachableMessage: get(_)('error.update_check_unreachable', {
          default: 'This page could not be opened, and YA-WAMF could not be reached to check for an update. Check your connection, then refresh the page.'
      })
  });

  function handleRouteLoadError(error: unknown): void {
      logger.error('route_load_failed', error);
      deployRecovery.handleRuntimeFailure(error);
  }

  const publicHistoryRefresh = createPublicHistoryRefresh(async () => {
      if (!authStore.isGuest) return;
      const previousIds = new Set(detectionsStore.detections.map((item) => item.frigate_event));
      try {
          // A live announcement needs the list to tell what is new; otherwise only views showing it read it.
          await detectionsStore.refreshPublicHistory({ includeList: accessibilityApplied.liveAnnouncements });
          if (accessibilityApplied.liveAnnouncements) {
              const added = detectionsStore.detections.find((item) => !previousIds.has(item.frigate_event));
              if (added) announcer.announce(newBirdAnnouncement(added.display_name, added.camera_name));
          }
      } catch (error) {
          logger.error('Public history refresh failed', error);
          throw error;
      }
  }, () => guestHistoryRefreshDelayMs(authStore.publicAccessRateLimitPerMinute));
  const liveUpdates = new LiveUpdateCoordinator({
      t,
      shouldNotify,
      hasOwnerAccess: () => authStore.showSettings,
      refreshOwnerHistory: () => detectionsStore.refreshIfStale(),
      applyNotificationPolicy,
      notificationCenter,
      jobProgress: jobProgressStore,
      detectionsStore,
      accessibility: accessibilityApplied,
      announcer,
      logger,
      nameLabel: (label, names) => get(liveLabelNames)(label, names, settingsStore.displayCommonNames, settingsStore.scientificNamePrimary),
      onStatus: (snapshot) => {
          if (isSystemStatus(snapshot)) systemStatusStore.ingest(snapshot);
      },
      onConnected: () => {
          reconnectAttempts = 0;
          // A first connect follows the pages' own first reads; only a gap in the stream can have
          // missed a change. Garden is read again, the owner's lists offer it, and what a visitor may
          // see is checked at the usual scheduled refresh.
          if (liveStreamMissedChanges) {
              liveStreamMissedChanges = false;
              if (authStore.hasOwnerAccess) {
                  gardenHistory.invalidate();
                  detectionsStore.markChangesMissed();
              } else {
                  publicHistoryRefresh.notify();
              }
          }
          // The stream pushes the status snapshot right after this, and every change after it.
          systemStatusStore.setStreamLive(authStore.showSettings);
      },
      onGardenHistoryChanged: () => gardenHistory.invalidate(),
      onAudioChanged: () => audioActivity.announce(),
      onSettingsChanged: (changedFields) => {
          invalidateClassifierStatus();
          announceSettingsChanged(changedFields);
      },
      onPublicHistoryChanged: () => publicHistoryRefresh.notify(),
      // Answers already asked for may hold the removed records: mark them out of date now, and
      // read again at the usual scheduled refresh rather than spending the visitor's budget.
      onPublicHistoryNarrowed: () => {
          detectionsStore.markPublicHistoryNarrowed();
          publicHistoryRefresh.notify();
      },
      // Refresh every public view and its caches when the owner changes sharing.
      // Only the generic signal arrives; no owner settings are sent to visitors. The reload takes
      // a moment, so answers still in flight for the old sharing are marked out of date first.
      onPublicAccessChanged: () => {
          if (!authStore.isGuest) return;
          detectionsStore.markPublicHistoryNarrowed();
          window.location.reload();
      }
  });

  const reclassifyRecovery = createReclassifyRecovery({
      fetchStatus: fetchEventClassificationStatus,
      jobProgress: jobProgressStore,
      logger
  });

  const reconcileReclassificationsOnce = createSingleFlightRunner(() => reclassifyRecovery.reconcile());

  // One pushed snapshot feeds every store that used to poll its own endpoint, so the banner,
  // the status tiles, Health and Settings read the same moment.
  systemStatusStore.subscribe((snapshot, previous) => {
      serverJobsStore.ingest(snapshot.jobs);
      analysisQueueStatusStore.ingest(snapshot.analysis);
      serviceConnectionsStore.ingest(snapshot.connections);
      deployRecovery.observeHealth({ version: snapshot.version });
      liveUpdates.applySystemStatus(snapshot, previous);
  });

  $effect(() => {
      if (!authStore.statusLoaded || authStore.statusHealthy) return;
      const retryInterval = window.setInterval(() => {
          if (!document.hidden) void authStore.loadStatus();
      }, BACKEND_STATUS_RETRY_MS);
      return () => window.clearInterval(retryInterval);
  });

  function startOperationalPolling(): () => void {
      void reconcileReclassificationsOnce();

      const staleInterval = window.setInterval(() => {
          liveUpdates.pruneStaleProcessNotifications();
          detectionsStore.pruneReclassifications();
      }, 10_000);
      const reclassifyInterval = window.setInterval(() => {
          if (document.hidden) return;
          void reconcileReclassificationsOnce();
      }, STALE_RECLASSIFY_STATUS_POLL_MS);

      return (): void => {
          window.clearInterval(staleInterval);
          window.clearInterval(reclassifyInterval);
      };
  }

  $effect(() => {
      if (!authStore.statusLoaded || !authStore.statusHealthy) return;

      // Polling reads and updates reactive job state internally. Keep those reads
      // out of this effect's dependency graph so an active job cannot make the
      // effect tear down and recreate its own polling loop continuously.
      return untrack(startOperationalPolling);
  });

  // Handle back button and initial load
  onMount(() => {
      (async () => {
          let mediaQuery: MediaQueryList | null = null;
          const updateMobile = () => {
              if (!mediaQuery) return;
              isMobile = mediaQuery.matches;
          };
          if (typeof window !== 'undefined') {
              mediaQuery = window.matchMedia(PHONE_SHELL_QUERY);
              updateMobile();
              mediaQuery.addEventListener('change', updateMobile);
              syncGlobalProgressSticky();
              window.addEventListener('scroll', syncGlobalProgressSticky, { passive: true });
          }

          // Register auth error callback
          setAuthErrorCallback(() => {
              authStore.handleAuthError();
          });

          const handlePopState = (event: PopStateEvent) => {
              if (handleModalPopState(event)) return;
              currentRoute = normalizeRouteForCurrentAccess(fromAppPath(window.location.pathname));
              currentHash = window.location.hash;
              refreshCoordinator.onNavigate();
          };
          window.addEventListener('popstate', handlePopState);
          // A fragment typed or followed on the same page moves within it without a popstate.
          const handleHashChange = () => {
              const authCallback = consumeAuthCallbackParams(window.location.hash, window.location.search);
              currentHash = authCallback.cleanHash;
              if (!authCallback.hadAuthParams) return;
              window.history.replaceState(
                  window.history.state,
                  '',
                  window.location.pathname + authCallback.cleanSearch + currentHash
              );
              if (authCallback.ssoCode) {
                  void authStore.completeSsoLogin(authCallback.ssoCode).catch(() => {
                      authStore.setSsoError('invalid_state');
                      authStore.requestLogin();
                  });
              } else if (authCallback.ssoError) {
                  authStore.setSsoError(authCallback.ssoError);
                  authStore.requestLogin();
              } else if (authCallback.resetToken) {
                  authStore.openPasswordReset(authCallback.resetToken);
              }
          };
          window.addEventListener('hashchange', handleHashChange);

          // Surface actionable diagnostics for production-minified runtime exceptions.
          const handleWindowError = (event: ErrorEvent) => {
              const payload = event.error instanceof Error
                  ? { message: event.error.message, stack: event.error.stack, name: event.error.name }
                  : { message: event.message, error: event.error };
              logger.error('window_runtime_error', payload);
              if (deployRecovery.handleRuntimeFailure(payload) !== 'ignore') {
                  event.preventDefault();
              }
              console.error('window_runtime_error', payload);
          };
          const handleUnhandledRejection = (event: PromiseRejectionEvent) => {
              const reason = event.reason;
              const payload = reason instanceof Error
                  ? { message: reason.message, stack: reason.stack, name: reason.name }
                  : { reason };
              logger.error('window_unhandled_rejection', payload);
              if (deployRecovery.handleRuntimeFailure(payload) !== 'ignore') {
                  event.preventDefault();
              }
              console.error('window_unhandled_rejection', payload);
          };
          window.addEventListener('error', handleWindowError);
          window.addEventListener('unhandledrejection', handleUnhandledRejection);

          const path = fromAppPath(window.location.pathname);
          const resolvedPath = path === '' ? '/' : path;
          const canonicalPath = normalizeSettingsRoute(getCanonicalNotificationRoute(resolvedPath) ?? resolvedPath);
          currentRoute = canonicalPath;
          const authCallback = consumeAuthCallbackParams(window.location.hash, window.location.search);
          currentHash = authCallback.cleanHash;
          if (canonicalPath !== resolvedPath || authCallback.hadAuthParams) {
              window.history.replaceState(
                  window.history.state,
                  '',
                  toAppPath(canonicalPath) + authCallback.cleanSearch + currentHash
              );
          }

          if (authCallback.ssoCode) {
              try {
                  await authStore.completeSsoLogin(authCallback.ssoCode);
              } catch {
                  authStore.setSsoError('invalid_state');
                  await authStore.loadStatus();
                  authStore.requestLogin();
              }
          } else {
              await authStore.loadStatus();
              if (authCallback.ssoError) {
                  authStore.setSsoError(authCallback.ssoError);
                  authStore.requestLogin();
              } else if (authCallback.resetToken) {
                  authStore.openPasswordReset(authCallback.resetToken);
              }
          }
          if (authStore.statusHealthy) {
              const accessAdjustedPath = canonicalizeNotificationRouteForAccess(currentRoute, authStore.showSettings);
              if (accessAdjustedPath !== currentRoute) {
                  currentRoute = accessAdjustedPath;
                  window.history.replaceState(window.history.state, '', toAppPath(accessAdjustedPath));
              }
          }
          notificationCenter.hydrate();
          liveUpdates.pruneStaleProcessNotifications();

          // Handle page visibility changes - reconnect when tab becomes visible
          const handleVisibilityChange = () => {
              if (!document.hidden && !detectionsStore.connected && !isReconnecting) {
                  logger.info("Tab became visible, attempting to reconnect SSE");
                  reconnectAttempts = 0; // Reset backoff when user returns to tab
                  scheduleReconnect();
              }
              if (!document.hidden && authStore.statusHealthy) {
                  void reconcileReclassificationsOnce();
                  refreshCoordinator.onVisibilityChange();
              }
          };
          document.addEventListener('visibilitychange', handleVisibilityChange);

          // Initialize keyboard shortcuts
          const cleanupShortcuts = initKeyboardShortcuts({
              '?': () => showKeyboardShortcuts = true,
              'g d': () => navigate('/'),
              'g e': () => navigate('/events'),
              'g l': () => navigate('/species'),
              'g j': () => navigate('/notifications'),
              'g t': () => navigate('/settings'),
              'Escape': () => {
                  // Close keyboard shortcuts modal
                  showKeyboardShortcuts = false;
              },
              'r': () => {
                  if (pageRefreshAction.available) {
                      void pageRefreshAction.run();
                      return;
                  }
                  window.location.reload();
              }
          });

          // Store cleanup function to return
          cleanupFn = () => {
              window.removeEventListener('popstate', handlePopState);
              window.removeEventListener('hashchange', handleHashChange);
              window.removeEventListener('error', handleWindowError);
              window.removeEventListener('unhandledrejection', handleUnhandledRejection);
              document.removeEventListener('visibilitychange', handleVisibilityChange);
              cleanupShortcuts();
              if (mediaQuery) {
                  mediaQuery.removeEventListener('change', updateMobile);
              }
              window.removeEventListener('scroll', syncGlobalProgressSticky);
              closeLiveConnection();
          };
      })();

      // Return cleanup function (will be assigned inside the async IIFE, but we need a stable ref)
      return () => {
          publicHistoryRefresh.dispose();
          if (cleanupFn) cleanupFn();
      };
  });

  let cleanupFn: (() => void) | null = null;

  // The recent history is shared by every view that shows it, so it is read again here, once.
  rereadWhenNamesChange(() => detectionsStore.namesChanged());

  $effect(() => {
      if (!authStore.statusLoaded) {
          return;
      }
      if (authStore.needsInitialSetup) {
          return;
      }

      const accessIdentity = `${authStore.isAuthenticated ? 'owner' : 'guest'}:${authStore.token ?? 'anonymous'}`;

      if (canAccess) {
          if (!appInitialized || activeAccessIdentity !== accessIdentity) {
              closeLiveConnection();
              liveStreamMissedChanges = false;
              untrack(() => detectionsStore.resetForAccessChange());
              untrack(() => serviceConnectionsStore.clear());
              untrack(() => systemStatusStore.clear());
              untrack(() => serverJobsStore.clear());
              liveUpdates.resetForAccessChange();
              if (authStore.isAuthenticated || !authStore.authRequired) {
                  settingsStore.load();
              } else {
                  settingsStore.clear();
              }
              // Everyone reads the public projection, so a guest sees the interface the
              // owner configured rather than the built-in defaults.
              void publicSettingsStore.load();
              // Recent history is read by the views that show it (the Dashboard), not on every route.
              void connectSSE();
              // The first paint's status; the stream keeps it current from then on.
              if (authStore.showSettings) untrack(() => systemStatusStore.start());
              activeAccessIdentity = accessIdentity;
              appInitialized = true;
          }
          return;
      }

      if (!canAccess && appInitialized) {
          closeLiveConnection();
          untrack(() => detectionsStore.resetForAccessChange());
          untrack(() => serviceConnectionsStore.clear());
          untrack(() => systemStatusStore.clear());
          untrack(() => serverJobsStore.clear());
          liveUpdates.resetForAccessChange();
          settingsStore.clear();
          activeAccessIdentity = null;
          appInitialized = false;
      }
  });

  function closeLiveConnection(): void {
      if (evtSource) {
          evtSource.close();
          evtSource = null;
      }
      if (reconnectTimeout !== null) {
          window.clearTimeout(reconnectTimeout);
          reconnectTimeout = null;
      }
      isReconnecting = false;
      reconnectAttempts = 0;
      detectionsStore.setConnected(false);
      systemStatusStore.setStreamLive(false);
  }

  function scheduleReconnect() {
      liveStreamMissedChanges = true;
      // Prevent multiple reconnection attempts
      if (isReconnecting || reconnectTimeout) {
          return;
      }
      if (!canAccess) {
          return;
      }

      isReconnecting = true;

      // Exponential backoff: 1s, 2s, 4s, 8s, 16s, max 30s
      const delay = Math.min(1000 * Math.pow(2, reconnectAttempts), 30000);
      logger.debug(`Scheduling SSE reconnect`, { delay, attempt: reconnectAttempts + 1 });

      reconnectTimeout = window.setTimeout(() => {
          reconnectTimeout = null;
          isReconnecting = false;
          reconnectAttempts++;
          void connectSSE();
      }, delay);
  }

  // Each connect attempt is numbered so a slow ticket exchange cannot open a stream
  // that a later attempt has already superseded.
  let sseGeneration = 0;

  async function connectSSE() {
      // Close existing connection if any
      if (evtSource) {
          evtSource.close();
          evtSource = null;
      }
      const generation = ++sseGeneration;

      // The session token never rides in the stream URL: nginx logs the request line
      // whenever the upstream is down, so a signed-in session opens the stream with a
      // single-use ticket instead, minted fresh for every attempt.
      let sseUrl: string;
      try {
          sseUrl = await resolveStreamUrl(appApiPath('/api/sse'), Boolean(authStore.token), createStreamTicket);
      } catch (error) {
          logger.warn("SSE ticket exchange failed", {
              message: error instanceof Error ? error.message : String(error),
              attempt: reconnectAttempts + 1
          });
          scheduleReconnect();
          return;
      }
      if (generation !== sseGeneration) return;

      try {
          const source = new EventSource(sseUrl);
          evtSource = source;

          source.onopen = () => {
              if (evtSource !== source) return;
              logger.sseEvent("connection_opened");
              notificationCenter.remove('system:sse-disconnected');
              refreshCoordinator.onSseReconnect();
          };

          source.onmessage = (event) => {
              if (evtSource !== source) return;
              try {
                 // Parse JSON with validation
                 let payload: unknown;
                 try {
                     payload = JSON.parse(event.data);
                 } catch (parseError) {
                     logger.error("SSE JSON Parse Error", parseError, { data: event.data });
                     return;
                 }

                 // Server signals the JWT has expired — log out cleanly instead of
                 // reconnecting with a dead token and entering a reconnect loop.
                 if (
                     typeof payload === 'object' &&
                     payload !== null &&
                     'type' in payload &&
                     payload.type === 'session_expired'
                 ) {
                     logger.warn("SSE session expired, logging out");
                     source.close();
                     if (evtSource === source) evtSource = null;
                     void authStore.logout();
                     return;
                 }

                 liveUpdates.handlePayload(payload);
              } catch (e) {
                  console.error("SSE Unexpected error in message handler:", e, "Event:", event);
              }
          };

          source.onerror = (err) => {
              if (evtSource !== source) return;
              logger.warn("SSE connection issue", {
                  type: err.type || 'error',
                  attempt: reconnectAttempts + 1
              });
              liveUpdates.handleDisconnect(err, document.hidden);
              // Until the stream is back, the status is read once a minute instead.
              systemStatusStore.setStreamLive(false);

              source.close();
              evtSource = null;

              // Schedule reconnection with backoff
              scheduleReconnect();
          };
      } catch (error) {
          logger.error("Failed to create SSE connection", error);
          liveUpdates.handleDisconnect(error, document.hidden);
          scheduleReconnect();
      }
  }
</script>

<ErrorBoundary>
  {#snippet children()}
  <div class="min-h-screen flex flex-col bg-surface-sunken text-strong font-sans transition-colors duration-300">
  <!-- Skip to content. The first-run wizard is a modal with nothing behind it to skip to, so it has no skip link. -->
  {#if !showsFirstRunWizard}
  <a href="#main-content" class="sr-only focus:not-sr-only focus:absolute focus:z-100 focus:bg-accent focus:text-accent-fg focus:px-4 focus:py-2 focus:rounded-b-lg focus:left-4 focus:top-0 focus:font-bold">
    {$_('common.skip_to_content', { default: 'Skip to content' })}
  </a>
  {/if}

  {#if !authStore.statusLoaded}
      <BackendStatusScreen mode="loading" />
  {:else if showsFirstRunWizard}
      <LazyRoute
          loader={loadFirstRunWizard}
          props={{}}
          label={$_('nav.setup_wizard', { default: 'Setup wizard' })}
          onLoadError={handleRouteLoadError}
      />
  {:else if !authStore.statusHealthy}
      <BackendStatusScreen
          mode="unavailable"
          retrying={authStore.statusLoading}
          onRetry={() => authStore.loadStatus()}
      />
  {:else if requiresLogin}
      <Login />
  {:else}
      {#if isMobile}
          <MobileTopBar
              onToggleMenu={() => mobileSidebarOpen = !mobileSidebarOpen}
              menuOpen={mobileSidebarOpen}
              menuControls="app-sidebar"
              onToggleTheme={() => themeStore.toggle()}
              theme={themeStore.theme}
              appTitle={$_('app.title')}
              toggleMenuLabel={$_('nav.toggle_menu', { default: 'Menu' })}
              switchThemeLabel={themeStore.theme === 'dark'
                  ? ($_('theme.switch_light', { default: 'Switch to light mode' }) || 'Switch to light mode')
                  : ($_('theme.switch_dark', { default: 'Switch to dark mode' }) || 'Switch to dark mode')}
          />

      {/if}

      <Sidebar {currentRoute} onNavigate={navigate} onPrefetch={(path) => void prefetchRoute(path)} {isMobile} {mobileSidebarOpen} onMobileClose={() => mobileSidebarOpen = false}>
          {#snippet status(collapsed: boolean, summary: SummaryRequest | null)}
              <ConnectionStatus
                  birdnetEnabled={Boolean(settingsStore.birdnetEnabled)}
                  audioUnlinked={verdictFor(systemStatusStore.snapshot, 'audio')?.cause === 'hearing_unlinked'}
                  {notificationsActive}
                  feed={liveFeedState(detectionsStore.connected, serviceConnectionsStore.connections)}
                  {collapsed}
                  staleSince={systemStatusStore.stale ? systemStatusStore.receivedAt : null}
                  {summary}
              />
              {#if !summary && authStore.showSettings}
                  <UpdateIndicator {collapsed} />
              {/if}
          {/snippet}
      </Sidebar>

      <!-- Main Content Wrapper -->
      <div
          class="relative flex-1 flex flex-col transition-all duration-300 {isSidebarCollapsed ? 'md:pl-20' : 'md:pl-64'}"
          style="--app-chrome-height: {isMobile ? '4rem' : '0rem'};"
      >
          <!-- The sidebar is fixed to the viewport. This column under it carries its ground and rule
               the full length of the page, so the sidebar runs to the bottom in a full-page capture,
               when printed, or when the page is zoomed past the window height. -->
          <div
              aria-hidden="true"
              class="pointer-events-none absolute inset-y-0 left-0 hidden border-r border-line-soft bg-surface md:block {isSidebarCollapsed ? 'w-20' : 'w-64'}"
              data-sidebar-column
          ></div>
          <!-- Banners live inside the content wrapper so they align to the main column and
               respect the sidebar offset (like the footer), instead of spanning under it. -->
          {#if authStore.showSettings}
              <UpdateBanner />
          {/if}

          {#if !isNotificationRoute(currentRoute) && !authStore.isGuest}
              <div data-jobs-strip class={globalProgressHasScrolled
                  ? 'sticky top-(--app-chrome-height) z-30 shrink-0'
                  : 'relative z-30 shrink-0 mb-2'}>
                  <GlobalProgress onNavigate={navigate} />
              </div>
          {/if}
          <!-- A screen tall at least: a page still reading its data is short, and the footer would
               otherwise show beneath it and jump away when the data lands. -->
          <main id="main-content" class="mx-auto min-h-svh w-full max-w-shell flex-1 px-4 pt-4 pb-8 sm:px-6 lg:px-8 2xl:px-12">
              {#snippet dashboardHeaderActions()}
                  <AppPageHeader
                      {currentRoute}
                      onNavigate={navigate}
                      showOwnerActions={authStore.showSettings}
                      refreshExpected={routeOffersRefresh('dashboard')}
                      addObservation={addObservationEntry(currentRoute, authStore.showSettings, isMobile)}
                      onPrefetch={(path) => void prefetchRoute(path)}
                  />
              {/snippet}
              {#if showPageHeader}
                  <AppPageHeader
                      {currentRoute}
                      title={pageTitle}
                      subtitle={pageSubtitle}
                      onNavigate={navigate}
                      showOwnerActions={!authStore.isGuest}
                      refreshExpected={routeOffersRefresh(routeId)}
                      notificationsCurrent={routeId === 'notifications'}
                      settingsCurrent={routeId === 'settings'}
                      addObservation={addObservationEntry(currentRoute, authStore.showSettings, isMobile)}
                      onPrefetch={(path) => void prefetchRoute(path)}
                  />
              {/if}
              {#key `${authStore.isAuthenticated ? 'owner' : 'guest'}:${authStore.token ?? 'anonymous'}`}
              {#if routeId === 'dashboard'}
                  {#key dashboardRefreshKey}
                      <LazyRoute
                          loader={loadDashboardPage}
                          props={{
                              onnavigate: navigate,
                              headerActions: authStore.showSettings ? dashboardHeaderActions : undefined
                          }}
                          label={pageTitle}
                          onLoaded={() => { dashboardLoadFailed = false; }}
                          onLoadError={(error) => {
                              dashboardLoadFailed = true;
                              handleRouteLoadError(error);
                          }}
                      />
                  {/key}
              {:else if routeId === 'explorer'}
                  <LazyRoute
                      loader={loadEventsPage}
                      props={{ onNavigate: navigate, onPrefetch: (path) => void prefetchRoute(path) }}
                      label={pageTitle}
                      onLoadError={handleRouteLoadError}
                  />
              {:else if routeId === 'add_observation'}
                  {#if authStore.showSettings}
                      <LazyRoute
                          loader={loadManualObservationPage}
                          props={{ onNavigate: navigate }}
                          label={pageTitle}
                          onLoadError={handleRouteLoadError}
                      />
                  {:else}
                      <div class="h-24"></div>
                  {/if}
              {:else if routeId === 'leaderboard'}
                  <LazyRoute
                      loader={loadSpeciesPage}
                      props={{ onNavigate: navigate }}
                      label={pageTitle}
                      onLoadError={handleRouteLoadError}
                  />
              {:else if routeId === 'audio_history'}
                  <LazyRoute
                      loader={loadAudioHistoryPage}
                      props={{ onNavigate: navigate }}
                      label={pageTitle}
                      onLoadError={handleRouteLoadError}
                  />
              {:else if routeId === 'family_tree'}
                  <LazyRoute
                      loader={loadFamilyTreePage}
                      props={{ onNavigate: navigate }}
                      label={pageTitle}
                      onLoadError={handleRouteLoadError}
                  />
              {:else if routeId === 'settings'}
                   {#if authStore.showSettings}
                       <LazyRoute
                           loader={loadSettingsPage}
                           props={{ onNavigate: navigate, currentRoute, currentHash }}
                           label={pageTitle}
                           onLoadError={handleRouteLoadError}
                       />
                   {:else}
                       <!-- Block settings view for guests; route guard will redirect + prompt login. -->
                       <div class="h-24"></div>
                   {/if}
              {:else if routeId === 'notifications'}
                  <LazyRoute
                      loader={loadNotificationsPage}
                      props={{ onNavigate: navigate }}
                      label={pageTitle}
                      onLoadError={handleRouteLoadError}
                  />
              {:else if routeId === 'health'}
                   {#if authStore.showSettings}
                       <LazyRoute
                           loader={loadHealthPage}
                           props={{ onNavigate: navigate }}
                           label={pageTitle}
                           onLoadError={handleRouteLoadError}
                       />
                   {:else}
                       <div class="h-24"></div>
                   {/if}
              {:else if routeId === 'model_evaluation'}
                   {#if authStore.showSettings}
                       <LazyRoute
                           loader={loadModelEvaluationPage}
                           props={{}}
                           label={pageTitle}
                           onLoadError={handleRouteLoadError}
                       />
                   {:else}
                       <div class="h-24"></div>
                   {/if}
              {:else if routeId === 'about'}
                   <LazyRoute
                       loader={loadAboutPage}
                       props={{ onNavigate: navigate }}
                       label={pageTitle}
                       onLoadError={handleRouteLoadError}
                   />
              {:else}
                  <!-- An address no page answers, often an old bookmark: say so rather than show an empty page. -->
                  <section class="card-base mx-auto mt-8 max-w-xl space-y-4 p-8 text-center" aria-labelledby="not-found-heading" data-not-found>
                      <h1 id="not-found-heading" class="font-display text-3xl font-bold leading-tight text-strong">
                          {notFoundTitle}
                      </h1>
                      <p class="text-base text-muted">
                          {$_('not_found.body', { default: 'The address may be from an older version.' })}
                      </p>
                      <button type="button" class="btn btn-primary min-h-11 px-4 py-2" onclick={() => navigate('/')}>
                          {$_('not_found.action', { default: 'Open the dashboard' })}
                      </button>
                  </section>
              {/if}
              {/key}
          </main>
          
          <Footer />
      </div>

      {#if setupWizardStore.active && setupWizardStore.mode === 'rerun'}
          <LazyModal loader={loadWizardShell} onclose={() => setupWizardStore.close()}>
              {#snippet children(WizardShell)}
                  <WizardShell />
              {/snippet}
          </LazyModal>
      {/if}
  {/if}

  <!-- Toast Notifications -->
  <Toast />
  <ConfirmDialog />
  <Announcer />

  <!-- Keyboard Shortcuts Modal -->
  <KeyboardShortcuts bind:visible={showKeyboardShortcuts} />
</div>
  {/snippet}
</ErrorBoundary>
