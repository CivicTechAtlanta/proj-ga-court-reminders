"""Apply immutable SQL migrations; an empty directory creates no tables."""

import hashlib
import re
from pathlib import Path

from .connection import connect


MIGRATIONS_ROOT = Path(__file__).parent / "migrations"
_NAME = re.compile(r"V([0-9]{4})__([a-z][a-z0-9]*(?:_[a-z0-9]+)*)\.sql")
_LOCK_ID = 1734462190


def migrate(config, root=None):
    scripts = {}
    for path in (MIGRATIONS_ROOT if root is None else root).iterdir():
        if path.name == ".gitkeep":
            continue
        match = _NAME.fullmatch(path.name)
        if not path.is_file() or not match:
            raise ValueError(f"Invalid migration filename: {path.name}")
        version = int(match[1])
        if version < 1 or version in scripts:
            raise ValueError(f"Invalid or duplicate migration version: {path.name}")
        sql = path.read_text(encoding="utf-8")
        scripts[version] = (match[2], hashlib.sha256(sql.encode()).hexdigest(), sql)

    with connect(config) as connection:
        connection.execute("SELECT 1")
        if not scripts:
            existing = connection.execute(
                "SELECT to_regclass('public.schema_migrations')"
            ).fetchone()[0]
            if (
                existing
                and connection.execute(
                    "SELECT version FROM public.schema_migrations LIMIT 1"
                ).fetchone()
            ):
                raise ValueError("Applied migrations are missing from the bundle")
            return {"applied": [], "current_version": None}
        # A session lock spans the individual migration transactions and is
        # released even on failure when this dedicated connection closes.
        connection.execute("SELECT pg_advisory_lock(%s)", (_LOCK_ID,))
        connection.execute("""
            CREATE TABLE IF NOT EXISTS public.schema_migrations (
                version integer PRIMARY KEY,
                description text NOT NULL,
                checksum text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        history = dict(
            connection.execute(
                "SELECT version, checksum FROM public.schema_migrations ORDER BY version"
            ).fetchall()
        )
        for version, checksum in history.items():
            if version not in scripts or scripts[version][1] != checksum:
                raise ValueError(
                    f"Applied migration V{version:04d} is missing or changed"
                )
        current = max(history, default=0)
        if any(version < current and version not in history for version in scripts):
            raise ValueError("A pending migration is older than applied history")
        applied = []
        for version, (description, checksum, sql) in sorted(scripts.items()):
            if version in history:
                continue
            with connection.transaction():
                connection.execute(sql)
                connection.execute(
                    "INSERT INTO public.schema_migrations "
                    "(version, description, checksum) VALUES (%s, %s, %s)",
                    (version, description, checksum),
                )
            applied.append(version)
        return {"applied": applied, "current_version": max(scripts)}
