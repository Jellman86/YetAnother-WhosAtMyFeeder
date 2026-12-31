from sqlalchemy import (
    Table,
    Column,
    Integer,
    String,
    Text,
    Float,
    Boolean,
    TIMESTAMP,
    MetaData,
    Index,
    ForeignKey,
    UniqueConstraint,
    Date,
    PrimaryKeyConstraint,
    CheckConstraint,
    DateTime,
    text,
)
from sqlalchemy.sql import func

metadata = MetaData()

detections = Table(
    "detections",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("detection_time", TIMESTAMP, nullable=False),
    Column("detection_index", Integer, nullable=False),
    Column("score", Float, nullable=False),
    Column("display_name", String, nullable=False),
    Column("category_name", String, nullable=False),
    Column("frigate_event", String, unique=True, nullable=False),
    Column("camera_name", String, nullable=False),
    Column("is_hidden", Boolean, server_default="0"),
    # Named as a species the owner always holds for review: out of history until they decide (#1389).
    Column("held_for_review", Boolean, nullable=False, server_default="0"),
    # A held capture not yet reported to BirdWeather, which counts every submission it is sent.
    Column("birdweather_report_due", Boolean, nullable=False, server_default="0"),
    Column("frigate_score", Float),
    Column("sub_label", String),
    Column("manual_tagged", Boolean, server_default="0"),
    Column("audio_confirmed", Boolean, server_default="0"),
    Column("audio_species", String),
    Column("audio_score", Float),
    Column("temperature", Float),
    Column("weather_condition", String),
    Column("weather_cloud_cover", Float),
    Column("weather_wind_speed", Float),
    Column("weather_wind_direction", Float),
    Column("weather_precipitation", Float),
    Column("weather_rain", Float),
    Column("weather_snowfall", Float),
    # Measured by a Home Assistant lux sensor at the detection; never derived (#945).
    Column("illuminance_lux", Float),
    Column("scientific_name", String),
    Column("common_name", String),
    Column("taxa_id", Integer),
    # Canonical catalogue identity and artifact provenance (Phase 3). Opaque
    # references into /data/species_catalog.db — no cross-database FK by design.
    Column("species_id", Integer),
    Column("model_artifact_id", Integer),
    Column("model_output_index", Integer),
    # Classifier model id that produced the stored primary name (#1216); NULL for
    # non-model sources (Frigate sublabel, audio, owner rename) and older rows.
    Column("classification_model_id", String),
    Column("notified_at", TIMESTAMP),
    Column("classification_input_json", String),
    # Video classification columns
    Column("video_classification_score", Float),
    Column("video_classification_label", String),
    Column("video_classification_index", Integer),
    Column("video_classification_timestamp", TIMESTAMP),
    Column("video_classification_status", String),
    Column("video_classification_error", String),
    Column("video_classification_provider", String),
    Column("video_classification_backend", String),
    Column("video_classification_model_id", String),
    Column("video_classification_input_source", String),
    Column("video_classification_diagnostics", String),
    # Who started the capture's video job: automatic analysis, an owner's request or an owner's
    # batch run; NULL on older rows, read as automatic (#1213).
    Column(
        "video_classification_origin",
        String,
        CheckConstraint(
            "video_classification_origin IS NULL OR video_classification_origin IN ('auto', 'manual', 'batch')"
        ),
    ),
    Column("video_result_blocked", Boolean, default=False),
    # Whether the snapshot and video readings name the same bird; NULL when never compared (#804).
    Column(
        "reading_agreement",
        String,
        CheckConstraint("reading_agreement IS NULL OR reading_agreement IN ('agree', 'disagree', 'cannot_compare')"),
    ),
    Column("frigate_status", String, server_default="present"),
    Column("frigate_missing_since", TIMESTAMP),
    Column("frigate_last_checked_at", TIMESTAMP),
    Column("frigate_last_error", String),
    # AI naturalist analysis
    Column("ai_analysis", String),
    Column("ai_analysis_timestamp", TIMESTAMP),
)

# Indices for detections
Index("idx_detections_time", detections.c.detection_time)
Index("idx_detections_species", detections.c.display_name)
Index("idx_detections_hidden", detections.c.is_hidden)
Index(
    "idx_detections_visible_species_time",
    detections.c.is_hidden,
    detections.c.display_name,
    detections.c.detection_time,
    detections.c.held_for_review,
    sqlite_where=text("is_hidden = 0 AND held_for_review = 0 AND TRIM(COALESCE(display_name, '')) != ''"),
)
Index(
    "idx_detections_held_for_review",
    detections.c.detection_time,
    detections.c.id,
    sqlite_where=text("held_for_review = 1"),
)
Index("idx_detections_camera", detections.c.camera_name)
Index("idx_detections_camera_time", detections.c.camera_name, detections.c.detection_time)
Index("idx_detections_scientific", detections.c.scientific_name)
Index("idx_detections_common", detections.c.common_name)
Index("idx_detections_taxa_id", detections.c.taxa_id)
Index("idx_detections_species_id", detections.c.species_id)
Index("idx_detections_frigate_event", detections.c.frigate_event)
Index("idx_detections_video_status", detections.c.video_classification_status)
Index("idx_detections_notified_at", detections.c.notified_at)
Index("idx_detections_frigate_status", detections.c.frigate_status)
# Visit and event lists filter on visibility and order by time, then read the
# columns the list shows. Holding those columns in one index lets SQLite answer
# the list without visiting the table row.
Index(
    "idx_detections_visits_cover",
    detections.c.is_hidden,
    detections.c.detection_time,
    detections.c.id,
    detections.c.camera_name,
    detections.c.frigate_event,
    detections.c.display_name,
    detections.c.category_name,
    detections.c.scientific_name,
    detections.c.common_name,
    detections.c.species_id,
    detections.c.taxa_id,
    detections.c.score,
    detections.c.manual_tagged,
    detections.c.audio_confirmed,
    detections.c.audio_species,
    detections.c.audio_score,
    detections.c.held_for_review,
)

detection_event_bounds = Table(
    "detection_event_bounds",
    metadata,
    Column("frigate_event", String, ForeignKey("detections.frigate_event", ondelete="CASCADE"), primary_key=True),
    Column("start_time", DateTime, nullable=False),
    Column("end_time", DateTime, nullable=False),
    CheckConstraint("end_time >= start_time", name="ck_detection_event_bounds_order"),
)

snapshot_candidate_dismissals = Table(
    "snapshot_candidate_dismissals",
    metadata,
    Column("frigate_event", String, ForeignKey("detections.frigate_event", ondelete="CASCADE"), primary_key=True),
    Column("candidate_id", String, primary_key=True),
    Column("content_identity", String, nullable=False),
)

bird_observations = Table(
    "bird_observations",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("frigate_event", String, ForeignKey("detections.frigate_event", ondelete="CASCADE"), nullable=False),
    Column("bird_index", Integer, nullable=False),
    Column("candidate_id", String, nullable=False),
    Column("clip_variant", String, nullable=False),
    Column("frame_index", Integer, nullable=False),
    Column("crop_box_json", Text, nullable=False),
    Column("detector_confidence", Float),
    Column("species", String, nullable=False),
    Column("classifier_label", String),
    Column("classifier_score", Float, nullable=False),
    Column("manual_species", Boolean, nullable=False, server_default="0"),
    Column("is_hidden", Boolean, nullable=False, server_default="0"),
    Column("created_at", TIMESTAMP, server_default=func.now(), nullable=False),
    Column("updated_at", TIMESTAMP, server_default=func.now(), nullable=False),
    UniqueConstraint("frigate_event", "bird_index", name="uq_bird_observations_event_index"),
)

Index("ix_bird_observations_event", bird_observations.c.frigate_event)
Index("ix_bird_observations_species", bird_observations.c.species)

bird_scan_jobs = Table(
    "bird_scan_jobs",
    metadata,
    Column("frigate_event", String, ForeignKey("detections.frigate_event", ondelete="CASCADE"), primary_key=True),
    Column("generation", String(32), nullable=False),
    Column("candidate_id", String, nullable=False),
    Column("image_ref", String, nullable=False),
    Column("content_sha256", String(64), nullable=False),
    Column("media_version", String, nullable=False),
    Column("clip_variant", String, nullable=False),
    Column("frame_index", Integer, nullable=False),
    Column("status", String, nullable=False),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("created_at", DateTime, nullable=False, server_default=func.now()),
    Column("updated_at", DateTime, nullable=False, server_default=func.now()),
    Column("started_at", DateTime),
    Column("completed_at", DateTime),
    Column("result_count", Integer),
    Column("retained_previous", Boolean, nullable=False, server_default="0"),
    Column("error", String),
    Column("count_status", String(16), nullable=False, server_default="legacy"),
    Column("count_regions_json", Text, nullable=False, server_default="[]"),
    CheckConstraint(
        "count_status IN ('legacy','complete','incomplete','ambiguous','not_measured')",
        name="ck_bird_scan_count_status",
    ),
    CheckConstraint(
        "json_valid(count_regions_json) AND json_type(count_regions_json) = 'array'", name="ck_bird_scan_count_regions"
    ),
    CheckConstraint("status IN ('queued','running','completed','failed')", name="ck_bird_scan_jobs_status"),
    CheckConstraint("revision >= 1", name="ck_bird_scan_jobs_revision"),
    CheckConstraint("result_count IS NULL OR result_count >= 0", name="ck_bird_scan_jobs_count"),
)
Index(
    "ix_bird_scan_jobs_status_created",
    bird_scan_jobs.c.status,
    bird_scan_jobs.c.created_at,
    bird_scan_jobs.c.frigate_event,
)

audio_detections = Table(
    "audio_detections",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("timestamp", TIMESTAMP, nullable=False),
    Column("species", String, nullable=False),
    Column("scientific_name", String),
    Column("confidence", Float, nullable=False),
    Column("sensor_id", String),
    Column("source_event_id", String),
    Column("is_hidden", Boolean, nullable=False, server_default="0"),
    Column("raw_data", String),
    Column("created_at", TIMESTAMP, server_default=func.now()),
    # BirdNET-Go's node, its id for the source (hashed from the stream URL or device) and the
    # source's name on this call, so a rename keeps one source (#1111).
    Column("source_node", String),
    Column("source_id", String),
    Column("source_name", String),
    # Whether the three above have been read from the payload. A release from before them stores
    # calls with the default, and they are read at the next start.
    Column("source_resolved", Boolean, nullable=False, server_default="0"),
)

Index("idx_audio_detections_time", audio_detections.c.timestamp)
Index("idx_audio_detections_sensor", audio_detections.c.sensor_id)
# A species-name lookup returns scientific_name without visiting the row.
Index("idx_audio_detections_species", audio_detections.c.species, audio_detections.c.scientific_name)
Index(
    "idx_audio_detections_source_identity",
    audio_detections.c.source_node,
    audio_detections.c.source_id,
    audio_detections.c.source_name,
    audio_detections.c.is_hidden,
    audio_detections.c.timestamp,
)
Index(
    "idx_audio_detections_source_pending",
    audio_detections.c.id,
    sqlite_where=audio_detections.c.source_resolved == 0,
)
Index("uq_audio_detections_source_event_id", audio_detections.c.source_event_id, unique=True)

leaderboard_analyses = Table(
    "leaderboard_analyses",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("config_key", String, nullable=False, unique=True),
    Column("config_json", String, nullable=False),
    Column("analysis", String, nullable=False),
    Column("analysis_timestamp", TIMESTAMP, nullable=False),
    Column("created_at", TIMESTAMP, server_default=func.now(), nullable=False),
)

ai_conversation_turns = Table(
    "ai_conversation_turns",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("frigate_event", String, nullable=False),
    Column("role", String, nullable=False),  # 'user' | 'assistant'
    Column("content", String, nullable=False),
    Column("created_at", TIMESTAMP, server_default=func.now(), nullable=False),
)

Index("idx_ai_conversation_event", ai_conversation_turns.c.frigate_event)
Index("idx_ai_conversation_created", ai_conversation_turns.c.created_at)

classification_feedback = Table(
    "classification_feedback",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("created_at", TIMESTAMP, server_default=func.now(), nullable=False),
    Column("frigate_event", String),
    Column("camera_name", String, nullable=False),
    Column("model_id", String, nullable=False),
    Column("predicted_label", String, nullable=False),
    Column("corrected_label", String, nullable=False),
    Column("predicted_score", Float),
    Column("source", String, server_default="manual_tag", nullable=False),
)

Index(
    "idx_classification_feedback_camera_model_time",
    classification_feedback.c.camera_name,
    classification_feedback.c.model_id,
    classification_feedback.c.created_at,
)
Index(
    "idx_classification_feedback_camera_model_predicted_time",
    classification_feedback.c.camera_name,
    classification_feedback.c.model_id,
    classification_feedback.c.predicted_label,
    classification_feedback.c.created_at,
)
Index(
    "idx_classification_feedback_event_source",
    classification_feedback.c.frigate_event,
    classification_feedback.c.source,
)
Index(
    "idx_classification_feedback_source",
    classification_feedback.c.source,
    classification_feedback.c.camera_name,
    classification_feedback.c.model_id,
)

taxonomy_cache = Table(
    "taxonomy_cache",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("scientific_name", String, nullable=False, unique=True),
    Column("common_name", String),
    Column("taxa_id", Integer),
    Column("is_not_found", Boolean, server_default="0"),
    Column("thumbnail_url", String),
    Column("last_updated", TIMESTAMP, server_default=func.now()),
)

# Indices for taxonomy_cache
Index("idx_taxonomy_scientific", taxonomy_cache.c.scientific_name)
Index("idx_taxonomy_common", taxonomy_cache.c.common_name)

oauth_tokens = Table(
    "oauth_tokens",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("provider", String, nullable=False),  # 'gmail', 'outlook', etc.
    Column("email", String, nullable=False),  # User's email address
    Column("access_token", String, nullable=False),  # OAuth access token
    Column("refresh_token", String, nullable=True),  # OAuth refresh token
    Column("token_type", String, nullable=True),  # Usually 'Bearer'
    Column("expires_at", TIMESTAMP, nullable=True),  # Token expiration timestamp
    Column("scope", String, nullable=True),  # OAuth scopes granted
    Column("created_at", TIMESTAMP, server_default=func.now(), nullable=False),
    Column("updated_at", TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False),
)

# Indices for oauth_tokens
Index("ix_oauth_tokens_provider", oauth_tokens.c.provider)
Index("ix_oauth_tokens_email", oauth_tokens.c.email)

video_share_links = Table(
    "video_share_links",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("token_hash", String, nullable=False, unique=True),
    Column("frigate_event", String, nullable=False),
    Column("created_by", String, nullable=True),
    Column("watermark_label", String, nullable=True),
    Column("created_at", TIMESTAMP, server_default=func.now(), nullable=False),
    Column("expires_at", TIMESTAMP, nullable=False),
    Column("revoked", Boolean, server_default="0", nullable=False),
)

Index("ix_video_share_links_token_hash", video_share_links.c.token_hash)
Index("ix_video_share_links_event", video_share_links.c.frigate_event)
Index("ix_video_share_links_expires_at", video_share_links.c.expires_at)

species_info_cache = Table(
    "species_info_cache",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("species_name", String, nullable=False),
    Column("language", String, nullable=False, server_default="en"),
    Column("title", String),
    Column("taxa_id", Integer),
    Column("source", String),
    Column("source_url", String),
    Column("summary_source", String),
    Column("summary_source_url", String),
    Column("description", String),
    Column("extract", String),
    Column("thumbnail_url", String),
    Column("wikipedia_url", String),
    Column("scientific_name", String),
    Column("conservation_status", String),
    Column("cached_at", TIMESTAMP, server_default=func.now()),
    # The description was accepted as this taxon's when it was fetched; see reference_identity.
    Column("identity_checked", Boolean, server_default="0", nullable=False),
)

Index("idx_species_info_name", species_info_cache.c.species_name)
Index("idx_species_info_taxa_id", species_info_cache.c.taxa_id)
Index("uq_species_info_name_lang", species_info_cache.c.species_name, species_info_cache.c.language, unique=True)

taxonomy_translations = Table(
    "taxonomy_translations",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    # Note: no FK constraint here. taxa_id is sourced from external providers (e.g. iNaturalist/eBird)
    # and the cache tables are intentionally allowed to exist independently to avoid upgrade breakage.
    Column("taxa_id", Integer, nullable=False),
    Column("language_code", String(5), nullable=False),
    Column("common_name", String, nullable=False),
    UniqueConstraint("taxa_id", "language_code", name="uq_taxa_lang"),
)

Index("idx_taxonomy_trans_taxa", taxonomy_translations.c.taxa_id)
Index("idx_taxonomy_trans_lang", taxonomy_translations.c.language_code)

species_daily_rollup = Table(
    "species_daily_rollup",
    metadata,
    Column("rollup_date", Date, nullable=False),
    Column("canonical_key", String, nullable=False),
    Column("display_name", String, nullable=False),
    Column("scientific_name", String),
    Column("common_name", String),
    Column("taxa_id", Integer),
    Column("detection_count", Integer, nullable=False),
    Column("camera_count", Integer, nullable=False),
    Column("avg_confidence", Float),
    Column("max_confidence", Float),
    Column("min_confidence", Float),
    Column("first_seen", TIMESTAMP),
    Column("last_seen", TIMESTAMP),
    PrimaryKeyConstraint("rollup_date", "canonical_key", name="pk_species_daily_rollup"),
)

Index("idx_species_rollup_date", species_daily_rollup.c.rollup_date)
Index("idx_species_rollup_canonical", species_daily_rollup.c.canonical_key)
Index("idx_species_rollup_display", species_daily_rollup.c.display_name)

# Durable daily totals (#949): the only copy of the counts for days cleanup has removed.
daily_totals_tracking = Table(
    "daily_totals_tracking",
    metadata,
    Column("id", Integer, CheckConstraint("id = 1"), primary_key=True),
    Column("started_at", TIMESTAMP, nullable=False),
)

daily_totals_days = Table(
    "daily_totals_days",
    metadata,
    Column("day", Date, primary_key=True),
    Column("sealed_at", TIMESTAMP, nullable=False),
    Column("complete", Integer, CheckConstraint("complete IN (0, 1)"), nullable=False),
)

species_daily_totals = Table(
    "species_daily_totals",
    metadata,
    Column("day", Date, ForeignKey("daily_totals_days.day", ondelete="CASCADE"), nullable=False),
    Column("species_key", String, nullable=False),
    Column("species_id", Integer),
    Column("taxa_id", Integer),
    Column("scientific_name", String),
    Column("common_name", String),
    Column("display_name", String, nullable=False),
    Column("capture_count", Integer, CheckConstraint("capture_count > 0"), nullable=False),
    Column("visit_count", Integer, nullable=False),
    CheckConstraint("visit_count >= 0 AND visit_count <= capture_count"),
    PrimaryKeyConstraint("day", "species_key", name="pk_species_daily_totals"),
)

Index("idx_species_daily_totals_species", species_daily_totals.c.species_key, species_daily_totals.c.day)

lost_captures = Table(
    "lost_captures",
    metadata,
    Column("frigate_event", String, primary_key=True),
    Column("detection_time", TIMESTAMP, nullable=False),
    Column("species_key", String, nullable=False),
    Column("species_id", Integer),
    Column("taxa_id", Integer),
    Column("scientific_name", String),
    Column("common_name", String),
    Column("display_name", String, nullable=False),
    Column("lost_at", TIMESTAMP, nullable=False),
)

Index("idx_lost_captures_time", lost_captures.c.detection_time)

# The captures that were held for review when their day was sealed (#1389), and the species_key that
# day's totals now count each under. NULL means that the totals leave it out.
sealed_day_captures = Table(
    "sealed_day_captures",
    metadata,
    Column("detection_id", Integer, ForeignKey("detections.id", ondelete="CASCADE"), primary_key=True),
    Column("day", Date, ForeignKey("daily_totals_days.day", ondelete="CASCADE"), nullable=False),
    Column("species_key", String),
)


detection_favorites = Table(
    "detection_favorites",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("detection_id", Integer, ForeignKey("detections.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("created_by", String, nullable=True),
    Column("created_at", TIMESTAMP, server_default=func.now(), nullable=False),
    # The archive's state per asset (#178): pending, durable, unavailable, failed.
    Column("archive_snapshot_state", String, nullable=False, server_default="pending"),
    Column("archive_clip_state", String, nullable=False, server_default="pending"),
    Column("archive_bytes", Integer, nullable=False, server_default="0"),
    Column("archive_attempts", Integer, nullable=False, server_default="0"),
    Column("archive_error", String, nullable=True),
    Column("archived_at", TIMESTAMP, nullable=True),
    Column("archive_updated_at", TIMESTAMP, nullable=True),
)

Index("idx_detection_favorites_detection_id", detection_favorites.c.detection_id)
Index("idx_detection_favorites_created_at", detection_favorites.c.created_at)

# Heartbeats written on a fixed interval. A stretch with no rows is a stretch where
# the application was not running, which is how the About page reports availability.
health_samples = Table(
    "health_samples",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("sampled_at", TIMESTAMP, nullable=False),
    Column("instance_id", String, nullable=False),
    Column("created_at", TIMESTAMP, server_default=func.now()),
)

Index("idx_health_samples_sampled_at", health_samples.c.sampled_at)

# Feeder refills (#946): markers beside the detection history that explain a jump in visits. An
# automation's own event id is unique, so the same event sent twice is one refill.
feeder_refills = Table(
    "feeder_refills",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("refilled_at", TIMESTAMP, nullable=False),
    Column("camera_name", String, nullable=True),
    Column("source", String, nullable=False),
    Column("note", String, nullable=True),
    Column("source_event_id", String, nullable=True),
    Column("created_at", TIMESTAMP, nullable=False),
    UniqueConstraint("source_event_id", name="uq_feeder_refills_source_event_id"),
    CheckConstraint("source IN ('manual','api','mqtt')", name="ck_feeder_refills_source"),
    sqlite_autoincrement=True,
)

Index("idx_feeder_refills_refilled_at", feeder_refills.c.refilled_at)

# Retrying an event that fell inside the cooldown still means the same trip after the cooldown ends.
feeder_refill_event_aliases = Table(
    "feeder_refill_event_aliases",
    metadata,
    Column("source_event_id", String, primary_key=True, nullable=False),
    Column("refill_id", Integer, ForeignKey("feeder_refills.id", ondelete="CASCADE"), nullable=False),
)

Index("idx_feeder_refill_event_aliases_refill_id", feeder_refill_event_aliases.c.refill_id)

# The event ids of deleted refills, newest kept, so a retained MQTT message cannot record one again.
feeder_refill_deleted_events = Table(
    "feeder_refill_deleted_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("source_event_id", String, nullable=False),
    Column("deleted_at", TIMESTAMP, nullable=False),
    UniqueConstraint("source_event_id", name="uq_feeder_refill_deleted_events_source_event_id"),
    sqlite_autoincrement=True,
)
