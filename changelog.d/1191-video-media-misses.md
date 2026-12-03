- **A bird too brief for Frigate to keep a clip no longer raises an issue on Health.** When
  automatic video analysis found that Frigate had no event or clip for a visit
  (`event_not_found`, `clip_not_found`, `clip_not_retained` or `clip_unavailable`), Health listed
  it as an issue that needs attention and the sidebar counted it, even though the visit had
  already been named from its snapshot. Now such a miss is listed under **Noted, not an open
  issue**, as **Frigate had no event or clip for a visit's video analysis.**, with how often it
  happened. It becomes an open issue only when misses are common among the last 50 automatic video
  runs: at least 5 misses, a quarter or more of at least 15 runs. That usually means recordings
  are off or kept too briefly. Every automatic run that finishes counts, including one that found
  its clip but could not name the bird, so the issue closes by itself once new runs find their
  clips. A background run that falls back to the snapshot still counts its miss. Video analysis
  you start yourself on one visit is not counted, and with automatic video analysis turned off
  only background runs are judged. A clip that would not decode, a run that took too long and a
  worker fault are still open issues from the first time, listed apart from a miss on the same
  visit. `/health` reports the judgement as
  `video_classifier.media_misses_common`, with `media_miss_count` and `media_attempts` (see
  [Health and diagnostics](docs/troubleshooting/diagnostics.md#frigate-had-no-event-or-clip-for-video-analysis)).
  Thanks to @byrnes-patrick for the report and the diagnostics file. (#1191)
- **A Frigate miss you dismissed while it was rare comes back once it is common.** Dismissing a
  notice about Frigate having no snapshot or no clip used to keep it hidden even after misses
  became common enough to be an open issue. Now it shows again as an open issue while misses stay
  common, and goes back to being dismissed once they are rare again. (#1139)
- **Video analysis you asked for stays yours after a worker restart.** When you asked for video
  analysis of a visit that was already queued and its worker restarted mid-analysis, the retry
  ran as ordinary automatic work: it no longer fell back to the snapshot as your request does.
  Now the retry keeps your request. (#1191)
