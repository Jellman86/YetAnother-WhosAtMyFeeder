- **An open Settings tab no longer undoes a block.** Blocking a species in **Needs your call**, or
  pressing **Undo** on that block, and then saving any setting in a Settings tab opened earlier used
  to write the tab's old blocked list back, so the species came off the list again (or went back on).
  A save now applies only the blocked species and labels you added or removed in that tab, and a
  Settings tab whose blocked list you have not edited follows a change made elsewhere as it happens.
  See `blocked_species_base` in [the API reference](docs/api.md).
- **A deleted refill stays deleted.** A refill sent over MQTT as a retained message came back after
  the next reconnect or restart, because the broker delivered the message again. YA-WAMF now
  remembers up to 500 event IDs from deleted refills and refuses a message that carries one.
  See [Feeder refills over MQTT](docs/integrations/feeder-refills-mqtt.md#retained-messages).
- **A name YA-WAMF cannot look up is no longer saved as a scientific name.** When the species lookup
  found nothing, automatic identifications, the taxonomy repair, manual corrections, uploads and
  BirdNET-Go calls could store a common or made-up name in the scientific-name field. They now
  keep that text as the capture or call's name and leave the scientific name empty. Captures
  saved this way earlier are not changed.
