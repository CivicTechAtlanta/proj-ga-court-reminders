"""Adapter for the Postgres court database Floci hosts locally.

The hearing SQL matches db/queries/next_week_hearings.sql with the day
offset parameterized. Identifiers stay unquoted per ADR 002 so the
prod-cased names fold to the fixture schema.
"""

from .models import Hearing, MissedHearing
from .repository import CourtCaseRepository


_HEARING_SELECT = """
SELECT DISTINCT
    c.CaseID,
    cp.CasePartyID,
    c.CaseNumber,
    et.EventTypeDescription,
    ce.CaseStartDateTime AS EventDateTime,
    dbo.fnGetLookupDescription(e.CourtRoomCode, 'CourtRoom') AS CourtRoom,
    pp.PhoneType,
    pp.PhoneNumber
FROM tblCase c
INNER JOIN tblCaseParty cp
    ON c.CaseID = cp.CaseID AND c.FirstDefendantID = cp.PartyID
INNER JOIN tblPartyPhone pp
    ON cp.PartyID = pp.PartyID
INNER JOIN tblCaseEvent ce
    ON c.CaseID = ce.CaseID
INNER JOIN tblEvent e
    ON ce.EventID = e.EventID
INNER JOIN tblEventType et
    ON ce.CaseEventTypeID = et.EventTypeID
"""

_UPCOMING_HEARINGS = (
    _HEARING_SELECT
    + """
WHERE
    ce.CaseStartDateTime >= CURRENT_DATE + %(days)s
    AND ce.CaseStartDateTime < CURRENT_DATE + (%(days)s + 1)
    AND pp.PhoneType IN ('CELL', 'MOBILE')
ORDER BY EventDateTime, CaseNumber
"""
)

_HEARINGS_FOR_CASE = (
    _HEARING_SELECT
    + """
WHERE c.CaseNumber = %(case_number)s
ORDER BY EventDateTime, CaseNumber
"""
)

_WARRANT_WARNINGS = """
SELECT DISTINCT c.CaseNumber, cc.CreateDate, p.FirstName, pp.PhoneNumber
FROM dbo.tblCaseCompliance cc
INNER JOIN dbo.tblCase c ON c.CaseID = cc.CaseID
INNER JOIN dbo.tblParty p ON p.PartyID = c.FirstDefendantID
INNER JOIN dbo.tblPartyPhone pp ON pp.PartyID = p.PartyID
WHERE c.CaseStatus = 'OPEN'
    AND cc.Complete = 0
    AND cc.ComplianceType IN ('FTA', 'FTASB')
    AND cc.RequiredBy = CURRENT_DATE - 1
    AND pp.PhoneType IN ('CELL', 'MOBILE')
    AND NOT EXISTS (
        SELECT 1 FROM dbo.tblCaseEvent ce
        WHERE ce.CaseID = c.CaseID AND ce.CaseStartDateTime >= CURRENT_DATE
    )
ORDER BY c.CaseNumber, cc.CreateDate, pp.PhoneNumber
"""


def open_connection(config):
    """Open a DB-API connection to the Postgres described by config."""
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError(
            f"The psycopg driver could not be imported: {exc}. It is either "
            "missing from the bundle (lambda/requirements.txt needs "
            "psycopg[binary]) or built for a different CPU architecture "
            "than the one running this code."
        ) from exc

    return psycopg.connect(
        host=config.host,
        port=config.port,
        dbname=config.database,
        user=config.user,
        password=config.password,
    )


class PostgresCourtCaseRepository(CourtCaseRepository):
    def __init__(self, config, connect=None):
        self._config = config
        self._connect = connect or (lambda: open_connection(self._config))

    def ping(self) -> bool:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT 1", {})
            return cursor.fetchall()[0][0] == 1

    def upcoming_hearings(self, days_ahead: int = 7) -> list[Hearing]:
        return self._fetch_hearings(_UPCOMING_HEARINGS, {"days": days_ahead})

    def warrant_warnings(self) -> list[MissedHearing]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(_WARRANT_WARNINGS, {})
            return [MissedHearing(*row) for row in cursor.fetchall()]

    def hearings_for_case(self, case_number: str) -> list[Hearing]:
        return self._fetch_hearings(_HEARINGS_FOR_CASE, {"case_number": case_number})

    def _fetch_hearings(self, sql, params) -> list[Hearing]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(sql, params)
            return [Hearing.from_row(row) for row in cursor.fetchall()]
