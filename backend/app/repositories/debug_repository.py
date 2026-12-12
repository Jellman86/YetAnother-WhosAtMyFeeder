import time

import aiosqlite
import structlog

log = structlog.get_logger()


class DebugRepository:
    """Read-only database diagnostics used by the owner debug API."""

    _COUNTABLE_TABLES = ("detections", "taxonomy_cache")

    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def probe(self) -> tuple[bool, float | None, str | None]:
        """Run a cheap read against the detections table to verify database accessibility."""
        started = time.perf_counter()
        try:
            async with self.db.execute("SELECT 1 FROM detections LIMIT 1") as cursor:
                await cursor.fetchone()
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            return True, elapsed_ms, None
        except aiosqlite.Error as exc:
            log.warning("Debug database probe failed", error=str(exc))
            return False, None, "unreadable"

    async def table_counts(self) -> dict[str, int | str]:
        counts: dict[str, int | str] = {}
        for table in self._COUNTABLE_TABLES:
            try:
                async with self.db.execute(f"SELECT COUNT(*) FROM {table}") as cursor:
                    row = await cursor.fetchone()
                counts[table] = int(row[0]) if row else 0
            except aiosqlite.Error as exc:
                log.warning("Debug table count failed", table=table, error=str(exc))
                counts[table] = f"Error: {exc}"
        return counts
