"""Migration checks against an explicitly supplied disposable Postgres server."""

import os
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

import app_db.migrate as runner


@pytest.fixture
def postgres(monkeypatch):
    dsn = os.getenv("APP_DB_TEST_DSN")
    if not dsn:
        pytest.skip("set APP_DB_TEST_DSN to a disposable Postgres server")
    name = "app_migration_test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            monkeypatch.setattr(
                runner,
                "connect",
                lambda config: psycopg.connect(
                    dsn,
                    dbname=name,
                    autocommit=True,
                    options="-c statement_timeout=60000 -c lock_timeout=30000",
                ),
            )
            yield lambda: psycopg.connect(dsn, dbname=name, autocommit=True)
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


def test_real_postgres_empty_database_migrations_retry_and_rollback(tmp_path, postgres):
    assert runner.migrate(None, tmp_path)["applied"] == []
    with postgres() as connection:
        assert connection.execute(
            "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
        ).fetchone() == (0,)
    first = tmp_path / "V0001__example.sql"
    first.write_text("CREATE TABLE example (id integer PRIMARY KEY);")
    assert runner.migrate(None, tmp_path)["applied"] == [1]
    assert runner.migrate(None, tmp_path)["applied"] == []
    second = tmp_path / "V0002__broken.sql"
    second.write_text("CREATE TABLE rolled_back (id integer); SELECT 1/0;")
    with pytest.raises(psycopg.errors.DivisionByZero):
        runner.migrate(None, tmp_path)
    with postgres() as connection:
        assert connection.execute(
            "SELECT to_regclass('public.rolled_back')"
        ).fetchone() == (None,)
        assert connection.execute(
            "SELECT version FROM public.schema_migrations"
        ).fetchall() == [(1,)]
    second.write_text("INSERT INTO example VALUES (1);")
    assert runner.migrate(None, tmp_path)["applied"] == [2]
    first.write_text("SELECT 1;")
    with pytest.raises(ValueError, match="missing or changed"):
        runner.migrate(None, tmp_path)
