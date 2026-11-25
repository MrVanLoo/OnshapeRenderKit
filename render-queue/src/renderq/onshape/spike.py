"""Shared plumbing for the call-spending spikes (S4 and S5, docs/spikes/).

Both scripts run the same code in two modes:

- dry run (the default): a dry-run OnshapeClient, so every call lands in `client.planned` and the
  script prints the plan. Nothing is sent and the Keychain is never read.
- `--live`: a real client whose cap is lowered to `used + budget`, so the spike can't spend more
  than its budget even if a loop misbehaves, wrapped in a RecordingTransport that writes scrubbed
  cassettes to fixtures/cassettes/<spike>/.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx

from renderq.config import REPO_ROOT, Config, Paths
from renderq.onshape import make_client
from renderq.onshape.client import OnshapeClient, PlannedCall
from renderq.onshape.links import DocRef, parse_link
from renderq.onshape.recorder import RecordingTransport

CASSETTE_ROOT = REPO_ROOT / "fixtures" / "cassettes"


@dataclass(frozen=True)
class Target:
    """A named link the spike runs against (for example RK-01 and its Part Studio link)."""

    name: str
    ref: DocRef
    placeholder: bool = False


def parse_target(text: str, default_name: str) -> Target:
    """`NAME=URL` or a bare URL."""
    name, sep, url = text.partition("=")
    if not sep or "/" in name:
        name, url = default_name, text
    return Target(slug(name), parse_link(url))


def slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-")
    return s or "target"


def placeholder_ref(n: int, wvm: str = "w") -> DocRef:
    """A fake link for dry-run planning before the fixture documents exist."""
    did = f"{n:02d}" + "0" * 22
    other = f"{n:02d}" + "a" * 22
    eid = f"{n:02d}" + "e" * 22
    return parse_link(f"https://cad.onshape.com/documents/{did}/{wvm}/{other}/e/{eid}")


@dataclass
class SpikeClient:
    client: OnshapeClient
    recorder: RecordingTransport | None
    live: bool

    def close(self) -> None:
        self.client.close()


def open_client(
    paths: Paths,
    config: Config,
    *,
    live: bool,
    budget: int,
    spike: str,
    transport: httpx.BaseTransport | None = None,
) -> SpikeClient:
    """`transport` replaces the real network transport (tests pass a cassette)."""
    if not live:
        return SpikeClient(make_client(paths, config, dry_run=True), None, False)
    inner = transport if transport is not None else httpx.HTTPTransport()
    api_host = httpx.URL(config.api.base_url).host
    recorder = RecordingTransport(inner, api_host, blob_dir=paths.root / "spikes" / spike / "blobs")
    client = make_client(paths, config, transport=recorder)
    client.cap = min(client.cap, client.used() + budget)
    return SpikeClient(client, recorder, True)


def describe_plan(calls: Iterable[PlannedCall]) -> list[str]:
    return [f"  {c.hops}  {c.method:<5} {c.endpoint}  ({c.note})" for c in calls]


def check_hosts(targets: Iterable[Target], base_url: str) -> None:
    api_host = httpx.URL(base_url).host
    for t in targets:
        if t.ref.host and t.ref.host != api_host:
            raise ValueError(f"{t.name}: the link is on {t.ref.host} but API calls go to {base_url}")


def write_cassette(sc: SpikeClient, spike: str, name: str, description: str, root: Path | None = None) -> Path | None:
    if sc.recorder is None:
        return None
    interactions = sc.recorder.take()
    if not interactions:
        return None  # everything came from the cache: nothing new to record
    path = (root or CASSETTE_ROOT / spike) / f"{slug(name)}.json"
    return sc.recorder.write(path, spike=spike.upper(), description=description, interactions=interactions)
