- Fixed the Frigate authentication hint in the setup wizard and visit records to
  name `FRIGATE__FRIGATE_AUTH_TOKEN`, matching the environment variable the
  backend actually reads.
- Improved the guided setup wizard with a dedicated Location and units step
  (persisting manual coordinates with reverse-geocoded region metadata and
  weather units), Home Assistant weather toggle and readiness checks, direct
  "Open in Settings" links from the Review step for credentialed integrations
  and notifications, honest storage cap and bird finder status in the Snapshots
  step, per-camera Feeder/Nest roles, first-run language syncing to backend
  defaults, an optional browser Frigate link field, and health diagnostics opt-in
  in Optional extras.
