from contextvars import ContextVar
from fastapi import APIRouter, HTTPException, Request, Depends, Query
from datetime import datetime, timedelta, timezone, tzinfo
from urllib.parse import quote
import asyncio
import httpx
import structlog
import re
import unicodedata
from typing import Literal
from pydantic import BaseModel, Field

from app.utils.diagnostic_redaction import safe_error_message
from app.database import get_db
from app.repositories.audio_history_repository import AudioHistoryRepository
from app.repositories.daily_totals_repository import DailyTotalsRepository
from app.repositories.detection_repository import DetectionRepository, clear_species_alias_cache
from app.services.daily_history import DayCoverage, coverage, first_whole_day, local_midnight_utc, sealed_ranges
from app.services.daily_totals_lookup import species_history_keys
from app.services.sealed_species_counts import (
    CountWindow,
    SealedSpecies,
    sealed_species_counts,
    with_sealed_species,
)
from app.utils.calendar_day import instance_timezone, local_date
from app.repositories.species_repository import SpeciesRepository, fold_species_search_text
from app.models import (
    DailyTotalsCoverage,
    SpeciesStats,
    SpeciesInfo,
    CameraStats,
    Detection,
    SpeciesRangeMap,
    SpeciesCountItem,
    SpeciesSearchResult,
)
from app.config import settings
from app.services.owner_species_names import (
    cached_names_of_species,
    load_manual_common_name_overrides,
    species_behind_owner_name,
)
from app.utils.audio_localization import name_without_owner
from app.services.detection_presenter import (
    present_names,
    resolve_local_localized_names,
    summary_detection_fields,
)
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.services.broadcaster import broadcaster
from app.services.held_species import is_held_species, set_species_held, species_named
from app.services.i18n_service import i18n_service
from app.services.classifier_service import get_classifier
from app.services.ebird_service import ebird_service
from app.services.reference_identity import (
    article_describes_taxon,
    cached_reference_describes_taxon,
    linked_article,
    linked_article_is_still_the_taxon,
    linked_article_names_taxon,
)
from app.services.species_catalog_resolver import species_catalog_resolver
from app.services.leaderboard_window import (
    CustomWindowError,
    LEADERBOARD_SPAN_DESCRIPTION,
    WindowMismatch,
    LeaderboardSpan,
    leaderboard_windows,
    previous_window_is_complete,
    sealed_history_cuts,
    span_windows,
)
from app.utils.calendar_day import CALENDAR_DAY_HELP, CalendarDay, resolve_calendar_day
from app.services.nearby_species_service import nearby_species_service, reported_nearby
from app.utils.classifier_labels import collapse_classifier_label
from app.utils.species_aliases import (
    parse_species_alias_label as _parse_species_alias_label,
    split_species_alias_parts as _split_species_alias_parts,
)
from app.utils.blocked_species import is_blocked_species
from app.utils.canonical_species import should_hide_species_label, unknown_species_labels
from app.utils.api_datetime import serialize_api_datetime
from app.utils.language import get_user_language
from app.utils.enrichment import get_effective_enrichment_settings
from app.utils.public_access import (
    hide_public_audio_fields,
    refresh_public_audio_fields,
    public_events_window,
    public_event_query_bounds,
)
from app.utils.timezone import calendar_timezone
from app.auth import require_owner, AuthContext
from app.auth import get_auth_context_with_legacy
from app.ratelimit import guest_rate_limit

router = APIRouter()
log = structlog.get_logger()

# Species info cache with TTL
_wiki_cache: dict[str, tuple[SpeciesInfo, datetime]] = {}
CACHE_TTL_SUCCESS = timedelta(hours=24)
CACHE_TTL_FAILURE = timedelta(minutes=1)  # Short TTL for failures to allow retries
# A search that ran every strategy and found nothing is a different thing from a
# request that failed. The first does not change in the next minute; on a live
# install it was re-run on nearly every visit and took up to twelve seconds.
CACHE_TTL_NOT_FOUND = timedelta(hours=24)
_definitive_misses: dict[str, datetime] = {}


def _remember_definitive_miss(cache_key: str) -> None:
    _definitive_misses[cache_key] = datetime.now()


# User-Agent is required by Wikipedia API - they block requests without it
WIKIPEDIA_USER_AGENT = "YA-WAMF/2.0 (Bird Watching App; https://github.com/Jellman86/YetAnother-WhosAtMyFeeder)"

GBIF_MATCH_URL = "https://api.gbif.org/v1/species/match"
GBIF_TILE_URL = "https://api.gbif.org/v2/map/occurrence/density/{z}/{x}/{y}@1x.png"
GBIF_CACHE_TTL = timedelta(hours=24)
_gbif_cache: dict[str, tuple[int | None, datetime]] = {}
SPECIES_SEARCH_HYDRATE_MAX = 30
SPECIES_SEARCH_HYDRATE_CONCURRENCY = 6
SPECIES_SEARCH_HYDRATE_LOOKUP_TIMEOUT = 2.5
SPECIES_SEARCH_HYDRATE_TRANSLATION_TIMEOUT = 1.5

# Species names that should NOT trigger Wikipedia lookup (no valid article exists)
SKIP_WIKIPEDIA_LOOKUP = {"Unknown Bird", "Background", "Unknown", "No Detection", "Unidentified"}
SKIP_LOOKUP_NORMALIZED = {name.lower() for name in SKIP_WIKIPEDIA_LOOKUP}


class LeaderboardSpeciesItemResponse(BaseModel):
    species: str
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    window_count: int
    window_prev_count: int
    window_delta: int
    window_percent: float
    window_first_seen: str | None = None
    window_last_seen: str | None = None
    # Null when every capture in the window is known only from a daily total, which has no scores.
    window_avg_confidence: float | None = None
    window_camera_count: int
    window_confirmed_count: int = 0
    window_audio_confirmed_count: int = 0
    # Visits fold the frames of one approach, as the dashboard does; window_count stays frames.
    window_visit_count: int = 0
    window_prev_visit_count: int = 0
    # Whether eBird birders reported the species near the feeder recently; null when unknown.
    reported_nearby: bool | None = None


class LeaderboardSpeciesResponse(BaseModel):
    span: LeaderboardSpan
    window_start: str
    window_end: str
    # Whether a guest's allowance moved window_start later than the span asks for.
    window_shortened: bool = False
    history_start: str | None = None
    previous_window_complete: bool = False
    # Why the previous window is no fair comparison whatever the history holds, or null when it is:
    # a clock change in today, a guest's allowance cutting either window, or cleanup having removed
    # captures from part of one.
    previous_window_mismatch: WindowMismatch | None = None
    # The eBird check behind reported_nearby, or null when it did not run.
    nearby_radius_km: int | None = None
    nearby_days_back: int | None = None
    # Whether that check ran: "off" when eBird or the feeder location is not set up, which is not
    # pending work; "unavailable" when it is set up but no current report exists, because the lookup
    # failed and at most an expired report is left, so nothing was measured now.
    nearby_check: Literal["checked", "off", "unavailable"]
    species: list[LeaderboardSpeciesItemResponse]


def _parse_cached_at(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _is_cache_valid(info: SpeciesInfo, cached_at: datetime | None, cache_key: str | None = None) -> bool:
    if not cached_at:
        return False
    is_success = bool(info.thumbnail_url or info.extract)
    if is_success:
        cache_ttl = CACHE_TTL_SUCCESS
    elif cache_key is not None and cache_key in _definitive_misses:
        cache_ttl = CACHE_TTL_NOT_FOUND
    else:
        cache_ttl = CACHE_TTL_FAILURE
    return datetime.now() - cached_at < cache_ttl


def _normalize_provider(provider: str | None) -> str:
    if not provider:
        return "wikipedia"
    normalized = provider.strip().lower()
    if normalized in ("inat", "inaturalist"):
        return "inaturalist"
    if normalized in ("wiki", "wikipedia"):
        return "wikipedia"
    if normalized == "ebird":
        return "ebird"
    if normalized == "disabled":
        return "wikipedia"
    return normalized


def _resolve_summary_sources() -> list[str]:
    effective = get_effective_enrichment_settings()
    mode = (effective["mode"] or "per_enrichment").strip().lower()
    if mode == "single":
        primary = _normalize_provider(effective["single_provider"])
    else:
        primary = _normalize_provider(effective["summary_source"])
    fallback = "wikipedia" if primary != "wikipedia" else "inaturalist"
    return [primary, fallback]


async def _get_gbif_taxon_key(name: str) -> int | None:
    if not name:
        return None
    normalized = name.strip().lower()
    cached = _gbif_cache.get(normalized)
    if cached and datetime.now() - cached[1] < GBIF_CACHE_TTL:
        return cached[0]

    params = {"name": name}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(GBIF_MATCH_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        log.warning("GBIF match failed", species=name, error=safe_error_message(e))
        return None

    key = data.get("usageKey") or data.get("speciesKey") or None
    if key is not None:
        try:
            key = int(key)
        except (TypeError, ValueError):
            key = None

    _gbif_cache[normalized] = (key, datetime.now())
    return key


async def _lookup_taxa_id(species_name: str, language: str | None = None) -> int | None:
    async with get_db() as db:
        repo = DetectionRepository(db)
        taxonomy = await repo.get_taxonomy_names(species_name, language=language)
    if taxonomy.get("taxa_id") is not None:
        return int(taxonomy["taxa_id"])
    return None


async def _lookup_scientific_name(species_name: str, language: str | None = None) -> str | None:
    """The scientific name the taxonomy cache holds for a bird, or None when it does not know it.

    A description fetched by name is checked against this identity before it is cached or shown.
    """
    async with get_db() as db:
        taxonomy = await DetectionRepository(db).get_taxonomy_names(species_name, language=language)
    scientific_name = str(taxonomy.get("scientific_name") or "").strip()
    return scientific_name or None


def _should_hydrate_species_label(label: str) -> bool:
    normalized = (label or "").strip().lower()
    if not normalized:
        return False
    if normalized in SKIP_LOOKUP_NORMALIZED:
        return False
    unknown_labels = getattr(settings.classification, "unknown_bird_labels", None) or []
    if normalized in {str(name).lower() for name in unknown_labels}:
        return False
    return True


def _canonical_species_response_name(
    species_label: str | None,
    common_name: str | None,
    scientific_name: str | None,
) -> str | None:
    if common_name:
        return common_name
    if scientific_name:
        return scientific_name
    return species_label


_ACTIVE_SPECIES_SEARCH_REPO: ContextVar[SpeciesRepository | None] = ContextVar(
    "_ACTIVE_SPECIES_SEARCH_REPO", default=None
)


async def _lookup_species_search_taxonomy(
    db,
    *,
    label: str,
    lang: str,
) -> tuple[str | None, str | None, int | None]:
    candidates: list[str] = []
    left, right = _split_species_alias_parts(label)
    for candidate in [label, left, right, *_parse_species_alias_label(label)]:
        text = str(candidate or "").strip()
        if text and text not in candidates:
            candidates.append(text)

    active_repo = _ACTIVE_SPECIES_SEARCH_REPO.get()
    species_repo = active_repo if (active_repo is not None and active_repo.db is db) else SpeciesRepository(db)
    taxonomy = await species_repo.lookup_taxonomy_for_names(candidates, lang, accept_not_found=False)
    if taxonomy:
        return taxonomy

    scientific_name, common_name = _parse_species_alias_label(label)
    return scientific_name, common_name, None


def _species_search_result_key(result: dict) -> str:
    # Scientific name is the stable identity across the sources this endpoint
    # searches. Keying on taxa id first split one species into two rows whenever
    # the id resolved for the classifier label but not the stored detection label,
    # or the reverse.
    scientific_name = str(result.get("scientific_name") or "").strip()
    if scientific_name:
        return f"sci:{scientific_name.casefold()}"
    taxa_id = result.get("taxa_id")
    if taxa_id is not None:
        return f"taxa:{taxa_id}"
    common_name = str(result.get("common_name") or "").strip()
    if common_name:
        return f"common:{common_name.casefold()}"
    display_name = str(result.get("display_name") or result.get("id") or "").strip()
    return f"label:{display_name.casefold()}"


def _pick_preferred_species_search_result(existing: dict, candidate: dict) -> dict:
    existing_taxa = existing.get("taxa_id")
    candidate_taxa = candidate.get("taxa_id")
    if existing_taxa is None and candidate_taxa is not None:
        return candidate
    if candidate_taxa is None and existing_taxa is not None:
        return existing

    existing_sci = bool(existing.get("scientific_name"))
    candidate_sci = bool(candidate.get("scientific_name"))
    if not existing_sci and candidate_sci:
        return candidate
    if existing_sci and not candidate_sci:
        return existing

    existing_common = bool(existing.get("common_name"))
    candidate_common = bool(candidate.get("common_name"))
    if not existing_common and candidate_common:
        return candidate
    if existing_common and not candidate_common:
        return existing

    return existing


def _dedupe_species_search_results(results: list[dict]) -> list[dict]:
    """One row per species, in first-seen order, keeping the row with the fullest taxonomy.

    The surviving row borrows any name or id it lacks from the row it replaces, so merging never
    loses a name one of the labels had already resolved.
    """
    deduped: dict[str, dict] = {}
    for result in results:
        key = _species_search_result_key(result)
        existing = deduped.get(key)
        if existing is None:
            deduped[key] = result
            continue
        survivor = _pick_preferred_species_search_result(existing, result)
        replaced = result if survivor is existing else existing
        merged = dict(survivor)
        for field in ("scientific_name", "common_name", "taxa_id", "canonical_common_name"):
            if merged.get(field) in (None, "") and replaced.get(field) not in (None, ""):
                merged[field] = replaced[field]
        deduped[key] = merged
    return list(deduped.values())


async def _hydrate_species_search_results(
    results: list[dict],
    lang: str,
) -> None:
    """Best-effort enrichment for labels lacking common/scientific names."""
    candidates: list[dict] = []
    for result in results:
        if result.get("scientific_name") and result.get("common_name"):
            continue
        label = str(result.get("id") or result.get("display_name") or "").strip()
        if not _should_hydrate_species_label(label):
            continue
        candidates.append(result)
        if len(candidates) >= SPECIES_SEARCH_HYDRATE_MAX:
            break

    if not candidates:
        return

    semaphore = asyncio.Semaphore(SPECIES_SEARCH_HYDRATE_CONCURRENCY)

    async def _hydrate_one(item: dict) -> None:
        label = str(item.get("id") or item.get("display_name") or "").strip()
        if not label:
            return
        lookup_label = collapse_classifier_label(label, strategy="strip_trailing_parenthetical")
        async with semaphore:
            try:
                taxonomy = await asyncio.wait_for(
                    taxonomy_service.get_names(lookup_label),
                    timeout=SPECIES_SEARCH_HYDRATE_LOOKUP_TIMEOUT,
                )
            except Exception as exc:
                log.warning("Species search taxonomy hydration failed", label=label, error=safe_error_message(exc))
                return

            # A miss hands back the searched text as its scientific name. Offering that would let
            # the blocked species picker save an identity nothing resolved (#1166).
            if not taxonomy or taxonomy.get("is_not_found"):
                return

            scientific_name = taxonomy.get("scientific_name")
            if not item.get("scientific_name") and scientific_name:
                item["scientific_name"] = scientific_name

            common_name = taxonomy.get("common_name")
            taxa_id = taxonomy.get("taxa_id")
            if item.get("scientific_name") == scientific_name:
                if item.get("taxa_id") is None:
                    item["taxa_id"] = taxa_id
                item.setdefault("canonical_common_name", common_name)
            if lang != "en" and taxa_id:
                try:
                    localized = await asyncio.wait_for(
                        taxonomy_service.get_localized_common_name(int(taxa_id), lang),
                        timeout=SPECIES_SEARCH_HYDRATE_TRANSLATION_TIMEOUT,
                    )
                    if localized:
                        common_name = localized
                except Exception as exc:
                    log.warning(
                        "Species search localized taxonomy hydration failed",
                        label=label,
                        taxa_id=taxa_id,
                        lang=lang,
                        error=safe_error_message(exc),
                    )

            if not item.get("common_name") and common_name:
                item["common_name"] = common_name

    await asyncio.gather(*(_hydrate_one(item) for item in candidates), return_exceptions=True)


def _species_unified_metrics_key(row: dict) -> str | None:
    """The grouping key the repository already computed for this row.

    This used to rebuild the key in Python from `taxa_id`, then scientific name,
    then display name. That is the same rule the repository applies in SQL, and
    two copies of one rule drift: when the SQL key gained catalogue identity and
    a namespace, a Python copy would have matched nothing and every species
    would have shown a flat trend with no error to notice.
    """
    key = row.get("unified_key")
    return str(key) if key else None


def _to_utc_naive(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _accumulate_local_distributions(
    distributions: tuple[list[int], list[int], list[int]],
    hourly_counts: list[tuple[datetime, int]],
    user_tz,
) -> None:
    hourly, daily, monthly = distributions
    for bucket_start, count in hourly_counts:
        if count <= 0:
            continue
        local_dt = bucket_start.replace(tzinfo=timezone.utc).astimezone(user_tz)
        hourly[local_dt.hour] += count
        daily[(local_dt.weekday() + 1) % 7] += count  # 0=Sunday..6=Saturday
        monthly[local_dt.month - 1] += count


async def _get_cached_species_info(
    species_name: str, taxa_id: int | None, language: str, refresh: bool
) -> SpeciesInfo | None:
    if refresh:
        return None

    cache_key = f"{species_name}:{language}"
    if cache_key in _wiki_cache:
        info, cached_at = _wiki_cache[cache_key]
        if _is_cache_valid(info, cached_at, cache_key):
            log.debug("Returning cached species info (memory)", species=species_name)
            return info

    async with get_db() as db:
        row = await SpeciesRepository(db).get_cached_info(species_name=species_name, taxa_id=taxa_id, language=language)

    if not row:
        return None

    cached_at = _parse_cached_at(row[11])
    info = SpeciesInfo(
        title=row[0] or species_name,
        description=row[1],
        extract=row[2],
        thumbnail_url=row[3],
        wikipedia_url=row[4],
        source=row[5],
        source_url=row[6],
        summary_source=row[7],
        summary_source_url=row[8],
        scientific_name=row[9],
        conservation_status=row[10],
        cached_at=cached_at,
        taxa_id=row[12],
    )
    info.mark_identity_checked(bool(row[13]))

    if _is_cache_valid(info, cached_at, cache_key):
        _wiki_cache[cache_key] = (info, cached_at or datetime.now())
        log.debug("Returning cached species info (db)", species=species_name)
        return info

    return None


async def _save_species_info(species_name: str, taxa_id: int | None, language: str, info: SpeciesInfo) -> None:
    cached_at = datetime.now()
    info.cached_at = cached_at
    async with get_db() as db:
        await SpeciesRepository(db).save_cached_info(
            species_name=species_name,
            taxa_id=taxa_id,
            language=language,
            values=info.model_dump(),
            cached_at=cached_at,
            identity_checked=info.identity_checked,
        )


def _is_blocked_search_result(label: str, result: dict) -> bool:
    return is_blocked_species(
        blocked_labels=settings.classification.blocked_labels,
        blocked_species=settings.classification.blocked_species,
        label=label,
        scientific_name=result["scientific_name"],
        common_name=result["common_name"],
        taxa_id=result["taxa_id"],
        extra_labels=[result.get("canonical_common_name")],
    )


@router.get("/species/search", response_model=list[SpeciesSearchResult])
@guest_rate_limit()
async def search_species(
    request: Request,
    q: str = "",
    limit: int = 50,
    hydrate_missing: bool = Query(False, description="Best-effort hydrate missing taxonomy/common names"),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
):
    """Species matching `q` among classifier labels and cached or stored taxa, with taxonomy.

    An empty `q` is a picker opening and returns only the species this feeder has recorded.
    """
    q = (q or "").strip()
    limit = max(1, min(limit, 100))
    lang = get_user_language(request)

    async with get_db() as db:
        if q:
            q_folded = fold_species_search_text(q)
            labels = [label for label in get_classifier().labels if not should_hide_species_label(label)]
            # Each source keeps its own budget: truncating the union let a
            # model whose label list matched the query fifty times push every
            # detection-derived species out of the payload, and the block list
            # can only offer what this search returns (#311).
            stored_matches = [
                label
                for label in await SpeciesRepository(db).search_labels(q, lang, limit=limit * 4)
                if not should_hide_species_label(label)
            ][:limit]
            label_budget = max(limit - len(stored_matches), limit // 2)
            label_matches = [label for label in labels if q_folded in fold_species_search_text(label)][:label_budget]

            seen = set()
            matches = [m for m in label_matches + stored_matches if not (m in seen or seen.add(m))]
        else:
            # An empty query is a picker opening: only the species this feeder has
            # recorded, most visible captures first (#503). Model labels never recorded
            # here used to pad the page under "Seen at this feeder", one click from a
            # wrong record (#1175); typing reaches every other species. Owners only:
            # the ranking counts all history, which a guest's window may not cover.
            matches = (
                [
                    label
                    for label in await SpeciesRepository(db).most_detected_labels()
                    if not should_hide_species_label(label)
                ]
                if auth.is_owner
                else []
            )

        looked_up: list[dict] = []
        kept_species: set[str] = set()
        repo_token = _ACTIVE_SPECIES_SEARCH_REPO.set(SpeciesRepository(db))
        try:
            for label in matches:
                if not q and len(kept_species) >= limit:
                    break
                sci_name, common_name, taxa_id = await _lookup_species_search_taxonomy(
                    db,
                    label=label,
                    lang=lang,
                )
                canonical_id = sci_name or common_name or label
                result = {
                    "id": canonical_id,
                    "display_name": canonical_id,
                    "scientific_name": sci_name,
                    "common_name": common_name,
                    "taxa_id": taxa_id,
                }
                # A blocked species is never named again, so it is not offered as seen here. A typed
                # search still finds it: the block list in Settings is chosen from that search.
                if not q and _is_blocked_search_result(label, result):
                    continue
                kept_species.add(_species_search_result_key(result))
                looked_up.append(result)
        finally:
            _ACTIVE_SPECIES_SEARCH_REPO.reset(repo_token)

        results = _dedupe_species_search_results(looked_up)[:limit]

    if hydrate_missing and results:
        await _hydrate_species_search_results(results, lang)
        if not q:
            # Hydration can be the first to name a recorded label's species, and that species may be
            # blocked: offering it as seen here would only end in a refused pick.
            results = [result for result in results if not _is_blocked_search_result(result["id"], result)]
        # Hydration can reveal that two labels name the same species after the
        # first pass already decided they were different.
        results = _dedupe_species_search_results(results)

    await _add_names_to_save(results, lang)
    return results


async def _add_names_to_save(results: list[dict], lang: str) -> None:
    """In place: the name a saved entry keeps, which does not depend on the reader's language.

    Only a taxon's name is ever translated here, so a result without a taxon id already shows the
    name it was found under.
    """
    for result in results:
        result["canonical_common_name"] = result.get("canonical_common_name") or result.get("common_name")
    translated = [result for result in results if result.get("taxa_id") and lang != "en"]
    if not translated:
        return
    async with get_db() as db:
        for result in translated:
            canonical = await taxonomy_service.get_canonical_english_name(int(result["taxa_id"]), db=db)
            if canonical:
                result["canonical_common_name"] = canonical


def _is_bird_article(data: dict) -> bool:
    return _bird_relevance_score(data) >= 2


def _normalize_lookup_text(value: str | None) -> str:
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = re.sub(r"[_\-]+", " ", normalized)
    normalized = re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE)
    return re.sub(r"\s+", " ", normalized).strip()


def _tokenize_lookup_text(value: str | None) -> set[str]:
    normalized = _normalize_lookup_text(value)
    if not normalized:
        return set()
    return {token for token in normalized.split() if len(token) > 1}


def _contains_lookup_term(text: str, term: str) -> bool:
    # For short ASCII terms (e.g. "ave"), enforce word boundaries to avoid substring noise.
    if term.isascii() and len(term) <= 3:
        return re.search(rf"\b{re.escape(term)}\b", text) is not None
    return term in text


BIRD_DESCRIPTION_PHRASES = {
    # English
    "species of bird",
    "species of passerine",
    "species of songbird",
    "genus of bird",
    "genus of birds",
    "family of bird",
    "family of birds",
    "order of birds",
    "class of birds",
    # German
    "vogelart",
    "art der vögel",
    "familie der vögel",
    "gattung der vögel",
    # French
    "espèce d oiseau",
    "famille d oiseaux",
    "genre d oiseaux",
    # Spanish
    "especie de ave",
    "especie de pájaro",
    "familia de aves",
    "género de aves",
    # Italian
    "specie di uccello",
    "famiglia di uccelli",
    "genere di uccelli",
    # Portuguese
    "espécie de ave",
    "família de aves",
    # Russian
    "вид птиц",
    "вид птицы",
    "семейство птиц",
    "род птиц",
}


BIRD_TERMS = {
    # English stems
    "bird",
    "avian",
    "passerine",
    "songbird",
    # Romance/Germanic
    "oiseau",
    "uccell",
    "vogel",
    "ave",
    "aves",
    "pajaro",
    "pájaro",
    # Slavic / Cyrillic stems
    "птиц",
    "птица",
    "птич",
    "воробьинообраз",
    "синиц",
    # CJK
    "鳥",
    "鸟",
}


BIRD_TAXONOMY_TERMS = {
    "aves",
    "passeriformes",
    "oscine",
    "paridae",
    "corvidae",
    "fringillidae",
    "turdidae",
    "accipitridae",
    "anatidae",
    "picidae",
    "strigidae",
    "columbidae",
    "hirundinidae",
    "emberizidae",
    "ictenidae",
}


def _bird_relevance_score(data: dict) -> int:
    description = _normalize_lookup_text(data.get("description") or "")
    extract = _normalize_lookup_text(data.get("extract") or "")
    combined = f"{description} {extract}".strip()
    if not combined:
        return 0

    score = 0

    description_hits = sum(1 for phrase in BIRD_DESCRIPTION_PHRASES if phrase in description)
    if description_hits:
        score += 6 + min(2, description_hits - 1)

    bird_term_hits = sum(1 for term in BIRD_TERMS if _contains_lookup_term(combined, term))
    score += min(4, bird_term_hits)

    taxonomy_hits = sum(1 for term in BIRD_TAXONOMY_TERMS if _contains_lookup_term(combined, term))
    if taxonomy_hits:
        score += 2 + min(2, taxonomy_hits - 1)

    # Russian pages often use "вид рода ..." plus bird clues in extract.
    if "вид рода" in description and any(
        term in combined for term in ("птиц", "птица", "воробьинообраз", "paridae", "aves")
    ):
        score += 2

    return score


def _name_match_score(article_title: str | None, requested_name: str) -> int:
    title_norm = _normalize_lookup_text(article_title)
    requested_norm = _normalize_lookup_text(requested_name)
    if not title_norm or not requested_norm:
        return 0

    if title_norm == requested_norm:
        return 12

    score = 0
    if requested_norm in title_norm or title_norm in requested_norm:
        score = max(score, 8)

    requested_tokens = _tokenize_lookup_text(requested_name)
    title_tokens = _tokenize_lookup_text(article_title)
    if requested_tokens and title_tokens:
        overlap_ratio = len(requested_tokens & title_tokens) / max(1, len(requested_tokens))
        if overlap_ratio >= 0.75:
            score = max(score, 7)
        elif overlap_ratio >= 0.5:
            score = max(score, 5)
        elif overlap_ratio >= 0.25:
            score = max(score, 3)

    return score


def _scientific_name_match_score(data: dict, expected_scientific_name: str | None) -> int:
    if not expected_scientific_name:
        return 0

    scientific_norm = _normalize_lookup_text(expected_scientific_name)
    if not scientific_norm:
        return 0

    combined = _normalize_lookup_text(
        " ".join(
            [
                data.get("title") or "",
                data.get("description") or "",
                data.get("extract") or "",
            ]
        )
    )
    if not combined:
        return 0

    if scientific_norm in combined:
        return 10

    parts = scientific_norm.split()
    if len(parts) >= 2 and parts[0] in combined and parts[1] in combined:
        return 7
    if parts and parts[0] in combined:
        return 3
    return 0


def _score_wikipedia_candidate(
    data: dict,
    requested_name: str,
    expected_scientific_name: str | None = None,
) -> int:
    bird_score = _bird_relevance_score(data)
    if bird_score <= 0:
        return 0

    name_score = _name_match_score(data.get("title"), requested_name)
    scientific_score = _scientific_name_match_score(data, expected_scientific_name)
    if name_score <= 0 and scientific_score <= 0:
        return 0

    # Keep name/scientific agreement dominant while still preferring stronger bird evidence.
    return (name_score * 100) + (scientific_score * 100) + bird_score


def _inaturalist_name_match_score(taxon: dict, requested_name: str) -> int:
    requested_norm = _normalize_lookup_text(requested_name)
    if not requested_norm:
        return 0

    best_score = 0
    requested_tokens = _tokenize_lookup_text(requested_name)

    weighted_fields = [
        (taxon.get("matched_term"), 16),
        (taxon.get("preferred_common_name"), 14),
        (taxon.get("name"), 13),
        (taxon.get("english_common_name"), 10),
    ]

    for raw_value, exact_weight in weighted_fields:
        normalized = _normalize_lookup_text(raw_value)
        if not normalized:
            continue

        field_score = 0
        if normalized == requested_norm:
            field_score = max(field_score, exact_weight)
        elif requested_norm in normalized or normalized in requested_norm:
            field_score = max(field_score, 8)

        field_tokens = _tokenize_lookup_text(raw_value)
        if requested_tokens and field_tokens:
            overlap = len(requested_tokens & field_tokens) / max(1, len(requested_tokens))
            if overlap >= 0.75:
                field_score = max(field_score, 7)
            elif overlap >= 0.5:
                field_score = max(field_score, 5)
            elif overlap >= 0.25:
                field_score = max(field_score, 3)

        best_score = max(best_score, field_score)

    return best_score


def _score_inaturalist_candidate(
    taxon: dict,
    requested_name: str,
    expected_scientific_name: str | None = None,
) -> int:
    iconic_taxon = _normalize_lookup_text(taxon.get("iconic_taxon_name"))
    scientific_name = _normalize_lookup_text(taxon.get("name"))
    expected_scientific = _normalize_lookup_text(expected_scientific_name)

    scientific_score = 0
    if expected_scientific:
        if scientific_name == expected_scientific:
            scientific_score = 16
        elif scientific_name and expected_scientific in scientific_name:
            scientific_score = 8

    if iconic_taxon != "aves" and scientific_score <= 0:
        return 0

    name_score = _inaturalist_name_match_score(taxon, requested_name)
    if name_score <= 0 and scientific_score <= 0:
        return 0

    rank_score = {
        "species": 5,
        "subspecies": 4,
        "complex": 3,
        "hybrid": 2,
        "variety": 1,
        "form": 1,
    }.get(_normalize_lookup_text(taxon.get("rank")), 0)

    active_score = 1 if taxon.get("is_active", True) else 0
    iconic_score = 2 if iconic_taxon == "aves" else 0

    return ((name_score + scientific_score) * 100) + (rank_score * 10) + (active_score * 2) + iconic_score


def _select_inaturalist_candidate(
    candidates: list[dict],
    requested_name: str,
    expected_scientific_name: str | None = None,
) -> tuple[dict | None, int]:
    best_taxon = None
    best_score = 0
    for taxon in candidates:
        score = _score_inaturalist_candidate(
            taxon,
            requested_name=requested_name,
            expected_scientific_name=expected_scientific_name,
        )
        if score > best_score:
            best_score = score
            best_taxon = taxon
    return best_taxon, best_score


def _dedupe_inaturalist_candidates(candidates: list[dict]) -> list[dict]:
    deduped: list[dict] = []
    seen_ids: set[int] = set()
    seen_fallback: set[str] = set()

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue

        taxon_id = candidate.get("id")
        if isinstance(taxon_id, int):
            if taxon_id in seen_ids:
                continue
            seen_ids.add(taxon_id)
            deduped.append(candidate)
            continue

        fallback_key = _normalize_lookup_text(
            f"{candidate.get('name') or ''}|{candidate.get('preferred_common_name') or ''}"
        )
        if fallback_key and fallback_key not in seen_fallback:
            seen_fallback.add(fallback_key)
            deduped.append(candidate)

    return deduped


@router.get("/species", response_model=list[SpeciesCountItem])
async def get_species_list(request: Request, auth: AuthContext = Depends(get_auth_context_with_legacy)):
    """Get list of all species with counts."""
    lang = get_user_language(request)
    bounds = {} if auth.is_owner else public_event_query_bounds()
    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.ensure_recent_rollups(90)
        # The all-time count keeps the captures an age cleanup removed: a sealed day counts from its
        # daily total and its kept captures are left out, so nothing counts twice (#949).
        zone = instance_timezone()
        guest_start = bounds["start_date"].replace(tzinfo=None) if bounds else None
        sealed = await sealed_species_counts(
            db,
            [CountWindow(guest_start, datetime.now(timezone.utc).replace(tzinfo=None))],
            zone=zone,
            floor=first_whole_day(guest_start, zone) if guest_start else None,
        )
        sealed_unknown = sealed.pop_unknown()
        stats = with_sealed_species(
            await repo.get_species_leaderboard_base(**bounds, sealed_ranges=sealed.ranges), sealed.by_key
        )
        unified_metrics = await repo.get_unified_species_window_metrics(**bounds)
        manual_by_taxa, manual_by_sci = await load_manual_common_name_overrides(
            db,
            taxa_ids=(s.get("taxa_id") for s in stats),
            scientific_names=(s.get("scientific_name") for s in stats),
        )
        unknown_stats = await repo.get_species_aggregate_for_name("Unknown Bird", **bounds, sealed_ranges=sealed.ranges)
        if sealed_unknown:
            unknown_stats = unknown_stats or {"count": 0}
            unknown_stats["count"] += sum(species.captures[0] for species in sealed_unknown)
        unknown_rollup = (
            await repo.get_window_metrics_for_species_name("Unknown Bird", **bounds)
            if unknown_stats and unknown_stats["count"] > 0
            else None
        )

    # Transform unknown bird labels for display and aggregate counts
    unknown_labels = settings.classification.unknown_bird_labels
    filtered_stats = []

    # One batched lookup for the whole page rather than a query per row.
    # A group is named from its catalogue identity so a merged taxon reads
    # consistently, instead of taking whichever of its rows sorted last.
    from app.services.species_names import species_name_lookup

    catalogue_names = await asyncio.to_thread(
        species_name_lookup.display_names,
        [s.get("species_id") for s in stats if s.get("species_id") is not None],
        language=lang,
    )
    local_by_species: dict[int, str] = {}
    local_by_sci: dict[str, str] = {}
    if lang != "en":
        fallback_items = [
            (s.get("species_id"), s.get("scientific_name"))
            for s in stats
            if s.get("taxa_id") is None
            and not bool(str(s.get("manual_common_name") or "").strip())
            and str(s.get("scientific_name") or "").strip().casefold() not in manual_by_sci
            and not catalogue_names.get(s.get("species_id"))
            and (s.get("species_id") is not None or s.get("scientific_name"))
        ]
        if fallback_items:
            local_by_species, local_by_sci = await resolve_local_localized_names(fallback_items, lang)

    for s in stats:
        if s["species"] in unknown_labels or should_hide_species_label(s["species"]):
            continue
        metrics_key = _species_unified_metrics_key(s)
        metrics = unified_metrics.get(metrics_key or "", {})
        trend_delta = metrics.get("count_7d", 0) - metrics.get("count_prev_7d", 0)
        trend_pct = 0.0
        prev = metrics.get("count_prev_7d", 0)
        if prev > 0:
            trend_pct = (trend_delta / prev) * 100.0

        common_name = s.get("common_name")
        taxa_id = s.get("taxa_id")
        sci_key = str(s.get("scientific_name") or "").strip().casefold() or None
        # An owner rename is the person's own decision and outranks every
        # source. Below it the catalogue is preferred, because its names are
        # curated per language and cover locales the providers do not.
        manual_override = (
            str(s.get("manual_common_name") or "").strip()
            or (manual_by_taxa.get(taxa_id) if taxa_id else None)
            or (manual_by_sci.get(sci_key) if sci_key else None)
        )
        owner_renamed = bool(manual_override)
        if manual_override:
            common_name = manual_override
        catalogue_name = None if owner_renamed else catalogue_names.get(s.get("species_id"))
        if catalogue_name:
            common_name = catalogue_name
        elif not owner_renamed:
            localized = None
            if taxa_id:
                if lang != "en":
                    localized = await taxonomy_service.get_localized_common_name(taxa_id, lang)
                else:
                    localized = await taxonomy_service.get_canonical_english_name(taxa_id)
            elif lang != "en":
                sid = s.get("species_id")
                localized = (local_by_species.get(sid) if sid is not None else None) or (
                    local_by_sci.get(sci_key) if sci_key else None
                )
            if localized:
                common_name = localized

        filtered_stats.append(
            {
                "species": _canonical_species_response_name(
                    s["species"],
                    common_name,
                    s.get("scientific_name"),
                ),
                "count": s["count"],
                "scientific_name": s.get("scientific_name"),
                "common_name": common_name,
                "taxa_id": taxa_id,
                "first_seen": s.get("first_seen"),
                "last_seen": s.get("last_seen"),
                "avg_confidence": s.get("avg_confidence"),
                "max_confidence": s.get("max_confidence"),
                "min_confidence": s.get("min_confidence"),
                "camera_count": s.get("camera_count"),
                "count_1d": metrics.get("count_1d", 0),
                "count_7d": metrics.get("count_7d", 0),
                "count_30d": metrics.get("count_30d", 0),
                "days_seen_14d": metrics.get("days_seen_14d", 0),
                "days_seen_30d": metrics.get("days_seen_30d", 0),
                "trend_delta": trend_delta,
                "trend_percent": trend_pct,
            }
        )

    # Add aggregated "Unknown Bird" entry if any were found
    if unknown_stats and unknown_stats["count"] > 0 and unknown_rollup is not None:
        trend_delta = unknown_rollup.get("count_7d", 0) - unknown_rollup.get("count_prev_7d", 0)
        trend_pct = 0.0
        prev = unknown_rollup.get("count_prev_7d", 0)
        if prev > 0:
            trend_pct = (trend_delta / prev) * 100.0
        filtered_stats.append(
            {
                "species": "Unknown Bird",
                "count": unknown_stats["count"],
                "scientific_name": None,
                "common_name": None,
                "first_seen": unknown_stats.get("first_seen"),
                "last_seen": unknown_stats.get("last_seen"),
                "avg_confidence": unknown_stats.get("avg_confidence"),
                "max_confidence": unknown_stats.get("max_confidence"),
                "min_confidence": unknown_stats.get("min_confidence"),
                "camera_count": unknown_stats.get("camera_count"),
                "count_1d": unknown_rollup.get("count_1d", 0),
                "count_7d": unknown_rollup.get("count_7d", 0),
                "count_30d": unknown_rollup.get("count_30d", 0),
                "days_seen_14d": unknown_rollup.get("days_seen_14d", 0),
                "days_seen_30d": unknown_rollup.get("days_seen_30d", 0),
                "trend_delta": trend_delta,
                "trend_percent": trend_pct,
            }
        )
        # Re-sort by count descending
        filtered_stats.sort(key=lambda x: x["count"], reverse=True)

    return filtered_stats


def _measured_confidence(row: dict) -> float | None:
    """The window's average score, or None when no stored capture in it was scored."""
    if int(row.get("window_scored_count") or 0) == 0:
        return None
    return float(row.get("window_avg_confidence") or 0.0)


def _sealed_leaderboard_row(species: SealedSpecies, *, counts: bool = True) -> dict:
    """A leaderboard row for captures only a daily total or a lost-capture record still holds.

    It has counts but no capture times, scores or cameras to describe.
    """
    return {
        "species": species.species,
        "scientific_name": species.scientific_name,
        "common_name": species.common_name,
        "taxa_id": species.taxa_id,
        "window_count": species.captures[0] if counts else 0,
        "prev_count": species.captures[1] if counts else 0,
        "window_visit_count": species.visits[0] if counts else 0,
        "prev_visit_count": species.visits[1] if counts else 0,
        "window_first_seen": None,
        "window_last_seen": None,
        "window_avg_confidence": 0.0,
        "window_scored_count": 0,
        "window_camera_count": 0,
        "window_confirmed_count": 0,
        "window_audio_confirmed_count": 0,
    }


@router.get("/leaderboard/species", response_model=LeaderboardSpeciesResponse)
@guest_rate_limit()
async def get_leaderboard_species(
    request: Request,
    auth: AuthContext = Depends(get_auth_context_with_legacy),
    span: LeaderboardSpan = Query(
        "week",
        description=f"{LEADERBOARD_SPAN_DESCRIPTION} `all`: the whole history, with no window before it to compare.",
    ),
    start_date: CalendarDay | None = Query(
        None,
        description=f"First day (inclusive, required when `span` is `custom`): {CALENDAR_DAY_HELP}",
    ),
    end_date: CalendarDay | None = Query(
        None,
        description=f"Last day (inclusive, required when `span` is `custom`): {CALENDAR_DAY_HELP}",
    ),
):
    """Leaderboard species stats for a window aligned to the current time or a custom date range.

    Span definitions:
    - today: local midnight to now, compared with yesterday up to the same time of day
    - day: last 24 hours, this local hour so far and the 23 before it
    - week: last 7 days, today so far and the 6 whole local days before it
    - month: last 30 days, today so far and the 29 whole local days before it
    - day, week and month are compared with the same elapsed length 1, 7 or 30 days earlier
    - all: the whole history, counted by the same visit rule, with nothing earlier to compare
    - custom: inclusive local calendar days [start_date, end_date], compared with the preceding N days
    """
    lang = get_user_language(request)
    now = datetime.now(timezone.utc)
    bounds = {} if auth.is_owner else public_event_query_bounds(now)
    try:
        windows = span_windows(
            span,
            now=now,
            zone=calendar_timezone(request),
            start_date=start_date,
            end_date=end_date,
            floor=bounds["start_date"].replace(tzinfo=None) if bounds else None,
            ceiling=bounds["end_date"].replace(tzinfo=None) if bounds.get("end_date") else None,
        )
    except CustomWindowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    window_start, window_end = windows.start, windows.end
    prev_start, prev_end = windows.prev_start, windows.prev_end
    unknown_labels = settings.classification.unknown_bird_labels

    # Read everything the database has to say first and give the connection back.
    # Naming each species below can ask iNaturalist over the network with a ten
    # second timeout, and doing that while holding one of five pooled connections
    # is what an owner's diagnostics showed as this route holding one for 5.1 s.
    async with get_db() as db:
        repo = DetectionRepository(db)
        # Days an age cleanup sealed are counted from their daily totals, so the board keeps its
        # counts after cleanup; their stored captures are left out so nothing counts twice (#949).
        zone = instance_timezone()
        guest_start = None if auth.is_owner else bounds["start_date"].replace(tzinfo=None)
        # A guest sees no sealed day that began before their window, not even its boundary day.
        history_floor = first_whole_day(guest_start, zone) if guest_start else None
        # Today (and custom today..today) counts stored captures alone, as its hourly chart does:
        # a local day lengthened by a clock change can hold a whole sealed instance day whose total
        # the chart would not show.
        totals_count = not windows.single_day_today
        sealed = await sealed_species_counts(
            db,
            [CountWindow(window_start, window_end), CountWindow(prev_start, prev_end)],
            zone=zone,
            floor=history_floor,
            totals=totals_count,
        )
        sealed_unknown = sealed.pop_unknown()
        # One fold per window serves the ranked species and the Unknown bird row alike: over the
        # whole history the fold is most of this route's cost (#1148).
        visit_counts = await repo.leaderboard_visit_counts(
            window_start=window_start,
            window_end=window_end,
            prev_start=prev_start,
            prev_end=prev_end,
            sealed_ranges=sealed.ranges,
            selected_species="Unknown Bird",
        )
        rows = await repo.get_species_leaderboard_window(
            window_start=window_start,
            window_end=window_end,
            prev_start=prev_start,
            prev_end=prev_end,
            public_audio_evidence=not auth.is_owner,
            sealed_ranges=sealed.ranges,
            sealed_rows={key: _sealed_leaderboard_row(species) for key, species in sealed.by_key.items()},
            visit_counts=visit_counts,
        )
        unknown = await repo.get_species_leaderboard_window_for_name(
            species_name="Unknown Bird",
            window_start=window_start,
            window_end=window_end,
            prev_start=prev_start,
            prev_end=prev_end,
            public_audio_evidence=not auth.is_owner,
            sealed_ranges=sealed.ranges,
            visit_counts=visit_counts,
        )
        if sealed_unknown:
            unknown = unknown or _sealed_leaderboard_row(sealed_unknown[0], counts=False)
            for species in sealed_unknown:
                unknown["window_count"] += species.captures[0]
                unknown["prev_count"] += species.captures[1]
                unknown["window_visit_count"] += species.visits[0]
                unknown["prev_visit_count"] += species.visits[1]
        oldest_stored, _ = await repo.get_detection_time_bounds(**bounds)
        totals_repo = DailyTotalsRepository(db)
        # A compared window that takes in a sealed day its total cannot stand for counts only the
        # captures cleanup kept, so the trend would compare a part with a whole.
        sealed_nearby = await totals_repo.sealed_days(
            local_date(min(window_start, prev_start), zone=zone), local_date(windows.reported_end, zone=zone)
        )
        cleanup_cut = any(
            sealed_history_cuts(start, end, sealed_nearby, zone, totals_count=totals_count)
            for start, end in ((window_start, window_end), (prev_start, prev_end))
            if start < end
        )
        mismatch = windows.mismatch or ("cleanup" if cleanup_cut else None)
        first_sealed = await totals_repo.first_sealed_day(history_floor)
        # History reaches back to the first sealed day or the oldest capture Frigate lost, if either
        # is older than every stored capture, as the timeline's does.
        history_start = min(
            (
                instant
                for instant in (
                    oldest_stored.replace(tzinfo=None) if oldest_stored else None,
                    local_midnight_utc(first_sealed, zone) if first_sealed is not None else None,
                    await totals_repo.oldest_lost_capture(guest_start, bounds.get("end_date")),
                )
                if instant is not None
            ),
            default=None,
        )

        manual_by_taxa, manual_by_sci = await load_manual_common_name_overrides(
            db,
            taxa_ids=(r.get("taxa_id") for r in rows),
            scientific_names=(r.get("scientific_name") for r in rows),
        )

    nearby_lookup = await nearby_species_service.lookup()
    nearby = nearby_lookup.report

    local_by_species: dict[int, str] = {}
    local_by_sci: dict[str, str] = {}
    if lang != "en":
        fallback_items = [
            (r.get("species_id"), r.get("scientific_name"))
            for r in rows
            if r["window_count"] > 0
            and r.get("taxa_id") is None
            and not (r["species"] in unknown_labels or should_hide_species_label(r["species"]))
            and str(r.get("scientific_name") or "").strip().casefold() not in manual_by_sci
            and (r.get("species_id") is not None or r.get("scientific_name"))
        ]
        if fallback_items:
            local_by_species, local_by_sci = await resolve_local_localized_names(fallback_items, lang)

    # Filter to species present in the selected window only.
    filtered = []
    for r in rows:
        if r["species"] in unknown_labels or should_hide_species_label(r["species"]):
            continue
        if r["window_count"] <= 0:
            continue

        common_name = r.get("common_name")
        taxa_id = r.get("taxa_id")
        sci_key = str(r.get("scientific_name") or "").strip().casefold() or None
        manual_override = (manual_by_taxa.get(taxa_id) if taxa_id else None) or (
            manual_by_sci.get(sci_key) if sci_key else None
        )
        if manual_override:
            common_name = manual_override
        else:
            localized = None
            if taxa_id:
                if lang != "en":
                    localized = await taxonomy_service.get_localized_common_name(taxa_id, lang)
                else:
                    localized = await taxonomy_service.get_canonical_english_name(taxa_id)
            elif lang != "en":
                sid = r.get("species_id")
                localized = (local_by_species.get(sid) if sid is not None else None) or (
                    local_by_sci.get(sci_key) if sci_key else None
                )
            if localized:
                common_name = localized

        delta = r["window_count"] - r["prev_count"]
        pct = 0.0
        if r["prev_count"] > 0:
            pct = (delta / r["prev_count"]) * 100.0

        filtered.append(
            {
                "species": _canonical_species_response_name(
                    r["species"],
                    common_name,
                    r.get("scientific_name"),
                ),
                "scientific_name": r.get("scientific_name"),
                "common_name": common_name,
                "taxa_id": taxa_id,
                "window_count": r["window_count"],
                "window_prev_count": r["prev_count"],
                "window_delta": delta,
                "window_percent": pct,
                "window_first_seen": serialize_api_datetime(r.get("window_first_seen")),
                "window_last_seen": serialize_api_datetime(r.get("window_last_seen")),
                "window_avg_confidence": _measured_confidence(r),
                "window_camera_count": r.get("window_camera_count", 0),
                "window_confirmed_count": r.get("window_confirmed_count", 0),
                "window_audio_confirmed_count": r.get("window_audio_confirmed_count", 0)
                if auth.is_owner or settings.public_access.show_audio
                else 0,
                "window_visit_count": r.get("window_visit_count", 0),
                "window_prev_visit_count": r.get("prev_visit_count", 0),
                "reported_nearby": reported_nearby(
                    nearby, scientific_name=r.get("scientific_name"), common_name=common_name
                ),
            }
        )

    if unknown and unknown.get("window_count", 0) > 0:
        delta = unknown["window_count"] - unknown["prev_count"]
        pct = 0.0
        if unknown["prev_count"] > 0:
            pct = (delta / unknown["prev_count"]) * 100.0
        filtered.append(
            {
                "species": "Unknown Bird",
                "scientific_name": None,
                "common_name": None,
                "taxa_id": None,
                "window_count": unknown["window_count"],
                "window_prev_count": unknown["prev_count"],
                "window_delta": delta,
                "window_percent": pct,
                "window_first_seen": serialize_api_datetime(unknown.get("window_first_seen")),
                "window_last_seen": serialize_api_datetime(unknown.get("window_last_seen")),
                "window_avg_confidence": _measured_confidence(unknown),
                "window_camera_count": unknown.get("window_camera_count", 0),
                "window_confirmed_count": unknown.get("window_confirmed_count", 0),
                "window_audio_confirmed_count": unknown.get("window_audio_confirmed_count", 0)
                if auth.is_owner or settings.public_access.show_audio
                else 0,
                "window_visit_count": unknown.get("window_visit_count", 0),
                "window_prev_visit_count": unknown.get("prev_visit_count", 0),
            }
        )

    # Sort by selected window count desc.
    filtered.sort(key=lambda x: int(x.get("window_count") or 0), reverse=True)

    return {
        "span": span,
        "window_start": window_start.replace(tzinfo=timezone.utc).isoformat(),
        "window_end": windows.reported_end.replace(tzinfo=timezone.utc).isoformat(),
        "window_shortened": windows.shortened,
        "previous_window_mismatch": mismatch,
        "history_start": serialize_api_datetime(history_start) if history_start else None,
        "previous_window_complete": mismatch is None
        and prev_start < prev_end
        and previous_window_is_complete(history_start=history_start, prev_start=prev_start),
        "nearby_radius_km": nearby.radius_km if nearby else None,
        "nearby_days_back": nearby.days_back if nearby else None,
        "nearby_check": nearby_lookup.check,
        "species": filtered,
    }


@router.get("/species/{species_name}/stats", response_model=SpeciesStats)
@guest_rate_limit()
async def get_species_stats(
    species_name: str, request: Request, auth: AuthContext = Depends(get_auth_context_with_legacy)
):
    """Get comprehensive statistics for a species."""
    bounds = {} if auth.is_owner else public_event_query_bounds()
    lang = get_user_language(request)
    hide_camera_names = (
        not auth.is_owner and settings.public_access.enabled and not settings.public_access.show_camera_names
    )
    user_tz = calendar_timezone(request)
    async with get_db() as db:
        repo = DetectionRepository(db)

        # For "Unknown Bird" queries, we need to aggregate stats from all unknown labels
        is_unknown_query = species_name == "Unknown Bird"
        alias_info = None

        if is_unknown_query:
            query_labels = ["Unknown Bird"]
        else:
            alias_info = await repo.resolve_species_aliases(species_name, language=lang)
            # Repository species-detail helpers now normalize aliases canonically,
            # so non-unknown species should be queried once to avoid double counting.
            query_labels = [species_name]

        # Get all stats - aggregate if multiple labels
        total_stats = {
            "total": 0,
            "first_seen": None,
            "last_seen": None,
            "avg_confidence": 0.0,
            "max_confidence": 0.0,
            "min_confidence": 1.0,
        }
        all_camera_stats = []
        hourly = [0] * 24
        daily = [0] * 7
        monthly = [0] * 12
        recent = []
        confidence_sum = 0.0
        confidence_count = 0

        # Days sealed before retention removed their captures are counted from daily totals,
        # and their few kept captures are left out so nothing is counted twice (#949).
        zone = instance_timezone()
        totals_repo = DailyTotalsRepository(db)
        guest_start = bounds["start_date"].replace(tzinfo=None) if bounds else None
        # A guest sees no sealed day that began before their window, not even its boundary day.
        history_floor = first_whole_day(guest_start, zone) if guest_start else None
        sealed = await totals_repo.sealed_days(history_floor, None)
        ranges = sealed_ranges(sealed, zone)
        history_keys = await species_history_keys(
            db,
            "Unknown Bird" if is_unknown_query else species_name,
            aliases=tuple(
                str(alias_info.get(field))
                for field in ("scientific_name", "common_name")
                if alias_info and alias_info.get(field)
            ),
            taxa_id=alias_info.get("taxa_id") if alias_info else None,
        )
        species_totals = await totals_repo.totals(history_floor, None, species_keys=history_keys) if sealed else []
        lost = await totals_repo.lost_captures(guest_start, None, species_keys=history_keys)
        live_first_day = None

        for label in query_labels:
            basic_stats = await repo.get_species_basic_stats(label, **bounds)
            if basic_stats["total"] > 0:
                every_hour = await repo.get_species_utc_hourly_counts(label, **bounds)
                sealed_hours: dict[datetime, int] = {}
                for range_start, range_end in ranges:
                    for hour, count in await repo.get_species_utc_hourly_counts(
                        label, start_date=range_start, end_date=range_end
                    ):
                        sealed_hours[hour] = sealed_hours.get(hour, 0) + count
                live_hours = [
                    (hour, count - sealed_hours.get(hour, 0))
                    for hour, count in every_hour
                    if count - sealed_hours.get(hour, 0) > 0
                ]
                total_stats["total"] += basic_stats["total"] - sum(sealed_hours.values())
                if live_hours:
                    day = local_date(min(hour for hour, _count in live_hours), zone=zone)
                    live_first_day = day if live_first_day is None else min(live_first_day, day)
                if basic_stats["first_seen"]:
                    candidate_first_seen = _to_utc_naive(basic_stats["first_seen"])
                    current_first_seen = _to_utc_naive(total_stats["first_seen"])
                    if current_first_seen is None or (
                        candidate_first_seen is not None and candidate_first_seen < current_first_seen
                    ):
                        total_stats["first_seen"] = candidate_first_seen
                if basic_stats["last_seen"]:
                    candidate_last_seen = _to_utc_naive(basic_stats["last_seen"])
                    current_last_seen = _to_utc_naive(total_stats["last_seen"])
                    if current_last_seen is None or (
                        candidate_last_seen is not None and candidate_last_seen > current_last_seen
                    ):
                        total_stats["last_seen"] = candidate_last_seen
                total_stats["max_confidence"] = max(total_stats["max_confidence"], basic_stats["max_confidence"])
                total_stats["min_confidence"] = min(total_stats["min_confidence"], basic_stats["min_confidence"])
                confidence_sum += basic_stats["avg_confidence"] * basic_stats["total"]
                confidence_count += basic_stats["total"]

                # Time of day counts every stored capture; weekday and month count live days here,
                # and sealed days from their totals below.
                _accumulate_local_distributions((hourly, [0] * 7, [0] * 12), every_hour, user_tz)
                _accumulate_local_distributions(([0] * 24, daily, monthly), live_hours, user_tz)

                # Get camera breakdown
                label_cameras = await repo.get_camera_breakdown(label, **bounds)
                all_camera_stats.extend(label_cameras)

                # Get recent sightings
                label_recent = await repo.get_recent_by_species(label, limit=5, **bounds)
                recent.extend(label_recent)

        # A capture Frigate lost still counts on its live day; it has a time but no stored capture.
        total_stats["total"] += len(lost)
        _accumulate_local_distributions(
            ([0] * 24, daily, monthly), [(item.detection_time, 1) for item in lost], user_tz
        )
        # A daily total has a day but no time of day, so it adds to the weekday and month charts only.
        for total in species_totals:
            total_stats["total"] += total.capture_count
            daily[(total.day.weekday() + 1) % 7] += total.capture_count
            monthly[total.day.month - 1] += total.capture_count
        history_first_day = min(
            (
                day
                for day in (
                    species_totals[0].day if species_totals else None,
                    live_first_day,
                    local_date(lost[0].detection_time, zone=zone) if lost else None,
                )
                if day is not None
            ),
            default=None,
        )
        # The note under this species' charts speaks only when its own counts come from totals, and
        # calls them possibly low only when one of its own sealed days is.
        if species_totals:
            own = coverage({total.day: sealed[total.day].complete for total in species_totals if total.day in sealed})
            covered = DayCoverage(
                totals_through=coverage({day: seal.complete for day, seal in sealed.items()}).totals_through,
                complete_from=own.complete_from,
                partial=own.partial,
            )
        else:
            covered = coverage({})

        if total_stats["total"] == 0:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))

        # Calculate average confidence
        if confidence_count > 0:
            total_stats["avg_confidence"] = confidence_sum / confidence_count

        # Aggregate camera stats
        camera_counts = {}
        for cs in all_camera_stats:
            cam = cs["camera_name"]
            camera_counts[cam] = camera_counts.get(cam, 0) + cs["count"]
        total_cam_count = sum(camera_counts.values())
        if hide_camera_names:
            camera_breakdown = (
                [{"camera_name": "Hidden", "count": total_cam_count, "percentage": 100.0}]
                if total_cam_count > 0
                else []
            )
        else:
            camera_breakdown = [
                {
                    "camera_name": cam,
                    "count": count,
                    "percentage": (count / total_cam_count * 100) if total_cam_count > 0 else 0.0,
                }
                for cam, count in sorted(camera_counts.items(), key=lambda x: x[1], reverse=True)
            ]

        # Sort recent by time and limit to 5
        recent.sort(
            key=lambda x: _to_utc_naive(x.detection_time) or datetime.min,
            reverse=True,
        )
        recent = recent[:5]

        # Get taxonomy names for the main species
        if alias_info:
            taxonomy = {
                "scientific_name": alias_info.get("scientific_name"),
                "common_name": alias_info.get("common_name"),
                "taxa_id": alias_info.get("taxa_id"),
            }
            if taxonomy["scientific_name"] is None and taxonomy["taxa_id"] is None:
                taxonomy = await repo.get_taxonomy_names(species_name, language=lang)
        else:
            taxonomy = await repo.get_taxonomy_names(species_name, language=lang)
        lookup_scientific_name = taxonomy.get("scientific_name") or (recent[0].scientific_name if recent else None)
        common_name = taxonomy["common_name"]
        taxa_id = taxonomy.get("taxa_id")
        if not taxa_id and recent:
            taxa_id = recent[0].taxa_id

        # One batched override lookup for both the main species and its recent sightings.
        manual_by_taxa, manual_by_sci = await load_manual_common_name_overrides(
            db,
            taxa_ids=[taxa_id, *(d.taxa_id for d in recent)],
            scientific_names=[lookup_scientific_name, *(d.scientific_name for d in recent)],
        )

        # Convert dataclass detections to Pydantic models without holding db across off-loop reads.
        recent_detections = []
        public_audio = (
            await AudioHistoryRepository(db).get_public_audio_for_detections(recent)
            if not auth.is_owner and settings.public_access.show_audio
            else {}
        )
        for d in recent:
            if not auth.is_owner:
                await refresh_public_audio_fields(d, AudioHistoryRepository(db), public_audio.get(d.frigate_event, {}))
            names = await present_names(
                d,
                lang,
                db,
                manual_overrides=(manual_by_taxa, manual_by_sci),
                local_localized_names=({}, {}),
            )
            recent_detections.append(
                Detection(**summary_detection_fields(d, names, hides_camera_names=hide_camera_names))
            )

        if not auth.is_owner and not settings.public_access.show_audio:
            for detection in recent_detections:
                hide_public_audio_fields(detection)

        # Normalize/localize main common name from DB caches before releasing the connection.
        sci_key = str(lookup_scientific_name or "").strip().casefold() or None
        manual_override = (manual_by_taxa.get(taxa_id) if taxa_id else None) or (
            manual_by_sci.get(sci_key) if sci_key else None
        )
        if manual_override:
            common_name = manual_override
        elif taxa_id:
            if lang != "en":
                localized = await taxonomy_service.get_localized_common_name(taxa_id, lang, db=db)
            else:
                localized = await taxonomy_service.get_canonical_english_name(taxa_id, db=db)
            if localized:
                common_name = localized

    # Release the DB connection before any off-loop local reference lookup for rows without taxa_id.
    if lang != "en":
        recent_sid = getattr(recent[0], "species_id", None) if recent else None
        fallback_items: list[tuple[int | None, str | None]] = []
        if taxa_id is None and not manual_override and (sci_key or recent_sid is not None):
            fallback_items.append((recent_sid, lookup_scientific_name))
        for d, det in zip(recent, recent_detections):
            if d.taxa_id is not None or det.scientific_name is None:
                continue
            d_sci_key = str(det.scientific_name or "").strip().casefold() or None
            if d_sci_key and d_sci_key in manual_by_sci:
                continue
            d_sid = getattr(d, "species_id", None)
            if d_sid is not None or d_sci_key:
                fallback_items.append((d_sid, det.scientific_name))
        if fallback_items:
            local_by_species, local_by_sci = await resolve_local_localized_names(fallback_items, lang)
            if taxa_id is None and not manual_override:
                local_main = (local_by_species.get(recent_sid) if recent_sid is not None else None) or (
                    local_by_sci.get(sci_key) if sci_key else None
                )
                if local_main:
                    common_name = local_main
            for idx, (d, det) in enumerate(zip(recent, recent_detections)):
                if d.taxa_id is not None or det.scientific_name is None:
                    continue
                d_sci_key = str(det.scientific_name or "").strip().casefold() or None
                if d_sci_key and d_sci_key in manual_by_sci:
                    continue
                d_sid = getattr(d, "species_id", None)
                local_recent = (local_by_species.get(d_sid) if d_sid is not None else None) or (
                    local_by_sci.get(d_sci_key) if d_sci_key else None
                )
                if local_recent:
                    updates: dict[str, object] = {"common_name": local_recent}
                    if det.audio_confirmed and det.audio_species:
                        updates["audio_species"] = local_recent
                    recent_detections[idx] = det.model_copy(update=updates)

    return SpeciesStats(
        species_name=species_name,
        scientific_name=taxonomy["scientific_name"],
        common_name=common_name,
        taxa_id=taxa_id,
        total_sightings=total_stats["total"],
        first_seen=total_stats["first_seen"],
        last_seen=total_stats["last_seen"],
        cameras=[CameraStats(**c) for c in camera_breakdown],
        hourly_distribution=hourly,
        daily_distribution=daily,
        monthly_distribution=monthly,
        avg_confidence=total_stats["avg_confidence"],
        max_confidence=total_stats["max_confidence"],
        min_confidence=total_stats["min_confidence"],
        recent_sightings=recent_detections,
        history_first_day=history_first_day,
        daily_totals=DailyTotalsCoverage(
            totals_through=covered.totals_through, complete_from=covered.complete_from, partial=covered.partial
        ),
    )


class SpeciesHoldState(BaseModel):
    """Whether new captures named as this species wait for the owner (#1389)."""

    held_for_review: bool = Field(
        description="New captures named as this species wait in Needs your call and stay out of every "
        "published view until the owner decides. Captures already stored keep the state they have."
    )


@router.get("/species/{species_name}/hold-for-review", response_model=SpeciesHoldState)
async def get_species_hold(
    species_name: str, request: Request, _auth: AuthContext = Depends(require_owner)
) -> SpeciesHoldState:
    """Whether a species is always held for review. Any name or synonym of the species finds it. Owner only."""
    species = await species_named(species_name, get_user_language(request))
    return SpeciesHoldState(held_for_review=await is_held_species(species))


@router.put("/species/{species_name}/hold-for-review", response_model=SpeciesHoldState)
async def set_species_hold(
    species_name: str, body: SpeciesHoldState, request: Request, auth: AuthContext = Depends(require_owner)
) -> SpeciesHoldState:
    """Always hold a species for review, or stop. Owner only.

    Only new captures follow the change. Captures in history stay there, and captures already held
    stay in Needs your call for a decision.
    """
    lang = get_user_language(request)
    if should_hide_species_label(species_name, extra_unknown_labels=unknown_species_labels()):
        raise HTTPException(422, i18n_service.translate("errors.species.hold_needs_species", lang))
    if await set_species_held(await species_named(species_name, lang), body.held_for_review):
        # The notice a Settings save sends, so another open page knows its copy of the list is stale.
        await broadcaster.broadcast(
            {"type": "settings_updated", "data": {"changed_fields": ["held_species"], "updated_by": auth.username}}
        )
        log.info("Species hold changed", species=species_name, held_for_review=body.held_for_review)
    return body


class SpeciesCacheClearResponse(BaseModel):
    status: str
    species: str


class CommonNameOverrideRequest(BaseModel):
    scientific_name: str = Field(min_length=1, max_length=200)
    common_name: str = Field(min_length=1, max_length=120)


class CommonNameOverrideResponse(BaseModel):
    scientific_name: str
    provider_common_name: str | None = Field(default=None, description="The taxonomy provider's English name.")
    manual_common_name: str | None = Field(
        default=None, description="The owner's name, shown in every language; null when the species has none."
    )
    effective_common_name: str | None = None
    original_common_name: str | None = Field(
        default=None,
        description="What the species is called in the language asked for without the owner's name: "
        "what a reset brings back. Null when nothing names it.",
    )


async def _override_response(names: dict[str, str | None], request: Request) -> CommonNameOverrideResponse:
    """Call it with no pooled connection held: the original name can ask a provider for a translation."""
    original = await name_without_owner(
        str(names["scientific_name"]),
        get_user_language(request) or "en",
        provider_name=names["provider_common_name"],
    )
    return CommonNameOverrideResponse(**names, original_common_name=original)


async def _apply_common_name(scientific_name: str, common_name: str | None) -> dict[str, str | None]:
    """Store or clear the owner's name, carry it into the captures it names, and drop what was cached with it."""
    from app.routers.events import invalidate_event_filters_cache
    from app.services.review_queue_cache import invalidate_review_queue_cache
    from app.services.species_catalog_resolver import species_catalog_resolver

    catalogue_names = await asyncio.to_thread(species_catalog_resolver.accepted_scientific_names, scientific_name)
    async with get_db() as db:
        before = {
            name: await taxonomy_service.get_common_name_override(name, db)
            for name in await cached_names_of_species(db, scientific_name, catalogue_names=catalogue_names)
        }
        if common_name is None:
            result = await taxonomy_service.clear_common_name_override(
                scientific_name, db, catalogue_names=catalogue_names, mirror_to_catalogue=False
            )
        else:
            result = await taxonomy_service.set_common_name_override(
                scientific_name, common_name, db, catalogue_names=catalogue_names, mirror_to_catalogue=False
            )
        repo = DetectionRepository(db)
        for name, earlier in before.items():
            await repo.apply_owner_common_name(
                name,
                owner_name=common_name,
                provider_name=earlier["provider_common_name"],
                previous_owner_name=earlier["manual_common_name"],
            )
        await db.commit()
    await taxonomy_service.mirror_override_to_catalogue(scientific_name, common_name)
    invalidate_review_queue_cache()
    invalidate_event_filters_cache()
    clear_species_alias_cache()
    return {
        "scientific_name": result["scientific_name"],
        "provider_common_name": result["provider_common_name"],
        "manual_common_name": common_name,
        "effective_common_name": common_name or result["provider_common_name"],
    }


@router.get("/species/common-name-override", response_model=CommonNameOverrideResponse)
async def get_common_name_override(
    request: Request,
    scientific_name: str = Query(min_length=1, max_length=200),
    _auth: AuthContext = Depends(require_owner),
) -> CommonNameOverrideResponse:
    """Read the owner's name for a species, and what it is called without one."""
    async with get_db() as db:
        result = await taxonomy_service.get_common_name_override(scientific_name.strip(), db)
    return await _override_response(result, request)


@router.put("/species/common-name-override", response_model=CommonNameOverrideResponse)
async def set_common_name_override(
    payload: CommonNameOverrideRequest,
    request: Request,
    _auth: AuthContext = Depends(require_owner),
) -> CommonNameOverrideResponse:
    """Set a durable common-name override while retaining provider data.

    The species need not have been photographed: a bird only heard, or only reported nearby, can be named too.
    """
    scientific_name = payload.scientific_name.strip()
    common_name = payload.common_name.strip()
    if not scientific_name or not common_name:
        raise HTTPException(status_code=422, detail="Names cannot be blank")
    result = await _apply_common_name(scientific_name, common_name)
    log.info("Set manual common name", scientific_name=scientific_name)
    return await _override_response(result, request)


@router.delete("/species/common-name-override", response_model=CommonNameOverrideResponse)
async def clear_common_name_override(
    request: Request,
    scientific_name: str = Query(min_length=1, max_length=200),
    _auth: AuthContext = Depends(require_owner),
) -> CommonNameOverrideResponse:
    """Clear a common-name override and bring the species' own name back."""
    normalized_name = scientific_name.strip()
    result = await _apply_common_name(normalized_name, None)
    log.info("Cleared manual common name", scientific_name=normalized_name)
    return await _override_response(result, request)


@router.delete("/species/{species_name}/cache", response_model=SpeciesCacheClearResponse)
async def clear_species_cache(
    species_name: str, _auth: AuthContext = Depends(require_owner)
) -> SpeciesCacheClearResponse:
    """Clear the Wikipedia cache for a species."""
    cache_prefix = f"{species_name}:"
    for cache_key in list(_wiki_cache):
        if cache_key == species_name or cache_key.startswith(cache_prefix):
            del _wiki_cache[cache_key]
    taxa_id = await _lookup_taxa_id(species_name)
    async with get_db() as db:
        await SpeciesRepository(db).clear_cached_info(species_name, taxa_id)
    log.info("Cleared species cache", species=species_name)
    return SpeciesCacheClearResponse(status="cleared", species=species_name)


#: The groups a reference lookup can describe. A genus is left out: genus names repeat across
#: kingdoms (Prunella is a bird and a plant), and rank alone cannot tell them apart.
GroupRank = Literal["family", "order"]

#: The IUCN Red List categories by the number iNaturalist stores beside each.
_IUCN_CATEGORIES = {5: "DD", 10: "LC", 20: "NT", 30: "VU", 40: "EN", 50: "CR", 60: "EW", 70: "EX"}


def _global_iucn_status(taxon: dict) -> str | None:
    """The IUCN Red List's global category for a taxon; a regional list or another authority is not it."""
    for status in taxon.get("conservation_statuses") or []:
        if not isinstance(status, dict) or status.get("place"):
            continue
        if str(status.get("authority") or "").strip().casefold() != "iucn red list":
            continue
        code = str(status.get("status") or "").strip().upper()
        if code in _IUCN_CATEGORIES.values():
            return code
        number = status.get("iucn")
        if isinstance(number, int) and number in _IUCN_CATEGORIES:
            return _IUCN_CATEGORIES[number]
    return None


@router.get("/species/{species_name}/info", response_model=SpeciesInfo)
@guest_rate_limit()
async def get_species_info(
    species_name: str,
    request: Request,
    refresh: bool = False,
    auth: AuthContext = Depends(get_auth_context_with_legacy),
    scientific_name: str | None = Query(None, min_length=1, max_length=200),
    rank: GroupRank | None = Query(
        None,
        description="With scientific_name, describe the family or order of that name at that rank instead of a species",
    ),
):
    """Get species information for a species. Use refresh=true to bypass cache."""
    lang = get_user_language(request) or "en"
    if scientific_name is not None:
        identity = scientific_name.strip()
        if not identity:
            raise HTTPException(422, "Scientific name cannot be blank")
        return await _get_taxon_reference_info(species_name, identity, lang, refresh, rank=rank)
    async with get_db() as db:
        renamed = await species_behind_owner_name(db, species_name)
    # Reference sources know the bird, not the owner's name for it (#1326).
    species_name = renamed or species_name
    log.info("Fetching species info", species=species_name, refresh=refresh, language=lang)

    # Skip Wikipedia lookup for non-identifiable species (e.g., "Unknown Bird")
    if species_name in SKIP_WIKIPEDIA_LOOKUP:
        log.info("Skipping Wikipedia lookup for non-identifiable species", species=species_name)
        return SpeciesInfo(
            title=species_name,
            description="Unidentified bird species",
            extract="This detection could not be classified to a specific species. The bird may be at an unusual angle, partially visible, or not in the model's training data.",
            thumbnail_url=None,
            wikipedia_url=None,
            source=None,
            source_url=None,
            scientific_name=None,
            conservation_status=None,
            cached_at=datetime.now(),
        )

    taxa_id = await _lookup_taxa_id(species_name, language=lang)
    # The taxon this name stands for, where the taxonomy knows it. A description must be about it,
    # whether it is fetched now or was cached before identity was checked.
    known_scientific_name = await _lookup_scientific_name(species_name, language=lang)
    cached_info = await _get_cached_species_info(species_name, taxa_id, lang, refresh)
    if cached_info and cached_reference_describes_taxon(
        extract=cached_info.extract,
        summary_source=cached_info.summary_source or cached_info.source,
        cached_scientific_name=cached_info.scientific_name,
        scientific_name=known_scientific_name,
        aliases=_trusted_synonyms(known_scientific_name),
        identity_checked=cached_info.identity_checked,
    ):
        return cached_info
    if cached_info:
        # Looked up again and saved over: the stale entry is never served, in memory or from the database.
        _wiki_cache.pop(f"{species_name}:{lang}", None)
        log.info("Cached species description is about another subject; looking it up again", species=species_name)

    summary_sources = _resolve_summary_sources()
    primary = summary_sources[0]

    if primary == "wikipedia":
        record = await _taxon_record(species_name, lang, known_scientific_name)
        info = await _wikipedia_info_for_taxon(species_name, lang, known_scientific_name, record)
        if info.extract:
            info.summary_source = info.source
            info.summary_source_url = info.source_url
        if not info.extract or not info.thumbnail_url:
            # The taxon's own record when iNaturalist has one of that exact name, else its best match.
            inat_info = record or await _fetch_inaturalist_info(
                species_name,
                lang,
                expected_scientific_name=info.scientific_name or known_scientific_name,
            )
            if not info.extract and inat_info.extract:
                info.extract = inat_info.extract
                info.summary_source = inat_info.source
                info.summary_source_url = inat_info.source_url
            if not info.thumbnail_url and inat_info.thumbnail_url:
                info.thumbnail_url = inat_info.thumbnail_url
            if not info.wikipedia_url and inat_info.wikipedia_url:
                info.wikipedia_url = inat_info.wikipedia_url
            if not info.scientific_name and inat_info.scientific_name:
                info.scientific_name = inat_info.scientific_name
    elif primary == "ebird":
        info = await _fetch_ebird_info(species_name, lang)

        # eBird rarely provides text/images via API, so we almost always need fallbacks
        # Use the eBird-resolved common name for better fallback lookup success
        search_name = info.title if info.title and info.title != species_name else species_name

        # Fallback to Wikipedia for text/images
        if not info.extract or not info.thumbnail_url:
            record = await _taxon_record(search_name, lang, info.scientific_name)
            wiki_info = await _wikipedia_info_for_taxon(search_name, lang, info.scientific_name, record)
            # If search by eBird name failed, try original name
            if not wiki_info.extract and search_name != species_name:
                wiki_info = await _wikipedia_info_for_taxon(species_name, lang, info.scientific_name, None)

            if wiki_info.extract:
                info.extract = wiki_info.extract
                info.summary_source = wiki_info.source
                info.summary_source_url = wiki_info.source_url
                info.mark_identity_checked(wiki_info.identity_checked)
            if wiki_info.thumbnail_url:
                info.thumbnail_url = wiki_info.thumbnail_url
            if wiki_info.wikipedia_url:
                info.wikipedia_url = wiki_info.wikipedia_url
            if not info.scientific_name and wiki_info.scientific_name:
                info.scientific_name = wiki_info.scientific_name

        # Fallback to iNaturalist if still missing
        if not info.extract or not info.thumbnail_url:
            inat_info = await _fetch_inaturalist_info(
                search_name,
                lang,
                expected_scientific_name=info.scientific_name,
            )
            if inat_info.extract:
                info.extract = inat_info.extract
                info.summary_source = inat_info.source
                info.summary_source_url = inat_info.source_url
            if inat_info.thumbnail_url:
                info.thumbnail_url = inat_info.thumbnail_url
            if inat_info.wikipedia_url and not info.wikipedia_url:
                info.wikipedia_url = inat_info.wikipedia_url
            if inat_info.scientific_name and not info.scientific_name:
                info.scientific_name = inat_info.scientific_name
    else:
        info = await _fetch_inaturalist_info(
            species_name,
            lang,
            expected_scientific_name=None,
        )
        if not info.extract or not info.thumbnail_url:
            wiki_info = await _wikipedia_info_for_taxon(species_name, lang, info.scientific_name, info)
            if not info.extract and wiki_info.extract:
                info.extract = wiki_info.extract
                info.summary_source = wiki_info.source
                info.summary_source_url = wiki_info.source_url
                info.mark_identity_checked(wiki_info.identity_checked)
            if not info.thumbnail_url and wiki_info.thumbnail_url:
                info.thumbnail_url = wiki_info.thumbnail_url
            if not info.wikipedia_url and wiki_info.wikipedia_url:
                info.wikipedia_url = wiki_info.wikipedia_url
            if not info.scientific_name and wiki_info.scientific_name:
                info.scientific_name = wiki_info.scientific_name

        if lang != "en" and not info.extract:
            fallback = await _fetch_wikipedia_info(
                species_name,
                "en",
                expected_scientific_name=info.scientific_name,
            )
            if fallback.extract:
                info.extract = fallback.extract
                info.summary_source = fallback.source
                info.summary_source_url = fallback.source_url

    if info.extract and not info.summary_source:
        info.summary_source = info.source
        info.summary_source_url = info.source_url

    if taxa_id and not info.taxa_id:
        info.taxa_id = taxa_id

    # Cache the result
    await _save_species_info(species_name, taxa_id, lang, info)
    _wiki_cache[f"{species_name}:{lang}"] = (info, info.cached_at or datetime.now())

    is_success = bool(info.thumbnail_url or info.extract)
    log.info(
        "Species info fetch complete",
        species=species_name,
        success=is_success,
        source=info.source,
        has_thumbnail=bool(info.thumbnail_url),
        has_extract=bool(info.extract),
    )

    return info


@router.get("/species/{species_name}/range", response_model=SpeciesRangeMap)
@guest_rate_limit()
async def get_species_range(
    species_name: str,
    request: Request,
    scientific_name: str | None = None,
    auth: AuthContext = Depends(get_auth_context_with_legacy),
):
    if not scientific_name:
        async with get_db() as db:
            scientific_name = await species_behind_owner_name(db, species_name)
    query_name = scientific_name or species_name
    if not query_name:
        return SpeciesRangeMap(status="error", message="No species name provided")

    taxon_key = await _get_gbif_taxon_key(query_name)
    if not taxon_key:
        return SpeciesRangeMap(status="error", message="GBIF match not found")

    tile_url = f"{GBIF_TILE_URL}?srs=EPSG:3857&taxonKey={taxon_key}&bin=hex&hexPerTile=57&style=classic.poly"
    return SpeciesRangeMap(
        status="ok",
        taxon_key=taxon_key,
        map_tile_url=tile_url,
        source="GBIF",
        source_url=f"https://www.gbif.org/species/{taxon_key}",
    )


async def _fetch_ebird_info(species_name: str, lang: str) -> SpeciesInfo:
    """Fetch species information from eBird API."""
    try:
        # Resolve name to code
        code = await ebird_service.resolve_species_code(species_name, locale=lang)
        if code:
            # Find item in taxonomy (pass locale to get localized common name)
            # eBird locales use hyphens (e.g. pt-BR) but app might use underscores or just code
            # We pass it as is, eBird service handles defaults
            taxonomy = await ebird_service.get_taxonomy(locale=lang)
            item = next((i for i in taxonomy if i.get("speciesCode") == code), None)

            if item:
                return SpeciesInfo(
                    title=item.get("comName") or species_name,
                    description=None,  # eBird doesn't provide descriptions
                    extract=None,
                    thumbnail_url=None,
                    wikipedia_url=None,
                    source="eBird",
                    source_url=f"https://ebird.org/species/{code}",
                    summary_source=None,
                    summary_source_url=None,
                    scientific_name=item.get("sciName"),
                    conservation_status=None,
                    cached_at=datetime.now(),
                )
    except Exception as e:
        log.error("eBird info fetch failed", species=species_name, error=safe_error_message(e))

    # Return minimal info if eBird lookup failed
    return SpeciesInfo(
        title=species_name,
        description=None,
        extract=None,
        thumbnail_url=None,
        wikipedia_url=None,
        source="eBird (Failed)",
        source_url=None,
        scientific_name=None,
        conservation_status=None,
        cached_at=datetime.now(),
    )


async def _group_reference_info(species_name: str, scientific_name: str, lang: str, rank: GroupRank) -> SpeciesInfo:
    """A family or order described by the one iNaturalist taxon of that name and rank, never a name search.

    Without iNaturalist's own summary, the Wikipedia page that taxon links to stands in, and only
    when the page names the group.
    """
    info = await _fetch_inaturalist_info(species_name, lang, scientific_name, require_scientific_name=True, rank=rank)
    info.conservation_status = None
    if not info.extract and info.wikipedia_url:
        # The link comes from the one taxon of this exact name and rank, so it is an identity link.
        page = await _fetch_wikipedia_info_from_url(
            info.wikipedia_url, species_name, lang, expected_scientific_name=scientific_name, identity_linked=True
        )
        if page and page.extract:
            info.description = page.description
            info.extract = page.extract
            info.summary_source = page.source
            info.summary_source_url = page.source_url
    return info


async def _get_taxon_reference_info(
    species_name: str, scientific_name: str, lang: str, refresh: bool, *, rank: GroupRank | None = None
) -> SpeciesInfo:
    # Name-only bird results may already contain an unrelated article. Never
    # reuse or overwrite those persistent entries for a catalogue-bound lookup.
    cache_key = f"{species_name}:{lang}:taxon:{scientific_name}" + (f":{rank}" if rank else "")
    cached = _wiki_cache.get(cache_key)
    if not refresh and cached and _is_cache_valid(*cached):
        return cached[0]
    if rank is not None:
        info = await _group_reference_info(species_name, scientific_name, lang, rank)
        _wiki_cache[cache_key] = (info, datetime.now())
        return info

    # The taxon's own record is read first whichever source leads: it carries the IUCN category,
    # and the link to the one Wikipedia article that is about this taxon.
    record = await _fetch_inaturalist_info(species_name, lang, scientific_name, require_scientific_name=True)

    async def wikipedia() -> SpeciesInfo:
        return await _wikipedia_info_for_taxon(
            species_name, lang, scientific_name, record, require_scientific_name=True
        )

    wikipedia_first = _resolve_summary_sources()[0] == "wikipedia"
    info = await wikipedia() if wikipedia_first else record
    if wikipedia_first or not info.extract or not info.thumbnail_url:
        fallback = record if wikipedia_first else await wikipedia()
        if not info.conservation_status:
            info.conservation_status = fallback.conservation_status
        if not info.extract and fallback.extract:
            info.description = fallback.description
            info.extract = fallback.extract
            info.summary_source = fallback.summary_source
            info.summary_source_url = fallback.summary_source_url
        if not info.thumbnail_url:
            info.thumbnail_url = fallback.thumbnail_url
        if not info.wikipedia_url:
            info.wikipedia_url = fallback.wikipedia_url
        if not info.source and fallback.source:
            info.source = fallback.source
            info.source_url = fallback.source_url
        if not info.scientific_name:
            info.scientific_name = fallback.scientific_name
    _wiki_cache[cache_key] = (info, datetime.now())
    return info


async def _taxon_record(species_name: str, lang: str, scientific_name: str | None) -> SpeciesInfo | None:
    """iNaturalist's record of the taxon of exactly this name, or None when it has none or none is known."""
    if not scientific_name:
        return None
    record = await _fetch_inaturalist_info(species_name, lang, scientific_name, require_scientific_name=True)
    return record if record.source else None


async def _wikipedia_info_for_taxon(
    species_name: str,
    lang: str,
    scientific_name: str | None,
    record: SpeciesInfo | None,
    *,
    require_scientific_name: bool = False,
) -> SpeciesInfo:
    """Wikipedia's description of a taxon.

    The article the taxon's own record links to is its description, whatever its text says:
    a REST summary leaves the scientific name out, so the text cannot be asked. Only a taxon
    with no linked article is looked for by title and search, and what is found then has to
    have the taxon as its subject. With no scientific name at all, the search is by name.
    """
    if scientific_name and record and record.wikipedia_url:
        linked = await _fetch_linked_article(record.wikipedia_url, species_name, lang, scientific_name)
        if linked:
            return linked
    if require_scientific_name:
        found = await _fetch_wikipedia_info(species_name, lang, scientific_name, require_scientific_name=True)
    else:
        found = await _fetch_wikipedia_info(species_name, lang, expected_scientific_name=scientific_name)
    # A search held to a scientific name only returns an article with that taxon as its subject.
    found.mark_identity_checked(bool(scientific_name and found.extract))
    return found


async def _article_in_language(client: httpx.AsyncClient, language: str, title: str, wanted: str) -> str | None:
    """The title of the same article in another language, from Wikipedia's own language links."""
    response = await client.get(
        f"https://{language}.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "prop": "langlinks",
            "titles": title,
            "lllang": wanted,
            "lllimit": 1,
            "format": "json",
        },
    )
    if response.status_code != 200:
        return None
    pages = (response.json().get("query") or {}).get("pages") or {}
    for page in pages.values():
        for link in page.get("langlinks") or []:
            local = str(link.get("*") or "").strip()
            if local and link.get("lang") == wanted:
                return local
    return None


def _catalogue_names(scientific_name: str) -> frozenset[str]:
    """Every name the species catalogue records for a taxon: its vernacular names and its synonyms."""
    from app.services.species_names import species_name_lookup

    try:
        species_id = species_catalog_resolver.cached_species_id_for_name(scientific_name)
        vernacular = species_name_lookup.all_names(species_id) if species_id is not None else frozenset()
    except Exception as error:  # the catalogue is an aid here, never a reason to fail a lookup
        log.debug("Catalogue names unavailable", error=type(error).__name__)
        vernacular = frozenset()
    return vernacular | _trusted_synonyms(scientific_name)


async def _fetch_linked_article(
    wikipedia_url: str, species_name: str, lang: str, scientific_name: str
) -> SpeciesInfo | None:
    """The summary of exactly the article a taxon's record links to, in the reader's language.

    The linked article is read and verified first, whatever language is wanted. It is asked for
    by its title, and if Wikipedia answers with another title (a redirect) the link is the
    identity only if that title is still this taxon: a name the catalogue records for it, or an
    article with the exact scientific name as its subject. Anything else is unverified and is not
    the taxon's description; None then, and when there is no article, so the caller can fall back.

    Only a verified article's language link is followed, never a search, and the translated
    article is held to the same rule. When the reader's language has no such article, the
    verified linked one is the description: one in another language is better than none.
    """
    link = linked_article(wikipedia_url)
    if link is None:
        return None
    language, title = link
    known_names = await asyncio.to_thread(_catalogue_names, scientific_name)
    aliases = _trusted_synonyms(scientific_name)

    def still_the_taxon(asked_for: str, answer: SpeciesInfo) -> bool:
        return bool(answer.extract) and linked_article_is_still_the_taxon(
            asked_for,
            {"title": answer.title, "extract": answer.extract},
            scientific_name,
            known_names=known_names,
            aliases=aliases,
        )

    headers = {"User-Agent": WIKIPEDIA_USER_AGENT, "Accept": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
            info = await _get_wikipedia_summary(client, title, species_name, language)
            if not info.extract:
                return None
            if not still_the_taxon(title, info):
                log.info(
                    "Linked Wikipedia article redirects to an unverified subject",
                    species=species_name,
                    title=info.title,
                )
                return None
            if language != lang:
                # The translation is optional and the article in hand is already verified, so
                # nothing that goes wrong here may cost the description: on any failure it stands.
                try:
                    # Asked of the article that answered, now that it is known to be the taxon's.
                    local = await _article_in_language(client, language, info.title, lang)
                    translated = await _get_wikipedia_summary(client, local, species_name, lang) if local else None
                except (httpx.HTTPError, ValueError) as error:
                    log.warning(
                        "Translated Wikipedia article could not be read; keeping the linked one",
                        species=species_name,
                        language=lang,
                        error=type(error).__name__,
                    )
                    translated = None
                if translated is not None and still_the_taxon(local, translated):
                    info = translated
    except httpx.HTTPError as error:
        log.warning("Linked Wikipedia article could not be read", species=species_name, error=type(error).__name__)
        return None
    info.scientific_name = scientific_name
    info.mark_identity_checked()
    return info


async def _fetch_wikipedia_info(
    species_name: str,
    lang: str,
    expected_scientific_name: str | None = None,
    *,
    require_scientific_name: bool = False,
) -> SpeciesInfo:
    """Fetch species information from Wikipedia API."""

    headers = {
        "User-Agent": WIKIPEDIA_USER_AGENT,
        "Accept": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
            # Try multiple strategies to find the Wikipedia article
            lookup_options = {"require_scientific_name": True} if require_scientific_name else {}
            article_title, definitive = await _find_wikipedia_article(
                client,
                species_name,
                lang,
                expected_scientific_name=expected_scientific_name,
                **lookup_options,
            )

            if article_title:
                log.info("Found Wikipedia article", species=species_name, article=article_title)
                if require_scientific_name:
                    return await _get_wikipedia_summary(
                        client, article_title, species_name, lang, expected_scientific_name=expected_scientific_name
                    )
                return await _get_wikipedia_summary(client, article_title, species_name, lang)

            log.warning("No Wikipedia article found after all strategies", species=species_name, definitive=definitive)

            if definitive and not require_scientific_name:
                _remember_definitive_miss(f"{species_name}:{lang}")

    except httpx.TimeoutException:
        log.error("Wikipedia API timeout", species=species_name)
    except httpx.RequestError as e:
        log.error("Wikipedia API request error", species=species_name, error=safe_error_message(e))
    except Exception as e:
        log.error(
            "Unexpected error fetching Wikipedia info",
            species=species_name,
            error=safe_error_message(e),
            error_type=type(e).__name__,
        )

    # Return minimal info if Wikipedia lookup failed
    return SpeciesInfo(
        title=species_name,
        description=None,
        extract=None,
        thumbnail_url=None,
        wikipedia_url=None,
        source=None,
        source_url=None,
        scientific_name=None,
        conservation_status=None,
        cached_at=datetime.now(),
    )


async def _fetch_wikipedia_info_from_url(
    wikipedia_url: str,
    species_name: str,
    lang: str,
    *,
    expected_scientific_name: str | None = None,
    identity_linked: bool = False,
) -> SpeciesInfo | None:
    """Fetch Wikipedia summary directly from a known article URL.

    `identity_linked` is for the page a taxon's own iNaturalist record links to: the link is
    the identity, so the page only has to name the taxon rather than open with it.
    """
    link = linked_article(wikipedia_url)
    if link is None:
        return None
    url_lang, title = link

    headers = {
        "User-Agent": WIKIPEDIA_USER_AGENT,
        "Accept": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
            return await _get_wikipedia_summary(
                client,
                title,
                species_name,
                url_lang,
                expected_scientific_name=expected_scientific_name,
                identity_linked=identity_linked,
            )
    except httpx.TimeoutException:
        log.error("Wikipedia API timeout (direct)", species=species_name)
    except httpx.RequestError as e:
        log.error("Wikipedia API request error (direct)", species=species_name, error=safe_error_message(e))
    except Exception as e:
        log.error(
            "Unexpected error fetching Wikipedia info (direct)",
            species=species_name,
            error=safe_error_message(e),
            error_type=type(e).__name__,
        )

    return None


async def _inaturalist_query_candidates(
    client: httpx.AsyncClient,
    species_name: str,
    locale: str,
    *,
    all_taxa: bool = False,
) -> list[dict]:
    params = {
        "q": species_name,
        "per_page": 30,
        "locale": locale,
        "is_active": "true",
        "iconic_taxa": "Aves",
        "all_names": "true",
    }
    if all_taxa:
        params.pop("iconic_taxa")
    endpoints = [
        "https://api.inaturalist.org/v1/taxa/autocomplete",
        "https://api.inaturalist.org/v1/taxa",
    ]

    merged: list[dict] = []
    for url in endpoints:
        try:
            response = await client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()
            results = payload.get("results", []) if isinstance(payload, dict) else []
            if isinstance(results, list):
                merged.extend([r for r in results if isinstance(r, dict)])
        except Exception as e:
            log.warning(
                "iNaturalist candidate query failed",
                species=species_name,
                locale=locale,
                url=url,
                error=safe_error_message(e),
            )

    return _dedupe_inaturalist_candidates(merged)


async def _inaturalist_fetch_taxon_details(
    client: httpx.AsyncClient,
    taxa_id: int,
    locale: str,
) -> dict | None:
    try:
        response = await client.get(f"https://api.inaturalist.org/v1/taxa/{taxa_id}", params={"locale": locale})
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            return None
        results = payload.get("results", [])
        if isinstance(results, list) and results and isinstance(results[0], dict):
            return results[0]
    except Exception as e:
        log.warning(
            "iNaturalist taxon detail fetch failed", taxa_id=taxa_id, locale=locale, error=safe_error_message(e)
        )
    return None


async def _fetch_inaturalist_info(
    species_name: str,
    lang: str,
    expected_scientific_name: str | None = None,
    *,
    require_scientific_name: bool = False,
    rank: str | None = None,
) -> SpeciesInfo:
    """Fetch species information from iNaturalist API with scored candidate matching.

    With a rank, only the one taxon of exactly that name and rank is accepted: two such taxa
    (a homonym across kingdoms) describe nothing rather than the wrong one.
    """
    requested_locale = (lang or "en").strip().replace("_", "-")
    if not requested_locale:
        requested_locale = "en"
    locales_to_try = [requested_locale]
    if requested_locale.lower() != "en":
        locales_to_try.append("en")

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            candidates: list[dict] = []
            for locale in locales_to_try:
                if require_scientific_name:
                    candidates.extend(
                        await _inaturalist_query_candidates(
                            client, expected_scientific_name or "", locale, all_taxa=True
                        )
                    )
                else:
                    candidates.extend(await _inaturalist_query_candidates(client, species_name, locale))

            candidates = _dedupe_inaturalist_candidates(candidates)
            if require_scientific_name:
                candidates = [
                    candidate
                    for candidate in candidates
                    if _normalize_lookup_text(candidate.get("name")) == _normalize_lookup_text(expected_scientific_name)
                    and candidate.get("is_active", True)
                ]
                if rank is not None:
                    candidates = [candidate for candidate in candidates if candidate.get("rank") == rank]
                    if len(candidates) > 1:
                        candidates = []
            taxon, score = _select_inaturalist_candidate(
                candidates,
                requested_name=species_name,
                expected_scientific_name=expected_scientific_name,
            )
            if not taxon:
                return SpeciesInfo(
                    title=species_name,
                    description=None,
                    extract=None,
                    thumbnail_url=None,
                    wikipedia_url=None,
                    source=None,
                    source_url=None,
                    scientific_name=None,
                    conservation_status=None,
                    cached_at=datetime.now(),
                )

            # Enrich with full taxon details when autocomplete payload is sparse.
            taxa_id = taxon.get("id")
            if isinstance(taxa_id, int):
                if (
                    not taxon.get("wikipedia_summary")
                    or not taxon.get("default_photo")
                    or "conservation_statuses" not in taxon
                ):
                    details = await _inaturalist_fetch_taxon_details(client, taxa_id, requested_locale)
                    if details:
                        merged = details.copy()
                        merged.update({k: v for k, v in taxon.items() if v is not None})
                        taxon = merged

            scientific_name = taxon.get("name")
            preferred_common = taxon.get("preferred_common_name")
            title = preferred_common or scientific_name or species_name
            extract = taxon.get("wikipedia_summary")
            wikipedia_url = taxon.get("wikipedia_url")
            source_url = taxon.get("uri") or (
                f"https://www.inaturalist.org/taxa/{taxa_id}" if isinstance(taxa_id, int) else None
            )
            thumbnail_url = None
            default_photo = taxon.get("default_photo")
            if isinstance(default_photo, dict):
                thumbnail_url = (
                    default_photo.get("medium_url") or default_photo.get("square_url") or default_photo.get("url")
                )

            log.info(
                "Selected iNaturalist taxon",
                species=species_name,
                taxon_id=taxa_id,
                scientific_name=scientific_name,
                common_name=preferred_common,
                score=score,
            )

            return SpeciesInfo(
                title=title,
                description=None,
                extract=extract,
                thumbnail_url=thumbnail_url,
                wikipedia_url=wikipedia_url,
                source="iNaturalist",
                source_url=source_url,
                summary_source="iNaturalist" if extract else None,
                summary_source_url=source_url if extract else None,
                scientific_name=scientific_name,
                conservation_status=_global_iucn_status(taxon),
                taxa_id=taxa_id if isinstance(taxa_id, int) else None,
                cached_at=datetime.now(),
            )
    except httpx.TimeoutException:
        log.error("iNaturalist API timeout", species=species_name)
    except httpx.RequestError as e:
        log.error("iNaturalist API request error", species=species_name, error=safe_error_message(e))
    except Exception as e:
        log.error(
            "Unexpected error fetching iNaturalist info",
            species=species_name,
            error=safe_error_message(e),
            error_type=type(e).__name__,
        )

    return SpeciesInfo(
        title=species_name,
        description=None,
        extract=None,
        thumbnail_url=None,
        wikipedia_url=None,
        source=None,
        source_url=None,
        scientific_name=None,
        conservation_status=None,
        cached_at=datetime.now(),
    )


async def _find_wikipedia_article(
    client: httpx.AsyncClient,
    species_name: str,
    lang: str,
    expected_scientific_name: str | None = None,
    *,
    require_scientific_name: bool = False,
) -> tuple[str | None, bool]:
    """Try multiple strategies and select the best matching bird article.

    Returns the title and whether a miss was definitive: every strategy ran and
    found nothing, as opposed to one of them failing along the way.
    """
    errored = [False]  # a list, so nested helpers can mark it without nonlocal
    base_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary"

    titles_to_try: list[str] = [expected_scientific_name or species_name] if require_scientific_name else [species_name]

    words = species_name.split()
    if len(words) >= 2 and not require_scientific_name:
        sentence_case = words[0] + " " + " ".join(w.lower() for w in words[1:])
        if sentence_case != species_name:
            titles_to_try.append(sentence_case)

        regional_prefixes = [
            "Eurasian",
            "European",
            "American",
            "African",
            "Asian",
            "Common",
            "Northern",
            "Southern",
            "Eastern",
            "Western",
            "Greater",
            "Lesser",
            "Little",
            "Great",
        ]
        if words[0] in regional_prefixes:
            short_name = " ".join(words[1:])
            titles_to_try.append(short_name)
            if len(words) > 2:
                short_sentence = words[1] + " " + " ".join(w.lower() for w in words[2:])
                titles_to_try.append(short_sentence)

    base_titles = titles_to_try.copy()
    if not require_scientific_name:
        for title in base_titles:
            titles_to_try.append(f"{title} (bird)")
    if expected_scientific_name:
        titles_to_try.append(expected_scientific_name)

    # Preserve order while removing duplicate title attempts.
    deduped_titles: list[str] = []
    seen_title_keys: set[str] = set()
    for title in titles_to_try:
        key = _normalize_lookup_text(title)
        if key and key not in seen_title_keys:
            seen_title_keys.add(key)
            deduped_titles.append(title)

    log.debug(
        "Trying Wikipedia title variations",
        species=species_name,
        language=lang,
        variations=deduped_titles,
    )

    best_title: str | None = None
    best_score = 0
    checked_candidates: set[str] = set()

    async def evaluate_candidate(title: str, strategy: str) -> None:
        nonlocal best_title, best_score
        normalized_title = _normalize_lookup_text(title)
        if not normalized_title or normalized_title in checked_candidates:
            return
        checked_candidates.add(normalized_title)

        url = f"{base_url}/{quote(title.replace(' ', '_'))}"
        try:
            response = await client.get(url)
        except Exception as e:
            errored[0] = True
            log.warning("Error checking Wikipedia title", title=title, strategy=strategy, error=safe_error_message(e))
            return

        if response.status_code == 404:
            return
        if response.status_code != 200:
            log.warning(
                "Unexpected Wikipedia response",
                status=response.status_code,
                title=title,
                strategy=strategy,
            )
            return

        data = response.json()
        if require_scientific_name:
            # A name overlap or a bird word is insufficient for Garden. Require
            # the complete catalogue identity, including after redirects.
            if not _has_scientific_identity(data, expected_scientific_name):
                return
            best_title = data.get("title") or title
            best_score = 1000
            return
        candidate_title = data.get("title") or title
        asked_by_scientific_name = bool(expected_scientific_name) and _normalize_lookup_text(
            title
        ) == _normalize_lookup_text(expected_scientific_name)
        if expected_scientific_name and not _has_scientific_identity(data, expected_scientific_name):
            # The taxon is known, so a name overlap is not enough: an article that only mentions
            # the bird (a parasite listing its hosts, a predator its prey) describes something else.
            log.debug(
                "Wikipedia candidate is about another subject",
                species=species_name,
                language=lang,
                title=candidate_title,
                strategy=strategy,
            )
            return
        score = _score_wikipedia_candidate(
            data,
            requested_name=species_name,
            expected_scientific_name=expected_scientific_name,
        )
        if asked_by_scientific_name:
            # Explicit scientific-name lookup is a strong signal even on localized pages.
            score = max(score, 1000 + _bird_relevance_score(data))
        if score <= 0:
            log.debug(
                "Wikipedia candidate rejected",
                species=species_name,
                language=lang,
                title=candidate_title,
                strategy=strategy,
                bird_score=_bird_relevance_score(data),
            )
            return

        if score > best_score:
            best_score = score
            best_title = candidate_title
            log.debug(
                "Wikipedia candidate accepted",
                species=species_name,
                language=lang,
                title=candidate_title,
                strategy=strategy,
                score=score,
            )

    for title in deduped_titles:
        await evaluate_candidate(title, "direct")

    if best_title:
        log.info(
            "Selected Wikipedia article via direct lookup",
            species=species_name,
            article=best_title,
            score=best_score,
        )
        return best_title, True

    log.debug("Falling back to Wikipedia search API", species=species_name, language=lang)
    search_url = f"https://{lang}.wikipedia.org/w/api.php"
    localized_bird_term = {
        "ru": "птица",
        "de": "vogel",
        "fr": "oiseau",
        "es": "ave",
        "it": "uccello",
        "pt": "ave",
        "ja": "鳥",
        "zh": "鸟",
    }.get(lang, "bird")

    raw_queries = [
        f"{species_name} {localized_bird_term}",
        f'"{species_name}"',
        species_name,
    ]
    if require_scientific_name:
        raw_queries = [f'"{expected_scientific_name}"']
    if expected_scientific_name:
        raw_queries.extend([expected_scientific_name, f'"{expected_scientific_name}"'])
    if localized_bird_term != "bird" and not require_scientific_name:
        raw_queries.append(f"{species_name} bird")

    search_queries: list[str] = []
    seen_queries: set[str] = set()
    for query in raw_queries:
        normalized = _normalize_lookup_text(query)
        if normalized and normalized not in seen_queries:
            seen_queries.add(normalized)
            search_queries.append(query)

    for search_query in search_queries:
        search_params = {
            "action": "query",
            "list": "search",
            "srsearch": search_query,
            "format": "json",
            "srlimit": 10,
        }
        try:
            response = await client.get(search_url, params=search_params)
        except Exception as e:
            errored[0] = True
            log.warning(
                "Wikipedia search failed", error=safe_error_message(e), species=species_name, query=search_query
            )
            continue

        if response.status_code != 200:
            log.warning(
                "Wikipedia search failed",
                species=species_name,
                query=search_query,
                status=response.status_code,
            )
            continue

        data = response.json()
        results = data.get("query", {}).get("search", [])
        log.debug(
            "Wikipedia search results",
            species=species_name,
            language=lang,
            query=search_query,
            count=len(results),
        )
        for result in results:
            title = result.get("title") or ""
            if title:
                await evaluate_candidate(title, f"search:{search_query}")

    if best_title:
        log.info(
            "Selected Wikipedia article via search",
            species=species_name,
            article=best_title,
            score=best_score,
        )
        return best_title, True

    log.warning(
        "All Wikipedia search strategies exhausted", species=species_name, language=lang, definitive=not errored[0]
    )
    return None, not errored[0]


def _trusted_synonyms(scientific_name: str | None) -> frozenset[str]:
    """Other names the species catalogue records for the same taxon; none when it does not know it."""
    try:
        return species_catalog_resolver.accepted_scientific_names(scientific_name)
    except Exception as error:  # the catalogue is an aid here, never a reason to fail a lookup
        log.debug("Catalogue synonyms unavailable", error=type(error).__name__)
        return frozenset()


def _has_scientific_identity(data: dict, scientific_name: str | None) -> bool:
    return article_describes_taxon(data, scientific_name, _trusted_synonyms(scientific_name))


async def _get_wikipedia_summary(
    client: httpx.AsyncClient,
    article_title: str,
    original_name: str,
    lang: str,
    *,
    expected_scientific_name: str | None = None,
    identity_linked: bool = False,
) -> SpeciesInfo:
    """Fetch the summary for a Wikipedia article."""
    base_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary"
    encoded = quote(article_title.replace(" ", "_"))
    url = f"{base_url}/{encoded}"

    try:
        response = await client.get(url)
        if response.status_code == 200:
            data = response.json()
            if data.get("type") == "disambiguation":
                return SpeciesInfo(title=original_name, cached_at=datetime.now())
            if expected_scientific_name:
                about_the_taxon = (
                    linked_article_names_taxon(data, expected_scientific_name)
                    if identity_linked
                    else _has_scientific_identity(data, expected_scientific_name)
                )
                if not about_the_taxon:
                    return SpeciesInfo(title=original_name, cached_at=datetime.now())

            description = data.get("description", "")
            extract = data.get("extract", "")

            # SpeciesInfo bounds originals to a supported reference-photo size.
            thumbnail_url = None
            if "originalimage" in data:
                thumbnail_url = data["originalimage"].get("source")
            elif "thumbnail" in data:
                thumbnail_url = data["thumbnail"].get("source", "")

            wikipedia_url = data.get("content_urls", {}).get("desktop", {}).get("page")
            return SpeciesInfo(
                title=data.get("title", original_name),
                description=description if description else None,
                extract=extract if extract else None,
                thumbnail_url=thumbnail_url,
                wikipedia_url=wikipedia_url,
                source="Wikipedia",
                source_url=wikipedia_url,
                summary_source="Wikipedia" if extract else None,
                summary_source_url=wikipedia_url if extract else None,
                scientific_name=expected_scientific_name,
                conservation_status=None,
                cached_at=datetime.now(),
            )
    except Exception as e:
        log.error("Error fetching Wikipedia summary", error=safe_error_message(e), article=article_title)

    return SpeciesInfo(
        title=original_name,
        description=None,
        extract=None,
        thumbnail_url=None,
        wikipedia_url=None,
        source=None,
        source_url=None,
        scientific_name=None,
        conservation_status=None,
        cached_at=datetime.now(),
    )


# ---- The leaderboard's own photographs (#256 follow-up) -------------------------------------------

# Nine tiles is what the showcase shows beside the leader; a caller may ask for more.
PORTRAITS_DEFAULT_LIMIT = 9
PORTRAIT_CANDIDATES_PER_SPECIES = 8
PORTRAITS_CACHE_SECONDS = 300
PORTRAITS_CACHE_MAX_ENTRIES = 64
_portraits_cache: dict[tuple[str, int, bool, str], tuple[float, list[dict]]] = {}


def _prune_portraits_cache(now_monotonic: float) -> None:
    expired = [k for k, (ts, _) in _portraits_cache.items() if (now_monotonic - ts) >= PORTRAITS_CACHE_SECONDS]
    for k in expired:
        _portraits_cache.pop(k, None)
    while len(_portraits_cache) >= PORTRAITS_CACHE_MAX_ENTRIES:
        oldest_key = min(_portraits_cache.items(), key=lambda item: item[1][0])[0]
        _portraits_cache.pop(oldest_key, None)


class LeaderboardPortraitResponse(BaseModel):
    species: str
    scientific_name: str | None = None
    taxa_id: int | None = None
    frigate_event: str
    image_url: str
    # A few silent seconds of the same visit, framed on the bird, once one has been made.
    film_url: str | None = None


# The reel asks for films for its first few species; the rest keep their photographs.
PORTRAIT_FILMS = 6


async def _portrait_responses(portraits: list[dict], *, films_allowed: bool) -> list[LeaderboardPortraitResponse]:
    from app.services.visit_film_service import visit_film_service

    responses = []
    for index, portrait in enumerate(portraits):
        film_url = None
        if films_allowed:
            event_id = portrait["frigate_event"]
            if await visit_film_service.ready_path(event_id) is not None:
                film_url = f"/api/about/showcase/{quote(event_id, safe='')}.webm"
            elif index < PORTRAIT_FILMS:
                await visit_film_service.request(event_id)
        responses.append(LeaderboardPortraitResponse(**portrait, film_url=film_url))
    return responses


class LeaderboardPortraitsResponse(BaseModel):
    span: LeaderboardSpan
    # For today (and custom ranges), the start of the window the photographs were chosen from, as
    # the rankings count it, so a page loaded across midnight can compare it with theirs; null for the other spans.
    window_start: str | None = None
    portraits: list[LeaderboardPortraitResponse]


def _portraits_window(
    span: LeaderboardSpan,
    now: datetime,
    zone: tzinfo,
    *,
    start_date: CalendarDay | None = None,
    end_date: CalendarDay | None = None,
) -> tuple[datetime, datetime]:
    if span == "all":
        return datetime(2000, 1, 1), now
    windows = leaderboard_windows(
        span,
        now=now.replace(tzinfo=timezone.utc),
        zone=zone,
        start_date=start_date,
        end_date=end_date,
    )
    return windows.start, windows.end


@router.get("/leaderboard/portraits", response_model=LeaderboardPortraitsResponse)
@guest_rate_limit()
async def get_leaderboard_portraits(
    request: Request,
    span: LeaderboardSpan = Query(
        "month", description=f"The leaderboard's window. {LEADERBOARD_SPAN_DESCRIPTION} `all`: every stored capture."
    ),
    start_date: CalendarDay | None = Query(
        None,
        description=f"First day (inclusive, required when `span` is `custom`): {CALENDAR_DAY_HELP}",
    ),
    end_date: CalendarDay | None = Query(
        None,
        description=f"Last day (inclusive, required when `span` is `custom`): {CALENDAR_DAY_HELP}",
    ),
    limit: int = Query(PORTRAITS_DEFAULT_LIMIT, ge=1, le=24, description="Ranked species to find a photograph for"),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
) -> LeaderboardPortraitsResponse:
    """This feeder's own photograph of each leading species: the newest stored crop.

    A whole scene at tile size is a picture of a feeder, so only crops count, decided by the
    same provenance the classifier trusts. A species without one is left out; the page shows
    a reference image in its place and says so. Guests see only the shared window.
    """
    from app.routers.about import is_crop_source
    from app.services.media_cache import media_cache
    from app.utils.public_access import public_media_window

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    user_tz = calendar_timezone(request)
    try:
        window_start, window_end = _portraits_window(span, now, user_tz, start_date=start_date, end_date=end_date)
    except CustomWindowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    is_guest = not auth.is_owner and settings.public_access.enabled
    if is_guest and not settings.public_access.show_snapshots:
        return LeaderboardPortraitsResponse(span=span, portraits=[])

    # Every window but all time opens at a local hour or midnight of the viewer's, and custom ranges
    # vary by dates, so each keys the cache by its resolved bounds (never microsecond `now_utc`, so
    # ranges touching today still hit cache within the TTL).
    if span == "custom":
        assert end_date is not None
        resolved_end_day = resolve_calendar_day(end_date, now=now.replace(tzinfo=timezone.utc), zone=user_tz)
        cache_window_key = f"{window_start.isoformat()}|{resolved_end_day.isoformat()}"
    else:
        cache_window_key = window_start.isoformat()
    cache_key = (span, limit, is_guest, cache_window_key)
    counted_from = window_start if span in ("today", "custom") else None
    if is_guest and counted_from is not None:
        counted_from = max(counted_from, public_events_window(now.replace(tzinfo=timezone.utc))[0].replace(tzinfo=None))
    reported_start = serialize_api_datetime(counted_from) if counted_from is not None else None
    now_monotonic = asyncio.get_running_loop().time()
    cached = _portraits_cache.get(cache_key)
    if not is_guest and cached and (now_monotonic - cached[0]) < PORTRAITS_CACHE_SECONDS:
        return LeaderboardPortraitsResponse(
            span=span,
            window_start=reported_start,
            portraits=await _portrait_responses(cached[1], films_allowed=True),
        )

    guest_cutoff: datetime | None = None
    if is_guest:
        media_start, media_end = public_media_window(now.replace(tzinfo=timezone.utc))
        guest_cutoff = media_start.replace(tzinfo=None)
        if media_end is not None:
            window_end = min(window_end, media_end.replace(tzinfo=None))

    if is_guest:
        event_start, public_end = public_events_window(now.replace(tzinfo=timezone.utc))
        window_start = max(window_start, event_start.replace(tzinfo=None), guest_cutoff)
        if public_end is not None:
            window_end = min(window_end, public_end.replace(tzinfo=None))

    if window_end <= window_start:
        return LeaderboardPortraitsResponse(span=span, window_start=reported_start, portraits=[])

    unknown_labels = settings.classification.unknown_bird_labels
    async with get_db() as db:
        repo = DetectionRepository(db)
        rows = await repo.get_species_leaderboard_window(
            window_start=window_start,
            window_end=window_end,
            prev_start=window_start,
            prev_end=window_start,
        )
        ranked = [
            r
            for r in rows
            if r["window_count"] > 0
            and r["species"] not in unknown_labels
            and not should_hide_species_label(r["species"])
        ][:limit]
        recent_by_species = {
            r["species"]: await repo.get_recent_by_species(
                r["species"],
                limit=PORTRAIT_CANDIDATES_PER_SPECIES,
                # Today's and custom range's photograph is one of the window's captures, never outside it.
                start_date=window_start if is_guest or span in ("today", "custom") else None,
                end_date=window_end if is_guest or span in ("today", "custom") else None,
            )
            for r in ranked
        }

    portraits: list[dict] = []
    for r in ranked:
        for detection in recent_by_species.get(r["species"], []):
            if guest_cutoff is not None and detection.detection_time.replace(tzinfo=None) < guest_cutoff:
                continue
            metadata = await media_cache.get_snapshot_metadata(detection.frigate_event)
            if not is_crop_source((metadata or {}).get("source")):
                continue
            portraits.append(
                {
                    "species": r["species"],
                    "scientific_name": r.get("scientific_name"),
                    "taxa_id": r.get("taxa_id"),
                    "frigate_event": detection.frigate_event,
                    "image_url": f"/api/about/showcase/{quote(detection.frigate_event, safe='')}.jpg",
                }
            )
            break

    if not is_guest:
        write_now = asyncio.get_running_loop().time()
        _prune_portraits_cache(write_now)
        _portraits_cache[cache_key] = (write_now, portraits)
    films_allowed = not is_guest or settings.public_access.show_clips
    return LeaderboardPortraitsResponse(
        span=span,
        window_start=reported_start,
        portraits=await _portrait_responses(portraits, films_allowed=films_allowed),
    )


def clear_portraits_cache() -> None:
    _portraits_cache.clear()
