- **Visitors' eBird searches stay on your feeder's area.** With public access on, a visitor could
  send their own coordinates to the eBird sightings and notable reads and spend your eBird key on
  any place in the world, with no limit on how often. A visitor's search now always centres on the
  location at the precision you share, and both reads are held to the guest rate limit like the
  other public pages. As the owner you can still search another place, but only at a real
  coordinate (see [the API reference](docs/api.md)).
- **A visitor's shared history starts at the same moment on every page.** Some older installs
  stored capture times with a time zone offset, and those were compared as text, so the visit list,
  the capture list, the daily summary's latest capture and a record found by its id could show a
  visitor a capture from just before the shared history began, or leave out one just inside it.
  The visit and capture lists, their counts, the charts, the Leaderboard and the daily summary now
  admit captures to a visitor's window by their real UTC time, as the daily summary's species rows
  already did, and still use the time index.
