import type { Taxon } from '../api/taxonomy';
import { taxonNames, type NamingStyle } from './nomenclature';
import type { PartingRank, TaxonComparison } from './tree-choice';

export type CompareTranslate = (key: string, options: { default: string; values?: Record<string, string> }) => string;

const PARTED_DEFAULT: Record<PartingRank, string> = {
    kingdom: 'They belong to different kingdoms: {first}, and {second}.',
    phylum: 'They belong to different phyla: {first}, and {second}.',
    class: 'They belong to different classes: {first}, and {second}.',
    order: 'They belong to different orders: {first}, and {second}.',
    family: 'They belong to different families: {first}, and {second}.',
    genus: 'They belong to different genera: {first}, and {second}.'
};

/** A rank as it is written inside a sentence: lowercase, except in German, where it is a noun like any other. */
export function rankWithin(rank: string, language: string, t: CompareTranslate): string {
    const label = t(`taxonomy.rank.${rank}`, { default: rank });
    return language.toLowerCase().startsWith('de') ? label : label.toLocaleLowerCase(language);
}

/**
 * What the classification says of two animals, in words: the group they share, then what parts
 * them. It names groups and nothing more: no dates, and no score of how closely related they are.
 */
export function comparisonSentence(
    { shared, parted, contains }: TaxonComparison,
    first: Taxon,
    second: Taxon,
    style: NamingStyle,
    language: string,
    t: CompareTranslate
): string {
    const nameOf = (taxon: Taxon): string => taxonNames(taxon, style).primary.text;
    const both = { first: nameOf(first), second: nameOf(second) };
    if (!shared) return t('taxonomy.page.share_none', { values: both, default: '{first} and {second} share no group in this classification.' });
    if (contains) {
        const [inner, group] = contains === 'first' ? [both.second, both.first] : [both.first, both.second];
        return t('taxonomy.page.contains', { values: { inner, group }, default: '{inner} belongs to this group: {group}.' });
    }

    const group = taxonNames(shared, style).primary;
    const sentences = [
        group.kind === 'common'
            ? t('taxonomy.page.share_named', { values: { ...both, group: group.text }, default: '{first} and {second} are both {group}.' })
            : t('taxonomy.page.share_ranked', {
                  values: { ...both, rank: rankWithin(shared.rank, language, t), group: group.text },
                  default: '{first} and {second} both belong to the {rank} {group}.'
              })
    ];
    if (parted) {
        sentences.push(
            t(`taxonomy.page.parted.${parted.rank}`, {
                values: { first: nameOf(parted.first), second: nameOf(parted.second) },
                default: PARTED_DEFAULT[parted.rank]
            })
        );
    } else if (shared.rank === 'genus') {
        sentences.push(t('taxonomy.page.parted.species', { default: 'They are two species of that genus.' }));
    }
    return sentences.join(' ');
}
