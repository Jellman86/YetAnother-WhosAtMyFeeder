- Setup and Settings now warn you when a restart will undo what you saved. The supplied Compose file
  sets the Frigate and MQTT addresses, and what it sets wins whenever the container starts, so an
  address corrected in the setup wizard worked until the next update and was then lost without a
  word. Both places now name what to change in your Compose file or `.env` as well.
- The setup summary checks the Frigate address you just entered. For up to a minute after a successful
  test it could still say "Could not reach: Frigate", about the address you had replaced.
- Restoring a full settings backup on another machine no longer loses the notes about what could not be
  carried over, such as a bird model that is not downloaded there. The import signs you out, and the
  notes went with the page. They now wait in Settings, under Storage & upkeep, after you sign in.
- The description of the storage limit in Settings uses the width of its card, instead of a narrow
  column on a laptop-sized window.
