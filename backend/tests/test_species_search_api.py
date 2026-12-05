from unittest.mock import AsyncMock, patch
import uuid

import httpx
import pytest
import pytest_asyncio

from app.main import app
from app.config import settings
from app.config_models import BlockedSpeciesEntry
from app.database import get_db

pytestmark = pytest.mark.usefixtures("history_pool")


class _MockClassifier:
    def __init__(self, labels: list[str]) -> None:
        self.labels = labels


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def reset_auth_config():
    original_auth_enabled = settings.auth.enabled
    original_public_enabled = settings.public_access.enabled
    yield
    settings.auth.enabled = original_auth_enabled
    settings.public_access.enabled = original_public_enabled


def _feeder_history(labels: list[str]):
    """The species this feeder has recorded, most captures first, without other tests' stored visits."""
    return patch(
        "app.repositories.species_repository.SpeciesRepository.most_detected_labels",
        new=AsyncMock(return_value=labels),
    )


@pytest.mark.asyncio
async def test_species_search_hydrates_missing_taxonomy_with_localized_common_name(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    label = f"test-species-{uuid.uuid4().hex[:10]}"
    scientific_name = f"Testus species {uuid.uuid4().hex[:6]}"
    common_name = f"Test Common {uuid.uuid4().hex[:6]}"
    localized_common = f"Prueba Comun {uuid.uuid4().hex[:6]}"

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier([])),
        _feeder_history([label]),
        patch(
            "app.routers.species.taxonomy_service.get_names",
            new=AsyncMock(
                return_value={"scientific_name": scientific_name, "common_name": common_name, "taxa_id": 1234}
            ),
        ) as mock_get_names,
        patch(
            "app.routers.species.taxonomy_service.get_localized_common_name",
            new=AsyncMock(return_value=localized_common),
        ) as mock_localized,
    ):
        response = await client.get(
            "/api/species/search?q=&limit=20&hydrate_missing=true",
            headers={"Accept-Language": "es"},
        )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["id"] == label
    assert payload[0]["scientific_name"] == scientific_name
    assert payload[0]["common_name"] == localized_common
    mock_get_names.assert_awaited_once_with(label)
    mock_localized.assert_awaited_once_with(1234, "es")


@pytest.mark.asyncio
async def test_species_search_without_hydration_keeps_missing_names_and_skips_lookup(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    label = f"test-species-{uuid.uuid4().hex[:10]}"

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier([])),
        _feeder_history([label]),
        patch(
            "app.routers.species.taxonomy_service.get_names",
            new=AsyncMock(
                return_value={"scientific_name": "Cyanistes caeruleus", "common_name": "Blue Tit", "taxa_id": 1234}
            ),
        ) as mock_get_names,
    ):
        response = await client.get("/api/species/search?q=&limit=20")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["id"] == label
    assert payload[0]["scientific_name"] is None
    assert payload[0]["common_name"] is None
    mock_get_names.assert_not_awaited()


@pytest.mark.asyncio
async def test_species_search_hydration_failure_is_non_fatal(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    label = f"test-species-{uuid.uuid4().hex[:10]}"

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier([])),
        _feeder_history([label]),
        patch(
            "app.routers.species.taxonomy_service.get_names",
            new=AsyncMock(side_effect=RuntimeError("taxonomy unavailable")),
        ) as mock_get_names,
    ):
        response = await client.get("/api/species/search?q=&limit=20&hydrate_missing=true")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["id"] == label
    assert payload[0]["scientific_name"] is None
    assert payload[0]["common_name"] is None
    mock_get_names.assert_awaited_once_with(label)


@pytest.mark.asyncio
async def test_species_search_hydration_strips_parenthetical_classifier_suffix(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    label = "Cassin's Finch (Adult Male)"

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier([])),
        _feeder_history([label]),
        patch(
            "app.routers.species.taxonomy_service.get_names",
            new=AsyncMock(
                return_value={
                    "scientific_name": "Haemorhous cassinii",
                    "common_name": "Cassin's Finch",
                    "taxa_id": 4567,
                }
            ),
        ) as mock_get_names,
    ):
        response = await client.get("/api/species/search?q=&limit=20&hydrate_missing=true")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["id"] == label
    assert payload[0]["scientific_name"] == "Haemorhous cassinii"
    assert payload[0]["common_name"] == "Cassin's Finch"
    mock_get_names.assert_awaited_once_with("Cassin's Finch")


@pytest.mark.asyncio
async def test_species_search_deduplicates_classifier_alias_labels_to_one_canonical_species(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    taxa_id = 145252

    async with get_db() as db:
        await db.execute(
            "INSERT OR REPLACE INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
            ("Parus major", "Great Tit", taxa_id),
        )
        await db.commit()

    labels = [
        "Great tit",
        "Great tit (Parus major)",
        "Parus major (Great tit)",
    ]

    try:
        with patch("app.routers.species.get_classifier", return_value=_MockClassifier(labels)):
            response = await client.get("/api/species/search?q=great&limit=20")

        assert response.status_code == 200, response.text
        payload = response.json()
        # Assert about the species under test rather than the size of the whole
        # payload: taxonomy cached by earlier tests can also match this query.
        matches = [item for item in payload if item["scientific_name"] == "Parus major"]
        assert len(matches) == 1, f"aliases did not collapse to one species: {payload}"
        assert matches[0]["id"] == "Parus major"
        assert matches[0]["common_name"] == "Great Tit"
        assert matches[0]["display_name"] == "Parus major"
        assert matches[0]["taxa_id"] == taxa_id
        assert not [item for item in payload if item["id"] in set(labels)]
    finally:
        async with get_db() as db:
            await db.execute("DELETE FROM taxonomy_cache WHERE taxa_id = ?", (taxa_id,))
            await db.commit()


@pytest.mark.asyncio
async def test_species_search_hides_noncanonical_model_labels(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    labels = [
        "Great tit and allies",
        "Life (life)",
        "Great Tit",
    ]

    with patch("app.routers.species.get_classifier", return_value=_MockClassifier(labels)):
        response = await client.get("/api/species/search?q=great&limit=20")

    assert response.status_code == 200, response.text
    payload = response.json()
    # Assert about these labels rather than the size of the whole payload:
    # taxonomy cached by earlier tests can also match this query.
    ids = [item["id"] for item in payload]
    assert "Great Tit" in ids
    assert "Great tit and allies" not in ids
    assert "Life (life)" not in ids


@pytest.mark.asyncio
async def test_species_search_includes_cached_non_classifier_taxa_for_blocking(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    taxa_id = 558558
    async with get_db() as db:
        await db.execute(
            "INSERT OR REPLACE INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
            ("Dreissena polymorpha", "Zebra Mussel", taxa_id),
        )
        await db.execute(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, is_hidden, manual_tagged,
                scientific_name, common_name, taxa_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?)
            """,
            (
                "2026-04-08 10:00:00",
                1,
                0.91,
                "Zebra Mussel",
                "Zebra Mussel",
                f"evt-{uuid.uuid4().hex[:8]}",
                "feeder",
                "Dreissena polymorpha",
                "Zebra Mussel",
                taxa_id,
            ),
        )
        await db.commit()

    try:
        with patch("app.routers.species.get_classifier", return_value=_MockClassifier(["Great Tit"])):
            response = await client.get("/api/species/search?q=zebra&limit=20")

        assert response.status_code == 200, response.text
        payload = response.json()
        assert len(payload) == 1
        assert payload[0]["scientific_name"] == "Dreissena polymorpha"
        assert payload[0]["common_name"] == "Zebra Mussel"
        assert payload[0]["taxa_id"] == taxa_id
    finally:
        async with get_db() as db:
            await db.execute("DELETE FROM detections WHERE taxa_id = ?", (taxa_id,))
            await db.execute("DELETE FROM taxonomy_cache WHERE taxa_id = ?", (taxa_id,))
            await db.commit()


@pytest.mark.asyncio
async def test_species_search_merges_same_species_when_only_one_source_has_a_taxa_id(
    client: httpx.AsyncClient,
):
    """One species must not appear twice because a taxa id resolved for only one source.

    Classifier labels and stored detection labels are both searched. When the same
    taxon resolves with a taxa id from one and without from the other, the picker
    showed two identical rows, both marked as already blocked.
    """
    settings.auth.enabled = False
    settings.public_access.enabled = False

    resolved = {
        "Rattus": ("Rattus", "Old World Rats", 44436),
        "Old World Rats (Rattus rattus)": ("Rattus", "Old World Rats", None),
    }

    async def fake_lookup(_db, *, label: str, lang: str):
        return resolved[label]

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier(list(resolved))),
        patch("app.routers.species._lookup_species_search_taxonomy", AsyncMock(side_effect=fake_lookup)),
    ):
        response = await client.get("/api/species/search?q=rat&limit=20")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload) == 1, f"expected one merged species, got {[p['display_name'] for p in payload]}"
    assert payload[0]["scientific_name"] == "Rattus"
    assert payload[0]["taxa_id"] == 44436


@pytest.mark.asyncio
async def test_species_search_db_matches_survive_a_flood_of_label_matches(client: httpx.AsyncClient):
    """A species known only from stored detections stays findable (#311).

    Classifier-label hits were truncated together with repository hits before
    deduplication, so a model whose label list matched the query fifty times
    pushed every detection-derived species out of the payload - and the block
    list can only offer what this search returns.
    """
    settings.auth.enabled = False
    settings.public_access.enabled = False
    flood = [f"Floodfinch variant {i:02d}" for i in range(60)]
    stored_species = f"Promerops cafer {uuid.uuid4().hex[:6]}"

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier(flood)),
        patch(
            "app.repositories.species_repository.SpeciesRepository.search_labels",
            new=AsyncMock(return_value=[stored_species]),
        ),
    ):
        response = await client.get("/api/species/search", params={"q": "f", "limit": 50})

    assert response.status_code == 200
    names = {row["display_name"] for row in response.json()}
    assert stored_species in names
    assert len(response.json()) <= 50


@pytest.mark.asyncio
async def test_species_search_opens_on_only_the_species_this_feeder_has_recorded(client: httpx.AsyncClient):
    """The picker opens on what this feeder has recorded, most captures first, and nothing else (#503, #1175).

    The opening list used to be padded to the limit with model labels never recorded
    here, under "Seen at this feeder" with the same one-click Identify, so a stray click
    recorded a stranger. Hidden captures, Unknown bird and blocked species are not
    "seen" either; the search reaches every other species.
    """
    settings.auth.enabled = False
    settings.public_access.enabled = False
    suffix = uuid.uuid4().hex[:6]
    common = f"Feederbird common {suffix}"
    rare = f"Feederbird rare {suffix}"
    hidden = f"Feederbird hidden {suffix}"
    blocked_by_label = f"Feederbird blocked label {suffix}"
    blocked_by_species = f"Feederbird blocked species {suffix}"
    model_labels = [f"Aaa model label {i:02d}" for i in range(30)]
    rows = (
        [(common, 0)] * 3
        + [(rare, 0)]
        + [(hidden, 1)] * 5
        + [("Unknown Bird", 0)] * 6
        + [(blocked_by_label, 0)] * 4
        + [(blocked_by_species, 0)] * 4
    )

    async with get_db() as db:
        for index, (name, is_hidden) in enumerate(rows):
            await db.execute(
                """
                INSERT INTO detections (
                    detection_time, detection_index, score, display_name, category_name,
                    frigate_event, camera_name, is_hidden, manual_tagged
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    "2026-09-24 10:00:00",
                    index,
                    0.9,
                    name,
                    name,
                    f"evt-1175-{suffix}-{index}",
                    "feeder",
                    is_hidden,
                ),
            )
        await db.commit()

    original_blocked = (settings.classification.blocked_labels, settings.classification.blocked_species)
    settings.classification.blocked_labels = [blocked_by_label]
    settings.classification.blocked_species = [BlockedSpeciesEntry(common_name=blocked_by_species)]
    try:
        with patch(
            "app.routers.species.get_classifier",
            return_value=_MockClassifier([*model_labels, common, rare]),
        ):
            response = await client.get("/api/species/search", params={"q": "", "limit": 100})

        assert response.status_code == 200, response.text
        names = [row["display_name"] for row in response.json()]
        assert names.index(common) < names.index(rare)
        assert not set(model_labels) & set(names), "a label this feeder never recorded was offered as seen"
        for not_seen in (hidden, "Unknown Bird", blocked_by_label, blocked_by_species):
            assert not_seen not in names
        async with get_db() as db:
            async with db.execute("SELECT DISTINCT display_name FROM detections WHERE is_hidden = 0") as cursor:
                recorded = {row[0] for row in await cursor.fetchall()}
        assert set(names) <= recorded
        assert len(names) == len(set(names))
    finally:
        settings.classification.blocked_labels, settings.classification.blocked_species = original_blocked
        async with get_db() as db:
            await db.execute("DELETE FROM detections WHERE frigate_event LIKE ?", (f"evt-1175-{suffix}-%",))
            await db.commit()


@pytest.mark.asyncio
async def test_species_search_opening_list_keeps_the_most_recorded_species_when_there_are_more_than_the_limit(
    client: httpx.AsyncClient,
):
    """A feeder with more species than the limit opens on its most recorded ones, in order; typing finds the rest."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    ranked = [f"Ranked feeder species {i:02d}" for i in range(6)]

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier(["Model only label"])),
        _feeder_history(ranked),
    ):
        response = await client.get("/api/species/search", params={"q": "", "limit": 4})

    assert response.status_code == 200, response.text
    assert [row["display_name"] for row in response.json()] == ranked[:4]


@pytest.mark.asyncio
async def test_species_search_opening_list_fills_the_limit_past_species_it_leaves_out(client: httpx.AsyncClient):
    """Unknown bird and blocked species at the top of the ranking do not shorten the list."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    ranked = ["Unknown Bird", "Blocked feeder species", "Feeder species one", "Feeder species two"]

    original_blocked = settings.classification.blocked_labels
    settings.classification.blocked_labels = ["Blocked feeder species"]
    try:
        with (
            patch("app.routers.species.get_classifier", return_value=_MockClassifier([])),
            _feeder_history(ranked),
        ):
            response = await client.get("/api/species/search", params={"q": "", "limit": 2})
    finally:
        settings.classification.blocked_labels = original_blocked

    assert response.status_code == 200, response.text
    assert [row["display_name"] for row in response.json()] == ["Feeder species one", "Feeder species two"]


@pytest.mark.asyncio
async def test_species_search_opening_list_leaves_out_the_owners_own_unknown_bird_labels(client: httpx.AsyncClient):
    """A label the owner set to mean Unknown bird is no species "seen at this feeder" (#1188)."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    ranked = ["Mystery feeder bird", "Feeder species one"]

    original_unknown = settings.classification.unknown_bird_labels
    settings.classification.unknown_bird_labels = ["Mystery feeder bird"]
    try:
        with (
            patch("app.routers.species.get_classifier", return_value=_MockClassifier([])),
            _feeder_history(ranked),
        ):
            response = await client.get("/api/species/search", params={"q": "", "limit": 20})
    finally:
        settings.classification.unknown_bird_labels = original_unknown

    assert response.status_code == 200, response.text
    assert [row["display_name"] for row in response.json()] == ["Feeder species one"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "blocked_entry",
    [
        BlockedSpeciesEntry(scientific_name="Parus major", taxa_id=145252),
        BlockedSpeciesEntry(taxa_id=145252),
        BlockedSpeciesEntry(common_name="Great Tit"),
    ],
    ids=["scientific-name", "taxon-id", "canonical-common-name"],
)
async def test_species_search_opening_list_leaves_out_a_species_only_hydration_shows_is_blocked(
    client: httpx.AsyncClient,
    blocked_entry: BlockedSpeciesEntry,
):
    """A recorded local name that hydration resolves to a blocked species is not offered (#1188).

    Picking it would only be refused: the owner blocked that species, and the picker
    says what this feeder has seen that can still be named.
    """
    settings.auth.enabled = False
    settings.public_access.enabled = False

    async def fake_lookup(_db, *, label: str, lang: str):
        return (None, None, None)

    async def fake_get_names(label: str):
        if label == "Kohlmeise":
            return {"scientific_name": "Parus major", "common_name": "Great Tit", "taxa_id": 145252}
        return {"scientific_name": label, "common_name": None, "taxa_id": None, "is_not_found": True}

    original_blocked = settings.classification.blocked_species
    settings.classification.blocked_species = [blocked_entry]
    try:
        with (
            patch("app.routers.species.get_classifier", return_value=_MockClassifier([])),
            _feeder_history(["Kohlmeise", "Feeder species one"]),
            patch("app.routers.species._lookup_species_search_taxonomy", AsyncMock(side_effect=fake_lookup)),
            patch("app.routers.species.taxonomy_service.get_names", new=AsyncMock(side_effect=fake_get_names)),
            patch(
                "app.routers.species.taxonomy_service.get_localized_common_name",
                new=AsyncMock(return_value="Kohlmeise"),
            ),
        ):
            response = await client.get(
                "/api/species/search?q=&limit=20&hydrate_missing=true", headers={"Accept-Language": "de"}
            )
    finally:
        settings.classification.blocked_species = original_blocked

    assert response.status_code == 200, response.text
    assert [row["display_name"] for row in response.json()] == ["Feeder species one"]


@pytest.mark.asyncio
async def test_species_search_with_no_feeder_history_opens_empty(client: httpx.AsyncClient):
    """A fresh install has nothing "seen at this feeder": the picker shows its empty state and the search."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    labels = [f"Fresh install label {i:02d}" for i in range(5)]

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier(labels)),
        _feeder_history([]),
    ):
        response = await client.get("/api/species/search", params={"q": "", "limit": 20})

    assert response.status_code == 200, response.text
    assert response.json() == []


@pytest.mark.asyncio
async def test_species_search_still_searches_model_labels_when_typed(client: httpx.AsyncClient):
    """Only the opening list changed: typing still reaches labels this feeder never recorded."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    label = f"Typed model label {uuid.uuid4().hex[:6]}"

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier([label])),
        _feeder_history([]),
    ):
        response = await client.get("/api/species/search", params={"q": "typed model", "limit": 20})

    assert response.status_code == 200, response.text
    assert label in [row["display_name"] for row in response.json()]


@pytest.mark.asyncio
async def test_species_search_does_not_rank_history_for_guests(client: httpx.AsyncClient):
    """Guests may be limited to recent history, and only owners reclassify.

    The feeder ranking counts every stored visit, so a guest's empty query learns
    nothing about what was seen outside their window: it returns no species.
    """
    original_setup = settings.auth.initial_setup_complete
    settings.auth.enabled = True
    settings.auth.initial_setup_complete = True
    settings.public_access.enabled = True
    labels = [f"Guest label {i:02d}" for i in range(3)]
    try:
        with (
            patch("app.routers.species.get_classifier", return_value=_MockClassifier(labels)),
            _feeder_history(["Old visitor seen only last year"]) as ranking,
        ):
            response = await client.get("/api/species/search", params={"q": "", "limit": 20})
    finally:
        settings.auth.initial_setup_complete = original_setup

    assert response.status_code == 200, response.text
    assert response.json() == []
    ranking.assert_not_awaited()


@pytest.mark.asyncio
async def test_species_search_hydration_does_not_leave_two_rows_for_one_species(
    client: httpx.AsyncClient,
):
    """A species must appear once even when only hydration reveals its identity.

    Detection labels keep whatever the model wrote, which can be a local common
    name the taxonomy cache cannot resolve. Hydration fills the scientific name
    after the first dedupe, so another recorded label naming the same species
    survived beside it and the picker showed two identical rows.
    """
    settings.auth.enabled = False
    settings.public_access.enabled = False

    resolved = {
        "Parus major": ("Parus major", "Большая синица", 145252),
        "Большая синица": (None, None, None),
    }

    async def fake_lookup(_db, *, label: str, lang: str):
        return resolved[label]

    async def fake_get_names(_label: str):
        return {"scientific_name": "Parus major", "common_name": "Great Tit", "taxa_id": 145252}

    with (
        patch("app.routers.species.get_classifier", return_value=_MockClassifier([])),
        _feeder_history(["Parus major", "Большая синица"]),
        patch("app.routers.species._lookup_species_search_taxonomy", AsyncMock(side_effect=fake_lookup)),
        patch(
            "app.routers.species.taxonomy_service.get_names",
            new=AsyncMock(side_effect=fake_get_names),
        ),
        patch(
            "app.routers.species.taxonomy_service.get_localized_common_name",
            new=AsyncMock(return_value="Большая синица"),
        ),
    ):
        response = await client.get(
            "/api/species/search?q=&limit=20&hydrate_missing=true",
            headers={"Accept-Language": "ru"},
        )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload) == 1, f"one species was offered twice: {payload}"
    # The row with the fullest taxonomy survives, under the reader's own name.
    assert payload[0] == {
        "id": "Parus major",
        "display_name": "Parus major",
        "scientific_name": "Parus major",
        "common_name": "Большая синица",
        "taxa_id": 145252,
        # The name a block saves is the one the lookup found, not the reader's translation.
        "canonical_common_name": "Great Tit",
    }


def test_dedupe_species_search_results_keeps_order_and_fills_the_survivors_gaps():
    from app.routers.species import _dedupe_species_search_results

    stored_label = {
        "id": "Большая синица",
        "display_name": "Большая синица",
        "scientific_name": "Parus major",
        "common_name": "Большая синица",
        "taxa_id": None,
    }
    other_species = {
        "id": "Cyanistes caeruleus",
        "display_name": "Cyanistes caeruleus",
        "scientific_name": "Cyanistes caeruleus",
        "common_name": "Blue Tit",
        "taxa_id": 144849,
    }
    classifier_label = {
        "id": "Parus major",
        "display_name": "Parus major",
        "scientific_name": "Parus major",
        "common_name": None,
        "taxa_id": 145252,
    }

    results = _dedupe_species_search_results([stored_label, other_species, classifier_label])

    assert results == [
        {
            "id": "Parus major",
            "display_name": "Parus major",
            "scientific_name": "Parus major",
            "common_name": "Большая синица",
            "taxa_id": 145252,
        },
        other_species,
    ]
    assert classifier_label["common_name"] is None, "the inputs are left as they were"


def test_dedupe_species_search_results_leaves_distinct_species_alone():
    from app.routers.species import _dedupe_species_search_results

    rows = [
        {"id": "a", "display_name": "a", "scientific_name": None, "common_name": None, "taxa_id": None},
        {"id": "b", "display_name": "b", "scientific_name": None, "common_name": None, "taxa_id": None},
    ]

    assert _dedupe_species_search_results(rows) == rows
