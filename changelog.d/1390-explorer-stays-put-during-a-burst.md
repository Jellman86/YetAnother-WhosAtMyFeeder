- Explorer now stays where you left it while your feeder is busy (#1390). New captures no longer make
  the list fade, reload or move, and they never change your page, scroll position, selection or an
  open record. Captures your filters leave out are ignored. When new ones may match, **Show new
  captures** appears above the list and brings them in when you choose it.
- Changes to captures already on the page still show by themselves: a new name, a confirmation or a
  finished clip check. One that is hidden or deleted elsewhere is covered at once, and its place is
  kept so nothing jumps.
- Turning the page in Explorer during a burst is much faster on a long history. The page used to keep
  a slow read running nearly all the time, and the next page waited behind it. Reads you no longer
  need are now stopped in the browser and on the server, so your own page change goes first.
- If your connection to YA-WAMF drops for a while, Explorer offers **Refresh list** when it is back,
  because a change may have been missed.
- Visitors to a shared feeder keep their page in view while it is checked for new captures, however
  many arrive. When you hide or delete a capture or change what is shared, it still leaves their page
  at once, and a visitor whose connection dropped has their page checked again once it is back. A
  Garden record they have open is checked as well, and closes once you no longer share it.
- YA-WAMF no longer risks hanging while it shuts down when a page was still being read.
