# BirdWeather Integration

YA-WAMF allows you to contribute your bird sightings to the [BirdWeather](https://www.birdweather.com/) community science project.

## How it works
Every time a bird is identified with a specific species (i.e., not "Unknown Bird"), YA-WAMF will automatically upload the detection to your BirdWeather station if configured.

A capture of a species you [always hold for review](../features/explorer.md#always-hold-a-species-for-review) is not reported while it waits. It is reported once, under its final name, when you confirm it or name it as another species. BirdWeather cannot take a report back, so undoing that decision leaves the report in place, and deciding again does not send a second one.

Each camera event is reported when it is first saved with a reportable species. A better frame of the
same event later on does not report it again. Several events grouped into one Explorer visit can still be separate reports. **Missed visits** (Settings → Storage & upkeep → More options) never uploads: re-importing history must not create duplicate external sightings, including after a database reset. An import therefore does not fill historical gaps in your BirdWeather station.

## Setup
1. Log in to your BirdWeather account.
2. Find your **Station Token** in your station settings.
3. In YA-WAMF, go to **Settings → Integrations → BirdWeather**.
4. Enable **BirdWeather** and paste your token.
5. Click **Save changes**.

## Testing
Click **Test connection** in the BirdWeather settings section. This sends a mock
"Eurasian Blue Tit (Test)" detection to your station. A token already saved by YA-WAMF can be
tested without entering it again; typing a replacement tests the value currently in
the form. The staged dialog reports the real provider response and keeps failures
visible until you close or retry it.

Failed reports log the error type and HTTP status without the station token or provider
exception text. BirdWeather request URLs also redact the station credential when verbose HTTP
logging is enabled. Keep the token private when sharing configuration or third-party logs.
