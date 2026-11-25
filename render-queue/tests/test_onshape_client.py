"""OnshapeClient, the ledger, and keys, against synthetic cassettes. Zero live calls."""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import keyring
import pytest
from cassette import Cassette
from conftest import NetworkBlocked

from renderq.onshape.client import (
    AllocationExhausted,
    BudgetExceeded,
    OnshapeClient,
    OnshapeHTTPError,
    TranslationFailed,
    TranslationTimeout,
    hmac_headers,
    plan_link_job,
)
from renderq.onshape.keys import KEYRING_SERVICE, ApiKeys, MissingKeyError, load_keys, store_keys
from renderq.onshape.ledger import ApiLedger, budget_year, endpoint_template
from renderq.onshape.links import parse_link

DID = "0123456789abcdef01234567"
VID = "1111111111111111aaaaaaaa"
WID = "2222222222222222bbbbbbbb"
EID = "eeeeeeeeeeeeeeee00000001"
TID = "3333333333333333cccccccc"
ACCESS = "AKfakeAccessKey0123456789"
SECRET = "SKfakeSecretKey9876543210-DO-NOT-LEAK"
KEYS = ApiKeys(ACCESS, SECRET)
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)

VERSION_GLTF = f"/api/partstudios/d/{DID}/v/{VID}/e/{EID}/gltf"
VERSION_FS = f"/api/partstudios/d/{DID}/v/{VID}/e/{EID}/featurescript"


class Sleeps(list[float]):
    def __call__(self, s: float) -> None:
        self.append(s)


@pytest.fixture
def ledger(tmp_path: Path) -> ApiLedger:
    return ApiLedger(tmp_path / "ledger.sqlite")


MakeClient = Callable[..., OnshapeClient]


@pytest.fixture
def make(tmp_path: Path, ledger: ApiLedger) -> MakeClient:
    def _make(transport: httpx.BaseTransport | None, **kw: object) -> OnshapeClient:
        opts: dict[str, object] = {"cap": 2000, "keys": KEYS, "sleep": Sleeps(), "clock": lambda: NOW}
        opts.update(kw)
        return OnshapeClient(ledger, tmp_path / "cache", transport=transport, **opts)  # type: ignore[arg-type]

    return _make


def refuse_all() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"no request expected, got {request.method} {request.url}")

    return httpx.MockTransport(handler)


# -- cassettes are synthetic -------------------------------------------------------------------


def test_cassettes_are_marked_synthetic() -> None:
    from cassette import CASSETTES

    files = sorted((CASSETTES / "synthetic").glob("*.json"))
    assert files
    for f in files:
        c = Cassette(f"synthetic/{f.stem}")
        assert c.data["synthetic"] is True
        assert "NOT recorded" in c.data["notice"]


# -- export redirect, auth, cache --------------------------------------------------------------


def test_export_307_records_both_hops(make: MakeClient, ledger: ApiLedger) -> None:
    cas = Cassette("synthetic/gltf_export_redirect")
    client = make(cas.transport())
    data = client.download(VERSION_GLTF, params={"outputSeparateFaceNodes": False})
    assert data.startswith(b"glTF")
    assert cas.done
    assert ledger.used(NOW) == 2
    assert ledger.by_endpoint(NOW) == [
        ("GET", "/api/documents/d/{did}/externaldata/{id}", 1),
        ("GET", "/api/partstudios/d/{did}/v/{vid}/e/{eid}/gltf", 1),
    ]
    for req in cas.requests:
        assert req.headers["Authorization"].startswith(f"On {ACCESS}:HmacSHA256:")
        assert req.headers["On-Nonce"] and req.headers["Date"].endswith("GMT")


def test_version_responses_are_cached_forever(make: MakeClient, ledger: ApiLedger, tmp_path: Path) -> None:
    make(Cassette("synthetic/gltf_export_redirect").transport()).download(
        VERSION_GLTF, params={"outputSeparateFaceNodes": False}
    )
    again = make(refuse_all())  # a fresh client, same cache dir: no request at all
    data = again.download(VERSION_GLTF, params={"outputSeparateFaceNodes": False})
    assert data.startswith(b"glTF")
    assert ledger.used(NOW) == 2
    # Different query, different cache entry.
    with pytest.raises(AssertionError, match="no request expected"):
        again.download(VERSION_GLTF, params={"outputSeparateFaceNodes": True})


def test_featurescript_eval_on_version_is_cached(make: MakeClient, ledger: ApiLedger) -> None:
    body = {"script": "function(context is Context, queries) { return {}; }"}
    cas = Cassette("synthetic/featurescript_eval")
    first = make(cas.transport()).post_json(VERSION_FS, body)
    assert first["result"]["btType"].startswith("BTFSValueMap")
    second = make(refuse_all()).post_json(VERSION_FS, body)
    assert second == first
    assert ledger.used(NOW) == 1


def test_workspace_reads_are_not_cached(make: MakeClient, ledger: ApiLedger) -> None:
    cas = Cassette("synthetic/workspace_get")
    client = make(cas.transport())
    path = f"/api/documents/d/{DID}/w/{WID}/currentmicroversion"
    client.get_json(path)
    client.get_json(path)
    assert cas.done and ledger.used(NOW) == 2
    assert not OnshapeClient.cacheable("GET", path)
    assert OnshapeClient.cacheable("GET", VERSION_GLTF)
    assert not OnshapeClient.cacheable("POST", f"/api/partstudios/d/{DID}/v/{VID}/e/{EID}/translations")


def test_offhost_redirect_gets_no_credentials(make: MakeClient, ledger: ApiLedger) -> None:
    cas = Cassette("synthetic/gltf_export_offhost_redirect")
    make(cas.transport()).download(VERSION_GLTF)
    assert "Authorization" in cas.requests[0].headers
    assert "Authorization" not in cas.requests[1].headers
    assert ledger.used(NOW) == 2


def test_basic_auth(make: MakeClient) -> None:
    cas = Cassette("synthetic/workspace_get")
    make(cas.transport(), auth="basic").get_json(f"/api/documents/d/{DID}/w/{WID}/currentmicroversion")
    token = base64.b64encode(f"{ACCESS}:{SECRET}".encode()).decode()
    assert cas.requests[0].headers["Authorization"] == f"Basic {token}"


def test_hmac_signature_known_answer() -> None:
    url = httpx.URL(f"https://cad.onshape.com{VERSION_GLTF}", params={"a": "1", "b": "x y"})
    when = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    h = hmac_headers(KEYS, "GET", url, "application/json", now=when, nonce="N" * 25)
    assert h["Date"] == "Fri, 02 Jan 2026 03:04:05 GMT"
    to_sign = f"GET\n{'N' * 25}\n{h['Date']}\napplication/json\n{VERSION_GLTF}\na=1&b=x+y\n".lower()
    sig = base64.b64encode(hmac.new(SECRET.encode(), to_sign.encode(), hashlib.sha256).digest()).decode()
    assert h["Authorization"] == f"On {ACCESS}:HmacSHA256:{sig}"


# -- budget ------------------------------------------------------------------------------------


def test_cap_refuses_before_sending(make: MakeClient, ledger: ApiLedger) -> None:
    cas = Cassette("synthetic/workspace_get")
    client = make(cas.transport(), cap=1)
    path = f"/api/documents/d/{DID}/w/{WID}/currentmicroversion"
    client.get_json(path)
    with pytest.raises(BudgetExceeded, match="1 of 1"):
        client.get_json(path)
    assert len(cas.requests) == 1
    assert ledger.used(NOW) == 1


def test_cap_reserves_both_export_hops(make: MakeClient, ledger: ApiLedger) -> None:
    with pytest.raises(BudgetExceeded):
        make(refuse_all(), cap=1).download(VERSION_GLTF)
    assert ledger.used(NOW) == 0


def test_cache_hits_ignore_the_cap(make: MakeClient) -> None:
    make(Cassette("synthetic/gltf_export_redirect").transport()).download(
        VERSION_GLTF, params={"outputSeparateFaceNodes": False}
    )
    assert make(refuse_all(), cap=0).download(VERSION_GLTF, params={"outputSeparateFaceNodes": False})


def test_402_is_not_counted(make: MakeClient, ledger: ApiLedger) -> None:
    with pytest.raises(AllocationExhausted):
        make(Cassette("synthetic/allocation_exhausted").transport()).get_json(f"/api/documents/d/{DID}")
    assert ledger.used(NOW) == 0


def test_other_errors_raise_without_secrets(make: MakeClient, ledger: ApiLedger) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(404, json={"message": "nope"}))
    with pytest.raises(OnshapeHTTPError) as e:
        make(transport).get_json(f"/api/documents/d/{DID}")
    assert "/api/documents/d/{did}" in str(e.value)
    assert SECRET not in str(e.value) and ACCESS not in str(e.value)
    assert ledger.used(NOW) == 0


# -- polling -----------------------------------------------------------------------------------


def test_translation_polls_with_backoff(make: MakeClient, ledger: ApiLedger) -> None:
    cas = Cassette("synthetic/translation_poll")
    sleeps = Sleeps()
    client = make(cas.transport(), sleep=sleeps)
    start = client.post_json(f"/api/partstudios/d/{DID}/w/{WID}/e/{EID}/translations", {"formatName": "GLTF"})
    done = client.poll_translation(start["id"])
    assert done["requestState"] == "DONE"
    assert sleeps == [5, 10, 20]
    assert ledger.used(NOW) == 4  # the start and every poll count
    assert ledger.by_endpoint(NOW)[0] == ("GET", "/api/translations/{tid}", 3)


def test_translation_poll_cap_and_backoff_ceiling(make: MakeClient, ledger: ApiLedger) -> None:
    active = httpx.MockTransport(lambda r: httpx.Response(200, json={"id": TID, "requestState": "ACTIVE"}))
    sleeps = Sleeps()
    with pytest.raises(TranslationTimeout):
        make(active, sleep=sleeps, max_polls=6).poll_translation(TID)
    assert sleeps == [5, 10, 20, 40, 40, 40]
    assert ledger.used(NOW) == 6


def test_translation_failure(make: MakeClient) -> None:
    with pytest.raises(TranslationFailed, match="synthetic failure"):
        make(Cassette("synthetic/translation_failed").transport()).poll_translation(TID)


# -- dry run and estimate ----------------------------------------------------------------------


def test_dry_run_counts_without_calling(make: MakeClient, ledger: ApiLedger) -> None:
    client = make(refuse_all(), dry_run=True)
    client.get_json(f"/api/documents/d/{DID}/w/{WID}/currentmicroversion")
    client.download(VERSION_GLTF)
    client.poll_translation(TID)
    est = client.estimate()
    assert est.planned == 4
    assert [c.endpoint for c in client.planned][1] == "/api/partstudios/d/{did}/v/{vid}/e/{eid}/gltf"
    assert ledger.used(NOW) == 0
    assert est.fits and est.remaining == 2000


def test_plan_link_job() -> None:
    ws = parse_link(f"https://cad.onshape.com/documents/{DID}/w/{WID}/e/{EID}")
    ver = parse_link(f"https://cad.onshape.com/documents/{DID}/v/{VID}/e/{EID}")
    assert sum(c.hops for c in plan_link_job(ws)) == 4
    assert sum(c.hops for c in plan_link_job(ver)) == 3
    assert sum(c.hops for c in plan_link_job(ws, deliver=True)) == 6


def test_client_without_mock_transport_cannot_reach_network(make: MakeClient) -> None:
    with pytest.raises(NetworkBlocked):
        make(None).get_json(f"/api/documents/d/{DID}")


# -- secrets -----------------------------------------------------------------------------------


def test_secrets_never_reach_disk_or_repr(make: MakeClient, ledger: ApiLedger, tmp_path: Path) -> None:
    make(Cassette("synthetic/gltf_export_redirect").transport()).download(
        VERSION_GLTF, params={"outputSeparateFaceNodes": False}
    )
    blobs = [ledger.db_path.read_bytes()] + [p.read_bytes() for p in (tmp_path / "cache").iterdir()]
    for blob in blobs:
        assert SECRET.encode() not in blob and ACCESS.encode() not in blob
    assert SECRET not in repr(KEYS) and ACCESS not in repr(KEYS)
    assert SECRET not in repr(make(refuse_all()))


def test_keys_roundtrip_in_fake_keyring() -> None:
    with pytest.raises(MissingKeyError):
        load_keys("default")
    store_keys(KEYS, "default")
    raw = keyring.get_password(KEYRING_SERVICE, "default")
    assert raw is not None and '"accessKey"' in raw
    assert load_keys("default") == KEYS
    keyring.set_password(KEYRING_SERVICE, "broken", "not json")
    with pytest.raises(MissingKeyError) as e:
        load_keys("broken")
    assert "not json" not in str(e.value)


def test_keys_load_lazily(make: MakeClient) -> None:
    calls: list[int] = []

    def loader() -> ApiKeys:
        calls.append(1)
        return KEYS

    client = make(refuse_all(), keys=None, key_loader=loader, dry_run=True)
    client.get_json(f"/api/documents/d/{DID}")
    assert calls == []  # a dry run never touches the keyring


# -- ledger and links --------------------------------------------------------------------------


def test_budget_year_boundary() -> None:
    y = budget_year(datetime(2026, 7, 31, 23, 0, tzinfo=UTC), "08-01")
    assert (str(y.start), str(y.end)) == ("2025-08-01", "2026-08-01")
    y = budget_year(datetime(2026, 8, 1, 0, 0, tzinfo=UTC), "08-01")
    assert str(y.start) == "2026-08-01"


def test_ledger_counts_only_2xx_3xx_in_this_year(ledger: ApiLedger) -> None:
    for status in (200, 204, 307, 302, 400, 402, 404, 500):
        ledger.record("GET", f"/api/documents/d/{DID}", status, host="cad.onshape.com", at=NOW)
    ledger.record("GET", f"/api/documents/d/{DID}", 200, host="cad.onshape.com", at=datetime(2025, 12, 31, tzinfo=UTC))
    assert ledger.used(NOW) == 4
    assert ledger.total_all_time() == 5
    assert ledger.by_month(NOW) == [("2026-11", 4)]


def test_endpoint_template() -> None:
    assert endpoint_template(f"/api/partstudios/d/{DID}/w/{WID}/e/{EID}/gltf") == (
        "/api/partstudios/d/{did}/w/{wid}/e/{eid}/gltf"
    )
    assert endpoint_template(f"/api/translations/{TID}") == "/api/translations/{tid}"


def test_parse_link() -> None:
    ref = parse_link(f"https://cad.onshape.com/documents/{DID}/v/{VID}/e/{EID}")
    assert ref.immutable and ref.api_path("partstudios", "/gltf") == VERSION_GLTF
    for bad in ("http://cad.onshape.com/documents/x", "https://example.com/documents/a/w/b/e/c", "not a url"):
        with pytest.raises(ValueError):
            parse_link(bad)
