from pathlib import Path
from contextlib import closing
import sqlite3

import pytest

from app.database import _backup_db


def create_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE saved (value TEXT)")
        db.execute("INSERT INTO saved VALUES ('owner data')")


def test_backup_restores_committed_wal_rows_without_uncommitted_changes(tmp_path):
    database = tmp_path / "speciesid.db"
    with closing(sqlite3.connect(database)) as writer, writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE observations (event TEXT PRIMARY KEY, note TEXT, hidden INTEGER)")
        writer.execute("INSERT INTO observations VALUES ('kept', 'owner note', 1)")
        writer.commit()
        writer.execute("INSERT INTO observations VALUES ('pending', 'not committed', 0)")
        backup = _backup_db(str(database))
        assert backup is not None
        with closing(sqlite3.connect(backup)) as restored:
            assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert restored.execute("SELECT * FROM observations").fetchall() == [("kept", "owner note", 1)]
        writer.rollback()
        assert writer.execute("SELECT COUNT(*) FROM observations").fetchone() == (1,)


def test_backup_db_keeps_only_the_newest_restore_points(tmp_path: Path) -> None:
    database = tmp_path / "speciesid.db"
    create_database(database)
    oldest = tmp_path / "speciesid.pre-migration-20260101T000000Z.db"
    newer = tmp_path / "speciesid.pre-migration-20260201T000000Z.db"
    unrelated = tmp_path / "manual-backup.db"
    oldest.write_bytes(b"oldest")
    newer.write_bytes(b"newer")
    unrelated.write_bytes(b"manual")

    backup_path = _backup_db(str(database), retention=2)

    assert backup_path is not None
    created = Path(backup_path)
    with closing(sqlite3.connect(created)) as restored:
        assert restored.execute("SELECT value FROM saved").fetchone() == ("owner data",)
    assert not oldest.exists()
    assert newer.exists()
    assert unrelated.read_bytes() == b"manual"
    assert sorted(tmp_path.glob("speciesid.pre-migration-*.db")) == sorted([newer, created])


def test_backup_db_never_prunes_the_last_restore_point(tmp_path: Path) -> None:
    database = tmp_path / "speciesid.db"
    create_database(database)

    backup_path = _backup_db(str(database), retention=0)

    assert backup_path is not None
    assert list(tmp_path.glob("speciesid.pre-migration-*.db")) == [Path(backup_path)]


def test_backup_db_does_nothing_when_database_is_missing(tmp_path: Path) -> None:
    database = tmp_path / "speciesid.db"

    assert _backup_db(str(database), retention=2) is None
    assert list(tmp_path.iterdir()) == []


def test_backup_db_does_not_prune_when_new_backup_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "speciesid.db"
    create_database(database)
    oldest = tmp_path / "speciesid.pre-migration-20260101T000000Z.db"
    newer = tmp_path / "speciesid.pre-migration-20260201T000000Z.db"
    oldest.write_bytes(b"oldest")
    newer.write_bytes(b"newer")

    def fail_connect(*_args, **_kwargs) -> None:
        raise OSError("disk unavailable")

    monkeypatch.setattr("app.database.sqlite3.connect", fail_connect)

    assert _backup_db(str(database), retention=1) is None
    assert oldest.read_bytes() == b"oldest"
    assert newer.read_bytes() == b"newer"
    assert not list(tmp_path.glob("*.partial"))


def test_backups_never_overwrite_each_other(tmp_path):
    database = tmp_path / "speciesid.db"
    create_database(database)
    first = _backup_db(str(database))
    second = _backup_db(str(database))
    assert first != second
    assert Path(first).exists() and Path(second).exists()


def test_corrupt_source_does_not_publish_or_prune_restore_points(tmp_path):
    database = tmp_path / "speciesid.db"
    database.write_bytes(b"not sqlite")
    previous = tmp_path / "speciesid.pre-migration-20260101T000000Z.db"
    create_database(previous)
    assert _backup_db(str(database)) is None
    assert sorted(tmp_path.iterdir()) == sorted([database, previous])


def test_locked_database_backup_has_a_deadline_and_leaves_no_partial_file(tmp_path, monkeypatch):
    database = tmp_path / "speciesid.db"
    create_database(database)
    # Simulate an elapsed deadline without slowing the test suite by 30 seconds.
    ticks = iter([0.0, 31.0])
    monkeypatch.setattr("app.database.time.monotonic", lambda: next(ticks))
    with closing(sqlite3.connect(database)) as locked:
        locked.execute("BEGIN EXCLUSIVE")
        assert _backup_db(str(database)) is None
        locked.rollback()
    assert list(tmp_path.iterdir()) == [database]


def test_clock_correction_cannot_prune_the_backup_just_created(tmp_path):
    database = tmp_path / "speciesid.db"
    create_database(database)
    future = tmp_path / "speciesid.pre-migration-20991231T000000Z.db"
    create_database(future)
    current = _backup_db(str(database), retention=1)
    assert Path(current).exists()
    assert not future.exists()


def test_backup_flush_uses_a_writable_handle_before_publishing(tmp_path, monkeypatch):
    import builtins
    import app.database as module

    path = tmp_path / "speciesid.db"
    create_database(path)
    modes = {}
    original_fsync = module.os.fsync

    def tracked_open(*args, **kwargs):
        handle = builtins.open(*args, **kwargs)
        modes[handle.fileno()] = args[1]
        return handle

    def writable_flush(descriptor):
        if "+" not in modes.get(descriptor, ""):
            raise OSError(9, "Windows flush requires a writable handle")
        original_fsync(descriptor)

    monkeypatch.setattr(module, "open", tracked_open, raising=False)
    monkeypatch.setattr(module.os, "fsync", writable_flush)
    backup = _backup_db(str(path))
    assert backup is not None
    with closing(sqlite3.connect(backup)) as restored:
        assert restored.execute("SELECT value FROM saved").fetchall() == [("owner data",)]


def _alembic_heads(backend_dir: Path) -> tuple[str, str]:
    from app.database import _load_alembic_script

    script = _load_alembic_script(str(backend_dir))
    heads = script.get_heads()
    assert len(heads) == 1
    head = heads[0]
    rev = script.get_revision(head)
    assert rev is not None and rev.down_revision is not None
    down = rev.down_revision if isinstance(rev.down_revision, str) else rev.down_revision[0]
    return head, down


def test_has_pending_migrations_reflects_database_schema_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.database import _has_pending_migrations

    backend_dir = Path(__file__).resolve().parents[1]
    # Prove _load_alembic_script resolves relative script_location regardless of process cwd.
    monkeypatch.chdir(tmp_path)
    head, previous = _alembic_heads(backend_dir)

    # Fresh / missing DB needs migrations.
    missing = tmp_path / "missing.db"
    assert _has_pending_migrations(str(backend_dir), str(missing)) is True

    # DB without alembic_version (pre-Alembic legacy or empty file) needs migrations.
    legacy = tmp_path / "legacy.db"
    create_database(legacy)
    assert _has_pending_migrations(str(backend_dir), str(legacy)) is True

    # DB at current Alembic head has zero pending migrations -> skip backup.
    at_head = tmp_path / "at_head.db"
    with closing(sqlite3.connect(at_head)) as db, db:
        db.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        db.execute("INSERT INTO alembic_version (version_num) VALUES (?)", (head,))
    assert _has_pending_migrations(str(backend_dir), str(at_head)) is False

    # DB behind head has pending migrations -> create backup.
    behind = tmp_path / "behind.db"
    with closing(sqlite3.connect(behind)) as db, db:
        db.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        db.execute("INSERT INTO alembic_version (version_num) VALUES (?)", (previous,))
    assert _has_pending_migrations(str(backend_dir), str(behind)) is True

    # DB ahead of codebase (e.g. rolled back from dev to live) cannot be migrated by this image;
    # skipping backup avoids unnecessary disk writes and preserves genuine pre-migration snapshots.
    ahead = tmp_path / "ahead.db"
    with closing(sqlite3.connect(ahead)) as db, db:
        db.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        db.execute("INSERT INTO alembic_version (version_num) VALUES ('ffffffffffff')")
    assert _has_pending_migrations(str(backend_dir), str(ahead)) is False

    # Unreadable / corrupt DB fails closed so backup still runs before Alembic touches it.
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"not sqlite")
    assert _has_pending_migrations(str(backend_dir), str(corrupt)) is True


@pytest.mark.asyncio
async def test_init_db_skips_pre_migration_backup_at_head_and_backs_up_when_pending(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    import sys
    import app.database as database_module

    backend_dir = Path(__file__).resolve().parents[1]
    _head, previous = _alembic_heads(backend_dir)
    db_path = tmp_path / "speciesid.db"

    # Prepare a real migrated database at head first.
    env = {**__import__("os").environ, "DB_PATH": str(db_path)}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    monkeypatch.delenv("YA_WAMF_TEST_DB_INITIALIZED", raising=False)
    monkeypatch.setenv("DB_PATH", str(db_path))

    # Startup against an already-at-head DB must NOT create a pre-migration backup.
    await database_module.init_db()
    await database_module.close_db()
    assert list(tmp_path.glob("speciesid.pre-migration-*.db")) == []

    # Downgrade one revision so a real migration is pending; next startup MUST create a backup.
    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", previous],
        cwd=str(backend_dir),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    await database_module.init_db()
    await database_module.close_db()
    backups = list(tmp_path.glob("speciesid.pre-migration-*.db"))
    assert len(backups) == 1

    # Subsequent restart now that DB is back at head again creates NO additional backup.
    await database_module.init_db()
    await database_module.close_db()
    assert list(tmp_path.glob("speciesid.pre-migration-*.db")) == backups


@pytest.mark.asyncio
async def test_init_db_backs_up_paired_species_catalog_db_with_wal_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    import sys
    import app.database as database_module

    backend_dir = Path(__file__).resolve().parents[1]
    _head, previous = _alembic_heads(backend_dir)
    db_path = tmp_path / "speciesid.db"
    catalog_path = tmp_path / "species_catalog.db"

    env = {**__import__("os").environ, "DB_PATH": str(db_path)}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", previous],
        cwd=str(backend_dir),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    # Create a paired species_catalog.db with a WAL-committed owner override row.
    with closing(sqlite3.connect(catalog_path)) as writer, writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE species_name_overrides (species_id TEXT PRIMARY KEY, common_name TEXT)")
        writer.execute("INSERT INTO species_name_overrides VALUES ('sp-1', 'Garden Robin')")
        writer.commit()

    monkeypatch.delenv("YA_WAMF_TEST_DB_INITIALIZED", raising=False)
    monkeypatch.delenv("SPECIES_CATALOG_PATH", raising=False)
    monkeypatch.setenv("DB_PATH", str(db_path))

    await database_module.init_db()
    await database_module.close_db()

    main_backups = list(tmp_path.glob("speciesid.pre-migration-*.db"))
    catalog_backups = list(tmp_path.glob("species_catalog.pre-migration-*.db"))
    assert len(main_backups) == 1
    assert len(catalog_backups) == 1
    with closing(sqlite3.connect(catalog_backups[0])) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT species_id, common_name FROM species_name_overrides").fetchall() == [
            ("sp-1", "Garden Robin")
        ]


def test_ensure_catalog_ready_backs_up_species_catalog_when_catalog_migrations_pending(
    tmp_path: Path,
) -> None:
    from app.services.species_catalog_migrations import upgrade_catalog
    from app.services.species_catalog_store import ensure_catalog_ready

    catalog_path = tmp_path / "species_catalog.db"
    missing_seed = tmp_path / "no-seed.db"

    # Build a migrated catalogue at head first.
    upgrade_catalog(catalog_path, "head")
    with closing(sqlite3.connect(catalog_path)) as conn, conn:
        conn.execute("DELETE FROM alembic_version")
        conn.execute("INSERT INTO alembic_version (version_num) VALUES ('0000_fake_old')")

    # Because alembic_version is not at head, ensure_catalog_ready backs it up before migrating.
    # Use a real empty DB without alembic_version so upgrade_catalog succeeds cleanly.
    catalog_path.unlink()
    with closing(sqlite3.connect(catalog_path)) as conn, conn:
        conn.execute("CREATE TABLE legacy_note (note TEXT)")
        conn.execute("INSERT INTO legacy_note VALUES ('keep me')")

    status = ensure_catalog_ready(catalog_path=catalog_path, seed_path=missing_seed)
    assert status.state.value == "ready"
    backups = list(tmp_path.glob("species_catalog.pre-migration-*.db"))
    assert len(backups) == 1

    # Running again when already at catalog head creates no extra backup.
    status_again = ensure_catalog_ready(catalog_path=catalog_path, seed_path=missing_seed)
    assert status_again.state.value == "ready"
    assert list(tmp_path.glob("species_catalog.pre-migration-*.db")) == backups
