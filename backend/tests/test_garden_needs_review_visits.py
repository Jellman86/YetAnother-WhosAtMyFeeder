"""Owner-only GET /api/garden/visits?status=needs_review mirrors UI review predicates."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.auth import create_access_token
from app.config import settings
from app.database import get_db
from app.main import app
from app.utils.api_datetime import utc_naive_now

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture(autouse=True)
async def clean_garden_tables():
    async with get_db() as db:
        for table in (
            "garden_owner_identifications",
            "garden_domestic_routes",
            "garden_saved_crops",
            "garden_kept_media",
            "garden_automatic_checks",
            "garden_identifications",
            "garden_motion_sources",
            "garden_captures",
        ):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()
    yield
    async with get_db() as db:
        for table in (
            "garden_owner_identifications",
            "garden_domestic_routes",
            "garden_saved_crops",
            "garden_kept_media",
            "garden_automatic_checks",
            "garden_identifications",
            "garden_motion_sources",
            "garden_captures",
        ):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()


async def _insert_capture(
    capture_id: str,
    *,
    status: str = "pending",
    minutes_ago: int = 10,
    has_snapshot: int = 1,
    automation_overridden: int = 0,
    camera: str = "greenhousecam",
    automatic_check: dict | None = None,
    identification: dict | None = None,
    owner_species_name: str | None = None,
    domestic_bird: str | None = None,
) -> None:
    observed_at = (utc_naive_now() - timedelta(minutes=minutes_ago)).isoformat()
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO garden_captures (
                id, event_key, frigate_event, camera, label, observed_at, status, has_snapshot, automation_overridden
            )
            VALUES (?, ?, ?, ?, 'animal', ?, ?, ?, ?)
            """,
            (
                capture_id,
                f"key-{capture_id}",
                f"evt-{capture_id}",
                camera,
                observed_at,
                status,
                has_snapshot,
                automation_overridden,
            ),
        )
        if automatic_check is not None:
            await db.execute(
                "INSERT INTO garden_automatic_checks (capture_id, result_json) VALUES (?, ?)",
                (capture_id, json.dumps(automatic_check)),
            )
        if identification is not None:
            await db.execute(
                "INSERT INTO garden_identifications (capture_id, result_json) VALUES (?, ?)",
                (capture_id, json.dumps(identification)),
            )
        if owner_species_name is not None:
            await db.execute(
                """
                INSERT INTO garden_owner_identifications (capture_id, species_id, name, scientific_name, changed_at)
                VALUES (?, 101, ?, 'Capra hircus', ?)
                """,
                (capture_id, owner_species_name, observed_at),
            )
        if domestic_bird is not None:
            await db.execute(
                """
                INSERT INTO garden_domestic_routes (
                    capture_id, domestic_bird, origin, source_label, source_scientific_name,
                    source_score, source_model, detection_id, routed_at
                )
                VALUES (?, ?, 'moved_from_birds', 'Chicken', 'Gallus gallus', 0.9, 'model', 1, ?)
                """,
                (capture_id, domestic_bird, observed_at),
            )
        await db.commit()


def _check(outcome: str, decision_reason: str | None = None) -> dict:
    return {
        "outcome": outcome,
        "decision_reason": decision_reason,
        "checked_at": utc_naive_now().isoformat(),
        "image_sha256": "a" * 64,
        "variant": "4.0.3a",
        "model_sha256": "b" * 64,
        "package_sha256": "c" * 64,
        "mass": {"animal": 0.9, "bird": 0.0, "human": 0.0, "non_animal": 0.05, "other": 0.05},
        "devices": ["CPU"],
    }


def _suggestion(
    name: str,
    *,
    review: str = "unreviewed",
    automatic: bool = False,
    score: float = 0.88,
) -> dict:
    return {
        "outcome": "suggestion",
        "reason": "matched",
        "review": review,
        "automatic": automatic,
        "name": name,
        "score": score,
        "country": "GBR",
        "variant": "4.0.3a",
        "provider": "cpu",
        "devices": ["CPU"],
        "model_sha256": "b" * 64,
        "package_sha256": "c" * 64,
        "image_sha256": "a" * 64,
        "output_index": 1,
        "input_kind": "tracked_crop",
        "frame_size": [640, 480],
        "identified_at": utc_naive_now().isoformat(),
    }


@pytest.mark.asyncio
async def test_needs_review_returns_only_actionable_garden_visits_in_window():
    # Actionable presence reviews
    await _insert_capture(
        "crop-small",
        minutes_ago=60,
        automatic_check=_check("animal", "crop_too_small"),
    )
    await _insert_capture(
        "below-thresh-animal",
        minutes_ago=50,
        automatic_check=_check("animal", "below_threshold"),
    )
    await _insert_capture(
        "manual-override",
        minutes_ago=40,
        automation_overridden=1,
    )
    # Actionable species suggestion review (confirmed, no owner/domestic, unreviewed suggestion)
    await _insert_capture(
        "species-suggestion",
        status="confirmed",
        minutes_ago=30,
        identification=_suggestion("Red Fox", review="unreviewed", automatic=False, score=0.88),
    )

    # Non-actionable captures that MUST be excluded:
    # 1. Pending with no automatic check yet (still waiting for automatic identification)
    await _insert_capture("waiting-auto", minutes_ago=25)
    # 2. Pending below_threshold without outcome='animal'
    await _insert_capture(
        "below-thresh-uncertain",
        minutes_ago=24,
        automatic_check=_check("uncertain", "below_threshold"),
    )
    # 3. Pending with crop_too_small but no photo available
    await _insert_capture(
        "no-photo",
        minutes_ago=23,
        has_snapshot=0,
        automatic_check=_check("animal", "crop_too_small"),
    )
    # 4. Confirmed with accepted suggestion (already settled)
    await _insert_capture(
        "accepted-auto",
        status="confirmed",
        minutes_ago=20,
        identification=_suggestion("Eastern Gray Squirrel", review="accepted", automatic=True, score=0.95),
    )
    # 5. Confirmed with unreviewed suggestion BUT owner already named it
    await _insert_capture(
        "owner-named",
        status="confirmed",
        minutes_ago=18,
        identification=_suggestion("Domestic Cattle", review="unreviewed", automatic=False, score=0.81),
        owner_species_name="Domestic Goat",
    )
    # 6. Confirmed with domestic route
    await _insert_capture(
        "domestic-routed",
        status="confirmed",
        minutes_ago=16,
        identification=_suggestion("Red Junglefowl", review="unreviewed", automatic=False, score=0.90),
        domestic_bird="chicken",
    )
    # 7. Dismissed capture
    await _insert_capture(
        "dismissed-old",
        status="dismissed",
        minutes_ago=15,
        automatic_check=_check("animal", "crop_too_small"),
    )
    # 8. Actionable capture OUTSIDE the 24-hour window
    await _insert_capture(
        "outside-window",
        minutes_ago=60 * 30,
        automatic_check=_check("animal", "crop_too_small"),
    )

    start = (utc_naive_now() - timedelta(hours=24)).isoformat() + "Z"
    end = (utc_naive_now() + timedelta(minutes=1)).isoformat() + "Z"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/garden/visits",
            params={"status": "needs_review", "start": start, "end": end, "order": "oldest", "limit": 2},
        )
        assert resp.status_code == 200
        payload = resp.json()
        # Total counts all 4 waiting visits even when limit=2
        assert payload["total"] == 4
        assert len(payload["visits"]) == 2
        assert [v["representative"]["id"] for v in payload["visits"]] == ["crop-small", "below-thresh-animal"]

        full = await client.get(
            "/api/garden/visits",
            params={"status": "needs_review", "start": start, "end": end, "order": "oldest", "limit": 10},
        )
        assert full.status_code == 200
        assert [v["representative"]["id"] for v in full.json()["visits"]] == [
            "crop-small",
            "below-thresh-animal",
            "manual-override",
            "species-suggestion",
        ]


@pytest.mark.asyncio
async def test_guest_requesting_needs_review_cannot_see_pending_garden_captures(monkeypatch):
    await _insert_capture(
        "guest-hidden-pending",
        minutes_ago=15,
        automatic_check=_check("animal", "crop_too_small"),
    )
    await _insert_capture(
        "guest-visible-confirmed",
        status="confirmed",
        minutes_ago=10,
        identification=_suggestion("Eastern Gray Squirrel", review="accepted", automatic=True, score=0.95),
    )

    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "session_secret", "test-secret-garden-needs-review-32bytes")
    monkeypatch.setattr(settings.auth, "username", "owner")
    monkeypatch.setattr(settings.auth, "session_version", 1)
    monkeypatch.setattr(settings.public_access, "enabled", True)

    owner_token = create_access_token("owner")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        owner = await client.get(
            "/api/garden/visits",
            params={"status": "needs_review", "order": "oldest", "limit": 10},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert owner.status_code == 200
        assert [v["representative"]["id"] for v in owner.json()["visits"]] == ["guest-hidden-pending"]

        # Guest is clamped to confirmed history, never pending captures.
        guest = await client.get(
            "/api/garden/visits",
            params={"status": "needs_review", "order": "oldest", "limit": 10},
        )
        assert guest.status_code == 200
        ids = [v["representative"]["id"] for v in guest.json()["visits"]]
        assert "guest-hidden-pending" not in ids
        assert ids == ["guest-visible-confirmed"]
