- Media cache sweeps skip sidecar files that have not changed since the last sweep, and forget a
  sidecar as soon as it changes or is removed. Idle sweeps are unchanged: with cache limits off,
  the cache is still not walked every five minutes.
