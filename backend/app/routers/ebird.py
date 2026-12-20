import asyncio
from typing import Optional
import csv
import io
import math
from datetime import date, datetime, time, timedelta

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.utils.diagnostic_redaction import safe_connection_error, safe_error_message
from app.auth import AuthContext, get_auth_context_with_legacy, require_owner
from app.database import get_db
from app.config import settings
from app.utils.public_access import guest_location
from app.ratelimit import guest_rate_limit
from app.services.bird_export_eligibility import is_bird_exportable
from app.services.ebird_service import ebird_service
from app.services.ha_weather import valid_illuminance_lux
from app.services.model_output_groups import OutputGroup
from app.services.owner_species_names import load_manual_common_name_overrides, species_behind_owner_name
from app.services.species_catalog_resolver import species_catalog_resolver
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.repositories.ebird_repository import EbirdRepository

log = structlog.get_logger()
router = APIRouter(prefix="/ebird", tags=["ebird"])


class EbirdObservation(BaseModel):
    """A single eBird sighting, simplified from the raw eBird API shape."""

    species_code: str | None = None
    common_name: str | None = None
    scientific_name: str | None = None
    observed_at: str | None = None
    location_name: str | None = None
    location_id: str | None = None
    checklist_id: str | None = None
    how_many: int | None = None
    lat: float | None = None
    lng: float | None = None
    obs_valid: bool | None = None
    obs_reviewed: bool | None = None
    thumbnail_url: str | None = None


class EbirdNearbyResponse(BaseModel):
    status: str
    message: str | None = None
    species_name: str | None = None
    species_code: str | None = None
    warning: str | None = None
    # Both the ok and error paths always return a (possibly empty) results list.
    results: list[EbirdObservation]


class EbirdNotableResponse(BaseModel):
    status: str
    message: str | None = None
    results: list[EbirdObservation]


def _require_ebird_api():
    if not settings.ebird.enabled or not settings.ebird.api_key:
        raise HTTPException(status_code=400, detail="eBird integration is disabled")


_LAT_OVERRIDE = "Latitude to search around instead of the feeder's location. The owner only; ignored for guests."
_LNG_OVERRIDE = "Longitude to search around instead of the feeder's location. The owner only; ignored for guests."


def _search_centre(auth: AuthContext, lat: float | None, lng: float | None) -> tuple[float, float]:
    """Where an eBird search centres: the owner may name a place, a visitor gets the shared location.

    Every search spends the owner's eBird key, so a visitor's coordinates are never used. The
    shared location is approximate unless the owner chose to share it exactly (#291).
    """
    if auth.is_owner and lat is not None and lng is not None:
        return lat, lng
    if settings.location.latitude is None or settings.location.longitude is None:
        raise HTTPException(status_code=400, detail="Location is not configured")
    if auth.is_owner:
        return settings.location.latitude, settings.location.longitude
    guest_lat, guest_lng = guest_location()
    return float(guest_lat), float(guest_lng)


def _format_ebird_row(
    *,
    export_common_name: str,
    scientific_name: str | None,
    checklist_start: datetime,
    count: int,
    best_score: float,
    camera_name: str | None,
    duration_minutes: int,
    video_classification_provider: str | None,
    video_classification_backend: str | None,
    used_scientific_fallback: bool = False,
    illuminance_lux: float | None = None,
) -> list[str]:
    date_str = checklist_start.strftime("%m/%d/%Y")
    time_str = checklist_start.strftime("%H:%M")

    genus = ""
    species = ""
    if scientific_name:
        parts = scientific_name.strip().split(" ", 1)
        if len(parts) > 0:
            genus = parts[0]
        if len(parts) > 1:
            species = parts[1]

    location_name = f"Home ({camera_name})" if camera_name else "Home"
    lat = settings.location.latitude
    lon = settings.location.longitude
    state = str(getattr(settings.location, "state", "") or "").strip()
    country = str(getattr(settings.location, "country", "") or "").strip()
    submission_parts = ["Exported from YA-WAMF"]

    provider = str(video_classification_provider or "").strip()
    backend = str(video_classification_backend or "").strip()
    if provider:
        submission_parts.append(f"provider {provider}")
    if backend:
        submission_parts.append(f"backend {backend}")

    try:
        confidence = float(best_score)
    except (TypeError, ValueError):
        confidence = None
    if confidence is not None and math.isfinite(confidence):
        submission_parts.append(f"confidence {confidence:.2f}")

    if used_scientific_fallback:
        submission_parts.append("common name unavailable")
    submission_comment = "; ".join(submission_parts)

    species_comment_parts: list[str] = []
    if confidence is not None and math.isfinite(confidence):
        species_comment_parts.append(f"AI confidence {confidence:.2f}")
    if used_scientific_fallback:
        species_comment_parts.append("common name unavailable")
    # The record format has no column for light, so the reading taken with the
    # best-scoring detection goes in the comment. No reading adds nothing.
    measured_lux = valid_illuminance_lux(illuminance_lux)
    if measured_lux is not None:
        species_comment_parts.append(f"measured light {measured_lux:.0f} lx")
    species_comment = "; ".join(species_comment_parts)

    # Feeder cameras can fire many detections for the same visiting bird, so a
    # checklist row should stay conservative instead of turning trigger count
    # into claimed individual abundance for eBird import.
    return [
        export_common_name,
        genus,
        species,
        "1",
        species_comment,
        location_name,
        f"{lat:.6f}" if lat is not None else "",
        f"{lon:.6f}" if lon is not None else "",
        date_str,
        time_str,
        state,
        country,
        "Stationary",
        "1",
        str(max(0, int(duration_minutes))),
        "N",
        "",
        "",
        submission_comment,
    ]


def _is_english_safe_name(value: str | None) -> bool:
    candidate = str(value or "").strip()
    if not candidate:
        return False
    if candidate.lower() == "unknown bird":
        return False
    return candidate.isascii()


def _resolve_export_common_name(
    *,
    display_name: str | None,
    common_name: str | None,
    english_common_name: str | None,
    scientific_name: str | None,
    owner_override: str | None = None,
) -> str:
    # Pre-compute the scientific name in lowercase for comparison.
    # This guards against the case where the scientific name was stored verbatim
    # in the common_name or display_name field (e.g. "Parus major" as common name),
    # which happens with manual tags by scientific name or taxonomy cache corruption.
    sci_lower = str(scientific_name or "").strip().lower()
    owner_lower = str(owner_override or "").strip().casefold()

    def is_usable_common_name(val: str | None) -> bool:
        if not _is_english_safe_name(val):
            return False
        # Reject if the value IS the scientific name — it is not a common name.
        if sci_lower and str(val).strip().lower() == sci_lower:
            return False
        # Reject an owner's custom rename: eBird needs the standard English or scientific name.
        if owner_lower and str(val).strip().casefold() == owner_lower:
            return False
        return True

    # 1. Prefer the resolved English common name from taxonomy cache
    if is_usable_common_name(english_common_name):
        return str(english_common_name).strip()

    # 2. Try the stored common name (e.g. from model labels)
    if is_usable_common_name(common_name):
        return str(common_name).strip()

    # 3. Try the display name
    if is_usable_common_name(display_name):
        return str(display_name).strip()

    # 4. Fall back to the scientific name.
    # eBird import accepts scientific names in the Common Name column when matched
    # against their taxonomy, so this is safe as a last resort.
    if scientific_name and scientific_name.strip():
        return str(scientific_name).strip()

    return ""


def _export_evidence_groups(
    *,
    scientific_name: str | None,
    model_artifact_id: int | None,
    model_output_index: int | None,
) -> tuple[OutputGroup, OutputGroup]:
    """Catalogue evidence for one row: (producing output group, identity group).

    Either is ``unknown`` when the catalogue cannot positively bind it —
    a missing artifact, an index with no mapped group, or a scientific
    name the catalogue does not hold exactly. Unknown is not a verdict."""
    producing_group: OutputGroup = "unknown"
    if type(model_output_index) is int and scientific_name:
        model_sha256 = species_catalog_resolver.model_sha256_for_artifact_id(model_artifact_id)
        if model_sha256 is not None:
            producing_group = species_catalog_resolver.cached_output_group(
                model_sha256, model_output_index, str(scientific_name)
            )
    return producing_group, species_catalog_resolver.cached_species_group(scientific_name)


def _is_exportable_ebird_detection(
    *,
    display_name: str | None,
    common_name: str | None,
    english_common_name: str | None,
    scientific_name: str | None,
    producing_group: OutputGroup = "unknown",
    identity_group: OutputGroup = "unknown",
) -> bool:
    normalized_display = str(display_name or "").strip().lower()
    normalized_common = str(common_name or "").strip().lower()

    if normalized_display == "unknown bird" or normalized_common == "unknown bird":
        return False

    if not _resolve_export_common_name(
        display_name=display_name,
        common_name=common_name,
        english_common_name=english_common_name,
        scientific_name=scientific_name,
    ):
        return False
    return is_bird_exportable(
        producing_group=producing_group,
        identity_group=identity_group,
    )


def _parse_detection_time(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            try:
                return datetime.strptime(value, "%Y-%m-%d %H:%M:%S.%f")
            except ValueError:
                return None
    return None


def require_export_owner(auth: AuthContext = Depends(get_auth_context_with_legacy)) -> AuthContext:
    # Keep supported legacy owner access while rejecting public/guest contexts.
    return require_owner(auth)


@router.get("/export", response_class=StreamingResponse)
async def export_ebird_csv(
    from_date: Optional[str] = Query(
        None, alias="from", description="Optional inclusive export start date in YYYY-MM-DD"
    ),
    to_date: Optional[str] = Query(None, alias="to", description="Optional inclusive export end date in YYYY-MM-DD"),
    _auth: AuthContext = Depends(require_export_owner),
):
    """
    Export all non-hidden detections in eBird Record Format CSV.
    """
    try:
        requested_from = date.fromisoformat(from_date) if from_date else None
        requested_to = date.fromisoformat(to_date) if to_date else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid date; expected YYYY-MM-DD") from exc

    if requested_from and requested_to and requested_from > requested_to:
        raise HTTPException(status_code=400, detail="Invalid date range; expected from <= to")

    start = datetime.combine(requested_from, time.min) if requested_from else None
    end_exclusive = datetime.combine(requested_to + timedelta(days=1), time.min) if requested_to else None

    # Catalogue evidence loads once, off the event loop; per-row lookups
    # afterwards are in-memory. Without a catalogue every group reads
    # unknown and the export behaves exactly as it did before #728.
    await asyncio.to_thread(species_catalog_resolver.ensure_loaded)

    async def iter_csv():
        f = io.StringIO()
        writer = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
        parsed_rows: list[
            tuple[
                str,
                str | None,
                datetime,
                float,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                date,
                float | None,
            ]
        ] = []

        # eBird spreadsheet import is strict about column order and often treats headers as data,
        # so this endpoint emits headerless rows in the standard 19-column record format.

        async with get_db() as db:
            async for row in EbirdRepository(db).iter_export_rows(start=start, end_exclusive=end_exclusive):
                (
                    display_name,
                    scientific_name,
                    detection_time,
                    score,
                    camera_name,
                    common_name,
                    video_classification_provider,
                    video_classification_backend,
                    model_artifact_id,
                    model_output_index,
                    illuminance_lux,
                    english_common_name,
                ) = row
                producing_group, identity_group = _export_evidence_groups(
                    scientific_name=scientific_name,
                    model_artifact_id=model_artifact_id,
                    model_output_index=model_output_index,
                )
                if not _is_exportable_ebird_detection(
                    display_name=display_name,
                    common_name=common_name,
                    english_common_name=english_common_name,
                    scientific_name=scientific_name,
                    producing_group=producing_group,
                    identity_group=identity_group,
                ):
                    continue
                dt = _parse_detection_time(detection_time)
                if dt is None:
                    continue
                bucket = dt.date()
                parsed_rows.append(
                    (
                        display_name,
                        scientific_name,
                        dt,
                        score,
                        camera_name,
                        common_name,
                        video_classification_provider,
                        video_classification_backend,
                        english_common_name,
                        bucket,
                        illuminance_lux,
                    )
                )

            # Pre-enrichment pass: for rows where no local source provides a
            # usable English common name (e.g. taxonomy_cache only has a
            # localised name like "Большая синица" and taxonomy_translations has
            # no English entry), attempt a taxonomy lookup via taxonomy_service.
            # get_localized_common_name('en') checks taxonomy_translations first
            # and only calls iNaturalist if no English entry is cached yet —
            # so the hot path is a single SQLite read per distinct species.
            # We skip enrichment when common_name or display_name already
            # provides a usable English value so we don't replace e.g.
            # "Common Blackbird" with a different iNat preferred name.
            _, owner_overrides_by_sci = await load_manual_common_name_overrides(
                db, scientific_names=(row[1] for row in parsed_rows)
            )

            sci_to_enrich: set[str] = set()
            for _row in parsed_rows:
                _display, _sci, _, _, _, _common, _, _, _en, _, _ = _row
                if not _sci:
                    continue
                _sci_lower = str(_sci).strip().lower()
                _owner_lower = owner_overrides_by_sci.get(str(_sci).strip().casefold(), "").strip().casefold()

                def _locally_usable(val: str | None) -> bool:
                    v = str(val or "").strip()
                    if not v or v.lower() == _sci_lower or not _is_english_safe_name(v):
                        return False
                    if _owner_lower and v.casefold() == _owner_lower:
                        return False
                    return True

                if not _locally_usable(_en) and not _locally_usable(_common) and not _locally_usable(_display):
                    sci_to_enrich.add(_sci)
            enrichment_map: dict[str, str] = {}
            if sci_to_enrich:
                enrich_sem = asyncio.Semaphore(5)

                async def _enrich_english(sci: str) -> tuple[str, str | None]:
                    owner_lower = owner_overrides_by_sci.get(sci.strip().casefold(), "").strip().casefold()

                    def _usable_english(val: str | None) -> bool:
                        v = str(val or "").strip()
                        if not v or not _is_english_safe_name(v) or v.lower() == sci.strip().lower():
                            return False
                        if owner_lower and v.casefold() == owner_lower:
                            return False
                        return True

                    async with enrich_sem:
                        try:
                            tax = await taxonomy_service.get_names(sci)
                            taxa_id = tax.get("taxa_id")
                            if taxa_id:
                                en = await taxonomy_service.get_localized_common_name(taxa_id, "en", owner_name=False)
                                if _usable_english(en):
                                    return sci, en
                                canonical_en = await taxonomy_service.get_canonical_english_name(
                                    taxa_id, owner_name=False
                                )
                                if _usable_english(canonical_en):
                                    return sci, canonical_en
                            # taxonomy_cache common_name as fallback, never an owner's custom rename.
                            common = tax.get("common_name")
                            if _usable_english(common):
                                return sci, common
                        except Exception as exc:
                            log.warning(
                                "eBird export enrichment failed", scientific_name=sci, error=safe_error_message(exc)
                            )
                    return sci, None

                pairs = await asyncio.gather(*(_enrich_english(sci) for sci in sci_to_enrich))
                enrichment_map = {sci: name for sci, name in pairs if name}

            # ------------------------------------------------------------------
            # Aggregate into eBird checklists.
            #
            # eBird Record Format groups observations by date + location into a
            # single "checklist".  Each species appears once per checklist with:
            #   - count  = number of individuals observed
            #   - date / start time = the earliest detection in the checklist
            #   - duration = span from first to last detection (minutes)
            # ------------------------------------------------------------------
            # checklist key = (date, camera_name)
            ChecklistKey = tuple[date, str | None]
            checklist_start: dict[ChecklistKey, datetime] = {}
            checklist_end: dict[ChecklistKey, datetime] = {}

            # species key within a checklist = resolved export common name
            # value = (count, best_score, scientific_name, provider, backend)
            species_agg: dict[
                tuple[ChecklistKey, str],
                tuple[int, float, str | None, str | None, str | None, float | None],
            ] = {}
            # Preserve insertion order for deterministic output
            checklist_species_order: list[tuple[ChecklistKey, str]] = []

            for (
                display_name,
                scientific_name,
                dt,
                score,
                camera_name,
                common_name,
                video_classification_provider,
                video_classification_backend,
                english_common_name,
                bucket,
                illuminance_lux,
            ) in parsed_rows:
                effective_english = english_common_name or enrichment_map.get(scientific_name or "")
                export_name = _resolve_export_common_name(
                    display_name=display_name,
                    common_name=common_name,
                    english_common_name=effective_english,
                    scientific_name=scientific_name,
                    owner_override=owner_overrides_by_sci.get(str(scientific_name or "").strip().casefold()),
                )
                ck: ChecklistKey = (bucket, camera_name)

                # Update checklist time span
                prev_start = checklist_start.get(ck)
                if prev_start is None or dt < prev_start:
                    checklist_start[ck] = dt
                prev_end = checklist_end.get(ck)
                if prev_end is None or dt > prev_end:
                    checklist_end[ck] = dt

                # Aggregate species within checklist
                species_key = (ck, export_name)
                existing = species_agg.get(species_key)
                try:
                    score_f = float(score)
                    if not math.isfinite(score_f):
                        score_f = float("nan")
                except (TypeError, ValueError):
                    score_f = float("nan")
                if existing is None:
                    species_agg[species_key] = (
                        1,
                        score_f,
                        scientific_name,
                        video_classification_provider,
                        video_classification_backend,
                        illuminance_lux,
                    )
                    checklist_species_order.append(species_key)
                else:
                    prev_count, prev_best, prev_sci, prev_prov, prev_back, prev_lux = existing
                    # Keep metadata from the highest-scoring detection
                    if score_f > prev_best:
                        species_agg[species_key] = (
                            prev_count + 1,
                            score_f,
                            scientific_name,
                            video_classification_provider,
                            video_classification_backend,
                            illuminance_lux,
                        )
                    else:
                        species_agg[species_key] = (
                            prev_count + 1,
                            prev_best,
                            prev_sci,
                            prev_prov,
                            prev_back,
                            prev_lux,
                        )

            # Emit one row per species per checklist
            for species_key in checklist_species_order:
                ck, export_name = species_key
                count, best_score, scientific_name, provider, backend, best_lux = species_agg[species_key]
                start_dt = checklist_start[ck]
                end_dt = checklist_end[ck]
                duration = max(0, int((end_dt - start_dt).total_seconds() // 60))

                # Detect when the export name is a scientific name fallback.
                sci_lower = str(scientific_name or "").strip().lower()
                is_sci_fallback = bool(sci_lower and export_name.strip().lower() == sci_lower)

                writer.writerow(
                    _format_ebird_row(
                        export_common_name=export_name,
                        scientific_name=scientific_name,
                        checklist_start=start_dt,
                        count=count,
                        best_score=best_score,
                        camera_name=ck[1],
                        duration_minutes=duration,
                        video_classification_provider=provider,
                        video_classification_backend=backend,
                        used_scientific_fallback=is_sci_fallback,
                        illuminance_lux=best_lux,
                    )
                )

                f.seek(0)
                data = f.read()
                if data:
                    yield data
                f.truncate(0)
                f.seek(0)

    filename = f"ebird_export_{datetime.now().strftime('%Y%m%d')}.csv"
    return StreamingResponse(
        iter_csv(), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


async def _use_owner_names(observations: list[dict]) -> None:
    """In place: the owner's name for each reported species that has one (#1326)."""
    async with get_db() as db:
        _, names = await load_manual_common_name_overrides(
            db, scientific_names=(item.get("scientific_name") for item in observations)
        )
    for item in observations:
        owner_name = names.get(str(item.get("scientific_name") or "").strip().casefold())
        if owner_name:
            item["common_name"] = owner_name


@router.get("/nearby", response_model=EbirdNearbyResponse)
@guest_rate_limit()
async def get_nearby_observations(
    request: Request,
    species_name: Optional[str] = Query(None, description="Species common/scientific name"),
    scientific_name: Optional[str] = Query(None, description="Scientific name fallback"),
    species_code: Optional[str] = Query(
        None,
        pattern=r"^[a-z0-9]{3,12}$",
        description=(
            "eBird code of the taxon to search, as a Notable nearby report carries it; used before the names. "
            "A subspecies group's code searches its species."
        ),
    ),
    lat: Optional[float] = Query(None, ge=-90, le=90, description=_LAT_OVERRIDE),
    lng: Optional[float] = Query(None, ge=-180, le=180, description=_LNG_OVERRIDE),
    dist_km: Optional[int] = Query(None, ge=1, le=50, description="Search radius in km"),
    days_back: Optional[int] = Query(None, ge=1, le=30, description="Days back to search"),
    max_results: Optional[int] = Query(None, ge=1, le=200, description="Max results"),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
):
    _require_ebird_api()
    lat, lng = _search_centre(auth, lat, lng)

    dist = dist_km or settings.ebird.default_radius_km
    back = days_back or settings.ebird.default_days_back
    max_results = max_results or settings.ebird.max_results

    warning = None
    if not species_code and species_name:
        async with get_db() as db:
            renamed = await species_behind_owner_name(db, species_name)
        # eBird does not know the owner's name for a bird, and may know it as another bird's.
        species_code = await ebird_service.resolve_species_code(renamed or species_name)

    if not species_code and scientific_name:
        species_code = await ebird_service.resolve_species_code(scientific_name)

    if (species_name or scientific_name) and not species_code:
        warning = "Species code not found for provided name(s); returning general nearby sightings"
    if species_code:
        # eBird answers this read for a species, so a subspecies group such as
        # "Fox Sparrow (Red)" asks for its species, whose reports include the group's (#1173).
        species_code = await ebird_service.species_level_code(species_code)

    try:
        items = await ebird_service.get_recent_observations(
            lat=lat,
            lng=lng,
            dist_km=dist,
            back_days=back,
            max_results=max_results,
            species_code=species_code,
            # Notable nearby lists reports eBird has not reviewed yet, so the same bird opened
            # from it must not come back empty (#1173). Each result says whether it was reviewed.
            include_provisional=bool(species_code or species_name or scientific_name),
        )
    except Exception as e:
        log.error("eBird nearby search failed", error=safe_connection_error(e))
        return {"status": "error", "message": safe_connection_error(e), "results": []}

    results = ebird_service.simplify_observations(items)
    await _use_owner_names(results)
    return {
        "status": "ok",
        "species_name": species_name,
        "species_code": species_code,
        "warning": warning,
        "results": results,
    }


@router.get("/notable", response_model=EbirdNotableResponse)
@guest_rate_limit()
async def get_notable_observations(
    request: Request,
    lat: Optional[float] = Query(None, ge=-90, le=90, description=_LAT_OVERRIDE),
    lng: Optional[float] = Query(None, ge=-180, le=180, description=_LNG_OVERRIDE),
    dist_km: Optional[int] = Query(None, ge=1, le=50, description="Search radius in km"),
    days_back: Optional[int] = Query(None, ge=1, le=30, description="Days back to search"),
    max_results: Optional[int] = Query(None, ge=1, le=200, description="Max results"),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
):
    _require_ebird_api()
    lat, lng = _search_centre(auth, lat, lng)

    dist = dist_km or settings.ebird.default_radius_km
    back = days_back or settings.ebird.default_days_back
    max_results = max_results or settings.ebird.max_results

    try:
        items = await ebird_service.get_recent_observations(
            lat=lat, lng=lng, dist_km=dist, back_days=back, max_results=max_results, notable=True
        )
    except Exception as e:
        log.error("eBird notable search failed", error=safe_connection_error(e))
        return {"status": "error", "message": safe_connection_error(e), "results": []}

    results = ebird_service.simplify_observations(items)

    async def enrich(item):
        name = item.get("common_name") or item.get("scientific_name")
        if not name:
            return
        try:
            tax = await taxonomy_service.get_names(name)
        except Exception as exc:
            log.warning("eBird notable enrichment failed", species=name, error=safe_error_message(exc))
            return
        if tax and tax.get("thumbnail_url"):
            item["thumbnail_url"] = tax.get("thumbnail_url")

    # Enrich concurrently (cached lookups are fast, uncached hit iNat)
    await asyncio.gather(*(enrich(item) for item in results))
    await _use_owner_names(results)

    return {"status": "ok", "results": results}
