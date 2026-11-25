"""Onshape link parsing and `renderq add`. Pure string work and a dry-run client: zero calls."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import write_config
from typer.testing import CliRunner

from renderq.cli import app
from renderq.config import Paths
from renderq.models import JobStatus
from renderq.onshape.ledger import ApiLedger
from renderq.onshape.links import DocRef, ElementKind, parse_link
from renderq.queue import JobQueue

runner = CliRunner()
DID = "0123456789abcdef01234567"
WID = "2222222222222222bbbbbbbb"
VID = "1111111111111111aaaaaaaa"
MID = "4444444444444444dddddddd"
EID = "eeeeeeeeeeeeeeee00000001"
PATH_W = f"/documents/{DID}/w/{WID}/e/{EID}"


def cli(*args: str) -> tuple[int, str]:
    r = runner.invoke(app, list(args))
    return r.exit_code, r.output


# -- valid shapes --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url, host",
    [
        (f"https://cad.onshape.com{PATH_W}", "cad.onshape.com"),
        (f"https://cad.onshape.com{PATH_W}/", "cad.onshape.com"),
        (f"https://cad.onshape.com{PATH_W}?renderMode=0&uiState=6745a1b2c3", "cad.onshape.com"),
        (f"https://cad.onshape.com{PATH_W}#section", "cad.onshape.com"),
        (f"https://cad.onshape.com{PATH_W}?renderMode=0#frag", "cad.onshape.com"),
        (f"HTTPS://CAD.Onshape.com{PATH_W}", "cad.onshape.com"),
        (f"cad.onshape.com{PATH_W}", "cad.onshape.com"),
        (f"cad.onshape.com{PATH_W}?configuration=default", "cad.onshape.com"),
        (f"https://aaps.onshape.com{PATH_W}", "aaps.onshape.com"),
        (f"https://my-school.enterprise.onshape.com{PATH_W}", "my-school.enterprise.onshape.com"),
        (f"https://onshape.com{PATH_W}", "onshape.com"),
        (f"  <https://cad.onshape.com{PATH_W}>  ", "cad.onshape.com"),
        (PATH_W, None),
        (PATH_W.lstrip("/"), None),
        (f"{PATH_W}?renderMode=0", None),
    ],
)
def test_valid_workspace_links(url: str, host: str | None) -> None:
    ref = parse_link(url)
    assert ref == DocRef(DID, "w", WID, EID, host)
    assert ref.kind is ElementKind.UNKNOWN
    assert not ref.immutable


@pytest.mark.parametrize("wvm, wvmid", [("w", WID), ("v", VID), ("m", MID)])
def test_wvm_kinds(wvm: str, wvmid: str) -> None:
    ref = parse_link(f"https://cad.onshape.com/documents/{DID}/{wvm}/{wvmid}/e/{EID}")
    assert (ref.wvm, ref.wvmid) == (wvm, wvmid)
    assert ref.immutable == (wvm != "w")
    assert ref.api_path("partstudios", "/featurescript") == (
        f"/api/partstudios/d/{DID}/{wvm}/{wvmid}/e/{EID}/featurescript"
    )


def test_ids_are_lowercased_and_url_is_canonical() -> None:
    ref = parse_link(f"https://cad.onshape.com/documents/{DID.upper()}/v/{VID.upper()}/e/{EID.upper()}?x=1#y")
    assert (ref.did, ref.wvmid, ref.eid) == (DID, VID, EID)
    assert ref.url == f"https://cad.onshape.com/documents/{DID}/v/{VID}/e/{EID}"
    assert parse_link(PATH_W).url == f"https://cad.onshape.com{PATH_W}"
    assert parse_link(f"https://aaps.onshape.com{PATH_W}").url.startswith("https://aaps.onshape.com/")


# -- invalid shapes ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url, why",
    [
        ("", "empty"),
        ("   ", "empty"),
        ("not a url", "spaces"),
        (f"http://cad.onshape.com{PATH_W}", "https"),
        (f"ftp://cad.onshape.com{PATH_W}", "https"),
        (f"https://example.com{PATH_W}", "not an Onshape host"),
        (f"https://evilonshape.com{PATH_W}", "not an Onshape host"),
        (f"https://cad.onshape.com.evil.com{PATH_W}", "not an Onshape host"),
        (f"https://onshape.com.evil.com{PATH_W}", "not an Onshape host"),
        (f"https://user:pw@cad.onshape.com{PATH_W}", "user name or port"),
        (f"https://cad.onshape.com:8443{PATH_W}", "user name or port"),
        ("https://cad.onshape.com/documents/abc", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID}", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID}/w/{WID}", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID}/x/{WID}/e/{EID}", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID}/W/{WID}/e/{EID}", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID[:-1]}/w/{WID}/e/{EID}", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID}0/w/{WID}/e/{EID}", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{'g' * 24}/w/{WID}/e/{EID}", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID}/w/{WID}/e/{EID}/extra", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID}/w/{WID}/x/{EID}", "expected /documents/"),
        (f"https://cad.onshape.com/api/partstudios/d/{DID}/w/{WID}/e/{EID}", "expected /documents/"),
        (f"https://cad.onshape.com{PATH_W}//", "expected /documents/"),
        ("https://cad.onshape.com/documents?nodeId=abc&resourceType=filter", "expected /documents/"),
        (f"https://cad.onshape.com/documents/{DID}/w/{WID} /e/{EID}", "spaces"),
    ],
)
def test_invalid_links(url: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_link(url)


# -- renderq add -----------------------------------------------------------------------------------


def test_add_queues_a_link_job_without_calls() -> None:
    code, out = cli("add", f"https://cad.onshape.com{PATH_W}?renderMode=0", "--student", "Ada", "--class", "P3")
    assert code == 0, out
    assert "GET   /api/documents/d/{did}/w/{wid}/currentmicroversion" in out
    assert "Estimated calls: 4." in out and "Budget: 0 of 2000 used" in out
    assert "needs fetch (Phase 5b)" in out
    [job] = JobQueue(Paths().queue_db).jobs()
    assert job.status is JobStatus.NEEDS_FETCH
    assert job.spec.kind == "link" and job.spec.source == f"https://cad.onshape.com{PATH_W}"
    assert job.spec.link is not None and job.spec.link.eid == EID and job.spec.link.kind == "unknown"
    assert (job.spec.student, job.spec.class_name) == ("Ada", "P3")
    assert ApiLedger(Paths().ledger_db).total_all_time() == 0


def test_add_version_link_plans_fewer_calls() -> None:
    code, out = cli("add", f"https://cad.onshape.com/documents/{DID}/v/{VID}/e/{EID}", "--deliver")
    assert code == 0, out
    assert "currentmicroversion" not in out
    assert "Estimated calls: 5." in out


def test_add_dry_run_queues_nothing() -> None:
    code, out = cli("add", PATH_W, "--dry-run")
    assert code == 0 and "Estimated calls: 4." in out and "nothing queued" in out
    assert JobQueue(Paths().queue_db).jobs() == []


def test_add_twice_is_one_job() -> None:
    cli("add", PATH_W)
    code, out = cli("add", f"https://cad.onshape.com{PATH_W}#again")
    assert code == 0 and "already queued as job 1" in out
    assert len(JobQueue(Paths().queue_db).jobs()) == 1


def test_link_jobs_are_skipped_by_run_and_retry() -> None:
    cli("add", PATH_W)
    code, out = cli("run")
    assert code == 0 and "nothing queued" in out
    code, out = cli("retry", "1")
    assert code == 1 and "Phase 5b" in out
    code, out = cli("status")
    assert code == 0 and f"https://cad.onshape.com{PATH_W}" in out


@pytest.mark.parametrize("bad", ["https://example.com/x", f"http://cad.onshape.com{PATH_W}", "documents/abc"])
def test_add_rejects_invalid(bad: str) -> None:
    code, _ = cli("add", bad)
    assert code == 1
    assert JobQueue(Paths().queue_db).jobs() == []


def test_enterprise_link_needs_matching_base_url(renderkit_home: Path) -> None:
    url = f"https://aaps.onshape.com{PATH_W}"
    code, out = cli("add", url)
    assert code == 1 and 'base_url = "https://aaps.onshape.com"' in out
    write_config(renderkit_home, **{"[api]\nbase_url": '"https://aaps.onshape.com"'})
    code, out = cli("add", url)
    assert code == 0, out
    code, out = cli("add", f"https://cad.onshape.com/documents/{DID}/v/{VID}/e/{EID}")
    assert code == 1 and "cad.onshape.com" in out


def test_add_refuses_past_cap(renderkit_home: Path) -> None:
    write_config(renderkit_home, **{"[api]\ncap": "3"})
    code, out = cli("add", PATH_W)
    assert code == 1 and "pass the cap" in out
    assert JobQueue(Paths().queue_db).jobs() == []


def test_batch_with_bad_line_queues_nothing(tmp_path: Path) -> None:
    p = tmp_path / "links.txt"
    p.write_text(f"https://cad.onshape.com{PATH_W} Ada\ncad.onshape.com/documents/{DID}/w/{WID}\n")
    code, out = cli("add-batch", str(p))
    assert code == 1 and "line 2" in out
    assert JobQueue(Paths().queue_db).jobs() == []
