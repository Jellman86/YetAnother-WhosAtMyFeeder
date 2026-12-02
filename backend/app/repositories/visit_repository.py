from collections.abc import Collection
from datetime import datetime, timedelta
from typing import NamedTuple

from app.repositories.detection_repository import (
    DETECTION_SELECT_COLUMNS,
    species_match_sql,
    taxon_match,
    Detection,
    DetectionRepository,
    _row_to_detection,
)
from app.repositories.catalogue_identity import species_ids_condition
from app.repositories.audio_history_repository import public_audio_evidence_sql
from app.repositories.bird_observation_repository import BirdObservationRepository, events_condition
from app.config import settings
from app.services.visit_grouping import valid_event_bounds
from app.utils.api_datetime import serialize_storage_datetime
from app.utils.canonical_species import hidden_species_exact_labels
from app.utils.owner_confirmation import owner_confirmed_sql


# A capture opens a visit when nothing of the same bird on the same camera finished within the gap
# before it. One text, so numbering visits and counting them cannot disagree about where one starts.
_OPENS_A_VISIT_SQL = "previous_finish IS NULL OR (at - previous_finish) * 86400 > ? + 0.001"


def _visit_capture_utc(value: str) -> str | None:
    try:
        return serialize_storage_datetime(datetime.fromisoformat(value))
    except (TypeError, ValueError, OverflowError):
        return None


class VisitPage(NamedTuple):
    """A page of visit headers, with the visits that match and the captures they hold, read together."""

    headers: list[dict]
    total: int
    capture_total: int


class VisitRepository(DetectionRepository):
    async def save_event_bounds(self, event_id: str, start: object, end: object) -> bool:
        bounds = valid_event_bounds(start, end)
        if bounds is None or event_id.startswith("manual_"):
            return False
        await self.db.execute(
            """INSERT INTO detection_event_bounds (frigate_event, start_time, end_time)
            SELECT frigate_event, ?, ? FROM detections WHERE frigate_event = ?
            ON CONFLICT(frigate_event) DO UPDATE SET
                end_time = MAX(detection_event_bounds.end_time, excluded.end_time)
            WHERE detection_event_bounds.start_time = excluded.start_time""",
            (*bounds, event_id),
        )
        changed = await self._last_statement_changes() > 0
        await self.db.commit()
        return changed

    async def _previous_finish_cte(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        camera: str | None = None,
        hidden_only: bool = False,
        exact_utc_window: bool = False,
    ) -> tuple[str, list]:
        """The visit rule up to ``visit_previous``: each capture beside the latest finish before it."""
        conditions = ["d.is_hidden = 1" if hidden_only else "COALESCE(d.is_hidden, 0) = 0"]
        params: list = []
        time_column = "d.detection_time"
        if exact_utc_window:
            await self.db.create_function("visit_capture_utc", 1, _visit_capture_utc, deterministic=True)
            time_column = "visit_capture_utc(d.detection_time)"
        for bound, operator in ((start, ">="), (end, "<=")):
            if bound is None:
                continue
            if exact_utc_window:
                # Seek the time index first. Leave a day on either side for offsets and both
                # ISO separators, then compare UTC instants down to the stored microsecond.
                margin = timedelta(days=-1 if operator == ">=" else 2)
                conditions.append(f"d.detection_time {operator} ?")
                params.append((bound.date() + margin).isoformat())
            conditions.append(f"{time_column} {operator} ?")
            params.append(bound.isoformat(sep=" "))
        camera_condition = "WHERE s.camera_name = ?" if camera else ""
        has_bounds = await self._table_exists("detection_event_bounds")
        bounds_join = "LEFT JOIN detection_event_bounds b ON b.frigate_event = d.frigate_event" if has_bounds else ""
        finish_at = (
            "CASE WHEN julianday(b.end_time) > julianday(d.detection_time) THEN b.end_time ELSE d.detection_time END"
            if has_bounds
            else "d.detection_time"
        )
        finish = f"julianday({finish_at})"
        labels = sorted(
            {str(label).strip().casefold() for label in hidden_species_exact_labels()} | {"unknown bird", ""}
        )
        placeholders = ",".join("?" for _ in labels)
        # Infer identities across the visible time window before filtering cameras,
        # so listing a camera and expanding its visits resolve legacy rows identically.
        # Taxonomy cache joins can multiply captures; use unambiguous catalogue ids.
        sql = f"""
        visit_source AS (
            SELECT d.id, d.detection_time, d.score, d.display_name, d.category_name,
                   d.frigate_event, d.camera_name, d.scientific_name, d.common_name,
                   d.species_id, d.taxa_id, d.is_hidden, d.manual_tagged, d.audio_confirmed, d.audio_species, d.audio_score,
                   EXISTS (SELECT 1 FROM detection_favorites f WHERE f.detection_id = d.id) AS is_favorite,
                   julianday(d.detection_time) AS at,
                   {finish} AS finish, {finish_at} AS finish_at, LOWER(TRIM(COALESCE(d.scientific_name, ''))) AS name_key
            FROM detections d {bounds_join}
            WHERE {" AND ".join(conditions)}
        ),
        name_catalogue AS (
            SELECT name_key, MIN(species_id) AS species_id, MIN(taxa_id) AS taxa_id
            FROM visit_source WHERE name_key <> '' GROUP BY name_key
            HAVING COUNT(DISTINCT species_id) <= 1 AND COUNT(DISTINCT taxa_id) <= 1
        ),
        taxon_catalogue AS (
            SELECT taxa_id, MIN(species_id) AS species_id FROM visit_source
            WHERE taxa_id IS NOT NULL GROUP BY taxa_id HAVING COUNT(DISTINCT species_id) = 1
        ),
        visit_identity AS (
            SELECT s.*,
                CASE WHEN s.frigate_event LIKE 'manual_%'
                       OR LOWER(TRIM(s.display_name)) IN ({placeholders}) OR s.at IS NULL
                     THEN 'event:' || s.frigate_event
                     ELSE COALESCE('species:' || COALESCE(s.species_id, n.species_id, t.species_id),
                         'taxon:' || COALESCE(s.taxa_id, n.taxa_id),
                         'name:' || NULLIF(s.name_key, ''), 'label:' || LOWER(TRIM(s.display_name)))
                END AS visit_identity
            FROM visit_source s
            LEFT JOIN name_catalogue n ON n.name_key = s.name_key
            LEFT JOIN taxon_catalogue t ON t.taxa_id = s.taxa_id
            {camera_condition}
        ),
        visit_previous AS (
            SELECT *, MAX(finish) OVER (
                PARTITION BY visit_identity, camera_name ORDER BY at, id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS previous_finish FROM visit_identity
        )
        """
        return sql, [*params, *labels, *([camera] if camera else [])]

    async def grouping_cte(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        camera: str | None = None,
        hidden_only: bool = False,
        gap_seconds: int | None = None,
        exact_utc_window: bool = False,
    ) -> tuple[str, list]:
        """The shared visit rule as a CTE, grouping with ``gap_seconds`` or the owner's current gap.

        The gap is read here, at query time, so a saved setting applies without a restart.
        """
        gap = settings.visits.gap_seconds if gap_seconds is None else gap_seconds
        previous, params = await self._previous_finish_cte(
            start=start, end=end, camera=camera, hidden_only=hidden_only, exact_utc_window=exact_utc_window
        )
        sql = f"""{previous},
        visit_numbered AS (
            SELECT *, SUM(CASE WHEN {_OPENS_A_VISIT_SQL} THEN 1 ELSE 0 END) OVER (
                PARTITION BY visit_identity, camera_name ORDER BY at, id
                ROWS UNBOUNDED PRECEDING
            ) AS visit_number FROM visit_previous
        ),
        visit_members AS (
            SELECT *, FIRST_VALUE(frigate_event) OVER (
                PARTITION BY visit_identity, camera_name, visit_number ORDER BY at, id
            ) AS visit_id,
            ROW_NUMBER() OVER (
                PARTITION BY visit_identity, camera_name, visit_number ORDER BY at, id
            ) AS visit_position,
            -- The owner's favourite leads the visit, so it is the photo the visit
            -- shows rather than a capture hidden in its stack (#481).
            ROW_NUMBER() OVER (
                PARTITION BY visit_identity, camera_name, visit_number
                ORDER BY is_favorite DESC, manual_tagged DESC, score DESC, at DESC, id DESC
            ) AS representative_position,
            ROW_NUMBER() OVER (
                PARTITION BY visit_identity, camera_name, visit_number ORDER BY at DESC, id DESC
            ) AS latest_position
            FROM visit_numbered
        )
        """
        return sql, [*params, int(gap)]

    async def openings_cte(
        self, *, start: datetime | None = None, end: datetime | None = None, gap_seconds: int | None = None
    ) -> tuple[str, list]:
        """The shared visit rule cut down to ``visit_openings``: the one capture that opens each visit.

        Counting visits needs only these, and numbering every capture of every visit to find them
        costs about three times as much over a long history (#1148).
        """
        gap = settings.visits.gap_seconds if gap_seconds is None else gap_seconds
        previous, params = await self._previous_finish_cte(start=start, end=end)
        sql = f"""{previous},
        visit_openings AS MATERIALIZED (SELECT * FROM visit_previous WHERE {_OPENS_A_VISIT_SQL})
        """
        return sql, [*params, int(gap)]

    async def species_visit_spans(
        self, *, start: datetime | None = None, end: datetime | None = None
    ) -> dict[int, tuple[int, str, str]]:
        """Visits per catalogue species by the shared visit rule, with the first and last capture time.

        Hidden records, unknown birds and hidden labels never form a species visit.
        """
        cte, params = await self.grouping_cte(start=start, end=end)
        query = f"""WITH {cte}
            SELECT CAST(substr(visit_identity, 9) AS INTEGER) AS species_id,
                   SUM(CASE WHEN visit_position = 1 THEN 1 ELSE 0 END), MIN(detection_time), MAX(detection_time)
            FROM visit_members WHERE visit_identity LIKE 'species:%' GROUP BY visit_identity"""
        async with self.db.execute(query, params) as cursor:
            return {
                int(species_id): (int(visits), str(first), str(last))
                for species_id, visits, first, last in await cursor.fetchall()
            }

    async def _matching_condition(
        self,
        *,
        species: str | None = None,
        species_any: list[str] | None = None,
        taxa_id: int | None = None,
        favorites: bool = False,
        audio_only: bool = False,
        public_audio: bool = False,
        mixed_events: list[str] | None = None,
        species_ids: Collection[int] | None = None,
    ) -> tuple[str, list]:
        clauses = []
        params: list = []
        names = species_any or ([species] if species else [])
        if names:
            species_clauses = []
            for name in names:
                clause, values = await self._build_canonical_species_condition(
                    detection_alias="d",
                    species_name=name,
                    has_taxonomy_cache=False,
                )
                species_clauses.append(clause)
                params.extend(values)
            clauses.append("(" + " OR ".join(species_clauses) + ")")
        if taxa_id is not None:
            # A subquery rather than the capture count's join: a join can repeat a visit's member.
            clause, values = species_match_sql(
                taxon_match(taxa_id), "d", taxonomy_lookup=await self._table_exists("taxonomy_cache")
            )
            clauses.append(clause)
            params.extend(values)
        species_ids_clause, species_ids_params = species_ids_condition(species_ids, "d.species_id")
        if species_ids_clause:
            clauses.append(species_ids_clause)
            params.extend(species_ids_params)
        if mixed_events is not None:
            clause, values = events_condition("d", mixed_events)
            clauses.append(clause)
            params.extend(values)
        if favorites:
            clauses.append("EXISTS (SELECT 1 FROM detection_favorites f WHERE f.detection_id = d.id)")
        if audio_only:
            if public_audio:
                condition, values = await public_audio_evidence_sql(self.db)
                condition = "d.audio_confirmed = 1 AND " + condition
                clauses.append(condition)
                params.extend(values)
            else:
                clauses.append("d.audio_confirmed = 1")
        return " AND ".join(clauses) or "1 = 1", params

    async def visit_match(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        camera: str | None = None,
        camera_in_condition: bool = False,
        hidden_only: bool = False,
        gap_seconds: int | None = None,
        species: str | None = None,
        species_any: list[str] | None = None,
        taxa_id: int | None = None,
        favorites: bool = False,
        audio_only: bool = False,
        public_audio: bool = False,
        multiple_species_only: bool = False,
        owner_confirmed_only: bool = False,
        species_ids: Collection[int] | None = None,
        mixed_events: list[str] | None = None,
    ) -> tuple[str, list, str, list, list[str] | None]:
        """The grouping CTE and the condition a member of ``visit_members d`` meets in a matching visit.

        A visit matches when any of its members meets the condition, so a count of matching visits
        is ``COUNT(DISTINCT d.visit_id)`` over the members that meet it. With ``camera_in_condition``
        the camera narrows the condition and not the grouping: a camera's visits are the same either
        way, because identities are read across every camera and visits never span two, so readers
        of several cameras can share one grouping. ``mixed_events`` is the multiple-species evidence
        when the caller has read it already.
        """
        cte, params = await self.grouping_cte(
            start=start,
            end=end,
            camera=None if camera_in_condition else camera,
            hidden_only=hidden_only,
            gap_seconds=gap_seconds,
        )
        if multiple_species_only and mixed_events is None:
            mixed_events = await BirdObservationRepository(self.db).multiple_species_events(
                start=start, end=end, camera=camera, hidden_only=hidden_only
            )
        elif not multiple_species_only:
            mixed_events = None
        condition, values = await self._matching_condition(
            species_ids=species_ids,
            species=species,
            species_any=species_any,
            taxa_id=taxa_id,
            favorites=favorites,
            audio_only=audio_only,
            public_audio=public_audio,
            mixed_events=mixed_events,
        )
        if owner_confirmed_only:
            # A visit is confirmed when any capture in view is, as its badge says, so the other
            # filters may be met by a different capture of the same visit.
            confirmed_sql = await owner_confirmed_sql(self.db, "v")
            condition = f"{condition} AND d.visit_id IN (SELECT v.visit_id FROM visit_members v WHERE {confirmed_sql})"
        if camera and camera_in_condition:
            condition = f"{condition} AND d.camera_name = ?"
            values = [*values, camera]
        return cte, params, condition, values, mixed_events

    async def list_visits(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        camera: str | None = None,
        hidden_only: bool = False,
        limit: int = 24,
        offset: int = 0,
        sort: str = "newest",
        species: str | None = None,
        species_any: list[str] | None = None,
        taxa_id: int | None = None,
        favorites: bool = False,
        audio_only: bool = False,
        public_audio: bool = False,
        multiple_species_only: bool = False,
        owner_confirmed_only: bool = False,
        species_ids: Collection[int] | None = None,
        gap_seconds: int | None = None,
    ) -> VisitPage:
        """A page of the matching visits, with every matching visit and every capture they hold counted.

        The counts are taken in the page's own statement, so they describe the same reading as the
        visits on the page, and a visit holds at least one capture, so captures are never fewer.
        """
        cte, params, condition, values, mixed_events = await self.visit_match(
            start=start,
            end=end,
            camera=camera,
            hidden_only=hidden_only,
            gap_seconds=gap_seconds,
            species_ids=species_ids,
            species=species,
            species_any=species_any,
            taxa_id=taxa_id,
            favorites=favorites,
            audio_only=audio_only,
            public_audio=public_audio,
            multiple_species_only=multiple_species_only,
            owner_confirmed_only=owner_confirmed_only,
        )
        confirmed_sql = await owner_confirmed_sql(self.db, "v")
        audio_sql, audio_params = ("1 = 1", [])
        if public_audio:
            audio_sql, audio_params = await public_audio_evidence_sql(self.db)
            audio_sql = audio_sql.replace("d.", "v.")
        source_cte = cte
        source_params = [*params, *values]
        cte += f""", matching_visits AS (
            SELECT DISTINCT d.visit_id FROM visit_members d WHERE {condition}
        ), matched_members AS (
            SELECT v.* FROM visit_members v WHERE v.visit_id IN (SELECT visit_id FROM matching_visits)
        )"""
        peak_params: list = []
        if not public_audio and await self._table_exists("bird_observations"):
            # Under the "Multiple bird species" filter the visit points at a capture that holds
            # them, so the species it was found for are the ones its card names and opens.
            mixed_first = ""
            if mixed_events is not None:
                mixed_clause, peak_params = events_condition("v", mixed_events)
                mixed_first = f"CASE WHEN {mixed_clause} THEN 0 ELSE 1 END, "
            cte += f""", bird_counts AS (
                SELECT frigate_event, COUNT(*) AS counted FROM bird_observations
                WHERE is_hidden = 0
                    AND frigate_event IN (SELECT frigate_event FROM matched_members)
                GROUP BY frigate_event
            ), header_members AS (
                SELECT v.*, b.counted, ROW_NUMBER() OVER (
                    PARTITION BY v.visit_id ORDER BY {mixed_first}COALESCE(b.counted, 0) DESC, v.score DESC, v.id DESC
                ) AS peak_position FROM matched_members v
                LEFT JOIN bird_counts b ON b.frigate_event = v.frigate_event
            )"""
            peak = "MAX(CASE WHEN peak_position = 1 AND counted > 0 THEN frigate_event END)"
        else:
            cte += ", header_members AS (SELECT * FROM matched_members)"
            peak = "NULL"
        cte += f""", visit_headers AS (
            SELECT v.visit_id, MIN(v.detection_time) AS start_time,
                MAX(v.finish_at) AS end_time, MAX(v.detection_time) AS latest_time,
                COUNT(*) AS capture_count, MAX(v.score) AS best_score,
                MAX(CASE WHEN v.representative_position = 1 THEN v.frigate_event END) AS representative_event,
                MAX(CASE WHEN v.latest_position = 1 THEN v.frigate_event END) AS latest_event,
                MAX(v.manual_tagged) AS manual_tagged, {peak} AS peak_event,
                MAX(CASE WHEN {confirmed_sql} THEN 1 ELSE 0 END) AS owner_confirmed,
                MAX(CASE WHEN v.audio_confirmed = 1 AND {audio_sql} THEN 1 ELSE 0 END) AS audio_confirmed
            FROM header_members v GROUP BY v.visit_id
        )"""
        params.extend([*values, *peak_params, *audio_params])
        order = {
            "newest": "latest_time DESC",
            "oldest": "start_time ASC",
            "confidence": "best_score DESC, latest_time DESC",
        }.get(sort, "latest_time DESC")
        async with self.db.execute(
            f"WITH {cte} SELECT *, COUNT(*) OVER () AS total, SUM(capture_count) OVER () AS capture_total "
            f"FROM visit_headers ORDER BY {order}, visit_id LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ) as cursor:
            rows = await cursor.fetchall()
            names = [column[0] for column in cursor.description]
        headers = [dict(zip(names, row, strict=True)) for row in rows]
        if headers:
            return VisitPage(headers, int(headers[0]["total"]), int(headers[0]["capture_total"]))
        async with self.db.execute(
            f"WITH {source_cte} SELECT COUNT(DISTINCT visit_id), COUNT(*) FROM visit_members WHERE visit_id IN "
            f"(SELECT d.visit_id FROM visit_members d WHERE {condition})",
            source_params,
        ) as cursor:
            total, capture_total = await cursor.fetchone()
        return VisitPage(headers, int(total), int(capture_total))

    async def capture_and_visit_counts(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        hidden_only: bool = False,
        gap_seconds: int | None = None,
        species: str | None = None,
        species_any: list[str] | None = None,
        taxa_id: int | None = None,
        camera: str | None = None,
        favorite_only: bool = False,
        audio_confirmed_only: bool = False,
        public_audio_evidence: bool = False,
        multiple_species_only: bool = False,
        owner_confirmed_only: bool = False,
        species_ids: Collection[int] | None = None,
    ) -> tuple[int, int]:
        """The captures the capture count finds, and the visits they belong to, in one statement.

        The captures are exactly the capture count's (``capture_filter_sql``), so the number matches the
        capture list. The visits are grouped over every camera, as visits never span two. Each capture
        belongs to one visit, so the visits are never more than the captures. A visit is told apart by
        its bird, camera and number, so the photo each visit shows is never chosen: that ordering
        doubled the cost over a long history, and the Captures view waits on this count.
        """
        joins, conditions, params = await self.capture_filter_sql(
            start_date=start,
            end_date=end,
            hidden_only=hidden_only,
            species=species,
            species_any=species_any,
            taxa_id=taxa_id,
            camera=camera,
            favorite_only=favorite_only,
            audio_confirmed_only=audio_confirmed_only,
            public_audio_evidence=public_audio_evidence,
            multiple_species_only=multiple_species_only,
            owner_confirmed_only=owner_confirmed_only,
            species_ids=species_ids,
        )
        cte, cte_params = await self.grouping_cte(
            start=start, end=end, hidden_only=hidden_only, gap_seconds=gap_seconds
        )
        where = " AND ".join(conditions) or "1 = 1"
        query = f"""WITH {cte}, counted_captures AS (SELECT DISTINCT d.id FROM detections d {joins} WHERE {where})
            SELECT (SELECT COUNT(*) FROM counted_captures),
                (SELECT COUNT(*) FROM (SELECT DISTINCT m.visit_identity, m.camera_name, m.visit_number
                    FROM visit_numbered m WHERE m.id IN (SELECT id FROM counted_captures)))"""
        async with self.db.execute(query, [*cte_params, *params]) as cursor:
            captures, visits = await cursor.fetchone()
        return int(captures), int(visits)

    async def confirmed_visit_spans(self, *, start: datetime, end: datetime, public_audio: bool = False) -> list[dict]:
        """Visits in a window that the pipeline confirmed with a matching call.

        Heard calls are attributed only to these, so the Explorer never claims a match the
        live correlation did not make. Same grouping rule as every visit list.
        """
        cte, params = await self.grouping_cte(start=start, end=end)
        audio_sql, audio_params = ("1 = 1", [])
        if public_audio:
            audio_sql, audio_params = await public_audio_evidence_sql(self.db)
            audio_sql = audio_sql.replace("d.", "v.")
        async with self.db.execute(
            f"""WITH {cte}
                SELECT v.visit_id, MIN(v.detection_time) AS start_time, MAX(v.finish_at) AS end_time,
                    MAX(v.camera_name) AS camera_name, MAX(v.name_key) AS name_key,
                    MAX(CASE WHEN v.representative_position = 1 THEN v.common_name END) AS common_name,
                    MAX(CASE WHEN v.representative_position = 1 THEN v.display_name END) AS display_name
                FROM visit_members v GROUP BY v.visit_id
                HAVING MAX(CASE WHEN v.audio_confirmed = 1 AND {audio_sql} THEN 1 ELSE 0 END) = 1""",
            [*params, *audio_params],
        ) as cursor:
            rows = await cursor.fetchall()
            names = [column[0] for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in rows]

    async def visit_captures(
        self,
        visit_id: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        hidden_only: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Detection], int]:
        cte, params = await self.grouping_cte(start=start, end=end, hidden_only=hidden_only)
        async with self.db.execute(
            f"WITH {cte} SELECT {DETECTION_SELECT_COLUMNS}, COUNT(*) OVER () AS total "
            "FROM visit_members v JOIN detections d ON d.id = v.id "
            "LEFT JOIN detection_favorites f ON f.detection_id = d.id "
            "WHERE v.visit_id = ? ORDER BY v.at, v.id LIMIT ? OFFSET ?",
            [*params, visit_id, limit, offset],
        ) as cursor:
            rows = await cursor.fetchall()
        if rows:
            return [_row_to_detection(row[:-1]) for row in rows], int(rows[0][-1])
        # An offset past the last capture still needs the visit's true total.
        async with self.db.execute(
            f"WITH {cte} SELECT COUNT(*) FROM visit_members WHERE visit_id = ?", [*params, visit_id]
        ) as cursor:
            total = int((await cursor.fetchone())[0])
        return [], total
