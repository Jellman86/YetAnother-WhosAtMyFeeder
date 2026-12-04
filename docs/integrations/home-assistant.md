# Home Assistant Integration

YA-WAMF provides a custom component for Home Assistant to integrate your bird sightings into your smart home dashboard.

To mark feeder refills from Home Assistant, see [Feeder refills over MQTT](feeder-refills-mqtt.md).

## Installation

### Option A: HACS / Home Assistant Marketplace (Custom Repository)
1. In Home Assistant, open **HACS** → **Custom repositories** and add `https://github.com/Jellman86/YetAnother-WhosAtMyFeeder` with category **Integration**.
2. Install **Yet Another WhosAtMyFeeder** and restart Home Assistant.

### Option B: Manual Copy
1. Copy the `custom_components/yawamf` folder from the YA-WAMF repository to your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant to load the new component.

### Icon Cache Note
Home Assistant may cache integration icons. If the icon does not update after an upgrade, hard-refresh the HA frontend or clear the browser cache.

### 3. Add Integration
Go to **Settings > Devices & Services > Add Integration** and search for "YA-WAMF".

### 4. Configure
Enter the URL of your YA-WAMF instance (e.g., `http://192.168.1.50:9852` or `https://yoursite.example.com`).

### Authentication Notes
If YA-WAMF authentication is enabled and **Public access** is disabled, Home Assistant must authenticate to the YA-WAMF API.

Supported options in the integration config:
- Username + password (recommended): the integration logs in and uses a short-lived JWT automatically.
- Legacy API key (deprecated): only if you still use the old `X-API-Key` auth mode. YA-WAMF plans to remove API keys.

### Updating the URL
If you change your server address (for example, moving from direct IP to a reverse proxy URL), use:
**Settings → Devices & Services → YA-WAMF → Configure** and update the URL.

### Sidebar Proxy
The integration can expose YA-WAMF through the Home Assistant sidebar. Enable
**Show YA-WAMF in the Home Assistant sidebar** in the integration options. Home
Assistant authenticates the browser session, then the custom component proxies
requests to the configured YA-WAMF URL using the credentials stored in the
integration. The sidebar uses those stored credentials, so access to it can carry
their YA-WAMF owner permissions; it is not automatically reduced to guest access.
Only enable it for a Home Assistant audience you trust with those permissions.

The same YA-WAMF frontend bundle works for both standalone access and the Home
Assistant sidebar. The app detects the Home Assistant ingress path at runtime,
and the integration rewrites root asset links while proxying the page.

Changing the URL or credentials in the integration options takes effect in the
sidebar straight away; no Home Assistant restart is needed. If YA-WAMF starts
rejecting the stored credentials, Home Assistant shows a **Reconfigure** prompt
on the integration asking for new ones.

### Reverse Proxy Notes
- Use the **public hostname** you configured on the proxy (not the internal container IP).
- Ensure the proxy forwards the endpoints the integration calls: `/health`, `/api/auth/status`, `/api/auth/login`, `/api/stats/daily-summary` and `/api/frigate/<event>/snapshot.jpg`.
- If your proxy enforces HTTPS, use the `https://` URL in Home Assistant.

## Sensors Provided

| Sensor | Description |
|--------|-------------|
| **Last Bird Detected** | The name of the most recent visitor. This sensor now only emits a Home Assistant state update when a new detection event arrives, so repeated visits from the same species can still drive automations reliably. Attributes include camera, confidence, temperature, and weather. |
| **Last Detection Event** | The raw YA-WAMF/Frigate event ID for the most recent detection. Use this as the safest trigger when you want an automation to fire for every new detection, regardless of species. |
| **Last Detection Time** | A proper Home Assistant timestamp entity for the most recent detection time. |
| **Bird Count (24h)** | How many detections there were in the last 24 hours. It is a rolling window, not a count since midnight, so it can go down as old visits age out. |
| **Visits Today** | How many visits YA-WAMF has counted since midnight in Home Assistant's time zone, matching the dashboard's Visits for today when both use the same time zone and access level. Its attributes list the day's captures and species. See [Visits Today](#visits-today). |
| **Latest Bird Snapshot** | A camera entity showing the last detected bird. |

### Visits Today

`sensor.ya_wamf_visits_today` counts the day's visits: several captures of one bird make one
visit, as on the YA-WAMF dashboard. The day starts at midnight in the time zone set under
Home Assistant's **Settings → System → General**, which the integration sends to YA-WAMF with
each request. The count can fall during the day: when an Unknown bird is named, it can join a
visit of the same species and stop counting on its own.

| Attribute | What it holds |
|-----------|---------------|
| `captures` | The number of visible camera captures in the counted window. |
| `species_count` | The number of named species in the counted window. |
| `unknown_bird_visits` | The visits grouped under Unknown Bird. |
| `species` | One entry per species, busiest first, each with `name`, `scientific_name`, `visits`, `captures` and `last_seen` (the time of its newest capture, in UTC). Unknown birds have their own entry with no scientific name. Excluded from Home Assistant's recorder history (`_unrecorded_attributes`) so dashboards and templates read it live without storing a copy on every visit; the numeric state and summary counts stay recorded. |
| `species_truncated` | `true` when the 30-entry or 15 KiB live-list budget shortens the list. |
| `window_start` | The beginning of the counted window, in UTC. |

The sensor reads the dashboard's `GET /api/stats/daily-summary?window=today` endpoint. It uses the
integration's credentials, so it works with **Public access** switched off. If the integration
connects as a guest, YA-WAMF's public time limits apply. The sensor adds one request to each poll;
`window=today` uses its own guest rate-limit bucket so it does not consume the rolling 24-hour
sensor's quota, and the integration backs off `today` requests after HTTP 429 against older servers.

- **Older YA-WAMF versions** leave the attributes they do not send empty (`null`) rather than
  guessing them: `last_seen` needs 2.26.3, `captures` and `species_count` need 2.26.1, and
  `unknown_bird_visits` needs 2.25.0.
- **Before 2.24.0**, YA-WAMF cannot count a calendar day, and the sensor shows as unavailable rather
  than showing the last 24 hours as today.
- **If YA-WAMF cannot be reached**, the sensor is unavailable, like the others. If the rolling
  request succeeds and today's request times out or returns a server error, the other sensors keep
  working. Rejected credentials prompt Home Assistant to ask you to sign in again.

A markdown card that lists the day:

```yaml
type: markdown
content: |
  {% set s = 'sensor.ya_wamf_visits_today' %}
  {% if states(s) not in ['unknown', 'unavailable'] %}
    {{ states(s) }} visits today{% if state_attr(s, 'species_count') is not none %}, {{ state_attr(s, 'species_count') }} species{% endif %}
    {% for bird in state_attr(s, 'species') or [] %}
    - {{ bird.name }}: {{ bird.visits }} visits, {{ bird.captures }} captures
    {% endfor %}
    {% if state_attr(s, 'species_truncated') %}
    _Showing the busiest species._
    {% endif %}
  {% else %}
    _Today's visits are unavailable._
  {% endif %}
```

## Weather and light from your own sensors

This direction is separate from the custom component above: here YA-WAMF reads from Home
Assistant. Open **Settings → Integrations → Home Assistant weather**, switch it on, and enter
the URL YA-WAMF can reach and a long-lived access token (Home Assistant profile, **Security**,
**Long-lived access tokens**).

| Field | What it does |
|-------|--------------|
| **Weather entity** | The general weather source, such as `weather.home`. |
| **Per-reading sensor overrides** | One sensor each for temperature, wind speed, wind direction, cloud cover, precipitation, rain and snowfall. An override outranks the weather entity for its one reading. |
| **Illuminance entity** | Optional. A light sensor, such as `sensor.feeder_illuminance`, whose reading in lux is stored with each new detection. |

Once a weather entity or an override is named, those sensors replace the forecast for live
weather, and a sensor that cannot answer leaves its reading unknown.

### Illuminance entity

A lux sensor near the feeder records the light a bird was actually seen in, which the time of
day and the cloud cover can only suggest.

- **What is accepted.** A sensor whose state is a number and whose unit is `lx`, or whose
  device class is `illuminance` with no other unit. The value must be between 0 and
  200,000 lx. Nothing is converted, so a sensor reporting in another unit is rejected.
- **What is stored.** The reading goes into the detection's `illuminance_lux` field when the
  detection is first saved. It is never changed afterwards: not by a later frame of the same
  visit, not by changing or removing the entity, and not by a weather backfill. Detections
  from before you named the sensor keep no light level.
- **When there is no reading.** `unknown`, `unavailable`, a value that is not a number, a value
  out of range, an entity that is not an illuminance sensor, or Home Assistant not answering
  all store no light level. YA-WAMF never estimates one from the forecast, the sun or the
  cloud cover. A detection that reaches YA-WAMF more than five minutes after it happened
  (a replayed backlog, for example) also stores none, because the reading would describe the
  wrong moment.
- **Weather is unaffected.** With only an illuminance entity named, and no weather entity or
  override, weather still comes from the forecast provider.
- **Freshness.** Readings are shared for up to 30 seconds, as weather readings are, so two
  detections in the same half minute can carry the same value.

**Fetch a live reading** tests the fields as typed, before you save. The light level has its
own line in the result: either the measured value in lux, or the reason there is none.

The stored value appears in a detection's **Conditions** row ("Light 1,240 lx"), in the API as
`illuminance_lux` on every detection (`null` when none was measured), and in the
[eBird export](ebird.md#exporting-to-ebird)'s species comment. There are no charts or filters
by light level yet.

## Automation Example
For automations that should fire on every new detection, prefer the event sensor:

```yaml
alias: "Notify on Every New Bird Detection"
trigger:
  - platform: state
    entity_id: sensor.ya_wamf_last_detection_event
action:
  - service: notify.mobile_app
    data:
      message: >
        New bird detected:
        {{ state_attr('sensor.ya_wamf_last_detection_event', 'species') }}
```

If you only care about a specific species, you can still filter on the species name:

```yaml
alias: "Notify on Cardinal"
trigger:
  - platform: state
    entity_id: sensor.ya_wamf_last_detection_event
condition:
  - condition: template
    value_template: >
      {{ state_attr('sensor.ya_wamf_last_detection_event', 'species') == 'Northern Cardinal' }}
action:
  - service: notify.mobile_app
    data:
      message: "A Cardinal is at the feeder!"
```
