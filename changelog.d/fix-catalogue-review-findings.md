- Explorer search now finds Garden animals named only to a genus, family, or order again, keeps
  their capture counts truthful without showing "0 species seen", and switches to Garden animals
  when you pick one.
- Health now reports both Garden animal models as complete and ready on fresh installs and upgraded
  catalogues alike, instead of flagging the four species whose source data has no common name,
  while still catching truly missing or unmapped outputs.
- Regional bird models (`small_birds`, `medium_birds`) and the bundled MobileNet model now stay
  marked as installed (not ready, naming the species catalogue as the reason) while the catalogue
  is missing or damaged, so a damaged catalogue no longer clears a saved second-opinion model,
  replaces a chosen model, blocks a settings import, or lists bundled MobileNet as ready.
- Health checks now verify the active regional file checksum for `small_birds` and `medium_birds`,
  reporting a worker running the wrong region or an older file.
- Added localized rank labels in all nine languages and proper rank ordering for the nine Catalogue
  of Life ranks used in non-bird lineages (`gigaclass`, `subterclass`, `nanorder`,
  `series zoology`, `section zoology`, `subsection zoology`, `supertribe`, `infratribe`, and
  `section botany`).
- Corrected curated higher-taxon names in `higher_taxon_names.json` (Japanese `Formicariidae`,
  removing the unconfirmed Japanese subfamily label on `Alcippeidae`, French `Todidae`, and adding
  localized names for the order `Cathartiformes`).
- Picking a second search result or clearing search in the family tree now cancels any slower
  earlier lookup so it can no longer overwrite the highlight or take focus.
