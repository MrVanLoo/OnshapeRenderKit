"""Onshape API access. Only renderq.onshape.client.OnshapeClient may send requests to Onshape."""

from __future__ import annotations

import httpx

from renderq.config import Config, Paths
from renderq.onshape.client import OnshapeClient
from renderq.onshape.keys import load_keys
from renderq.onshape.ledger import ApiLedger


def make_ledger(paths: Paths, config: Config) -> ApiLedger:
    return ApiLedger(paths.ledger_db, config.api.year_start)


def make_client(
    paths: Paths,
    config: Config,
    *,
    dry_run: bool = False,
    transport: httpx.BaseTransport | None = None,
    job_id: int | None = None,
) -> OnshapeClient:
    """A client wired to the runtime ledger, cache, and config. Keys load lazily on the first real call."""
    api = config.api
    return OnshapeClient(
        make_ledger(paths, config),
        paths.api_cache,
        cap=api.effective_cap(),
        base_url=api.base_url,
        auth=api.auth,
        key_loader=lambda: load_keys(api.key_profile),
        max_polls=api.max_polls,
        dry_run=dry_run,
        transport=transport,
        job_id=job_id,
    )
