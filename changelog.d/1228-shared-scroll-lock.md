- The Explorer footer stays at the foot of the page. With a filter that matches
  few or no visits, the page used to scroll on past the footer into an empty
  screen: the spoken counts in the filter list escaped its scrolling box and
  stretched the page. The filter list now holds them, as does the data table
  under each chart, and a browser test checks that nothing on the main pages
  escapes a scrolling box this way. Separately, all overlays that pin page
  scroll now share one scroll lock, so closing overlapping overlays (such as a
  clip opened from a record) restores the page cleanly (#1228, reported and
  diagnosed by @darkslen1).
