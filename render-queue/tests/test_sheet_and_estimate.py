"""Contact sheet layout and legend, the tiny run preset, and the printed render-time estimate.
Fast: fake Blender and ffmpeg. The real-Blender run on the RK stand-ins is in test_real_blender.py."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from conftest import Fakes
from PIL import Image
from typer.testing import CliRunner

from renderq.cli import app
from renderq.config import EstimateConfig
from renderq.estimate import estimate_job
from renderq.models import JobSpec
from renderq.post import contact_sheet
from renderq.presets import load_presets
from renderq.scene import TINY, render_plan
from renderq.shading import legend

SHARED = Path(__file__).resolve().parents[2] / "shared"


def cli(*args: str, input: str | None = None) -> tuple[int, str]:
    result = CliRunner().invoke(app, list(args), input=input)
    return result.exit_code, result.output


def spec(**kw: Any) -> JobSpec:
    base: dict[str, Any] = dict(
        source="/x/model.glb",
        student="S",
        class_name="C",
        views=["hero", "front", "iso"],
        environment="studio_soft",
        output="slide_16x9",
        quality="good",
    )
    return JobSpec(**(base | kw))


def _spec_entry(key: str, label: str, rgb: list[int], step: str = "fallback") -> dict[str, Any]:
    return {"key": key, "label": label, "rgb": rgb, "step": step}


RESOLVED: dict[str, Any] = {
    "byColor": {
        "a82229ff": _spec_entry("a82229ff", "Aluminum, anodized, Red", [168, 34, 41], "palette"),
        "2052c0ff": _spec_entry("2052c0ff", "Plastic, satin", [32, 82, 192]),
        "5a8c3cff": _spec_entry("5a8c3cff", "Plastic, satin", [90, 140, 60]),
        "c83c3cff": _spec_entry("c83c3cff", "Plastic, satin", [200, 60, 60]),
        "c93c3cff": _spec_entry("c93c3cff", "Plastic, satin", [201, 60, 60]),
    },
    "parts": {"Bracket": _spec_entry("part:Bracket", "Steel, machined", [140, 140, 145], "override")},
    "fallback": _spec_entry("fallback", "Plastic, satin", [204, 204, 204]),
}


# -- legend -----------------------------------------------------------------------------------


def test_legend_keeps_every_color_of_a_shared_label() -> None:
    """The bug this fixes: three fallback plastics in three colors used to show as one swatch."""
    items = legend(RESOLVED)
    plastic = [i for i in items if i["label"] == "Plastic, satin"]
    # c83c3c and c93c3c are one step of export drift apart: one swatch.
    assert [i["rgb"] for i in plastic] == [[32, 82, 192], [90, 140, 60], [200, 60, 60]]
    assert [i["text"] for i in plastic] == [f"Plastic, satin #{h}" for h in ("2052C0", "5A8C3C", "C83C3C")]
    alone = next(i for i in items if i["label"] == "Aluminum, anodized, Red")
    assert alone["text"] == "Aluminum, anodized, Red"  # a single swatch keeps its plain label
    assert len(items) == 5


def test_legend_by_rendered_keys() -> None:
    used = {"a82229ff": 2, "part:Bracket": 1, "2052c0ff": 1, "fallback:0a0b0cff": 1}
    items = legend(RESOLVED, used_labels={"x"}, used_keys=used)  # keys win over labels
    assert [(i["text"], i["rgb"]) for i in items] == [
        ("Aluminum, anodized, Red", [168, 34, 41]),
        ("Plastic, satin #0A0B0C", [10, 11, 12]),  # a color Blender found outside resolved.json
        ("Plastic, satin #2052C0", [32, 82, 192]),
        ("Steel, machined", [140, 140, 145]),
    ]


def test_legend_by_labels_for_older_renders() -> None:
    items = legend(RESOLVED, used_labels={"Steel, machined"})
    assert [i["label"] for i in items] == ["Steel, machined"]


# -- contact sheet layout ---------------------------------------------------------------------


def _views(tmp_path: Path, n: int) -> list[tuple[str, Path]]:
    out = []
    for i in range(n):
        p = tmp_path / f"v{i}.png"
        Image.new("RGB", (160, 90), (40 * i, 90, 30)).save(p)
        out.append((f"View {i}", p))
    return out


def test_contact_sheet_layout_has_name_date_and_full_legend(tmp_path: Path) -> None:
    items = legend(RESOLVED)
    sheet = contact_sheet(
        _views(tmp_path, 3), tmp_path / "sheet.png", student="Ada L.", date="2026-11-25", legend=items, title="a.glb"
    )
    assert sheet.texts("student") == ["Ada L."]
    assert sheet.texts("subtitle") == ["2026-11-25   a.glb"]
    assert sheet.texts("view") == sheet.texts("viewLabel") == ["View 0", "View 1", "View 2"]
    assert sheet.texts("legendText") == [i["text"] for i in items]
    w, h = sheet.size
    with Image.open(sheet.path) as im:
        assert im.size == (w, h)
        for it in sheet.items:
            x0, y0, x1, y1 = it.box
            assert 0 <= x0 <= x1 < w and 0 <= y0 <= y1 < h, it
            if it.role == "swatch":
                assert im.getpixel(((x0 + x1) // 2, (y0 + y1) // 2)) == it.rgb
    js = sheet.to_json()
    assert js["file"] == "sheet.png" and js["size"] == [w, h]
    assert {"role": "student", "box": list(sheet.items[0].box), "text": "Ada L."} == js["items"][0]


def test_contact_sheet_shortens_text_that_would_run_off(tmp_path: Path) -> None:
    long_name = "Maximiliana " * 30
    long_label = {"label": "Painted or powder-coated metal, Black " * 3, "rgb": [1, 2, 3]}
    sheet = contact_sheet(_views(tmp_path, 1), tmp_path / "s.png", student=long_name, date="d", legend=[long_label])
    (name,) = sheet.texts("student")
    (label,) = sheet.texts("legendText")
    assert name.endswith("...") and name.startswith("Maximiliana")
    assert label.endswith("...")
    for it in sheet.items:
        assert it.box[2] < sheet.size[0], it


# -- tiny preset and the estimate -------------------------------------------------------------


def test_tiny_plan_keeps_views_and_shrinks_everything() -> None:
    presets = load_presets(SHARED)
    plan = render_plan(spec(turntable=True), presets, "tiny")
    assert plan.view_ids == ["hero", "front", "iso"]
    assert (plan.width, plan.height, plan.samples, plan.denoise) == (128, 72, 4, False)
    assert plan.turntable is not None
    assert plan.turntable["frames"] == TINY.turntable_frames
    assert (plan.turntable["width"], plan.turntable["height"], plan.turntable["samples"]) == (128, 72, 4)
    assert plan.turntable["fps"] == 24
    assert render_plan(spec(turntable=True), presets, "ci").turntable is None


def test_estimate_includes_the_turntable() -> None:
    presets = load_presets(SHARED)
    cfg = EstimateConfig()  # good 45 s per 1080p view, 6 s per turntable frame, 15 s scene
    e = estimate_job(spec(turntable=True), presets, cfg)
    assert (e.views, e.view_seconds, e.turntable_frames) == (3, 135.0, 96)
    assert e.turntable_seconds == 96 * 6.0
    assert e.total == 15 + 135 + 576
    # A smaller or lighter turntable costs less: pixels and samples both scale the frame time.
    half = estimate_job(spec(turntable=True, width=640, height=360, samples=32), presets, cfg)
    assert half.turntable_seconds == 96 * 6.0 * 0.25 * 0.5
    tiny = estimate_job(spec(turntable=True), presets, cfg, run_preset="tiny")
    assert tiny.turntable_frames == 8 and 0 < tiny.turntable_seconds < 1


def test_run_prints_estimate_with_turntables_before_asking(fakes: Fakes, sample_glb: Path) -> None:
    assert cli("add-glb", str(sample_glb))[0] == 0
    assert cli("add-glb", str(sample_glb), "--turntable", "--student", "Spinner")[0] == 0
    code, out = cli("run", "--dry-run")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].startswith("Estimated render time")
    assert lines[1] == "  job 1: 3 view(s) 2m 15s"
    assert lines[2] == "  job 2: 3 view(s) 2m 15s, turntable 96 frames 9m 36s"
    # 2 x (15 s scene + 135 s views) + 576 s turntable
    assert lines[3] == "  total: 14m 36s"
    assert fakes.calls == 0

    code, out = cli("run", input="n\n")
    assert code == 1
    assert out.index("total: 14m 36s") < out.index("Start this batch?")
    assert fakes.calls == 0

    code, out = cli("run", "--preset", "tiny", "--dry-run")
    assert "job 2: 3 view(s) 0s, turntable 8 frames 0s" in out


def test_tiny_preset_through_the_pipeline(fakes: Fakes, sample_glb: Path) -> None:
    import json

    from renderq.config import Paths

    cli("add-glb", str(sample_glb), "--turntable")
    code, out = cli("run", "--preset", "tiny", "--yes")
    assert code == 0, out
    bjob = json.loads((Paths().job_dir(1) / "scene" / "job.json").read_text())
    assert bjob["runPreset"] == "tiny"
    assert [v["id"] for v in bjob["views"]] == ["hero", "front", "iso"]
    assert (bjob["render"]["width"], bjob["render"]["height"], bjob["render"]["samples"]) == (128, 72, 4)
    assert bjob["turntable"]["frames"] == 8
    prov = json.loads((Paths().job_dir(1) / "post" / "provenance.json").read_text())
    assert prov["contactSheet"]["items"][0] == {
        "role": "student",
        "box": prov["contactSheet"]["items"][0]["box"],
        "text": "robot_arm",
    }
