"""Replay cassette JSON through httpx.MockTransport.

Format (fixtures/cassettes/<dir>/<name>.json)::

    {
      "synthetic": true,              # hand-written; recorded cassettes say false and name the spike
      "description": "...",
      "interactions": [
        {"request": {"method": "GET", "url": "https://cad.onshape.com/api/...", "query": {"k": "v"}},
         "response": {"status": 307, "headers": {"Location": "..."}, "json": {...} | "text": "..." | "base64": "..."}}
      ]
    }

Recorded cassettes (renderq.onshape.recorder) may replace a large or binary body with
``"omitted": {"bytes": n, "sha256": "..."}``; it replays as an empty body.

Interactions are matched in order. A request that doesn't match the next interaction, or a
cassette with interactions left over, fails the test. Recorded cassettes must have keys scrubbed.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx

CASSETTES = Path(__file__).resolve().parents[2] / "fixtures" / "cassettes"


class CassetteMismatch(AssertionError):
    pass


class Cassette:
    def __init__(self, name: str | Path) -> None:
        """A name under fixtures/cassettes/ (no .json), or a path to any cassette file."""
        self.path = name if isinstance(name, Path) else CASSETTES / f"{name}.json"
        self.data: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        self.interactions: list[dict[str, Any]] = self.data["interactions"]
        self.index = 0
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.index >= len(self.interactions):
            raise CassetteMismatch(f"unexpected extra request {request.method} {request.url}")
        it = self.interactions[self.index]
        self.index += 1
        want = it["request"]
        got_url = request.url.copy_with(query=None)
        if request.method != want["method"] or str(got_url) != want["url"]:
            raise CassetteMismatch(f"expected {want['method']} {want['url']}, got {request.method} {got_url}")
        if "query" in want and dict(request.url.params) != want["query"]:
            raise CassetteMismatch(f"query {dict(request.url.params)} != {want['query']}")
        resp = it["response"]
        headers = dict(resp.get("headers", {}))
        if "json" in resp:
            content = json.dumps(resp["json"]).encode()
            headers.setdefault("Content-Type", "application/json")
        elif "omitted" in resp:
            content = b""  # a recorded body too big or too binary for git (renderq.onshape.recorder)
        elif "base64" in resp:
            content = base64.b64decode(resp["base64"])
        else:
            content = str(resp.get("text", "")).encode()
        return httpx.Response(resp["status"], headers=headers, content=content)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    @property
    def done(self) -> bool:
        return self.index == len(self.interactions)
