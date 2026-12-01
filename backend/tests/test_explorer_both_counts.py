"""The Explorer states visits and captures together, for exactly the results it lists (#1152).

A tester had to switch between Visits and Captures to see both numbers. Each view now reads the
other number in the same statement as its own total: the visits listed and the captures they hold,
or the captures listed and the visits they belong to. One reading, so the pair cannot disagree, and
a visit holds at least one capture, so captures are never fewer than visits.
"""

from datetime import timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

from app.auth import AuthContext, get_auth_context_with_legacy
from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.routers.events import _event_filters_cache
from app.utils import public_access
from tests.test_explorer_facet_counts import (
    TODAY,
    TODAY_WINDOW,
    YESTERDAY,
    _capture,
    _capture_favourite,
    _record,
    _record_doves_named_every_way,
)

_GUEST = "guest"
_WINDOW_KEYS = ("start_time", "end_time", "start_date", "end_date", "only_hidden")
DOVE = "taxa:3017"


@pytest.fixture(autouse=True)
def offline_taxonomy(monkeypatch):
    from app.services.taxonomy import taxonomy_service as ts_module

    async def unavailable(self, name):
        raise ts_module.TaxonomyLookupUnavailable(name)

    monkeypatch.setattr(ts_module.TaxonomyService, "_lookup_inaturalist", unavailable)


@pytest.fixture(autouse=True)
def no_frigate(monkeypatch):
    from app.routers import events

    monkeypatch.setattr(events, "batch_check_clips", AsyncMock(return_value={}))


@pytest_asyncio.fixture(autouse=True)
async def history(migrated_history_db, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(migrated_history_db))
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.visits, "gap_seconds", 120)
    await init_db()
    _event_filters_cache.clear()
    try:
        # Blackbird: a visit of three captures and a later one today, one visit yesterday.
        await _capture("bb-1", TODAY.replace(hour=10))
        await _capture("bb-2", TODAY.replace(hour=10, second=30), favourite=True)
        await _capture("bb-3", TODAY.replace(hour=10, minute=1))
        await _capture("bb-4", TODAY.replace(hour=12), camera="patio")
        await _capture("bb-old", YESTERDAY.replace(hour=10), favourite=True)
        await _capture("rb-1", YESTERDAY.replace(hour=9), robin=True, audio=True)
        await _capture("rb-2", YESTERDAY.replace(hour=9, second=20), robin=True)
        await _capture("rb-hidden", TODAY.replace(hour=11), robin=True, hidden=True)
        await _record_doves_named_every_way()
        # Two more captures folded into the stored dove's visit, one of them a favourite.
        dove = {"sci": "Streptopelia decaocto", "common": "Eurasian Collared Dove", "taxa": 3017}
        await _record("dove-stored-2", TODAY.replace(hour=6, second=40), "Eurasian Collared Dove", **dove)
        await _capture_favourite(
            "dove-stored-3", TODAY.replace(hour=6, minute=1, second=10), "Eurasian Collared Dove", **dove
        )
        # The owner named one capture of a three-capture visit: the visit is confirmed, two of its captures are not.
        async with get_db() as db:
            await db.execute("UPDATE detections SET manual_tagged = 1 WHERE frigate_event = 'bb-3'")
            # One capture of that visit also holds a robin: "Multiple bird species" picks one capture of three.
            await db.executemany(
                """INSERT INTO bird_observations (frigate_event, bird_index, candidate_id, clip_variant,
                frame_index, crop_box_json, species, classifier_score, manual_species, is_hidden)
                VALUES ('bb-2', ?, 'crop', 'event', 0, '[0,0,10,10]', ?, .9, 0, 0)""",
                [(0, "Turdus merula"), (1, "Erithacus rubecula")],
            )
            await db.commit()
        yield
    finally:
        _event_filters_cache.clear()
        app.dependency_overrides.pop(get_auth_context_with_legacy, None)
        await close_db()


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _visit_of_every_capture(client, params) -> dict[str, str]:
    """Each capture in view, under the window, camera, species and hidden choice, with its visit."""
    scope = {key: value for key, value in params.items() if key in (*_WINDOW_KEYS, "camera", "species", "taxon")}
    response = await client.get("/api/visits", params={**scope, "limit": 500})
    assert response.status_code == 200, response.text
    visit_of: dict[str, str] = {}
    for visit in response.json()["visits"]:
        captures = await client.get(
            f"/api/visits/{visit['visit_id']}/captures",
            params={key: value for key, value in params.items() if key in _WINDOW_KEYS} | {"limit": 50},
        )
        assert captures.status_code == 200, captures.text
        for capture in captures.json()["captures"]:
            visit_of[capture["frigate_event"]] = visit["visit_id"]
    return visit_of


async def _visits_view(client, params):
    """The pair the Visits view states, and the visits it lists with their captures."""
    response = await client.get("/api/visits", params={**params, "limit": 500})
    assert response.status_code == 200, response.text
    body = response.json()
    return body, (body["total"], body["capture_total"])


async def _captures_view(client, params):
    """The pair the Captures view states, and the captures it lists."""
    listed = await client.get("/api/events", params={**params, "limit": 500})
    assert listed.status_code == 200, listed.text
    counted = await client.get("/api/events/count", params={**params, "with_visit_count": "true"})
    assert counted.status_code == 200, counted.text
    body = counted.json()
    return {event["frigate_event"] for event in listed.json()}, (body["visit_count"], body["count"])


def _as_guest(monkeypatch):
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "show_historical_days", 0)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "fixed")
    monkeypatch.setattr(public_access, "public_utc_day", lambda now=None: TODAY.date())
    app.dependency_overrides[get_auth_context_with_legacy] = lambda: AuthContext("guest")


SCOPES = [
    {},
    TODAY_WINDOW,
    {**TODAY_WINDOW, "camera": "patio"},
    {**TODAY_WINDOW, "species": DOVE},
    {**TODAY_WINDOW, "favorites": "true"},
    {"audio_confirmed_only": "true"},
    {**TODAY_WINDOW, "owner_confirmed_only": "true"},
    {**TODAY_WINDOW, "multiple_species_only": "true"},
    {**TODAY_WINDOW, "only_hidden": "true"},
    _GUEST,
    (_GUEST, {"species": DOVE}),
]
SCOPE_IDS = [
    "all-time",
    "today",
    "camera",
    "species-without-ids",
    "favourites",
    "audio",
    "owner-confirmed",
    "multiple-species",
    "hidden",
    "guest",
    "guest-species",
]


def _resolve(scope, monkeypatch):
    if scope == _GUEST:
        _as_guest(monkeypatch)
        # A guest asking for all time reads only the history shared with them.
        return {}
    if isinstance(scope, tuple):
        _as_guest(monkeypatch)
        return scope[1]
    return scope


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES, ids=SCOPE_IDS)
async def test_the_visits_view_states_its_visits_and_the_captures_they_hold(scope, monkeypatch):
    params = _resolve(scope, monkeypatch)
    async with _client() as client:
        body, (visits, captures) = await _visits_view(client, params)
        members: set[str] = set()
        for visit in body["visits"]:
            held = await client.get(
                f"/api/visits/{visit['visit_id']}/captures",
                params={key: value for key, value in params.items() if key in _WINDOW_KEYS} | {"limit": 50},
            )
            assert held.status_code == 200, held.text
            assert held.json()["total"] == visit["capture_count"], visit["visit_id"]
            members |= {capture["frigate_event"] for capture in held.json()["captures"]}

    assert visits == len(body["visits"])
    assert captures == sum(visit["capture_count"] for visit in body["visits"]) == len(members)
    assert captures >= visits


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES, ids=SCOPE_IDS)
async def test_the_captures_view_states_its_captures_and_the_visits_they_belong_to(scope, monkeypatch):
    params = _resolve(scope, monkeypatch)
    async with _client() as client:
        listed, (visits, captures) = await _captures_view(client, params)
        visit_of = await _visit_of_every_capture(client, params)

    assert captures == len(listed)
    assert listed <= visit_of.keys()
    assert visits == len({visit_of[event] for event in listed})
    assert captures >= visits


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scope", [TODAY_WINDOW, {**TODAY_WINDOW, "species": DOVE}, _GUEST], ids=["today", "species", "guest"]
)
async def test_without_a_per_capture_filter_both_views_state_the_same_pair(scope, monkeypatch):
    params = _resolve(scope, monkeypatch)
    async with _client() as client:
        _, in_visits = await _visits_view(client, params)
        _, in_captures = await _captures_view(client, params)

    assert in_visits == in_captures
    assert in_visits[1] > in_visits[0], "the fixture folds several captures into one visit"


@pytest.mark.asyncio
async def test_the_fixture_holds_the_known_pairs():
    async with _client() as client:
        _, today = await _visits_view(client, TODAY_WINDOW)
        _, favourites_as_visits = await _visits_view(client, {**TODAY_WINDOW, "favorites": "true"})
        _, favourites_as_captures = await _captures_view(client, {**TODAY_WINDOW, "favorites": "true"})
        _, mixed_as_visits = await _visits_view(client, {**TODAY_WINDOW, "multiple_species_only": "true"})
        _, mixed_as_captures = await _captures_view(client, {**TODAY_WINDOW, "multiple_species_only": "true"})

    # Today: blackbird 2 visits of 4, the stored dove's visit of 3, nine more single-capture visits.
    assert today == (12, 16)
    # A favourite marks a whole visit in Visits, and only itself in Captures.
    assert favourites_as_visits == (3, 7)
    assert favourites_as_captures == (3, 3)
    # So does a capture holding two species: its visit of three in Visits, the one capture in Captures.
    assert mixed_as_visits == (1, 3)
    assert mixed_as_captures == (1, 1)


@pytest.mark.asyncio
async def test_a_page_past_the_last_visit_still_states_the_pair():
    async with _client() as client:
        first = (await client.get("/api/visits", params={**TODAY_WINDOW, "limit": 1})).json()
        past = (await client.get("/api/visits", params={**TODAY_WINDOW, "limit": 1, "offset": 500})).json()

    assert past["visits"] == []
    assert (past["total"], past["capture_total"]) == (first["total"], first["capture_total"]) == (12, 16)


@pytest.mark.asyncio
async def test_the_capture_count_reads_visits_only_when_asked():
    async with _client() as client:
        plain = (await client.get("/api/events/count", params=TODAY_WINDOW)).json()
        # Hidden and visible records are grouped apart, so a count of both has no visits to give.
        mixed = (
            await client.get(
                "/api/events/count", params={**TODAY_WINDOW, "include_hidden": "true", "with_visit_count": "true"}
            )
        ).json()

    assert plain["visit_count"] is None
    assert plain["count"] == 16
    assert mixed["visit_count"] is None
    assert mixed["count"] == 18


@pytest.mark.asyncio
async def test_a_capture_arriving_after_one_read_is_in_both_numbers_of_the_next():
    async with _client() as client:
        _, before = await _captures_view(client, TODAY_WINDOW)
        await _capture("bb-late", TODAY.replace(hour=12) + timedelta(seconds=30), camera="patio")
        _, after = await _captures_view(client, TODAY_WINDOW)
        _, as_visits = await _visits_view(client, TODAY_WINDOW)

    # The new capture joins the patio blackbird's visit: one more capture, no more visits.
    assert after == (before[0], before[1] + 1) == as_visits


@pytest.mark.asyncio
async def test_the_capture_count_numbers_visits_without_ordering_their_photos():
    # Over a long history the Captures view waits on this count, and choosing each visit's
    # representative, latest and first capture doubles the cost of finding which visit a capture is in.
    from app.repositories.visit_repository import VisitRepository

    async with get_db() as db:
        statements: list[str] = []
        await db.set_trace_callback(statements.append)
        try:
            counts = await VisitRepository(db).capture_and_visit_counts(
                start=TODAY, end=TODAY.replace(hour=23, minute=59, second=59), gap_seconds=120, favorite_only=True
            )
        finally:
            await db.set_trace_callback(None)
        [statement] = [text for text in statements if "visit_source AS" in text]
        async with db.execute(f"EXPLAIN QUERY PLAN {statement}") as cursor:
            plan = " ".join(str(row[3]) for row in await cursor.fetchall())

    assert counts == (3, 3)
    assert "visit_members" not in plan, plan
