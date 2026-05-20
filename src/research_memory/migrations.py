"""Simple SQL migration runner."""

from __future__ import annotations

from pathlib import Path
from typing import List

from .db import connect


MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
IDEMPOTENT_VIEW_FILES = ("004_current_quality_view.sql",)


def migration_files() -> List[Path]:
    """Return migration SQL files in execution order."""
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def refresh_idempotent_views(cur) -> None:
    """Re-apply view definitions that are safe to create or replace."""
    for filename in IDEMPOTENT_VIEW_FILES:
        path = MIGRATIONS_DIR / filename
        if path.exists():
            cur.execute(path.read_text(encoding="utf-8"))


def apply_migrations() -> List[str]:
    """Apply unapplied migrations and return the versions applied."""
    applied = []
    with connect() as conn:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                  version TEXT PRIMARY KEY,
                  applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            for path in migration_files():
                version = path.name
                cur.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = %s",
                    (version,),
                )
                if cur.fetchone():
                    continue
                sql = path.read_text(encoding="utf-8")
                cur.execute(sql)
                cur.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)",
                    (version,),
                )
                applied.append(version)
            refresh_idempotent_views(cur)
        conn.commit()
    return applied
