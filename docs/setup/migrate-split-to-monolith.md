# Split-to-Monolith Migration

> [!IMPORTANT]
> **v2.26.0 is the last release published as the split images.** From the next release,
> YA-WAMF is published only as the single `ghcr.io/jellman86/yawamf-monalithic` image, and
> the `wamf-backend` and `wamf-frontend` images get no further updates. Move to the single
> container before you next update. Your settings and history carry over unchanged.

This guide is for existing YA-WAMF installs that run the legacy two-container layout:

| Service and container | Image |
| --- | --- |
| `yawamf-backend` | `ghcr.io/jellman86/wamf-backend` |
| `yawamf-frontend` | `ghcr.io/jellman86/wamf-frontend` |

The monolithic container replaces both while keeping their persistent data and integrations.

## What Changes

The monolithic deployment keeps the same YA-WAMF application behavior, volumes, and integrations, but simplifies runtime structure:

- one container instead of separate frontend/backend containers
- one app port (`9852`) instead of the frontend port plus the backend's own port (`8946`)
- one reverse-proxy upstream instead of separate frontend/backend upstreams

What stays the same:

- `/config` volume
- `/data` volume
- Frigate integration
- MQTT integration
- GPU passthrough expectations
- application URLs and API paths on port `9852`, so the Home Assistant integration and
  bookmarks that use that port keep working

The split backend's own port, `8946`, goes away. Anything that called the backend directly
on that port, such as an API script or the model accuracy tool's `--base_url`, now uses port
`9852`.

## Before You Start

1. Back up your current Compose file and both persistent volumes consistently with
   YA-WAMF stopped or via a storage snapshot. A Compose backup alone does not contain history.
2. Keep your existing `/config` and `/data` volumes unchanged.
3. Start with the unsuffixed full compatibility image (`latest`, `dev`, or your
   pinned release). This keeps every inference runtime available while you prove
   the deployment migration separately from any image-size optimisation.
4. Be ready to update your reverse proxy from:
   - `yawamf-frontend:80` and `yawamf-backend:8000`
   to:
   - `yawamf-monalithic:8080`

## Compose Shape

If you started from this repository's `docker-compose.yml` or `docker-compose.prod.yml`, use
[`docker-compose.monolith.yml`](../../docker-compose.monolith.yml) instead. It reads the same
`.env` variables (`FRIGATE_URL`, `MQTT_SERVER`, `MQTT_PORT`, the MQTT credentials, `TZ`,
`PUID`, `PGID` and `DOCKER_NETWORK`) and mounts the same `./config` and `./data` folders, so
the `.env` file carries over as it is.

The monolithic image uses:

- image: `ghcr.io/jellman86/yawamf-monalithic:latest`
- one service: `yawamf`
- one exposed port: `9852:8080`

Example:

```yaml
services:
  yawamf:
    image: ghcr.io/jellman86/yawamf-monalithic:latest
    container_name: yawamf-monalithic
    restart: unless-stopped
    user: "${PUID:-1000}:${PGID:-1000}"
    networks:
      - bird_network
    ports:
      - "9852:8080"
    volumes:
      - ./config:/config
      - ./data:/data
    environment:
      - TZ=Europe/London
      - FRIGATE__FRIGATE_URL=http://frigate:5000
      - FRIGATE__MQTT_SERVER=mosquitto
      - FRIGATE__MQTT_PORT=1883
    # Optional Intel GPU: enable only if this host has the device.
    # devices:
    #   - /dev/dri:/dev/dri
    # group_add:
    #   - "<host-render-gid>"

networks:
  bird_network:
    name: bird_network
    external: true
```

Replace `bird_network` with your existing Frigate/broker network. If those services
are on another host, use their reachable LAN addresses instead of Docker names. Keep the
same `PUID` and `PGID` as the split backend, so the container can still write to `/config`
and `/data`.

## Reverse Proxy Update

If you currently proxy the split deployment, update your reverse proxy to a single upstream:

- old:
  - `/` -> `yawamf-frontend:80`
  - `/api/*` -> `yawamf-backend:8000`
- new:
  - all YA-WAMF traffic -> `yawamf-monalithic:8080`

See [Reverse Proxy Guide](reverse-proxy.md) for the full proxy examples and SSE/video requirements.

## Migration Steps

1. Stop the old YA-WAMF stack.
2. Keep the same `/config` and `/data` mounts.
3. Replace the split services with the monolithic service in your compose stack.
4. Update your reverse proxy upstream(s) to the monolith container.
5. Start the new stack.
6. Verify:
   - the dashboard loads
   - `/api/version` responds
   - live status works
   - recent clips still play
   - GPU/OpenVINO or CUDA still shows up if you use acceleration

After that verification, you may opt into `latest-cpu`, `latest-intel` or
`latest-cuda` without changing the service or volumes. Provider-suffixed release
tags such as `v2.21.1-intel` are also available. See
[Hardware Acceleration](hardware-acceleration.md) for the exact image/provider
matrix. If acceleration disappears after changing flavor, restore the unsuffixed
tag first; no data rollback is needed.

## Rollback

Keep the application version constant while changing deployment layout. The same-version
monolith uses the same persistent data. If the image update also applied newer schema or
configuration changes, read the release rollback guidance; an older image may need the
matching pre-upgrade backup rather than the migrated volumes.

Split images exist only up to v2.26.0. A later monolith release may change the database, so
going back to the split layout after updating past v2.26.0 means restoring the backup you
took before that update.

To roll back:

1. Stop the monolith container.
2. Restore the old split compose file.
3. Point your reverse proxy back to the split frontend/backend upstreams.
4. Start the old stack again. If a version downgrade needs a restore, use a consistent
   matching backup of both volumes and keep the current volumes intact until verified.

## Current Status

- The monolithic container (`yawamf-monalithic`) is the **only deployment** published from the
  release after v2.26.0, and the recommended one for new installs and migrations.
- The split deployment (`wamf-backend` + `wamf-frontend` images) is a legacy layout. v2.26.0 is
  its last release.
- Use `:latest` or a pinned `:vX.Y.Z` tag for the stable full image. The `:dev`
  tag tracks the full development image and may be unstable; optional `-cpu`,
  `-intel` and `-cuda` suffixes select the smaller provider-family builds.
