- You can share your settings without sharing your home. **Export without secrets** in **Settings → Storage & upkeep**
  saves preferences only: no passwords or keys, and no addresses, camera names, location, sign-in or notification
  channels. Importing such a file changes preferences and leaves everything about your own install as it was.
- Importing a settings backup checks it first and tells you what it did. A backup that could lock you out is refused. The
  import notes say when it turns sign-in off or shortens how long history is kept, and when a model or graphics device is
  not available on this computer.
- Pre-migration database backups now snapshot `species_catalog.db` alongside `speciesid.db` so custom species names are protected before schema upgrades.
