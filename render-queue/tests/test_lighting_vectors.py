"""Runs shared/sidecar/vectors/lighting.json against the queue: renderq.scene.lighting() resolves a
sidecar's environment light and key light, and render_job.py points the key light. The booth runs the
same file in booth/src/scene/lighting.test.ts and student-blender in test_student_job_parity.py."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from test_render_job_math import rj

from renderq.models import JobSpec, Sidecar
from renderq.presets import load_presets
from renderq.scene import lighting

SHARED = Path(__file__).resolve().parents[2] / "shared"
DOC: dict[str, Any] = json.loads((SHARED / "sidecar" / "vectors" / "lighting.json").read_text(encoding="utf-8"))
PRESETS = load_presets(SHARED)


def spec_from(file: dict[str, Any]) -> JobSpec:
    env = Sidecar.model_validate(file).environment
    assert env is not None and env.id
    return JobSpec(
        source="/x.glb",
        student="x",
        views=["hero"],
        environment=env.id,
        output=PRESETS.default_output,
        quality="draft",
        env_intensity_ev=env.intensity_ev,
        key_light=env.key_light,
    )


@pytest.mark.parametrize("case", DOC["cases"], ids=[c["name"] for c in DOC["cases"]])
def test_lighting_vector(case: dict[str, Any]) -> None:
    ev, key = lighting(spec_from(case["file"]), PRESETS)
    assert {"intensityEv": ev, "keyLight": key} == case["expected"]


@pytest.mark.parametrize("d", DOC["directions"], ids=lambda d: f"key{d['keyAzimuthDeg']}-cam{d['cameraAzimuthDeg']}")
def test_key_light_direction(d: dict[str, Any]) -> None:
    key = {"azimuthDeg": d["keyAzimuthDeg"], "elevationDeg": d["elevationDeg"]}
    world = rj.key_light_azimuth(key, d["cameraAzimuthDeg"])
    assert world == pytest.approx(d["expected"]["worldAzimuthDeg"])
    got = rj.light_direction(world, d["elevationDeg"])
    assert got == pytest.approx(d["expected"]["direction"], abs=1e-6)
    assert math.hypot(*got) == pytest.approx(1.0)


def test_presets_key_lights_are_in_range() -> None:
    lim = PRESETS.lighting
    for env in PRESETS.environments.values():
        k = env.key_light
        assert lim.key_light.strength.clamp(k.strength) == k.strength, env.id
        assert lim.key_light.elevation_deg.clamp(k.elevation_deg) == k.elevation_deg, env.id
        assert 0 <= k.azimuth_deg < 360, env.id
