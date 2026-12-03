- **Home Assistant shows today's visits.** The Home Assistant integration has a new
  **Visits Today** sensor: the visits since midnight in Home Assistant's own time zone, the same
  number as the dashboard's Visits for today. Its attributes carry the day's captures, the number of
  species, the Unknown bird visits and a list of the 30 busiest species, each with its visits,
  captures and when it was last seen, small enough for Home Assistant's recorder to keep. It signs in
  with the integration's credentials, so a dashboard can show the day with Public access switched
  off, and it shows as unavailable instead of showing the wrong day on a YA-WAMF older than 2.24.0.
  The example dashboard uses it in place of the rolling 24-hour count it used to label "Birds Today".
  See [the Home Assistant guide](docs/integrations/home-assistant.md#visits-today). Thanks to
  @aav7fl for the suggestion. (#1201)
