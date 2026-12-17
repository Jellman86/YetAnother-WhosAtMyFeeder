import { fetchSetupState, type SetupState, type SetupSectionId, type SetupSectionStatus } from '../api/setup';
import { fetchSettings, updateSettings, type SettingsUpdate } from '../api/settings';
import { PUBLISHED_LOCALES } from '../i18n/languages';
import { toAppPath } from '../app/url-base';
import { applyRouteNavigation } from '../utils/modal-history';

/**
 * Ordered wizard steps. Most map to a backend config section (whose readiness drives the
 * section map); `welcome` and `review` are flow-only. Keeping the sequence here, separate
 * from the step components, lets the shell own navigation/progress and the steps stay dumb.
 */
export interface WizardStep {
    id: string;
    /** Backend section this step configures, if any (for readiness markers). */
    section: SetupSectionId | null;
    /** Optional steps can be skipped without leaving the section in an "attention" state. */
    optional: boolean;
}

export const WIZARD_STEPS: readonly WizardStep[] = [
    { id: 'welcome', section: null, optional: false },
    { id: 'account', section: 'account', optional: false },
    { id: 'connection', section: 'connection', optional: false },
    { id: 'cameras', section: 'cameras', optional: false },
    { id: 'location', section: 'location', optional: true },
    { id: 'model', section: 'model', optional: false },
    { id: 'quality', section: 'quality', optional: true },
    { id: 'integrations', section: 'integrations', optional: true },
    // History import and the usage-stats choice share one screen: neither is needed to see a bird.
    { id: 'history', section: null, optional: true },
    { id: 'review', section: null, optional: false }
];

type WizardMode = 'first_run' | 'rerun';

/** The account step ends first run on the server, so only this browser knows setup was left unfinished. */
const FIRST_RUN_STEP_KEY = 'yawamf.setup_wizard.first_run_step';
const FIRST_RUN_LOCALE_KEY = 'yawamf.setup_wizard.first_run_locale';

const EBIRD_LOCALE_BY_UI_LOCALE: Readonly<Record<string, string>> = {
    en: 'en',
    es: 'es',
    fr: 'fr',
    de: 'de',
    ja: 'ja',
    zh: 'zh_SIM',
    ru: 'ru',
    pt: 'pt_BR',
    it: 'it'
};

function normalizePublishedLocale(lang: string | null | undefined): string | null {
    if (!lang) return null;
    const base = lang.trim().toLowerCase().split(/[-_]/)[0];
    return (PUBLISHED_LOCALES as readonly string[]).includes(base) ? base : null;
}

/**
 * Derive a minimal first-run language settings patch when the owner chose a non-English UI
 * language on Welcome and backend defaults are still "en".
 */
export function firstRunLanguagePatch(
    chosenLocale: string | null | undefined,
    current: { notification_language?: string | null; ebird_locale?: string | null }
): SettingsUpdate | null {
    const normalized = normalizePublishedLocale(chosenLocale);
    if (!normalized || normalized === 'en') return null;

    const patch: SettingsUpdate = {};
    const currentNotification = (current.notification_language ?? '').trim().toLowerCase();
    if (!currentNotification || currentNotification === 'en') {
        patch.notification_language = normalized;
    }

    const ebirdTarget = EBIRD_LOCALE_BY_UI_LOCALE[normalized];
    const currentEbird = (current.ebird_locale ?? '').trim().toLowerCase();
    if (ebirdTarget && (!currentEbird || currentEbird === 'en')) {
        patch.ebird_locale = ebirdTarget;
    }

    return Object.keys(patch).length > 0 ? patch : null;
}

function readStorageItem(key: string): string | null {
    try {
        return localStorage.getItem(key);
    } catch {
        return null;
    }
}

function writeStorageItem(key: string, value: string | null): void {
    try {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
    } catch {
        // Without storage a reload simply cannot resume, which is what happened before.
    }
}

/**
 * Shared wizard navigation + section readiness. The store holds no config itself (each step
 * reads/writes the real config through the settings API) so re-running a single step never
 * touches unrelated sections.
 */
class SetupWizardStore {
    steps = WIZARD_STEPS;
    mode = $state<WizardMode>('first_run');
    index = $state(0);
    setupState = $state<SetupState | null>(null);
    active = $state(false);
    /** A section opened from Review goes back there, rather than on through the steps after it. */
    private returnToReview = false;
    /** A step opened from another step (e.g. Location from Model) returns there on finish/back. */
    private returnToStep: string | null = null;
    private pendingFirstRunLocale: string | null = readStorageItem(FIRST_RUN_LOCALE_KEY);
    private navigator: ((path: string) => void) | null = null;
    refreshing = $state(false);
    refreshFailed = $state(false);
    private refreshPromise: Promise<void> | null = null;

    registerNavigator(navigate: (path: string) => void): () => void {
        this.navigator = navigate;
        return () => {
            if (this.navigator === navigate) this.navigator = null;
        };
    }

    /** Close the wizard and navigate directly to a Settings route (e.g. /settings/integrations). */
    openSettings(path: string): void {
        this.close();
        if (this.navigator) {
            this.navigator(path);
            return;
        }
        try {
            applyRouteNavigation(toAppPath(path));
            window.dispatchEvent(new PopStateEvent('popstate'));
        } catch {
            // Non-browser test environments without history/window can ignore fallback navigation.
        }
    }

    /** Record the language chosen on Welcome during first run so backend defaults can be seeded after Account. */
    recordFirstRunLocale(lang: string): void {
        if (this.mode !== 'first_run') return;
        const normalized = normalizePublishedLocale(lang);
        const next = normalized && normalized !== 'en' ? normalized : null;
        this.pendingFirstRunLocale = next;
        writeStorageItem(FIRST_RUN_LOCALE_KEY, next);
    }

    /** Seed backend notification_language and ebird_locale once auth permits writes on first run. */
    async syncFirstRunLocaleDefaults(): Promise<void> {
        if (this.mode !== 'first_run' || !this.pendingFirstRunLocale) return;
        try {
            const current = await fetchSettings();
            const patch = firstRunLanguagePatch(this.pendingFirstRunLocale, current);
            if (patch) {
                await updateSettings(patch);
            }
            this.pendingFirstRunLocale = null;
            writeStorageItem(FIRST_RUN_LOCALE_KEY, null);
        } catch {
            // Best-effort seed: never block wizard progression if settings cannot be written yet.
        }
    }

    /** Open the wizard. First-run mode starts at the beginning; re-run opens on the section map. */
    open(mode: WizardMode = 'first_run'): void {
        this.mode = mode;
        this.returnToReview = false;
        this.returnToStep = null;
        if (mode !== 'first_run') {
            this.pendingFirstRunLocale = null;
            writeStorageItem(FIRST_RUN_LOCALE_KEY, null);
        }
        this.goto(mode === 'first_run' ? 0 : this.indexOf('review')); // re-run shows review/map first
        this.active = true;
        void this.refresh();
    }

    /** Pick up a first run that a reload or a closed tab interrupted after the account step. */
    resumeInterrupted(): void {
        const stepId = readStorageItem(FIRST_RUN_STEP_KEY);
        if (this.active || !stepId || !this.steps.some((step) => step.id === stepId)) return;
        this.mode = 'first_run';
        this.returnToReview = false;
        this.returnToStep = null;
        this.pendingFirstRunLocale = readStorageItem(FIRST_RUN_LOCALE_KEY);
        this.gotoStep(stepId);
        this.active = true;
        void this.refresh();
    }

    close(): void {
        this.active = false;
        this.returnToReview = false;
        this.returnToStep = null;
        this.pendingFirstRunLocale = null;
        writeStorageItem(FIRST_RUN_STEP_KEY, null);
        writeStorageItem(FIRST_RUN_LOCALE_KEY, null);
    }

    async refresh(): Promise<void> {
        if (this.refreshPromise) return this.refreshPromise;
        this.refreshPromise = (async () => {
            this.refreshing = true;
            this.refreshFailed = false;
            try {
                this.setupState = await fetchSetupState();
            } catch {
                // Preserve the last known section map so a transient refresh does
                // not replace useful state with an empty, misleading review.
                this.refreshFailed = true;
            } finally {
                this.refreshing = false;
                this.refreshPromise = null;
            }
        })();
        return this.refreshPromise;
    }

    indexOf(stepId: string): number {
        const i = this.steps.findIndex((s) => s.id === stepId);
        return i >= 0 ? i : 0;
    }

    goto(index: number): void {
        this.index = Math.max(0, Math.min(index, this.steps.length - 1));
        if (this.mode === 'first_run') writeStorageItem(FIRST_RUN_STEP_KEY, this.current.id);
    }

    openFromReview(stepId: string): void {
        this.returnToReview = true;
        this.returnToStep = null;
        this.gotoStep(stepId);
    }

    /** Jump temporarily to another step (e.g. Location from Model) and return here on completion or Back. */
    openHelperStep(stepId: string): void {
        this.returnToStep = this.current.id;
        this.gotoStep(stepId);
    }

    private backToReview(): void {
        this.returnToReview = false;
        this.returnToStep = null;
        this.gotoStep('review');
    }

    gotoStep(stepId: string): void {
        this.goto(this.indexOf(stepId));
    }

    next(): void {
        this.goto(this.index + 1);
    }

    back(): void {
        this.goto(this.index - 1);
    }

    completeStep(): void {
        if (this.returnToStep) {
            const target = this.returnToStep;
            this.returnToStep = null;
            this.gotoStep(target);
        } else if (this.mode === 'rerun' || this.returnToReview) {
            this.backToReview();
        } else {
            this.next();
        }
    }

    skipStep(): void {
        this.completeStep();
    }

    leaveStep(): void {
        if (this.returnToStep) {
            const target = this.returnToStep;
            this.returnToStep = null;
            this.gotoStep(target);
        } else if (this.mode === 'rerun' || this.returnToReview) {
            this.backToReview();
        } else {
            this.back();
        }
    }

    get current(): WizardStep {
        return this.steps[this.index];
    }

    get isFirst(): boolean {
        return this.index === 0;
    }

    get isLast(): boolean {
        return this.index === this.steps.length - 1;
    }

    /** 1-based position within the flow, for "Step N of M" and the progress bar. */
    get position(): number {
        return this.index + 1;
    }

    get total(): number {
        return this.steps.length;
    }

    get progress(): number {
        return this.total > 1 ? this.index / (this.total - 1) : 1;
    }

    statusFor(section: SetupSectionId | null): SetupSectionStatus | null {
        if (!section || !this.setupState) return null;
        return this.setupState.sections.find((s) => s.id === section)?.status ?? null;
    }

    detailFor(section: SetupSectionId | null): string | null {
        if (!section || !this.setupState) return null;
        return this.setupState.sections.find((s) => s.id === section)?.detail ?? null;
    }
}

export const setupWizardStore = new SetupWizardStore();
