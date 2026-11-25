"""The API ledger: one SQLite row per Onshape response that counts against the allocation.

Onshape counts every 2xx and 3xx response (https://onshape-public.github.io/docs/auth/limits/),
so an export that answers 307 and its follow-up download are two rows.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    day TEXT NOT NULL,
    method TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    host TEXT NOT NULL,
    status INTEGER NOT NULL,
    hop INTEGER NOT NULL DEFAULT 1,
    job_id INTEGER
);
CREATE INDEX IF NOT EXISTS calls_day ON calls (day);
"""

_ID = r"[0-9a-fA-F]{24}"
_TEMPLATES = [
    (re.compile(rf"/d/{_ID}"), "/d/{did}"),
    (re.compile(rf"/w/{_ID}"), "/w/{wid}"),
    (re.compile(rf"/v/{_ID}"), "/v/{vid}"),
    (re.compile(rf"/m/{_ID}"), "/m/{mid}"),
    (re.compile(rf"/e/{_ID}"), "/e/{eid}"),
    (re.compile(rf"/translations/{_ID}"), "/translations/{tid}"),
    (re.compile(rf"/{_ID}(?=/|$)"), "/{id}"),
]


def endpoint_template(path: str) -> str:
    """Replace Onshape ids in a path so the ledger groups calls by endpoint, not by document."""
    for pattern, repl in _TEMPLATES:
        path = pattern.sub(repl, path)
    return path


def counts(status: int) -> bool:
    return 200 <= status < 400


@dataclass(frozen=True)
class BudgetYear:
    start: date
    end: date  # exclusive


def budget_year(now: datetime, year_start: str) -> BudgetYear:
    """The allocation year that contains `now`. `year_start` is MM-DD (UTC)."""
    month, day = (int(x) for x in year_start.split("-"))
    today = now.astimezone(UTC).date()
    start = date(today.year, month, day)
    if today < start:
        start = date(today.year - 1, month, day)
    return BudgetYear(start, date(start.year + 1, month, day))


class ApiLedger:
    def __init__(self, db_path: Path, year_start: str = "01-01") -> None:
        self.db_path = db_path
        self.year_start = year_start
        budget_year(datetime.now(UTC), year_start)  # validate early
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def record(
        self,
        method: str,
        path: str,
        status: int,
        *,
        host: str,
        hop: int = 1,
        job_id: int | None = None,
        at: datetime | None = None,
    ) -> None:
        if not counts(status):
            return
        ts = (at or datetime.now(UTC)).astimezone(UTC)
        with self._conn() as c:
            c.execute(
                "INSERT INTO calls (ts, day, method, endpoint, host, status, hop, job_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts.isoformat(timespec="seconds"),
                    ts.date().isoformat(),
                    method.upper(),
                    endpoint_template(path),
                    host,
                    status,
                    hop,
                    job_id,
                ),
            )

    def year(self, now: datetime | None = None) -> BudgetYear:
        return budget_year(now or datetime.now(UTC), self.year_start)

    def used(self, now: datetime | None = None) -> int:
        y = self.year(now)
        with self._conn() as c:
            row = c.execute(
                "SELECT COUNT(*) FROM calls WHERE day >= ? AND day < ?", (y.start.isoformat(), y.end.isoformat())
            ).fetchone()
        return int(row[0])

    def by_endpoint(self, now: datetime | None = None) -> list[tuple[str, str, int]]:
        y = self.year(now)
        with self._conn() as c:
            rows = c.execute(
                "SELECT method, endpoint, COUNT(*) FROM calls WHERE day >= ? AND day < ?"
                " GROUP BY method, endpoint ORDER BY COUNT(*) DESC, endpoint",
                (y.start.isoformat(), y.end.isoformat()),
            ).fetchall()
        return [(str(m), str(e), int(n)) for m, e, n in rows]

    def by_month(self, now: datetime | None = None) -> list[tuple[str, int]]:
        y = self.year(now)
        with self._conn() as c:
            rows = c.execute(
                "SELECT substr(day, 1, 7), COUNT(*) FROM calls WHERE day >= ? AND day < ? GROUP BY 1 ORDER BY 1",
                (y.start.isoformat(), y.end.isoformat()),
            ).fetchall()
        return [(str(m), int(n)) for m, n in rows]

    def total_all_time(self) -> int:
        with self._conn() as c:
            return int(c.execute("SELECT COUNT(*) FROM calls").fetchone()[0])
