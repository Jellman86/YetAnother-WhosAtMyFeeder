"""What leaves the app when a capture stops, or starts again, waiting for the owner (#1389).

While a capture is held, nothing about it goes to BirdWeather or Frigate. When the owner's decision or
the clip check releases it, both get what they would have had on arrival. BirdWeather counts every
submission as a sighting and cannot take one back, so a capture is reported once however often it is
decided again.
"""

from collections.abc import Coroutine

from app.config import settings
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services.birdweather_service import birdweather_service
from app.services.frigate_client import frigate_client
from app.utils.canonical_species import should_hide_species_label
from app.utils.tasks import create_background_task


async def follow_hold_change(
    repo: DetectionRepository,
    capture: Detection | None,
    *,
    was_held: bool,
    renamed_by_owner: bool = False,
    previous: Detection | None = None,
) -> None:
    """Bring the daily totals and the outside services in line with a capture's new held state.

    Call it after the write is committed and before open pages are told, so a page that reads again
    finds the new totals. The outside services are told in the background. ``previous`` is the capture
    before a later reading renamed it, whose name Frigate may still show.
    """
    if capture is None:
        return
    if was_held != capture.held_for_review:
        await repo.refresh_daily_rollup(capture.detection_time.date())
    if capture.held_for_review:
        if not was_held and _writes_sublabel(capture):
            # Put back the sub-label Frigate had; an empty one clears it.
            own_label = await _frigates_own_label(repo, capture, previous)
            _in_background(frigate_client.set_sublabel(capture.frigate_event, own_label or ""), capture)
        return
    if capture.is_hidden:
        return
    if was_held and _writes_sublabel(capture) and _is_trusted(capture):
        _in_background(_write_sublabel(capture, renamed_by_owner=renamed_by_owner), capture)
    if (
        capture.scientific_name
        and not should_hide_species_label(capture.scientific_name)
        and await repo.claim_birdweather_report(capture.frigate_event)
    ):
        _in_background(
            birdweather_service.report_detection(
                scientific_name=capture.scientific_name,
                common_name=capture.common_name,
                # The stored score belongs to the name the model gave, not to the owner's.
                confidence=None if renamed_by_owner else capture.score,
                timestamp=capture.detection_time,
            ),
            capture,
        )


def _in_background(work: Coroutine[None, None, bool], capture: Detection) -> None:
    create_background_task(work, name=f"hold_change:{capture.frigate_event}")


def _writes_sublabel(capture: Detection) -> bool:
    return settings.classification.write_frigate_sublabel and not capture.frigate_event.startswith("manual_")


def _is_trusted(capture: Detection) -> bool:
    """The rule an arriving capture's sub-label follows, with the owner's word enough by itself."""
    if should_hide_species_label(capture.category_name):
        return False
    return bool(capture.manual_tagged or capture.audio_confirmed or capture.score >= settings.classification.threshold)


async def _frigates_own_label(repo: DetectionRepository, capture: Detection, previous: Detection | None) -> str | None:
    """The sub-label Frigate gave the event itself, before YA-WAMF wrote a name over it.

    Frigate repeats the written name in its next event, so the stored label can be that name. It is
    taken off the capture too, or undoing a later decision would write it back.
    """
    if previous is None or not _is_trusted(previous):
        return capture.sub_label
    written = previous.category_name.strip().casefold()
    labels = (capture.sub_label, previous.sub_label)
    own_label = next((label for label in labels if label and label.strip().casefold() != written), None)
    if own_label != capture.sub_label:
        await repo.set_sub_label(capture.frigate_event, own_label)
    return own_label


async def _write_sublabel(capture: Detection, *, renamed_by_owner: bool) -> bool:
    if renamed_by_owner:
        return await frigate_client.set_sublabel(capture.frigate_event, capture.display_name)
    return await frigate_client.set_sublabel(capture.frigate_event, capture.category_name, score=capture.score)
