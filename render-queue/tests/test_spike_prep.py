"""Spikes S4 and S5 prep: the FeatureScript evaluation helpers, the cassette recorder, and both
spike scripts in dry-run and (against synthetic cassettes) live mode. Zero live calls."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import httpx
import pytest
from cassette import Cassette
from glbgen import sample_cubes, write_glb

from renderq.config import REPO_ROOT, Config, Paths
from renderq.onshape import make_client
from renderq.onshape.client import OnshapeError
from renderq.onshape.fseval import (
    S5_PROBE,
    FsEvalError,
    decode,
    decode_response,
    load_lambda,
    parse_probe,
)
from renderq.onshape.keys import ApiKeys, store_keys
from renderq.onshape.ledger import ApiLedger
from renderq.onshape.recorder import SCRUB, RecordingTransport, scrub_json, scrub_url

sys.path.insert(0, str(REPO_ROOT / "spikes" / "s4"))
sys.path.insert(0, str(REPO_ROOT / "spikes" / "s5"))

import run_s4  # noqa: E402
import run_s5  # noqa: E402

DID = "0123456789abcdef01234567"
WID = "2222222222222222bbbbbbbb"
EID = "eeeeeeeeeeeeeeee00000001"
WS_LINK = f"https://cad.onshape.com/documents/{DID}/w/{WID}/e/{EID}"
ACCESS = "AKfakeAccessKey0123456789"
SECRET = "SKfakeSecretKey9876543210-DO-NOT-LEAK"


def ledger_total() -> int:
    return ApiLedger(Paths().ledger_db).total_all_time()


def never_asked(question: str) -> bool:
    raise AssertionError(f"should not ask: {question}")


# -- the S5 lambda and decoding -------------------------------------------------------------------


def test_probe_lambda_loads_without_its_comment_header() -> None:
    script = load_lambda()
    assert script.startswith("function(context is Context, queries is map)")
    assert "rk-eval-lambda" not in script and "FeatureScript " not in script
    for needle in ("PropertyType.MATERIAL", "PropertyType.APPEARANCE", "getAttributes", "evBox3d", "renderKit_request"):
        assert needle in script
    assert "VERIFY" in S5_PROBE.read_text(encoding="utf-8")


def test_load_lambda_rejects_a_feature_studio(tmp_path: Path) -> None:
    p = tmp_path / "Studio.fs"
    p.write_text('FeatureScript 0;\nimport(path : "onshape/std/common.fs", version : "0.0");\n')
    with pytest.raises(FsEvalError):
        load_lambda(p)


def test_decode_both_type_name_forms() -> None:
    assert decode({"btType": "BTFSValueString-1422", "message": {"value": "x"}}) == "x"
    assert decode({"typeName": "BTFSValueNumber", "message": {"value": 2.5}}) == 2.5
    assert decode({"btType": "BTFSValueUndefined-2003", "message": {}}) is None
    arr = {
        "typeName": "BTFSValueArray",
        "message": {"value": [{"typeName": "BTFSValueBoolean", "message": {"value": True}}]},
    }
    assert decode(arr) == [True]


def test_decode_response_raises_on_error_notices() -> None:
    raw = {"result": None, "notices": [{"message": {"level": "ERROR", "message": "Missing semicolon"}}]}
    with pytest.raises(FsEvalError, match="Missing semicolon"):
        decode_response(raw)


def test_parse_probe_from_the_synthetic_answer() -> None:
    raw = Cassette("synthetic/s5_probe").interactions[0]["response"]["json"]
    probe = parse_probe(decode_response(raw))
    assert probe.probe_version == 1
    bracket, block = probe.parts
    assert (bracket.id, bracket.name, bracket.material_name, bracket.density_g_cm3) == (
        "JHD",
        "Bracket",
        "Aluminum - 6061",
        2.7,
    )
    assert bracket.rgb8 == (168, 34, 41)
    assert bracket.render_kit[0]["key"] == "al_anodized.red"
    assert bracket.box_max == [0.06, 0.04, 0.005]
    assert block.material_name is None and block.render_kit == [] and block.rgb8 == (165, 165, 165)
    assert probe.request["views"] == ["hero", "iso"] and probe.request["requestNumber"] == 3


# -- recorder ---------------------------------------------------------------------------------------


def test_scrubbing() -> None:
    assert scrub_url("https://x.invalid/a.glb?X-Signature=abc&Expires=1") == (
        f"https://x.invalid/a.glb?X-Signature={SCRUB}&Expires={SCRUB}"
    )
    data = {"owner": {"name": "A Person"}, "createdBy": "x", "userEmail": "a@b.c", "parts": [{"name": "Bracket"}]}
    assert scrub_json(data) == {"owner": SCRUB, "createdBy": SCRUB, "userEmail": SCRUB, "parts": [{"name": "Bracket"}]}


def test_rehearse_refuses_a_live_client() -> None:
    client = make_client(Paths(), Config())
    with pytest.raises(OnshapeError, match="dry-run"):
        client.rehearse([])


# -- S5 script ----------------------------------------------------------------------------------------


def test_s5_dry_run_plans_five_calls(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_s5.main([], confirm=never_asked) == 0
    out = capsys.readouterr().out
    assert "Planned calls: 5" in out and "Dry run: nothing sent" in out
    assert out.count("POST  /api/partstudios/d/{did}/w/{wid}/e/{eid}/featurescript") == 5
    assert ledger_total() == 0


def test_s5_live_needs_real_links(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_s5.main(["--live", "--yes"]) == 2
    assert ledger_total() == 0


def test_s5_live_asks_and_can_be_declined() -> None:
    assert run_s5.main(["--live", f"RK-01={WS_LINK}"], confirm=lambda q: False) == 1
    assert ledger_total() == 0


def test_s5_over_budget_sends_nothing() -> None:
    assert run_s5.main(["--live", "--yes", "--budget", "0", f"RK-01={WS_LINK}"]) == 1
    assert ledger_total() == 0


def test_s5_live_against_a_cassette(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store_keys(ApiKeys(ACCESS, SECRET), "default")
    cassette = Cassette("synthetic/s5_probe")
    rec_dir = tmp_path / "recorded"
    code = run_s5.main(
        ["--live", "--yes", "--cassettes", str(rec_dir), f"RK-01={WS_LINK}"], transport=cassette.transport()
    )
    assert code == 0 and cassette.done
    out = capsys.readouterr().out
    assert "RK-01: 2 part(s), probe v1" in out and "Aluminum - 6061" in out and "rgb=(168, 34, 41)" in out
    assert ledger_total() == 1
    recorded = rec_dir / "RK-01.json"
    text = recorded.read_text()
    assert SECRET not in text and ACCESS not in text and "Authorization" not in text
    data = json.loads(text)
    assert data["synthetic"] is False and data["spike"] == "S5"
    # The recording replays.
    replay = Cassette(recorded)
    client = make_client(Paths(), Config(), transport=replay.transport())
    assert client.post_json(f"/api/partstudios/d/{DID}/w/{WID}/e/{EID}/featurescript", {"script": ""})["result"]
    assert replay.done


# -- S4 script ----------------------------------------------------------------------------------------


def test_s4_dry_run_plan(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_s4.main([], confirm=never_asked) == 0
    out = capsys.readouterr().out
    assert "Planned calls: 31" in out
    assert "  gltf            8" in out and "  translation    12" in out and "  tessellated    11" in out
    assert ledger_total() == 0


def test_s4_dry_run_methods_filter(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_s4.main(["--methods", "gltf", "--partstudio", f"RK-01={WS_LINK}"]) == 0
    assert "Planned calls: 3" in capsys.readouterr().out
    assert run_s4.main(["--methods", "nope"]) == 2


def test_s4_live_needs_real_links() -> None:
    assert run_s4.main(["--live", "--yes"]) == 2
    assert ledger_total() == 0


def test_s4_live_gltf_against_a_cassette(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store_keys(ApiKeys(ACCESS, SECRET), "default")
    glb = write_glb(tmp_path / "rk01.glb", sample_cubes()).read_bytes()
    cassette = Cassette("synthetic/s4_gltf_pinned")
    cassette.interactions[-1]["response"]["base64"] = base64.b64encode(glb).decode()
    rec_dir = tmp_path / "recorded"
    args = ["--live", "--yes", "--methods", "gltf", "--cassettes", str(rec_dir), "--partstudio", f"RK-01={WS_LINK}"]
    code = run_s4.main(args, transport=cassette.transport())
    assert code == 0, capsys.readouterr()
    assert cassette.done
    assert ledger_total() == 3  # pin + 307 + download
    results = sorted((Paths().root / "spikes" / "s4").glob("s4-results-*.json"))
    row = json.loads(results[-1].read_text())["results"][0]
    assert row["calls"] == 3 and row["planned"] == 3 and row["bytes"] == len(glb) and row["names"]
    text = (rec_dir / "RK-01-gltf.json").read_text()
    assert "SECRET-SIGNATURE" not in text and SECRET not in text and "Authorization" not in text
    recorded = json.loads(text)
    last = recorded["interactions"][-1]["response"]
    assert last["omitted"]["bytes"] == len(glb) and "base64" not in last
    assert recorded["interactions"][1]["response"]["headers"]["location"].endswith(
        f"X-Signature={SCRUB}&Expires={SCRUB}"
    )


def test_recording_transport_keeps_small_json_and_omits_binary(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".bin"):
            return httpx.Response(200, headers={"Content-Type": "application/octet-stream"}, content=b"\0" * 10)
        return httpx.Response(200, json={"ok": True, "email": "a@b.c"}, headers={"Set-Cookie": "s=1"})

    rec = RecordingTransport(httpx.MockTransport(handler), "cad.onshape.com", blob_dir=tmp_path / "blobs")
    with httpx.Client(transport=rec) as c:
        c.get("https://cad.onshape.com/api/x", params={"a": "1"}, headers={"Authorization": "On secret"})
        c.get("https://cdn.invalid/f.bin?token=t")
    first, second = rec.take()
    assert first["request"]["query"] == {"a": "1"} and first["response"]["json"] == {"ok": True, "email": SCRUB}
    assert "set-cookie" not in {k.lower() for k in first["response"]["headers"]}
    assert "query" not in second["request"] and second["response"]["omitted"]["bytes"] == 10
    assert (tmp_path / "blobs" / second["response"]["omitted"]["sha256"]).is_file()
    assert rec.take() == []
