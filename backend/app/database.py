import os
import sys
import sqlite3
import tempfile
import asyncio
import time
import weakref
import aiosqlite
import structlog
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from contextlib import asynccontextmanager, contextmanager, closing, suppress
from contextvars import ContextVar
from collections.abc import Callable, Coroutine
from types import CodeType
from typing import Any, Optional, ParamSpec, TypeVar
from app.utils.system_stats import get_process_uid_gid

log = structlog.get_logger()

_P = ParamSpec("_P")
_R = TypeVar("_R")

DEFAULT_DB_POOL_SIZE = int(os.environ.get("DB_POOL_SIZE", "5"))
MIN_DB_CACHE_SIZE_KB = 2000
MAX_DB_CACHE_SIZE_KB = 262144


def _parse_db_cache_size_kb(raw: Optional[str]) -> int:
    try:
        parsed = int(raw) if raw is not None and raw.strip() else 64000
    except ValueError:
        parsed = 64000
    return max(MIN_DB_CACHE_SIZE_KB, min(MAX_DB_CACHE_SIZE_KB, parsed))


DEFAULT_DB_CACHE_SIZE_KB = _parse_db_cache_size_kb(os.environ.get("DB_CACHE_SIZE_KB"))
DEFAULT_DB_BUSY_TIMEOUT_MS = int(os.environ.get("DB_BUSY_TIMEOUT_MS", "30000"))
DB_POOL_SLOW_ACQUIRE_WARN_MS = float(os.environ.get("DB_POOL_SLOW_ACQUIRE_WARN_MS", "250"))
# Window (seconds) over which `acquire_wait_max_ms` reflects recent waits.
# A single slow acquire during a burst must not pin health status to
# `degraded` indefinitely — it should age out of the live signal.
DB_POOL_WAIT_WINDOW_SECONDS = float(os.environ.get("DB_POOL_WAIT_WINDOW_SECONDS", "300"))
# Hard cap on in-memory samples to bound memory under sustained load.
DB_POOL_WAIT_SAMPLE_CAP = int(os.environ.get("DB_POOL_WAIT_SAMPLE_CAP", "4096"))
# A pooled connection exists to run statements, not to be carried through
# network calls or inference. Anything holding one for longer than this is
# almost certainly doing work that does not need it, and on a five-connection
# pool a handful of such holds starve every other request.
DB_POOL_SLOW_HOLD_WARN_MS = float(os.environ.get("DB_POOL_SLOW_HOLD_WARN_MS", "1000"))
# Upper bound on waiting for a connection. It exists to turn an unbounded hang
# into a diagnosable failure, not to shed load, so it is deliberately generous:
# a writer blocked on the database lock holds its connection for up to
# `busy_timeout`, and a deadline at or below that would refuse requests that
# were about to be served. `0` disables the deadline entirely, for an owner on
# slow hardware who would rather be served late than refused.
DB_POOL_ACQUIRE_TIMEOUT_SECONDS = float(
    os.environ.get("DB_POOL_ACQUIRE_TIMEOUT_SECONDS", str((DEFAULT_DB_BUSY_TIMEOUT_MS / 1000.0) * 2))
)
DEFAULT_PRE_MIGRATION_BACKUP_RETENTION = max(
    1,
    int(os.environ.get("DB_PRE_MIGRATION_BACKUP_RETENTION", "10")),
)


def _is_testing() -> bool:
    # PYTEST_CURRENT_TEST is only set while a test is executing (not during collection/import).
    return "pytest" in sys.modules or bool(os.getenv("PYTEST_CURRENT_TEST")) or os.getenv("YA_WAMF_TESTING") == "1"


def _get_db_path() -> str:
    env_path = os.environ.get("DB_PATH")
    if env_path:
        return env_path
    # Default to a writable location during tests to avoid hangs if /data isn't mounted.
    if _is_testing():
        return "/tmp/yawamf-test.db"
    return "/data/speciesid.db"


def get_db_path_diagnostics() -> dict:
    """Return non-fatal DB path diagnostics for startup logging."""
    db_path = _get_db_path()
    parent = Path(db_path).expanduser().resolve().parent
    exists = parent.exists()
    writable = os.access(parent, os.W_OK | os.X_OK) if exists else False
    return {
        "db_path": db_path,
        "parent": str(parent),
        "parent_exists": exists,
        "parent_writable": writable,
        "process_uid_gid": get_process_uid_gid(),
    }


def _assert_db_path_writable(db_path: str) -> None:
    """Fail fast with a clear error if DB directory is not writable."""
    parent = Path(db_path).expanduser().resolve().parent
    if not parent.exists():
        raise RuntimeError(
            f"DB_PATH directory does not exist: {parent}. Set DB_PATH to a writable location (current: {db_path})."
        )

    # Explicitly check directory access before sqlite connect so errors are actionable.
    if not os.access(parent, os.W_OK | os.X_OK):
        try:
            st = parent.stat()
            mode = oct(st.st_mode & 0o777)
            owner = f"{st.st_uid}:{st.st_gid}"
        except Exception:
            mode = "unknown"
            owner = "unknown"
        raise RuntimeError(
            "DB_PATH directory is not writable by current process: "
            f"path={parent} owner={owner} mode={mode} process_uid_gid={get_process_uid_gid() or 'unavailable'}. "
            f"Set DB_PATH to a writable location (current: {db_path})."
        )

    # Probe write permission with a temporary file to catch FS/userns edge cases.
    probe = parent / ".yawamf_write_probe.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except Exception as e:
        raise RuntimeError(
            "DB_PATH directory exists but write probe failed: "
            f"path={parent} process_uid_gid={get_process_uid_gid() or 'unavailable'} error={e}. "
            f"Set DB_PATH to a writable location (current: {db_path})."
        ) from e


REQUIRED_COLUMNS = {
    "detections": {
        "classification_input_json",
        "video_classification_error",
        "video_classification_provider",
        "video_classification_backend",
        "video_classification_model_id",
        "video_classification_input_source",
        "video_classification_diagnostics",
        "ai_analysis",
        "ai_analysis_timestamp",
        "manual_tagged",
        "notified_at",
        "weather_cloud_cover",
        "weather_wind_speed",
        "weather_wind_direction",
        "weather_precipitation",
        "weather_rain",
        "weather_snowfall",
        "illuminance_lux",
        "reading_agreement",
        "frigate_status",
        "frigate_missing_since",
        "frigate_last_checked_at",
        "frigate_last_error",
    },
    "taxonomy_cache": {
        "thumbnail_url",
    },
    "detection_initial_classifications": {
        "classification_input_json",
        "detection_id",
        "category_name",
        "display_name",
        "scientific_name",
        "common_name",
        "score",
        "detection_index",
        "model_artifact_id",
        "model_output_index",
        "label_source",
    },
    "detection_species_choices": {
        "detection_id",
        "category_name",
        "display_name",
        "scientific_name",
        "common_name",
    },
}


def _prune_pre_migration_backups(database: Path, retention: int, *, newest: Path | None = None) -> None:
    backups = sorted(
        database.parent.glob(f"{database.stem}.pre-migration-*{database.suffix}"),
        # Keep the snapshot just published even if an older restore point has
        # a future timestamp (clock correction or a restored filesystem).
        key=lambda path: (path == newest, path.name),
        reverse=True,
    )
    removed = 0
    for stale_backup in backups[max(1, retention) :]:
        try:
            stale_backup.unlink()
            removed += 1
        except OSError as error:
            log.warning(
                "Could not remove stale pre-migration database backup",
                backup_path=str(stale_backup),
                error=str(error),
            )
    if removed:
        log.info(
            "Stale pre-migration database backups removed",
            removed_count=removed,
            retained_count=min(len(backups), max(1, retention)),
        )


def _backup_db(
    db_path: str,
    *,
    retention: int = DEFAULT_PRE_MIGRATION_BACKUP_RETENTION,
) -> Optional[str]:
    """
    Snapshot SQLite, including committed WAL data, into an atomic restore point.

    Called before running migrations so users have a restore point when
    switching between image versions (e.g. live ↔ dev).  Successful backups
    are pruned to the configured retention count.  Returns the backup path on
    success, None if the DB does not exist yet or the copy fails (non-fatal —
    a missing backup is better than blocking startup).
    """
    src = Path(db_path)
    if not src.exists():
        return None
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    try:
        # The backup API takes a consistent snapshot while another connection
        # writes. A raw file copy loses WAL rows and can copy torn database pages.
        with tempfile.NamedTemporaryFile(
            prefix=f".{src.stem}.backup-", suffix=".partial", dir=src.parent, delete=False
        ) as staging:
            partial = Path(staging.name)
        dst = src.with_name(f"{src.stem}.pre-migration-{ts}-{partial.stem.rsplit('-', 1)[-1]}{src.suffix}")
        try:
            deadline = time.monotonic() + 30.0

            def check_deadline(_status: int, _remaining: int, _total: int) -> None:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Pre-migration SQLite backup exceeded 30 seconds")

            with (
                closing(sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=1.0)) as source,
                closing(sqlite3.connect(partial)) as target,
            ):
                source.backup(target, pages=256, progress=check_deadline, sleep=0.05)
                if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise sqlite3.DatabaseError("Pre-migration backup integrity check failed")
            # Publish only a complete, checked snapshot on the same filesystem.
            # Close all handles first so this also works on Windows.
            with open(partial, "r+b") as completed:
                os.fsync(completed.fileno())
            os.replace(partial, dst)
        finally:
            partial.unlink(missing_ok=True)
        log.info("Pre-migration database backup created", backup_path=str(dst))
        _prune_pre_migration_backups(src, retention, newest=dst)
        return str(dst)
    except Exception as e:
        log.warning("Could not create pre-migration database backup", error=str(e))
        return None


def _resolve_catalog_db_path(db_path: str | None = None) -> Path:
    """Resolve the paired species catalogue SQLite path alongside the main database."""
    configured = os.environ.get("SPECIES_CATALOG_PATH")
    if configured:
        return Path(configured)
    if db_path:
        return Path(db_path).expanduser().parent / "species_catalog.db"
    return Path("/data/species_catalog.db")


def _backup_catalog_db(
    db_path: str | None = None,
    *,
    retention: int = DEFAULT_PRE_MIGRATION_BACKUP_RETENTION,
) -> Optional[str]:
    """Snapshot the paired species_catalog.db before migrations so owner species renames are protected."""
    catalog_path = _resolve_catalog_db_path(db_path)
    if not catalog_path.is_file():
        return None
    if db_path and catalog_path.resolve() == Path(db_path).expanduser().resolve():
        return None
    return _backup_db(str(catalog_path), retention=retention)


def _load_alembic_script(backend_dir: str, ini_filename: str = "alembic.ini") -> Any:
    """Load Alembic's ScriptDirectory resolving relative script_location against ``backend_dir``."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(os.path.join(backend_dir, ini_filename))
    script_location = cfg.get_main_option("script_location")
    if script_location and not os.path.isabs(script_location):
        cfg.set_main_option("script_location", os.path.join(backend_dir, script_location))
    return ScriptDirectory.from_config(cfg)


def _has_pending_migrations_for_ini(backend_dir: str, db_path: str, ini_filename: str = "alembic.ini") -> bool:
    """Return True when Alembic has pending migrations to apply to ``db_path``.

    Avoids creating a full SQLite pre-migration snapshot on every container
    restart when the database is already at Alembic head (or ahead of this
    image's revision graph on a rollback, where Alembic will not modify the
    database and taking a new snapshot would prune older restore points).
    Fails closed (returns True) on any unexpected state so data safety is
    always preserved.
    """
    src = Path(db_path)
    if not src.exists():
        return True
    try:
        script = _load_alembic_script(backend_dir, ini_filename=ini_filename)
        expected_heads = set(script.get_heads())
        if len(expected_heads) != 1:
            return True
        known = {rev.revision for rev in script.walk_revisions()}
    except Exception as error:
        log.warning("Could not inspect Alembic heads before backup; assuming migrations pending", error=str(error))
        return True

    try:
        with closing(sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=1.0)) as conn:
            rows = conn.execute("SELECT version_num FROM alembic_version").fetchall()
    except sqlite3.OperationalError:
        # Missing alembic_version table (fresh or pre-Alembic legacy DB) -> migrations pending.
        return True
    except Exception as error:
        log.warning("Could not inspect alembic_version before backup; assuming migrations pending", error=str(error))
        return True

    db_versions = {row[0] for row in rows if row and row[0]}
    if not db_versions:
        return True
    if db_versions == expected_heads:
        return False
    if not db_versions.issubset(known):
        # Rolled-forward DB running on an older image: Alembic cannot apply
        # any migration here, and creating a backup would prune real restore points.
        return False
    return True


def _has_pending_migrations(backend_dir: str, db_path: str) -> bool:
    """Return True when the main speciesid.db Alembic stream has pending migrations."""
    return _has_pending_migrations_for_ini(backend_dir, db_path, ini_filename="alembic.ini")


def _has_pending_catalog_migrations(catalog_path: str, backend_dir: str | None = None) -> bool:
    """Return True when the species_catalog.db Alembic stream has pending migrations."""
    resolved_backend_dir = backend_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return _has_pending_migrations_for_ini(resolved_backend_dir, catalog_path, ini_filename="alembic_catalog.ini")


def _db_is_ahead_of_codebase(db_versions: set, backend_dir: str) -> bool:
    """
    Return True when the database's current revision is not reachable from
    the codebase's migration tree.  This is the "rolled-forward then reverted"
    scenario: a user ran the dev image (which applied new migrations) and has
    now switched back to the live image, which doesn't know those revisions.
    """
    try:
        script = _load_alembic_script(backend_dir)
        known = {rev.revision for rev in script.walk_revisions()}
        return bool(db_versions and not db_versions.issubset(known))
    except Exception:
        return False


async def _verify_schema(backend_dir: str, db_path: str) -> None:
    script = _load_alembic_script(backend_dir)
    expected_heads = set(script.get_heads())
    if len(expected_heads) > 1:
        log.error(
            "Multiple Alembic heads detected; merge required",
            expected_heads=sorted(expected_heads),
        )
        raise RuntimeError("Multiple Alembic heads detected; merge required")

    async with aiosqlite.connect(db_path) as db:
        try:
            async with db.execute("SELECT version_num FROM alembic_version") as cursor:
                rows = await cursor.fetchall()
        except Exception as e:
            log.error("Missing alembic_version table", error=str(e))
            raise RuntimeError("Missing alembic_version table") from e

        db_versions = {row[0] for row in rows if row and row[0]}

        if db_versions != expected_heads:
            # Distinguish "ahead" (downgrade scenario) from genuinely broken.
            if _db_is_ahead_of_codebase(db_versions, backend_dir):
                log.warning(
                    "Database schema is ahead of this image version — "
                    "the database was previously migrated by a newer build "
                    "(e.g. the dev image).  The extra schema is additive and "
                    "this image can run safely, but some newer features will "
                    "not be available.  To fully restore, either upgrade back "
                    "to the newer image or restore from the pre-migration "
                    "backup (speciesid.db.pre-migration-*.db) created before "
                    "the last migration run.",
                    db_versions=sorted(db_versions),
                    expected_heads=sorted(expected_heads),
                )
                # Do not raise — additive schema is backwards-compatible with
                # SQLite; live code that does not reference the new columns
                # continues to function correctly.
                return
            log.error(
                "Database schema is not at Alembic head",
                db_versions=sorted(db_versions),
                expected_heads=sorted(expected_heads),
            )
            raise RuntimeError("Database schema is not at Alembic head")

        for table, required in REQUIRED_COLUMNS.items():
            async with db.execute(f"PRAGMA table_info({table})") as cursor:
                columns = {row[1] for row in await cursor.fetchall()}
            missing = sorted(required - columns)
            if missing:
                log.error(
                    "Database schema missing required columns",
                    table=table,
                    missing=missing,
                )
                raise RuntimeError(f"Database schema missing columns: {missing}")


# How many rows of each index are read to measure it. SQLite suggests 100 to 1,000.
STATISTICS_SAMPLE_ROWS = 400
# Lists, without running them, the ANALYZE statements SQLite would run over every table (0x10000) that
# was never measured or is now ten times larger or smaller (0x02). 0x01 asks for the list.
LIST_OUTDATED_STATISTICS = "PRAGMA optimize=0x10003"

# Set while a task is doing work that cannot be retried if it is refused. The
# acquire deadline is skipped for such a task: it exists to stop an HTTP request
# hanging behind a browser that has already given up, and an ingest task has no
# one waiting. Making it wait delays a write; refusing it destroys one.
_durable_work: ContextVar[bool] = ContextVar("db_durable_work", default=False)


@contextmanager
def durable_work():
    """Mark this task's database work as something that must not be dropped.

    Ingesting a Frigate event is the case that matters: the event is delivered
    once, and `process_mqtt_message` logs and returns on any exception, so a
    refused connection is a detection lost for good.

    This rides on the task context rather than a parameter threaded through the
    event processor, the detection service and the repositories, because a
    guarantee that has to be passed by hand through four layers is one missed
    argument away from silent data loss. Child tasks inherit it.
    """
    token = _durable_work.set(True)
    try:
        yield
    finally:
        _durable_work.reset(token)


# How many connections the current task already holds. A task that holds one and
# asks for another is the shape that deadlocked reclassification: with enough
# such callers, every connection is held by someone waiting for one only another
# waiter can release.
_acquire_depth: ContextVar[int] = ContextVar("db_acquire_depth", default=0)
_acquire_label: ContextVar[Optional[str]] = ContextVar("db_acquire_label", default=None)


def is_durable_work() -> bool:
    """Whether the current task is marked as work that must not be dropped."""
    return _durable_work.get()


class DatabasePoolTimeout(Exception):
    """No connection became available before the acquire deadline.

    Carries what was holding the pool longest, because the useful question when
    this fires is never "who waited" but "what would not let go".
    """


class DatabasePool:
    """Simple connection pool for aiosqlite.

    SQLite benefits from connection reuse but has limited write concurrency.
    This pool maintains a small number of connections (default: 5) with
    WAL mode enabled for better concurrent read performance.
    """

    def __init__(
        self,
        database_path: str,
        pool_size: int = DEFAULT_DB_POOL_SIZE,
        cache_size_kb: int = DEFAULT_DB_CACHE_SIZE_KB,
    ):
        self.database_path = database_path
        self.pool_size = pool_size
        self.cache_size_kb = max(MIN_DB_CACHE_SIZE_KB, min(MAX_DB_CACHE_SIZE_KB, int(cache_size_kb)))
        self._pool: asyncio.Queue = asyncio.Queue(maxsize=pool_size)
        self._all_connections: set[aiosqlite.Connection] = set()
        self._initialized = False
        # Connections still planning with the statistics they read when they opened.
        self._on_old_statistics: weakref.WeakSet[aiosqlite.Connection] = weakref.WeakSet()
        # Counts closings, so work that began before one can tell.
        self._closings = 0
        # Connections being closed now, so a second closer joins the first.
        self._closing_now: dict[aiosqlite.Connection, asyncio.Task[None]] = {}
        self._lock = asyncio.Lock()
        self._acquire_count = 0
        self._slow_acquire_count = 0
        self._acquire_wait_lifetime_max_ms = 0.0
        # Rolling samples of (monotonic_ts, waited_ms). Older entries age out
        # of the live windowed max so one slow acquire doesn't degrade health
        # forever. Bounded by DB_POOL_WAIT_SAMPLE_CAP for memory safety.
        self._wait_samples: deque[tuple[float, float]] = deque(maxlen=DB_POOL_WAIT_SAMPLE_CAP)
        self._acquire_timeouts = 0
        # How long callers keep a connection once they have it. Acquire wait is
        # the symptom of an exhausted pool; hold time is the cause, and without
        # it diagnostics can report a 17-second stall while naming nothing.
        self._hold_samples: deque[tuple[float, float]] = deque(maxlen=DB_POOL_WAIT_SAMPLE_CAP)
        self._hold_lifetime_max_ms = 0.0
        self._slow_hold_count = 0
        self._slow_hold_last_label: Optional[str] = None
        # id(conn) -> (checked_out_at_monotonic, label). Keyed on identity
        # because aiosqlite connections are not hashable by value.
        self._checked_out: dict[int, tuple[float, str]] = {}
        self._nested_acquires = 0
        self._nested_acquire_warned: set = set()
        self._last_nested_acquire_label: Optional[str] = None

    async def _create_connection(self) -> aiosqlite.Connection:
        """Create a new database connection with optimal settings."""
        conn = await aiosqlite.connect(
            self.database_path,
            timeout=max(1.0, DEFAULT_DB_BUSY_TIMEOUT_MS / 1000.0),
            check_same_thread=False,  # Required for connection pool
        )
        # Enable WAL mode for better concurrency
        await conn.execute("PRAGMA journal_mode=WAL;")
        await conn.execute("PRAGMA synchronous=NORMAL;")
        await conn.execute("PRAGMA foreign_keys=ON;")
        await conn.execute(f"PRAGMA busy_timeout={DEFAULT_DB_BUSY_TIMEOUT_MS};")
        # Optimize for read-heavy workloads (default 64 MB per connection; tunable via DB_CACHE_SIZE_KB)
        await conn.execute(f"PRAGMA cache_size=-{self.cache_size_kb};")
        await conn.execute("PRAGMA temp_store=MEMORY;")
        await conn.commit()
        self._all_connections.add(conn)
        return conn

    async def initialize(self):
        """Initialize the connection pool."""
        async with self._lock:
            if self._initialized:
                return

            log.info("Initializing database connection pool", pool_size=self.pool_size, db_path=self.database_path)

            # Create initial pool of connections
            for _ in range(self.pool_size):
                conn = await self._create_connection()
                await self._pool.put(conn)

            self._initialized = True
            log.info("Database connection pool initialized")

    async def acquire(self, label: Optional[str] = None) -> aiosqlite.Connection:
        """Acquire a connection from the pool.

        `label` identifies the caller so a stall can name what is holding the
        pool rather than only how long the queue waited.
        """
        if not self._initialized:
            await self.initialize()

        # Get connection from pool (waits if none available)
        started = time.monotonic()
        depth = _acquire_depth.get()
        if depth:
            self._nested_acquires += 1
            self._last_nested_acquire_label = label
            # Name the holder, and say it once per unique pair: the detector is
            # for finding the call site, and repeating it every request buries
            # actual errors. The counter still counts every occurrence.
            outer = _acquire_label.get()
            pair = (outer, label)
            if pair not in self._nested_acquire_warned:
                self._nested_acquire_warned.add(pair)
                log.warning(
                    "Nested DB connection acquire",
                    outer_held_by=outer,
                    nested_by=label,
                    depth=depth + 1,
                    pool_size=self.pool_size,
                )
        # An unbounded wait is only safe while holding nothing. A durable task
        # that already holds a connection must still take the deadline: hanging
        # here stops ingest for good and loses every later detection, where
        # failing this one acquire loses at most the event in hand.
        timeout = 0.0 if (_durable_work.get() and not depth) else DB_POOL_ACQUIRE_TIMEOUT_SECONDS
        try:
            if timeout and timeout > 0:
                conn = await asyncio.wait_for(self._pool.get(), timeout=timeout)
            else:
                conn = await self._pool.get()
        except asyncio.TimeoutError:
            self._acquire_timeouts += 1
            holder_label, holder_ms = self._longest_active_hold()
            log.error(
                "DB pool acquire timed out",
                waited_seconds=round(time.monotonic() - started, 1),
                pool_size=self.pool_size,
                checked_out=len(self._checked_out),
                requested_by=label,
                longest_hold_label=holder_label,
                longest_hold_ms=round(holder_ms, 1),
            )
            raise DatabasePoolTimeout(
                f"No database connection became available within {timeout:g}s "
                f"(pool_size={self.pool_size}). Longest holder: "
                f"{holder_label or 'unknown'} for {holder_ms / 1000.0:.1f}s."
            ) from None
        waited_ms = (time.monotonic() - started) * 1000.0
        self._checked_out[id(conn)] = (time.monotonic(), label or "unlabelled")
        self._acquire_count += 1
        self._record_wait_sample(waited_ms)
        if waited_ms >= DB_POOL_SLOW_ACQUIRE_WARN_MS:
            self._slow_acquire_count += 1
            log.warning(
                "Slow DB pool acquire",
                waited_ms=round(waited_ms, 1),
                queue_available=self._pool.qsize(),
                pool_size=self.pool_size,
                busy_timeout_ms=DEFAULT_DB_BUSY_TIMEOUT_MS,
            )
        return conn

    async def release(self, conn: aiosqlite.Connection, hold_ms: Optional[float] = None):
        """Release a connection back to the pool.

        `hold_ms` overrides the measured hold and exists for tests; normal
        callers let the pool measure it. Recorded before the connection is
        handed back so a corrupt-connection replacement cannot lose the sample.
        """
        self._record_hold_sample(conn, hold_ms=hold_ms)

        # A closing pool takes back every connection first, checked out or not. One it no longer
        # owns is only closed: handing it back would leave a closed connection in the pool, and
        # replacing it would open one that nothing will ever close, or wait for ever on a pool
        # that has been opened again and is full.
        if conn in self._all_connections:
            try:
                # Rollback any uncommitted transactions
                await conn.rollback()
                if conn in _interrupted_connections:
                    await conn.execute_fetchall("SELECT 1")
                    _interrupted_connections.discard(conn)
                if conn in self._on_old_statistics:
                    # Reads the schema and its statistics again. `ANALYZE sqlite_schema` would too,
                    # but it waits for the write lock and fails while another connection is saving.
                    await conn.execute_fetchall("PRAGMA writable_schema=RESET")
                    self._on_old_statistics.discard(conn)
            except Exception as e:
                if conn in self._all_connections:
                    if conn in _interrupted_connections:
                        log.info("Replacing a connection its cancelled read left interrupted")
                    else:
                        log.warning("Discarding corrupt connection", error=str(e))
                    closings = self._closings
                    self._all_connections.discard(conn)
                    await self._close_quietly(conn)
                    replacement = await self._create_connection()
                    if closings == self._closings:
                        self._pool.put_nowait(replacement)
                    else:
                        self._all_connections.discard(replacement)
                        await self._close_quietly(replacement)
                    return
            # Nothing may wait between this check and the connection going back.
            if conn in self._all_connections:
                self._pool.put_nowait(conn)
                return
        await self._close_quietly(conn)

    async def refresh_statistics(self) -> int:
        """Measure the tables whose statistics are missing or outdated. Returns how many were.

        SQLite picks an index from these statistics, and without them it can read a whole table for
        one page of visits (#1400). Each table is measured from a sample and in its own transaction,
        so saving a visit never waits for all of them. Open connections keep the statistics they
        started with, so each one reads them again when it is next returned.
        """
        async with aiosqlite.connect(self.database_path, timeout=max(1.0, DEFAULT_DB_BUSY_TIMEOUT_MS / 1000.0)) as conn:
            await conn.execute(f"PRAGMA analysis_limit={STATISTICS_SAMPLE_ROWS}")
            outdated = [str(row[0]) for row in await conn.execute_fetchall(LIST_OUTDATED_STATISTICS)]
            for analyze_table in outdated:
                await conn.execute(analyze_table)
                await conn.commit()
                # Marked table by table: a later one that fails must not hide the ones already measured.
                self._on_old_statistics.update(self._all_connections)
        return len(outdated)

    async def _close(self, conn: aiosqlite.Connection) -> None:
        """Close a connection once, however many callers ask while it is closing.

        A connection's worker thread ends with its first close. A second close queued meanwhile is
        never answered, so a read returning its connection as the pool closed could leave shutdown
        waiting for ever.
        """
        closing = self._closing_now.get(conn)
        if closing is None:
            closing = asyncio.create_task(conn.close())
            self._closing_now[conn] = closing
            closing.add_done_callback(lambda _: self._closing_now.pop(conn, None))
        await asyncio.shield(closing)

    async def _close_quietly(self, conn: aiosqlite.Connection) -> None:
        try:
            await self._close(conn)
        except Exception:
            pass

    async def close_all(self):
        """Close all connections in the pool."""
        async with self._lock:
            if not self._initialized:
                return

            log.info("Closing database connection pool")
            self._closings += 1
            closing = list(self._all_connections)
            self._all_connections.clear()
            while not self._pool.empty():
                self._pool.get_nowait()
            for conn in closing:
                try:
                    await self._close(conn)
                except Exception as e:
                    log.warning("Error closing connection", error=str(e))

            self._checked_out.clear()
            self._initialized = False
            log.info("Database connection pool closed")

    def _record_wait_sample(self, waited_ms: float) -> None:
        """Record a wait sample, pruning entries older than the window.

        Updates both the lifetime high-water mark and the rolling buffer the
        live `acquire_wait_max_ms` is computed from. Pruning happens on write
        so reads stay O(1) in the common case.
        """
        now = time.monotonic()
        self._wait_samples.append((now, waited_ms))
        if waited_ms > self._acquire_wait_lifetime_max_ms:
            self._acquire_wait_lifetime_max_ms = waited_ms
        self._prune(self._wait_samples)

    def _record_hold_sample(self, conn: aiosqlite.Connection, hold_ms: Optional[float] = None) -> None:
        """Record how long a connection was held and warn when it was too long.

        A warning here is the earliest honest signal that a caller is carrying a
        connection through work that does not need one.
        """
        checked_out = self._checked_out.pop(id(conn), None)
        if hold_ms is None:
            if checked_out is None:
                return
            hold_ms = (time.monotonic() - checked_out[0]) * 1000.0
        # Never borrow the previous slow caller's name for a hold we cannot
        # attribute; a misattributed label sends a diagnosis at the wrong code.
        label = checked_out[1] if checked_out else "unlabelled"

        now = time.monotonic()
        self._hold_samples.append((now, hold_ms))
        if hold_ms > self._hold_lifetime_max_ms:
            self._hold_lifetime_max_ms = hold_ms
        self._prune(self._hold_samples)

        if hold_ms >= DB_POOL_SLOW_HOLD_WARN_MS:
            self._slow_hold_count += 1
            self._slow_hold_last_label = label
            log.warning(
                "Slow DB connection hold",
                held_ms=round(hold_ms, 1),
                held_by=label,
                pool_size=self.pool_size,
                checked_out=len(self._checked_out),
                slow_hold_warn_ms=DB_POOL_SLOW_HOLD_WARN_MS,
            )

    def _longest_active_hold(self) -> tuple[Optional[str], float]:
        """The label and age of the connection that has been held longest."""
        if not self._checked_out:
            return None, 0.0
        now = time.monotonic()
        started, label = min(self._checked_out.values(), key=lambda entry: entry[0])
        return label, (now - started) * 1000.0

    @staticmethod
    def _prune(samples: deque[tuple[float, float]]) -> deque[tuple[float, float]]:
        """Drop samples that have aged out of the live window."""
        cutoff = time.monotonic() - DB_POOL_WAIT_WINDOW_SECONDS
        while samples and samples[0][0] < cutoff:
            samples.popleft()
        return samples

    def _windowed_hold_max_ms(self) -> float:
        """Return the longest hold within the live window, expiring old entries."""
        samples = self._prune(self._hold_samples)
        return max((h for _, h in samples), default=0.0)

    def _windowed_hold_avg_ms(self) -> float:
        """The mean hold within the live window.

        Averaged over the same samples as `_windowed_hold_max_ms` so the two
        numbers describe one span of time and can be read against each other.
        A lifetime average beside a windowed maximum reads as broken arithmetic
        once the early slow holds age out.
        """
        samples = self._prune(self._hold_samples)
        if not samples:
            return 0.0
        return sum(h for _, h in samples) / len(samples)

    def _windowed_wait_max_ms(self) -> float:
        """Return the largest wait within the live window, expiring old entries."""
        samples = self._prune(self._wait_samples)
        return max((w for _, w in samples), default=0.0)

    def _windowed_wait_avg_ms(self) -> float:
        """The mean wait within the live window, matching the windowed maximum."""
        samples = self._prune(self._wait_samples)
        if not samples:
            return 0.0
        return sum(w for _, w in samples) / len(samples)

    def get_status(self) -> dict:
        avg_wait_ms = self._windowed_wait_avg_ms()
        return {
            "initialized": self._initialized,
            "pool_size": self.pool_size,
            "available_connections": self._pool.qsize(),
            "acquire_count": self._acquire_count,
            "slow_acquire_count": self._slow_acquire_count,
            "acquire_wait_avg_ms": round(avg_wait_ms, 2),
            "acquire_wait_max_ms": round(self._windowed_wait_max_ms(), 2),
            "acquire_wait_lifetime_max_ms": round(self._acquire_wait_lifetime_max_ms, 2),
            "acquire_wait_window_seconds": DB_POOL_WAIT_WINDOW_SECONDS,
            "slow_acquire_warn_ms": DB_POOL_SLOW_ACQUIRE_WARN_MS,
            **self._hold_status(),
        }

    def _hold_status(self) -> dict:
        """Hold-time diagnostics: what the pool's connections are being used for."""
        avg_hold_ms = self._windowed_hold_avg_ms()
        longest_label, longest_ms = self._longest_active_hold()
        return {
            "checked_out": len(self._checked_out),
            "hold_ms_avg": round(avg_hold_ms, 2),
            "hold_ms_max": round(self._windowed_hold_max_ms(), 2),
            "hold_ms_lifetime_max": round(self._hold_lifetime_max_ms, 2),
            "slow_hold_count": self._slow_hold_count,
            "slow_hold_warn_ms": DB_POOL_SLOW_HOLD_WARN_MS,
            "slow_hold_last_label": self._slow_hold_last_label,
            "longest_active_hold_ms": round(longest_ms, 2),
            "longest_active_hold_label": longest_label,
            "acquire_timeouts": self._acquire_timeouts,
            "acquire_timeout_seconds": DB_POOL_ACQUIRE_TIMEOUT_SECONDS,
            "nested_acquires": self._nested_acquires,
            "last_nested_acquire_label": self._last_nested_acquire_label,
        }


def _empty_hold_status() -> dict:
    """The hold-status shape for a pool that does not exist yet."""
    return {
        "checked_out": 0,
        "hold_ms_avg": 0.0,
        "hold_ms_max": 0.0,
        "hold_ms_lifetime_max": 0.0,
        "slow_hold_count": 0,
        "slow_hold_warn_ms": DB_POOL_SLOW_HOLD_WARN_MS,
        "slow_hold_last_label": None,
        "longest_active_hold_ms": 0.0,
        "longest_active_hold_label": None,
        "acquire_timeouts": 0,
        "acquire_timeout_seconds": DB_POOL_ACQUIRE_TIMEOUT_SECONDS,
        "nested_acquires": 0,
        "last_nested_acquire_label": None,
    }


# Global connection pool
_db_pool: Optional[DatabasePool] = None


def is_db_pool_initialized() -> bool:
    """Return True when the global DB pool has been initialized."""
    return _db_pool is not None and _db_pool._initialized


def get_db_pool_status() -> dict:
    """Return lightweight DB pool runtime diagnostics."""
    if _db_pool is None:
        return {
            "initialized": False,
            "pool_size": 0,
            "available_connections": 0,
            "acquire_count": 0,
            "slow_acquire_count": 0,
            "acquire_wait_avg_ms": 0.0,
            "acquire_wait_max_ms": 0.0,
            "acquire_wait_lifetime_max_ms": 0.0,
            "acquire_wait_window_seconds": DB_POOL_WAIT_WINDOW_SECONDS,
            "slow_acquire_warn_ms": DB_POOL_SLOW_ACQUIRE_WARN_MS,
            **_empty_hold_status(),
        }
    return _db_pool.get_status()


async def init_db():
    """Initialize database and connection pool."""
    global _db_pool
    if _db_pool is not None and _db_pool._initialized:
        await close_db()

    db_path = _get_db_path()
    _assert_db_path_writable(db_path)

    # Initialize WAL mode and run migrations using a temporary connection
    async with aiosqlite.connect(db_path) as db:
        # Enable Write-Ahead Logging for better concurrency
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.commit()

    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    # Run Alembic migrations (unless already initialized by test runner)
    if os.environ.get("YA_WAMF_TEST_DB_INITIALIZED") == "1":
        log.info("Test DB already initialized, skipping migrations")
    else:
        backup_skipped = not await asyncio.to_thread(_has_pending_migrations, backend_dir, db_path)
        if backup_skipped:
            backup_path = None
            log.info("Database schema has no pending migrations; skipping pre-migration backup")
        else:
            backup_path = await asyncio.to_thread(_backup_db, db_path)
            await asyncio.to_thread(_backup_catalog_db, db_path)

        log.info("Running database migrations...")
        try:
            import subprocess

            env = os.environ.copy()
            env["DB_PATH"] = db_path

            result = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=backend_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )

            if result.returncode == 0:
                log.info("Database migrations completed successfully")
            else:
                # Detect the "rolled-forward then reverted" scenario: a newer
                # image (e.g. dev) applied migrations this image doesn't know
                # about.  Alembic fails with "Can't locate revision identified
                # by ..." in this case.  The extra schema is additive-only so
                # the live image can run safely — warn and continue instead of
                # blocking startup.
                stderr_lower = result.stderr.lower()
                is_unknown_revision = (
                    "can't locate revision" in stderr_lower
                    or "can't locate revision identified by" in stderr_lower
                    or "no such revision" in stderr_lower
                )

                if is_unknown_revision:
                    # Read the DB's current alembic_version so we can call
                    # _db_is_ahead_of_codebase with accurate data.
                    try:
                        import aiosqlite as _aiosqlite

                        async with _aiosqlite.connect(db_path) as _db:
                            async with _db.execute("SELECT version_num FROM alembic_version") as _cur:
                                _rows = await _cur.fetchall()
                        db_versions = {r[0] for r in _rows if r and r[0]}
                    except Exception:
                        db_versions = set()

                    if _db_is_ahead_of_codebase(db_versions, backend_dir):
                        log.warning(
                            "Database schema is ahead of this image version — "
                            "the database was previously migrated by a newer build "
                            "(e.g. the dev image).  Alembic cannot upgrade because "
                            "it does not recognise the current head revision.  "
                            "The extra schema is additive and this image can run "
                            "safely, but some newer features will not be available.  "
                            "To fully restore, either upgrade back to the newer image "
                            "or restore from the pre-migration backup created before "
                            "the last migration run.",
                            db_versions=sorted(db_versions),
                            alembic_stderr=result.stderr.strip(),
                            backup_path=backup_path
                            or (
                                "skipped (no pending migrations)"
                                if backup_skipped
                                else "none (backup failed or DB was new)"
                            ),
                        )
                        # Fall through — _verify_schema below will also detect
                        # the ahead-case and warn rather than raise.
                    else:
                        log.error(
                            "Database migration failed",
                            error=result.stderr,
                            output=result.stdout,
                        )
                        raise RuntimeError("Database migration failed")
                else:
                    log.error(
                        "Database migration failed",
                        error=result.stderr,
                        output=result.stdout,
                    )
                    raise RuntimeError("Database migration failed")
        except subprocess.TimeoutExpired:
            log.error("Database migration timed out after 60 seconds")
            raise
        except RuntimeError:
            raise
        except Exception as e:
            log.error("Failed to run database migrations", error=str(e))
            raise

        log.info("Verifying database schema...")
        await _verify_schema(backend_dir, db_path)
        log.info("Database schema verification completed")

    # Initialize connection pool
    _db_pool = DatabasePool(db_path, pool_size=DEFAULT_DB_POOL_SIZE)
    await _db_pool.initialize()
    from app.services.review_queue_cache import invalidate_review_queue_cache

    invalidate_review_queue_cache()


async def close_db():
    """Close database connection pool."""
    global _db_pool
    if _db_pool:
        await _db_pool.close_all()
        _db_pool = None
    from app.services.review_queue_cache import invalidate_review_queue_cache

    invalidate_review_queue_cache()


async def refresh_planner_statistics() -> int:
    """Refresh the statistics SQLite plans with, for the pool in use. Returns the tables measured."""
    return await _db_pool.refresh_statistics() if _db_pool is not None else 0


# Wrappers that take a connection on their caller's behalf. A label naming one of them
# would read the same for every route that uses it.
_CONNECTION_PASSTHROUGH_CODES: set[CodeType] = set()


def connection_passthrough(func: Callable[_P, _R]) -> Callable[_P, _R]:
    """Mark `func` as plumbing, so a slow hold taken through it names its caller instead."""
    _CONNECTION_PASSTHROUGH_CODES.add(func.__code__)
    return func


def _caller_label() -> str:
    """Identify the code holding a connection, for diagnostics.

    Walks out of this module, `contextlib`'s wrapper frames and any
    `connection_passthrough` wrapper so the label names the caller rather than
    the plumbing between them. Best-effort: a label is never worth raising over.
    """
    try:
        frame = sys._getframe(1)
        while frame is not None:
            module = frame.f_globals.get("__name__", "")
            if module not in ("contextlib", __name__) and frame.f_code not in _CONNECTION_PASSTHROUGH_CODES:
                return f"{module}:{frame.f_code.co_name}"
            frame = frame.f_back
    except Exception:
        pass
    return "unlabelled"


_returns_in_flight: set[asyncio.Task[None]] = set()


def _returning(release: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
    """Run a connection's return as its own task, kept alive after its caller has gone."""
    task = asyncio.create_task(release)
    _returns_in_flight.add(task)
    task.add_done_callback(_returns_in_flight.discard)
    return task


def pooled_connection_held() -> bool:
    """Whether the calling task is currently holding a pooled connection.

    Work that can wait on the network, a taxonomy provider or an LLM, asks this
    before doing so, because carrying one of five connections through that wait
    starves every other caller (#300, #392).
    """
    return _acquire_depth.get() > 0


# Connections interrupted since they were last shown to work. An interrupt stays in force until every
# statement on its connection has ended. A read cancelled just as SQLite answered leaves its answer
# unread, and until that is collected everything run there fails, the next task's save included.
_interrupted_connections: weakref.WeakSet[aiosqlite.Connection] = weakref.WeakSet()


@asynccontextmanager
async def interrupt_if_cancelled(db: aiosqlite.Connection):
    """Stop the running query when the task reading it is cancelled. For reads only.

    Cancelling a task only stops it waiting: SQLite works the query to its end on the connection's
    own thread, and the connection is not back in the pool until it has. Left running, a long
    history read nobody wants slows every read beside it (#1390). Never wrap a write in this: an
    interrupted write is rolled back.
    """
    try:
        yield
    except asyncio.CancelledError:
        _interrupted_connections.add(db)
        # A pool that closed meanwhile has closed the connection too, and has nothing left to stop.
        with suppress(ValueError, sqlite3.Error):
            await db.interrupt()
        raise


@asynccontextmanager
async def get_db():
    """Get a database connection from the pool.

    Hold one only for as long as statements are running against it. Carrying a
    pooled connection through an HTTP call, an LLM request or model inference
    starves every other caller on a pool this small, and the pool will log a
    "Slow DB connection hold" warning naming the offender when it happens.

    Usage:
        async with get_db() as db:
            cursor = await db.execute("SELECT * FROM table")
            rows = await cursor.fetchall()
    """
    if _db_pool is None:
        # Fallback: create connection if pool not initialized
        log.warning("Database pool not initialized, using direct connection")
        async with aiosqlite.connect(_get_db_path()) as db:
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute("PRAGMA synchronous=NORMAL;")
            await db.execute("PRAGMA foreign_keys=ON;")
            await db.execute(f"PRAGMA busy_timeout={DEFAULT_DB_BUSY_TIMEOUT_MS};")
            yield db
        return

    caller = _caller_label()
    conn = await _db_pool.acquire(label=caller)
    # Counted for the lifetime of the hold, so a second acquire from the same
    # task is recognised as nesting rather than as an ordinary acquire - and
    # labelled, so the nested-acquire warning can name who was holding.
    depth_token = _acquire_depth.set(_acquire_depth.get() + 1)
    label_token = _acquire_label.set(caller)
    try:
        yield conn
    finally:
        _acquire_label.reset(label_token)
        _acquire_depth.reset(depth_token)
        # Cancelling the caller (a browser that closed a download) must not cancel the return: the
        # pool holds five connections, and each one lost here is gone until a restart.
        await asyncio.shield(_returning(_db_pool.release(conn)))
