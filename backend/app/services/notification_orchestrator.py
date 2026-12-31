from typing import Optional, Dict, Any

import structlog

from app.config import settings
from app.database import get_db
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services.frigate_client import frigate_client
from app.services.held_species import names_a_waiting_capture
from app.services.media_cache import media_cache
from app.services.notification_service import notification_service
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.services.video_classification_waiter import video_classification_waiter
from app.utils.tasks import create_background_task
from app.utils.blocked_species import is_blocked_species
from app.utils.canonical_species import should_hide_species_label

log = structlog.get_logger()


class NotificationOrchestrator:
    """Handle notification decisioning and dispatch for detections."""

    _VIDEO_WAIT_BUFFER_SECONDS = 15

    def _effective_video_wait_timeout(self) -> int:
        """Return the minimum sensible wait for delayed video notifications."""
        delay = max(0, int(settings.classification.video_classification_delay or 0))
        max_retries = max(0, int(settings.classification.video_classification_max_retries or 0))
        retry_interval = max(0, int(settings.classification.video_classification_retry_interval or 0))
        runtime_timeout = max(0, int(settings.classification.video_classification_timeout_seconds or 0))
        clip_retry_budget = sum(retry_interval * (2**attempt) for attempt in range(max_retries))
        derived_minimum = delay + clip_retry_budget + runtime_timeout + self._VIDEO_WAIT_BUFFER_SECONDS
        manual_timeout = max(0, int(settings.notifications.video_fallback_timeout or 0))
        return max(manual_timeout, derived_minimum)

    def _should_notify(
        self, event_type: str, notify_mode: str, changed: bool, was_inserted: bool, already_notified: bool
    ) -> tuple[bool, bool]:
        """Determine notification behavior for an event."""
        was_updated = changed and not was_inserted
        if notify_mode == "silent":
            return False, was_updated
        if notify_mode == "final":
            return event_type == "end" and not already_notified, was_updated
        if notify_mode == "standard":
            return (
                event_type == "new" or (event_type == "update" and was_inserted)
            ) and not already_notified, was_updated
        if notify_mode == "realtime":
            if event_type == "new" or (event_type == "update" and was_inserted):
                return not already_notified, was_updated
            return was_updated, was_updated
        if event_type == "new":
            return settings.notifications.notify_on_insert and not already_notified, was_updated
        return settings.notifications.notify_on_update and was_updated and not already_notified, was_updated

    async def _mark_notified(self, event_id: str) -> None:
        async with get_db() as db:
            repo = DetectionRepository(db)
            await repo.mark_notified(event_id)

    async def _get_detection(self, event_id: str):
        async with get_db() as db:
            repo = DetectionRepository(db)
            return await repo.get_by_frigate_event(event_id)

    async def _send_notification(
        self,
        event: Any,
        label: str,
        score: float,
        audio_confirmed: bool,
        audio_species: Optional[str],
        snapshot_data: Optional[bytes],
        channels: Optional[list[str]] = None,
        needs_review: bool = False,
    ) -> bool:
        snapshot_url = f"{settings.frigate.frigate_url}/api/events/{event.frigate_event}/snapshot.jpg"

        needs_snapshot = (
            (settings.notifications.pushover.enabled and settings.notifications.pushover.include_snapshot)
            or (settings.notifications.telegram.enabled and settings.notifications.telegram.include_snapshot)
            or (settings.notifications.discord.enabled and settings.notifications.discord.include_snapshot)
            or (settings.notifications.email.enabled and settings.notifications.email.include_snapshot)
        )

        if snapshot_data is None and needs_snapshot:
            snapshot_data = await media_cache.get_snapshot(event.frigate_event)
            if snapshot_data is None:
                snapshot_data = await frigate_client.get_snapshot(event.frigate_event, crop=True, quality=85)

        taxonomy = await taxonomy_service.get_names(label)

        taxa_id_value = taxonomy.get("taxa_id")
        try:
            taxa_id_int = int(taxa_id_value) if taxa_id_value is not None else None
        except (TypeError, ValueError):
            taxa_id_int = None

        return await notification_service.notify_detection(
            frigate_event=event.frigate_event,
            species=label,
            scientific_name=taxonomy.get("scientific_name"),
            common_name=taxonomy.get("common_name"),
            taxa_id=taxa_id_int,
            confidence=score,
            camera=event.camera,
            timestamp=event.detection_dt,
            snapshot_url=snapshot_url,
            event_type=event.type,
            channels=channels,
            audio_confirmed=audio_confirmed,
            audio_species=audio_species,
            snapshot_data=snapshot_data,
            weather=getattr(event, "weather_condition", None),
            needs_review=needs_review,
        )

    async def _send_and_mark_notified(
        self,
        event: Any,
        classification: Dict[str, Any],
        snapshot_data: Optional[bytes],
        channels: Optional[list[str]] = None,
        needs_review: bool = False,
    ) -> None:
        sent = await self._send_notification(
            event,
            label=classification["label"],
            score=classification["score"],
            audio_confirmed=classification["audio_confirmed"],
            audio_species=classification["audio_species"],
            snapshot_data=snapshot_data,
            channels=channels,
            needs_review=needs_review,
        )
        if sent:
            await self._mark_notified(event.frigate_event)
            from app.services.capture_diagnostics_service import capture_diagnostics_service

            await capture_diagnostics_service.record_step(
                "bird",
                event.frigate_event,
                stage="notification",
                status="ok",
                title="Notification dispatched",
                summary=f"Notified for {classification['label']}",
                data={
                    "label": classification["label"],
                    "score": classification["score"],
                    "audio_confirmed": bool(classification.get("audio_confirmed")),
                    "channels": list(channels) if channels else None,
                },
            )

    async def _record_held_back(self, event: Any, label: str) -> None:
        log.info("Notification skipped: capture waits for the owner", event_id=event.frigate_event, label=label)
        from app.services.capture_diagnostics_service import capture_diagnostics_service

        await capture_diagnostics_service.record_step(
            "bird",
            event.frigate_event,
            stage="notification",
            status="skipped",
            title="Notification skipped",
            summary="The capture is held for review and alerts for held captures are off",
            data={"label": label, "held_for_review": True},
        )

    async def _alert_reading(
        self, detection: Detection | None, classification: Dict[str, Any]
    ) -> tuple[Dict[str, Any], bool] | None:
        """What an alert may say about this capture, and whether it asks the owner; None to send nothing.

        An alert about a held capture tells of the stored bird, not of the frame that prompted it. A
        frame naming a held species never gets an alert while the capture is stored as another bird.
        """
        if not await names_a_waiting_capture(detection, classification["label"]):
            return classification, False
        if detection is None or not detection.held_for_review or not settings.classification.notify_on_held_species:
            return None
        return {
            **classification,
            "label": detection.category_name,
            "score": detection.score,
            "audio_confirmed": detection.audio_confirmed,
            "audio_species": detection.audio_species,
        }, True

    async def _notify_after_video(
        self, event: Any, classification: Dict[str, Any], audio_confirmed: bool, audio_species: Optional[str]
    ):
        timeout = self._effective_video_wait_timeout()
        snapshot_confirmed = (
            classification["score"] >= settings.classification.threshold or classification["audio_confirmed"]
        )
        if timeout <= 0:
            reading = await self._alert_reading(await self._get_detection(event.frigate_event), classification)
            if reading is None:
                await self._record_held_back(event, classification["label"])
                return
            if snapshot_confirmed:
                sent = await self._send_notification(
                    event,
                    label=reading[0]["label"],
                    score=reading[0]["score"],
                    audio_confirmed=audio_confirmed,
                    audio_species=audio_species,
                    snapshot_data=None,
                    needs_review=reading[1],
                )
                if sent:
                    await self._mark_notified(event.frigate_event)
            else:
                log.info(
                    "Notification skipped: snapshot not confirmed",
                    event_id=event.frigate_event,
                    label=classification["label"],
                    score=classification["score"],
                )
            return

        det = await self._get_detection(event.frigate_event)
        pipeline_state = await video_classification_waiter.get_state(event.frigate_event)
        media_pending = pipeline_state is not None and pipeline_state.get("status") not in {
            "completed",
            "failed",
            "skipped",
        }
        if det is None or det.video_classification_status not in {"completed", "failed"} or media_pending:
            await video_classification_waiter.wait_for_final_status(event.frigate_event, timeout=timeout)
            det = await self._get_detection(event.frigate_event)

        if det is None or getattr(det, "is_hidden", False):
            return
        if det.held_for_review and not settings.classification.notify_on_held_species:
            await self._record_held_back(event, det.category_name)
            return
        label = str(
            getattr(det, "category_name", None) or getattr(det, "scientific_name", None) or classification["label"]
        )
        score = float(getattr(det, "score", classification["score"]) or 0.0)
        audio_confirmed = bool(getattr(det, "audio_confirmed", False))
        audio_species = getattr(det, "audio_species", None)
        if should_hide_species_label(label) or is_blocked_species(
            blocked_labels=settings.classification.blocked_labels,
            blocked_species=settings.classification.blocked_species,
            label=label,
            scientific_name=getattr(det, "scientific_name", None),
            common_name=getattr(det, "common_name", None),
            taxa_id=getattr(det, "taxa_id", None),
            extra_labels=[getattr(det, "display_name", None)],
        ):
            return
        # Dedicated video columns are evidence, including rejected refinements.
        # Only the saved identity and its current audio confirmation may be sent.
        if score >= settings.classification.threshold or audio_confirmed:
            sent = await self._send_notification(
                event,
                label=label,
                score=score,
                audio_confirmed=audio_confirmed,
                audio_species=audio_species,
                snapshot_data=None,
                needs_review=bool(det.held_for_review),
            )
            if sent:
                await self._mark_notified(event.frigate_event)
        else:
            log.info(
                "Notification skipped: video/snapshot not confirmed",
                event_id=event.frigate_event,
                label=label,
                score=score,
            )

    async def handle_notifications(
        self,
        event: Any,
        classification: Dict[str, Any],
        snapshot_data: Optional[bytes],
        changed: bool,
        was_inserted: bool,
    ) -> None:
        event_type = (event.type or "new").lower()
        detection = await self._get_detection(event.frigate_event)
        already_notified = bool(detection and detection.notified_at)

        notify_mode = (settings.notifications.mode or "standard").lower()
        should_notify, _was_updated = self._should_notify(
            event_type=event_type,
            notify_mode=notify_mode,
            changed=changed,
            was_inserted=was_inserted,
            already_notified=already_notified,
        )

        email_only_on_end = (
            notify_mode != "silent"
            and settings.notifications.email.enabled
            and settings.notifications.email.only_on_end
            and event_type == "end"
            and detection is not None
        )

        if should_notify:
            delay_until_video = settings.notifications.delay_until_video
            if notify_mode == "final":
                delay_until_video = settings.classification.auto_video_classification

            if delay_until_video and settings.classification.auto_video_classification:
                from app.services.capture_diagnostics_service import capture_diagnostics_service

                await capture_diagnostics_service.record_step(
                    "bird",
                    event.frigate_event,
                    stage="notification",
                    status="info",
                    title="Notification deferred until video analysis",
                    summary=f"Mode {notify_mode}; waiting for video classification",
                    data={"mode": notify_mode, "delay_until_video": True},
                )
                create_background_task(
                    self._notify_after_video(
                        event,
                        classification,
                        audio_confirmed=classification["audio_confirmed"],
                        audio_species=classification["audio_species"],
                    ),
                    name=f"notify_after_video:{event.frigate_event}",
                )
            elif (reading := await self._alert_reading(detection, classification)) is None:
                await self._record_held_back(event, classification["label"])
            else:
                classification, needs_review = reading
                snapshot_confirmed = (
                    classification["score"] >= settings.classification.threshold or classification["audio_confirmed"]
                )
                if snapshot_confirmed:
                    await self._send_and_mark_notified(event, classification, snapshot_data, needs_review=needs_review)
                else:
                    log.info(
                        "Notification skipped: snapshot not confirmed",
                        event_id=event.frigate_event,
                        label=classification["label"],
                        score=classification["score"],
                    )
                    from app.services.capture_diagnostics_service import capture_diagnostics_service

                    await capture_diagnostics_service.record_step(
                        "bird",
                        event.frigate_event,
                        stage="notification",
                        status="skipped",
                        title="Notification skipped",
                        summary="Snapshot below threshold and not audio-confirmed",
                        data={
                            "label": classification["label"],
                            "score": classification["score"],
                            "threshold": settings.classification.threshold,
                            "audio_confirmed": bool(classification.get("audio_confirmed")),
                        },
                    )
        elif email_only_on_end:
            reading = await self._alert_reading(detection, classification)
            if reading is None:
                await self._record_held_back(event, classification["label"])
                return
            classification, needs_review = reading
            snapshot_confirmed = (
                classification["score"] >= settings.classification.threshold or classification["audio_confirmed"]
            )
            if snapshot_confirmed:
                await self._send_and_mark_notified(
                    event, classification, snapshot_data, channels=["email"], needs_review=needs_review
                )
            else:
                log.info(
                    "Email notification skipped: snapshot not confirmed",
                    event_id=event.frigate_event,
                    label=classification["label"],
                    score=classification["score"],
                )
