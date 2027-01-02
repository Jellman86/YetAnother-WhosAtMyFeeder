- See everything that has visited your feeder on one **Family tree**. Birds and Garden animals share
  one page, each with your own photograph and its visits, arranged by class, order and family. Open it
  from the new button in **Explorer** or on the **Leaderboard**.
- Choose an animal on the tree to light up its branch and read about it, then choose a second to
  compare them: *European Robin and Dunnock are both Perching Birds. They belong to different
  families: Chats, Old World Flycatchers, and Accentors.* Choose a group, such as *Crows, Jays*, to see
  which of its species have visited and how often.
- Search the tree for any bird or animal, recorded at your feeder or not, and see where it belongs.
  Switches show only birds or only other animals, add the birds that were only heard, and pick out
  what is new this month. The page's address keeps your choices, so you can bookmark a view.
- **Open the family tree** on a record or in species details now opens this page with that bird or
  animal chosen, in place of the old dialog. Going back from it to **Explorer** opens the same record
  again.
- For integrations: `GET /api/taxonomy/visitors` returns everything recorded here as one tree, and
  `GET /api/taxonomy/{taxon_id}/beneath` everything the catalogue holds beneath one group (see
  [docs/api.md](docs/api.md)).
