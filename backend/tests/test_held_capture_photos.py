"""A capture waiting for the owner's decision keeps the photo they decide by, whatever the storage limits (#1389)."""

import os
import time

import pytest

from app.services import media_cache as cache_module
from app.services import media_storage_service as storage_module
from tests.test_database_upkeep import MODES, feeder  # noqa: F401 - the fixture is used by name


def _photos(event_id: str) -> tuple[bool, int]:
    """Whether the main photo is on disk, and how many of the visit's other photo choices are."""
    names = {path.name for path in cache_module.SNAPSHOTS_DIR.iterdir() if path.suffix == ".jpg"}
    return f"{event_id}.jpg" in names, sum(name.startswith(f"{event_id}__") for name in names)


async def _hold(feeder, *event_ids: str) -> None:  # noqa: F811
    async with feeder.db() as db:
        await db.executemany(
            "UPDATE detections SET held_for_review = 1 WHERE frigate_event = ?", [(event_id,) for event_id in event_ids]
        )
        await db.commit()


@pytest.mark.asyncio
async def test_a_species_limit_neither_removes_nor_counts_a_held_capture(feeder):  # noqa: F811
    await feeder.visit("published", minutes_ago=30)
    await feeder.visit("held", minutes_ago=20)
    await feeder.visit("held-newest", minutes_ago=5)
    await _hold(feeder, "held", "held-newest")

    assert await feeder.apply_limits() == 0  # one published capture, and the limit is one
    for event_id in ("published", "held", "held-newest"):
        assert _photos(event_id) == (True, len(MODES))


@pytest.mark.asyncio
async def test_a_size_limit_leaves_a_held_capture_its_photo(feeder, monkeypatch):  # noqa: F811
    monkeypatch.setattr(storage_module.settings.media_cache, "per_species_maximum", 0)
    monkeypatch.setattr(storage_module.settings.media_cache, "max_size_mb", 1)
    await feeder.visit("held", minutes_ago=30)
    await feeder.visit("published", minutes_ago=5)
    await _hold(feeder, "held")
    for event_id in ("held", "published"):
        with (cache_module.SNAPSHOTS_DIR / f"{event_id}.jpg").open("ab") as photo:
            photo.write(b"\0" * 1_200_000)

    assert await feeder.apply_limits() == 2
    assert _photos("held") == (True, 0)
    assert _photos("published") == (False, 0)


@pytest.mark.asyncio
async def test_a_decided_capture_follows_the_limits_again(feeder):  # noqa: F811
    await feeder.visit("decided", minutes_ago=30)
    await feeder.visit("newer", minutes_ago=5)
    await _hold(feeder, "decided")
    assert await feeder.apply_limits() == 0
    async with feeder.db() as db:
        await db.execute("UPDATE detections SET held_for_review = 0 WHERE frigate_event = 'decided'")
        await db.commit()

    assert await feeder.apply_limits() == 1
    assert _photos("decided") == (False, 0)


@pytest.mark.asyncio
async def test_a_capture_held_while_the_limit_removes_it_keeps_its_photo(feeder, monkeypatch):  # noqa: F811
    await feeder.visit("old", minutes_ago=30)
    await feeder.visit("new", minutes_ago=5)
    evict = storage_module.MediaStorageService._evict_bird_visit

    async def held_meanwhile(self, event_id, paths, possible_owners):
        await _hold(feeder, event_id)
        return await evict(self, event_id, paths, possible_owners)

    monkeypatch.setattr(storage_module.MediaStorageService, "_evict_bird_visit", held_meanwhile)
    await feeder.apply_limits()
    assert _photos("old")[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before", "while its files are staged"])
async def test_age_cleanup_leaves_a_capture_held_after_it_started(feeder, monkeypatch, when):  # noqa: F811
    await feeder.visit("held", minutes_ago=30)
    await feeder.visit("published", minutes_ago=30)
    long_ago = time.time() - 30 * 86400
    for path in cache_module.SNAPSHOTS_DIR.iterdir():
        os.utime(path, (long_ago, long_ago))
    if when == "before":
        await _hold(feeder, "held")
    else:
        settle = feeder.media._settle_staged_age_group

        async def held_meanwhile(kind, event_id, possible_owners, staged):
            await _hold(feeder, "held")
            return await settle(kind, event_id, possible_owners, staged)

        monkeypatch.setattr(feeder.media, "_settle_staged_age_group", held_meanwhile)

    # The held captures this cleanup was told about were read before this one was held.
    await feeder.media.cleanup_old_media(7, protected_event_ids=set(), protected_snapshot_event_ids=set())

    assert _photos("held") == (True, len(MODES))
    assert _photos("published") == (False, 0)
