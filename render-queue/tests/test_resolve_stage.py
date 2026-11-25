"""GLB reading and the resolve stage."""

from __future__ import annotations

from pathlib import Path

import pytest

from renderq.glb import GlbError, read_gltf_json, summarize
from renderq.models import MaterialOverride
from renderq.shading import legend, resolve_gltf


def test_reads_synthetic_glb(sample_glb: Path) -> None:
    gltf = read_gltf_json(sample_glb)
    assert summarize(gltf)["nodes"] == 3
    assert [n["name"] for n in gltf["nodes"]] == ["Base Plate", "Status LED", "Bracket"]


def test_rejects_non_glb(tmp_path: Path) -> None:
    p = tmp_path / "x.glb"
    p.write_bytes(b"not a glb at all")
    with pytest.raises(GlbError):
        read_gltf_json(p)


def test_resolves_by_color(sample_glb: Path) -> None:
    resolved = resolve_gltf(read_gltf_json(sample_glb), {})
    specs = {s["family"]: s for s in resolved["byColor"].values()}
    assert specs["al_anodized"]["step"] == "palette"
    assert specs["al_anodized"]["tint"] == "red"
    assert specs["light"]["emission"] == 40.0
    assert specs["plastic_satin"]["step"] == "fallback"
    assert resolved["parts"] == {}
    assert resolved["fallback"]["family"] == "plastic_satin"
    labels = [x["label"] for x in legend(resolved)]
    assert labels == sorted(labels) and len(labels) == 3


def test_override_by_part_key(sample_glb: Path) -> None:
    overrides = {
        "Bracket": MaterialOverride(family="steel"),
        "Missing Part": MaterialOverride(family="rubber", tint="black"),
    }
    resolved = resolve_gltf(read_gltf_json(sample_glb), overrides)
    assert resolved["parts"]["Bracket"]["family"] == "steel"
    assert resolved["parts"]["Bracket"]["step"] == "override"
    assert resolved["unmatchedOverrides"] == ["Missing Part"]


def test_bad_override_is_an_error(sample_glb: Path) -> None:
    with pytest.raises(ValueError):
        resolve_gltf(read_gltf_json(sample_glb), {"Bracket": MaterialOverride(family="unobtainium")})
    with pytest.raises(ValueError):
        resolve_gltf(read_gltf_json(sample_glb), {"Bracket": MaterialOverride(family="al_anodized", tint="plaid")})
