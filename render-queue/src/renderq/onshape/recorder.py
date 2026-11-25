"""Record live Onshape traffic as a scrubbed cassette (format: render-queue/tests/cassette.py).

Used only by the S4 and S5 spike scripts with `--live`. It wraps the transport handed to
OnshapeClient, so the client still sends every call and keeps the ledger; this only writes down
what came back. Scrubbing:

- Request headers are never stored, so Authorization, Date, On-Nonce and cookies can't leak.
- Query strings are stored only for requests to the Onshape API host. Off-host requests (signed
  download URLs) and `Location` headers keep their path but every query value is replaced.
- Response headers other than Content-Type, Content-Disposition and Location are dropped.
- JSON keys that name people (email, owner, createdBy, modifiedBy, ...) become "SCRUBBED".
- Binary bodies, and JSON bodies over `max_json_bytes`, are left out of the cassette and saved
  under the runtime folder instead; the cassette keeps their size and SHA-256. No binaries in git.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

SCRUB = "SCRUBBED"
PERSON_KEYS = {
    "email",
    "owner",
    "createdby",
    "modifiedby",
    "creator",
    "user",
    "userid",
    "username",
    "firstname",
    "lastname",
}
KEEP_HEADERS = {"content-type", "content-disposition", "location"}


def scrub_url(url: str) -> str:
    """Keep scheme, host and path; replace every query value (signatures, tokens, expiry)."""
    parts = urlsplit(url)
    query = urlencode([(k, SCRUB) for k, _ in parse_qsl(parts.query, keep_blank_values=True)])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def scrub_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (SCRUB if _is_person_key(k) else scrub_json(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_json(v) for v in value]
    return value


def _is_person_key(key: Any) -> bool:
    k = str(key).lower()
    return k in PERSON_KEYS or "email" in k


class RecordingTransport(httpx.BaseTransport):
    def __init__(
        self,
        inner: httpx.BaseTransport,
        api_host: str,
        *,
        blob_dir: Path,
        max_json_bytes: int = 256_000,
    ) -> None:
        self.inner = inner
        self.api_host = api_host
        self.blob_dir = blob_dir
        self.max_json_bytes = max_json_bytes
        self.interactions: list[dict[str, Any]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self.inner.handle_request(request)
        response.read()
        self.interactions.append(self._interaction(request, response))
        return response

    def close(self) -> None:
        self.inner.close()

    def _interaction(self, request: httpx.Request, response: httpx.Response) -> dict[str, Any]:
        req: dict[str, Any] = {"method": request.method, "url": str(request.url.copy_with(query=None))}
        if request.url.host == self.api_host:
            if request.url.params:
                req["query"] = dict(request.url.params)
        else:
            req["url"] = scrub_url(str(request.url.copy_with(query=None)))
        headers = {k: v for k, v in response.headers.items() if k.lower() in KEEP_HEADERS}
        if "location" in {k.lower() for k in headers}:
            headers = {k: (scrub_url(v) if k.lower() == "location" else v) for k, v in headers.items()}
        resp: dict[str, Any] = {"status": response.status_code, "headers": headers}
        resp.update(self._body(response))
        return {"request": req, "response": resp}

    def _body(self, response: httpx.Response) -> dict[str, Any]:
        content = response.content
        if not content:
            return {"text": ""}
        ctype = response.headers.get("content-type", "").lower()
        if "json" in ctype and len(content) <= self.max_json_bytes:
            try:
                return {"json": scrub_json(json.loads(content))}
            except ValueError:
                pass
        digest = hashlib.sha256(content).hexdigest()
        self.blob_dir.mkdir(parents=True, exist_ok=True)
        (self.blob_dir / digest).write_bytes(content)
        return {"omitted": {"bytes": len(content), "sha256": digest, "contentType": ctype}}

    def take(self) -> list[dict[str, Any]]:
        """The interactions recorded since the last take(), so one run can write several cassettes."""
        out, self.interactions = self.interactions, []
        return out

    def cassette(
        self, *, spike: str, description: str, interactions: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        return {
            "synthetic": False,
            "spike": spike,
            "recordedAt": datetime.now(UTC).isoformat(timespec="seconds"),
            "description": description,
            "notice": "Recorded from Onshape with keys scrubbed. Large and binary bodies are omitted (size + SHA-256).",
            "interactions": self.take() if interactions is None else interactions,
        }

    def write(
        self, path: Path, *, spike: str, description: str, interactions: list[dict[str, Any]] | None = None
    ) -> Path:
        """Write a cassette of `interactions` (default: everything since the last take())."""
        path.parent.mkdir(parents=True, exist_ok=True)
        data = self.cassette(spike=spike, description=description, interactions=interactions)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path
