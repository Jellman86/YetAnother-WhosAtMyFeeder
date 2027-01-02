# Taxonomy & Naming

YA-WAMF resolves common and scientific names for detections and uses a species catalogue to
keep identities consistent when names change.

## iNaturalist Integration
The system is connected to the [iNaturalist API](https://www.inaturalist.org/). Every time a new species is detected, YA-WAMF:
1. Performs a bidirectional lookup (Common ↔ Scientific).
2. Retrieves the standard Taxonomic ID.
3. Caches the result in a local SQLite table (`taxonomy_cache`) to avoid redundant API calls.

## Display Modes
**Settings → Display → More options → Bird naming style** decides how every bird is labelled across the UI:

- **Standard:** common name primary, scientific name as the subtitle.
- **Scientific name first:** scientific name primary, common name as the subtitle.
- **Strictly scientific:** scientific name only. Common names are hidden.

### Your own name for a bird

The owner can give any species a common name of their own. Open the species from a record
(**More actions**), **Explorer**, **Dashboard** (**Top visitors** or **Notable nearby**), the
**Leaderboard** or **Audio history** and select **Change the common name**. The bird need not have
been photographed: one only heard, or only reported nearby, can be named too.

The name is used everywhere the bird is named, in every language. **Go back to** its original name
gives each language its own name again. A bird without a scientific name cannot be renamed, because
nothing would tie the name to it on the other screens. The eBird export uses the bird's standard
English name where one is known, so eBird can match it.

**Leaderboard** in the sidebar is where the naming style
is most visible, because it shows both names together:

![The Leaderboard with the Last 30 days window and the Seen filter selected: Dunnock, Prunella modularis, as the large photograph with 6 visits, species share bar, summary band, Full rankings, Detections over time, Activity Heatmap and Species composition](../images/leaderboard.png)

The **Today / Last 24 hours / Last 7 days / Last 30 days / All time / Custom** buttons set the
window. The Leaderboard starts on **Last 30 days** and remembers the range you choose in that
browser (including custom start and end dates). A link that specifies a range opens on that range
and leaves your saved choice intact.
**Last 7 days** and **Last 30 days** are today so far and the 6 or 29 whole days before it, the same
days Explorer opens under those names, and **Last 24 hours** is this hour so far and the 23 before
it. Each is compared with a stretch of the same length that began 7 days, 30 days or a day earlier.
**Today** counts from your local midnight and compares with yesterday up to the same time; a
guest whose shared history starts later sees the time counting starts from. **Seen / Heard / Both** decide what the
ranking counts: **Seen** ranks by camera visits, **Heard** by BirdNET-Go detections, and
**Both** by the two added together, which also brings in species that were only ever heard, never
photographed. **Both** is a sum, not an intersection: a species does not need evidence from both
sources to appear.

A visit is what the dashboard shows as one row: the frames of one species on one camera, each
within the visit gap of the one before. The gap is **Visit gap** under **Settings → Identifying
birds → Counting visits** (60 seconds by default, from 5 to 300). A bird that stays on the feeder
and trips the camera fifteen times, never more than the gap apart, is one visit, so a busy regular
no longer outranks birds that come and go simply by staying longer. **All time** counts visits by
the same rule over the whole history, so the unit is the same in every window. It has no earlier
window, so it shows no trend, and on a long history it takes a little longer to load than the
others because every capture is folded when you ask.

Under the photographs, one band states the window: how many species, how many detections, the
busiest hour of the day, how many species were **heard or confirmed**, what is rising and what was
seen last. The rankings then say what stands behind each species besides the classifier:

- **Confirmed by you**: you confirmed or named at least one of its detections in the window.
- **Also heard**: BirdNET-Go heard the species in the same window.
- **Heard only**: BirdNET-Go heard it, the camera never saw it.
- **Camera only**: BirdNET-Go was listening and did not hear it, and nobody has confirmed a
  detection. A species that is out of range for your area and shows **Camera only** is usually a
  misidentification worth a look.
- **Not confirmed**: nobody has confirmed a detection and BirdNET-Go is off, so silence proves
  nothing.

The **Total** window has no confirmation counts, so its evidence column only reports calls.

When eBird is set up under **Settings → Integrations**, the rankings also check each species against
what birders have reported within 50 km of the feeder in the last 30 days. A species that only the
camera backs and that nobody has reported nearby is marked **Not reported within 50 km** in the
rankings and **Check** on its photograph. This distance, like the others in these checks, is shown in
your **Display units**: Imperial and British show **31 mi**. **Needs a check** opens the review sheet: inspect its
photographed visits, keep the ones you want selected, then confirm, rename or hide them. A missing
nearby report is a reason to check, not proof that the classifier was wrong. Renaming applies to
every capture of the selected visits and teaches personalised identification, so it has no undo
in this sheet. See [Explorer and reviewing visits](explorer.md#check-a-doubtful-identification).
The dashboard's **Needs your call** names the species this check flags over its last 24 hours, for
example "1 species may be misnamed: Red Junglefowl", with **Open the checks on the Species page**,
which opens the leaderboard's **Day** window at **Needs a check**. While the check is loading or
cannot be read, the panel says so instead of "Nothing waiting on you", and a list from an earlier
read whose refresh failed is marked as possibly out of date, with **Try again**. Without eBird or a
feeder location the check does not run; the panel then says only that every visit has a species. The check sends eBird
your approximate location (about 11 km) rather than the exact one, runs at most every six hours, and
is simply absent when eBird is off or does not answer.

**Trend** and **Rising** compare the window with the one before it, and appear only when the history
behind the ranking covers the whole of that earlier window: the camera's history for **Seen**,
BirdNET-Go's for **Heard**, and both for **Both**. On a new install the page says when records start
instead of reporting every species as a riser.

Below the rankings, **Captures over time** shows when detections happened; its legend names each
species and hides or restores it. Named species beyond the chart's seven colours share **Other**;
with **Include Unknown bird** ticked, Unknown bird is added in its own neutral colour across the
share bar, **Captures over time** and **Species composition** without taking a species slot or
shifting any named species' colour, and ticking or unticking the box redraws the chart straight
away. **Weather overlays** add temperature and wind as small charts of
their own directly underneath, lined up day for day with the bars, rather than as a second scale on
the same chart, and shade rainy buckets behind the bars. A species keeps the same colour in
that chart and in **Species composition**, whose labelled buttons can hide or restore a slice with
a mouse, touch, or keyboard. **Activity by hour and weekday** shows when this feeder is
busy: brighter means busier in dark mode and darker means busier in light mode, and the busiest slot
is outlined. Bars along the top add each hour across the week and the column on the right totals each
day. Point at a slot, tap it on a phone, or focus the grid and use the arrow keys to read its day,
hour and count; Escape puts the reading away. The buttons above the grid show one species' week
instead of everyone's, which answers "when does the Robin come?" rather than "when is the feeder
busy?". The grid fits its column at every width rather than scrolling sideways.

Heard calls can also appear between camera visits in **Explorer** when you turn on **Heard calls**.
That is a timeline view rather than a combined ranking; see [Explore and review visits](explorer.md).

## Taxonomy Repair
If your history contains old detections with inconsistent naming, choose **Run full taxonomy repair**
under **Settings → Storage & upkeep → More options → Taxonomy repair**. It scans your whole history and normalises every label against iNaturalist.
It rewrites names only; it never deletes a detection.


## Where names come from

Names are resolved in order, and the first source that answers wins:

1. **Your own name for a species**, if you have set one. Nothing overrides it.
2. **iNaturalist**, which also supplies the taxon id used for enrichment.
3. **The bundled species reference**, when the network cannot answer. It carries 11,276 species
   from the IOC World Bird List with names in every language this project presents, so an offline
   or air-gapped install still names birds, in your language, with no API key.
4. **eBird**, for species the bundled list does not carry, when you have configured a key.

When a lookup cannot name a new capture, YA-WAMF keeps the capture's label. It shows a scientific
name if the model's label supplies one. Otherwise, the scientific name stays blank until a lookup
can fill it in.

The bundled reference is generated from the IOC World Bird List and redistributed under
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/); see
`backend/app/assets/species_reference.NOTICE.md` for the attribution.

## The family tree

**Family tree** shows everything recorded at your feeder on one tree: birds and Garden animals
together, each with your own newest photograph and its visits. Open it from the button in
**Explorer** or on the **Leaderboard**, or choose **Open the family tree** on a bird's or Garden
animal's record or in its species details, which opens it with that animal chosen. From a record in
Explorer, your browser's Back button opens the same record again.

- **Choose an animal** to light up its branch. The panel beside the tree (on a phone, **Details** at
  the foot of the screen) shows your photograph, its visits, when it was first and last seen, its
  BirdNET calls, its IUCN Red List category where iNaturalist records one, a short description, its
  names in other languages and the groups it belongs to. **See captures** opens Explorer on that
  animal over all dates.
- **Choose a second animal** to compare the two. Both branches light up, one solid and one dashed,
  the group where they meet is ringed, and the panel says in words what they share and where they
  part. A third choice takes the second one's place. Choose a lit animal again to let it go, or
  **Clear** to start over.
- **Choose a group**, such as *Crows, Jays*, to light up everything seen beneath it and read how many
  of its species have been here, which visited most and which came last. **Show all** opens every
  species of the group, including those never recorded here (for groups of up to 500 species).
- **Search** finds any bird or animal in the catalogue by common name (in your language or English),
  scientific name or recorded synonym. One never recorded here joins the tree while it is chosen,
  marked **Not recorded here**, so you can see where it would sit.

**Birds** and **Other animals** narrow the tree. **Heard only** adds the birds BirdNET-Go heard and no
camera saw. **New this month** keeps the animals first seen in the last 30 days bright and dims the
rest; it appears only once your history goes back far enough for "new" to mean something, and never for a
guest, who sees part of the history. The address holds what you chose, so you can bookmark or share a
view.

The tree comes in three layouts: **Tree**, **Fan** and **List**. A window narrower than 1280 pixels
opens on the list, which needs no sideways scrolling, until you choose another.

An identification that stopped above species (a genus, a family, an order) has a place of its own, for
example *Deer, 5 visits, species not known*, and is never counted as a species or shown as one.
The ranks above the tree are one line of text, and a rank in between that does not fork is left out
of the drawing and named in the panel.

Each record still shows where its bird or animal sits, from its class down to its identified rank,
without leaving the record. Any principal rank the source leaves out is marked as not recorded rather
than invented. Non-bird species and Garden animal classes join the pinned Catalogue of Life COL26.7
hierarchy back to Animalia (and Plantae or Fungi for non-animal model classes). The tree shows how
species are grouped. It holds no divergence dates and no measure of how closely two animals are
related.

Point at or focus any name on a record for its card:

- **A species** shows your photograph (or the reference photograph when you have none), its visits,
  first and last seen, its BirdNET calls, its IUCN Red List category, a short description and its
  names in the catalogue's other languages.
- **A genus, family or order** shows how many of its species were seen here, their visits and the
  most recent one, pictured by your photograph of its most-seen member. Families and orders add a
  short description, taken only from the taxon of exactly that name and rank so it never describes
  something else with the same name.

Higher taxonomic ranks (kingdoms, phyla, classes, all 44 IOC bird orders, all 254 IOC bird
families, and Garden animal orders and families) carry curated common names in English and all
supported interface languages, and placeholder labels from model taxonomies are filtered out.

Visits use the same rule as the leaderboard; hidden records, captures held for review and unconfirmed
Garden captures never count. Guests see the window you share with them, and photographs and calls
only if you share those. With public access off they see no tree. An authority and year appear when
the species catalogue records one; the catalogue shipped today does not, so none show yet.

## The species catalogue

Newer installs also carry a **species catalogue** at `/data/species_catalog.db`: a versioned
database of species identities, the names each one has in every language this project presents,
recorded synonyms, and the exact meaning of every output a supported model can produce.

It exists because names are not identities. A taxon that is split, lumped, or renamed changes its
scientific name, so anything keying on the text quietly divides one bird into two. The catalogue
gives each species a stable identity that its names hang off, and detections record that identity
alongside the model artifact and output index that produced them.

### What diagnostics tell you

The **Naming sources** card on the **Health** page reports:

- **Catalogue species:** how many identities the active release holds.
- **Model output classes with no catalogue identity:** outputs that keep their original label text
  because no pinned source could identify them. Explicitly declared non-species classes
  (`background`, `Unknown`, and interspecific hybrids) are counted separately from these gaps.
  Unresolved classes stay visible rather than being guessed at, and detections from them are still
  recorded with their raw label text.
- **Catalogue sources:** the pinned source of every piece of data in the active release, with its
  version, licence, and citation.

### Model output verification and `labels.txt`

For supported registry classifiers, `/data/species_catalog.db` is the runtime authority for output
labels and species identity. Activation and model loading verify that the model checksum is
registered in the catalogue, that every output index from `0` to `output_width - 1` is present and
contiguous, that the ordered labels match the registry checksum, and that the output tensor width
matches the mapping. Supported models fail closed if this verification fails rather than falling
back to an unverified `labels.txt` file, and container images no longer bundle Coral's `labels.txt`.

Owner-supplied custom models outside the registry keep their `labels.txt` compatibility path and
receive a locally derived mapping under the `local:` namespace without overriding any reviewed
registry entry.

Bounded `taxonomy_cache` reads remain for genuinely unresolvable legacy rows (such as `Unknown Bird`
or coarser-than-species detections) and iNaturalist enrichment metadata (`taxa_id` and thumbnails).

### Sources and attribution

The catalogue redistributes work from other projects, and the citations shown in diagnostics are
the attribution their licences require. At the time of writing the active release is built from the
[IOC World Bird List](https://www.worldbirdnames.org/) under
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) and the
[Catalogue of Life](https://www.checklistbank.org/dataset/315777) under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Diagnostics show whatever the release
you are actually running was built from, which is the version that matters.

### Updates, rollback, and backups

A catalogue release is imported whole or not at all. An interrupted import leaves the previous
release active, and identities are never deleted by an update. Owners can inspect releases,
re-offer the shipped seed bundle transactionally (reloading the active classifier when a release is
imported or when a previously refused classifier can now load), or switch the active release
pointer back to a retired release through the catalogue management API
(`GET /api/taxonomy/catalogue/status`, `POST /api/taxonomy/catalogue/refresh`, and
`POST /api/taxonomy/catalogue/rollback/{release_id}`).

A release can name an output that an earlier one could not, because an output the catalogue could
not name carries no claim about what it is. A release that would *change* an identity already
recorded, rewrite a model's label, or withdraw an identity is refused outright: that is a
correction, and a correction needs a deliberate decision rather than arriving in an update.

**The catalogue is a separate file from your detection history.** Rolling back a release moves the
active-release pointer back to the chosen release's metadata; additive species concepts, vernacular
names, aliases, and model mappings imported by a newer release remain in the SQLite tables (never
deleted), and your recorded sightings and owner overrides are never touched. To revert the entire
`species_catalog.db` file to an earlier snapshot, restore a coordinated `/data` backup. Both
`speciesid.db` and `species_catalog.db` live under `/data`, and pre-migration backups capture both
databases. Back up `/data` and `/config` together to preserve detection history, the species
catalogue, owner overrides, and configuration.
