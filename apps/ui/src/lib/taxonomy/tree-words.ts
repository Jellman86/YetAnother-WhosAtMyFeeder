import type { DrawnTaxon } from './visitor-tree';

type Translate = (key: string, options: { default: string; values?: Record<string, string | number> }) => string;

/** What is written beside a node, and said after its name: what was recorded, and whether it is new. */
export function nodeWords(item: DrawnTaxon, fresh: boolean, t: Translate): string[] {
    const { taxon } = item;
    const visits = (count: number): string =>
        t('taxonomy.visits_count', { values: { count }, default: '{count, plural, one {# visit} other {# visits}}' });
    if (item.stopped && taxon.stopped_here) {
        return [visits(taxon.stopped_here.visits), t('taxonomy.page.species_unknown', { default: 'species not known' })];
    }
    if (item.record === 'none') return [t('taxonomy.page.not_recorded', { default: 'Not recorded here' })];
    if (item.record === 'heard') return [t('taxonomy.page.heard_only', { default: 'heard only' })];
    if (!item.animal && taxon.species_seen > 0) {
        return [
            t('taxonomy.page.species_count', {
                values: { count: taxon.species_seen },
                default: '{count, plural, one {# species} other {# species}}'
            })
        ];
    }
    return fresh ? [t('taxonomy.page.new', { default: 'new' }), visits(taxon.visits)] : [visits(taxon.visits)];
}
