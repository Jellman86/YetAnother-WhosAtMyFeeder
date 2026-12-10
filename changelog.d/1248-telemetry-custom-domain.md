- The update check, the install count, telemetry and health reports now go to
  `yawamf-telemetry.pownet.uk` instead of a `workers.dev` address, which some networks block
  by name. That block made the update check fail on every attempt. A saved address on the old
  host moves to the new one when settings load, and the old address keeps working for installs
  that have not updated yet (#1248, reported by @darkslen1).
