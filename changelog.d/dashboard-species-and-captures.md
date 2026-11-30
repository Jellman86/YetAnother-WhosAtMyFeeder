- **Species means the same on the Dashboard and the Leaderboard.** An Unknown bird is not a
  species, so the Dashboard's **Species** no longer counts it, and the Leaderboard leaves it out of
  its **Species** figure and the "N / M species" beside it even with **Include Unknown bird** ticked
  (its row still shows in the table). The two pages used to differ by one whenever the window held
  an Unknown bird (#1146). The count of Unknown birds, and the reason Visits can fall when one is
  named, now sit under **Species** as "plus N Unknown birds"; in v2.25.0 they were under **Visits**.
- **Visits says how many captures it was folded from.** Under **Visits** the Dashboard now shows
  "from N captures", so the raw total sits beside the visits without replacing them (#1152).
  `GET /api/stats/daily-summary` adds `species_count` and `capture_count`, read with `visit_count`;
  `top_species` and `total_count` are unchanged ([API](docs/api.md)).
