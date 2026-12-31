"""Alembic upgrade/downgrade/upgrade reversibility test for password_reset_tokens."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


BACKEND_DIR = Path(__file__).resolve().parents[1]
REVISION = "f4a9c2e8b1d0"


def _run_alembic(args: list[str], db_path: Path) -> None:
    env = os.environ.copy()
    env["DB_PATH"] = str(db_path)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"


def test_password_reset_tokens_migration_is_single_head_reversible_and_idempotent(tmp_path: Path):
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    script = ScriptDirectory.from_config(cfg)
    assert len(script.get_heads()) == 1

    db_path = tmp_path / "reset_migration.db"
    _run_alembic(["upgrade", "head"], db_path)

    with sqlite3.connect(db_path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "password_reset_tokens" in tables
        columns = {row[1] for row in conn.execute("PRAGMA table_info(password_reset_tokens)").fetchall()}
        assert "session_version" in columns
        assert "recovery_email_hash" in columns
        indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
        assert "idx_password_reset_tokens_expires_at" in indexes

        # UNIQUE constraint on token_hash is enforced by SQLite.
        conn.execute(
            "INSERT INTO password_reset_tokens (token_hash, username, expires_at) VALUES (?, ?, ?)",
            ("hash-1", "admin", "2099-01-01 00:00:00"),
        )
        conn.commit()
        try:
            conn.execute(
                "INSERT INTO password_reset_tokens (token_hash, username, expires_at) VALUES (?, ?, ?)",
                ("hash-1", "admin", "2099-01-01 00:00:00"),
            )
            raised = False
        except sqlite3.IntegrityError:
            raised = True
        assert raised is True

    # Downgrade removes table and index cleanly, then re-upgrading restores them.
    _run_alembic(["downgrade", script.get_revision(REVISION).down_revision], db_path)
    with sqlite3.connect(db_path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "password_reset_tokens" not in tables

    _run_alembic(["upgrade", "head"], db_path)
    with sqlite3.connect(db_path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "password_reset_tokens" in tables
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
