from contextlib import contextmanager
import hashlib

import pytest

import app_db.migrate as runner
import app_database_migrator
from app_db.config import AppDatabaseConfig


class Connection:
    def __init__(self, history=()):
        self.history = dict(history)
        self.calls = []
        self.committed = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        if sql.startswith("INSERT"):
            self.history[params[0]] = params[2]
        if sql == "BROKEN SQL":
            raise RuntimeError("SQL failed")
        return self

    def fetchone(self):
        return (None,)

    def fetchall(self):
        return list(self.history.items())

    @contextmanager
    def transaction(self):
        before = dict(self.history)
        try:
            yield
        except Exception:
            self.history = before
            raise
        else:
            self.committed.append(dict(self.history))


@pytest.fixture
def connection(monkeypatch):
    connection = Connection()
    monkeypatch.setattr(runner, "connect", lambda config: connection)
    return connection


def test_empty_migrations_only_check_connection(tmp_path, connection):
    (tmp_path / ".gitkeep").touch()
    assert runner.migrate(None, tmp_path) == {"applied": [], "current_version": None}
    assert all(sql.startswith("SELECT") for sql, _ in connection.calls)


def test_migrations_are_ordered_transactional_and_skipped_on_retry(
    tmp_path, connection
):
    (tmp_path / "V0002__second.sql").write_text("SELECT 2")
    (tmp_path / "V0001__first.sql").write_text("SELECT 1")
    assert runner.migrate(None, tmp_path) == {"applied": [1, 2], "current_version": 2}
    assert [list(history) for history in connection.committed] == [[1], [1, 2]]
    connection.committed.clear()
    assert runner.migrate(None, tmp_path)["applied"] == []
    assert connection.committed == []


def test_changed_or_removed_applied_migration_fails(tmp_path, connection):
    script = tmp_path / "V0001__first.sql"
    script.write_text("SELECT 1")
    runner.migrate(None, tmp_path)
    script.write_text("SELECT 2")
    with pytest.raises(ValueError, match="missing or changed"):
        runner.migrate(None, tmp_path)
    script.unlink()
    connection.fetchone = lambda: ("schema_migrations",)
    with pytest.raises(ValueError, match="missing"):
        runner.migrate(None, tmp_path)


@pytest.mark.parametrize(
    "names",
    [
        ["bad.sql"],
        ["V0000__zero.sql"],
        ["V0001__first.sql", "V0001__duplicate.sql"],
    ],
)
def test_invalid_migration_names_fail_before_connecting(tmp_path, monkeypatch, names):
    for name in names:
        (tmp_path / name).write_text("SELECT 1")
    monkeypatch.setattr(
        runner, "connect", lambda config: pytest.fail("must not connect")
    )
    with pytest.raises(ValueError):
        runner.migrate(None, tmp_path)


def test_sql_failure_rolls_back_without_recording_the_migration(tmp_path, connection):
    (tmp_path / "V0001__broken.sql").write_text("BROKEN SQL")
    with pytest.raises(RuntimeError, match="SQL failed"):
        runner.migrate(None, tmp_path)
    assert connection.history == {}
    assert connection.committed == []


def test_out_of_order_migration_fails_before_applying_anything(tmp_path, connection):
    (tmp_path / "V0001__late.sql").write_text("SELECT 1")
    (tmp_path / "V0002__existing.sql").write_text("SELECT 2")
    connection.history[2] = hashlib.sha256(b"SELECT 2").hexdigest()
    with pytest.raises(ValueError, match="older"):
        runner.migrate(None, tmp_path)
    assert connection.committed == []


def test_app_config_uses_its_own_secret_over_environment():
    config = AppDatabaseConfig.from_env(
        {
            "APP_DB_SECRET_ID": "app-secret",
            "APP_DB_PORT": "7002",
            "COURT_DB_NAME": "courtdb",
        },
        secret_loader=lambda name: {
            "host": name,
            "port": 5432,
            "dbname": "appdb",
            "username": "appadmin",
            "password": "generated",
        },
    )
    assert config == AppDatabaseConfig(
        "app-secret", 5432, "appdb", "appadmin", "generated"
    )


@pytest.mark.parametrize("request_type", ["Create", "Update", "Delete"])
def test_migrator_answers_cloudformation_and_delete_does_not_connect(
    monkeypatch,
    request_type,
):
    responses = []
    calls = []
    monkeypatch.setattr(
        app_database_migrator.AppDatabaseConfig, "from_env", lambda: None
    )
    monkeypatch.setattr(
        app_database_migrator,
        "migrate",
        lambda config: calls.append(config) or {"applied": [], "current_version": None},
    )
    monkeypatch.setattr(
        app_database_migrator,
        "respond",
        lambda *args, **kwargs: responses.append((args, kwargs)),
    )
    app_database_migrator.handler(
        {"RequestType": request_type, "ResponseURL": "https://example.test"}, None
    )
    assert calls == ([] if request_type == "Delete" else [None])
    assert responses[0][0][1] == "SUCCESS"


def test_migrator_reports_failure_then_raises(monkeypatch):
    responses = []
    monkeypatch.setattr(
        app_database_migrator.AppDatabaseConfig, "from_env", lambda: None
    )

    def fail(config):
        raise RuntimeError("cannot connect")

    monkeypatch.setattr(app_database_migrator, "migrate", fail)
    monkeypatch.setattr(
        app_database_migrator,
        "respond",
        lambda *args, **kwargs: responses.append((args, kwargs)),
    )
    with pytest.raises(RuntimeError, match="cannot connect"):
        app_database_migrator.handler(
            {"RequestType": "Create", "ResponseURL": "https://example.test"}, None
        )
    assert responses[0][0][1] == "FAILED"
    assert "cannot connect" in responses[0][1]["reason"]
