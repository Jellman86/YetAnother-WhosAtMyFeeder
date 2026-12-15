- Re-checking a quarantined model profile no longer fails with HTTP 413 on installs served
  through the bundled nginx. Uploads that respect the limits the card states now reach the
  backend instead of being refused by nginx's 1 MiB default.
