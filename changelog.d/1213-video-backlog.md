- **Video analysis keeps up with new birds, and stops when you turn it off.** On a busy feeder the
  video queue could fill to its 1,000-job limit and stay there: every restart, and every minute in
  between, refilled it from the oldest waiting captures, so a bird that had just arrived waited behind
  days of older work, and the work carried on after automatic video analysis was turned off. Now each
  waiting job records who started it (automatic analysis, your own request, or **Analyse all
  unknowns**). Your own requests get priority and automatic work runs newest capture first. Waiting
  jobs come back from the database 200 at a time instead of refilling the whole queue. With automatic
  analysis off, automatic jobs are no longer run: they go back to not analysed, so you can still
  analyse any of them by hand, while your own requests and batch runs carry on. Automatic work whose
  capture is more than a day old goes back to not analysed instead of waiting forever, and a waiting
  job on a hidden capture is cleaned up even while the queue is busy. Health and the Jobs lanes now
  report the jobs waiting in the database separately from the memory queue
  ([video analysis](docs/features/video-analysis.md#waiting-work-and-the-backlog)). Thanks to
  @darkslen1 for the detailed report and code trace. (#1213)

  **Before you update**, let any video batch finish or start it again for the remaining captures
  after updating. Waiting jobs from an older version count as automatic. If automatic analysis is
  off or a waiting capture is already more than a day old, its job returns to not analysed.
