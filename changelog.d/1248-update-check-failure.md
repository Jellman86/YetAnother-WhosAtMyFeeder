- About no longer says "Up to date" when the update check could not reach the update service.
  It says "Could not check for updates", with the time of the last check that succeeded, and an
  update that check found is still shown. The log now names the reason, such as `timeout`, when
  the failures start (#1248, reported by @darkslen1).
