- **Record a refill before the first bird of the day.** On an early **Today** with no visits yet,
  the Leaderboard still says "No visits yet today", and now shows the chart and **Record a refill**
  beneath it. The refill is marked on the empty chart once it is saved. The chart's count axis also
  steps in whole captures, so a quiet or empty day no longer reads "0 0 1 1". Thanks to
  @miroslawkluz for the report (#1174).
- **The refill dialog offers your cameras when every Frigate camera is watched.** With no camera
  chosen under **Cameras to watch**, the dialog offered only **No camera**, and a refill naming a
  camera was refused. It now asks Frigate for its camera list, as Settings does, for the dialog, the
  API and the MQTT refill topic. If Frigate cannot be reached, the dialog says why only **No camera**
  is offered. `GET /api/refills/cameras` returns the list (see [the API reference](docs/api.md#feeder-refills)).
