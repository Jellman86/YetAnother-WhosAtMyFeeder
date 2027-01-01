- The database no longer keeps growing with photo choices whose photos are gone (#1398). When a storage
  limit or age cleanup has removed every photo of a capture, a daily check now deletes its list of
  photo choices as well. Captures, species, counts, and photos you chose or removed yourself are not
  affected. On a large cache the first check can take a few minutes in the background. The freed space
  is used for new captures; `speciesid.db` itself does not get smaller.
- Pages can open faster on installations where SQLite had few or no statistics to plan with (#1400). The
  same daily check now refreshes them, and every open database connection picks them up without a
  restart. Where the statistics were already good, nothing changes.
