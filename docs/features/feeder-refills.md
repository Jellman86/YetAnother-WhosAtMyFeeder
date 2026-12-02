# Feeder refills

Filling a feeder can bring a rush of visits that has nothing to do with the weather or the time of
day. A refill marker puts that explanation on the Leaderboard's timeline, beside the visits it may
explain (#946).

Refills are yours alone. Guests never see a marker, the line about the last refill or the button,
and their timeline carries no refill times, because those show when someone was in the garden.

## Record a refill

On the **Leaderboard**, under **Captures over time**, choose **Record a refill**. It is there on
an empty window too: on an early **Today** with no visits yet, the page still says so, and shows
the chart and the button beneath it, so a refill made before the first bird of the day can be
recorded and marked (#1174).

| Field | What it does |
|---|---|
| **Filled at** | When you filled the feeder. It starts at now; change it to record an earlier refill. A time in the future is refused. |
| **Camera** | The camera that watches that feeder. With one camera to offer it is chosen for you; with several it starts on **No camera**, which is right for a refill of every feeder. |
| **Note (optional)** | Up to 280 characters, such as what you put out. It is kept as one line of plain text. |

The cameras offered are the ones YA-WAMF watches. With cameras chosen under **Settings → Cameras &
connection → Cameras to watch**, those are offered. With none chosen, every Frigate camera is
watched, so YA-WAMF asks Frigate for its camera list and offers each one; nothing else needs setting
up. If Frigate cannot be reached at that moment, the dialog says so and offers only **No camera**;
check the Frigate connection, then open the dialog again.

**Record refill** stores it. Two refills of the same camera within 15 minutes are one trip to the
feeder, so the second records nothing new and the page says which refill it matched.

A refill cannot be edited. To correct one, delete it and record it again.

After each record or delete, the page reads the refills again and shows what YA-WAMF has saved. If
the connection drops before YA-WAMF answers, the page says the change could not be confirmed;
check the list before recording it again.

## On the timeline

Each refill in the window is a dashed line with a small triangle at its top, in the page's
strongest ink. The key under the chart names it, so it is never told apart by colour alone. The
chart's caption counts the refills marked. A window with more than 500 refills shows its newest 500.

A week or a month is drawn by day, so a marker sits on the day it falls in, placed across that day
by its time. **Show the data as a table** adds a **Refills** column with each refill's exact time and
camera.

Under the chart one line says when the feeder was last refilled ("Last refilled 3 days ago
(birdcam), 25 Nov 2026 09:15."), whether or not that refill falls inside the window, or "No refill
recorded yet." Open **Refills in this window** to see each one with its note.

## Delete a refill

Open **Refills in this window** and choose **Delete** beside the refill. YA-WAMF asks first: a
deleted refill is removed for good and leaves the chart. Record it again if you need it back.
A refill an automation sent over MQTT stays deleted even if the broker delivers its message again.

## What is not measured

The timeline does not compare visits before and after a refill. That comparison is only honest
when both stretches are fully covered and matched for time of day, so it waits for real refill
data. Automations can already record refills through the API (see
[the API reference](../api.md#feeder-refills)).
