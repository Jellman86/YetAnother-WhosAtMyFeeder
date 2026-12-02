# Feeder refills over MQTT

YA-WAMF can record a feeder refill whenever a message arrives on an MQTT topic you choose, so a
button by the back door or a sensor on the feeder's lid marks refills for you (#946). It uses the
same MQTT broker as Frigate and sends nothing anywhere.

It is **off by default**. Turn it on in **Settings → Cameras & connection → More options →
Feeder refills from an automation**: enter a **Refill topic** such as `yawamf/refill`, then
**Save changes**. Clear the field to turn it off again. The environment variable
`FRIGATE__REFILL_TOPIC` sets the same value.

Refills recorded this way are the owner's, like refills recorded by hand: guests never see them.

## The topic

- One exact topic. The wildcards `#` and `+` are refused, so the topic cannot pick up other traffic
  on the broker.
- It must be outside Frigate's own topic (`frigate` and everything under it, such as
  `frigate/stats`), where Frigate publishes events, counts and snapshots, and it cannot be the
  BirdNET-Go topic. `yawamf/refill` is a good choice.
- Anyone who can publish to your broker can publish to this topic. If your broker is shared, give
  YA-WAMF and the automation their own sign-in, and limit who may write to the topic.

## The message

A message is a small JSON object. Every field is optional:

| Field | What it is |
|---|---|
| `camera` | The camera that watches this feeder, exactly as YA-WAMF names it. Leave it out for a refill of every feeder. |
| `at` | When the feeder was filled, as an ISO 8601 date and time with its offset, for example `2026-11-28T09:15:00+00:00`. Leave it out to record the refill when the message arrives. |
| `id` | Your automation's own id for this event, up to 128 printable characters. The same id is recorded once, however often it arrives. |
| `note` | Up to 280 characters, kept as one line of plain text. |

`{}` on its own records a refill now, for no camera.

YA-WAMF applies the same rules as a refill recorded by hand:

- A time in the future, or a camera YA-WAMF does not watch, is refused. With no camera chosen
  under Cameras to watch, every Frigate camera is watched, so any camera Frigate lists is accepted.
  Frigate's list is read at most once a minute, however many messages arrive. If Frigate cannot be
  reached when the message arrives, a message naming a camera is refused.
- Two refills of the same camera (or of no camera) within 15 minutes are one refill. A
  door that opens and closes, or a button pressed twice, records once.
- The same `id` records one refill, even when the message is delivered again. A refill keeps up
  to 24 ids of the messages folded into it by the cooldown; beyond that, a new id within the
  cooldown is still one refill, but its id is not kept.
- At most **24** refills a day arrive over MQTT, counted over the last 24 hours. A sensor that
  sticks open cannot fill the history.

A message that is not a JSON object, has a field not in the table, gives a field the wrong type,
or is larger than 2 KB is ignored. YA-WAMF logs why, never what the message said.

### Retained messages

A retained message is delivered again every time YA-WAMF reconnects to the broker, and it can
arrive hours after it was published. YA-WAMF records a retained message only when it carries both
an `id`, so each delivery is the same refill, and an `at` time, so a late delivery is recorded at
the time of the refill and not when it arrived. A retained message without either is ignored.
An empty message, which is how a retained message is cleared, is always ignored.

It is simplest not to retain these messages at all. If you do, deleting a refill in YA-WAMF keeps
it deleted: YA-WAMF remembers the event IDs of the last 500 deleted refills and refuses a message
that carries one, so a reconnect or restart does not record it again. The refusal is logged as
`deleted_refill`. To stop that delivery altogether, clear the retained message (publish an empty
retained message to the topic).

## Home Assistant

Home Assistant's [MQTT integration](https://www.home-assistant.io/integrations/mqtt/) must be set
up against the same broker. Both examples publish with `mqtt.publish`, which does not retain the
message unless you ask it to. They are written for the `scripts.yaml` and `automations.yaml` files
that a default Home Assistant configuration includes. You can also paste them into a new script or
automation with **Edit in YAML**.

### A button on the dashboard

Add a script to `scripts.yaml`, then put it on a dashboard as a button:

```yaml
feeder_refilled:
  alias: Feeder refilled
  sequence:
    - action: mqtt.publish
      data:
        topic: yawamf/refill
        payload: >-
          {{ {"camera": "birdcam", "id": "dashboard-" ~ context.id,
              "note": "Refilled from the dashboard"} | to_json }}
```

`context.id` is the id Home Assistant gives each run of the script, so a press is recorded once
even if the message is delivered twice. Pressing again within 15 minutes is still one refill.

### A door or lid sensor

Add an automation to `automations.yaml` that records a refill when the feeder's lid has been open
for a few seconds:

```yaml
- id: feeder_lid_opened
  alias: Feeder lid opened
  triggers:
    - trigger: state
      entity_id: binary_sensor.feeder_lid
      to: "on"
      for: "00:00:05"
  actions:
    - action: mqtt.publish
      data:
        topic: yawamf/refill
        payload: >-
          {{ {"camera": "birdcam",
              "at": trigger.to_state.last_changed.isoformat(),
              "id": "feeder-lid-" ~ (trigger.to_state.last_changed.timestamp() | int)} | to_json }}
```

`at` is the moment the lid opened, and the `id` is built from it, so a retry of the same opening
records nothing new. Replace `birdcam` with your camera's name, or remove the `camera` field.

## Without MQTT

An automation can also record a refill through the API, `POST /api/refills`, with an owner sign-in.
See [the API reference](../api.md#feeder-refills).
