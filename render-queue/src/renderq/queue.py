"""The job queue: one stdlib sqlite3 table. Stage outputs live in each job's folder."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from renderq.models import JobSpec, JobStatus

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL,
    kind TEXT NOT NULL,
    student TEXT NOT NULL,
    class_name TEXT NOT NULL,
    spec TEXT NOT NULL,
    last_stage TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    outbox TEXT
);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Job:
    id: int
    created_at: str
    updated_at: str
    status: JobStatus
    spec: JobSpec
    last_stage: str | None
    attempts: int
    error: str | None
    outbox: str | None

    @property
    def created(self) -> datetime:
        return datetime.fromisoformat(self.created_at)


class JobQueue:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _row(r: sqlite3.Row) -> Job:
        return Job(
            id=r["id"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            status=JobStatus(r["status"]),
            spec=JobSpec.model_validate_json(r["spec"]),
            last_stage=r["last_stage"],
            attempts=r["attempts"],
            error=r["error"],
            outbox=r["outbox"],
        )

    def add(self, spec: JobSpec, created_at: str | None = None, status: JobStatus = JobStatus.QUEUED) -> Job:
        ts = created_at or now_iso()
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO jobs (created_at, updated_at, status, kind, student, class_name, spec)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (ts, ts, status.value, spec.kind, spec.student, spec.class_name, spec.model_dump_json()),
            )
            job_id = cur.lastrowid
        assert job_id is not None
        return self.get(job_id)

    def get(self, job_id: int) -> Job:
        with self._conn() as c:
            r = c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if r is None:
            raise KeyError(f"no job {job_id}")
        return self._row(r)

    def jobs(self, status: JobStatus | None = None) -> list[Job]:
        with self._conn() as c:
            if status is None:
                rows = c.execute("SELECT * FROM jobs ORDER BY id").fetchall()
            else:
                rows = c.execute("SELECT * FROM jobs WHERE status = ? ORDER BY id", (status.value,)).fetchall()
        return [self._row(r) for r in rows]

    def pending(self, limit: int | None = None) -> list[Job]:
        jobs = self.jobs(JobStatus.QUEUED)
        return jobs[:limit] if limit is not None else jobs

    def update(
        self,
        job_id: int,
        *,
        status: JobStatus | None = None,
        last_stage: str | None = None,
        error: str | None = None,
        clear_error: bool = False,
        outbox: str | None = None,
        bump_attempts: bool = False,
    ) -> None:
        sets = ["updated_at = ?"]
        args: list[object] = [now_iso()]
        if status is not None:
            sets.append("status = ?")
            args.append(status.value)
        if last_stage is not None:
            sets.append("last_stage = ?")
            args.append(last_stage)
        if error is not None:
            sets.append("error = ?")
            args.append(error)
        elif clear_error:
            sets.append("error = NULL")
        if outbox is not None:
            sets.append("outbox = ?")
            args.append(outbox)
        if bump_attempts:
            sets.append("attempts = attempts + 1")
        args.append(job_id)
        with self._conn() as c:
            c.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", args)

    def retry(self, job_id: int) -> Job:
        job = self.get(job_id)
        if job.status == JobStatus.RUNNING:
            raise ValueError(f"job {job_id} is running")
        if job.status == JobStatus.NEEDS_FETCH:
            raise ValueError(f"job {job_id} is an Onshape link waiting for the Phase 5b fetch")
        self.update(job_id, status=JobStatus.QUEUED, clear_error=True)
        return self.get(job_id)

    def recover_stale(self) -> int:
        """Jobs left RUNNING by a crash or Ctrl-C go back to QUEUED. Their finished stages are kept."""
        with self._conn() as c:
            cur = c.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE status = ?",
                (JobStatus.QUEUED.value, now_iso(), JobStatus.RUNNING.value),
            )
            return cur.rowcount

    def delete(self, job_id: int) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def older_than(self, cutoff: datetime) -> list[Job]:
        return [j for j in self.jobs() if j.created < cutoff]
