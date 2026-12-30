- Search inside the family tree by common name, scientific name, or synonym to expand a taxon's
  path and highlight it without losing the bird you opened the tree for (`GET /api/taxonomy/search`,
  see [docs/api.md](docs/api.md)).
- Major higher taxonomic ranks in the family tree (kingdoms, phyla, classes, all 44 IOC bird
  orders, all 254 IOC bird families, and major Garden animal orders and families) now show curated
  English and localized names across all nine supported languages, while SpeciesNet rank
  placeholder labels are filtered out (#1231).
- Coarser-than-species identifications (genus, family, order, class, or kingdom) now display at
  their actual rank with explicit missing-rank states instead of being dropped or forced into a
  species row, and non-bird species and Garden animal classes now carry full Catalogue of Life
  COL26.7 lineages back to Animalia.
