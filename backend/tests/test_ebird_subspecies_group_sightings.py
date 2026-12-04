"""A species card opened on an eBird subspecies group lists the species' recent sightings (#1173).

Notable nearby lists reports at the level the birder entered them, such as "Fox Sparrow (Red)",
an identifiable subspecies group (ISSF) with its own code. eBird's recent-sightings read for one
species answers at the species level: asked for the group's code it returns nothing, while the
species' code returns every Fox Sparrow, groups included. eBird's taxonomy names that species in
the group's `reportAs`, so the read asks for it.

The taxonomy uses the codes from eBird's `/ref/taxonomy/ebird`. The sighting fixtures use
the shape of its `/data/obs` observations.
"""

from datetime import timedelta

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.main import app
from app.routers import ebird as ebird_router
from app.services import ebird_service
from app.services.ebird_service import EbirdService

TAXONOMY = [
    {
        "sciName": "Passerella iliaca",
        "comName": "Fox Sparrow",
        "speciesCode": "foxspa",
        "category": "species",
        "taxonOrder": 33290.0,
        "bandingCodes": ["FOSP"],
        "comNameCodes": [],
        "sciNameCodes": ["PAIL"],
        "order": "Passeriformes",
        "familyCode": "passer1",
        "familyComName": "New World Sparrows",
        "familySciName": "Passerellidae",
    },
    {
        "sciName": "Passerella iliaca iliaca/zaboria",
        "comName": "Fox Sparrow (Red)",
        "speciesCode": "foxsp1",
        "category": "issf",
        "taxonOrder": 33291.0,
        "bandingCodes": [],
        "comNameCodes": [],
        "sciNameCodes": [],
        "order": "Passeriformes",
        "familyCode": "passer1",
        "familyComName": "New World Sparrows",
        "familySciName": "Passerellidae",
        "reportAs": "foxspa",
    },
    {
        "sciName": "Melanerpes erythrocephalus",
        "comName": "Red-headed Woodpecker",
        "speciesCode": "rehwoo",
        "category": "species",
        "taxonOrder": 13041.0,
        "bandingCodes": ["RHWO"],
        "comNameCodes": [],
        "sciNameCodes": ["MEER"],
        "order": "Piciformes",
        "familyCode": "picida1",
        "familyComName": "Woodpeckers",
        "familySciName": "Picidae",
    },
]

#: What eBird returns for the species: the group's report and a plain species-level one.
FOX_SPARROW_REPORTS = [
    {
        "speciesCode": "foxsp1",
        "comName": "Fox Sparrow (Red)",
        "sciName": "Passerella iliaca iliaca/zaboria",
        "locId": "L1000001",
        "locName": "Cascade Hills Country Club",
        "obsDt": "2026-12-02 15:45",
        "howMany": 8,
        "lat": 42.948,
        "lng": -85.578,
        "obsValid": True,
        "obsReviewed": True,
        "locationPrivate": False,
        "subId": "S100000001",
    },
    {
        "speciesCode": "foxspa",
        "comName": "Fox Sparrow",
        "sciName": "Passerella iliaca",
        "locId": "L1000002",
        "locName": "Millennium Park",
        "obsDt": "2026-12-01 12:27",
        "howMany": 1,
        "lat": 42.94,
        "lng": -85.74,
        "obsValid": False,
        "obsReviewed": False,
        "locationPrivate": False,
        "subId": "S100000002",
    },
]


@pytest.fixture(autouse=True)
def ebird_against_a_recorded_ebird(monkeypatch) -> list[httpx.Request]:
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "location_precision", "approximate")
    monkeypatch.setattr(settings.ebird, "enabled", True)
    monkeypatch.setattr(settings.ebird, "api_key", "test-key")
    monkeypatch.setattr(settings.ebird, "locale", "en")
    monkeypatch.setattr(settings.location, "latitude", 42.9071239)
    monkeypatch.setattr(settings.location, "longitude", -85.7944529)

    requests: list[httpx.Request] = []

    def ebird(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/ref/taxa-locales/ebird"):
            return httpx.Response(200, json=[{"code": "en"}])
        if path.endswith("/ref/taxonomy/ebird"):
            return httpx.Response(200, json=TAXONOMY)
        if path.endswith("/data/obs/geo/recent/foxspa"):
            return httpx.Response(200, json=FOX_SPARROW_REPORTS)
        # A group's code, like any code eBird does not answer for, finds nothing.
        return httpx.Response(200, json=[])

    monkeypatch.setattr(ebird_router, "ebird_service", EbirdService(transport=httpx.MockTransport(ebird)))
    return requests


@pytest_asyncio.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


def _sighting_reads(requests: list[httpx.Request]) -> list[httpx.Request]:
    return [request for request in requests if "/data/obs/" in request.url.path]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"species_name": "Fox Sparrow (Red)"},
        {"species_name": "Fox Sparrow (Red)", "scientific_name": "Passerella iliaca iliaca/zaboria"},
        {"scientific_name": "Passerella iliaca iliaca/zaboria"},
        # The card opened from Notable nearby passes the code that report carried.
        {"species_name": "Fox Sparrow (Red)", "species_code": "foxsp1"},
    ],
)
async def test_a_subspecies_group_lists_its_species_recent_sightings(client, ebird_against_a_recorded_ebird, params):
    response = await client.get("/api/ebird/nearby", params=params)

    assert response.status_code == 200, response.text
    body = response.json()
    (read,) = _sighting_reads(ebird_against_a_recorded_ebird)
    assert read.url.path.endswith("/data/obs/geo/recent/foxspa")
    assert read.url.params["includeProvisional"] == "true"
    assert body["species_code"] == "foxspa"
    assert body["warning"] is None
    assert [row["location_name"] for row in body["results"]] == ["Cascade Hills Country Club", "Millennium Park"]


@pytest.mark.asyncio
async def test_a_given_code_is_used_without_resolving_the_name_again(client, ebird_against_a_recorded_ebird):
    # A name eBird's taxonomy does not hold, as a translated or edited one might be.
    response = await client.get("/api/ebird/nearby", params={"species_name": "Rotfuchsammer", "species_code": "foxspa"})

    assert response.status_code == 200, response.text
    (read,) = _sighting_reads(ebird_against_a_recorded_ebird)
    assert read.url.path.endswith("/data/obs/geo/recent/foxspa")
    assert response.json()["warning"] is None


@pytest.mark.asyncio
async def test_direct_codes_refresh_the_species_mapping_when_taxonomy_expires(
    client, ebird_against_a_recorded_ebird, monkeypatch
):
    for request_number in range(2):
        if request_number:
            monkeypatch.setattr(ebird_service, "TAXONOMY_CACHE_TTL", timedelta(0))
        response = await client.get("/api/ebird/nearby", params={"species_code": "foxsp1"})
        assert response.status_code == 200, response.text
        assert response.json()["species_code"] == "foxspa"
    assert sum(request.url.path.endswith("/ref/taxonomy/ebird") for request in ebird_against_a_recorded_ebird) == 2


@pytest.mark.asyncio
async def test_a_species_code_is_searched_as_it_is(client, ebird_against_a_recorded_ebird):
    response = await client.get("/api/ebird/nearby", params={"species_name": "Red-headed Woodpecker"})

    assert response.status_code == 200, response.text
    (read,) = _sighting_reads(ebird_against_a_recorded_ebird)
    assert read.url.path.endswith("/data/obs/geo/recent/rehwoo")


@pytest.mark.asyncio
async def test_a_guest_passing_a_code_still_searches_the_shared_location(client, ebird_against_a_recorded_ebird):
    response = await client.get("/api/ebird/nearby", params={"species_code": "foxsp1", "lat": -33.86, "lng": 151.2})

    assert response.status_code == 200, response.text
    (read,) = _sighting_reads(ebird_against_a_recorded_ebird)
    assert (float(read.url.params["lat"]), float(read.url.params["lng"])) == (pytest.approx(42.9), pytest.approx(-85.8))


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["FOXSPA", "fox spa", "../obs", "a" * 13, ""])
async def test_a_code_that_is_not_an_ebird_code_is_refused_before_ebird_is_asked(
    client, ebird_against_a_recorded_ebird, code
):
    response = await client.get("/api/ebird/nearby", params={"species_code": code})

    assert response.status_code == 422
    assert _sighting_reads(ebird_against_a_recorded_ebird) == []


@pytest.mark.asyncio
async def test_nearby_sightings_carry_validated_checklist_and_location_ids(client, ebird_against_a_recorded_ebird):
    response = await client.get("/api/ebird/nearby", params={"species_code": "foxsp1"})

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [(item["checklist_id"], item["location_id"]) for item in results] == [
        ("S100000001", "L1000001"),
        ("S100000002", "L1000002"),
    ]


def test_simplify_observations_drops_malformed_checklist_and_location_ids():
    service = EbirdService()
    simplified = service.simplify_observations(
        [
            {
                "speciesCode": "snogoo",
                "comName": "Snow Goose",
                "sciName": "Anser caerulescens",
                "obsDt": "2026-12-03 16:06",
                "locName": "Myers Lake Park",
                "howMany": 1,
                "lat": 43.1,
                "lng": -85.5,
                "obsValid": True,
                "obsReviewed": True,
                "subId": " S414825703 ",
                "locId": "L12345",
            },
            {
                "speciesCode": "snogoo",
                "comName": "Snow Goose",
                "sciName": "Anser caerulescens",
                "obsDt": "2026-12-03 15:00",
                "locName": "Injected",
                "subId": "S123/../../evil",
                "locId": "javascript:alert(1)",
            },
            {
                "speciesCode": "snogoo",
                "comName": "Snow Goose",
                "sciName": "Anser caerulescens",
                "obsDt": "2026-12-03 14:00",
                "locName": "Lowercase",
                "subId": "s414825703",
                "locId": "",
            },
        ]
    )

    assert simplified[0]["checklist_id"] == "S414825703"
    assert simplified[0]["location_id"] == "L12345"
    assert simplified[1]["checklist_id"] is None
    assert simplified[1]["location_id"] is None
    assert simplified[2]["checklist_id"] is None
    assert simplified[2]["location_id"] is None
