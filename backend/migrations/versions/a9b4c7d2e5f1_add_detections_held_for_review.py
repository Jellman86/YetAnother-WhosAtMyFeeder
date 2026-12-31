"""Hold captures of chosen species for review (#1389).

A capture named as a species the owner marked "Always hold for review" is stored with
``held_for_review = 1`` and stays out of history, totals, exports and guest views until the owner
confirms, renames or hides it. Existing captures get 0, so nothing already in history moves.

- ``idx_detections_held_for_review`` lists the waiting captures without reading the rest.
- ``idx_detections_visits_cover`` gains the new column as its last one. The visit and event lists
  now filter on it, and without it in the index every listed row would be read from the table.
- ``idx_detections_visible_species_time`` leaves held captures out of the species ranking. It also
  carries the column: SQLite 3.47 and older read every row for a column that is only in its WHERE.
- ``clear_held_for_review_when_decided`` ends the hold whenever a capture is confirmed or hidden,
  whichever statement does it.
- ``birdweather_report_due`` remembers that a held capture has not been reported to BirdWeather.
  BirdWeather counts every submission, so the report is claimed once, when the capture is released.
- ``sealed_day_captures`` lists the captures still held when their day's totals were sealed, and how
  those totals now count each one. A decision made later counts it once, and undoing it takes it out.

Downgrade restores the previous indexes and drops both columns and the table. A capture still waiting
then reads as an ordinary one, as it would have without this feature; no capture and no daily total
is deleted.

Revision ID: a9b4c7d2e5f1
Revises: f4a9c2e8b1d0
"""

from alembic import op
import sqlalchemy as sa

revision = "a9b4c7d2e5f1"
down_revision = "f4a9c2e8b1d0"
branch_labels = None
depends_on = None

HELD = "held_for_review"
REPORT_DUE = "birdweather_report_due"
TRIGGER = "clear_held_for_review_when_decided"

HELD_INDEX = "idx_detections_held_for_review"
HELD_INDEX_SQL = f"CREATE INDEX {HELD_INDEX} ON detections (detection_time, id) WHERE {HELD} = 1"

COVER_INDEX = "idx_detections_visits_cover"
COVER_COLUMNS = (
    "is_hidden, detection_time, id, camera_name, frigate_event, display_name, category_name, "
    "scientific_name, common_name, species_id, taxa_id, score, manual_tagged, audio_confirmed, "
    "audio_species, audio_score"
)
PREVIOUS_COVER_SQL = f"CREATE INDEX {COVER_INDEX} ON detections ({COVER_COLUMNS})"
COVER_SQL = f"CREATE INDEX {COVER_INDEX} ON detections ({COVER_COLUMNS}, {HELD})"

RANKING_INDEX = "idx_detections_visible_species_time"
PREVIOUS_RANKING_SQL = (
    f"CREATE INDEX {RANKING_INDEX} "
    "ON detections (is_hidden, display_name, detection_time) "
    "WHERE is_hidden = 0 AND TRIM(COALESCE(display_name, '')) != ''"
)
RANKING_SQL = (
    f"CREATE INDEX {RANKING_INDEX} "
    f"ON detections (is_hidden, display_name, detection_time, {HELD}) "
    f"WHERE is_hidden = 0 AND {HELD} = 0 AND TRIM(COALESCE(display_name, '')) != ''"
)


SEALED_DAY_CAPTURES = "sealed_day_captures"


def _has_column(name: str) -> bool:
    return name in {row[1] for row in op.get_bind().execute(sa.text("PRAGMA table_info(detections)"))}


def _index_reads_held(name: str) -> bool | None:
    """Whether the index names the new column; None when there is no such index."""
    row = (
        op.get_bind()
        .execute(sa.text("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = :name"), {"name": name})
        .fetchone()
    )
    return HELD in str(row[0]) if row else None


def _replace_index(name: str, sql: str, *, reads_held: bool) -> None:
    if _index_reads_held(name) is not reads_held:
        op.execute(f"DROP INDEX IF EXISTS {name}")
        op.execute(sql)
    # Dropping an index drops its statistics; without them the planner can go back to a slower one.
    # Also for an index already there: an upgrade stopped before this line left it without any.
    op.execute(f"ANALYZE {name}")


def upgrade() -> None:
    for column in (HELD, REPORT_DUE):
        if not _has_column(column):
            op.execute(
                f"ALTER TABLE detections ADD COLUMN {column} BOOLEAN NOT NULL DEFAULT 0 CHECK ({column} IN (0, 1))"
            )
    _replace_index(HELD_INDEX, HELD_INDEX_SQL, reads_held=True)
    _replace_index(COVER_INDEX, COVER_SQL, reads_held=True)
    _replace_index(RANKING_INDEX, RANKING_SQL, reads_held=True)
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {SEALED_DAY_CAPTURES} (
            detection_id INTEGER NOT NULL PRIMARY KEY REFERENCES detections(id) ON DELETE CASCADE,
            day DATE NOT NULL REFERENCES daily_totals_days(day) ON DELETE CASCADE,
            species_key VARCHAR
        )
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS {TRIGGER}
        AFTER UPDATE OF manual_tagged, is_hidden ON detections
        WHEN NEW.{HELD} = 1 AND (COALESCE(NEW.manual_tagged, 0) = 1 OR COALESCE(NEW.is_hidden, 0) = 1)
        BEGIN
            UPDATE detections SET {HELD} = 0 WHERE id = NEW.id;
        END
        """
    )


def downgrade() -> None:
    op.execute(f"DROP TABLE IF EXISTS {SEALED_DAY_CAPTURES}")
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER}")
    op.execute(f"DROP INDEX IF EXISTS {HELD_INDEX}")
    _replace_index(COVER_INDEX, PREVIOUS_COVER_SQL, reads_held=False)
    _replace_index(RANKING_INDEX, PREVIOUS_RANKING_SQL, reads_held=False)
    # Rebuilding detections would disturb its evidence triggers and foreign keys.
    for column in (REPORT_DUE, HELD):
        if _has_column(column):
            op.execute(f"ALTER TABLE detections DROP COLUMN {column}")
