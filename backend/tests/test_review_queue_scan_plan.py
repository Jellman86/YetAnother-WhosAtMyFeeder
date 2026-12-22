"""Needs your call reads its window by time, not by walking every visible capture.

The queue is read again after every decision, Undo and refused skip (#1183). Written as
`is_hidden = 0 OR is_hidden IS NULL`, the scan let SQLite choose a two-part search of the
hidden-flag index, which visits every visible capture in the history: 37 ms on 200,000 captures
instead of under 1 ms through the time index. The planner's statistics are whatever one migration's
ANALYZE recorded, often an empty table, so the plan must hold with those, with none, and with
current ones. A capture whose hidden flag was never set still counts as visible.
"""

from datetime import datetime, timedelta

import aiosqlite
import pytest
import pytest_asyncio

from app.repositories.detection_repository import (
    NEW_SPECIES_RECENT_WINDOW_BEFORE_SQL,
    NEW_SPECIES_RECENT_WINDOW_SQL,
    WAITING_IN_WINDOW_SQL,
    DetectionRepository,
)
from app.utils.api_datetime import serialize_storage_datetime

NOW = datetime(2034, 3, 10, 18, 0, 0)


@pytest_asyncio.fixture
async def db(migrated_history_db):
    async with aiosqlite.connect(migrated_history_db) as connection:
        yield connection


async def _seed(db, rows: list[tuple[str, datetime, int | None, int]]) -> None:
    await db.executemany(
        """
        INSERT INTO detections (
            frigate_event, camera_name, detection_time, detection_index, score,
            display_name, category_name, is_hidden, manual_tagged
        )
        VALUES (?, 'birdcam', ?, 1, 0.2, 'Unknown Bird', 'Unknown Bird', ?, ?)
        """,
        [(event, serialize_storage_datetime(at), hidden, manual) for event, at, hidden, manual in rows],
    )
    await db.commit()


async def _plan(db) -> list[str]:
    async with db.execute("EXPLAIN QUERY PLAN " + WAITING_IN_WINDOW_SQL, ("2034-03-09", "2034-03-12")) as cursor:
        return [str(row[3]) for row in await cursor.fetchall()]


TIME_INDEX_PLAN = ["SEARCH d USING INDEX idx_detections_time (detection_time>? AND detection_time<?)"]


@pytest.mark.asyncio
async def test_waiting_scan_searches_the_time_index_whatever_the_planner_statistics(db):
    await _seed(db, [(f"ev-{i}", NOW - timedelta(hours=i), int(i % 5 == 0), 0) for i in range(200)])
    as_migrated = await _plan(db)
    await db.execute("DELETE FROM sqlite_stat1")
    # Reloads the (now empty) statistics into this connection's planner.
    await db.execute("ANALYZE sqlite_schema")
    without_statistics = await _plan(db)
    await db.execute("ANALYZE")
    analysed = await _plan(db)
    await db.commit()

    assert as_migrated == TIME_INDEX_PLAN
    assert without_statistics == TIME_INDEX_PLAN
    assert analysed == TIME_INDEX_PLAN


@pytest.mark.asyncio
async def test_waiting_scan_counts_a_capture_whose_hidden_flag_was_never_set(db):
    await _seed(
        db,
        [
            ("visible", NOW - timedelta(hours=1), 0, 0),
            ("never-set", NOW - timedelta(hours=2), None, 0),
            ("hidden", NOW - timedelta(hours=3), 1, 0),
            ("decided", NOW - timedelta(hours=4), 0, 1),
            ("before-window", NOW - timedelta(days=2), 0, 0),
        ],
    )
    repo = DetectionRepository(db)
    entries, total, unresolved = await repo.get_review_queue(
        window_start=NOW - timedelta(days=1),
        window_end=NOW,
        threshold=0.6,
        max_sightings=0,
        first_seen_cutoff=NOW,
        new_species_limit=0,
        blocked_labels=[],
        blocked_species=[],
        limit=10,
    )

    assert sorted(entry.detection.frigate_event for entry in entries) == ["never-set", "visible"]
    assert total == 2
    assert unresolved == 2


def _recent_window_seek(detail: str, *, bounded: bool) -> bool:
    """A time seek, not a walk of every historical capture.

    The time index and the visit-list covering index both start their usable
    order at detection time (the covering index after the hidden flag). Either
    is a seek. Which one the planner picks depends on statistics; a scan does not.
    """
    if "SCAN" in detail or "TEMP B-TREE" in detail or "detection_time>" not in detail:
        return False
    if bounded and "detection_time<" not in detail:
        return False
    return detail.startswith("SEARCH d USING INDEX idx_detections_time ") or detail.startswith(
        "SEARCH d USING COVERING INDEX idx_detections_visits_cover "
    )


@pytest.mark.asyncio
async def test_new_species_recent_scan_seeks_by_time_regardless_of_statistics(db):
    await _seed(db, [(f"ev-{i}", NOW - timedelta(hours=i * 6), int(i % 5 == 0), 0) for i in range(200)])

    async def plans() -> tuple[list[str], list[str]]:
        async with db.execute("EXPLAIN QUERY PLAN " + NEW_SPECIES_RECENT_WINDOW_SQL, ("2034-02-24",)) as cursor:
            unbounded = [str(row[3]) for row in await cursor.fetchall()]
        async with db.execute(
            "EXPLAIN QUERY PLAN " + NEW_SPECIES_RECENT_WINDOW_BEFORE_SQL, ("2034-02-24", "2034-03-12")
        ) as cursor:
            bounded = [str(row[3]) for row in await cursor.fetchall()]
        return unbounded, bounded

    as_migrated = await plans()
    await db.execute("DELETE FROM sqlite_stat1")
    await db.execute("ANALYZE sqlite_schema")
    without_statistics = await plans()
    await db.execute("ANALYZE")
    analysed = await plans()
    await db.commit()

    for unbounded, bounded in (as_migrated, without_statistics, analysed):
        assert len(unbounded) == 1 and _recent_window_seek(unbounded[0], bounded=False), unbounded
        assert len(bounded) == 1 and _recent_window_seek(bounded[0], bounded=True), bounded


@pytest.mark.asyncio
async def test_new_species_indexed_prior_history_check_preserves_taxonomy_and_hidden_semantics(db):
    await db.execute(
        """
        INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id)
        VALUES ('Haemorhous mexicanus', 'House Finch', 1001)
        """
    )
    await db.executemany(
        """
        INSERT INTO detections (
            frigate_event, camera_name, detection_time, detection_index, score,
            display_name, category_name, scientific_name, common_name, taxa_id, is_hidden, manual_tagged
        )
        VALUES (?, 'birdcam', ?, 1, 0.9, ?, ?, ?, ?, ?, ?, 0)
        """,
        [
            # Old unenriched House Finch before cutoff must disqualify a new enriched House Finch via taxonomy_cache.
            (
                "old-finch",
                serialize_storage_datetime(NOW - timedelta(days=30)),
                "House Finch",
                "House Finch",
                None,
                None,
                None,
                0,
            ),
            (
                "new-finch",
                serialize_storage_datetime(NOW - timedelta(hours=2)),
                "House Finch",
                "House Finch",
                "Haemorhous mexicanus",
                "House Finch",
                1001,
                0,
            ),
            # Hidden pre-cutoff sighting must NOT disqualify a genuinely new visible species.
            (
                "old-hidden-owl",
                serialize_storage_datetime(NOW - timedelta(days=30)),
                "Barn Owl",
                "Barn Owl",
                "Tyto alba",
                "Barn Owl",
                2001,
                1,
            ),
            (
                "new-owl",
                serialize_storage_datetime(NOW - timedelta(hours=2)),
                "Barn Owl",
                "Barn Owl",
                "Tyto alba",
                "Barn Owl",
                2001,
                0,
            ),
            # Different scientific name sharing a common name must NOT falsely disqualify a new species.
            (
                "old-eu-robin",
                serialize_storage_datetime(NOW - timedelta(days=30)),
                "Robin",
                "Robin",
                "Erithacus rubecula",
                "Robin",
                3001,
                0,
            ),
            (
                "new-am-robin",
                serialize_storage_datetime(NOW - timedelta(hours=2)),
                "Robin",
                "Robin",
                "Turdus migratorius",
                "Robin",
                3002,
                0,
            ),
        ],
    )
    await db.commit()

    repo = DetectionRepository(db)
    candidates = await repo.get_new_species_candidates(
        max_sightings=3,
        first_seen_cutoff=NOW - timedelta(days=14),
        before=NOW,
    )

    found = {det.frigate_event for det, _ in candidates}
    assert found == {"new-owl", "new-am-robin"}


@pytest.mark.asyncio
async def test_new_species_prior_history_probes_use_indexes_never_full_table_scan(db):
    await db.executemany(
        """
        INSERT INTO detections (
            frigate_event, camera_name, detection_time, detection_index, score,
            display_name, category_name, scientific_name, common_name, taxa_id, species_id,
            is_hidden, manual_tagged
        )
        VALUES (?, 'birdcam', ?, 1, 0.9, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        [
            (
                f"ev-{i}",
                serialize_storage_datetime(NOW - timedelta(hours=i * 6)),
                f"Bird {i % 10}",
                f"Bird {i % 10}",
                f"Genus species{i % 10}",
                f"Bird {i % 10}",
                1000 + (i % 10),
                100 + (i % 10),
                int(i % 5 == 0),
            )
            for i in range(200)
        ],
    )
    await db.commit()

    probes = [
        ("d.species_id = ?", (101,), "", "idx_detections_species_id"),
        ("d.taxa_id = ?", (1001, "2034-02-24"), "AND d.detection_time < ? ", "idx_detections_taxa_time"),
        (
            "LOWER(d.scientific_name) = ?",
            ("genus species1", "2034-02-24"),
            "AND d.detection_time < ? ",
            "idx_detections_lower_scientific_time",
        ),
        (
            "LOWER(d.display_name) = ?",
            ("bird 1", "2034-02-24"),
            "AND d.detection_time < ? ",
            "idx_detections_lower_display_time",
        ),
        (
            "LOWER(d.common_name) = ?",
            ("bird 1", "2034-02-24"),
            "AND d.detection_time < ? ",
            "idx_detections_lower_common_time",
        ),
    ]

    for stats_mode in ("migrated", "no_stats", "analyzed"):
        if stats_mode == "no_stats":
            await db.execute("DELETE FROM sqlite_stat1")
            await db.execute("ANALYZE sqlite_schema")
        elif stats_mode == "analyzed":
            await db.execute("ANALYZE")
        for where_prefix, params, time_clause, expected_index in probes:
            sql = (
                "EXPLAIN QUERY PLAN "
                "SELECT d.display_name, d.scientific_name, d.common_name, d.taxa_id, d.species_id "
                f"FROM detections d WHERE {where_prefix} "
                f"{time_clause}"
                "AND COALESCE(d.is_hidden, 0) = 0 "
                "AND d.display_name IS NOT NULL "
                "LIMIT 1"
            )
            async with db.execute(sql, params) as cursor:
                plan = [str(row[3]) for row in await cursor.fetchall()]
            assert any(expected_index in step for step in plan), f"[{stats_mode}] Expected {expected_index} in {plan}"
            assert not any(step.startswith("SCAN d") for step in plan), f"[{stats_mode}] Unexpected full scan in {plan}"


@pytest.mark.asyncio
async def test_new_species_prior_history_handles_positive_offset_synonym_and_multi_row_probes(db):
    from datetime import timezone

    cutoff = datetime(2026, 5, 1, 20, 0, 0, tzinfo=timezone.utc)
    recent_now = datetime(2026, 5, 15, 12, 0, 0, tzinfo=timezone.utc)

    # Seed taxonomy_cache with a synonym pair sharing taxa_id=12716 and a conflicting Robin mapping.
    await db.executemany(
        """
        INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id, is_not_found)
        VALUES (?, ?, ?, 0)
        """,
        [
            ("Cyanistes caeruleus", "Blue Tit", 12716),
            ("Parus caeruleus", "Blue Tit", 12716),
            ("Turdus migratorius", "American Robin", 3002),
            ("Erithacus rubecula", "European Robin", 3001),
        ],
    )

    await db.executemany(
        """
        INSERT INTO detections (
            frigate_event, camera_name, detection_time, detection_index, score,
            display_name, category_name, scientific_name, common_name, taxa_id,
            is_hidden, manual_tagged
        )
        VALUES (?, 'birdcam', ?, 1, 0.9, ?, ?, ?, ?, ?, 0, 0)
        """,
        [
            # (a) Positive-offset timestamp whose UTC instant is 2026-05-01 19:30:00Z (< cutoff 20:00Z)
            # even though its local calendar date is 2026-05-02.
            (
                "old-offset-wren",
                "2026-05-02 01:00:00+05:30",
                "Wren",
                "Wren",
                "Troglodytes troglodytes",
                "Wren",
                4001,
            ),
            (
                "recent-wren",
                serialize_storage_datetime(recent_now - timedelta(hours=1)),
                "Wren",
                "Wren",
                "Troglodytes troglodytes",
                "Wren",
                4001,
            ),
            # (b) Historical synonym with scientific_name populated and taxa_id NULL must match via taxonomy_cache.
            (
                "old-synonym-tit",
                serialize_storage_datetime(cutoff - timedelta(days=5)),
                "Blue Tit",
                "Blue Tit",
                "Cyanistes caeruleus",
                "Blue Tit",
                None,
            ),
            (
                "recent-synonym-tit",
                serialize_storage_datetime(recent_now - timedelta(hours=2)),
                "Blue Tit",
                "Blue Tit",
                "Parus caeruleus",
                "Blue Tit",
                12716,
            ),
            # (c) First historical row sharing common_name='Robin' does NOT match (different species via taxonomy_cache),
            # while a second unenriched historical row DOES match; probe must not stop at row 1.
            (
                "old-robin-mismatch",
                serialize_storage_datetime(cutoff - timedelta(days=20)),
                "American Robin",
                "American Robin",
                None,
                "Robin",
                None,
            ),
            (
                "old-robin-match",
                serialize_storage_datetime(cutoff - timedelta(days=10)),
                "European Robin",
                "European Robin",
                None,
                "Robin",
                None,
            ),
            (
                "recent-eu-robin",
                serialize_storage_datetime(recent_now - timedelta(hours=3)),
                "European Robin",
                "European Robin",
                "Erithacus rubecula",
                "Robin",
                3001,
            ),
        ],
    )
    await db.commit()

    repo = DetectionRepository(db)
    candidates = await repo.get_new_species_candidates(
        max_sightings=3,
        first_seen_cutoff=cutoff,
        before=recent_now,
    )
    # All three species already have prior live history before cutoff -> none should be flagged as new.
    assert [det.frigate_event for det, _ in candidates] == []


@pytest.mark.asyncio
async def test_new_species_label_checks_run_once_per_distinct_label_and_keep_day_counts(db, monkeypatch):
    """Repeated captures of one label must not re-normalize that label on every row."""
    from app.repositories import detection_repository as repo_module

    hide_calls: list[str] = []
    named_calls: list[tuple[str, str | None]] = []
    real_hide = repo_module.should_hide_species_label
    real_named = repo_module.owner_named_species

    def counting_hide(value, **kwargs):
        hide_calls.append(str(value))
        return real_hide(value, **kwargs)

    def counting_named(display_name, category_name):
        named_calls.append((str(display_name), None if category_name is None else str(category_name)))
        return real_named(display_name, category_name)

    monkeypatch.setattr(repo_module, "should_hide_species_label", counting_hide)
    monkeypatch.setattr(repo_module, "owner_named_species", counting_named)

    day_one = NOW - timedelta(days=1)
    day_two = NOW - timedelta(days=2)
    rows: list[tuple] = []
    for index in range(20):
        rows.append(("robin", day_one, "European Robin", "European Robin"))
    for index in range(10):
        rows.append(("robin-space", day_one, "  European Robin  ", "European Robin"))
    for index in range(5):
        rows.append(("robin-case", day_one, "european robin", "European Robin"))
    for index in range(6):
        rows.append(("wren-a", day_one, "Wren", "Wren"))
    for index in range(6):
        rows.append(("wren-b", day_two, "Wren", "Wren"))
    for index in range(15):
        # Leading space keeps this off the exact excluded-label skip, so the hide
        # check itself rejects it, once for the whole burst.
        rows.append(("mystery", day_one, " Mystery feeder bird ", "Mystery feeder bird"))
    for index in range(10):
        rows.append(("unknown", day_one, "Unknown Bird", "Unknown Bird"))
    for index in range(4):
        rows.append(("allies", day_one, "Life and allies", "Life and allies"))

    await db.executemany(
        """
        INSERT INTO detections (
            frigate_event, camera_name, detection_time, detection_index, score,
            display_name, category_name, scientific_name, common_name, taxa_id, species_id,
            is_hidden, manual_tagged
        )
        VALUES (?, 'birdcam', ?, 1, 0.9, ?, ?, ?, ?, ?, ?, 0, 0)
        """,
        [
            (
                f"{kind}-{index}",
                serialize_storage_datetime(at),
                display,
                category,
                "Erithacus rubecula" if kind.startswith("robin") else "Troglodytes troglodytes",
                display.strip(),
                3002 if kind.startswith("robin") else 4001,
                11 if kind.startswith("robin") else 12,
            )
            for index, (kind, at, display, category) in enumerate(rows)
        ],
    )
    await db.commit()

    candidates = await DetectionRepository(db).get_new_species_candidates(
        max_sightings=1,
        first_seen_cutoff=NOW - timedelta(days=14),
        excluded_labels=["Unknown Bird", "Mystery feeder bird"],
        before=NOW,
    )

    assert [(det.scientific_name, det.taxa_id, det.species_id, count) for det, count in candidates] == [
        ("Erithacus rubecula", 3002, 11, 35)
    ]
    assert len(rows) == 76
    assert len(hide_calls) == len(set(hide_calls)) == 4
    assert len(named_calls) == len(set(named_calls)) == 6
    assert "Unknown Bird" not in hide_calls
