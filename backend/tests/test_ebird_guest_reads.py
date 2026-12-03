"""eBird reads spend the owner's eBird key, so a visitor gets the feeder's area and nothing else.

`GET /api/ebird/nearby` and `GET /api/ebird/notable` are public reads when public access is on. A
visitor searches around the location the owner shares, at the shared precision, however the query
string is written, and is held to the guest rate limit like the other public reads. The owner may
search elsewhere, but only at a real coordinate.

The species read also asks eBird for reports it has not reviewed yet (#1173). Notable nearby lists
them, so a species opened from that list must not come back empty while its reports wait for review.
"""

import httpx
import pytest
import pytest_asyncio

from app.auth import create_access_token
from app.config import settings
from app.main import app
from app.routers import ebird as ebird_router
from app.services.ebird_service import EbirdService

OWNER = "owner"


@pytest.fixture(autouse=True)
def public_instance_with_ebird(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.auth, "username", OWNER)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "location_precision", "approximate")
    monkeypatch.setattr(settings.ebird, "enabled", True)
    monkeypatch.setattr(settings.ebird, "api_key", "test-key")
    monkeypatch.setattr(settings.location, "latitude", 51.50721895)
    monkeypatch.setattr(settings.location, "longitude", -0.1275542)


@pytest.fixture
def searches(monkeypatch) -> list[dict]:
    seen: list[dict] = []

    async def fake_observations(**kwargs):
        seen.append(kwargs)
        return []

    async def no_species_code(_name, locale=None):
        return None

    monkeypatch.setattr(ebird_router.ebird_service, "get_recent_observations", fake_observations)
    monkeypatch.setattr(ebird_router.ebird_service, "resolve_species_code", no_species_code)
    return seen


@pytest_asyncio.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


def _owner_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(OWNER)}"}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/ebird/nearby", "/api/ebird/notable"])
async def test_a_guest_search_stays_on_the_shared_location_whatever_coordinates_it_sends(client, searches, path):
    response = await client.get(path, params={"lat": -33.8688, "lng": 151.2093})

    assert response.status_code == 200, response.text
    (search,) = searches
    assert (search["lat"], search["lng"]) == (pytest.approx(51.5), pytest.approx(-0.1))


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/ebird/nearby", "/api/ebird/notable"])
async def test_the_owner_may_search_another_place(client, searches, path):
    response = await client.get(path, params={"lat": -33.8688, "lng": 151.2093}, headers=_owner_headers())

    assert response.status_code == 200, response.text
    (search,) = searches
    assert (search["lat"], search["lng"]) == (pytest.approx(-33.8688), pytest.approx(151.2093))


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/ebird/nearby", "/api/ebird/notable"])
@pytest.mark.parametrize("coordinates", [{"lat": 91, "lng": 0}, {"lat": -90.5, "lng": 0}, {"lat": 0, "lng": 180.1}])
async def test_an_owner_search_off_the_globe_is_refused_before_ebird_is_asked(client, searches, path, coordinates):
    response = await client.get(path, params=coordinates, headers=_owner_headers())

    assert response.status_code == 422
    assert searches == []


@pytest.fixture
def enforced_guest_limit(monkeypatch):
    from app.ratelimit import limiter

    limiter._storage.reset()
    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(settings.public_access, "rate_limit_per_minute", 2)
    yield
    limiter._storage.reset()


@pytest.mark.asyncio
@pytest.mark.usefixtures("enforced_guest_limit")
@pytest.mark.parametrize("path", ["/api/ebird/nearby", "/api/ebird/notable"])
async def test_guest_ebird_reads_are_held_to_the_guest_rate_limit(client, searches, path):
    statuses = [(await client.get(path)).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]

    # The owner's own budget is separate and far larger.
    owner = await client.get(path, headers=_owner_headers())
    assert owner.status_code == 200
    assert len(searches) == 3


def _recording_service(requests: list[httpx.Request]) -> EbirdService:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/ref/taxa-locales/ebird"):
            return httpx.Response(200, json=[{"code": "en"}, {"code": "pt_BR"}, {"code": "pt_PT"}])
        if request.url.path.endswith("/ref/taxonomy/ebird"):
            return httpx.Response(
                200, json=[{"speciesCode": "cacgoo1", "comName": "Cackling Goose", "sciName": "Branta hutchinsii"}]
            )
        return httpx.Response(200, json=[])

    return EbirdService(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_a_species_read_asks_ebird_for_unreviewed_reports_too(monkeypatch):
    monkeypatch.setattr(settings.ebird, "locale", "en")
    requests: list[httpx.Request] = []

    await _recording_service(requests).get_recent_observations(
        lat=51.5, lng=-0.1, dist_km=25, back_days=14, max_results=50, species_code="cacgoo1", include_provisional=True
    )

    (search,) = [request for request in requests if "/data/obs/" in request.url.path]
    assert search.url.path.endswith("/data/obs/geo/recent/cacgoo1")
    assert search.url.params["includeProvisional"] == "true"


@pytest.mark.asyncio
async def test_a_species_read_is_named_in_the_ebird_locale_the_owner_chose(monkeypatch):
    # eBird names species on observation reads from `sppLocale`, and publishes Portuguese only regionally.
    monkeypatch.setattr(settings.ebird, "locale", "pt")
    requests: list[httpx.Request] = []

    await _recording_service(requests).get_recent_observations(
        lat=51.5, lng=-0.1, dist_km=25, back_days=14, max_results=50, species_code="cacgoo1"
    )

    (search,) = [request for request in requests if "/data/obs/" in request.url.path]
    assert search.url.params["sppLocale"] == "pt_BR"
    assert "locale" not in search.url.params


@pytest.mark.asyncio
async def test_the_species_endpoint_includes_unreviewed_reports(client, monkeypatch):
    seen: list[dict] = []

    async def fake_observations(**kwargs):
        seen.append(kwargs)
        return [
            {"speciesCode": "cacgoo1", "comName": "Cackling Goose", "obsValid": False, "obsReviewed": False},
        ]

    async def code_for(_name, locale=None):
        return "cacgoo1"

    monkeypatch.setattr(ebird_router.ebird_service, "get_recent_observations", fake_observations)
    monkeypatch.setattr(ebird_router.ebird_service, "resolve_species_code", code_for)

    response = await client.get("/api/ebird/nearby", params={"species_name": "Cackling Goose"})

    assert response.status_code == 200, response.text
    assert seen[0]["species_code"] == "cacgoo1"
    assert seen[0]["include_provisional"] is True
    (row,) = response.json()["results"]
    assert (row["obs_valid"], row["obs_reviewed"]) == (False, False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "query", "suffix", "provisional"),
    [
        ("/api/ebird/nearby", {"species_name": "Cackling Goose"}, "/recent/cacgoo1", "true"),
        ("/api/ebird/nearby", {"scientific_name": "Branta hutchinsii"}, "/recent/cacgoo1", "true"),
        ("/api/ebird/nearby", {"species_name": "Unknown species"}, "/recent", "true"),
        ("/api/ebird/nearby", {}, "/recent", None),
        ("/api/ebird/notable", {}, "/recent/notable", None),
    ],
)
async def test_guest_observation_search_stays_local_after_owner_warms_taxonomy_cache(
    client, monkeypatch, path, query, suffix, provisional
):
    monkeypatch.setattr(settings.ebird, "locale", "pt")
    requests: list[httpx.Request] = []
    monkeypatch.setattr(ebird_router, "ebird_service", _recording_service(requests))

    params = {**query, "lat": -33.8688, "lng": 151.2093}
    for headers in (_owner_headers(), {}, {}):
        response = await client.get(path, params=params, headers=headers)
        assert response.status_code == 200, response.text

    searches = [r for r in requests if r.url.path.startswith("/v2/data/obs/geo")]
    assert [r.url.path for r in searches] == [f"/v2/data/obs/geo{suffix}"] * 3
    assert [(r.url.params["lat"], r.url.params["lng"]) for r in searches] == [
        ("-33.8688", "151.2093"),
        ("51.5", "-0.1"),
        ("51.5", "-0.1"),
    ]
    for search in searches:
        assert search.url.host == "api.ebird.org"
        assert search.headers["X-eBirdApiToken"] == "test-key"
        assert search.url.params.get("includeProvisional") == provisional
        assert search.url.params.get("sppLocale") == ("pt_BR" if suffix.endswith("cacgoo1") else None)


@pytest.mark.asyncio
async def test_invalid_owner_coordinates_do_not_call_even_the_species_lookup(client, monkeypatch):
    requests: list[httpx.Request] = []
    monkeypatch.setattr(ebird_router, "ebird_service", _recording_service(requests))

    response = await client.get(
        "/api/ebird/nearby", params={"species_name": "Cackling Goose", "lat": 91, "lng": 0}, headers=_owner_headers()
    )

    assert response.status_code == 422
    assert requests == []
