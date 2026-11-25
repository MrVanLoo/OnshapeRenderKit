"""Wood UVs and color math in blender/render_job.py against shared/materials/wood_vectors/.

The booth's src/uv/wood-uv.test.ts runs the same vectors (shared/materials/WOOD.md).
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "shared" / "materials" / "wood_vectors"
RENDER_JOB = ROOT / "render-queue" / "blender" / "render_job.py"
AXES = "xyz"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("render_job_wood", RENDER_JOB)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rj = _load()
UV = json.loads((VECTORS / "uv.json").read_text(encoding="utf-8"))
TINT = json.loads((VECTORS / "tint.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", UV["cases"], ids=lambda c: c["name"])
def test_uv_vectors(case: dict[str, Any]) -> None:
    tol = UV["tolerance"]
    inp, exp = case["input"], case["expected"]
    meshes = inp["meshes"]
    positions = [tuple(p) for m in meshes for p in m["positions"]]
    m = rj.WoodMapping(positions, inp["grainAxis"], inp["physicalSizeCm"], inp["partKey"])
    assert m.lo == pytest.approx(exp["bboxMin"], abs=tol)
    assert m.hi == pytest.approx(exp["bboxMax"], abs=tol)
    assert AXES[m.long_axis] == exp["longAxis"]
    assert m.repeat == pytest.approx(exp["repeatM"])
    assert list(m.offset) == pytest.approx(exp["offset"], abs=tol)
    assert f"{rj.fnv1a32(inp['partKey']):08x}" == exp["fnv1a"]

    # The flat wood_uvs() entry point over the whole part gives the same corners.
    offsets, faces = [], []
    base = 0
    for mesh in meshes:
        offsets.append(base)
        faces += [[base + i for i in t] for t in mesh["triangles"]]
        base += len(mesh["positions"])
    all_uvs = rj.wood_uvs(positions, faces, inp["grainAxis"], inp["physicalSizeCm"], inp["partKey"])

    for t in exp["triangles"]:
        mesh = meshes[t["mesh"]]
        corners = [tuple(mesh["positions"][i]) for i in mesh["triangles"][t["triangle"]]]
        n_ax = m.normal_axis(corners)
        assert AXES[n_ax] == t["normalAxis"]
        assert ("end" if n_ax == m.long_axis else "side") == t["face"]
        assert AXES[rj.wood_axes(n_ax, m.long_axis)[0]] == t["grainAxis3d"]
        for (a, b), (ea, eb) in zip((m.wood_coords(p, n_ax) for p in corners), t["ab"], strict=True):
            assert a == pytest.approx(ea, abs=tol)
            assert b == pytest.approx(eb, abs=tol)
        face_index = sum(len(x["triangles"]) for x in meshes[: t["mesh"]]) + t["triangle"]
        for got in (m.face_uvs(corners), all_uvs[face_index]):
            for (u, v), (eu, ev) in zip(got, t["uv"], strict=True):
                assert u == pytest.approx(eu, abs=tol)
                assert v == pytest.approx(ev, abs=tol)


def test_newell_normal_matches_cross_product_for_a_quad() -> None:
    quad = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
    n = rj.face_normal(quad)
    assert n == pytest.approx((0.0, 0.0, 2.0))


@pytest.mark.parametrize("entry", TINT["fnv1a"], ids=lambda e: repr(e["key"]))
def test_fnv1a(entry: dict[str, str]) -> None:
    assert f"{rj.fnv1a32(entry['key']):08x}" == entry["hash"]


@pytest.mark.parametrize("case", TINT["tint"], ids=lambda c: c["name"])
def test_tint_vectors(case: dict[str, Any]) -> None:
    tol = TINT["tolerance"]
    hist: list[dict[int, int]] = [{}, {}, {}]
    for px in case["pixels"]:
        for k in range(3):
            hist[k][px[k]] = hist[k].get(px[k], 0) + 1
    mean = rj.mean_linear_rgb(hist)
    assert list(mean) == pytest.approx(case["meanLinear"], abs=tol)
    factor = rj.tint_factor(mean, case["tint"])
    assert list(factor) == pytest.approx(case["factor"], abs=tol)
    albedo = [[rj.srgb8_to_linear(px[k]) * factor[k] for k in range(3)] for px in case["pixels"]]
    for got, want in zip(albedo, case["albedoLinear"], strict=True):
        assert got == pytest.approx(want, abs=tol)
    # The point of the normalization: the average albedo is the family tint.
    avg = [sum(a[k] for a in albedo) / len(albedo) for k in range(3)]
    assert avg == pytest.approx(case["tintLinear"], abs=tol)


@pytest.mark.parametrize("case", TINT["roughness"], ids=lambda c: c["name"])
def test_roughness_vectors(case: dict[str, Any]) -> None:
    tol = TINT["tolerance"]
    mean = sum(case["green"]) / len(case["green"]) / 255.0
    assert mean == pytest.approx(case["meanRaw"], abs=tol)
    assert rj.roughness_factor(mean, case["roughness"]) == pytest.approx(case["factor"], rel=tol)
