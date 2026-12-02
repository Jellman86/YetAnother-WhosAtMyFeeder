- **The daily summary says when each species was last seen.** Each species in
  `GET /api/stats/daily-summary` now carries `last_seen`, the time of its newest capture in the
  window: the same capture as its `latest_event`, with hidden captures left out and a guest's
  shared window applied as for the rest of the summary. With `window=today`, a script or a Home
  Assistant sensor that is not signed in can read the whole day's visits, captures, species and
  each species' last sighting in one request, instead of paging through visits 50 at a time. The
  API reference now says that guests get at most 50 results per request from `GET /api/events`
  and `GET /api/visits`, and points to the daily summary for a day's totals (see
  [the API reference](docs/api.md#statistics)). Thanks to @aav7fl for the suggestion. (#1187)
