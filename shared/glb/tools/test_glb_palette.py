"""Tests for check_palette.py (spike S2) on synthetic RK-02 exports."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_palette  # noqa: E402
import synth  # noqa: E402
from renderq.generated.materials import LIBRARY  # noqa: E402
from renderq.resolver import Resolver, ResolverInput  # noqa: E402


def _check(tmp_path: Path, parts: list[synth.Part], name: str = "RK-02_medium_zup.glb", **opts: object) -> dict:
    return check_palette.check_file(synth.write_glb(tmp_path / name, parts, **opts))


def _by_swatch(result: dict) -> dict[str, dict]:
    return {r["swatch"]: r for r in result["rows"] if r["swatch"]}


def test_expected_table_matches_fixture_drawings() -> None:
    text = (Path(__file__).resolve().parents[3] / "docs/fixture-drawings.md").read_text()
    for sw, (rgb, alpha, _) in check_palette.RK02_EXPECTED.items():
        if rgb is None:
            assert f"| {sw} | Copy of an Onshape default part color | as created |" in text
        else:
            assert f"| {sw} |" in text and f"| {', '.join(map(str, rgb))} | {alpha:g} |" in text


def test_exact_round_trip(tmp_path: Path) -> None:
    res = _check(tmp_path, synth.rk02())
    assert res["against"] == ["rk02"] and res["swatchMethod"] == "part name"
    s = res["summary"]
    assert s["checkedSwatches"] == 7 and s["exactSwatches"] == 7 and s["maxDist"] == 0
    assert s["unmapped"] == 0
    rows = _by_swatch(res)
    assert rows["S7"]["alpha"] == pytest.approx(0.5) and rows["S7"]["transparent"]
    assert rows["S7"]["alphaDelta8"] == 0
    assert rows["S8"]["expected"]["rgb"] is None and "dist" not in rows["S8"]
    assert s["s8"] == [synth.SYNTH_DEFAULT_RGB]


def test_off_by_one_is_within_tolerance(tmp_path: Path) -> None:
    res = _check(tmp_path, synth.rk02(overrides={"S3": (129, 127, 128)}))
    row = _by_swatch(res)["S3"]
    assert row["delta"] == [1, -1, 0] and row["dist"] == 1
    assert not row["exact"] and row["withinTolerance"]
    assert res["summary"]["exactSwatches"] == 6 and res["summary"]["withinToleranceSwatches"] == 7


def test_off_by_three_fails_and_strict_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = synth.write_glb(tmp_path / "RK-02_medium_zup.glb", synth.rk02(overrides={"S6": (35, 82, 192)}))
    row = _by_swatch(check_palette.check_file(path))["S6"]
    assert row["dist"] == 3 and not row["withinTolerance"]
    assert check_palette.main([str(path), "--strict"]) == 1
    assert "**no**" in capsys.readouterr().out


def test_s4_s5_distinguishable(tmp_path: Path) -> None:
    s = _check(tmp_path, synth.rk02())["summary"]["s4s5"]
    assert s["distinguishable"] and s["delta"] == [1, 0, 0] and s["minDist"] == 1


def test_s4_s5_collapsed(tmp_path: Path) -> None:
    res = _check(tmp_path, synth.rk02(overrides={"S5": (200, 60, 60)}))
    s = res["summary"]["s4s5"]
    assert not s["distinguishable"] and s["minDist"] == 0
    assert "**NOT distinguishable**" in check_palette.s4s5_text([res])


def test_float_drift_below_one_unit(tmp_path: Path) -> None:
    lin = [synth.srgb8_to_factor(c) - 1e-4 for c in (255, 250, 248)]  # S1 as built; 255 can only drift down
    res = _check(tmp_path, synth.rk02(linear_overrides={"S1": lin}))
    row = _by_swatch(res)["S1"]
    assert row["exact"] and row["linearError"] == pytest.approx(1e-4, rel=1e-3)


def test_names_lost_falls_back_to_x_order(tmp_path: Path) -> None:
    res = _check(tmp_path, synth.rk02(names=False), up="yup")
    assert res["swatchMethod"].startswith("order along X")
    rows = _by_swatch(res)
    assert rows["S1"]["part"] == "Part 1" and rows["S8"]["part"] == "Part 8"
    assert res["summary"]["exactSwatches"] == 7


def test_resolver_runs_on_every_primitive(tmp_path: Path) -> None:
    res = _check(tmp_path, synth.rk02())
    r = Resolver()
    for row in res["rows"]:
        expect = r.resolve(ResolverInput(base_color_factor=row["linear"]))
        assert row["resolver"]["step"] == expect.step
        assert row["resolver"]["family"] == expect.family
        assert row["resolver"]["rgb"] == list(expect.rgb)
        assert row["resolver"]["paletteKey"] == expect.palette_key


def test_against_palette(tmp_path: Path) -> None:
    entry = next(p for p in LIBRARY["palette"] if p["key"] == "al_anodized.red")
    near = (entry["rgb"][0] + 1, entry["rgb"][1], entry["rgb"][2])
    parts = [
        synth.Part("Exact", synth.box_faces((10, 10, 10), (0, 0, 0), tuple(entry["rgb"]))),
        synth.Part("Near", synth.box_faces((10, 10, 10), (20, 0, 0), near)),
        synth.Part("Odd", synth.box_faces((10, 10, 10), (40, 0, 0), (1, 254, 1))),
    ]
    res = _check(tmp_path, parts, name="RK-01_medium_zup.glb")
    assert res["against"] == ["palette"] and res["swatchMethod"] is None
    by = {r["part"]: r for r in res["rows"]}
    assert by["Exact"]["resolver"]["step"] == "palette" and by["Exact"]["nearestPalette"]["dist"] == 0
    assert by["Near"]["resolver"]["paletteKey"] == "al_anodized.red" and by["Near"]["nearestPalette"]["matches"]
    assert by["Odd"]["resolver"]["step"] == "fallback"
    ps = res["paletteSummary"]
    assert ps["primitives"] == 18 and ps["matchPalette"] == 12 and ps["exactPalette"] == 6


def test_cli_json_and_folder_filter(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    synth.write_glb(tmp_path / "RK-02_medium_zup.glb", synth.rk02())
    synth.write_glb(tmp_path / "RK-01_medium_zup.glb", synth.rk01())
    assert check_palette.main([str(tmp_path), "--json", "--against", "both"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [r["file"] for r in payload] == ["RK-02_medium_zup.glb"]
    assert payload[0]["against"] == ["palette", "rk02"]
    assert check_palette.main([str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "## S4 vs S5" in out and "## Resolver on every primitive" in out
