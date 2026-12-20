- The banner above every page and Notifications now say the same thing about video analysis. While
  clips were queued, the banner read "1 running · Queue depth not reported" with no bar, or followed
  the frames of a single clip, while Notifications showed "Pending: 23 • Active: 1, 411 / 435". Both
  now read one count, so the banner says "1 running · 23 queued", "411 of 435 captures checked" and
  draws the bar. Work that is only queued is no longer called running, a paused queue says why, and
  "Queue depth not reported" is kept for when the depth really is unknown. (#1328)
- The Batch analysis entry in Notifications no longer disappears for a moment each time a clip
  finishes, a new batch starts its own count instead of adding to the last one, and work still waiting
  in the database is listed instead of being called complete. (#1328)
