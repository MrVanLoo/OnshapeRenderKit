"""Runs shared/sidecar/vectors/ against the queue's sidecar parsing. The booth reads the same files
in booth/src/setup/renderbooth.test.ts, so both sides agree on old- and new-format sidecars."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from renderq.models import Sidecar

VECTORS = Path(__file__).resolve().parents[2] / "shared" / "sidecar" / "vectors"
CASES: list[dict[str, Any]] = json.loads((VECTORS / "shadows.json").read_text(encoding="utf-8"))["cases"]
UP_CASES: list[dict[str, Any]] = json.loads((VECTORS / "up_axis.json").read_text(encoding="utf-8"))["cases"]


def test_has_cases() -> None:
    assert CASES
    assert UP_CASES


@pytest.mark.parametrize("case", UP_CASES, ids=[c["name"] for c in UP_CASES])
def test_up_axis_vector(case: dict[str, Any]) -> None:
    assert Sidecar.model_validate(case["file"]).up_axis == case["expected"]["upAxis"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_shadow_vector(case: dict[str, Any]) -> None:
    env = Sidecar.model_validate(case["file"]).environment
    assert env is not None
    want = case["expected"]
    catcher = env.sweep_shadow_catcher()
    got = {
        "background": env.background or "sweep",
        "groundShadow": env.keep_ground_shadow(),
        "shadowCatcher": "preset" if catcher is None else catcher,
    }
    assert got == want
