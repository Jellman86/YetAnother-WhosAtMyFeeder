- A name you give a visit is no longer replaced by a reclassification you asked for earlier. Queued
  videos can take several minutes, and the late answer used to overwrite the name typed meanwhile.
  Asking again after naming the bird still replaces it.
- An Intel or NVIDIA profile that passed **Check quarantined profile** stays approved after a restart,
  until it crashes again. Before, every restart put identification back on the CPU.
- GPU owners whose card was switched off by an older version's own shutdown get it back on upgrade.
  Those false crash records are moved aside, not deleted, and a card that crashes again is still
  switched off. See [the hardware guide](docs/setup/hardware-acceleration.md#check-a-quarantined-native-profile).
- Marking a capture as a favourite while the nightly cleanup is running now always keeps it.
- Cancelling an eBird export, or closing the page during any other slow request, no longer uses up a
  database connection for good. Five of these could stop the app from answering. The export also no
  longer holds a connection while it looks up names or while a slow download finishes.
- Garden rechecks that cannot run, such as photos whose Frigate event has expired, no longer retry
  every five minutes ahead of new motion scans, and no longer erase the result the photo already had.
- The daily analysis of unknown birds waits and tries again when other maintenance work is running at
  its scheduled time. Before, it skipped that day.
