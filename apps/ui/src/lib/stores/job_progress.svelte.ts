import type { AnalysisQueueDepth } from '../jobs/analysis-queue';

type JobStatus = 'queued' | 'running' | 'stale' | 'completed' | 'failed';
type JobSource = 'sse' | 'poll' | 'ui' | 'system';

export interface JobProgressItem {
    id: string;
    kind: string;
    title: string;
    message?: string;
    route?: string;
    status: JobStatus;
    current: number;
    total: number;
    startedAt: number;
    updatedAt: number;
    finishedAt?: number;
    ratePerMinute?: number;
    etaSeconds?: number;
    source: JobSource;
    phase?: string;
    unit?: string;
    visibility?: 'prominent' | 'routine';
    /**
     * The server job this row follows, when it follows one: the server already counts that work,
     * so the banner never counts it again. A row without one is work only this browser knows of.
     */
    serverJobId?: string;
    /** Set on the row that stands for the analysis queue: its depth, from the status its progress came from. */
    queue?: AnalysisQueueDepth;
}

export interface JobProgressUpdateInput {
    id: string;
    kind: string;
    title: string;
    message?: string;
    route?: string;
    current?: number;
    total?: number;
    source?: JobSource;
    timestamp?: number;
    serverJobId?: string;
    queue?: AnalysisQueueDepth;
}

export interface JobProgressTerminalInput {
    id: string;
    kind: string;
    title: string;
    message?: string;
    route?: string;
    current?: number;
    total?: number;
    source?: JobSource;
    timestamp?: number;
    serverJobId?: string;
}

const MAX_HISTORY_ITEMS = 100;

class JobProgressStore {
    items = $state<JobProgressItem[]>([]);

    get activeJobs(): JobProgressItem[] {
        return this.items
            .filter((item) => item.status === 'queued' || item.status === 'running' || item.status === 'stale')
            .sort((a, b) => b.updatedAt - a.updatedAt);
    }

    get historyJobs(): JobProgressItem[] {
        return this.items
            .filter((item) => item.status === 'completed' || item.status === 'failed')
            .sort((a, b) => (b.finishedAt ?? b.updatedAt) - (a.finishedAt ?? a.updatedAt));
    }

    upsertRunning(input: JobProgressUpdateInput) {
        const id = this.normalizeId(input.id);
        if (!id) return;

        const now = this.normalizeTimestamp(input.timestamp);
        const idx = this.items.findIndex((item) => item.id === id);
        const existing = idx >= 0 ? this.items[idx] : null;
        // Terminal jobs must not be demoted back to 'running' by a stale SSE
        // update (regression guard for issue #33 — completed/failed backfill
        // jobs reviving themselves when a late progress event arrives).
        if (existing && (existing.status === 'completed' || existing.status === 'failed')) {
            return;
        }
        const currentInput = this.normalizeOptionalCount(input.current);
        const totalInput = this.normalizeOptionalCount(input.total);
        const previousCurrent = existing?.current ?? 0;
        const previousTotal = existing?.total ?? 0;
        const current = currentInput === null
            ? previousCurrent
            : Math.max(previousCurrent, currentInput);
        let total = previousTotal;
        if (totalInput === null) {
            total = previousTotal;
        } else if (totalInput > 0) {
            total = Math.max(totalInput, current);
        } else if (previousTotal > 0) {
            total = Math.max(previousTotal, current);
        } else {
            total = 0;
        }
        const startedAt = existing?.startedAt ?? now;
        const previousUpdatedAt = existing?.updatedAt ?? startedAt;

        const deltaUnits = Math.max(0, current - previousCurrent);
        const deltaMs = Math.max(1, now - previousUpdatedAt);
        const instantRate = deltaUnits > 0 ? (deltaUnits * 60000) / deltaMs : null;
        const elapsedMs = Math.max(1, now - startedAt);
        const averageRate = current > 0 ? (current * 60000) / elapsedMs : null;
        const existingRate = Number.isFinite(existing?.ratePerMinute) ? (existing?.ratePerMinute as number) : null;
        const blendedRate = this.pickRate(existingRate, instantRate, averageRate);
        const etaSeconds = this.computeEtaSeconds(current, total, blendedRate);

        const next: JobProgressItem = {
            id,
            kind: this.normalizeKind(input.kind),
            title: input.title || existing?.title || 'Job',
            message: input.message ?? existing?.message,
            route: input.route ?? existing?.route,
            status: 'running',
            current,
            total,
            startedAt,
            updatedAt: now,
            ratePerMinute: blendedRate ?? undefined,
            etaSeconds: etaSeconds ?? undefined,
            source: input.source ?? existing?.source ?? 'sse',
            serverJobId: input.serverJobId ?? existing?.serverJobId,
            queue: input.queue ?? existing?.queue
        };

        const withoutFinished = { ...next };
        delete withoutFinished.finishedAt;
        this.upsert(withoutFinished);
    }

    markCompleted(input: JobProgressTerminalInput) {
        this.markTerminal('completed', input);
    }

    markFailed(input: JobProgressTerminalInput) {
        this.markTerminal('failed', input);
    }

    markStale(maxIdleMs: number, perKindIdleMs?: Record<string, number>) {
        const defaultThreshold = Number.isFinite(maxIdleMs) ? Math.max(1000, Math.floor(maxIdleMs)) : 90_000;
        const kindThresholds: Record<string, number> = {};
        if (perKindIdleMs && typeof perKindIdleMs === 'object') {
            for (const [kind, value] of Object.entries(perKindIdleMs)) {
                if (typeof kind !== 'string' || !kind) continue;
                if (!Number.isFinite(value)) continue;
                kindThresholds[kind] = Math.max(1000, Math.floor(value as number));
            }
        }
        const now = Date.now();
        let changed = false;
        const next = this.items.map((item) => {
            if (item.status !== 'running') return item;
            const threshold = kindThresholds[item.kind] ?? defaultThreshold;
            if (now - item.updatedAt <= threshold) return item;
            changed = true;
            return {
                ...item,
                status: 'stale' as const,
                etaSeconds: undefined
            };
        });
        if (changed) {
            this.items = next;
        }
    }

    remove(id: string) {
        const normalized = this.normalizeId(id);
        if (!normalized) return;
        this.items = this.items.filter((item) => item.id !== normalized);
    }

    /**
     * A job that has been stale for the whole write-off window is not active any more. Dropping
     * it here is what lets the top progress bar stop counting it; the notification history keeps
     * the record as a stopped job.
     */
    expireStale(maxStaleMs: number, now: number = Date.now()) {
        const threshold = Number.isFinite(maxStaleMs) ? Math.max(1000, Math.floor(maxStaleMs)) : 90_000;
        const next = this.items.filter((item) => item.status !== 'stale' || now - item.updatedAt <= threshold);
        if (next.length !== this.items.length) this.items = next;
    }

    closeActiveByPrefix(prefix: string, status: 'completed' | 'failed' | 'stale' = 'completed') {
        const normalizedPrefix = typeof prefix === 'string' ? prefix.trim() : '';
        if (!normalizedPrefix) return;
        const now = Date.now();
        let changed = false;
        const next = this.items.map((item) => {
            if (!item.id.startsWith(normalizedPrefix)) return item;
            if (item.status === status) return item;
            if (item.status === 'completed' || item.status === 'failed') return item;
            changed = true;
            return {
                ...item,
                status,
                updatedAt: now,
                etaSeconds: undefined,
                finishedAt: status === 'stale' ? item.finishedAt : now
            };
        });
        if (!changed) return;
        this.items = next;
        this.enforceHistoryCap();
    }

    /** Drops completed and failed job rows and returns them so the caller can offer an undo. */
    clearHistory(): JobProgressItem[] {
        const cleared = this.historyJobs;
        if (cleared.length === 0) return [];
        this.items = this.items.filter(
            (item) => item.status === 'queued' || item.status === 'running' || item.status === 'stale'
        );
        return cleared;
    }

    /** Puts cleared terminal job rows back beside anything that arrived since, without replacing active work. */
    restoreHistory(items: JobProgressItem[]): void {
        if (items.length === 0) return;
        const existingIds = new Set(this.items.map((item) => item.id));
        const restored = items.filter(
            (item) => (item.status === 'completed' || item.status === 'failed') && !existingIds.has(item.id)
        );
        if (restored.length === 0) return;
        this.items = [...this.items, ...restored];
        this.enforceHistoryCap();
    }

    clearAll() {
        this.items = [];
    }

    private markTerminal(status: 'completed' | 'failed', input: JobProgressTerminalInput) {
        const id = this.normalizeId(input.id);
        if (!id) return;
        const idx = this.items.findIndex((item) => item.id === id);
        const existing = idx >= 0 ? this.items[idx] : null;
        const now = this.normalizeTimestamp(input.timestamp);
        const fallbackCurrent = existing?.current ?? 0;
        const fallbackTotal = existing?.total ?? 0;
        const current = this.normalizeCount(input.current, fallbackCurrent);
        const total = this.normalizeCount(input.total, fallbackTotal);

        const next: JobProgressItem = {
            id,
            kind: this.normalizeKind(input.kind || existing?.kind || 'job'),
            title: input.title || existing?.title || 'Job',
            message: input.message ?? existing?.message,
            route: input.route ?? existing?.route,
            status,
            current: status === 'completed' && total > 0 ? Math.max(current, total) : current,
            total,
            startedAt: existing?.startedAt ?? now,
            updatedAt: now,
            finishedAt: now,
            ratePerMinute: existing?.ratePerMinute,
            etaSeconds: undefined,
            source: input.source ?? existing?.source ?? 'sse',
            serverJobId: input.serverJobId ?? existing?.serverJobId
        };

        this.upsert(next);
        this.enforceHistoryCap();
    }

    private upsert(item: JobProgressItem) {
        const idx = this.items.findIndex((existing) => existing.id === item.id);
        if (idx >= 0) {
            const next = [...this.items];
            next[idx] = item;
            this.items = next;
            return;
        }
        this.items = [item, ...this.items];
    }

    private enforceHistoryCap() {
        const active = this.items.filter(
            (item) => item.status === 'queued' || item.status === 'running' || item.status === 'stale'
        );
        const history = this.items
            .filter((item) => item.status === 'completed' || item.status === 'failed')
            .sort((a, b) => (b.finishedAt ?? b.updatedAt) - (a.finishedAt ?? a.updatedAt))
            .slice(0, MAX_HISTORY_ITEMS);
        this.items = [...active, ...history];
    }

    private normalizeId(value: unknown): string {
        return typeof value === 'string' ? value.trim() : '';
    }

    private normalizeKind(value: unknown): string {
        const parsed = typeof value === 'string' ? value.trim() : '';
        return parsed || 'job';
    }

    private normalizeCount(value: unknown, fallback = 0): number {
        const parsed = Number(value);
        if (!Number.isFinite(parsed)) return Math.max(0, Math.floor(fallback));
        return Math.max(0, Math.floor(parsed));
    }

    private normalizeOptionalCount(value: unknown): number | null {
        if (value === undefined || value === null || value === '') return null;
        const parsed = Number(value);
        if (!Number.isFinite(parsed)) return null;
        return Math.max(0, Math.floor(parsed));
    }

    private normalizeTimestamp(value: unknown): number {
        const parsed = Number(value);
        if (!Number.isFinite(parsed)) return Date.now();
        return Math.max(0, Math.floor(parsed));
    }

    private pickRate(existingRate: number | null, instantRate: number | null, averageRate: number | null): number | null {
        const normalizedExisting = this.normalizeRate(existingRate);
        const normalizedInstant = this.normalizeRate(instantRate);
        const normalizedAverage = this.normalizeRate(averageRate);
        if (normalizedExisting && normalizedInstant) {
            return this.normalizeRate((normalizedExisting * 0.65) + (normalizedInstant * 0.35));
        }
        return normalizedInstant ?? normalizedAverage ?? normalizedExisting ?? null;
    }

    private normalizeRate(value: number | null | undefined): number | null {
        if (!Number.isFinite(value)) return null;
        const normalized = Number(value);
        if (normalized <= 0) return null;
        if (normalized > 1_000_000) return 1_000_000;
        return normalized;
    }

    private computeEtaSeconds(current: number, total: number, ratePerMinute: number | null): number | null {
        if (total <= 0 || current >= total || !ratePerMinute || ratePerMinute <= 0) return null;
        const remaining = total - current;
        const etaMinutes = remaining / ratePerMinute;
        if (!Number.isFinite(etaMinutes) || etaMinutes <= 0) return null;
        const etaSeconds = Math.ceil(etaMinutes * 60);
        if (etaSeconds > 365 * 24 * 60 * 60) return null;
        return etaSeconds;
    }
}

export const jobProgressStore = new JobProgressStore();
