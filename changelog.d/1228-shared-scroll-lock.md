- The Explorer footer no longer floats into the middle of the viewport when
  applying filters with few results after closing overlapping overlays (such as
  opening a clip from a record). All overlays that pin page scroll now share a
  single reference-counted scroll lock so the page body is restored cleanly when
  the last overlay closes (#1228, reported and diagnosed by @darkslen1).
