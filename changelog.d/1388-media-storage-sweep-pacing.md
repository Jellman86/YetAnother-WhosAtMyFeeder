- Large media caches with size or per-species limits turned on no longer suffer repeated
  5-minute full-cache scans and SQLite pool contention on slower hosts (#1388). Scheduled
  limit sweeps now skip idle 5-minute ticks until the hourly cadence when nothing new was
  written, back off proportionally up to one hour after slow sweeps (5 seconds or longer),
  and still wake on the next 5-minute tick if limits are tightened or new writes reach the
  remaining byte budget. Each limit sweep also collects recovery leftovers, canonical photo
  sizes, and cached manual-selection flags in a single `os.scandir()` pass per folder
  instead of four separate directory walks and uncached per-visit sidecar reads. Operators
  can override the base limit sweep interval with
  `MEDIA_STORAGE_LIMIT_SWEEP_INTERVAL_SECONDS`.
