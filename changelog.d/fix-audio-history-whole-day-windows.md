- **Last 7 days in Audio history is now 7 days**: "Calls heard over time" showed an extra point on
  the left for the last few hours of a day that had mostly gone. **Last 7**, **30**, **90** and
  **365 days** are now today so far and the full days before it, on your own clock, and **Last 24
  hours** is this hour so far and the 23 before it. The list, the figures, the chart and the hour and
  weekday grid all count those same calls, and they match the Leaderboard's **Heard** ranking. Counts
  can be a little lower than before, because part of an extra day is no longer included.
- A page left open on one of these ranges moves on to the new day at midnight, as **Today** does, and
  a guest is told when the shared history starts later than the range they chose.
- **For API clients:** `days` on `GET /api/audio/history`, `/summary` and `/activity-heatmap` now
  counts local calendar days (`days=1` is the last 24 hours, opening on the hour) instead of exact
  multiples of 24 hours. For an exact length of time, send `start_date` and `end_date`. See
  [the API reference](docs/api.md).
