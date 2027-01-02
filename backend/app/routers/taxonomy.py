"""A taxon's place in the classification, the branch beneath it, and what this install recorded of it."""

import asyncio
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.auth import AuthContext, get_auth_context_with_legacy, require_owner
from app.config import settings
from app.database import get_db
from app.ratelimit import guest_rate_limit
from app.repositories.detection_repository import DetectionRepository
from app.repositories.garden_repository import GardenRepository
from app.services import garden_public
from app.services.species_catalog_resolver import species_catalog_resolver
from app.services.taxon_facts import TaxonFacts, TaxonVisitor, reader_scope, taxon_facts_service
from app.services.taxonomy_tree import Taxon, taxonomy_tree
from app.utils.api_datetime import serialize_api_datetime
from app.utils.language import get_user_language
from app.utils.public_access import public_event_query_bounds

#: Taxa one facts request may ask about: an open level of the tree, not the catalogue.
FACTS_BATCH_LIMIT = 100
#: Taxa one group may open at once. The largest bird family holds about 440 species, with its genera beside them.
BENEATH_LIMIT = 1000
#: Long enough for any common or scientific name; anything longer is not a search.
MAX_SEARCH_QUERY_LENGTH = 100

router = APIRouter()


class TaxonResponse(BaseModel):
    taxon_id: int = Field(..., description="Catalogue identity; for a species it is its species_id")
    rank: str = Field(..., description="kingdom, phylum, class, order, family, genus, species, or an intermediate rank")
    scientific_name: str
    name: Optional[str] = Field(None, description="Common name in the reader's language, else English, when one exists")
    source: Optional[str] = Field(None, description="The pinned source the taxon comes from")
    principal: bool = Field(..., description="False for intermediate ranks a view may collapse")
    parent_id: Optional[int] = None
    species_count: Optional[int] = Field(None, description="Species at or beneath this taxon in the catalogue")
    seen_species: Optional[int] = Field(
        None, description="Species beneath this taxon (or this species) with a detection here, in the reader's window"
    )
    seen_count: Optional[int] = Field(
        None, description="Detections and confirmed Garden captures of those species here, in the reader's window"
    )
    authorship: Optional[str] = Field(
        None, description="The accepted concept's authority and year exactly as the catalogue stores it"
    )


class TaxonLineageResponse(BaseModel):
    lineage: list[TaxonResponse] = Field(..., description="From the root down to the taxon asked for")


class TaxonChildrenResponse(BaseModel):
    parent_id: int
    children: list[TaxonResponse]


class TaxonBeneathResponse(BaseModel):
    parent_id: int
    taxa: list[TaxonResponse] = Field(
        ..., description="Everything beneath the taxon, parents first and siblings in the source's order"
    )


class TaxonSearchHitResponse(BaseModel):
    taxon: TaxonResponse
    matched_name: str = Field(..., description="The common, scientific, or synonym name that matched the query")
    matched_kind: Literal["common", "scientific", "synonym"]


class TaxonSearchResponse(BaseModel):
    query: str
    results: list[TaxonSearchHitResponse]
    truncated: bool = Field(..., description="More taxa matched than the limit returned")


def _response(taxon: Taxon) -> TaxonResponse:
    return TaxonResponse(
        taxon_id=taxon.taxon_id,
        rank=taxon.rank,
        scientific_name=taxon.scientific_name,
        name=taxon.name,
        source=taxon.source,
        principal=taxon.principal,
        parent_id=taxon.parent_id,
        species_count=taxon.species_count,
        seen_species=taxon.seen_species,
        seen_count=taxon.seen_count,
        authorship=taxon.authorship,
    )


async def _seen_here(auth: AuthContext) -> dict[int, int]:
    """Detections and confirmed Garden captures per catalogue identity, in the window the reader may see."""
    bounds = {} if auth.is_owner else public_event_query_bounds()
    async with get_db() as db:
        seen = await DetectionRepository(db).species_identity_counts(**bounds)
        if garden_public.garden_visible(is_owner=auth.is_owner):
            start, end = (None, None) if auth.is_owner else garden_public.guest_history_window(None, None)
            garden = await GardenRepository(db).species_identity_counts(start=start, end=end, status="confirmed")
            for species_id, count in garden.items():
                seen[species_id] = seen.get(species_id, 0) + count
    return seen


@router.get("/taxonomy/search", response_model=TaxonSearchResponse)
@guest_rate_limit()
async def search_taxonomy(
    request: Request,
    response: Response,
    q: str = Query(..., min_length=1, max_length=MAX_SEARCH_QUERY_LENGTH, pattern=r"^[^\x00-\x1f\x7f]+$"),
    root_id: Optional[int] = Query(None, gt=0, lt=2**63, description="Optional subtree root to scope matches to"),
    limit: int = Query(20, ge=1, le=50, description="Maximum number of matching taxa to return"),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
) -> TaxonSearchResponse:
    """Search the family tree by common name, scientific name, or synonym so all queries reach the same taxon."""
    response.headers["Cache-Control"] = "private, no-store"
    if not auth.is_owner and not settings.public_access.enabled:
        raise HTTPException(403, "Public access is switched off.")
    query = q.strip()
    if not query:
        raise HTTPException(422, "Enter a common or scientific name to search.")
    seen = await _seen_here(auth)
    result = await asyncio.to_thread(
        taxonomy_tree.search,
        query,
        language=get_user_language(request),
        root_id=root_id,
        limit=limit,
        seen=seen,
    )
    return TaxonSearchResponse(
        query=query,
        results=[
            TaxonSearchHitResponse(
                taxon=_response(hit.taxon),
                matched_name=hit.matched_name,
                matched_kind=hit.matched_kind,
            )
            for hit in result.hits
        ],
        truncated=result.truncated,
    )


@router.get("/taxonomy/lineage", response_model=TaxonLineageResponse)
@guest_rate_limit()
async def get_species_lineage(
    request: Request,
    scientific_name: str = Query(..., min_length=1, max_length=200),
    rank: Optional[str] = Query(
        None,
        min_length=1,
        max_length=40,
        description="Optional rank for coarser-than-species identifications; defaults to species",
    ),
    kingdom: Optional[str] = Query(
        None,
        min_length=1,
        max_length=60,
        description="Optional kingdom hint to disambiguate cross-kingdom homonyms at higher ranks",
    ),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
) -> TaxonLineageResponse:
    """Where a species or coarser-rank taxon sits, found by scientific name through the catalogue."""
    requested_rank = rank.strip().lower() if rank else None
    if requested_rank is None or requested_rank == "species":
        species_id, _status = await asyncio.to_thread(species_catalog_resolver.resolve_scientific_name, scientific_name)
    else:
        species_id = await asyncio.to_thread(
            taxonomy_tree.resolve_taxon, scientific_name, rank=requested_rank, kingdom=kingdom
        )
    if species_id is None:
        raise HTTPException(status_code=404, detail="Species not in the catalogue")
    seen = await _seen_here(auth)
    lineage = await asyncio.to_thread(taxonomy_tree.lineage, species_id, language=get_user_language(request), seen=seen)
    if not lineage:
        raise HTTPException(status_code=404, detail="Species not in the catalogue")
    return TaxonLineageResponse(lineage=[_response(taxon) for taxon in lineage])


@router.get("/taxonomy/{taxon_id}/lineage", response_model=TaxonLineageResponse)
@guest_rate_limit()
async def get_taxon_lineage(
    request: Request, taxon_id: int, auth: AuthContext = Depends(get_auth_context_with_legacy)
) -> TaxonLineageResponse:
    """Where a taxon sits: every taxon above it, root first, with what was seen here beneath each."""
    seen = await _seen_here(auth)
    lineage = await asyncio.to_thread(taxonomy_tree.lineage, taxon_id, language=get_user_language(request), seen=seen)
    if not lineage:
        raise HTTPException(status_code=404, detail="Taxon not found")
    return TaxonLineageResponse(lineage=[_response(taxon) for taxon in lineage])


@router.get("/taxonomy/{taxon_id}/children", response_model=TaxonChildrenResponse)
@guest_rate_limit()
async def get_taxon_children(
    request: Request,
    taxon_id: int,
    limit: int = Query(500, ge=1, le=5000),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
) -> TaxonChildrenResponse:
    """The taxa directly beneath one, in the source's order, each with the number of species it holds."""
    seen = await _seen_here(auth)
    children = await asyncio.to_thread(
        taxonomy_tree.children, taxon_id, language=get_user_language(request), limit=limit, seen=seen
    )
    return TaxonChildrenResponse(parent_id=taxon_id, children=[_response(taxon) for taxon in children])


@router.get("/taxonomy/{taxon_id}/beneath", response_model=TaxonBeneathResponse)
@guest_rate_limit()
async def get_taxa_beneath(
    request: Request, taxon_id: int, auth: AuthContext = Depends(get_auth_context_with_legacy)
) -> TaxonBeneathResponse:
    """Everything the catalogue holds beneath one group, recorded here or not, in one read."""
    taxa = await asyncio.to_thread(
        taxonomy_tree.beneath, taxon_id, language=get_user_language(request), limit=BENEATH_LIMIT
    )
    if taxa is None:
        raise HTTPException(status_code=422, detail="This group is too large to open all at once")
    return TaxonBeneathResponse(parent_id=taxon_id, taxa=[_response(taxon) for taxon in taxa])


class TaxonPhotoResponse(BaseModel):
    url: str = Field(..., description="A card-sized photograph, served under the access rules of the record it shows")
    kind: Literal["camera", "garden"]
    species_id: int = Field(..., description="The species pictured: the taxon, or a group's most-seen member")
    scientific_name: str = Field(..., description="The pictured species' scientific name")
    name: Optional[str] = Field(None, description="The pictured species' common name in the reader's language")
    taken_at: str


class TaxonFactsItem(BaseModel):
    taxon_id: int
    rank: str
    visits: int = Field(
        ..., description="Bird visits by the shared visit rule plus confirmed Garden visits; 0 when none"
    )
    species_seen: int = Field(..., description="Species at or beneath this taxon with a visit here")
    first_seen: Optional[str] = None
    last_seen: Optional[str] = Field(None, description="The most recent visit at or beneath this taxon")
    heard: Optional[int] = Field(
        None,
        description="BirdNET-Go detections at or beneath this taxon; null when audio is not shared with the reader",
    )
    last_heard: Optional[str] = None
    sources: list[Literal["camera", "garden"]] = Field(..., description="Where the visits were recorded")
    photo: Optional[TaxonPhotoResponse] = Field(
        None, description="This install's newest stored crop the reader may load; null when there is none"
    )


class TaxonFactsResponse(BaseModel):
    scope: Literal["all", "shared"] = Field(..., description="All history, or the window shared with visitors")
    shared_days: Optional[int] = Field(None, description="The shared window's length in days, for a visitor")
    facts: list[TaxonFactsItem] = Field(..., description="One entry per taxon asked for that the catalogue holds")


class TaxonOtherNameResponse(BaseModel):
    language: str = Field(..., description="BCP 47 language tag")
    name: str
    preferred: bool


class TaxonNamesResponse(BaseModel):
    taxon_id: int
    names: list[TaxonOtherNameResponse] = Field(..., description="By language, the preferred name first in each")
    languages: int = Field(..., description="Languages among all the other names, before the limit")
    truncated: bool


def _time(value: Optional[datetime]) -> Optional[str]:
    return serialize_api_datetime(value)


def _facts_item(facts: TaxonFacts, pictured: dict[int, tuple[str, Optional[str]]]) -> TaxonFactsItem:
    photo = facts.photo if facts.photo and facts.photo.species_id in pictured else None
    return TaxonFactsItem(
        taxon_id=facts.taxon_id,
        rank=facts.rank,
        visits=facts.visits,
        species_seen=facts.species_seen,
        first_seen=_time(facts.first_seen),
        last_seen=_time(facts.last_seen),
        heard=facts.heard,
        last_heard=_time(facts.last_heard),
        sources=list(facts.sources),
        photo=TaxonPhotoResponse(
            url=photo.url,
            kind=photo.kind,
            species_id=photo.species_id,
            scientific_name=pictured[photo.species_id][0],
            name=pictured[photo.species_id][1],
            taken_at=serialize_api_datetime(photo.taken_at),
        )
        if photo
        else None,
    )


@router.get("/taxonomy/facts", response_model=TaxonFactsResponse)
@guest_rate_limit()
async def get_taxon_facts(
    request: Request,
    ids: list[int] = Query(..., description=f"Taxa to describe, at most {FACTS_BATCH_LIMIT}"),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
) -> TaxonFactsResponse:
    """What this install recorded of each taxon: visits, first and last seen, calls heard and its own photograph.

    A group rolls these up over the species seen beneath it. One open level of the family tree
    is one request. A visitor reads the shared window only.
    """
    if not 1 <= len(ids) <= FACTS_BATCH_LIMIT or any(not 0 < taxon_id < 2**63 for taxon_id in ids):
        raise HTTPException(422, f"Ask for between 1 and {FACTS_BATCH_LIMIT} taxa by their catalogue ids.")
    if not auth.is_owner and not settings.public_access.enabled:
        raise HTTPException(403, "Public access is switched off.")
    scope = reader_scope(is_owner=auth.is_owner)
    facts = await taxon_facts_service.facts(ids, scope)
    pictured = await asyncio.to_thread(
        taxonomy_tree.display_names,
        {entry.photo.species_id for entry in facts if entry.photo},
        language=get_user_language(request),
    )
    return TaxonFactsResponse(
        scope="shared" if scope.guest else "all",
        shared_days=scope.shared_days,
        facts=[_facts_item(entry, pictured) for entry in facts],
    )


class TaxonStoppedResponse(BaseModel):
    visits: int
    first_seen: Optional[str] = None
    last_seen: Optional[str] = None
    sources: list[Literal["camera", "garden"]]


class TaxonVisitorResponse(TaxonResponse):
    visits: int = Field(
        ..., description="Bird visits by the shared visit rule plus confirmed Garden visits; 0 when only heard"
    )
    species_seen: int = Field(..., description="Species at or beneath this taxon with a visit here")
    first_seen: Optional[str] = Field(None, description="The first visit at or beneath this taxon still kept")
    last_seen: Optional[str] = Field(None, description="The most recent visit at or beneath this taxon")
    heard: Optional[int] = Field(
        None,
        description="BirdNET-Go detections at or beneath this taxon; null when audio is not shared with the reader",
    )
    last_heard: Optional[str] = None
    sources: list[Literal["camera", "garden"]] = Field(..., description="Where the visits were recorded")
    stopped_here: Optional[TaxonStoppedResponse] = Field(
        None,
        description="Visits identified as exactly this group and no further; null for a species or when there are none",
    )


class TaxonVisitorsResponse(BaseModel):
    scope: Literal["all", "shared"] = Field(..., description="All history, or the window shared with visitors")
    shared_days: Optional[int] = Field(None, description="The shared window's length in days, for a visitor")
    kept_days: Optional[int] = Field(
        None, description="Days a record is kept before cleanup removes it; null when records are kept for good"
    )
    catalogue_ready: bool = Field(..., description="False when the species catalogue could not be read")
    taxa: list[TaxonVisitorResponse] = Field(
        ...,
        description="Every taxon at or above a species recorded here, parents first and siblings in the source's order",
    )


def _visitor(entry: TaxonVisitor) -> TaxonVisitorResponse:
    record, stopped = entry.record, entry.stopped_here
    return TaxonVisitorResponse(
        **_response(entry.taxon).model_dump(),
        visits=record.visits,
        species_seen=record.species_seen,
        first_seen=_time(record.first_seen),
        last_seen=_time(record.last_seen),
        heard=entry.heard,
        last_heard=_time(entry.last_heard),
        sources=list(record.sources),
        stopped_here=TaxonStoppedResponse(
            visits=stopped.visits,
            first_seen=_time(stopped.first_seen),
            last_seen=_time(stopped.last_seen),
            sources=list(stopped.sources),
        )
        if stopped
        else None,
    )


@router.get("/taxonomy/visitors", response_model=TaxonVisitorsResponse)
@guest_rate_limit()
async def get_taxon_visitors(
    request: Request, response: Response, auth: AuthContext = Depends(get_auth_context_with_legacy)
) -> TaxonVisitorsResponse:
    """Everything recorded here on one tree: each taxon with its visits, first and last seen, and calls heard.

    One read for the whole Family tree page, over the history `/taxonomy/facts` already holds.
    Photographs are asked for there, once the tree is drawn. A visitor reads the shared window only.
    """
    response.headers["Cache-Control"] = "private, no-store"
    if not auth.is_owner and not settings.public_access.enabled:
        raise HTTPException(403, "Public access is switched off.")
    scope = reader_scope(is_owner=auth.is_owner)
    tree = await taxon_facts_service.visitors(scope, language=get_user_language(request))
    maintenance = settings.maintenance
    return TaxonVisitorsResponse(
        scope="shared" if scope.guest else "all",
        shared_days=scope.shared_days,
        kept_days=maintenance.retention_days
        if maintenance.cleanup_enabled and maintenance.retention_days > 0
        else None,
        catalogue_ready=tree.catalogue_ready,
        taxa=[_visitor(entry) for entry in tree.taxa],
    )


@router.get("/taxonomy/{taxon_id}/names", response_model=TaxonNamesResponse)
@guest_rate_limit()
async def get_taxon_names(
    request: Request,
    taxon_id: int,
    limit: int = Query(40, ge=1, le=100),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
) -> TaxonNamesResponse:
    """A taxon's common names in the catalogue's other languages, the preferred name first in each."""
    found = await asyncio.to_thread(
        taxonomy_tree.other_names, taxon_id, language=get_user_language(request), limit=limit
    )
    if found is None:
        raise HTTPException(status_code=404, detail="Taxon not found")
    return TaxonNamesResponse(
        taxon_id=taxon_id,
        names=[TaxonOtherNameResponse(language=n.language, name=n.name, preferred=n.preferred) for n in found.names],
        languages=found.languages,
        truncated=found.truncated,
    )


class CatalogSourceSummary(BaseModel):
    id: Optional[str] = None
    version: Optional[str] = None
    licence: Optional[str] = None
    citation: Optional[str] = None
    url: Optional[str] = None


class CatalogReleaseSummary(BaseModel):
    id: int
    schema_version: Optional[int] = None
    state: Optional[str] = None
    generated_at: Optional[str] = None
    activated_at: Optional[str] = None
    content_sha256: Optional[str] = None
    sources: list[CatalogSourceSummary] = Field(default_factory=list)


class CatalogArtifactStatusSummary(BaseModel):
    registry_id: str
    model_sha256: str
    output_width: int
    rows_present: int = 0
    mapped_outputs: int = 0
    declared_non_species: int = 0
    unresolved_outputs: int = 0
    structural_ready: bool = False
    activation_verdict: str = "unavailable"
    taxonomy_complete: bool = False
    complete: bool = False


class CatalogReleaseOfferSummary(BaseModel):
    status: str
    release_id: Optional[int] = None
    detail: str = ""


class SpeciesCatalogManagementResponse(BaseModel):
    available: bool
    species_count: int = 0
    active_release: Optional[CatalogReleaseSummary] = None
    releases: list[CatalogReleaseSummary] = Field(default_factory=list)
    last_release_offer: CatalogReleaseOfferSummary
    artifacts: list[CatalogArtifactStatusSummary] = Field(default_factory=list)


class SpeciesCatalogRefreshResponse(BaseModel):
    status: str
    release_id: Optional[int] = None
    detail: str = ""
    active_release: Optional[CatalogReleaseSummary] = None
    classifier_reloaded: bool = False


class SpeciesCatalogRollbackResponse(BaseModel):
    status: Literal["rolled_back"]
    release_id: int
    active_release: Optional[CatalogReleaseSummary] = None
    releases: list[CatalogReleaseSummary] = Field(default_factory=list)


@router.get("/taxonomy/catalogue/status", response_model=SpeciesCatalogManagementResponse)
async def get_species_catalogue_status(
    _auth: AuthContext = Depends(require_owner),
) -> SpeciesCatalogManagementResponse:
    """Inspect active and retired species catalogue releases and per-model structural readiness. Owner only."""
    from app.services import species_catalog_importer as importer_module
    from app.services import species_catalog_status as status_module
    from app.services import species_catalog_store as store_module

    def _collect():
        status = status_module.species_catalog_status.status()
        releases = importer_module.list_releases()
        offer = store_module.last_release_offer()
        return status, releases, offer

    status, releases, offer = await asyncio.to_thread(_collect)
    return SpeciesCatalogManagementResponse(
        available=bool(status.get("available")),
        species_count=int(status.get("species_count") or 0),
        active_release=CatalogReleaseSummary(**status["active_release"]) if status.get("active_release") else None,
        releases=[CatalogReleaseSummary(**row) for row in releases],
        last_release_offer=CatalogReleaseOfferSummary(
            status=str(offer.get("status") or "not_attempted"),
            release_id=int(offer["release_id"]) if offer.get("release_id") is not None else None,
            detail=str(offer.get("detail") or ""),
        ),
        artifacts=[CatalogArtifactStatusSummary(**artifact) for artifact in status.get("artifacts") or []],
    )


@router.post("/taxonomy/catalogue/refresh", response_model=SpeciesCatalogRefreshResponse)
async def refresh_species_catalogue(
    _auth: AuthContext = Depends(require_owner),
) -> SpeciesCatalogRefreshResponse:
    """Offer the shipped seed catalogue bundle to the live database transactionally. Owner only.

    Reloads the bird classifier when a new release is imported, missing mapping rows
    are repaired, or the active classifier was previously refused, unloaded, or
    substituted. Reports `classifier_reloaded: true` only when the post-reload
    classifier health check passes cleanly.
    """
    from app.services.classifier_service import get_classifier
    from app.services import species_catalog_status as status_module
    from app.services import species_catalog_store as store_module

    async def _read_classifier_health(classifier) -> tuple[bool, dict | None]:
        collect_health = getattr(classifier, "collect_health", None)
        if callable(collect_health):
            ml_health = await collect_health()
        else:
            ml_health = await asyncio.to_thread(classifier.check_health)
        if not isinstance(ml_health, dict):
            return False, None
        models_map = ml_health.get("models")
        bird_entry = models_map.get("bird") if isinstance(models_map, dict) else None
        bird_loaded = bool(bird_entry.get("loaded", True)) if isinstance(bird_entry, dict) else True
        bird_error = str(bird_entry.get("error") or "").strip() if isinstance(bird_entry, dict) else ""
        in_process_unloaded = getattr(classifier, "_image_execution_mode", "in_process") != "subprocess" and not bool(
            getattr(classifier, "model_loaded", True)
        )
        is_healthy = ml_health.get("status") != "error" and bird_loaded and not bird_error and not in_process_unloaded
        return is_healthy, ml_health

    pre_healthy = True
    classifier = None
    try:
        classifier = get_classifier()
        pre_healthy, _ = await _read_classifier_health(classifier)
    except Exception:
        classifier = None

    def _run_refresh():
        outcome = store_module.offer_seed_release()
        store_module._record_release_offer(outcome)
        status_module.species_catalog_status.invalidate()
        species_catalog_resolver.warm_output_groups()
        status = status_module.species_catalog_status.status()
        return outcome, status

    outcome, status = await asyncio.to_thread(_run_refresh)
    outcome_status = str(outcome.get("status") or "failed")
    outcome_detail = str(outcome.get("detail") or "")
    if outcome_status == "no_catalogue":
        raise HTTPException(
            status_code=503,
            detail="Species catalogue database is not initialized at the configured path.",
        )
    if outcome_status == "failed":
        lower_detail = outcome_detail.lower()
        status_code = 503 if ("no live catalogue" in lower_detail or "unreadable" in lower_detail) else 409
        raise HTTPException(
            status_code=status_code,
            detail=f"Species catalogue refresh failed: {outcome_detail or 'unknown error'}",
        )

    classifier_reloaded = False
    outputs_added = int(outcome.get("outputs_added") or 0)
    if outcome_status in {"imported", "already_imported"}:
        try:
            if classifier is None:
                classifier = get_classifier()
            should_reload = outcome_status == "imported" or outputs_added > 0 or not pre_healthy
            if not should_reload:
                current_healthy, _ = await _read_classifier_health(classifier)
                should_reload = not current_healthy
            if should_reload:
                await classifier.reload_bird_model()
                post_healthy, _ = await _read_classifier_health(classifier)
                classifier_reloaded = post_healthy
        except Exception as error:
            import structlog

            structlog.get_logger().warning(
                "Classifier reload after species catalogue refresh failed",
                error=str(error),
            )

    return SpeciesCatalogRefreshResponse(
        status=outcome_status,
        release_id=int(outcome["release_id"]) if outcome.get("release_id") is not None else None,
        detail=outcome_detail,
        active_release=CatalogReleaseSummary(**status["active_release"]) if status.get("active_release") else None,
        classifier_reloaded=classifier_reloaded,
    )


@router.post("/taxonomy/catalogue/rollback/{release_id}", response_model=SpeciesCatalogRollbackResponse)
async def rollback_species_catalogue(
    release_id: int,
    _auth: AuthContext = Depends(require_owner),
) -> SpeciesCatalogRollbackResponse:
    """Switch the active species catalogue release pointer back to a retired release.

    Additive catalogue rows (species concepts, vernacular names, aliases, and
    model mappings) and owner name overrides remain intact, and detection history
    is untouched. Owner only.
    """
    from app.services import species_catalog_importer as importer_module
    from app.services import species_catalog_status as status_module

    def _run_rollback():
        importer_module.rollback_to_release(release_id)
        status = status_module.species_catalog_status.status()
        releases = importer_module.list_releases()
        return status, releases

    try:
        status, releases = await asyncio.to_thread(_run_rollback)
    except importer_module.CatalogImportError as error:
        message = str(error)
        status_code = 503 if "No live catalogue" in message or "unreadable" in message else 409
        raise HTTPException(status_code=status_code, detail=message) from error

    return SpeciesCatalogRollbackResponse(
        status="rolled_back",
        release_id=release_id,
        active_release=CatalogReleaseSummary(**status["active_release"]) if status.get("active_release") else None,
        releases=[CatalogReleaseSummary(**row) for row in releases],
    )
