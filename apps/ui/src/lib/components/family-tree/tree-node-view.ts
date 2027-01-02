import type { TaxonName } from '../../taxonomy/nomenclature';
import type { NodeLight } from '../../taxonomy/tree-choice';
import type { DrawnTaxon } from '../../taxonomy/visitor-tree';

export type TreeMode = 'tree' | 'fan' | 'outline';

/** One node as the three layouts draw it: every word, state and position already decided. */
export interface TreeNodeView {
    id: string;
    /** Null for a node that hangs from the trunk. */
    parentId: string | null;
    item: DrawnTaxon;
    names: { primary: TaxonName; secondary: TaxonName | null };
    /** What was recorded, in words; `isNew` says whether the first of them is "new". */
    words: string[];
    isNew: boolean;
    /** A group says how many species it holds. With one or none, the animal beside it says it all. */
    counted: boolean;
    /** The whole of it as a screen reader says it. */
    label: string;
    light: NodeLight;
    photo: string | null;
    /** It ends a branch. */
    tip: boolean;
    level: number;
    setSize: number;
    positionInSet: number;
    column: number;
    row: number;
}

export interface TreeLayoutEvents {
    onchoose: (item: DrawnTaxon, id: string) => void;
    onfocus: (id: string) => void;
}
