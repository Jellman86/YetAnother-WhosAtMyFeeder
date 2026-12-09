- Automatic video analysis no longer gives up on a visit because it asked Frigate
  too early. It now waits the video analysis delay before looking up the event,
  and when Frigate still has no event it asks again a minute later whether or
  not full clips are enabled. Before, a visit analysed while the bird was still
  at the feeder fell back to its photo with "Frigate had no event or clip", even
  though Frigate wrote the clip moments later (#1243, reported and traced by
  @darkslen1).
