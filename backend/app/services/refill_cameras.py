"""Which cameras a feeder refill may name (#946, #1174).

With cameras chosen under Settings → Cameras to watch, a refill names one of those. With none
chosen, every Frigate camera is watched, so Frigate's own camera list is read, as Settings does.
"""

from __future__ import annotations

from app.config import settings
from app.services.feeder_refills import RefillCameras, refill_cameras
from app.services.frigate_client import frigate_client

# Shorter than the record dialog's own 15 second wait, so a Frigate that does not answer is
# reported as unreadable in the dialog instead of leaving the refill unconfirmed.
FRIGATE_CONFIG_TIMEOUT_SECONDS = 8.0


async def read_frigate_config() -> dict | None:
    """Frigate's configuration, or None when it could not be read."""
    return await frigate_client.get_config(timeout=FRIGATE_CONFIG_TIMEOUT_SECONDS)


async def _frigate_camera_names() -> list[str] | None:
    config = await read_frigate_config()
    cameras = config.get("cameras") if isinstance(config, dict) else None
    if not isinstance(cameras, dict):
        return None
    return [name for name in cameras if isinstance(name, str)]


async def read_refill_cameras() -> RefillCameras:
    """The cameras a refill may name now; Frigate is asked only when no camera is chosen in Settings."""
    chosen = refill_cameras(settings.frigate.camera, None)
    if chosen.source == "chosen":
        return chosen
    return refill_cameras(settings.frigate.camera, await _frigate_camera_names())


async def refill_cameras_for(camera_name: str | None) -> RefillCameras:
    """The list a refill naming `camera_name` is checked against; a refill for no camera needs none."""
    if camera_name is None or not camera_name.strip():
        return RefillCameras(names=(), source="chosen")
    return await read_refill_cameras()
