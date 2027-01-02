import { fetchTaxaBeneath, fetchTaxonLineage, fetchTaxonVisitors, type Taxon, type TaxonVisitors } from '../api/taxonomy';
import { ApiRequestError } from '../api/core';
import { logger } from '../utils/logger';

export type VisitorReadState = 'loading' | 'ready' | 'failed' | 'refused';

/**
 * What the family tree page has read: everything recorded here in one request, and beside it the
 * lineages a search or an address asked for and the groups opened in full. A refresh that fails
 * keeps the tree that is on screen and says so.
 */
export class VisitorReading {
    visitors = $state.raw<TaxonVisitors | null>(null);
    state = $state<VisitorReadState>('loading');
    /** When the tree on screen was read, while a later read has failed. */
    staleSince = $state.raw<Date | null>(null);
    private lineages = $state.raw<ReadonlyMap<number, Taxon[]>>(new Map());
    private groups = $state.raw<ReadonlyMap<number, Taxon[]>>(new Map());
    private readAt: Date | null = null;
    private attempt = 0;

    readonly added = $derived([...this.groups.values(), ...this.lineages.values()]);
    readonly opened = $derived<ReadonlySet<number>>(new Set(this.groups.keys()));

    async read(): Promise<void> {
        const attempt = ++this.attempt;
        if (this.visitors === null) this.state = 'loading';
        try {
            const visitors = await fetchTaxonVisitors();
            if (attempt !== this.attempt) return;
            this.visitors = visitors;
            this.readAt = new Date();
            this.staleSince = null;
            this.state = 'ready';
        } catch (error) {
            if (attempt !== this.attempt) return;
            logger.warn('Family tree unavailable', { error });
            if (this.visitors !== null) this.staleSince = this.readAt;
            else this.state = error instanceof ApiRequestError && error.status === 403 ? 'refused' : 'failed';
        }
    }

    /** Nothing that arrives after this is kept: the page has gone. */
    stop(): void {
        this.attempt += 1;
    }

    holds(taxonId: number): boolean {
        return Boolean(this.visitors?.taxa.some((taxon) => taxon.taxon_id === taxonId)) || this.added.some((list) => list.some((taxon) => taxon.taxon_id === taxonId));
    }

    /** Reads where a taxon sits, for one that was never recorded here. Rejects when the catalogue has none. */
    async locate(taxonId: number, signal?: AbortSignal): Promise<void> {
        if (this.holds(taxonId)) return;
        const { lineage } = await fetchTaxonLineage(taxonId, signal);
        if (signal?.aborted) return;
        this.lineages = new Map([...this.lineages, [taxonId, lineage]]);
    }

    /** Reads every species of a group, recorded here or not. */
    async open(taxonId: number): Promise<void> {
        const taxa = await fetchTaxaBeneath(taxonId);
        this.groups = new Map([...this.groups, [taxonId, taxa]]);
    }

    close(taxonId: number): void {
        this.groups = new Map([...this.groups].filter(([id]) => id !== taxonId));
    }
}
