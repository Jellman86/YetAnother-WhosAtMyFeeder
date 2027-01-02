# Family tree page: design for the first pass

Status: approved on 2 January 2027 and built as described, except where [As built](#as-built) says
otherwise. Builds on
[`2026-10-04-taxonomy-tree-design.md`](2026-10-04-taxonomy-tree-design.md). Ships after 2.28.

## Why

The family tree is hidden. It opens only from a record or a species' details, as a dialog about that
one bird, so an owner never sees everything that has visited in one picture. It becomes a page of its
own: everything recorded here on one tree, searchable, where you can pick animals out and compare them.

## What the live install looks like

Read from Quark on 2 January 2027. Size the page for this.

- 29 species seen: 22 birds (6 orders, 14 families, 19 genera) and 7 mammals. 58 more birds were only
  heard. 227 taxa in all, groups included.
- Birds and Garden animals already share one tree. They meet at Tetrapoda: everything above it
  (Animalia, Chordata, Vertebrata and so on) is a single line with no forks.
- Two identifications stop above species: 5 visits by "Deer" and 1 by "Rodents". Neither has a
  species beneath it for those visits.
- Walking the tree through `/api/taxonomy/{id}/children` takes 70 requests. The page must not do that.
- The first read of the whole history takes up to 3 seconds; `TaxonFactsService` then reuses it for 60.

## What the reader sees

```
Family tree                                              [Refresh]
29 kinds of animal seen here: 22 birds and 7 others. Newest: Grey Heron, 28 December.

[ Search any bird or animal            ]      Tree | Fan | List
Show: Everything | Birds | Other animals   [ ] New this month (2)   [ ] Heard only (58)

Animals > Chordates > ... > Tetrapods                    | (photo) European Robin
                                                         | Erithacus rubecula
Birds --- Perching Birds -+- Crows, Jays -+- (o) Magpie   | 176 visits, heard 412 times
          |               |               +- (o) Jackdaw  | First seen 4 Oct, last seen today
          |               +- Accentors ----- (o) Dunnock  | Chats, Old World Flycatchers
          |               +- Chats --------- (O) Robin <  | [See captures]
          +- Pigeons, Doves ...                           |
Mammals - Carnivores -+- Dogs -+- (o) Domestic Dog        | Tap another animal to compare.
                      |        +- (o) Red Fox             |
```

### The tree

- It starts with every taxon seen here already open. Nothing has to be unfolded first.
- **The trunk is a breadcrumb.** The tree is drawn from the lowest taxon that holds everything shown;
  the ranks above it are one line of text. With **Birds** chosen it starts at Birds.
- **A line with no fork is not drawn as a chain of dots.** Class, order, family and species are always
  drawn. Any other rank (genus, suborder, tribe and so on) is drawn only where it forks among the taxa
  shown, and is otherwise named in the panel. This keeps the tree about four columns wide.
- **An identification above species is its own tip**, for example "Deer, 5 visits, species not known".
  It is never counted as a species.
- Each species shows this install's own photograph, its name, and its visits. Names follow the
  reader's naming style and the nomenclature rules.
- **Heard only** birds are off at first, because 58 of them would bury the 29 that were seen. Turned
  on, each is drawn with an outlined marker and the words "heard only", never by colour alone.
- **New this month** means first seen in the last 30 days. It is a mark and a word on the node, and
  the switch keeps those bright and dims the rest. It exists only when the history the reader can see
  began at least 30 days before that cutoff. Otherwise everything would be "new", so a guest with a
  seven-day window and a fresh install do not get the switch at all. With a retention limit, "first
  seen" means the first record still kept, and the panel says so.
- **Tree, Fan and List** stay as the three layouts. Below `lg` the page opens on List until the reader
  chooses another. The choice is remembered as today (`yawamf_family_tree_mode`).

### Picking and comparing

- Choosing an animal lights up its path to the trunk and dims the others. The panel describes it.
- Choosing a second one compares the two. Both paths light up, the group where they meet is ringed,
  and the panel says it in words: "European Robin and Dunnock are both Perching Birds. They belong to
  different families: Chats, Old World Flycatchers, and Accentors." A third choice replaces the
  second. Choosing a lit animal again lets it go. **Clear** and Escape let go of everything.
- The two paths differ by line style as well as colour.
- Choosing a group lights up everything seen beneath it, and the panel describes the group.
- The comparison says only what the classification holds: no dates, no "how closely related" score.

### The panel

A column beside the tree from `lg` up; on a phone, the sheet at the foot of the screen that the
comparison pop-out already uses ([layout patterns](../standards/layout-patterns.md)).

- **A species:** photograph, both names, visits, first and last seen, calls heard, IUCN category and
  description where the reference has one, names in other languages, the ranks above it (with the ones
  the drawing folded away), **Species details** and **See captures**.
- **A group:** the most-seen member's photograph, "4 species seen here" (with "of 139 in the world" for
  birds only), visits, the most recent visitor, the three most seen, anything new this month,
  **See captures**, and **Show all 139** to open species that have not been recorded.
- **See captures** opens Explorer on that taxon over all dates (`/events?taxon=<id>`, which exists).
  It is not offered where there are no captures, such as a bird that was only heard.
- **Nothing chosen:** a short summary of the tree, the newest visitor, and one line on how to start.

It carries everything `TaxonCard` shows today. Share the pieces; do not write them twice.

### Search

The existing search of the whole catalogue (common name, scientific name, synonym) sits at the top of
the page. Choosing a result scrolls to it, chooses it and lights its path. A taxon never recorded here
is added to the tree with a dashed marker and "Not recorded here". Results seen here come first.

### Ways in

- A **Family tree** button in Explorer's toolbar and in the Leaderboard's header. No sidebar entry.
- **Open the family tree** on a bird or Garden record and in species details opens this page with that
  taxon chosen. `FamilyTreeDialog` is then deleted: there is one tree. Back returns to the page the
  reader came from, with the record open again where its address carries it.
- The address holds the state, so a view can be linked and survives a reload:
  `/family-tree?taxon=<id>&with=<id>&show=birds|animals&new=1&heard=1`. An unknown or malformed value
  is ignored, as in `explorer-query.ts`.

### States

Loading (a placeholder that holds the space), failed ("The family tree could not be loaded." with
**Try again**), nothing recorded yet (says what will fill it, with search still usable), species
catalogue missing, public access off. A photograph that fails leaves the marker. Counts that could not
be read are said to be unavailable, never zero.

## How it is built

**One read for the whole tree.** `GET /api/taxonomy/visitors` returns every taxon at or above a species
recorded here, each with the fields of `TaxonResponse` plus visits, species seen, first and last seen,
calls heard and where it was recorded, together with the scope (`all` or `shared`, and the days
shared). It is built from the `TaxonFactsService` snapshot, so the visit rule, the guest window, hidden
records, held captures, audio sharing and Garden visibility are decided in the one place that already
decides them. Photographs are not in it: the page draws first, then asks `/api/taxonomy/facts` for the
photographs in its existing batches. Same access rules, guest rate limit and `no-store` header as its
neighbours.

**Decisions are pure and tested on their own** in `apps/ui/src/lib/taxonomy/`: choosing the drawn taxa
(trunk, folding, filters), the shared group and sentence for two taxa, the new-this-month rule, and
reading and writing the address. Layout, keyboard movement and names reuse `tree-layout.ts`,
`tree-navigation.ts` and `nomenclature.ts`.

**Components.** `pages/FamilyTree.svelte` holds state and the address; the drawing and the panel are
components of their own, taken out of the dialog. None of them should reach the dialog's 1,110 lines.

**Accessibility** stays as the layout standard describes: one ARIA tree with one tab stop, arrow keys,
Home and End, 44px rows, AA contrast, `aria-live` for the comparison sentence, no motion under
`prefers-reduced-motion`. Dimmed names must still pass AA.

## Approaches considered

1. **A page with its own single read** (chosen). Draws everything at once, and the back end keeps
   deciding what a guest may see.
2. **A third Explorer layout beside Cards and List.** Explorer shows captures by date with filters that
   mean nothing on a tree of everything that has ever visited.
3. **The dialog made full screen.** Least work, but it still starts from one bird, and it would need 70
   requests to show everyone.

## Not in the first pass

Drawing the whole catalogue, divergence dates, a sidebar entry, exporting or sharing a picture, birds
expected nearby but not yet seen, and live updates while the page is open (Refresh is enough).

## Order of work

1. The endpoint, its service function and its tests, then the OpenAPI file and the generated types.
2. The pure modules, test first.
3. The page, its route, the drawing and the panel, with picking and comparing.
4. Search, the switches and the address.
5. The ways in, then delete the dialog and move its tests to the page.
6. All nine languages, the documentation, a changelog fragment, browser tests and screenshots.

## Done means

- The definition of done in `CLAUDE.md`.
- A browser test with a fixture shaped like the live install (29 seen, 58 heard only, two
  identifications above species, mammals beside birds) at desktop and phone widths, light and dark,
  with no accessibility violations and no sideways page scroll at 320px.
- The endpoint is tested for an owner and a guest: the window, audio not shared, Garden not shared,
  hidden and held captures.
- Opening the page makes one visitors request and no `children` requests.

## As built

Where the first pass differs from the sections above, and why.

- **The page opens on List below 1280px, not below `lg`.** From 1024px to 1280px the panel leaves the
  tree about 400px, which shows groups and no animals. The tree can still be chosen there and scrolls
  sideways inside its own frame.
- **A fork that only repeats the group above it is not drawn.** Every mammal at the feeder is
  placental, so "Placental Mammals" would stand beside "Mammals" and say the same thing.
- **The group where the classes meet (Tetrapods) is the last name of the breadcrumb**, not a node of
  the tree. It can be chosen there, and it is ringed there when a bird is compared with a mammal. The
  breadcrumb shows its two ends and opens in full on request.
- **Birds are listed before other animals**, so a page about a feeder starts with its birds.
- **Group counts follow the drawing.** With Heard only on, a group counts the birds that were only
  heard too, because they are drawn beneath it. The panel still counts what was seen.
- **Nothing is called new or newest in a guest's shared window**, nor where records are deleted after
  fewer than 60 days. There, a first visit is only the first of those days, so a resident would be
  announced as a newcomer.
- **Names in the fan.** Classes are always named. Any other group is named while it is chosen, shared,
  focused or pointed at, because names on every group would cover the branches.
- **On a phone, choosing raises a bar at the foot of the screen** that says who is chosen or what the
  two share. The sheet opens from it on request, so the tree stays in reach for a second choice.
- **Show all** opens a bird group of up to 500 species through its own read,
  `GET /api/taxonomy/{taxon_id}/beneath`. Perching Birds alone holds 6,790.
- **Species details** is offered for birds only; the dialog it opens does not describe Garden animals.
- **Back reopens the record from Explorer**, whose address can carry one. From the Dashboard, the
  Leaderboard and About it returns to the page, because their addresses hold no record.
- The visitors read also returns `stopped_here`, `kept_days` and `catalogue_ready`, which the
  "species not known" tips, the retention note and the missing-catalogue state need.
