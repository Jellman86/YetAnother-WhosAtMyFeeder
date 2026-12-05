"""Needs your call hides a capture outright, never by flipping it (#1183).

A stale "Not a bird, hide it" on a capture someone already hid must not show it again. With
``{"hidden": true}`` the hide endpoint sets the state it is given and changes nothing when the
capture already reads that way; without a body it still toggles, as Explorer uses it.
"""

import pytest

from tests.test_undo_review_decision import (  # noqa: F401 - the fixtures are used by name
    api,
    broadcasts,
    everything,
    owner_without_sign_in,
    seed,
    undo,
)

pytestmark = pytest.mark.usefixtures("history_pool", "broadcasts")


async def hide(event: str, body: dict | None = None):
    async with api() as client:
        if body is None:
            return await client.post(f"/api/events/{event}/hide")
        return await client.post(f"/api/events/{event}/hide", json=body)


@pytest.mark.asyncio
async def test_an_explicit_hide_of_a_capture_already_hidden_leaves_it_hidden_and_offers_no_undo():
    await seed("already-hidden")
    assert (await hide("already-hidden")).json()["is_hidden"] is True
    before = await everything("already-hidden")

    answer = await hide("already-hidden", {"hidden": True})

    assert answer.status_code == 200, answer.text
    assert answer.json()["is_hidden"] is True
    assert answer.json()["status"] == "unchanged"
    assert answer.json()["undo_token"] is None
    assert await everything("already-hidden") == before


@pytest.mark.asyncio
async def test_an_explicit_hide_hides_a_visible_capture_and_its_undo_shows_it_again():
    await seed("visible")
    before = await everything("visible")

    answer = await hide("visible", {"hidden": True})

    assert answer.json()["is_hidden"] is True
    assert answer.json()["status"] == "updated"
    assert (await everything("visible"))["detection"]["is_hidden"] == 1
    assert (await undo("visible", answer.json()["undo_token"])).status_code == 200
    assert await everything("visible") == before


@pytest.mark.asyncio
async def test_an_explicit_show_of_a_visible_capture_changes_nothing():
    await seed("shown")
    before = await everything("shown")

    answer = await hide("shown", {"hidden": False})

    assert answer.json()["is_hidden"] is False
    assert answer.json()["status"] == "unchanged"
    assert await everything("shown") == before


@pytest.mark.asyncio
async def test_without_a_body_the_endpoint_still_toggles():
    await seed("toggled")

    assert (await hide("toggled")).json()["is_hidden"] is True
    assert (await hide("toggled")).json()["is_hidden"] is False


@pytest.mark.asyncio
async def test_an_explicit_hide_of_a_missing_capture_is_not_found():
    assert (await hide("never-seen", {"hidden": True})).status_code == 404
