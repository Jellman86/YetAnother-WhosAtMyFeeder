- **An open Settings tab no longer undoes a block.** Blocking a species in **Needs your call**, or
  pressing **Undo** on that block, and then saving any setting in a Settings tab opened earlier used
  to write the tab's old blocked list back, so the species came off the list again (or went back on).
  A save now applies only the blocked species and labels you added or removed in that tab, and a
  Settings tab whose blocked list you have not edited follows a change made elsewhere as it happens.
  See `blocked_species_base` in [the API reference](docs/api.md).
- **A deleted refill stays deleted.** A refill sent over MQTT as a retained message came back after
  the next reconnect or restart, because the broker delivered the message again. YA-WAMF now
  remembers the event IDs of the last 500 deleted refills and refuses a message that carries one.
  See [Feeder refills over MQTT](docs/integrations/feeder-refills-mqtt.md#retained-messages).
- **A name YA-WAMF cannot look up is no longer saved as a scientific name.** When the species lookup
  found nothing, the taxonomy repair, a manual species correction, a saved upload and a BirdNET-Go
  call without its own scientific name stored the searched text as the scientific name, so a
  common or made-up name looked like a resolved species. They now leave the scientific name empty
  and keep the text as the capture's name. Captures saved this way earlier are not changed.
