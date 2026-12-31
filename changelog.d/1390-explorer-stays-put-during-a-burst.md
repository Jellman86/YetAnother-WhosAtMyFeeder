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
- Visitors to a shared feeder keep their page in view while it is checked for new captures. When you
  hide or delete a capture or change what is shared, it still leaves their page at once.
- YA-WAMF no longer risks hanging while it shuts down when a page was still being read.
