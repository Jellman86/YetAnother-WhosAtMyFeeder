- Keeping the Dashboard open on a large detection history no longer pushes Health to
  degraded by holding a database connection for seconds during **Needs your call**
  refreshes (#1291). New-species discovery now reads only the recent arrival window
  through the time index with indexed prior-history probes instead of scanning the full
  detections table twice, and `/api/events/review-queue` caches recent answers for
  30 seconds with single-flight coalescing and immediate invalidation on detection or
  settings changes.
