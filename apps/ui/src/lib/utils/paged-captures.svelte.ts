import { authStore } from '../stores/auth.svelte';

const PAGE_SIZE = 20;

interface CapturePage<T> {
    items: T[];
    total: number;
}

interface CapturePageRequest {
    offset: number;
    limit: number;
    signal: AbortSignal;
}

export interface PagedCapturesSource<T> {
    /**
     * Everything that changes which captures belong (membership, window, scope, history). Owner
     * access is added by the engine, so no adapter can forget it.
     */
    key: () => string;
    readPage: (request: CapturePageRequest) => Promise<CapturePage<T>>;
    /**
     * `deep` when a record mutates the shared capture in place (a bird record sets `is_favorite`
     * on the capture it opened) and the row must follow; `raw` for snapshots nothing mutates.
     */
    items: 'deep' | 'raw';
}

interface HeldPage<T> {
    key: string;
    captures: T[];
    total: number;
}

/**
 * One visit's captures, read a bounded page at a time and only when asked.
 *
 * Everything that changes which captures a reader may see is folded into one key. A page read
 * under an older key is never shown, a read that finishes after the key moved on is discarded,
 * and a failed read stays distinguishable from an empty one.
 */
export class PagedCaptures<T> {
    #source: PagedCapturesSource<T>;
    #controller: AbortController | null = null;
    // Only one of these holds the page; `items` decides which, once, at construction.
    #deep = $state<HeldPage<T> | null>(null);
    #raw = $state.raw<HeldPage<T> | null>(null);
    #pendingKey = $state('');
    #failedKey = $state('');
    #refreshing = false;
    /** Something changed while a read was running, so what it brings is read once more. */
    #stale = false;
    /** What was taken off the list since the running read was asked for: its answer may still hold it. */
    #goneMeanwhile: ((capture: T) => boolean)[] = [];

    constructor(source: PagedCapturesSource<T>) {
        this.#source = source;
    }

    get #result(): HeldPage<T> | null {
        return this.#source.items === 'deep' ? this.#deep : this.#raw;
    }

    set #result(page: HeldPage<T> | null) {
        if (this.#source.items === 'deep') this.#deep = page;
        else this.#raw = page;
    }

    readonly key = $derived.by(() => JSON.stringify([this.#source.key(), authStore.hasOwnerAccess]));
    readonly captures = $derived(this.#result?.key === this.key ? this.#result.captures : []);
    readonly total = $derived(this.#result?.key === this.key ? this.#result.total : 0);
    readonly loaded = $derived(this.#result?.key === this.key);
    readonly loading = $derived(this.#pendingKey === this.key);
    readonly failed = $derived(this.#failedKey === this.key);
    readonly hasMore = $derived(this.captures.length > 0 && this.captures.length < this.total);

    /** Reads the first page unless the current one is still valid. */
    ensure(): void {
        if (this.#result?.key !== this.key) void this.load(true);
    }

    async load(reset = false): Promise<void> {
        const key = this.key;
        if (this.#pendingKey === key) return;
        if (this.#refreshing) this.#stale = true;
        this.#controller?.abort();
        const current = new AbortController();
        this.#controller = current;
        this.#pendingKey = key;
        this.#failedKey = '';
        this.#goneMeanwhile = [];
        const previous = !reset && this.#result?.key === key ? this.#result.captures : [];
        try {
            const page = await this.#source.readPage({ offset: previous.length, limit: PAGE_SIZE, signal: current.signal });
            if (current.signal.aborted || key !== this.key) return;
            this.#hold(key, [...previous, ...page.items], page.total);
        } catch (failure) {
            const aborted = current.signal.aborted || (failure instanceof Error && failure.name === 'AbortError');
            if (!aborted && key === this.key) this.#failedKey = key;
        } finally {
            if (this.#controller === current) {
                this.#pendingKey = '';
                this.#refreshIfStale();
            }
        }
    }

    /**
     * Reads what is held again and swaps it in when it lands, so a change to one capture never
     * blanks an open list. The reader's own read comes first: this one waits for it, or gives way.
     */
    async refresh(): Promise<void> {
        const held = this.#result;
        const key = this.key;
        if (held?.key !== key) return;
        if (this.#pendingKey || this.#refreshing) {
            this.#stale = true;
            return;
        }
        this.#refreshing = true;
        this.#goneMeanwhile = [];
        const current = new AbortController();
        this.#controller = current;
        try {
            const captures: T[] = [];
            let page: CapturePage<T>;
            do {
                page = await this.#source.readPage({ offset: captures.length, limit: PAGE_SIZE, signal: current.signal });
                if (current.signal.aborted || key !== this.key) return;
                captures.push(...page.items);
            } while (page.items.length > 0 && captures.length < Math.min(held.captures.length, page.total));
            this.#hold(key, captures, page.total);
        } catch {
            // What an owner sees stays: it was read, and the next change or opening reads it again. A
            // visitor may no longer be shared part of it, so it is withdrawn until they ask again.
            if (!current.signal.aborted && key === this.key && !authStore.hasOwnerAccess) {
                this.#result = null;
                this.#failedKey = key;
            }
        } finally {
            this.#refreshing = false;
            if (!this.#pendingKey) this.#refreshIfStale();
        }
    }

    /** Shows what a read brought, without what has left since it was asked for. */
    #hold(key: string, read: T[], total: number): void {
        const captures = read.filter((capture) => !this.#goneMeanwhile.some((gone) => gone(capture)));
        this.#result = { key, captures, total: total - (read.length - captures.length) };
    }

    #refreshIfStale(): void {
        if (!this.#stale) return;
        this.#stale = false;
        void this.refresh();
    }

    /** Takes captures that no longer exist off the list at once, and out of the read under way. */
    protected drop(gone: (capture: T) => boolean): void {
        if (this.#pendingKey || this.#refreshing) this.#goneMeanwhile.push(gone);
        const held = this.#result;
        if (held?.key !== this.key) return;
        const captures = held.captures.filter((capture) => !gone(capture));
        this.#result = { ...held, captures, total: held.total - (held.captures.length - captures.length) };
    }

    dispose(): void {
        this.#stale = false;
        this.#controller?.abort();
    }
}
