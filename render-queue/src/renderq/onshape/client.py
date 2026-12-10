"""OnshapeClient: the ONLY code in this repo allowed to talk to the Onshape API (CLAUDE.md).

Budget rules it enforces (docs/plan.md, "Onshape API budget"):

- Every 2xx and 3xx response is written to the ledger, by endpoint and date.
- A call that would go past the cap (default 80% of Render Kit's 2,500 a year, inside the AAPS
  organization's shared 10,000) is refused before it is sent.
- Export endpoints answer 307 with a download URL. The client follows it by hand so both hops
  are recorded, and it only sends credentials to the configured Onshape host.
- Responses addressed by a version or microversion id never change, so they are cached on disk
  forever and a cache hit costs nothing.
- Asynchronous translations are polled with a 5, 10, 20, 40 s backoff (40 s after that) up to
  `max_polls`; every poll counts.
- `dry_run=True` records planned calls in `self.planned` without sending anything.

Secrets never reach logs, exceptions, or reprs.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import string
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from renderq.onshape.keys import ApiKeys, load_keys
from renderq.onshape.ledger import ApiLedger, endpoint_template
from renderq.onshape.links import DocRef

DEFAULT_BASE_URL = "https://cad.onshape.com"
POLL_DELAYS = (5.0, 10.0, 20.0, 40.0)
_IMMUTABLE = re.compile(r"/[vm]/[0-9a-fA-F]{24}(/|$)")
_NONCE_CHARS = string.ascii_letters + string.digits


class OnshapeError(RuntimeError):
    pass


class BudgetExceeded(OnshapeError):
    """The call would pass the configured cap. Nothing was sent."""


class AllocationExhausted(OnshapeError):
    """Onshape answered 402: the yearly allocation is used up until the next cycle."""


class OnshapeHTTPError(OnshapeError):
    def __init__(self, status: int, method: str, endpoint: str) -> None:
        super().__init__(f"Onshape answered {status} to {method} {endpoint}")
        self.status = status


class TranslationFailed(OnshapeError):
    pass


class TranslationTimeout(OnshapeError):
    pass


@dataclass(frozen=True)
class PlannedCall:
    method: str
    endpoint: str
    hops: int = 1
    note: str = ""


@dataclass
class Estimate:
    planned: int
    used: int
    cap: int

    @property
    def remaining(self) -> int:
        return max(0, self.cap - self.used)

    @property
    def fits(self) -> bool:
        return self.planned <= self.remaining


@dataclass
class Response:
    status: int
    content: bytes
    headers: dict[str, str] = field(default_factory=dict)
    from_cache: bool = False
    dry_run: bool = False

    def json(self) -> Any:
        return json.loads(self.content) if self.content else None


def hmac_headers(
    keys: ApiKeys,
    method: str,
    url: httpx.URL,
    content_type: str,
    *,
    now: datetime | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """Onshape API-key HMAC signature (https://onshape-public.github.io/docs/auth/apikeys/)."""
    date = format_datetime((now or datetime.now(UTC)).astimezone(UTC), usegmt=True)
    nonce = nonce or "".join(secrets.choice(_NONCE_CHARS) for _ in range(25))
    query = url.query.decode("ascii") if isinstance(url.query, bytes) else str(url.query)
    to_sign = f"{method}\n{nonce}\n{date}\n{content_type}\n{url.path}\n{query}\n".lower()
    digest = hmac.new(keys.secret_key.encode(), to_sign.encode(), hashlib.sha256).digest()
    signature = base64.b64encode(digest).decode()
    return {
        "Date": date,
        "On-Nonce": nonce,
        "Content-Type": content_type,
        "Authorization": f"On {keys.access_key}:HmacSHA256:{signature}",
    }


def basic_headers(keys: ApiKeys, content_type: str) -> dict[str, str]:
    token = base64.b64encode(f"{keys.access_key}:{keys.secret_key}".encode()).decode()
    return {"Authorization": f"Basic {token}", "Content-Type": content_type}


class OnshapeClient:
    def __init__(
        self,
        ledger: ApiLedger,
        cache_dir: Path,
        *,
        cap: int,
        base_url: str = DEFAULT_BASE_URL,
        auth: str = "hmac",
        keys: ApiKeys | None = None,
        key_loader: Callable[[], ApiKeys] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        max_polls: int = 8,
        job_id: int | None = None,
        dry_run: bool = False,
        timeout: float = 120.0,
    ) -> None:
        if auth not in ("hmac", "basic"):
            raise ValueError("auth must be 'hmac' or 'basic'")
        self.ledger = ledger
        self.cache_dir = cache_dir
        self.cap = cap
        self.base_url = base_url.rstrip("/")
        self.host = urlparse(self.base_url).hostname or ""
        self.auth = auth
        self._keys = keys
        self._key_loader = key_loader or load_keys
        self.sleep = sleep
        self.clock = clock
        self.max_polls = max_polls
        self.job_id = job_id
        self.dry_run = dry_run
        self.planned: list[PlannedCall] = []
        # follow_redirects=False: the 307 hop is handled (and recorded) by hand.
        self._http = httpx.Client(transport=transport, follow_redirects=False, timeout=timeout)

    def __repr__(self) -> str:
        return f"OnshapeClient(base_url={self.base_url!r}, cap={self.cap}, dry_run={self.dry_run})"

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OnshapeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- budget -----------------------------------------------------------------------------

    def used(self) -> int:
        return self.ledger.used(self.clock())

    def remaining(self) -> int:
        return max(0, self.cap - self.used())

    def estimate(self, planned: list[PlannedCall] | None = None) -> Estimate:
        calls = self.planned if planned is None else planned
        return Estimate(sum(c.hops for c in calls), self.used(), self.cap)

    def rehearse(self, calls: Iterable[PlannedCall]) -> Estimate:
        """Send a call plan through request()'s dry-run path and estimate it. Dry-run clients only."""
        if not self.dry_run:
            raise OnshapeError("rehearse() only runs on a dry-run client; it would spend calls")
        for c in calls:
            self.request(c.method, c.endpoint, expected_hops=c.hops, note=c.note)
        return self.estimate()

    def _check_budget(self, hops: int, endpoint: str) -> None:
        used = self.used()
        if used + hops > self.cap:
            raise BudgetExceeded(
                f"refusing {endpoint}: {used} of {self.cap} capped calls used this year, this needs {hops}"
            )

    # -- cache ------------------------------------------------------------------------------

    @staticmethod
    def cacheable(method: str, path: str) -> bool:
        """Version/microversion-addressed GETs, and FeatureScript evaluations against them."""
        if not _IMMUTABLE.search(path):
            return False
        return method == "GET" or (method == "POST" and path.endswith("/featurescript"))

    def _cache_key(self, method: str, url: httpx.URL, body: bytes) -> str:
        h = hashlib.sha256()
        for part in (method, url.path, str(sorted(url.params.multi_items())), hashlib.sha256(body).hexdigest()):
            h.update(part.encode())
            h.update(b"\0")
        return h.hexdigest()

    def _cache_get(self, key: str) -> Response | None:
        meta = self.cache_dir / f"{key}.json"
        blob = self.cache_dir / f"{key}.bin"
        if not (meta.exists() and blob.exists()):
            return None
        info = json.loads(meta.read_text(encoding="utf-8"))
        return Response(int(info["status"]), blob.read_bytes(), dict(info.get("headers", {})), from_cache=True)

    def _cache_put(self, key: str, method: str, path: str, resp: Response) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / f"{key}.bin").write_bytes(resp.content)
        keep = {k: v for k, v in resp.headers.items() if k.lower() in ("content-type", "content-disposition")}
        info = {
            "status": resp.status,
            "headers": keep,
            "method": method,
            "endpoint": endpoint_template(path),
            "cachedAt": self.clock().isoformat(timespec="seconds"),
        }
        (self.cache_dir / f"{key}.json").write_text(json.dumps(info, indent=2), encoding="utf-8")

    # -- requests ---------------------------------------------------------------------------

    def _keys_now(self) -> ApiKeys:
        if self._keys is None:
            self._keys = self._key_loader()
        return self._keys

    def _auth_headers(self, method: str, url: httpx.URL, content_type: str) -> dict[str, str]:
        keys = self._keys_now()
        if self.auth == "basic":
            return basic_headers(keys, content_type)
        return hmac_headers(keys, method, url, content_type, now=self.clock())

    def _send(self, method: str, url: httpx.URL, body: bytes, accept: str, content_type: str) -> httpx.Response:
        headers = {"Accept": accept, "User-Agent": "renderq"}
        if url.host == self.host:
            headers.update(self._auth_headers(method, url, content_type))
        # A redirect to another host gets no credentials.
        return self._http.request(method, url, content=body or None, headers=headers)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int | bool] | None = None,
        json_body: Any = None,
        accept: str = "application/json;charset=UTF-8; qs=0.09",
        expected_hops: int = 1,
        cache: bool | None = None,
        note: str = "",
    ) -> Response:
        method = method.upper()
        endpoint = endpoint_template(path)
        if self.dry_run:
            self.planned.append(PlannedCall(method, endpoint, expected_hops, note))
            return Response(0, b"", dry_run=True)

        url = httpx.URL(self.base_url + path, params={k: _param(v) for k, v in (params or {}).items()})
        body = json.dumps(json_body).encode() if json_body is not None else b""
        use_cache = self.cacheable(method, path) if cache is None else cache
        key = self._cache_key(method, url, body) if use_cache else ""
        if use_cache:
            hit = self._cache_get(key)
            if hit is not None:
                return hit

        self._check_budget(expected_hops, f"{method} {endpoint}")
        content_type = "application/json"
        resp = self._send(method, url, body, accept, content_type)
        self._record(method, url, resp.status_code, hop=1)
        hop = 1
        while resp.status_code in (301, 302, 303, 307, 308):
            hop += 1
            if hop > 3:
                raise OnshapeHTTPError(resp.status_code, method, endpoint + " (too many redirects)")
            location = resp.headers.get("location")
            if not location:
                raise OnshapeHTTPError(resp.status_code, method, endpoint + " (redirect without Location)")
            next_url = httpx.URL(urljoin(str(url), location))
            self._check_budget(1, f"GET {endpoint_template(next_url.path)} (redirect)")
            next_method = method if resp.status_code in (307, 308) else "GET"
            next_body = body if resp.status_code in (307, 308) else b""
            resp = self._send(next_method, next_url, next_body, accept, content_type)
            self._record(next_method, next_url, resp.status_code, hop=hop)
            url = next_url

        if resp.status_code == 402:
            raise AllocationExhausted("Onshape answered 402: the yearly API allocation is used up")
        if not 200 <= resp.status_code < 300:
            raise OnshapeHTTPError(resp.status_code, method, endpoint)
        out = Response(resp.status_code, resp.content, dict(resp.headers))
        if use_cache:
            self._cache_put(key, method, path, out)
        return out

    def _record(self, method: str, url: httpx.URL, status: int, hop: int) -> None:
        self.ledger.record(method, url.path, status, host=url.host, hop=hop, job_id=self.job_id, at=self.clock())

    # -- helpers ----------------------------------------------------------------------------

    def get_json(self, path: str, params: Mapping[str, str | int | bool] | None = None, note: str = "") -> Any:
        return self.request("GET", path, params=params, note=note).json()

    def post_json(self, path: str, body: Any, note: str = "") -> Any:
        return self.request("POST", path, json_body=body, note=note).json()

    def download(self, path: str, params: Mapping[str, str | int | bool] | None = None, note: str = "") -> bytes:
        """An export that answers 307 to a download URL: two counted calls."""
        return self.request(
            "GET", path, params=params, accept="application/octet-stream", expected_hops=2, note=note
        ).content

    def poll_translation(self, translation_id: str) -> dict[str, Any]:
        """Wait for an async translation: sleep 5, 10, 20, 40, 40... seconds before each poll."""
        path = f"/api/translations/{translation_id}"
        for i in range(self.max_polls):
            self.sleep(POLL_DELAYS[min(i, len(POLL_DELAYS) - 1)])
            if self.dry_run:
                self.request("GET", path, note="translation poll")
                return {"requestState": "DONE", "dryRun": True}
            state: dict[str, Any] = self.get_json(path, note="translation poll")
            if state.get("requestState") == "DONE":
                return state
            if state.get("requestState") == "FAILED":
                raise TranslationFailed(f"translation failed: {state.get('failureReason', 'no reason given')}")
        raise TranslationTimeout(f"translation not done after {self.max_polls} polls")


def _param(v: str | int | bool) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def plan_link_job(doc: DocRef, *, deliver: bool = False, named_views: bool = False) -> list[PlannedCall]:
    """Placeholder call plan for one link job until spike S4 picks the export method.

    Assumes the synchronous glTF export (307 + download) and one FeatureScript evaluation, plus
    one call to pin the workspace to a microversion so later calls cache. A Render Request that
    names Onshape named views adds one GET (renderq.onshape.namedviews), never cached. Onshape
    delivery (S6) adds two uploads.
    """
    kind = "partstudios"
    calls = [
        PlannedCall("GET", "/api/documents/d/{did}/w/{wid}/currentmicroversion", 1, "pin microversion"),
        PlannedCall("GET", f"/api/{kind}/d/{{did}}/m/{{mid}}/e/{{eid}}/gltf", 2, "glTF export (307 + download)"),
        PlannedCall("POST", f"/api/{kind}/d/{{did}}/m/{{mid}}/e/{{eid}}/featurescript", 1, "tags + Render Request"),
    ]
    if doc.immutable:
        calls = calls[1:]  # already immutable: no pin needed
    if named_views:
        calls.append(PlannedCall("GET", f"/api/{kind}/d/{{did}}/e/{{eid}}/namedViews", 1, "named views"))
    if deliver:
        calls.append(PlannedCall("POST", "/api/blobelements/d/{did}/w/{wid}", 2, "deliver hero + contact sheet"))
    return calls
