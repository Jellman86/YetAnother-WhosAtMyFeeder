# Split-to-Monolith Migration

> [!IMPORTANT]
> **v2.26.5 is the last release published as the split images.** Their `latest` tag stays on it, so a
> split install gets no fixes from v2.27.0 on. Move to the single-container deployment first, then
> update. Reuse your existing mounts to carry over your settings and history.

This guide replaces the two legacy Compose services with one `yawamf` service.

| Split service and container | Image |
| --- | --- |
| `yawamf-backend` | `ghcr.io/jellman86/wamf-backend` |
| `yawamf-frontend` | `ghcr.io/jellman86/wamf-frontend` |

## Before you start

- Match the version of your running split install for the first monolith start. For the final
  split release, set `YAWAMF_MONALITHIC_TAG=v2.26.5` in `.env` (or the earlier v2.26 tag that your
  split install still runs). Use the unsuffixed release
  tag to keep the full set of inference runtimes. Check the running version at `/api/version`
  if you are unsure.
- Save your old Compose file, `.env`, and reverse proxy configuration. Record the exact
  images your two split containers run so you can start those same images if you roll back.
- Keep the same host paths or named volumes at `/config` and `/data`. The defaults are
  `/config/config.json` for settings, `/config/media_cache` for cached media,
  `/data/speciesid.db` for history, and `/data/models` for downloaded models. No files or
  settings keys need to move for a same-version switch with the standard mounts.
- Keep the backend's numeric user and group. Compose uses `PUID` and `PGID` in its
  `user:` setting, with `1000:1000` as the default. The process needs write access to both
  mounts. Setting `PUID` and `PGID` only as container environment variables does not change
  the user or fix ownership.

## Prepare the monolith service

If you use the stock `docker-compose.yml` or `docker-compose.prod.yml`, put
[`docker-compose.monolith.yml`](../../docker-compose.monolith.yml) in the same directory as
your existing file and `.env`. It reuses `./config`, `./data`, `DOCKER_NETWORK`, the
Frigate and MQTT connection variables, `TZ`, `PUID`, `PGID`, and `DEBUG_UI_ENABLED`.
`BACKEND_BIND_IP` applied only to the old backend port.

For a customised setup, use the monolith service in the Compose file as a starting point.
Carry over any additional mounts and backend environment overrides, including custom
model or media paths. Copy any custom files stored only in a split container to a
persistent mount before removing that container. A named volume must refer to the
existing Docker volume even if the Compose project name changes. Set `APP_PORT`
and `APP_BIND_IP`, or the equivalent port mapping in your stack, to your existing
host port and bind address. Copy any accelerator devices, supplementary groups,
or NVIDIA runtime settings to the new service.

Keep YA-WAMF on the network that reaches Frigate, the MQTT broker and BirdNET-Go. If
those services run in the same stack, keep their service definitions and do not stop them
during the switch. BirdNET-Go keeps its MQTT topic and URLs as long as the broker and
BirdNET-Go are still reachable.

## Update clients and the reverse proxy

By default the monolith serves the web UI, `/api/*`, `/health`, and `/ready` on host
port `9852` (container port `8080`). Home Assistant and bookmarks can keep the same URL
when the host, port and scheme stay the same. If Home Assistant used the direct backend
port `8946`, [update its URL](../integrations/home-assistant.md#updating-the-url)
along with any API clients or health monitors that used that port. FastAPI's `/docs`,
`/openapi.json`, and `/metrics` are still on the container's internal backend and are
not served by the monolith's nginx.

If your proxy uses Docker names, send all YA-WAMF traffic to `yawamf-monalithic:8080`
over a shared Docker network. If it already proxies the whole app through the published
host port and that mapping is unchanged, keep that upstream. Preserve authentication,
unbuffered Server-Sent Events (SSE), and video range requests as described in the
[reverse proxy guide](reverse-proxy.md).

## Switch and verify

1. Stop both split YA-WAMF services before starting the monolith. For the stock
   `docker-compose.yml`, run this from your existing Compose directory. Use
   `docker-compose.prod.yml` instead if that is the file you run, and keep any
   project-name or environment-file options you already use.

   ```bash
   docker compose -f docker-compose.yml stop yawamf-frontend yawamf-backend
   ```

2. With YA-WAMF stopped, back up both volumes together, including any custom model or
   media mounts. Keep the split containers stopped while the monolith uses the volumes.
3. Start the monolith and apply the proxy changes. For the standalone Compose file:

   ```bash
   docker compose -f docker-compose.monolith.yml up -d
   ```

4. Check the dashboard, history, and the version returned by
   `curl -fsS http://localhost:9852/api/version`. Check `/health` and `/ready`, look
   for new Frigate events and BirdNET-Go detections if configured, and play a recent
   clip. If you use acceleration, check which provider is active in the runtime report.

Once the switch works, change `YAWAMF_MONALITHIC_TAG` when you are ready to
[upgrade](../../MIGRATION.md) or [choose a smaller image variant](hardware-acceleration.md).

## Rollback

1. Stop the monolith before the split backend can access the volumes again.
2. Restore the old Compose configuration and select the exact split image tags or
   digests you recorded. Restore the proxy configuration and any client URLs you changed.
3. For a same-version rollback, keep the existing mounts. If you also upgraded the
   application, use a consistent backup of both volumes from when you ran the split
   version you are returning to. Mount the backup copies before you start the split
   stack, and retain the current volumes separately. Changes made after the backup
   will be missing from the restored installation.
4. Start the split stack and confirm that the dashboard and history load.
