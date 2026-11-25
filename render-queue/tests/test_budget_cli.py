"""`renderq budget`, `add-batch`, `keys`, and doctor's budget line. No calls are made."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import keyring
from conftest import Fakes, write_config
from typer.testing import CliRunner

from renderq.cli import app
from renderq.config import Paths
from renderq.models import JobStatus
from renderq.onshape.ledger import ApiLedger
from renderq.queue import JobQueue

runner = CliRunner()
DID = "0123456789abcdef01234567"
WID = "2222222222222222bbbbbbbb"
VID = "1111111111111111aaaaaaaa"
EID = "eeeeeeeeeeeeeeee00000001"


def cli(*args: str, input: str | None = None) -> tuple[int, str]:
    r = runner.invoke(app, list(args), input=input)
    return r.exit_code, r.output


def seed(n: int) -> None:
    ledger = ApiLedger(Paths().ledger_db)
    for i in range(n):
        path = f"/api/partstudios/d/{DID}/w/{WID}/e/{EID}/gltf" if i % 2 else f"/api/documents/d/{DID}"
        ledger.record("GET", path, 200, host="cad.onshape.com", at=datetime.now(UTC))


def batch_file(tmp_path: Path, n: int) -> Path:
    lines = ["# Period 3 links", ""]
    for i in range(n):
        wvm = "v/" + VID if i % 2 else "w/" + WID
        lines.append(f"https://cad.onshape.com/documents/{DID}/{wvm}/e/{EID} Student {i}")
    p = tmp_path / "links.txt"
    p.write_text("\n".join(lines) + "\n")
    return p


def test_budget_empty() -> None:
    code, out = cli("budget")
    assert code == 0
    assert "cap 2000. Used 0, left 2000." in out
    assert "No calls recorded" in out


def test_budget_by_endpoint_and_month() -> None:
    seed(5)
    code, out = cli("budget")
    assert code == 0
    assert "Used 5, left 1995" in out
    assert "GET    /api/documents/d/{did}" in out
    assert "/api/partstudios/d/{did}/w/{wid}/e/{eid}/gltf" in out
    assert datetime.now(UTC).strftime("%Y-%m") in out


def test_add_batch_dry_run(tmp_path: Path) -> None:
    code, out = cli("add-batch", str(batch_file(tmp_path, 4)), "--dry-run")
    assert code == 0, out
    assert "4 link(s), about 3.5 API calls each" in out
    assert "Estimated calls: 14" in out and "nothing queued" in out
    assert JobQueue(Paths().queue_db).jobs() == []
    assert ApiLedger(Paths().ledger_db).total_all_time() == 0


def test_add_batch_queues_links_without_calls(tmp_path: Path) -> None:
    f = batch_file(tmp_path, 2)
    code, out = cli("add-batch", str(f), "--class", "Period 3")
    assert code == 0, out
    assert "Estimated calls: 7" in out and "No API calls were made" in out
    jobs = JobQueue(Paths().queue_db).jobs()
    assert [j.status for j in jobs] == [JobStatus.NEEDS_FETCH] * 2
    assert [j.spec.student for j in jobs] == ["Student 0", "Student 1"]
    assert {j.spec.class_name for j in jobs} == {"Period 3"}
    assert ApiLedger(Paths().ledger_db).total_all_time() == 0
    # Running the batch again doesn't queue the same links twice.
    code, out = cli("add-batch", str(f))
    assert code == 0 and out.count("already queued") == 2
    assert len(JobQueue(Paths().queue_db).jobs()) == 2


def test_add_batch_refuses_past_cap(tmp_path: Path, renderkit_home: Path) -> None:
    write_config(renderkit_home, **{"[api]\ncap": "5"})
    seed(3)
    code, out = cli("add-batch", str(batch_file(tmp_path, 1)), "--yes")
    assert code == 1
    assert "pass the cap" in out
    assert JobQueue(Paths().queue_db).jobs() == []


def test_add_batch_bad_link(tmp_path: Path) -> None:
    p = tmp_path / "links.txt"
    p.write_text("https://example.com/not-onshape\n")
    code, out = cli("add-batch", str(p))
    assert code == 1 and "line 1" in out


def test_keys_set_stores_json_and_prints_nothing_secret() -> None:
    code, out = cli("keys", "set", input="AK-visible-nowhere\nSK-visible-nowhere\n")
    assert code == 0, out
    assert "visible-nowhere" not in out
    raw = keyring.get_password("renderkit-onshape", "default")
    assert raw is not None and "SK-visible-nowhere" in raw


def test_doctor_budget_line(fakes: Fakes) -> None:
    seed(2)
    code, out = cli("doctor")
    assert "[  ok] api budget: 2 of 2000 capped calls used (1998 left)" in out
