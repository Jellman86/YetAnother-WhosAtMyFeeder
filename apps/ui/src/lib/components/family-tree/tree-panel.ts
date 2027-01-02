import type { TaxonVisitor } from '../../api/taxonomy';

/** What the panel can ask the page to do. */
export interface TreePanelActions {
    onchoose: (taxonId: number) => void;
    /** Lets go of one of two compared animals. */
    onletgo: (taxonId: number) => void;
    onnavigate: (path: string) => void;
    ondetails: (taxon: TaxonVisitor) => void;
    /** Draws every species of a group; rejects when they could not be read. */
    onopen: (taxonId: number) => Promise<void>;
    onclosegroup: (taxonId: number) => void;
}
