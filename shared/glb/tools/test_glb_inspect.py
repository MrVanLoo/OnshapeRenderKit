"""Tests for inspect_glb.py on synthetic Onshape-like GLBs (synth.py). No real exports needed."""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import glbfile  # noqa: E402
import inspect_glb  # noqa: E402
import synth  # noqa: E402
from renderq import resolver  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]


def _inspect(tmp_path: Path, name: str, parts: list[synth.Part], **opts: object) -> dict:
    return inspect_glb.inspect_file(synth.write_glb(tmp_path / name, parts, **opts))


def test_parses_rk01(tmp_path: Path) -> None:
    r = _inspect(tmp_path, "RK-01_medium_zup.glb", synth.rk01())
    assert r["asset"]["version"] == "2.0"
    assert r["counts"]["nodes"] == 1
    assert r["counts"]["primitives"] == 12  # one per face
    assert r["counts"]["triangles"] == 24
    assert r["counts"]["vertices"] == 48
    assert r["nodes"][0]["name"] == "Part 1"
    assert r["primitivesPerMesh"] == {"min": 12, "median": 12, "max": 12, "singlePrimitiveMeshes": 0}
    (mat,) = r["materials"]
    assert mat["srgb8"] == [168, 34, 41]
    assert mat["hex"] == "#A82229"
    assert mat["alphaMode"] == "OPAQUE" and not mat["transparent"]
    assert mat["metallic"] == 0 and mat["roughness"] == 0.5
    assert r["uv"]["primitivesWithUv"] == 0 and r["uv"]["range"] is None
    assert r["bbox"]["size"] == pytest.approx([0.06, 0.04, 0.03])
    assert len(r["sha256"]) == 64


def test_srgb_conversion_is_the_resolvers(tmp_path: Path) -> None:
    assert inspect_glb.part_color is resolver.part_color
    assert inspect_glb.RESOLVER_ENCODING == resolver.Resolver().color_encoding
    for file, encoding in (("srgb.json", "linear"), ("srgb_in_linear.json", "srgb-in-linear")):
        vectors = json.loads((ROOT / "shared/resolver/vectors" / file).read_text())
        assert vectors.get("colorEncoding", "linear") == encoding
        for case in vectors["cases"]:
            m = inspect_glb.material_info(0, {"pbrMetallicRoughness": {"baseColorFactor": [*case["linear"], 1.0]}})
            assert m["readings"][encoding]["srgb8"] == case["srgb8"], case["name"]
            if encoding == inspect_glb.RESOLVER_ENCODING:
                assert m["srgb8"] == case["srgb8"], case["name"]
    # Every 8-bit value survives the synth writer and the reader unchanged, in both encodings.
    for encoding in resolver.COLOR_ENCODINGS:
        for v in range(256):
            f = synth.srgb8_to_factor(v, encoding)
            assert resolver.part_color([f, f, f], encoding) == (v, v, v)
    assert synth.library_encoding() == inspect_glb.RESOLVER_ENCODING


def test_missing_material_is_gltf_default_white() -> None:
    m = inspect_glb.material_info(None, None)
    assert m["srgb8"] == [255, 255, 255] and m["alpha"] == 1.0 and m["default"]


def test_face_colors_and_transparency_rk03(tmp_path: Path) -> None:
    r = _inspect(tmp_path, "RK-03_medium_zup.glb", synth.rk03())
    colors = {(tuple(c["srgb8"]), c["alpha8"]): c for c in r["colors"]}
    assert colors[((168, 34, 41), 255)]["primitives"] == 5 + 1  # A minus its top face, plus B's front face
    assert colors[((32, 82, 192), 255)]["primitives"] == 1
    plate = colors[((120, 180, 220), 102)]
    assert plate["primitives"] == 6 and plate["alpha"] == pytest.approx(0.4)
    part_a = next(n for n in r["nodes"] if n["name"] == "A")
    assert len(part_a["materials"]) == 2
    transparent = [m for m in r["materials"] if m["transparent"]]
    assert len(transparent) == 1 and transparent[0]["alphaMode"] == "BLEND"


def test_mesh_per_face_layout(tmp_path: Path) -> None:
    r = _inspect(tmp_path, "RK-01_medium_zup.glb", synth.rk01(), layout="meshes")
    assert r["counts"]["meshes"] == 12
    assert r["primitivesPerMesh"]["max"] == 1 and r["primitivesPerMesh"]["singlePrimitiveMeshes"] == 12
    assert r["counts"]["namedNodes"] == 1 and r["counts"]["meshNodes"] == 12
    assert inspect_glb.part_names(r) == ["Part 1"]


def test_nested_transforms_rk04(tmp_path: Path) -> None:
    # Laid out like Bill's assembly export: root, "occurrence of" nodes, same-named instances.
    r = _inspect(tmp_path, "RK-04_asm_medium_zup.glb", synth.rk04())
    occ = next(n for n in r["nodes"] if n["name"] == "occurrence of Arm")
    assert occ["mesh"] is None and occ["depth"] == 1
    assert occ["local"]["rotation"][2] == pytest.approx(math.sin(math.radians(synth.RK04_ARM_DEG / 2)))
    arm = next(n for n in r["nodes"] if n["name"] == "Arm" and n["mesh"] is not None)
    assert arm["depth"] == 2 and arm["parent"] == occ["index"]
    lo, hi = arm["bboxWorld"]
    # The 120 x 20 arm's local box, turned 50 degrees about the pin at (130, 70), moved to world.
    deg = math.radians(synth.RK04_ARM_DEG)
    assert hi[0] == pytest.approx(0.130 + 0.110 * math.cos(deg) + 0.010 * math.sin(deg))
    assert lo[2] == pytest.approx(0.008)
    standoffs = [n for n in r["nodes"] if n["name"] == "Standoff" and n["mesh"] is not None]
    assert len(standoffs) == 4
    screw = next(n for n in r["nodes"] if n["name"] == synth.RK04_SCREW)
    assert screw["bboxWorld"][0][2] == pytest.approx(-0.0052)
    assert r["inference"]["units"] == "m"  # checked against the as-built assembly size


def test_matrix_math() -> None:
    m = glbfile.mat_from_trs([1, 2, 3], [0, 0, math.sin(math.pi / 4), math.cos(math.pi / 4)], [2, 2, 2])
    assert glbfile.transform_point(m, (1, 0, 0)) == pytest.approx((1, 4, 3))
    assert glbfile.is_identity(glbfile.node_matrix({}))
    assert glbfile.node_matrix({"matrix": m}) == m


def test_units_and_up_axis(tmp_path: Path) -> None:
    def inf(name: str, parts: list[synth.Part], **opts: object) -> dict:
        return _inspect(tmp_path, name, parts, **opts)["inference"]

    assert inf("RK-01_medium_zup.glb", synth.rk01())["units"] == "m"
    assert inf("RK-01_medium_zup.glb", synth.rk01(), units="mm")["units"] == "mm"
    assert inf("RK-01_medium_zup.glb", synth.rk01())["up"] == "zup"
    assert inf("RK-01_medium_yup.glb", synth.rk01(), up="yup")["up"] == "yup"
    # RK-02 is as tall as it is deep, so only its position tells Y-up from Z-up.
    assert inf("RK-02_medium_zup.glb", synth.rk02())["up"] == "zup"
    i = inf("RK-02_medium_yup.glb", synth.rk02(), up="yup")
    assert i["up"] == "yup" and "position" in " ".join(i["upBasis"])
    # Y-up done as a root rotation is spotted and gives the same world box.
    i = inf("RK-03_medium_yup.glb", synth.rk03(), up="yup", yup_mode="node")
    assert i["up"] == "yup" and any("+Z onto +Y" in h for h in i["rootHints"])
    # A misnamed file is flagged.
    i = inf("RK-03_medium_yup.glb", synth.rk03(), up="zup")
    assert i["mismatch"] == "file name says yup, contents look zup"
    # No drawing (RK-06): a guess, labelled as one.
    assert inf("RK-06_medium_zup.glb", synth.rk06())["units"] == "m (guess)"
    assert inf("RK-06_medium_zup.glb", synth.rk06(), units="mm")["units"] == "mm (guess)"


def test_yup_modes_give_the_same_world_box(tmp_path: Path) -> None:
    a = _inspect(tmp_path, "a.glb", synth.rk04(), up="yup")
    b = _inspect(tmp_path, "b.glb", synth.rk04(), up="yup", yup_mode="node")
    assert a["bbox"]["min"] == pytest.approx(b["bbox"]["min"], abs=1e-9)
    assert a["bbox"]["max"] == pytest.approx(b["bbox"]["max"], abs=1e-9)


def test_uv_range(tmp_path: Path) -> None:
    r = _inspect(tmp_path, "RK-02_medium_zup.glb", synth.rk02(), uvs=True)
    assert r["uv"]["primitivesWithUv"] == 8
    assert r["uv"]["range"] == [pytest.approx([0.0, 0.0]), pytest.approx([1.0, 1.0])]


def test_comparison_table(tmp_path: Path) -> None:
    folder = tmp_path / "glb"
    synth.write_fixture_set(folder, ("RK-02", "RK-03"))
    # Coarse Y-up loses the names, Fine Y-up drifts S3 by one unit.
    synth.write_glb(folder / "RK-02_coarse_yup.glb", synth.rk02("coarse", names=False), up="yup")
    synth.write_glb(folder / "RK-02_fine_yup.glb", synth.rk02("fine", overrides={"S3": (129, 128, 128)}), up="yup")
    results = [inspect_glb.inspect_file(p) for p in inspect_glb.collect([folder])]
    assert [r["file"] for r in results][:3] == ["RK-02_coarse_yup.glb", "RK-02_coarse_zup.glb", "RK-02_medium_yup.glb"]
    rows = {row["file"]: row for row in inspect_glb.compare(results)}
    assert rows["RK-02_medium_yup.glb"]["reference"] == "RK-02_medium_zup.glb"
    assert rows["RK-02_medium_yup.glb"]["namesSame"] and rows["RK-02_medium_yup.glb"]["colorsSame"]
    assert not rows["RK-02_coarse_yup.glb"]["namesSame"]
    assert "Part 1" in rows["RK-02_coarse_yup.glb"]["namesAdded"]
    assert not rows["RK-02_fine_yup.glb"]["colorsSame"]
    assert rows["RK-02_fine_yup.glb"]["colorsAdded"] == [((129, 128, 128), 255)]
    assert rows["RK-02_coarse_zup.glb"]["triangleRatio"] < 1 < rows["RK-02_fine_zup.glb"]["triangleRatio"]
    assert rows["RK-03_medium_yup.glb"]["pairCheck"].startswith("Y and Z extents swapped")
    assert rows["RK-03_medium_yup.glb"]["inferredUp"] == "yup"
    md = inspect_glb.comparison_markdown(list(rows.values()))
    assert "**differs**" in md and "| RK-03_fine_zup.glb | fine |" in md


def test_colors_mode_and_snippet(tmp_path: Path) -> None:
    files = [
        synth.write_glb(tmp_path / "RK-06_medium_zup.glb", synth.rk06()),
        synth.write_glb(tmp_path / "RK-02_medium_zup.glb", synth.rk02()),
    ]
    colors = inspect_glb.distinct_colors([inspect_glb.inspect_file(f) for f in files])
    by = {tuple(c["srgb8"]): c for c in colors}
    default = by[synth.SYNTH_DEFAULT_RGB]
    assert default["candidateDefault"] and default["files"] == ["RK-06_medium_zup.glb", "RK-02_medium_zup.glb"]
    assert not by[(168, 34, 41)]["candidateDefault"] and by[(168, 34, 41)]["handSet"]
    snippet = inspect_glb.reserved_snippet(colors)
    parsed = json.loads("{" + snippet + "}")
    assert [e["rgb"] for e in parsed["reservedColors"]] == [list(synth.SYNTH_DEFAULT_RGB)]


def test_skadis_raw_export_both_readings(tmp_path: Path) -> None:
    """The Skadis-style export: name == factor == 240/255, 223/255, 173/255 (docs/spikes/S1.md)."""
    r = _inspect(tmp_path, "skadis.glb", synth.skadis("srgb-in-linear"))
    (mat,) = r["materials"]
    assert mat["name"] == "0.941176_0.874510_0.678431_0.000000_0.000000"
    assert mat["nameFloats"] == [0.941176, 0.87451, 0.678431, 0.0, 0.0]
    assert mat["nameMatchesBaseColor"] is True
    lin, raw = mat["readings"]["linear"], mat["readings"]["srgb-in-linear"]
    assert lin["srgb8"] == [248, 240, 215] and lin["hex"] == "#F8F0D7"
    assert raw["srgb8"] == [240, 223, 173] and raw["hex"] == "#F0DFAD"
    assert lin["palette"] is None and raw["palette"] is None
    assert raw["nearestPalette"]["dist"] > 2
    assert mat["srgb8"] == mat["readings"][inspect_glb.RESOLVER_ENCODING]["srgb8"]
    (color,) = r["colors"]
    assert color["nameMatchesBaseColor"] == "yes"
    assert color["readings"] == mat["readings"]
    md = inspect_glb.file_markdown(r)
    assert "248, 240, 215 #F8F0D7; no match" in md and "240, 223, 173 #F0DFAD; no match" in md
    assert "as linear -> sRGB" in md and "as raw sRGB 8-bit" in md and "(resolver)" in md


def test_palette_match_shows_which_reading(tmp_path: Path) -> None:
    """A palette color written raw matches only in the raw reading, and written linear only in the linear one."""
    red = synth.RED
    for encoding, other in (("srgb-in-linear", "linear"), ("linear", "srgb-in-linear")):
        parts = [synth.Part("Part 1", synth.onshape_style(synth.box_faces((10, 10, 10), (0, 0, 0), red), encoding))]
        (mat,) = _inspect(tmp_path, f"{encoding}.glb", parts)["materials"]
        assert mat["nameMatchesBaseColor"] is True
        assert mat["readings"][encoding]["srgb8"] == list(red)
        assert mat["readings"][encoding]["palette"] == "al_anodized.red"
        assert mat["readings"][encoding]["handSet"]
        assert mat["readings"][other]["palette"] is None


def test_name_floats() -> None:
    assert inspect_glb.name_floats("0.941176_0.874510_0.678431_0.000000_0.000000") == [
        0.941176,
        0.87451,
        0.678431,
        0.0,
        0.0,
    ]
    assert inspect_glb.name_floats("Appearance A82229") is None
    assert inspect_glb.name_floats("0.5_0.5") is None
    assert inspect_glb.name_floats(None) is None
    m = inspect_glb.material_info(
        0, {"name": "0.5_0.5_0.5_0_0", "pbrMetallicRoughness": {"baseColorFactor": [0.214, 0.214, 0.214, 1.0]}}
    )
    assert m["nameMatchesBaseColor"] is False
    m = inspect_glb.material_info(0, {"name": "Steel", "pbrMetallicRoughness": {}})
    assert m["nameMatchesBaseColor"] is None
    assert inspect_glb.name_match_summary([True, None]) == "yes"
    assert inspect_glb.name_match_summary([True, False]) == "mixed"
    assert inspect_glb.name_match_summary([None]) == "n/a"


def test_colors_mode_both_readings_and_flip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = synth.write_glb(tmp_path / "skadis.glb", synth.skadis("srgb-in-linear"))
    r = inspect_glb.inspect_file(f)
    (c,) = inspect_glb.distinct_colors([r])
    assert c["readings"]["srgb-in-linear"]["srgb8"] == [240, 223, 173]
    assert c["readings"]["linear"]["srgb8"] == [248, 240, 215]
    assert c["nameMatchesBaseColor"] == "yes" and c["candidateDefault"]
    md = inspect_glb.colors_markdown([c])
    assert "| Name = factor |" in md and "| yes | yes |" in md
    want = [list(c["readings"][inspect_glb.RESOLVER_ENCODING]["srgb8"])]
    assert [e["rgb"] for e in json.loads("{" + inspect_glb.reserved_snippet([c]) + "}")["reservedColors"]] == want
    # Flipping paletteRules.colorEncoding flips which reading the snippet uses.
    for enc, rgb in (("linear", [248, 240, 215]), ("srgb-in-linear", [240, 223, 173])):
        monkeypatch.setattr(inspect_glb, "RESOLVER_ENCODING", enc)
        (c,) = inspect_glb.distinct_colors([inspect_glb.inspect_file(f)])
        assert c["srgb8"] == rgb and c["encoding"] == enc
        snippet = json.loads("{" + inspect_glb.reserved_snippet([c]) + "}")
        assert [e["rgb"] for e in snippet["reservedColors"]] == [rgb]
        assert f"`paletteRules.colorEncoding` = `{enc}`" in inspect_glb.colors_markdown([c])


def test_cli_never_touches_materials_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lib = ROOT / "shared/materials/materials.json"
    before = hashlib.sha256(lib.read_bytes()).hexdigest()
    synth.write_glb(tmp_path / "RK-06_medium_zup.glb", synth.rk06())
    assert inspect_glb.main([str(tmp_path), "--colors"]) == 0
    assert '"reservedColors": [' in capsys.readouterr().out
    assert inspect_glb.main([str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["files"][0]["file"] == "RK-06_medium_zup.glb"
    assert inspect_glb.main([str(tmp_path)]) == 0
    assert "### Node tree" in capsys.readouterr().out
    assert hashlib.sha256(lib.read_bytes()).hexdigest() == before


def test_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert inspect_glb.main([str(tmp_path)]) == 1  # empty folder
    (tmp_path / "bad.glb").write_bytes(b"not a glb at all, really")
    assert inspect_glb.main([str(tmp_path / "bad.glb")]) == 1
    assert "not a GLB" in capsys.readouterr().err


def test_parse_name() -> None:
    assert inspect_glb.parse_name("RK-04_asm_fine_yup.glb") == {
        "fixture": "RK-04",
        "extra": "asm",
        "detail": "fine",
        "up": "yup",
    }
    assert inspect_glb.parse_name("random.glb")["fixture"] is None
