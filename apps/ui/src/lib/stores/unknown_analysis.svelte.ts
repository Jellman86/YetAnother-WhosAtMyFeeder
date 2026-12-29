import { get } from 'svelte/store';
import { _ } from 'svelte-i18n';
import { analyzeUnknowns, type AnalyzeUnknownsResult } from '../api/maintenance';
import { analyseUnknownsMessage } from '../utils/analyse-unknowns';
import { getErrorMessage } from '../utils/error-handling';
import { analysisQueueStatusStore } from './analysis_queue_status.svelte';
import { toastStore } from './toast.svelte';

interface UnknownAnalysisStoreOptions {
    request?: () => Promise<AnalyzeUnknownsResult>;
    refreshQueue?: () => Promise<void>;
}

/** "Analyse all unknowns", shared by the Dashboard and Settings so both show one state and one answer. */
export class UnknownAnalysisStore {
    /** The request is being answered; the analysis itself then runs in the background. */
    starting = $state(false);
    private readonly request: () => Promise<AnalyzeUnknownsResult>;
    private readonly refreshQueue: () => Promise<void>;

    constructor(options: UnknownAnalysisStoreOptions = {}) {
        this.request = options.request ?? analyzeUnknowns;
        this.refreshQueue = options.refreshQueue ?? (() => analysisQueueStatusStore.refresh({ fresh: true }));
    }

    async start(): Promise<void> {
        if (this.starting) return;
        this.starting = true;
        try {
            const message = analyseUnknownsMessage(await this.request());
            const text = message.parts.map((part) => get(_)(part.key, { default: part.default, values: part.values })).join(' ');
            toastStore.show(text, message.tone);
            await this.refreshQueue();
        } catch (error) {
            toastStore.error(getErrorMessage(error));
        } finally {
            this.starting = false;
        }
    }
}

export const unknownAnalysisStore = new UnknownAnalysisStore();
