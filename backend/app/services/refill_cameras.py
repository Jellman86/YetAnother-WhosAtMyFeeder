"""Which cameras a feeder refill may name (#946, #1174).

With cameras chosen under Settings → Cameras to watch, a refill names one of those. With none
chosen, every Frigate camera is watched, so Frigate's own camera list is read, as Settings does.
"""

from __future__ import annotations

from time import monotonic

from app.config import settings
from app.services.feeder_refills import RefillCameras, refill_cameras
from app.services.frigate_client import frigate_client

# Shorter than the record dialog's own 15 second wait, so a Frigate that does not answer is
# reported as unreadable in the dialog instead of leaving the refill unconfirmed.
FRIGATE_CONFIG_TIMEOUT_SECONDS = 8.0
# A list Frigate gave is used again for this long, so a burst of refill messages on the MQTT topic
# reads Frigate's whole config once rather than once a message. A failed read is never kept, so
# the next dialog asks again as soon as Frigate is back.
FRIGATE_CAMERAS_REUSE_SECONDS = 60.0
# When Frigate's camera list was read, and the list; None until a read succeeds.
_frigate_cameras_read: tuple[float, list[str]] | None = None


async def read_frigate_config() -> dict | None:
    """Frigate's configuration, or None when it could not be read."""
    return await frigate_client.get_config(timeout=FRIGATE_CONFIG_TIMEOUT_SECONDS)


async def _frigate_camera_names() -> list[str] | None:
    global _frigate_cameras_read
    kept = _frigate_cameras_read
    if kept is not None and monotonic() - kept[0] < FRIGATE_CAMERAS_REUSE_SECONDS:
        return list(kept[1])
    config = await read_frigate_config()
    cameras = config.get("cameras") if isinstance(config, dict) else None
    if not isinstance(cameras, dict):
        return None
    names = [name for name in cameras if isinstance(name, str)]
    _frigate_cameras_read = (monotonic(), names)
    return list(names)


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
