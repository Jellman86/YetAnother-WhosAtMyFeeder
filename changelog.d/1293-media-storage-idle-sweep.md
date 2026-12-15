- Idle systems with media cache size and per-species limits turned off no longer see
  periodic CPU spikes every 5 minutes from walking the entire media cache (#1293). The
  background sweep now skips redundant cache scans while limits are disabled, running
  orphan recovery on startup and hourly thereafter; when limits are enabled, directory
  walks use `os.scandir()`, reuse a single inventory pass per sweep, and log a warning if
  slow storage pushes a sweep past 5 seconds.
