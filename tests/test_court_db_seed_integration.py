"""Seed the fixtures into a real SQL Server and compare with local Postgres.

SQL Server tests require a reachable server with these variables set, e.g. a
local container: COURT_MSSQL_HOST (default localhost), COURT_MSSQL_PORT
(default 1433), COURT_MSSQL_USER (default sa), COURT_MSSQL_PASSWORD
(required). Postgres tests need `./script/setup`.
"""

import os
from pathlib import Path

import pytest

from court_db import DatabaseConfig, court_case_repository, postgres, sqlserver
from court_db.seed import load_fixtures
from court_db.sqlserver import SqlServerCourtCaseRepository

pytestmark = pytest.mark.integration_court_db

# Rows the reminder query returns seven days out from a freshly loaded
# fixture set. One number for both engines: PhoneType is citext in the
# Postgres schema, so the case-insensitive collation prod runs under is
# reproduced there and Whitfield's 'Cell' row is matched on both sides.
# #43 recorded these as 13 on SQL Server against 12 on Postgres and pinned
# the gap with an xfail; the schema fix closed it. See ADR 002.
SEVEN_DAY_ROWS = 13


@pytest.fixture(scope="module")
def sqlserver_config():
    password = os.getenv("COURT_MSSQL_PASSWORD")
    if not password:
        pytest.skip("set COURT_MSSQL_PASSWORD to test against a SQL Server")
    config = DatabaseConfig(
        engine="sqlserver",
        host=os.getenv("COURT_MSSQL_HOST", "localhost"),
        port=int(os.getenv("COURT_MSSQL_PORT", "1433")),
        database="courtdb",
        user=os.getenv("COURT_MSSQL_USER", "sa"),
        password=password,
    )
    try:
        summary = load_fixtures(config)
    except Exception as exc:
        pytest.skip(f"SQL Server not reachable: {exc}")
    return config, summary


def test_loader_reports_the_expected_row_counts(sqlserver_config):
    _, summary = sqlserver_config
    assert summary["row_counts"] == {
        "tblLookup": 4,
        "tblEventType": 5,
        "tblParty": 17,
        "tblCase": 17,
        "tblCaseCompliance": 5,
        "tblCaseParty": 21,
        "tblPartyPhone": 20,
        "tblEvent": 6,
        "tblCaseEvent": 27,
    }


def assert_open_compliance_cases(connection):
    root = Path(__file__).resolve().parents[1]
    query = root / "db" / "queries" / "open_compliance_cases.sql"
    with connection.cursor() as cursor:
        cursor.execute(query.read_text())
        rows = cursor.fetchall()

    assert [
        (number, kind, (deadline - created).days, name, phone, prior)
        for number, kind, created, deadline, name, phone, prior in rows
    ] == [
        ("CR-2026-000115", "FTA", 30, "JAMES", "(404) 555-0101", 0),
        ("CR-2026-000116", "FTASB", 33, " Aisha", "4045550103", 1),
    ]


def test_sqlserver_open_compliance_cases(sqlserver_config):
    config, _ = sqlserver_config
    with sqlserver.open_connection(config) as connection:
        assert_open_compliance_cases(connection)


def test_postgres_open_compliance_cases():
    config = DatabaseConfig.from_env(environ={})
    try:
        connection = postgres.open_connection(config)
    except Exception:
        pytest.skip("court database not running in Floci; run: ./script/setup")
    with connection:
        assert_open_compliance_cases(connection)


def test_sqlserver_warns_only_for_yesterdays_unresolved_case(sqlserver_config):
    config, _ = sqlserver_config
    (missed,) = court_case_repository(config).warrant_warnings()
    assert missed.case_number == "CR-2026-000115"

    with sqlserver.open_connection(config) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT CreateDate FROM dbo.tblCaseCompliance WHERE CaseID = 15")
        assert missed.event_datetime == cursor.fetchone()[0]


def test_sqlserver_returns_the_documented_hearings(sqlserver_config):
    config, _ = sqlserver_config
    hearings = SqlServerCourtCaseRepository(config).upcoming_hearings()
    assert len(hearings) == SEVEN_DAY_ROWS
    # Whitfield's row is typed 'Cell'. It is in the result because the
    # collation is case-insensitive, not because the label is clean, and it
    # is the row the Postgres simulation used to miss.
    dirty = [h for h in hearings if h.phone_type not in {"CELL", "MOBILE"}]
    assert [(h.case_number, h.phone_type) for h in dirty] == [
        ("CR-2026-000104", "Cell")
    ]


def test_sqlserver_fills_every_reminder_lead_time(sqlserver_config):
    """The 7/1 ladder the fixtures anchor, on the engine AWS actually runs.
    A zero here means a reminder threshold has nothing to fire on right after
    a seed. Every count matches Postgres exactly."""
    config, _ = sqlserver_config
    repository = SqlServerCourtCaseRepository(config)
    counts = {days: len(repository.upcoming_hearings(days)) for days in (7, 1)}
    assert counts == {7: SEVEN_DAY_ROWS, 1: 2}
    for days, case_number in (
        (7, "CR-2026-000112"),
        (1, "CR-2026-000114"),
    ):
        matching = [
            hearing
            for hearing in repository.upcoming_hearings(days)
            if hearing.case_number == case_number
        ]
        assert len(matching) == 1, (days, case_number)
        assert matching[0].phone_type == "CELL"


def test_sqlserver_matches_local_postgres(sqlserver_config):
    config, _ = sqlserver_config
    postgres = court_case_repository(DatabaseConfig.from_env(environ={}))
    try:
        postgres.ping()
    except Exception:
        pytest.skip("court database not running in Floci; run: ./script/setup")

    def key(hearing):
        return (
            hearing.case_number,
            hearing.event_type,
            hearing.event_datetime.time(),
            hearing.court_room,
            hearing.phone_type,
            hearing.phone_number,
        )

    sqlserver_hearings = SqlServerCourtCaseRepository(config).upcoming_hearings()
    postgres_hearings = postgres.upcoming_hearings()

    assert sorted(map(key, sqlserver_hearings)) == sorted(map(key, postgres_hearings))
    assert len(sqlserver_hearings) == len(postgres_hearings) == SEVEN_DAY_ROWS


def test_sqlserver_ignores_trailing_spaces_in_case_number_lookups(sqlserver_config):
    config, _ = sqlserver_config
    repository = SqlServerCourtCaseRepository(config)
    # Both spellings match on SQL Server; only the padded one does on Postgres.
    assert len(repository.hearings_for_case("CR-2026-000103")) == 1
    assert len(repository.hearings_for_case("CR-2026-000103 ")) == 1
