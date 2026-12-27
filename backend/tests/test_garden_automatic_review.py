"""Automatic presence checks reject evidence, never override an owner's review."""

import hashlib
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from app.config import settings
from app.database import close_db, get_db, init_db
from app.models.garden_motion import MotionSource
from app.repositories.garden_repository import GardenRepository
from app.utils.api_datetime import utc_naive_now


def test_complete_presence_mass_distinguishes_empty_from_unresolved_and_other_animals():
    from app.services.garden_visitors import Taxon, animal_presence_prediction

    outputs = [
        Taxon("bird", "bird", ("aves", "", "", "", "")),
        Taxon("animal", "animal", ("", "", "", "", "")),
        Taxon("reptile", "", ("reptilia", "", "", "", "")),
        Taxon("human", "human", ("mammalia", "primates", "hominidae", "homo", "sapiens")),
        Taxon("blank", "blank", ("", "", "", "", "")),
        Taxon("vehicle", "vehicle", ("", "", "", "", "")),
        Taxon("unknown", "", ("", "", "", "", "")),
    ]
    for index, expected in [
        (0, "bird"),
        (1, "animal"),
        (2, "animal"),
        (3, "human_rejected"),
        (4, "non_animal"),
        (5, "non_animal"),
        (6, "uncertain"),
    ]:
        scores = [0.0] * len(outputs)
        scores[index] = 1.0
        result = animal_presence_prediction(scores, outputs, expected_width=len(outputs))
        assert result.outcome == expected
        assert sum(result.mass.values()) == pytest.approx(1)
    result = animal_presence_prediction([0.18, 0, 0, 0.01, 0.75, 0.05, 0.01], outputs, expected_width=7)
    assert result.outcome == "non_animal"
    assert result.mass["non_animal"] == pytest.approx(0.8)
    assert animal_presence_prediction([0.2, 0, 0, 0, 0.79, 0, 0.01], outputs, expected_width=7).outcome == "uncertain"
    with pytest.raises(ValueError):
        animal_presence_prediction([float("nan")] * 7, outputs, expected_width=7)


def set_clear(monkeypatch, module, rule):
    """Which cameras Frigate reports clear, for both the cycle's selection and a running check's watch."""
    service = module.garden_motion_service
    monkeypatch.setattr(service, "_camera_clear", AsyncMock(side_effect=rule))
    monkeypatch.setattr(
        service, "clear_cameras", AsyncMock(side_effect=lambda cameras: {c for c in cameras if rule(c)})
    )


@pytest_asyncio.fixture
async def context(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.services import garden_automatic_review as module
    from app.services.garden_identification import GardenIdentificationService

    monkeypatch.setattr(settings.system, "beta_garden_animals", True)
    monkeypatch.setattr(settings.frigate, "garden_cameras", ["patio"])
    await init_db()
    async with get_db() as db:
        await db.execute("DELETE FROM garden_captures")
        await db.commit()
        start = time.time() - 60
        source = MotionSource(
            camera="patio",
            clip_start=start,
            clip_end=start + 10,
            frame_index=1,
            frame_offset=1,
            clip_sha256="a" * 64,
            image_sha256=hashlib.sha256(b"photo").hexdigest(),
            detector_sha256="b" * 64,
            detector_score=0.9,
            box_xywh=(0.1, 0.1, 0.2, 0.2),
        )
        capture_id = await GardenRepository(db).capture_motion(source, b"photo")
    identification = GardenIdentificationService()
    identification.models = tmp_path
    for variant in ["4.0.3a", "4.0.3b"]:
        identification.model_path(variant).write_bytes(b"model")
    bundle = {
        "model_sha256": {v: hashlib.sha256(b"model").hexdigest() for v in ["4.0.3a", "4.0.3b"]},
        "package_sha256": "c" * 64,
    }
    monkeypatch.setattr(identification.catalog, "load", lambda: bundle)
    monkeypatch.setattr(module, "garden_identification_service", identification)
    monkeypatch.setattr(module, "garden_inference_pressure", lambda: {"live": {}, "background": {}})
    set_clear(monkeypatch, module, lambda camera: True)
    native = AsyncMock(
        return_value={
            "assessment": {
                "mass": {"bird": 0, "animal": 0.01, "non_animal": 0.98, "human": 0.001, "other": 0.009},
                "human_winner": False,
            },
            "devices": ["CPUExecutionProvider"],
            "frame_size": [640, 480],
            "package_sha256": bundle["package_sha256"],
        }
    )
    monkeypatch.setattr(identification, "_run_photo_worker", native)
    service = module.GardenAutomaticReviewService()
    yield SimpleNamespace(
        service=service,
        module=module,
        identification=identification,
        native=native,
        capture_id=capture_id,
        source=source,
    )
    assert not identification.busy
    await close_db()


async def capture(capture_id):
    async with get_db() as db:
        return await GardenRepository(db).get(capture_id)


@pytest.mark.asyncio
async def test_pending_detector_crop_is_checked_without_an_owner_click_and_rejection_is_restorable(context):
    c = context
    async with get_db() as db:
        before = await (await db.execute("SELECT COUNT(*) FROM detections")).fetchone()
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed"
    assert result.automatic_check.outcome == "non_animal"
    assert result.automatic_check.image_sha256 == c.source.image_sha256
    assert result.automatic_check.box_xywh == c.source.box_xywh
    assert result.identification is None
    assert c.native.call_args.args[1]["provider"] == "cpu"
    assert c.native.call_args.args[1]["box"] == list(c.source.box_xywh)
    async with get_db() as db:
        repo = GardenRepository(db)
        assert await repo.motion_photo(c.capture_id) == b"photo"
        await repo.review(c.capture_id, "pending")
        assert await (await db.execute("SELECT COUNT(*) FROM detections")).fetchone() == before
    await c.service.process_once()
    assert (await capture(c.capture_id)).status == "pending"
    assert (await capture(c.capture_id)).automation_overridden
    assert c.native.await_count == 1


@pytest.mark.asyncio
async def test_completed_idle_cpu_recovery_does_not_starve_automatic_garden_checks(context, monkeypatch):
    c = context
    runtime = {"active_provider": "intel_cpu", "model_id": "bird-model", "model_sha256": "a" * 64}
    pool = {
        "last_exit_reason": "native_runtime_quarantined",
        "last_runtime_recovery": {"status": "recovered"},
        "native_cpu_recovery": {
            "status": "degraded",
            "reason": "native_crash_same_model_cpu",
            "recovered": True,
            "model_id": "bird-model",
            "runtime": runtime,
        },
    }
    pressure = {"live": {}, "background": {}, "native_work_pending": False, "worker_pools": {"live": pool}}
    monkeypatch.setattr(c.module, "garden_inference_pressure", lambda: pressure)
    await c.service.process_once()
    assert (await capture(c.capture_id)).status == "dismissed"
    c.native.assert_awaited_once()
    assert pool["last_exit_reason"] == "native_runtime_quarantined"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mass",
    [
        {"bird": 0, "animal": 0.98, "non_animal": 0.01, "human": 0.001, "other": 0.009},
        {"bird": 0, "animal": 0.4, "non_animal": 0.4, "human": 0.001, "other": 0.199},
        {"bird": 0, "animal": 0, "non_animal": 0, "human": 0, "other": 1},
    ],
)
async def test_animals_and_uncertain_checks_remain_pending_without_species_confirmation(context, monkeypatch, mass):
    c = context
    # Naming is covered with the real catalogue below; this keeps presence-only behaviour pinned.
    monkeypatch.setattr(settings.frigate, "garden_automatic_naming", False)
    c.native.return_value["assessment"]["mass"] = mass
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "pending" and result.identification is None
    assert result.automatic_check.outcome in {"animal", "uncertain"}
    await c.service.process_once()
    assert c.native.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["confirmed", "dismissed", "restore_cycle", "person", "camera", "beta", "bird"])
async def test_late_native_result_cannot_overwrite_owner_privacy_or_priority_changes(context, monkeypatch, change):
    c = context
    original = c.native.return_value

    async def native(*args):
        async with get_db() as db:
            repo = GardenRepository(db)
            if change in {"confirmed", "dismissed"}:
                await repo.review(c.capture_id, change)
            elif change == "restore_cycle":
                await repo.review(c.capture_id, "dismissed")
                await repo.review(c.capture_id, "pending")
            elif change == "person":
                await repo.block_capture(c.capture_id)
        if change == "camera":
            monkeypatch.setattr(settings.frigate, "garden_cameras", [])
        if change == "beta":
            monkeypatch.setattr(settings.system, "beta_garden_animals", False)
        if change == "bird":
            monkeypatch.setattr(
                c.module, "garden_inference_pressure", lambda: {"live": {"queued": 1}, "background": {}}
            )
        return original

    c.native.side_effect = native
    await c.service.process_once()
    result = await capture(c.capture_id)
    if change == "person":
        assert result is None
    else:
        assert result.status == (change if change in {"confirmed", "dismissed"} else "pending")
        assert result.automatic_check is None


@pytest.mark.asyncio
async def test_native_failure_stays_visible_and_does_not_spin_or_reject(context):
    c = context
    c.native.side_effect = TimeoutError("private path must not be persisted")
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "pending" and result.automatic_check.outcome == "unavailable"
    assert "private path" not in result.automatic_check.model_dump_json()
    await c.service.process_once()
    assert c.native.await_count == 1


@pytest.mark.asyncio
async def test_speciesnet_human_evidence_removes_media_instead_of_retaining_a_rejected_photo(context):
    c = context
    c.native.return_value["assessment"]["mass"] = {
        "bird": 0,
        "animal": 0.88,
        "non_animal": 0.01,
        "human": 0.1,
        "other": 0.01,
    }
    await c.service.process_once()
    assert await capture(c.capture_id) is None
    async with get_db() as db:
        assert await GardenRepository(db).motion_photo(c.capture_id) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["beta", "camera", "bird", "camera_pressure", "busy", "quarantine"])
async def test_automatic_checks_do_not_start_when_garden_or_hardware_is_unavailable(context, monkeypatch, reason):
    c = context
    if reason == "beta":
        monkeypatch.setattr(settings.system, "beta_garden_animals", False)
    if reason == "camera":
        monkeypatch.setattr(settings.frigate, "garden_cameras", [])
    if reason == "bird":
        monkeypatch.setattr(c.module, "garden_inference_pressure", lambda: None)
    if reason == "camera_pressure":
        set_clear(monkeypatch, c.module, lambda camera: False)
    if reason == "busy":
        c.identification.busy = True
    if reason == "quarantine":
        c.identification.error = "Worker cleanup failed"
    await c.service.process_once()
    c.native.assert_not_awaited()
    c.identification.busy = False
    assert (await capture(c.capture_id)).status == "pending"


@pytest.mark.asyncio
async def test_bird_only_capture_is_dismissed_without_becoming_a_bird_detection(context):
    c = context
    c.native.return_value["assessment"]["mass"] = {
        "bird": 0.98,
        "animal": 0.01,
        "human": 0.001,
        "non_animal": 0.009,
        "other": 0,
    }
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed" and result.automatic_check.outcome == "bird"
    assert result.reviewed_at is None


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["probabilities", "nonfinite", "provider", "mapping", "human_flag", "image_changed"])
async def test_invalid_or_changed_native_evidence_never_rejects_a_photo(context, monkeypatch, fault):
    c = context
    if fault == "probabilities":
        c.native.return_value["assessment"]["mass"]["other"] = 0.5
    if fault == "nonfinite":
        c.native.return_value["assessment"]["mass"]["animal"] = float("nan")
    if fault == "provider":
        c.native.return_value["devices"] = ["CUDAExecutionProvider"]
    if fault == "mapping":
        c.native.return_value["package_sha256"] = "d" * 64
    if fault == "human_flag":
        c.native.return_value["assessment"]["human_winner"] = "false"
    if fault == "image_changed":
        monkeypatch.setattr(c.module.garden_capture_service, "snapshot", AsyncMock(side_effect=[b"photo", b"changed"]))
    await c.service.process_once()
    assert (await capture(c.capture_id)).status == "pending"


@pytest.mark.asyncio
async def test_the_slot_is_released_only_after_the_worker_settles_with_what_is_due_next(context, monkeypatch):
    c = context
    async with get_db() as db:
        later = c.source.model_copy(
            update={"clip_start": c.source.clip_start + 20, "clip_end": c.source.clip_end + 20, "clip_sha256": "d" * 64}
        )
        second = await GardenRepository(db).capture_motion(later, b"photo")
    settled = []

    async def settle(next_check_due):
        settled.append((c.identification.busy, await next_check_due()))

    monkeypatch.setattr(c.identification, "settle_worker", settle)
    await c.service.process_once()
    # The first check settles while it still holds the slot, knowing the second is due.
    assert settled[0] == (True, True)
    assert (await capture(c.capture_id)).automatic_check is not None
    settled.clear()
    await c.service.process_once()
    assert settled[0] == (True, False)
    assert (await capture(second)).automatic_check is not None
    settled.clear()
    # With nothing due, a cycle that runs no check still leaves no accelerator loaded.
    await c.service.process_once()
    assert settled == [(False, False)]


@pytest.mark.asyncio
async def test_two_concurrent_cycles_share_the_single_garden_admission_slot(context):
    import asyncio

    c = context
    entered, resume = asyncio.Event(), asyncio.Event()
    response = c.native.return_value

    async def native(*args):
        entered.set()
        await resume.wait()
        return response

    c.native.side_effect = native
    task = asyncio.create_task(c.service.process_once())
    try:
        await entered.wait()
        await c.service.process_once()
        assert c.native.await_count == 1
    finally:
        resume.set()
        await task


@pytest.mark.asyncio
async def test_unavailable_checks_retry_after_cooldown_even_after_service_restart(context):
    from datetime import timedelta
    from app.utils.api_datetime import utc_naive_now

    c = context
    c.native.side_effect = ValueError("model unavailable")
    await c.service.process_once()
    async with get_db() as db:
        await db.execute(
            "UPDATE garden_automatic_checks SET result_json=json_set(result_json,'$.checked_at',?)",
            ((utc_naive_now() - timedelta(minutes=6)).isoformat(),),
        )
        await db.commit()
    c.native.side_effect = None
    await c.module.GardenAutomaticReviewService().process_once()
    assert (await capture(c.capture_id)).status == "dismissed"
    assert c.native.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("box", [[0.1, 0.2, 0.3, 0.4], None, [0.9, 0.9, 0.5, 0.5]])
async def test_frigate_event_uses_exact_snapshot_box_and_never_falls_back_to_whole_image(context, monkeypatch, box):
    from app.utils.api_datetime import utc_naive_now

    c = context
    async with get_db() as db:
        repo = GardenRepository(db)
        await repo.block_capture(c.capture_id)
        await repo.capture("automatic-cat", "patio", "cat", utc_naive_now().isoformat(), True)
        original = (await repo.list("pending", 10, 0))[0]
    monkeypatch.setattr(
        c.module.frigate_client,
        "get_event",
        AsyncMock(return_value={"camera": "patio", "label": "cat", "data": {"box": box}}),
    )
    monkeypatch.setattr(c.module.frigate_client, "get_snapshot", AsyncMock(return_value=b"photo"))
    await c.service.process_once()
    result = await capture(original.id)
    if box == [0.1, 0.2, 0.3, 0.4]:
        assert result.status == "dismissed"
        assert c.native.call_args.args[1]["box"] == box
        assert c.native.call_args.args[1]["variant"] == "4.0.3a"
    else:
        assert result.status == "pending" and result.automatic_check.outcome == "unavailable"
        c.native.assert_not_awaited()


@pytest.mark.asyncio
async def test_owner_confirmed_or_batch_restored_capture_is_never_selected(context):
    c = context
    async with get_db() as db:
        repo = GardenRepository(db)
        await repo.review_batch([c.capture_id], "dismiss")
        await repo.review_batch([c.capture_id], "restore")
    await c.service.process_once()
    c.native.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["person", "box"])
async def test_late_frigate_metadata_change_cannot_publish_an_old_crop_result(context, monkeypatch, changed):
    from app.utils.api_datetime import utc_naive_now

    c = context
    async with get_db() as db:
        repo = GardenRepository(db)
        await repo.block_capture(c.capture_id)
        await repo.capture("changing-cat", "patio", "cat", utc_naive_now().isoformat(), True)
        original = (await repo.list("pending", 10, 0))[0]
    metadata = {"camera": "patio", "label": "cat", "data": {"box": [0.1, 0.2, 0.3, 0.4]}}
    monkeypatch.setattr(c.module.frigate_client, "get_event", AsyncMock(side_effect=lambda _: metadata))
    monkeypatch.setattr(c.module.frigate_client, "get_snapshot", AsyncMock(return_value=b"photo"))
    native_result = c.native.return_value

    async def native(*args):
        if changed == "person":
            metadata["label"] = "person"
        else:
            metadata["data"]["box"] = [0.5, 0.5, 0.2, 0.2]
        return native_result

    c.native.side_effect = native
    await c.service.process_once()
    result = await capture(original.id)
    if changed == "person":
        assert result is None
    else:
        assert result.status == "pending" and result.automatic_check is None


@pytest.mark.asyncio
async def test_automatic_result_is_visible_only_in_private_garden_api(context, monkeypatch):
    import httpx
    from app.main import app

    c = context
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    await c.service.process_once()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/garden", params={"status": "dismissed"})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        item = response.json()["items"][0]
        assert item["automatic_check"]["outcome"] == "non_animal" and item["snapshot_url"]
        monkeypatch.setattr(settings.public_access, "enabled", True)
        monkeypatch.setattr(settings.auth, "enabled", True)
        assert (await client.get("/api/garden", params={"status": "dismissed"})).status_code in {401, 403}


DOMESTIC_CAT = 1806
UNCERTAIN_MASS = {"bird": 0.05, "animal": 0.6, "human": 0.0, "non_animal": 0.3, "other": 0.05}
JUNGLE_CAT = 893
HUMAN = 916


@pytest_asyncio.fixture
async def naming(context, monkeypatch):
    """The automatic check names a confident animal from the same crop pass, with the real catalogue."""
    import json

    from app.repositories.garden_catalog import read_shipped_package

    raw, checksum = read_shipped_package()
    bundle = json.loads(raw)
    bundle.update(
        package_sha256=checksum,
        model_sha256={v: hashlib.sha256(b"model").hexdigest() for v in ["4.0.3a", "4.0.3b"]},
        bindings={t["id"]: i + 1 for i, t in enumerate(bundle["outputs"])},
    )
    monkeypatch.setattr(context.identification.catalog, "load", lambda: bundle)
    monkeypatch.setattr(settings.location, "country", "GB")
    monkeypatch.setattr(settings.frigate, "garden_automatic_naming", True)
    monkeypatch.setattr(settings.frigate, "garden_naming_threshold", 0.8)
    context.native.return_value = {
        "assessment": {
            "mass": {"bird": 0.0, "animal": 0.97, "non_animal": 0.01, "human": 0.001, "other": 0.019},
            "human_winner": False,
        },
        "predictions": [[DOMESTIC_CAT, 0.93], [JUNGLE_CAT, 0.02], [1, 0.01], [2, 0.01], [3, 0.005]],
        "devices": ["CPUExecutionProvider"],
        "frame_size": [640, 480],
        "package_sha256": checksum,
    }
    context.bundle = bundle
    return context


@pytest.mark.asyncio
async def test_confident_animal_is_confirmed_and_named_automatically_from_the_same_crop(naming):
    c = naming
    async with get_db() as db:
        birds_before = await (await db.execute("SELECT COUNT(*) FROM detections")).fetchone()
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "confirmed"
    assert result.reviewed_at is None and not result.automation_overridden
    assert result.automatic_check.outcome == "animal"
    named = result.identification
    assert named.automatic and named.review == "accepted" and named.outcome == "suggestion"
    assert named.name == "domestic cat" and named.species_id == DOMESTIC_CAT + 1
    assert named.score == pytest.approx(0.93) and named.country == "GBR"
    assert named.input_kind == "tracked_crop" and named.box_xywh == c.source.box_xywh
    assert named.image_sha256 == c.source.image_sha256 and named.variant == "4.0.3a"
    # One native pass: naming reuses the presence check's output.
    assert c.native.await_count == 1
    async with get_db() as db:
        assert await (await db.execute("SELECT COUNT(*) FROM detections")).fetchone() == birds_before


@pytest.mark.asyncio
async def test_named_visit_keeps_real_crops_after_restart_and_photo_expiry_while_owner_dismissal_wins(naming):
    from io import BytesIO

    from PIL import Image

    from app.repositories.garden_visit_repository import GardenVisitRepository

    c = naming
    output = BytesIO()
    Image.new("RGB", (640, 480), "green").save(output, format="JPEG")
    image = output.getvalue()
    identities = []
    async with get_db() as db:
        repo = GardenRepository(db)
        await repo.block_capture(c.capture_id)
        birds_before = await (await db.execute("SELECT COUNT(*) FROM detections")).fetchone()
        for offset in [20, 40]:
            source = c.source.model_copy(
                update={
                    "clip_start": c.source.clip_start + offset,
                    "clip_end": c.source.clip_end + offset,
                    "image_sha256": hashlib.sha256(image).hexdigest(),
                }
            )
            identities.append(await repo.capture_motion(source, image))
    for _ in identities:
        await c.service.process_once()
    async with get_db() as db:
        repo = GardenVisitRepository(db)
        for identity in identities:
            named = await repo.get(identity)
            assert named.status == "confirmed" and named.identification.name == "domestic cat"
            assert named.crop.source_sha256 == named.identification.image_sha256
            assert named.crop.box_xywh == named.identification.box_xywh
            assert await repo.crop_photo(identity)
        visits, total, count = await repo.visits(
            start=None, end=None, camera="patio", status="confirmed", newest_first=True, limit=20, offset=0
        )
        assert total == 1 and count == 2
        visit_id = visits[0]["id"]
    await close_db()
    await init_db()
    await c.module.GardenAutomaticReviewService().process_once()
    assert c.native.await_count == 2
    async with get_db() as db:
        repo = GardenVisitRepository(db)
        await db.execute("UPDATE garden_motion_sources SET expires_at='2000-01-01'")
        await db.commit()
        await repo.expire_motion_photos()
        members, count = await repo.visit_captures(
            visit_id, start=None, end=None, camera="patio", status="confirmed", limit=20, offset=0
        )
        assert count == 2 and {member.id for member in members} == set(identities)
        for member in members:
            assert not member.has_snapshot and member.crop is not None
            assert await repo.crop_photo(member.id)
        await repo.review(identities[0], "dismissed")
    await c.module.GardenAutomaticReviewService().process_once()
    assert c.native.await_count == 2
    async with get_db() as db:
        repo = GardenRepository(db)
        assert (await repo.get(identities[0])).automation_overridden
        assert await repo.crop_photo(identities[0]) is None
        assert await repo.crop_photo(identities[1])
        assert await (await db.execute("SELECT COUNT(*) FROM detections")).fetchone() == birds_before


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["naming_off", "no_country", "unbound"])
async def test_animal_stays_in_review_when_it_cannot_be_named_honestly(naming, monkeypatch, reason):
    c = naming
    if reason == "naming_off":
        monkeypatch.setattr(settings.frigate, "garden_automatic_naming", False)
    elif reason == "no_country":
        monkeypatch.setattr(settings.location, "country", None)
    else:
        c.bundle["bindings"][c.bundle["outputs"][DOMESTIC_CAT]["id"]] = None
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "pending"
    assert result.identification is None
    assert result.automatic_check.outcome == "animal"


@pytest.mark.asyncio
@pytest.mark.parametrize("bound", [True, False])
async def test_animal_whose_species_score_is_below_the_threshold_is_soft_dismissed(naming, bound):
    c = naming
    c.native.return_value["predictions"][0][1] = 0.12
    if not bound:
        c.bundle["bindings"][c.bundle["outputs"][DOMESTIC_CAT]["id"]] = None
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed"
    assert not result.automation_overridden
    assert result.identification is None
    assert result.automatic_check.outcome == "animal"
    assert result.automatic_check.decision_reason == "below_threshold"
    assert result.automatic_check.naming_score == pytest.approx(0.12)
    assert "Dismissed" in c.identification.automatic_message
    async with get_db() as db:
        await GardenRepository(db).review(c.capture_id, "pending")
    await c.service.process_once()
    assert (await capture(c.capture_id)).status == "pending"
    assert c.native.await_count == 1


@pytest.mark.asyncio
async def test_animals_left_waiting_by_the_earlier_policy_are_dismissed_unless_the_owner_restored_them(naming):
    c = naming
    c.native.return_value["predictions"][0][1] = 0.18
    await c.service.process_once()
    # Reproduce what the earlier policy saved: a present animal with an unbound low score, still pending.
    async with get_db() as db:
        await db.execute("UPDATE garden_captures SET status='pending' WHERE id=?", (c.capture_id,))
        await db.execute(
            """UPDATE garden_automatic_checks
               SET result_json=json_set(result_json,'$.decision_reason','identity_unavailable') WHERE capture_id=?""",
            (c.capture_id,),
        )
        await db.commit()
    assert await c.service.dismiss_settled_low_scores() == 1
    assert (await capture(c.capture_id)).status == "dismissed"
    assert await c.service.dismiss_settled_low_scores() == 0
    async with get_db() as db:
        await GardenRepository(db).review(c.capture_id, "pending")
    assert await c.service.dismiss_settled_low_scores() == 0
    restored = await capture(c.capture_id)
    assert restored.status == "pending" and restored.automation_overridden
    assert c.native.await_count == 1


@pytest.mark.asyncio
async def test_an_unreadable_saved_check_is_skipped_without_stopping_the_startup_pass(naming):
    c = naming
    c.native.return_value["predictions"][0][1] = 0.12
    await c.service.process_once()
    async with get_db() as db:
        await db.execute("UPDATE garden_captures SET status='pending' WHERE id=?", (c.capture_id,))
        await db.execute(
            "UPDATE garden_automatic_checks SET result_json=json_set(result_json,'$.outcome','gone') WHERE capture_id=?",
            (c.capture_id,),
        )
        await db.commit()
    assert await c.service.dismiss_settled_low_scores() == 0
    async with get_db() as db:
        row = await (await db.execute("SELECT status FROM garden_captures WHERE id=?", (c.capture_id,))).fetchone()
    assert row[0] == "pending"


@pytest.mark.asyncio
async def test_a_species_outside_the_country_is_named_by_its_plausible_group(naming):
    c = naming
    c.native.return_value["predictions"] = [[JUNGLE_CAT, 0.9], [DOMESTIC_CAT, 0.05], [1, 0.01], [2, 0.01], [3, 0.005]]
    await c.service.process_once()
    named = (await capture(c.capture_id)).identification
    assert named.automatic and named.geofenced
    # Jungle cat is not plausible in Great Britain; only its own ancestry may stand in.
    assert named.name == "cat family" and named.rank != "species"


@pytest.mark.asyncio
async def test_person_evidence_in_the_naming_output_removes_the_capture(naming):
    c = naming
    c.native.return_value["predictions"] = [[DOMESTIC_CAT, 0.85], [HUMAN, 0.12], [1, 0.01], [2, 0.01], [3, 0.005]]
    await c.service.process_once()
    assert await capture(c.capture_id) is None
    async with get_db() as db:
        assert await GardenRepository(db).motion_photo(c.capture_id) is None
        assert await (await db.execute("SELECT COUNT(*) FROM garden_identifications")).fetchone() == (0,)


@pytest.mark.asyncio
async def test_owner_review_during_naming_wins_and_later_dismissal_sticks(naming, monkeypatch):
    c = naming
    original = c.native.side_effect

    async def owner_dismisses_mid_check(*args):
        async with get_db() as db:
            await GardenRepository(db).review(c.capture_id, "dismissed")
        return c.native.return_value

    c.native.side_effect = owner_dismisses_mid_check
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed" and result.identification is None
    c.native.side_effect = original


@pytest.mark.asyncio
async def test_dismissing_an_automatically_named_capture_is_final(naming):
    c = naming
    await c.service.process_once()
    async with get_db() as db:
        await GardenRepository(db).review(c.capture_id, "dismissed")
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed" and result.automation_overridden
    assert result.identification.review == "dismissed"
    assert c.native.await_count == 1


@pytest.mark.asyncio
async def test_malformed_naming_output_never_confirms_or_names(naming):
    c = naming
    c.native.return_value["predictions"] = [[DOMESTIC_CAT, 0.93]]
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "pending" and result.identification is None
    assert result.automatic_check.outcome == "unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider,devices",
    [("intel_npu", ["NPU"]), ("intel_gpu", ["GPU.0"]), ("cuda", ["CUDAExecutionProvider", "CPUExecutionProvider"])],
)
async def test_automatic_review_persists_the_qualified_execution_device(context, monkeypatch, provider, devices):
    c = context
    native = dict(c.native.return_value, devices=devices)
    runtime = AsyncMock()
    runtime.run.return_value = (native, provider)
    monkeypatch.setattr(c.service, "runtime", runtime, raising=False)
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.automatic_check.devices == devices
    assert result.status == "dismissed"
    runtime.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_automatic_check_explains_actual_cpu_fallback(context, monkeypatch):
    c = context
    runtime = AsyncMock()
    runtime.run.return_value = (dict(c.native.return_value), "cpu")
    monkeypatch.setattr(c.service, "runtime", runtime)
    monkeypatch.setattr(c.module, "candidate_providers", lambda: ("intel_npu", "cpu"), raising=False)
    await c.service.process_once()
    assert "CPU fallback" in c.identification.automatic_message


@pytest.mark.asyncio
async def test_low_confidence_uncertain_photo_is_soft_dismissed_with_score_and_device_evidence(naming):
    c = naming
    c.native.return_value["predictions"][0][1] = 0.79
    c.native.return_value["assessment"]["mass"] = UNCERTAIN_MASS
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed"
    assert not result.automation_overridden
    assert result.automatic_check.decision_reason == "below_threshold"
    assert result.automatic_check.naming_score == pytest.approx(0.79)
    assert result.automatic_check.naming_threshold == 0.8
    assert result.automatic_check.execution.provider == "cpu"
    async with get_db() as db:
        repo = GardenRepository(db)
        assert await repo.motion_photo(c.capture_id) == b"photo"
        await repo.review(c.capture_id, "pending")
    await c.service.process_once()
    assert (await capture(c.capture_id)).status == "pending"
    assert c.native.await_count == 1


@pytest.mark.asyncio
async def test_old_unreviewed_uncertain_checks_are_reconsidered_once(naming):
    c = naming
    c.native.return_value["predictions"][0][1] = 0.3
    c.native.return_value["assessment"]["mass"] = {
        "bird": 0.2,
        "animal": 0.4,
        "human": 0.0,
        "non_animal": 0.3,
        "other": 0.1,
    }
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed"
    assert result.automatic_check.decision_reason == "below_threshold"
    # Reproduce an old successful pending assessment, before the automatic policy existed.
    async with get_db() as db:
        await db.execute("UPDATE garden_captures SET status='pending' WHERE id=?", (c.capture_id,))
        await db.execute(
            "UPDATE garden_automatic_checks SET result_json=json_remove(result_json,'$.policy_version') WHERE capture_id=?",
            (c.capture_id,),
        )
        await db.commit()
    await c.service.process_once()
    assert (await capture(c.capture_id)).status == "dismissed"
    await c.service.process_once()
    assert c.native.await_count == 2


@pytest.mark.asyncio
async def test_garden_status_reads_completed_execution_after_service_restart(naming):
    c = naming
    await c.service.process_once()
    status = await c.identification.status()
    assert status.last_execution.provider == "cpu"
    assert status.last_execution.model_id == "garden-speciesnet-4.0.3a"
    assert status.last_execution.checked_at.endswith("Z")
    # Legacy records still expose their actual devices without inventing a fallback.
    async with get_db() as db:
        await db.execute(
            "UPDATE garden_automatic_checks SET result_json=json_remove(result_json,'$.execution') WHERE capture_id=?",
            (c.capture_id,),
        )
        await db.commit()
    status = await c.identification.status()
    assert status.last_execution.devices == ["CPUExecutionProvider"]
    assert status.last_execution.fallback_reason is None


@pytest.mark.asyncio
async def test_owner_naming_threshold_is_not_overridden_by_the_coarse_presence_floor(naming, monkeypatch):
    c = naming
    monkeypatch.setattr(settings.frigate, "garden_naming_threshold", 0.7)
    c.native.return_value["assessment"]["mass"] = {
        "bird": 0.1,
        "animal": 0.75,
        "human": 0.0,
        "non_animal": 0.1,
        "other": 0.05,
    }
    c.native.return_value["predictions"][0][1] = 0.73
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "confirmed"
    assert result.identification.automatic
    assert result.identification.score == pytest.approx(0.73)


@pytest.mark.asyncio
async def test_setting_country_resumes_automatic_naming_without_manual_confirmation(naming, monkeypatch):
    c = naming
    monkeypatch.setattr(settings.location, "country", None)
    await c.service.process_once()
    assert (await capture(c.capture_id)).automatic_check.decision_reason == "location_required"
    monkeypatch.setattr(settings.location, "country", "GB")
    await c.service.process_once()
    assert (await capture(c.capture_id)).identification.automatic


@pytest.mark.asyncio
async def test_disabling_automatic_naming_during_inference_prevents_a_late_decision(naming, monkeypatch):
    c = naming

    async def changed(*args):
        monkeypatch.setattr(settings.frigate, "garden_automatic_naming", False)
        return c.native.return_value

    c.native.side_effect = changed
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "pending"
    assert result.automatic_check is None


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["named", "dismissed", "unavailable", "person", "stale"])
async def test_automatic_results_invalidate_owner_history_only_after_committed_change(naming, monkeypatch, outcome):
    from app.services.broadcaster import broadcaster

    c = naming
    if outcome == "dismissed":
        c.native.return_value["predictions"][0][1] = 0.6
        c.native.return_value["assessment"]["mass"] = UNCERTAIN_MASS
    elif outcome == "unavailable":
        c.native.side_effect = TimeoutError()
    elif outcome == "person":
        c.native.return_value["assessment"]["human_winner"] = True
    elif outcome == "stale":
        monkeypatch.setattr(GardenRepository, "save_automatic_naming", AsyncMock(return_value=False))
    delivered = []

    async def notify(message):
        saved = await capture(c.capture_id)
        delivered.append((message, saved.status if saved else None))

    monkeypatch.setattr(broadcaster, "broadcast", notify)
    await c.service.process_once()
    expected = {"named": "confirmed", "dismissed": "dismissed", "unavailable": "pending", "person": None}
    assert delivered == ([] if outcome == "stale" else [({"type": "garden_history_changed"}, expected[outcome])])


@pytest.mark.asyncio
@pytest.mark.parametrize("saved", [True, False])
async def test_only_successful_automatic_naming_schedules_private_notifications(naming, monkeypatch, saved):
    c = naming
    schedule = AsyncMock()
    monkeypatch.setattr(c.module.garden_notification_service, "schedule", schedule)
    if not saved:
        monkeypatch.setattr(GardenRepository, "save_automatic_naming", AsyncMock(return_value=False))
    await c.service.process_once()
    if saved:
        schedule.assert_awaited_once_with(c.capture_id)
    else:
        schedule.assert_not_awaited()


@pytest.mark.asyncio
async def test_automatic_naming_nine_minutes_after_the_sighting_sends_its_alert_with_the_photo(naming, monkeypatch):
    from datetime import timedelta

    from app.services import garden_notifications
    from app.utils.api_datetime import utc_naive_now

    c = naming
    # The live install names a median of 417 s (events) and 631 s (motion) after the sighting.
    observed = utc_naive_now() - timedelta(minutes=9)
    async with get_db() as db:
        await db.execute("UPDATE garden_captures SET observed_at=? WHERE id=?", (observed.isoformat(), c.capture_id))
        await db.commit()
    monkeypatch.setattr(settings.frigate, "garden_notifications_enabled", True)
    monkeypatch.setattr(settings.frigate, "garden_notifications_use_bird_channels", False)
    monkeypatch.setattr(settings.frigate, "garden_notification_channels", ["telegram"])
    monkeypatch.setattr(settings.frigate, "garden_notifications_include_photo", True)
    sender = AsyncMock(return_value=True)
    photo = AsyncMock(return_value=b"crop")
    service = garden_notifications.GardenNotificationService(sender=sender, photo_loader=photo)
    monkeypatch.setattr(c.module, "garden_notification_service", service)
    queued = []

    async def enqueue(key, job):
        queued.append((key, job))

    monkeypatch.setattr(garden_notifications.notification_dispatcher, "enqueue", enqueue)
    await c.service.process_once()
    assert [key for key, _ in queued] == ["garden:" + c.capture_id]
    await queued[0][1]()
    sender.assert_awaited_once()
    channel, sent, attachment = sender.call_args.args
    assert channel == "telegram" and sent.identification.name == "domestic cat" and attachment == b"crop"
    assert (await service.status_counts())["sent"] == 1


DOMESTIC_CHICKEN = 1682
RED_JUNGLEFOWL = 977
OWNER_BIRD_MASS = {"bird": 0.88, "animal": 0.12, "human": 0.0, "non_animal": 0.0, "other": 0.0}


def chicken_photo(c, top=DOMESTIC_CHICKEN, score=0.9, mass=OWNER_BIRD_MASS):
    c.native.return_value["assessment"]["mass"] = dict(mass)
    c.native.return_value["predictions"] = [[top, score], [DOMESTIC_CAT, 0.02], [1, 0.01], [2, 0.01], [3, 0.005]]


@pytest.mark.asyncio
@pytest.mark.parametrize("bird_cameras", [["patio", "feeder"], ["feeder"]])
async def test_a_declared_chicken_is_confirmed_and_named_on_any_garden_camera(naming, monkeypatch, bird_cameras):
    c = naming
    monkeypatch.setattr(settings.frigate, "camera", bird_cameras)
    monkeypatch.setattr(settings.frigate, "garden_domestic_birds", ["chicken"])
    chicken_photo(c, top=RED_JUNGLEFOWL)
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "confirmed" and result.automatic_check.outcome == "animal"
    # Named by the bird the owner keeps, with SpeciesNet's own label kept as evidence.
    assert result.domestic_route.domestic_bird == "chicken" and result.domestic_route.origin == "garden_check"
    assert result.domestic_route.source_label == "red junglefowl"
    assert result.identification.automatic and not result.identification.geofenced
    async with get_db() as db:
        await GardenRepository(db).review_identification(c.capture_id, "dismissed")
    assert (await capture(c.capture_id)).domestic_route is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("bird_cameras", "reason"), [([], "bird_camera"), (["feeder"], "wild_bird")])
async def test_an_undeclared_bird_is_dismissed_with_who_handles_it_and_a_chicken_suggestion(
    naming, monkeypatch, bird_cameras, reason
):
    c = naming
    monkeypatch.setattr(settings.frigate, "camera", bird_cameras)
    monkeypatch.setattr(settings.frigate, "garden_domestic_birds", [])
    chicken_photo(c)
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed" and result.automatic_check.outcome == "bird"
    assert result.automatic_check.decision_reason == reason
    assert result.automatic_check.domestic_candidate == "chicken"
    assert result.identification is None and result.domestic_route is None


@pytest.mark.asyncio
async def test_owner_uncertain_chicken_photo_follows_the_bird_route_reason(naming, monkeypatch):
    c = naming
    monkeypatch.setattr(settings.frigate, "camera", ["feeder"])
    monkeypatch.setattr(settings.frigate, "garden_domestic_birds", [])
    # The owner's dismissed greenhouse check: mostly bird, low species score.
    chicken_photo(c, score=0.2, mass={"bird": 0.65, "animal": 0.28, "human": 0.05, "non_animal": 0.01, "other": 0.01})
    await c.service.process_once()
    result = await capture(c.capture_id)
    assert result.status == "dismissed"
    assert (result.automatic_check.outcome, result.automatic_check.decision_reason) == ("uncertain", "wild_bird")


@pytest.mark.asyncio
async def test_declaring_a_bird_during_inference_prevents_a_stale_decision(naming, monkeypatch):
    c = naming
    monkeypatch.setattr(settings.frigate, "garden_domestic_birds", [])
    chicken_photo(c)
    original = c.native.side_effect

    async def declare(*args, **kwargs):
        settings.frigate.garden_domestic_birds = ["chicken"]
        return c.native.return_value

    c.native.side_effect = declare
    try:
        await c.service.process_once()
    finally:
        c.native.side_effect = original
    assert (await capture(c.capture_id)).status == "pending"


@pytest.mark.asyncio
async def test_a_due_check_is_announced_even_while_the_motion_scan_holds_the_slot(context):
    c = context
    c.identification.busy = True
    await c.service.process_once()
    assert c.identification.check_due
    assert c.native.await_count == 0
    c.identification.busy = False
    await c.service.process_once()
    assert (await capture(c.capture_id)).automatic_check is not None
    await c.service.process_once()
    assert not c.identification.check_due


@pytest.mark.asyncio
async def test_the_motion_scan_yields_the_slot_to_a_due_check(context, monkeypatch):
    from app.services import garden_motion

    monkeypatch.setattr(garden_motion, "garden_identification_service", c := context.identification)
    monkeypatch.setattr(garden_motion.garden_motion_service, "cameras", lambda: ["patio"])
    pressure = MagicMock()
    monkeypatch.setattr(garden_motion, "garden_inference_pressure", pressure)
    c.check_due = True
    await garden_motion.garden_motion_service.scan_once()
    # Checking candidates already found comes before scanning for more.
    assert not c.busy and pressure.call_count == 0


@pytest.mark.asyncio
async def test_a_camera_under_permanent_pressure_never_blocks_checks_or_scans_elsewhere(context, monkeypatch):
    c = context
    monkeypatch.setattr(settings.frigate, "garden_cameras", ["patio", "lawn"])
    async with get_db() as db:
        lawn = await GardenRepository(db).capture_motion(
            c.source.model_copy(
                update={
                    "camera": "lawn",
                    "clip_start": c.source.clip_start + 30,
                    "clip_end": c.source.clip_end + 30,
                    "image_sha256": hashlib.sha256(b"lawn").hexdigest(),
                }
            ),
            b"lawn",
        )
    clear = {"patio": False, "lawn": False}
    set_clear(monkeypatch, c.module, lambda camera: clear[camera])
    # Only the busy cameras have work: nothing can start, so scanning is not held up.
    await c.service.process_once()
    assert not c.identification.check_due and c.native.await_count == 0
    # The idle camera's newer capture is checked although the busy camera's is older.
    clear["lawn"] = True
    await c.service.process_once()
    assert c.native.await_count == 1
    assert (await capture(lawn)).automatic_check is not None
    assert (await capture(c.capture_id)).automatic_check is None
    await c.service.process_once()
    assert not c.identification.check_due


@pytest.mark.asyncio
async def test_candidates_are_held_only_while_their_cameras_checks_make_progress(context, monkeypatch):
    c = context
    hold = c.module.automatic_hold_cameras
    # Nothing is known yet after a start: nothing is held.
    assert hold() == ()
    set_clear(monkeypatch, c.module, lambda camera: False)
    await c.service.process_once()
    # A capture is due on a camera that never clears: no progress, so nothing is held for it.
    assert hold() == ()
    set_clear(monkeypatch, c.module, lambda camera: True)
    await c.service.process_once()
    assert hold() == ("patio",)
    assert hold(now=time.monotonic() + c.module.HOLD_PROGRESS_SECONDS + 1) == ()


async def motion_capture(c, offset, box, *, image=None):
    image = image or f"photo-{offset}".encode()
    source = c.source.model_copy(
        update={
            "clip_start": c.source.clip_start + offset,
            "clip_end": c.source.clip_end + offset,
            "image_sha256": hashlib.sha256(image).hexdigest(),
            "box_xywh": box,
        }
    )
    async with get_db() as db:
        return await GardenRepository(db).capture_motion(source, image)


async def mark_blank(capture_id, *, overridden=False):
    async with get_db() as db:
        await db.execute(
            "INSERT INTO garden_automatic_checks(capture_id,result_json) VALUES (?,json_object('outcome','non_animal','checked_at',?))",
            (capture_id, utc_naive_now().isoformat()),
        )
        await db.execute(
            "UPDATE garden_captures SET status=?, automation_overridden=? WHERE id=?",
            ("confirmed" if overridden else "dismissed", int(overridden), capture_id),
        )
        await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("owner_confirmed_the_spot", [False, True])
async def test_candidates_at_a_recent_blank_spot_are_checked_after_those_elsewhere(context, owner_confirmed_the_spot):
    c = context
    # c.capture_id is the oldest candidate, at the box (0.1, 0.1, 0.2, 0.2).
    blank = await motion_capture(c, -30, c.source.box_xywh)
    await mark_blank(blank, overridden=owner_confirmed_the_spot)
    elsewhere = await motion_capture(c, 20, (0.6, 0.6, 0.2, 0.2))
    await c.service.process_once()
    first = c.capture_id if owner_confirmed_the_spot else elsewhere
    later = elsewhere if owner_confirmed_the_spot else c.capture_id
    assert (await capture(first)).automatic_check is not None
    assert (await capture(later)).automatic_check is None
    # Deferred, never skipped: the next cycle checks it.
    await c.service.process_once()
    assert (await capture(later)).automatic_check is not None


@pytest.mark.asyncio
async def test_a_blank_spot_candidate_is_deferred_for_at_most_its_limit_under_sustained_arrivals(context):
    c = context
    limit = c.module.HOLD_PROGRESS_SECONDS
    blank = await motion_capture(c, -limit - 600, c.source.box_xywh)
    await mark_blank(blank)
    # Older than the limit, at a blank spot: no longer deferred, so it is the next check.
    overdue = await motion_capture(c, -limit - 300, c.source.box_xywh)
    for offset in [10, 20, 30]:
        await motion_capture(c, offset, (0.5 + offset / 100, 0.6, 0.1, 0.1))
    await c.service.process_once()
    assert (await capture(overdue)).automatic_check is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("source_kind", ["motion", "frigate"])
async def test_small_crop_animal_stays_pending_without_naming_or_recheck(naming, monkeypatch, source_kind):
    c = naming
    schedule = AsyncMock()
    monkeypatch.setattr(c.module.garden_notification_service, "schedule", schedule)
    small_box = (0.4, 0.3, 38 / 1280, 42 / 720)
    c.native.return_value["frame_size"] = [1280, 720]
    if source_kind == "motion":
        capture_id = await motion_capture(c, 50, small_box)
        async with get_db() as db:
            await GardenRepository(db).block_capture(c.capture_id)
    else:
        async with get_db() as db:
            repo = GardenRepository(db)
            await repo.block_capture(c.capture_id)
            await repo.capture("small-goat-frigate", "patio", "dog", utc_naive_now().isoformat(), True)
            capture_id = (await repo.list("pending", 10, 0))[0].id
        monkeypatch.setattr(
            c.module.frigate_client,
            "get_event",
            AsyncMock(return_value={"camera": "patio", "label": "dog", "data": {"box": list(small_box)}}),
        )
        monkeypatch.setattr(c.module.frigate_client, "get_snapshot", AsyncMock(return_value=b"photo"))
        monkeypatch.setattr(settings.frigate, "garden_labels", ["cat", "dog"])

    await c.service.process_once()
    result = await capture(capture_id)
    assert result.status == "pending"
    assert result.identification is None
    assert result.domestic_route is None
    assert result.automatic_check.outcome == "animal"
    assert result.automatic_check.decision_reason == "crop_too_small"
    assert result.automatic_check.policy_version == 2
    assert result.automatic_check.naming_score == pytest.approx(0.93)
    assert result.automatic_check.naming_threshold == 0.8
    assert result.automatic_check.box_xywh == pytest.approx(small_box)
    assert result.automatic_check.execution.provider == "cpu"
    assert c.native.await_count == 1
    assert c.native.call_args.args[1]["variant"] == "4.0.3a"
    schedule.assert_not_awaited()

    # Restart recovery neither dismisses nor re-runs a completed v2 small-crop check.
    assert await c.service.dismiss_settled_low_scores() == 0
    await c.module.GardenAutomaticReviewService().process_once()
    assert (await capture(capture_id)).status == "pending"
    assert c.native.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["geofenced_family", "declared_domestic_bird"])
async def test_small_crop_gates_geofenced_families_and_declared_domestic_birds(naming, monkeypatch, case):
    c = naming
    small_box = (0.4, 0.3, 34 / 1280, 44 / 720)
    capture_id = await motion_capture(c, 60, small_box)
    async with get_db() as db:
        await GardenRepository(db).block_capture(c.capture_id)
    c.native.return_value["frame_size"] = [1280, 720]
    if case == "geofenced_family":
        c.native.return_value["predictions"] = [
            [JUNGLE_CAT, 0.92],
            [DOMESTIC_CAT, 0.04],
            [1, 0.01],
            [2, 0.01],
            [3, 0.01],
        ]
    else:
        monkeypatch.setattr(settings.frigate, "garden_domestic_birds", ["chicken"])
        chicken_photo(c, top=RED_JUNGLEFOWL, score=0.92)

    await c.service.process_once()
    result = await capture(capture_id)
    assert result.status == "pending"
    assert result.identification is None
    assert result.domestic_route is None
    assert result.automatic_check.outcome == "animal"
    assert result.automatic_check.decision_reason == "crop_too_small"


@pytest.mark.asyncio
async def test_small_crop_still_dismisses_below_threshold_and_revokes_person(naming):
    c = naming
    small_box = (0.4, 0.3, 30 / 1280, 35 / 720)
    low_id = await motion_capture(c, 70, small_box, image=b"low-photo")
    person_id = await motion_capture(c, 80, small_box, image=b"person-photo")
    async with get_db() as db:
        await GardenRepository(db).block_capture(c.capture_id)
    c.native.return_value["frame_size"] = [1280, 720]

    # Low-score small crop still dismisses as below_threshold.
    c.native.return_value["predictions"][0][1] = 0.5
    await c.service.process_once()
    low_result = await capture(low_id)
    assert low_result.status == "dismissed"
    assert low_result.automatic_check.decision_reason == "below_threshold"

    # Person evidence on a small crop still revokes and removes media.
    c.native.return_value["predictions"] = [[DOMESTIC_CAT, 0.85], [HUMAN, 0.12], [1, 0.01], [2, 0.01], [3, 0.005]]
    await c.service.process_once()
    assert await capture(person_id) is None


@pytest.mark.asyncio
async def test_v1_pending_check_is_reconsidered_once_while_confirmed_dismissed_and_restored_stay_untouched(naming):
    from app.models.garden import GardenAutomaticCheck, GardenPresenceMass

    c = naming
    small_box = (0.4, 0.3, 36 / 1280, 40 / 720)
    v1_pending = await motion_capture(c, 90, small_box, image=b"v1-pending")
    confirmed_id = await motion_capture(c, 100, small_box, image=b"confirmed")
    dismissed_id = await motion_capture(c, 110, small_box, image=b"dismissed")
    restored_id = await motion_capture(c, 120, small_box, image=b"restored")
    v1_check = GardenAutomaticCheck(
        outcome="animal",
        checked_at=utc_naive_now().isoformat(),
        policy_version=1,
        decision_reason="identity_unavailable",
        naming_score=0.93,
        naming_threshold=0.8,
        image_sha256="a" * 64,
        variant="4.0.3a",
        model_sha256="b" * 64,
        package_sha256="c" * 64,
        mass=GardenPresenceMass(bird=0.0, animal=0.97, human=0.0, non_animal=0.02, other=0.01),
        box_xywh=small_box,
        devices=["CPUExecutionProvider"],
    ).model_dump_json()
    async with get_db() as db:
        repo = GardenRepository(db)
        await repo.block_capture(c.capture_id)
        for cid in (v1_pending, confirmed_id, dismissed_id, restored_id):
            await db.execute(
                "INSERT INTO garden_automatic_checks(capture_id, result_json) VALUES (?, ?)",
                (cid, v1_check),
            )
        await db.commit()
        await repo.review(confirmed_id, "confirmed")
        await repo.review(dismissed_id, "dismissed")
        await repo.review(restored_id, "dismissed")
        await repo.review(restored_id, "pending")

    c.native.return_value["frame_size"] = [1280, 720]
    await c.service.process_once()
    assert c.native.await_count == 1
    rechecked = await capture(v1_pending)
    assert rechecked.status == "pending"
    assert rechecked.automatic_check.policy_version == 2
    assert rechecked.automatic_check.decision_reason == "crop_too_small"

    # Nothing else is selected on a second cycle.
    await c.service.process_once()
    assert c.native.await_count == 1
    assert (await capture(confirmed_id)).status == "confirmed"
    assert (await capture(dismissed_id)).status == "dismissed"
    assert (await capture(restored_id)).status == "pending"
    assert (await capture(restored_id)).automation_overridden


@pytest.mark.asyncio
async def test_repository_rejects_automatic_naming_when_assessment_has_blocking_decision_reason(naming):
    from app.models.garden import GardenAutomaticCheck, GardenIdentification, GardenPresenceMass

    c = naming
    original = await capture(c.capture_id)
    blocked_check = GardenAutomaticCheck(
        outcome="animal",
        checked_at=utc_naive_now().isoformat(),
        policy_version=2,
        decision_reason="crop_too_small",
        naming_score=0.93,
        naming_threshold=0.8,
        image_sha256=c.source.image_sha256,
        variant="4.0.3a",
        model_sha256="a" * 64,
        package_sha256="b" * 64,
        mass=GardenPresenceMass(bird=0.0, animal=0.97, human=0.0, non_animal=0.02, other=0.01),
        box_xywh=c.source.box_xywh,
        devices=["CPUExecutionProvider"],
    )
    named = GardenIdentification(
        outcome="suggestion",
        reason="confident",
        review="accepted",
        automatic=True,
        taxon_id="taxon",
        species_id=1,
        name="domestic cat",
        rank="species",
        score=0.93,
        geofenced=False,
        country="GBR",
        variant="4.0.3a",
        provider="cpu",
        devices=["CPUExecutionProvider"],
        model_sha256="a" * 64,
        package_sha256="b" * 64,
        image_sha256=c.source.image_sha256,
        output_index=0,
        input_kind="tracked_crop",
        box_xywh=c.source.box_xywh,
        frame_size=(1280, 720),
        identified_at=utc_naive_now().isoformat(),
    )
    async with get_db() as db:
        with pytest.raises(ValueError):
            await GardenRepository(db).save_automatic_naming(original, blocked_check, named)


async def _tracked_capture(c, monkeypatch):
    """Turn the fixture's capture into one from a Frigate event, whose check needs that event."""
    async with get_db() as db:
        await db.execute("DELETE FROM garden_motion_sources WHERE capture_id=?", (c.capture_id,))
        await db.commit()
    get_event = AsyncMock(return_value=None)
    monkeypatch.setattr(c.module.frigate_client, "get_event", get_event)
    monkeypatch.setattr(GardenRepository, "_PHOTO_AVAILABLE", "1")
    return get_event


@pytest.mark.asyncio
async def test_a_recheck_that_cannot_run_keeps_the_finished_check_and_frees_the_slot(naming, monkeypatch):
    """Raising the naming policy rechecks old captures. One whose Frigate event has expired lost
    its result and was tried again every five minutes, ahead of every motion scan."""
    c = naming
    c.native.return_value["assessment"]["mass"] = {
        "bird": 0,
        "animal": 0.5,
        "non_animal": 0.3,
        "human": 0,
        "other": 0.2,
    }
    monkeypatch.setattr(c.module, "AUTOMATIC_NAMING_POLICY_VERSION", 1)
    await c.service.process_once()
    before = (await capture(c.capture_id)).automatic_check
    assert before.outcome != "unavailable"
    get_event = await _tracked_capture(c, monkeypatch)
    async with get_db() as db:
        await db.execute(
            "UPDATE garden_captures SET status='pending' WHERE id=?",
            (c.capture_id,),
        )
        await db.commit()
    monkeypatch.setattr(c.module, "AUTOMATIC_NAMING_POLICY_VERSION", 99)

    for _ in range(5):
        await c.service.process_once()

    assert get_event.await_count == 1
    assert (await capture(c.capture_id)).automatic_check == before
    assert c.identification.check_due is False


@pytest.mark.asyncio
async def test_checks_that_keep_failing_wait_longer_each_time(context, monkeypatch):
    from app.services import garden_automatic_review as module

    now = [1000.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    waits = []
    for _ in range(9):
        context.service._put_off("capture", forever=False)
        waits.append(context.service._put_off_until["capture"][1] - now[0])
    assert waits[:4] == [300, 600, 1200, 2400] and waits[-1] == 6 * 3600
    assert context.service._waiting_to_retry() == ["capture"]
    now[0] += 6 * 3600 + 1
    assert context.service._waiting_to_retry() == []
