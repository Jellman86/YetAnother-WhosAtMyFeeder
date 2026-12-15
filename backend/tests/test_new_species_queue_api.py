"""A species new to this feeder asks for one human confirmation (#310).

A 34% Hadeda Ibis in Ohio is almost certainly a misread, but the only way
to notice was stumbling over it in the Explorer. The endpoint under test
surfaces each species with no confirmed history — recently arrived, few
sightings, never manually tagged — so the review queue can offer it for a
confirm, a correction, or a block.
"""

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.database import close_db, get_db, init_db
from app.main import app


@pytest_asyncio.fixture(autouse=True)
async def setup_test_db():
    await init_db()
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.execute("DELETE FROM species_daily_totals")
            await db.execute("DELETE FROM daily_totals_days")
            await db.execute("DELETE FROM lost_captures")
            await db.execute("""
                INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score, display_name, category_name, scientific_name, is_hidden, manual_tagged)
                VALUES
                -- One recent sighting, never confirmed: the #310 case.
                ('new_1', 'cam1', datetime('now', '-1 day'), 1, 0.34, 'Hadeda Ibis', 'Hadeda Ibis', 'Bostrychia hagedash', 0, 0),
                -- A second recent sighting of another newcomer, latest wins as the face of the queue row.
                ('new_2a', 'cam1', datetime('now', '-2 days'), 1, 0.41, 'Painted Bunting', 'Painted Bunting', 'Passerina ciris', 0, 0),
                ('new_2b', 'cam2', datetime('now', '-1 hour'), 1, 0.52, 'Painted Bunting', 'Painted Bunting', 'Passerina ciris', 0, 0),
                -- A regular: too many sightings to be new.
                ('reg_1', 'cam1', datetime('now', '-5 days'), 1, 0.9, 'American Robin', 'American Robin', 'Turdus migratorius', 0, 0),
                ('reg_2', 'cam1', datetime('now', '-4 days'), 1, 0.9, 'American Robin', 'American Robin', 'Turdus migratorius', 0, 0),
                ('reg_3', 'cam1', datetime('now', '-3 days'), 1, 0.9, 'American Robin', 'American Robin', 'Turdus migratorius', 0, 0),
                ('reg_4', 'cam1', datetime('now', '-2 days'), 1, 0.9, 'American Robin', 'American Robin', 'Turdus migratorius', 0, 0),
                -- Rare but already confirmed by a person: the question is answered.
                ('conf_1', 'cam1', datetime('now', '-1 day'), 1, 0.4, 'Snowy Owl', 'Snowy Owl', 'Bubo scandiacus', 0, 1),
                -- First seen long ago: stale, not an arrival worth interrupting for.
                ('old_1', 'cam1', datetime('now', '-60 days'), 1, 0.5, 'Gray Catbird', 'Gray Catbird', 'Dumetella carolinensis', 0, 0),
                -- Hidden-only species never asks for anything.
                ('hid_1', 'cam1', datetime('now', '-1 day'), 1, 0.5, 'House Sparrow', 'House Sparrow', 'Passer domesticus', 1, 0),
                -- The unknown label is a different queue's problem.
                ('unk_1', 'cam1', datetime('now', '-1 day'), 1, 0.2, 'Unknown Bird', 'Unknown Bird', NULL, 0, 0)
            """)
            await db.commit()
        yield
    finally:
        await close_db()


@pytest.mark.asyncio
async def test_new_species_queue_lists_unconfirmed_newcomers_only():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        data = res.json()
        by_species = {item["display_name"]: item for item in data["items"]}
        assert set(by_species) == {"Hadeda Ibis", "Painted Bunting"}


@pytest.mark.asyncio
async def test_new_species_row_is_the_latest_sighting_and_counts_all():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        data = res.json()
        bunting = next(item for item in data["items"] if item["display_name"] == "Painted Bunting")
        assert bunting["frigate_event"] == "new_2b"
        assert bunting["species_sightings"] == 2
        assert bunting["scientific_name"] == "Passerina ciris"
        assert bunting["manual_tagged"] is False


@pytest.mark.asyncio
async def test_new_species_thresholds_are_honoured():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Widen the sighting cap: the Robin's four visits now qualify.
        res = await client.get("/api/events/new-species?max_sightings=10")
        names = {item["display_name"] for item in res.json()["items"]}
        assert "American Robin" in names

        # Widen the window: the long-ago Catbird arrival shows again.
        res = await client.get("/api/events/new-species?window_days=90")
        names = {item["display_name"] for item in res.json()["items"]}
        assert "Gray Catbird" in names


@pytest.mark.asyncio
async def test_new_species_times_are_explicit_utc():
    """A naive timestamp is read by the browser as local time, so the queue
    showed the wrong clock to anyone outside UTC (#363). Every other endpoint
    serialises detection times as explicit UTC; this one must too."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        times = [item["detection_time"] for item in res.json()["items"]]
        assert times, "expected newcomers in the fixture"
        for value in times:
            assert value.endswith("Z"), value
            assert "T" in value, value


@pytest.mark.asyncio
async def test_single_day_burst_of_unconfirmed_sightings_stays_in_queue():
    """Six misidentifications in one afternoon must stay queued as one item (#1270)."""
    async with get_db() as db:
        for index in range(6):
            await db.execute(
                """
                INSERT INTO detections (
                    frigate_event, camera_name, detection_time, detection_index, score,
                    display_name, category_name, scientific_name, is_hidden, manual_tagged
                )
                VALUES (?, 'cam1', datetime('now', ?), 1, 0.72, 'Pine Siskin', 'Pine Siskin', 'Spinus pinus', 0, 0)
                """,
                (f"siskin_{index}", f"-{60 - index * 5} minutes"),
            )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        by_species = {item["display_name"]: item for item in res.json()["items"]}
        assert "Pine Siskin" in by_species
        assert by_species["Pine Siskin"]["frigate_event"] == "siskin_5"
        assert by_species["Pine Siskin"]["species_sightings"] == 6


@pytest.mark.asyncio
async def test_multi_day_burst_up_to_three_days_stays_in_queue_until_fourth_day():
    """Unconfirmed bursts over 3 distinct days remain queued; a 4th distinct day establishes."""
    async with get_db() as db:
        for day_offset in (3, 2, 1):
            for burst in range(4):
                await db.execute(
                    """
                    INSERT INTO detections (
                        frigate_event, camera_name, detection_time, detection_index, score,
                        display_name, category_name, scientific_name, is_hidden, manual_tagged
                    )
                    VALUES (
                        ?, 'cam1',
                        datetime('now', 'start of day', ?, ?),
                        1, 0.75, 'Pine Siskin', 'Pine Siskin', 'Spinus pinus', 0, 0
                    )
                    """,
                    (f"siskin_d{day_offset}_{burst}", f"-{day_offset} days", f"+{12 * 60 + burst * 5} minutes"),
                )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        by_species = {item["display_name"]: item for item in res.json()["items"]}
        assert "Pine Siskin" in by_species
        assert by_species["Pine Siskin"]["species_sightings"] == 12

    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES (
                'siskin_d4', 'cam1',
                datetime('now', 'start of day', '-4 days', '+12 hours'),
                1, 0.75, 'Pine Siskin', 'Pine Siskin', 'Spinus pinus', 0, 0
            )
            """
        )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert "Pine Siskin" not in names


@pytest.mark.asyncio
async def test_short_retention_regular_with_prior_sealed_daily_totals_is_excluded():
    """A species seen before window_days in sealed daily totals is not flagged as new."""
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES ('finch_recent', 'cam1', datetime('now', '-2 hours'), 1, 0.91, 'House Finch', 'House Finch', 'Haemorhous mexicanus', 0, 0)
            """
        )
        await db.execute(
            """
            INSERT INTO daily_totals_days (day, sealed_at, complete)
            VALUES (date('now', '-20 days'), datetime('now', '-13 days'), 1)
            """
        )
        await db.execute(
            """
            INSERT INTO species_daily_totals (
                day, species_key, species_id, taxa_id, scientific_name, common_name,
                display_name, capture_count, visit_count
            )
            VALUES (
                date('now', '-20 days'), 'species:999', 999, 1001, 'Haemorhous mexicanus',
                'House Finch', 'House Finch', 14, 5
            )
            """
        )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert "House Finch" not in names


@pytest.mark.asyncio
async def test_sealed_days_inside_window_combine_with_live_days_to_establish_species():
    """Sealed days within retention still count toward distinct days seen."""
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES
            ('jay_1', 'cam1', datetime('now', '-1 day'), 1, 0.88, 'Blue Jay', 'Blue Jay', 'Cyanocitta cristata', 0, 0),
            ('jay_2', 'cam1', datetime('now', '-2 days'), 1, 0.88, 'Blue Jay', 'Blue Jay', 'Cyanocitta cristata', 0, 0)
            """
        )
        for offset in (9, 10):
            await db.execute(
                """
                INSERT INTO daily_totals_days (day, sealed_at, complete)
                VALUES (date('now', ?), datetime('now', '-2 days'), 1)
                """,
                (f"-{offset} days",),
            )
            await db.execute(
                """
                INSERT INTO species_daily_totals (
                    day, species_key, species_id, taxa_id, scientific_name, common_name,
                    display_name, capture_count, visit_count
                )
                VALUES (
                    date('now', ?), 'species:888', 888, 2002, 'Cyanocitta cristata',
                    'Blue Jay', 'Blue Jay', 4, 2
                )
                """,
                (f"-{offset} days",),
            )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert "Blue Jay" not in names


@pytest.mark.asyncio
async def test_prior_lost_capture_before_window_excludes_species():
    """A species recorded in lost_captures before window_days is already known."""
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES ('nuthatch_now', 'cam1', datetime('now', '-3 hours'), 1, 0.85, 'White-breasted Nuthatch', 'White-breasted Nuthatch', 'Sitta carolinensis', 0, 0)
            """
        )
        await db.execute(
            """
            INSERT INTO lost_captures (
                frigate_event, detection_time, species_key, species_id, taxa_id,
                scientific_name, common_name, display_name, lost_at
            )
            VALUES (
                'nuthatch_old', datetime('now', '-20 days'), 'species:777', 777, 3003,
                'Sitta carolinensis', 'White-breasted Nuthatch', 'White-breasted Nuthatch', datetime('now', '-19 days')
            )
            """
        )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert "White-breasted Nuthatch" not in names


@pytest.mark.asyncio
async def test_prior_sealed_daily_totals_matches_by_species_id_after_scientific_rename():
    """A taxonomy rename in detections still matches prior sealed history via species_id."""
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, species_id, is_hidden, manual_tagged
            )
            VALUES (
                'jackdaw_now', 'cam1', datetime('now', '-2 hours'), 1, 0.9,
                'Eurasian Jackdaw', 'Eurasian Jackdaw', 'Coloeus monedula', 7056, 0, 0
            )
            """
        )
        await db.execute(
            """
            INSERT INTO daily_totals_days (day, sealed_at, complete)
            VALUES (date('now', '-25 days'), datetime('now', '-18 days'), 1)
            """
        )
        await db.execute(
            """
            INSERT INTO species_daily_totals (
                day, species_key, species_id, taxa_id, scientific_name, common_name,
                display_name, capture_count, visit_count
            )
            VALUES (
                date('now', '-25 days'), 'species:7056', 7056, NULL, 'Corvus monedula',
                'Western Jackdaw', 'Western Jackdaw', 8, 3
            )
            """
        )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert "Eurasian Jackdaw" not in names


@pytest.mark.asyncio
async def test_live_renamed_scientific_name_sharing_species_id_is_not_requeued():
    """A confirmed live detection under an older scientific name with the same species_id suppresses new sightings."""
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, species_id, is_hidden, manual_tagged
            )
            VALUES
            (
                'jackdaw_confirmed', 'cam1', datetime('now', '-5 days'), 1, 0.94,
                'Western Jackdaw', 'Western Jackdaw', 'Corvus monedula', 7056, 0, 1
            ),
            (
                'jackdaw_renamed', 'cam1', datetime('now', '-1 hour'), 1, 0.91,
                'Eurasian Jackdaw', 'Eurasian Jackdaw', 'Coloeus monedula', 7056, 0, 0
            )
            """
        )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert "Eurasian Jackdaw" not in names
        assert "Western Jackdaw" not in names


@pytest.mark.asyncio
async def test_live_unenriched_detection_merges_with_confirmed_enriched_species():
    """An unenriched live row (NULL scientific_name) does not split away from a confirmed live species."""
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, common_name, is_hidden, manual_tagged
            )
            VALUES
            (
                'finch_confirmed', 'cam1', datetime('now', '-4 days'), 1, 0.92,
                'Hausgimpel', 'House Finch', 'Haemorhous mexicanus', 'House Finch', 0, 1
            ),
            (
                'finch_unenriched', 'cam1', datetime('now', '-30 minutes'), 1, 0.85,
                'House Finch', 'House Finch', NULL, NULL, 0, 0
            )
            """
        )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert "House Finch" not in names
        assert "Hausgimpel" not in names


@pytest.mark.asyncio
async def test_non_utc_instance_timezone_does_not_double_count_preserved_sealed_evening_capture(monkeypatch):
    """An evening capture crossing UTC midnight counts as one local day across live + sealed tables."""
    from datetime import datetime
    from app.repositories.detection_repository import DetectionRepository

    monkeypatch.setenv("TZ", "America/New_York")
    # 2026-12-04 20:00 EST == 2026-12-05 01:00 UTC.
    # Sealed daily total stores local date 2026-12-04; preserved live row stores 2026-12-05 01:00:00 UTC.
    # With max_sightings=1, this single capture must remain a 1-day candidate rather than counting as 2 days.
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, species_id, is_hidden, manual_tagged
            )
            VALUES (
                'ny_evening_1', 'cam1', '2026-12-05 01:00:00', 1, 0.90,
                'Evening Grosbeak', 'Evening Grosbeak', 'Coccothraustes vespertinus', 6100, 0, 0
            )
            """
        )
        await db.execute(
            """
            INSERT INTO daily_totals_days (day, sealed_at, complete)
            VALUES ('2026-12-04', '2026-12-06 06:00:00', 1)
            """
        )
        await db.execute(
            """
            INSERT INTO species_daily_totals (
                day, species_key, species_id, taxa_id, scientific_name, common_name,
                display_name, capture_count, visit_count
            )
            VALUES (
                '2026-12-04', 'species:6100', 6100, NULL, 'Coccothraustes vespertinus',
                'Evening Grosbeak', 'Evening Grosbeak', 1, 1
            )
            """
        )
        await db.commit()

        repo = DetectionRepository(db)
        candidates = await repo.get_new_species_candidates(
            max_sightings=1,
            first_seen_cutoff=datetime(2026, 12, 1, 0, 0, 0),
            before=datetime(2026, 12, 6, 0, 0, 0),
        )
        assert [det.display_name for det, _ in candidates] == ["Evening Grosbeak"]

        # Positive UTC offset boundary check (Pacific/Auckland, UTC+13):
        # 2026-12-05 15:00 UTC is local 2026-12-06 04:00 NZDT. A sealed day on 2026-12-06
        # must still be visible when before=2026-12-05 15:00 UTC.
        monkeypatch.setenv("TZ", "Pacific/Auckland")
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, species_id, is_hidden, manual_tagged
            )
            VALUES (
                'nz_morning_1', 'cam1', '2026-12-05 13:00:00', 1, 0.90,
                'Kereru', 'Kereru', 'Hemiphaga novaeseelandiae', 6200, 0, 0
            )
            """
        )
        for day_str in ("2026-12-04", "2026-12-05", "2026-12-06"):
            await db.execute(
                "INSERT OR IGNORE INTO daily_totals_days (day, sealed_at, complete) VALUES (?, '2026-12-07 00:00:00', 1)",
                (day_str,),
            )
            await db.execute(
                """
                INSERT INTO species_daily_totals (
                    day, species_key, species_id, taxa_id, scientific_name, common_name,
                    display_name, capture_count, visit_count
                )
                VALUES (
                    ?, 'species:6200', 6200, NULL, 'Hemiphaga novaeseelandiae',
                    'Kereru', 'Kereru', 1, 1
                )
                """,
                (day_str,),
            )
        await db.commit()

        nz_candidates = await repo.get_new_species_candidates(
            max_sightings=2,
            first_seen_cutoff=datetime(2026, 12, 1, 0, 0, 0),
            before=datetime(2026, 12, 5, 15, 0, 0),
        )
        assert "Kereru" not in [det.display_name for det, _ in nz_candidates]


@pytest.mark.asyncio
async def test_new_species_queue_excludes_abstention_and_noncanonical_labels():
    """Abstention and non-canonical labels must never enter /api/events/new-species."""
    async with get_db() as db:
        rows = [
            ("abs_unknown", "Unknown", "Unknown", None),
            ("abs_not_bird", "Not a bird", "Not a bird", None),
            ("abs_no_bird", "No bird", "No bird", None),
            ("abs_unidentified", "Unidentified", "Unidentified", None),
            ("abs_life", "life", "life", None),
            ("noncanon_sub", "Finches and allies", "Finches and allies", None),
            ("noncanon_cat", "Greenfinch", "Finches and allies", None),
        ]
        for event_id, display_name, category_name, sci in rows:
            await db.execute(
                """
                INSERT INTO detections (
                    frigate_event, camera_name, detection_time, detection_index, score,
                    display_name, category_name, scientific_name, is_hidden, manual_tagged
                )
                VALUES (?, 'cam1', datetime('now', '-1 hour'), 1, 0.92, ?, ?, ?, 0, 0)
                """,
                (event_id, display_name, category_name, sci),
            )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert names == {"Hadeda Ibis", "Painted Bunting"}


@pytest.mark.asyncio
async def test_manual_tagged_unknown_label_does_not_confirm_species():
    """Tagging an ambiguous capture as an unknown label must not confirm a species."""
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, species_id, is_hidden, manual_tagged
            )
            VALUES
            (
                'rb_nuthatch_real', 'cam1', datetime('now', '-2 hours'), 1, 0.84,
                'Red-breasted Nuthatch', 'Red-breasted Nuthatch', 'Sitta canadensis', 7100, 0, 0
            ),
            (
                'rb_nuthatch_ambiguous', 'cam1', datetime('now', '-1 hour'), 1, 0.40,
                'Red-breasted Nuthatch', 'Unknown Bird', 'Sitta canadensis', 7100, 0, 1
            )
            """
        )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        by_species = {item["display_name"]: item for item in res.json()["items"]}
        assert "Red-breasted Nuthatch" in by_species
        assert by_species["Red-breasted Nuthatch"]["frigate_event"] == "rb_nuthatch_real"


@pytest.mark.asyncio
async def test_durable_history_matches_cross_tier_species_keys():
    """Synthesized canonical keys match sealed daily totals and lost captures across key tiers."""
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, species_id, taxa_id, is_hidden, manual_tagged
            )
            VALUES
            (
                'goldfinch_now', 'cam1', datetime('now', '-2 hours'), 1, 0.91,
                'European Goldfinch', 'European Goldfinch', 'Carduelis carduelis', 7200, 4200, 0, 0
            ),
            (
                'bullfinch_now', 'cam1', datetime('now', '-2 hours'), 1, 0.91,
                'Eurasian Bullfinch', 'Eurasian Bullfinch', 'Pyrrhula pyrrhula', 7201, 4201, 0, 0
            )
            """
        )
        await db.execute(
            """
            INSERT INTO daily_totals_days (day, sealed_at, complete)
            VALUES (date('now', '-22 days'), datetime('now', '-15 days'), 1)
            """
        )
        # Sealed row keyed only by taxon:<taxa_id> with localized display_name and NULL ids/scientific_name.
        await db.execute(
            """
            INSERT INTO species_daily_totals (
                day, species_key, species_id, taxa_id, scientific_name, common_name,
                display_name, capture_count, visit_count
            )
            VALUES (
                date('now', '-22 days'), 'taxon:4200', NULL, NULL, NULL,
                NULL, 'Stieglitz', 6, 2
            )
            """
        )
        # Lost capture keyed only by name:<scientific_name> with localized display_name and NULL ids/scientific_name.
        await db.execute(
            """
            INSERT INTO lost_captures (
                frigate_event, detection_time, species_key, species_id, taxa_id,
                scientific_name, common_name, display_name, lost_at
            )
            VALUES (
                'bullfinch_old', datetime('now', '-22 days'), 'name:pyrrhula pyrrhula', NULL, NULL,
                NULL, NULL, 'Gimpel', datetime('now', '-21 days')
            )
            """
        )
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/events/new-species")
        assert res.status_code == 200
        names = {item["display_name"] for item in res.json()["items"]}
        assert "European Goldfinch" not in names
        assert "Eurasian Bullfinch" not in names
