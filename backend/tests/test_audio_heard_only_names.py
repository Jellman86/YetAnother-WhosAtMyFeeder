"""A species only ever heard is named in the reader's language (#1160).

BirdNET-Go sends `comName` in whatever language it is set to. A species the
camera has never classified has no taxonomy cache row, so the audio names kept
BirdNET-Go's language in every interface language. Its scientific name still
identifies it, and the local catalogue and eBird name store can name it
without the network.
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.main import app
from app.services.localized_names import LocalizedNameStore
from app.services.species_catalog_migrations import upgrade_catalog
from app.services.species_catalog_resolver import SpeciesCatalogResolver
from app.services.species_names import SpeciesLanguageNames, SpeciesNameLookup
from app.utils import audio_localization
from app.utils.audio_localization import localize_audio_detections, localize_audio_species_name

pytestmark = pytest.mark.usefixtures("history_pool")

RAVEN_ID = 7103
TIT_ID = 4201
JACKDAW_ID = 7056
# The garden model's own concept for the jackdaw, filed under the name the catalogue records as a synonym.
OLD_JACKDAW_ID = 21899


def _catalogue(path) -> None:
    upgrade_catalog(path)
    with sqlite3.connect(path) as db:
        for species_id, scientific, provider in (
            (RAVEN_ID, "Corvus corax", "ioc"),
            (TIT_ID, "Lophophanes cristatus", "ioc"),
            (JACKDAW_ID, "Coloeus monedula", "ioc"),
            (OLD_JACKDAW_ID, "Corvus monedula", "google-speciesnet"),
        ):
            db.execute("INSERT INTO species(species_id,rank,status) VALUES (?,'species','accepted')", (species_id,))
            db.execute(
                "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
                "VALUES (?,?,?,'14.2',?)",
                (species_id, provider, scientific, scientific),
            )
        db.execute(
            "INSERT INTO species_aliases(alias,alias_kind,species_id,resolution,source) "
            "VALUES ('Corvus monedula','synonym',?,'resolved','catalogue-of-life')",
            (JACKDAW_ID,),
        )
        db.executemany(
            "INSERT INTO species_names(species_id,language_tag,name,name_kind,preferred,provider,source_release) "
            "VALUES (?,?,?,'vernacular',1,'ioc','14.2')",
            [
                (RAVEN_ID, "en", "Northern Raven"),
                (RAVEN_ID, "ru", "Ворон"),
                (RAVEN_ID, "zh", "渡鸦"),
                (TIT_ID, "en", "Crested Tit"),
                (TIT_ID, "ru", "Хохлатая синица"),
                (JACKDAW_ID, "en", "Western Jackdaw"),
                (JACKDAW_ID, "ru", "Галка"),
                (JACKDAW_ID, "de", "Dohle"),
                (OLD_JACKDAW_ID, "en", "eurasian jackdaw"),
            ],
        )


class _CountingLookup(SpeciesNameLookup):
    def __init__(self, path) -> None:
        super().__init__(path)
        self.calls: list[set[int]] = []
        self.other_name_calls: list[set[int]] = []

    def language_names(self, species_ids, *, language, owner_names=True):
        wanted = set(species_ids)
        self.calls.append(wanted)
        return super().language_names(wanted, language=language, owner_names=owner_names)

    def other_names(self, species_ids):
        wanted = set(species_ids)
        self.other_name_calls.append(wanted)
        return super().other_names(wanted)


@pytest.fixture
def local_names(tmp_path, monkeypatch):
    """The catalogue and eBird store the helper reads, on files this test owns."""
    path = tmp_path / "catalog.db"
    _catalogue(path)
    lookup = _CountingLookup(path)
    store = LocalizedNameStore(tmp_path / "species_names.db")
    store.upsert_many("pl", [("Corvus corax", "Kruk")])
    monkeypatch.setattr(audio_localization, "species_catalog_resolver", SpeciesCatalogResolver(path))
    monkeypatch.setattr(audio_localization, "species_name_lookup", lookup)
    monkeypatch.setattr(audio_localization, "localized_names", store)
    return lookup


@pytest_asyncio.fixture
async def empty_taxonomy():
    async with get_db() as db:
        for table in ("audio_detections", "taxonomy_translations", "taxonomy_cache"):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()


def test_the_catalogue_reads_every_species_names_for_a_language_in_one_batch(tmp_path):
    path = tmp_path / "catalog.db"
    _catalogue(path)

    names = SpeciesNameLookup(path).language_names([RAVEN_ID, TIT_ID, 99], language="zh")

    assert names == {
        RAVEN_ID: SpeciesLanguageNames(
            in_language="渡鸦",
            stand_in="Northern Raven",
            recorded=frozenset({"northern raven", "ворон", "渡鸦"}),
        ),
        TIT_ID: SpeciesLanguageNames(
            in_language=None,
            stand_in="Crested Tit",
            recorded=frozenset({"crested tit", "хохлатая синица"}),
        ),
    }


def test_an_owner_rename_is_the_name_in_every_language(tmp_path):
    path = tmp_path / "catalog.db"
    _catalogue(path)
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO species_name_overrides(species_id,language_tag,name) VALUES (?,'',?)",
            (RAVEN_ID, "Our Raven"),
        )

    names = SpeciesNameLookup(path).language_names([RAVEN_ID], language="zh")

    assert names[RAVEN_ID].in_language == "Our Raven"


def test_an_unreadable_catalogue_names_nothing(tmp_path):
    assert SpeciesNameLookup(tmp_path / "absent.db").language_names([RAVEN_ID], language="en") == {}


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("en", "Northern Raven"),
        ("zh", "渡鸦"),
        ("ru", "Ворон"),
        # The catalogue has no Polish, so the eBird store the owner pulled names it.
        ("pl", "Kruk"),
    ],
)
async def test_a_heard_only_species_is_named_from_its_scientific_name(local_names, language, expected):
    rows = [{"species": "Ворон", "scientific_name": "Corvus corax"}]

    await localize_audio_detections(rows, language)

    assert rows[0]["species"] == expected


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_english_stands_in_when_neither_store_has_the_language(local_names):
    rows = [{"species": "Хохлатая синица", "scientific_name": "Lophophanes cristatus"}]

    await localize_audio_detections(rows, "pl")

    assert rows[0]["species"] == "Crested Tit"


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_a_name_no_store_recognises_is_kept_when_its_language_has_no_name(local_names):
    """BirdNET-Go set to Polish: its own Polish name is better than an English stand-in."""
    rows = [{"species": "Czubatka", "scientific_name": "Lophophanes cristatus"}]

    await localize_audio_detections(rows, "pl")

    assert rows[0]["species"] == "Czubatka"


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_a_scientific_name_no_store_holds_keeps_the_stored_name(local_names):
    rows = [{"species": "Неведомая птица", "scientific_name": "Avis ignota"}]

    await localize_audio_detections(rows, "en")

    assert rows[0]["species"] == "Неведомая птица"


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_the_taxonomy_cache_still_wins_when_it_names_the_species(local_names):
    async with get_db() as db:
        await db.execute(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id, is_not_found, last_updated)"
            " VALUES ('Corvus corax', 'Common Raven', 8010, 0, CURRENT_TIMESTAMP)"
        )
        await db.commit()
    rows = [{"species": "Ворон", "scientific_name": "Corvus corax"}]

    await localize_audio_detections(rows, "en")

    assert rows[0]["species"] == "Common Raven"


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_a_translation_matched_by_the_stored_name_still_wins(local_names):
    async with get_db() as db:
        await db.execute(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id, is_not_found, last_updated)"
            " VALUES ('Corvus corax', 'Common Raven', 8010, 0, CURRENT_TIMESTAMP)"
        )
        await db.execute(
            "INSERT INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (8010, 'ru', 'Ворон')"
        )
        await db.commit()
    rows = [{"species": "Ворон", "scientific_name": None}]

    await localize_audio_detections(rows, "en")

    assert rows[0]["species"] == "Common Raven"


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_a_page_of_heard_calls_reads_the_catalogue_once(local_names):
    rows = [
        {"species": name, "scientific_name": scientific}
        for _ in range(50)
        for name, scientific in (("Ворон", "Corvus corax"), ("Хохлатая синица", "Lophophanes cristatus"))
    ]

    await localize_audio_detections(rows, "zh")

    assert local_names.calls == [{RAVEN_ID, TIT_ID}]
    assert {row["species"] for row in rows} == {"渡鸦", "Crested Tit"}


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_an_event_heard_species_is_named_from_its_scientific_name(local_names):
    async with get_db() as db:
        await db.execute(
            "INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, scientific_name)"
            " VALUES (CURRENT_TIMESTAMP, 'Ворон', 0.8, 'mic1', 'Corvus corax')"
        )
        await db.commit()

    assert await localize_audio_species_name("Ворон", "zh") == "渡鸦"
    assert await localize_audio_species_name("Ворон", "en") == "Northern Raven"


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
@pytest.mark.parametrize(
    ("accept_language", "expected"),
    [("en", "Northern Raven"), ("zh-CN,zh;q=0.9", "渡鸦"), ("ru", "Ворон")],
)
async def test_audio_history_names_a_heard_only_raven_in_the_reader_language(
    local_names, monkeypatch, accept_language, expected
):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    stamp = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0, tzinfo=None)
    async with get_db() as db:
        await db.execute(
            """INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, scientific_name)
               VALUES (?, 'Ворон', 0.9, 'Garden Mic', ?, 'Corvus corax')""",
            (stamp.isoformat(sep=" "), json.dumps({"detectionId": 1})),
        )
        await db.commit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/audio/history", params={"days": 2}, headers={"Accept-Language": accept_language}
        )

    assert response.status_code == 200, response.text
    assert [item["species"] for item in response.json()["items"]] == [expected]


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_the_ebird_store_is_read_under_the_regional_locale_the_owner_configured(
    local_names, tmp_path, monkeypatch
):
    store = LocalizedNameStore(tmp_path / "regional_names.db")
    store.upsert_many("pt_BR", [("Lophophanes cristatus", "chapim-de-crista")])
    monkeypatch.setattr(audio_localization, "localized_names", store)
    monkeypatch.setattr(settings.ebird, "locale", "pt_BR")
    rows = [{"species": "Хохлатая синица", "scientific_name": "Lophophanes cristatus"}]

    await localize_audio_detections(rows, "pt")

    assert rows[0]["species"] == "chapim-de-crista"


async def _store_heard_raven_and_tit() -> None:
    stamp = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0, tzinfo=None)
    async with get_db() as db:
        await db.executemany(
            """INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, scientific_name)
               VALUES (?, ?, 0.9, 'Garden Mic', ?, ?)""",
            [
                (stamp.isoformat(sep=" "), "Ворон", json.dumps({"detectionId": 1}), "Corvus corax"),
                (stamp.isoformat(sep=" "), "Хохлатая синица", json.dumps({"detectionId": 2}), "Lophophanes cristatus"),
            ],
        )
        await db.commit()


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
@pytest.mark.parametrize(
    ("accept_language", "params", "expected"),
    [
        # The name now shown on the row finds it, in the reader's language.
        ("en", {"search": "northern rav"}, ["Northern Raven"]),
        ("zh", {"search": "渡鸦"}, ["渡鸦"]),
        ("en", {"species": "Northern Raven"}, ["Northern Raven"]),
        # The string BirdNET-Go stored still finds it.
        ("en", {"search": "синица"}, ["Crested Tit"]),
        ("en", {"species": "синица"}, ["Crested Tit"]),
        # The scientific name still finds it.
        ("en", {"search": "corvus"}, ["Northern Raven"]),
        ("en", {"search": "crested"}, ["Crested Tit"]),
        # A name in another language is matched only from three characters, so a short text
        # cannot pull in every species with a name that happens to contain it.
        ("en", {"search": "渡鸦"}, []),
    ],
)
async def test_audio_history_search_finds_a_heard_only_species_by_the_name_it_shows(
    local_names, monkeypatch, accept_language, params, expected
):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    await _store_heard_raven_and_tit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = {"Accept-Language": accept_language}
        history = await client.get("/api/audio/history", params={"days": 2, **params}, headers=headers)
        summary = await client.get("/api/audio/summary", params={"days": 2, **params}, headers=headers)
        heatmap = await client.get("/api/audio/activity-heatmap", params={"days": 2, **params}, headers=headers)

    assert history.status_code == 200, history.text
    assert [item["species"] for item in history.json()["items"]] == expected
    assert summary.status_code == 200, summary.text
    assert summary.json()["total"] == len(expected)
    assert [item["species"] for item in summary.json()["top_species"]] == expected
    assert heatmap.status_code == 200, heatmap.text
    assert heatmap.json()["total_count"] == len(expected)


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_a_history_page_without_a_search_reads_the_catalogue_once(local_names, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    await _store_heard_raven_and_tit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        plain = await client.get("/api/audio/history", params={"days": 2}, headers={"Accept-Language": "en"})
        assert plain.status_code == 200, plain.text
        assert len(local_names.calls) == 1

        searched = await client.get(
            "/api/audio/history", params={"days": 2, "search": "raven"}, headers={"Accept-Language": "en"}
        )
        assert searched.status_code == 200, searched.text
        # One read to match the search and one to name the page.
        assert len(local_names.calls) == 3


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_the_event_list_names_every_event_heard_calls_in_one_catalogue_read(local_names, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.frigate, "camera_audio_mapping", {"heard-cam": "*"})
    base = datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None) - timedelta(hours=2)
    event_ids = [f"evt-heard-only-{index}" for index in range(3)]
    async with get_db() as db:
        await db.execute("DELETE FROM detections WHERE camera_name = 'heard-cam'")
        for index, event_id in enumerate(event_ids):
            stamp = base + timedelta(minutes=20 * index)
            await db.execute(
                """INSERT INTO detections (detection_time, detection_index, score, display_name, category_name,
                       frigate_event, camera_name, is_hidden, manual_tagged, audio_confirmed, audio_species, audio_score)
                   VALUES (?, 1, 0.8, 'Great Tit', 'Great Tit', ?, 'heard-cam', 0, 0, 0, 'Ворон', 0.7)""",
                (stamp.isoformat(sep=" "), event_id),
            )
            await db.executemany(
                """INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, scientific_name)
                   VALUES (?, ?, 0.7, 'mic1', '{}', ?)""",
                [
                    ((stamp - timedelta(seconds=10)).isoformat(sep=" "), "Ворон", "Corvus corax"),
                    ((stamp + timedelta(seconds=10)).isoformat(sep=" "), "Хохлатая синица", "Lophophanes cristatus"),
                ],
            )
        await db.commit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/events", params={"camera": "heard-cam", "limit": 10}, headers={"Accept-Language": "zh"}
        )

    assert response.status_code == 200, response.text
    events = {event["frigate_event"]: event for event in response.json()}
    for event_id in event_ids:
        assert events[event_id]["audio_species"] == "渡鸦"
        assert events[event_id]["audio_context_species"] == ["渡鸦", "Crested Tit"]
    # One read for the events' own heard species and one for every event's nearby calls, not one per event.
    assert len(local_names.calls) == 2


def test_a_species_other_names_include_every_language_and_its_recorded_synonyms(tmp_path):
    path = tmp_path / "catalog.db"
    _catalogue(path)

    names = SpeciesNameLookup(path).other_names([JACKDAW_ID, RAVEN_ID, 99])

    assert names == {
        # Its names in every language, its synonym, and the name recorded under that synonym.
        JACKDAW_ID: frozenset({"western jackdaw", "галка", "dohle", "corvus monedula", "eurasian jackdaw"}),
        RAVEN_ID: frozenset({"northern raven", "ворон", "渡鸦"}),
    }


def test_a_synonym_recorded_for_two_species_names_neither(tmp_path):
    path = tmp_path / "catalog.db"
    _catalogue(path)
    with sqlite3.connect(path) as db:
        # A name the bird list files under two species belongs to neither for sure, and nor do the
        # names recorded under it, so a search must not join the two birds through it.
        db.executemany(
            "INSERT INTO species_aliases(alias,alias_kind,species_id,resolution,source) "
            "VALUES ('Corvus dubius','synonym',?,'resolved','catalogue-of-life')",
            [(JACKDAW_ID,), (RAVEN_ID,)],
        )
        db.execute("INSERT INTO species(species_id,rank,status) VALUES (21900,'species','accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
            "VALUES (21900,'google-speciesnet','Corvus dubius','14.2','Corvus dubius')"
        )
        db.execute(
            "INSERT INTO species_names(species_id,language_tag,name,name_kind,preferred,provider,source_release) "
            "VALUES (21900,'en','dubious crow','vernacular',1,'google-speciesnet','14.2')"
        )

    names = SpeciesNameLookup(path).other_names([JACKDAW_ID, RAVEN_ID])

    assert names[JACKDAW_ID] == frozenset({"western jackdaw", "галка", "dohle", "corvus monedula", "eurasian jackdaw"})
    assert names[RAVEN_ID] == frozenset({"northern raven", "ворон", "渡鸦"})


def test_an_unreadable_catalogue_has_no_other_names(tmp_path):
    assert SpeciesNameLookup(tmp_path / "absent.db").other_names([JACKDAW_ID]) == {}


async def _store_heard_jackdaw_and_raven() -> None:
    stamp = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0, tzinfo=None)
    async with get_db() as db:
        await db.executemany(
            """INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, scientific_name)
               VALUES (?, ?, 0.9, 'Garden Mic', ?, ?)""",
            [
                (stamp.isoformat(sep=" "), "Галка", json.dumps({"detectionId": 11}), "Coloeus monedula"),
                (stamp.isoformat(sep=" "), "Ворон", json.dumps({"detectionId": 12}), "Corvus corax"),
            ],
        )
        await db.commit()


async def _audio_surfaces(params: dict, headers: dict) -> tuple[list[str], int, int]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        history = await client.get("/api/audio/history", params={"days": 2, **params}, headers=headers)
        summary = await client.get("/api/audio/summary", params={"days": 2, **params}, headers=headers)
        heatmap = await client.get("/api/audio/activity-heatmap", params={"days": 2, **params}, headers=headers)
    for response in (history, summary, heatmap):
        assert response.status_code == 200, response.text
    return (
        [item["species"] for item in history.json()["items"]],
        summary.json()["total"],
        heatmap.json()["total_count"],
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
@pytest.mark.parametrize("field", ["search", "species"])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The scientific name, in any case, as the search box already matched it (#1167).
        ("Coloeus monedula", ["Western Jackdaw"]),
        ("corvus corax", ["Northern Raven"]),
        # The shown name and the name BirdNET-Go stored keep working.
        ("Western Jackdaw", ["Western Jackdaw"]),
        ("Галка", ["Western Jackdaw"]),
        # Another name the catalogue records: the name filed under its older genus (#1162), and
        # its name in a language that is neither the reader's nor BirdNET-Go's.
        ("Eurasian Jackdaw", ["Western Jackdaw"]),
        ("dohle", ["Western Jackdaw"]),
        ("ворон", ["Northern Raven"]),
    ],
)
async def test_search_and_species_filter_find_a_call_by_any_name_the_catalogue_records(
    local_names, monkeypatch, field, text, expected
):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    await _store_heard_jackdaw_and_raven()

    names, total, heatmap_total = await _audio_surfaces({field: text}, {"Accept-Language": "en"})

    # What a call is shown as does not change: only what finds it.
    assert names == expected
    assert total == heatmap_total == len(expected)


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
@pytest.mark.parametrize("field", ["search", "species"])
async def test_a_guest_finds_the_same_calls_by_scientific_and_other_names(local_names, monkeypatch, field):
    for key, value in {"enabled": True, "initial_setup_complete": True, "username": "owner"}.items():
        monkeypatch.setattr(settings.auth, key, value)
    for key, value in {
        "enabled": True,
        "historical_days_mode": "custom",
        "show_historical_days": 2,
        "show_audio": True,
        "show_camera_names": True,
    }.items():
        monkeypatch.setattr(settings.public_access, key, value)
    monkeypatch.setattr(settings.frigate, "camera_audio_mapping", {})
    await _store_heard_jackdaw_and_raven()

    for text in ("Coloeus monedula", "Eurasian Jackdaw"):
        names, total, heatmap_total = await _audio_surfaces({field: text}, {"Accept-Language": "en"})
        assert names == ["Western Jackdaw"], text
        assert total == heatmap_total == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("empty_taxonomy")
async def test_other_names_are_read_once_for_every_heard_species(local_names, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    await _store_heard_jackdaw_and_raven()
    await _store_heard_raven_and_tit()

    names, _total, _heatmap = await _audio_surfaces({"search": "jackdaw"}, {"Accept-Language": "en"})

    assert names == ["Western Jackdaw"]
    # One batched read per surface, never one per species.
    assert local_names.other_name_calls == [{JACKDAW_ID, RAVEN_ID, TIT_ID}] * 3
