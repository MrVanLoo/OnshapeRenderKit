"""Tests for the SYNTHETIC acceptance-test stand-ins in synth.py (RK-02, RK-04 resized, RK-05-lite,
RK-06). The booth's acceptance tests (booth/e2e/acceptance.spec.ts) rely on what these check.
Replace the stand-ins with Bill's real exports once they exist."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import glbfile  # noqa: E402
import synth  # noqa: E402
from renderq.generated.materials import LIBRARY  # noqa: E402
from renderq.resolver import ResolverInput, resolve  # noqa: E402


def _parts_by_name(path: Path, *, unique: bool = True) -> dict[str, dict[str, Any]]:
    """Mesh-bearing nodes by name: the resolver result of each primitive and the world box.

    With ``unique=False``, same-named nodes (an assembly's instances, as Onshape names them) are
    merged into one entry, the way the booth gives them one key."""
    glb = glbfile.load_glb(path)
    g = glb.gltf
    out: dict[str, dict[str, Any]] = {}
    for visit in glbfile.walk_scene(g):
        node = g["nodes"][visit.index]
        if "mesh" not in node:
            continue
        steps = []
        lo: list[float] = [float("inf")] * 3
        hi: list[float] = [float("-inf")] * 3
        for prim in g["meshes"][node["mesh"]]["primitives"]:
            bcf = g["materials"][prim["material"]]["pbrMetallicRoughness"]["baseColorFactor"]
            steps.append(resolve(ResolverInput(base_color_factor=bcf)))
            plo, phi = glbfile.accessor_range(glb, prim["attributes"]["POSITION"])
            wlo, whi = glbfile.transform_box(visit.world, plo, phi)
            lo = [min(a, b) for a, b in zip(lo, wlo, strict=True)]
            hi = [max(a, b) for a, b in zip(hi, whi, strict=True)]
        if node["name"] in out:
            assert not unique, f"duplicate mesh-node name {node['name']}"
            prev = out[node["name"]]
            steps = prev["resolutions"] + steps
            lo = [min(a, b) for a, b in zip(lo, prev["box"][0], strict=True)]
            hi = [max(a, b) for a, b in zip(hi, prev["box"][1], strict=True)]
        out[node["name"]] = {"resolutions": steps, "box": (lo, hi)}
    return out


@pytest.fixture(scope="module")
def standins(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return synth.write_standin_set(tmp_path_factory.mktemp("standins"))


def test_set_is_marked_synthetic(standins: dict[str, Path]) -> None:
    assert set(standins) == {*synth.STANDINS, "manifest"}
    manifest = json.loads(standins["manifest"].read_text())
    assert manifest["synthetic"] is True
    assert "Replace with Bill's real Onshape exports" in manifest["note"]
    for name in synth.STANDINS:
        gltf = glbfile.load_glb(standins[name]).gltf
        assert "SYNTHETIC STAND-IN" in gltf["asset"]["generator"]
        assert manifest["files"][name]["file"] == f"{name}.glb"


def test_rk02_every_swatch_is_a_palette_match(standins: dict[str, Path]) -> None:
    parts = _parts_by_name(standins["RK-02-standin"])
    keys = [e["key"] for e in LIBRARY["palette"]]
    assert sorted(parts) == sorted(keys)  # one swatch per palette color
    for key, part in parts.items():
        (r,) = part["resolutions"]
        assert r.step == "palette", key
        assert r.palette_key == key
    manifest = json.loads(standins["manifest"].read_text())
    rows = manifest["files"]["RK-02-standin"]["parts"]
    assert [r["palette"]["key"] for r in rows] == keys


def test_rk02_drift_stays_inside_the_tolerance() -> None:
    exact = synth.rk02_palette_sampler(drift=0)
    drifted = synth.rk02_palette_sampler(drift=1)
    moved = [a.name for a, b in zip(exact, drifted, strict=True) if a.faces[0].color != b.faces[0].color]
    assert len(moved) == len(exact) // 2
    with pytest.raises(ValueError):
        synth.rk02_palette_sampler(drift=LIBRARY["paletteRules"]["matchTolerance"] + 1)


def test_rk06_every_part_falls_back(standins: dict[str, Path]) -> None:
    parts = _parts_by_name(standins["RK-06-standin"])
    assert sorted(parts) == sorted(synth.RK06_UNTAGGED_COLORS)
    fb = LIBRARY["fallback"]
    for name, part in parts.items():
        for r in part["resolutions"]:
            assert r.step == "fallback", name
            want = fb["transparentFamily"] if synth.RK06_UNTAGGED_COLORS[name][1] < 1 else fb["family"]
            assert r.family == want


def test_rk04_resized_keeps_names_and_changes_only_the_arm(standins: dict[str, Path]) -> None:
    before = _parts_by_name(standins["RK-04-standin"], unique=False)
    after = _parts_by_name(standins["RK-04-standin-resized"], unique=False)
    assert list(before) == list(after)
    assert len(before["Standoff"]["resolutions"]) == 4 * 6  # four same-named instances, six faces each
    changed = [n for n in before if before[n]["box"] != after[n]["box"]]
    assert changed == ["Arm"]
    # The default RK-04 look-alike is unchanged by the new arm_length parameter.
    assert synth.build_glb(synth.rk04()) == synth.build_glb(synth.rk04(arm_length=120.0))
    assert synth.build_glb(synth.rk04_resized()) != synth.build_glb(synth.rk04())


def test_rk05_lite_is_big_but_moderate(standins: dict[str, Path]) -> None:
    parts = _parts_by_name(standins["RK-05-lite-standin"])
    assert len(parts) == 300  # names are unique (checked in _parts_by_name)
    manifest = json.loads(standins["manifest"].read_text())["files"]["RK-05-lite-standin"]
    assert len(manifest["parts"]) == 300
    assert max(p["triangles"] for p in manifest["parts"]) <= 400
    assert 10_000 < manifest["triangles"] < 100_000
    colors = {c for p in manifest["parts"] for c in p["colors"]}
    assert colors == {"#{:02x}{:02x}{:02x}".format(*rgb) for rgb in synth.VENDORISH_RGB.values()}
    assert len(synth.rk05_lite(count=40)) == 40
    with pytest.raises(ValueError):
        synth.rk05_lite(count=5)


def test_cylinder_is_closed() -> None:
    faces = synth.cylinder_faces((0, 0, 0), 5, 10, 12, (1, 2, 3))
    assert len(faces) == 3
    assert sum(len(f.indices) // 3 for f in faces) == 2 * 12 + 2 * (12 - 2)


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert synth.main(["--standins", str(tmp_path / "s")]) == 0
    assert (tmp_path / "s" / "standins.json").is_file()
    assert "SYNTHETIC" in capsys.readouterr().out
    assert synth.main(["--standins"]) == 2
    assert synth.main([]) == 2
