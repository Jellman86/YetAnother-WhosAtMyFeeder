- **Home Assistant shows today's visits.** The Home Assistant integration has a new
  **Visits Today** sensor that counts visits since midnight in Home Assistant's time zone. Its attributes
  include the day's captures, the number of species, Unknown bird visits and up to 30 of the busiest
  species, each with its visits, captures and when it was last seen. The live species list is capped at
  30 entries (15 KiB) and excluded from Home Assistant's recorder history so it does not bloat the
  database. The sensor uses the integration's credentials, so a dashboard can show the
  day with Public access switched off. The sensor requires YA-WAMF 2.24.0 or later.
  The example dashboard uses it in place of the rolling 24-hour count it used to label "Birds Today",
  and its Today card leaves out totals an older YA-WAMF does not send and says when the list is cut.
  See [the Home Assistant guide](docs/integrations/home-assistant.md#visits-today). Thanks to
  @aav7fl for the suggestion. (#1201)
