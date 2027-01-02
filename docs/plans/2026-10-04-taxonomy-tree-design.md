# Taxonomy tree: where each bird belongs

Roadmap item: [Taxonomy explorer and family tree](../../ROADMAP.md#taxonomy-explorer-and-family-tree-).
It also settles one 3.0 catalogue decision: the catalogue gains higher-rank concepts rather than
keeping a permanent compatibility reader for identifications coarser than a species.

## Data

Every rank is a catalogue taxon of its own, pointing at the next higher one
(`species.parent_species_id`), with `species.sequence` ordering siblings the way the source lists
them. This is how Catalogue of Life's data package and Darwin Core model a classification
(`parentID` / `parentNameUsageID` with explicit rows for the higher ranks), and it keeps one opaque
identity for any rank, so a model output such as `Rattus` or `Troglodytidae` can later resolve to a
real catalogue row at its own rank.

Sources, both already pinned in `species_sources.json`, and bundled rather than fetched at runtime
so reads work offline, are reproducible and follow one taxonomy:

| Ranks | Source | Notes |
| --- | --- | --- |
| order, family, genus (birds) | IOC World Bird List 14.2 | The multilingual file the catalogue already names birds from carries each species' order, family and sequence; genus is the first word of the binomial. English family names come from the master list of the same release, added to the manifest. 44 orders, 254 families, 2,392 genera. |
| Animalia to Aves | Catalogue of Life COL26.7 | `N` Animalia, `CH2` Chordata, then the intermediate ranks COL records (Vertebrata, Gnathostomata, Osteichthyes, Tetrapoda) and `V2` Aves. Intermediate ranks are kept and flagged `principal: false`. |

Runtime fetches (iNaturalist) stay what they are: per-installation enrichment, never a source of
the classification. iNaturalist's taxonomy also differs from IOC's for birds and states no licence.

A ranked classification is not an evolutionary tree: no dates, no branch lengths, no invented
ancestors, and a taxon with no recorded parent is shown as a gap.

## Delivered first: the data layer

- `species_reference.db` (schema 3) carries order, family and sequence per species and the English
  family names; built from the two pinned IOC workbooks.
- Catalogue migration `c4e8d1a7b2f3` adds `parent_species_id` and `sequence`.
- The seed builder adds the higher taxa after every species (species keep their ids) and links
  each species to its genus. The release digest covers the classification.
- The importer carries the classification into existing catalogues, translating parents to live
  identities; a release without a parent never orphans a taxon.
- Species counts, the resolver and the compatibility importer stay species-only, so a genus or
  family name does not start resolving detection history as a side effect.
- `GET /api/taxonomy/{taxon_id}/lineage` and `/children` (with species counts) read it.

## Delivered second: the tree in the application

- Every taxon from the taxonomy routes carries `seen_species` and `seen_count` beneath it, in the
  owner's or the guest's window; lineages carry `species_count`.
- `GET /api/taxonomy/lineage?scientific_name=` finds a species' lineage by the name a detection
  carries.
- The small view (`TaxonomyLineage`) sits in the detection record: class to species, one line of
  family context, and the way into the full view.
- The full view (`FamilyTreeDialog`, since replaced by the
  [family tree page](2027-01-02-family-tree-page-design.md)): the horizontal tree centred on the bird with its path open,
  seen groups marked, the rest summed in a "more" node, and branches loaded as they open; the fan
  and an outline of disclosure buttons read the same visible tree. The layout and the visible-tree
  rules are pure (`taxonomy/tree-layout.ts`, `taxonomy/tree-model.ts`) and tested; the browser
  fixture `family-tree` drives both views.

## Delivered third: phones, species details and cards

- The small view is a ladder, one rank per row, so a long family name never wraps the line; the full
  view opens on the outline on a narrow screen until another layout is chosen (#623).
- Species details show the same ladder and the way into the full tree (#624).
- Every name in the ladder, the tree and the outline opens a `TaxonCard` on hover, keyboard focus or
  tap: a species with its reference photograph and captures here, a group with its size worldwide
  and what was seen here. Pictures come from the existing species information, one request per
  species per page, and are never asked for a genus or family (#624).

## Delivered fourth: a scientific, type-led reading

- Names follow the zoological convention on every surface: the genus and the ranks beneath it are
  italic, the family and the ranks above it upright, common names never italic. The reader's Bird
  Naming Style chooses which name leads (`taxonomy/nomenclature.ts`).
- Ranks are labelled in words and always read from the top down, in the ladder, the tree's column
  headings and the breadcrumb, whatever order the lineage arrives in.
- The tree is drawn as a cladogram with right-angled branches (a fan branch follows the parent's
  ring and then the child's spoke), one marker drawing shared by every layout and the legend, and one
  wording for counts.
- The tree, the fan and the outline are one ARIA tree with arrow-key movement
  (`taxonomy/tree-navigation.ts`); a node's whole 44px row is its click target.
- A species card captions its reference photograph generically. The species information
  route does not say which provider supplied the photograph (its `source` can be the summary's
  provider), so the card names none.

## Next

1. Search by common or scientific name inside the tree, landing on the same taxon either way.
2. Resolve coarser-than-species outputs to their rank on purpose, with backfill tests, and retire
   the compatibility reader for them.
3. Non-bird lineages from the pinned Catalogue of Life export (the 7,865 non-bird model classes
   currently have no parent).
4. English names for orders, which the IOC master list does not carry.
