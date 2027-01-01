"""Naming a page of heard birds costs the same few reads however many species are on it (#1399)."""

import random
from datetime import datetime, timedelta

import aiosqlite
import pytest
import pytest_asyncio

from app.database import get_db
from app.repositories.range_filter_repository import RangeFilterRepository
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.utils import audio_localization

TABLES = ("taxonomy_cache", "taxonomy_translations")


@pytest_asyncio.fixture
async def names_db():
    """An empty database holding the two name tables exactly as the migrations define them."""
    async with get_db() as db:
        async with db.execute(
            "SELECT sql FROM sqlite_master WHERE tbl_name IN (?, ?) AND sql IS NOT NULL ORDER BY type DESC", TABLES
        ) as cursor:
            schema = [row[0] for row in await cursor.fetchall()]
    async with aiosqlite.connect(":memory:") as db:
        for statement in schema:
            await db.execute(statement)
        yield db


async def one_at_a_time(db: aiosqlite.Connection, scientific: str, species: str) -> int | None:
    """What each name resolved to when it was looked up alone: the answer a batch must reproduce."""
    if scientific:
        cached = await taxonomy_service._query_cache(db, scientific)
        if cached and cached.get("taxa_id"):
            return int(cached["taxa_id"])
    if not species:
        return None
    for query in (
        "SELECT taxa_id FROM taxonomy_cache WHERE LOWER(common_name) = LOWER(?) AND taxa_id IS NOT NULL LIMIT 1",
        "SELECT taxa_id FROM taxonomy_translations WHERE LOWER(common_name) = LOWER(?) LIMIT 1",
    ):
        async with db.execute(query, (species,)) as cursor:
            row = await cursor.fetchone()
        if row and row[0]:
            return int(row[0])
    return None


async def add_taxon(db, scientific, common, taxa_id, *, manual=None, missing=False, age_days=0.0):
    await db.execute(
        """INSERT OR IGNORE INTO taxonomy_cache
           (scientific_name, common_name, taxa_id, manual_common_name, is_not_found, last_updated)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (scientific, common, taxa_id, manual, int(missing), str(datetime.now() - timedelta(days=age_days))),
    )


def rows_for(keys) -> list[dict]:
    return [{"scientific_name": scientific, "species": species} for scientific, species in keys]


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", range(60))
async def test_a_batch_names_every_heard_bird_as_looking_it_up_alone_did(names_db, seed):
    rng = random.Random(seed)
    # A small pool of names makes clashes common: one name on several rows, as a scientific name in
    # one and a common or owner's name in another, in different case, and letters SQLite cannot fold.
    pool = ["Parus major", "parus MAJOR", "Great Tit", "GREAT tit", "Mésange", "MÉSANGE", "Синица", "Rook", "Jay", "x"]
    for taxa_id in range(1, rng.randint(2, 14)):
        await add_taxon(
            names_db,
            rng.choice(pool) + rng.choice(["", "", f" {taxa_id}"]),
            rng.choice([*pool, None]),
            rng.choice([taxa_id, taxa_id, None]),
            manual=rng.choice([None, None, *pool]),
            missing=rng.random() < 0.3,
            age_days=taxa_id + rng.choice([0, 400]),
        )
        for language in rng.sample(["de", "fr", "ru"], rng.randint(0, 3)):
            await names_db.execute(
                "INSERT OR IGNORE INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (?, ?, ?)",
                (taxa_id, language, rng.choice(pool)),
            )
    keys = {(rng.choice([*pool, ""]), rng.choice([*pool, ""])) for _ in range(12)}

    named = await audio_localization._identities_for(rows_for(keys), names_db, owner_names=False)

    assert {key: taxa_id for key, (taxa_id, _) in named.items()} == {
        key: await one_at_a_time(names_db, *key) for key in keys
    }


@pytest.mark.asyncio
async def test_more_species_on_a_page_do_not_mean_more_reads(names_db):
    async def reads_for(count: int) -> int:
        statements: list[str] = []
        await names_db.set_trace_callback(statements.append)
        keys = [(f"Genus species{index}", f"Bird {index}") for index in range(count)]
        await audio_localization._identities_for(rows_for(keys), names_db, owner_names=False)
        await names_db.set_trace_callback(None)
        return len(statements)

    assert await reads_for(120) == await reads_for(2)


@pytest.mark.asyncio
async def test_a_page_with_more_species_than_one_statement_takes_is_fully_named(names_db):
    for index in range(1, 1201):
        await add_taxon(names_db, f"Genus species{index}", None, index)
    keys = [(f"genus SPECIES{index}", "") for index in range(1, 1201)]

    named = await audio_localization._identities_for(rows_for(keys), names_db, owner_names=False)

    assert [named[key][0] for key in keys] == list(range(1, 1201))


@pytest.mark.asyncio
async def test_birds_heard_this_year_are_read_from_an_index_not_from_every_stored_call(monkeypatch):
    async with get_db() as db:
        plans: list[str] = []
        execute = db.execute

        def explained(sql, parameters=()):
            plans.append(sql)
            return execute(sql, parameters)

        monkeypatch.setattr(db, "execute", explained)
        await RangeFilterRepository(db).heard_species(datetime.now() - timedelta(days=365))
        async with execute(f"EXPLAIN QUERY PLAN {plans[0]}", ("2026-01-01",)) as cursor:
            plan = " ".join(row[3] for row in await cursor.fetchall())
    assert "COVERING INDEX" in plan
