"""End to end with the real Blender on a tiny synthetic GLB. Skips when Blender isn't installed.

Set RENDERQ_TEST_BLENDER to point at a Blender binary (for example on a Linux CI runner); otherwise
the installed Blender matching the pinned version (ADR 0003) is used, so the test runs on the
version the queue renders with. The turntable part also needs ffmpeg.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import write_config
from PIL import Image

from renderq.blender import find_pinned_blender
from renderq.config import PINNED_BLENDER_VERSION, Paths, load_config
from renderq.models import JobSpec, JobStatus, MaterialOverride
from renderq.pipeline import Pipeline
from renderq.presets import load_presets
from renderq.queue import JobQueue


def find_blender() -> str | None:
    env = os.environ.get("RENDERQ_TEST_BLENDER")
    if env and Path(env).exists():
        return env
    return find_pinned_blender(PINNED_BLENDER_VERSION)


BLENDER = find_blender()
# The fetched assets (shared/assets/fetch_assets.py), when present, so the wood part renders with
# its texture and the HDRI. Without them the job still renders, in flat tints on a gray world.
REPO_CACHE = Path(__file__).resolve().parents[2] / "assets-cache"
PINE_ZIP = REPO_CACHE / "queue" / "tex_wood_pine.zip"
FFMPEG = shutil.which("ffmpeg")

pytestmark = pytest.mark.skipif(BLENDER is None, reason=f"Blender {PINNED_BLENDER_VERSION} is not installed")


def test_real_blender_render(renderkit_home: Path, tmp_path: Path) -> None:
    from glbgen import Cube, sample_cubes, write_glb

    assert BLENDER is not None
    # The sample model plus a pine shelf board (0.12 x 0.02 x 0.04 m, long along x).
    shelf = Cube("Shelf", (0.0, 0.02, 0.05), 0.04, (0.6, 0.6, 0.6, 1.0), scale=(3.0, 0.5, 1.0))
    (tmp_path / "submissions").mkdir()
    sample_glb = write_glb(tmp_path / "submissions" / "robot_arm.glb", [*sample_cubes(), shelf])
    cache = REPO_CACHE if PINE_ZIP.exists() else tmp_path / "assets-cache"
    write_config(
        renderkit_home,
        blender_path=f'"{BLENDER}"',
        ffmpeg_path=f'"{FFMPEG or "ffmpeg"}"',
        assets_cache=f'"{cache}"',
    )
    paths = Paths()
    paths.ensure()
    config = load_config(paths)
    presets = load_presets(Path(config.shared_dir))
    queue = JobQueue(paths.queue_db)
    spec = JobSpec(
        source=str(sample_glb),
        student="Synthetic Student",
        class_name="Tests",
        views=["hero", "top"],
        environment="studio_soft",
        output="slide_16x9",
        quality="draft",
        turntable=FFMPEG is not None,
        overrides={"Bracket": MaterialOverride(family="steel"), "Shelf": MaterialOverride(family="wood_pine")},
        width=160,
        height=90,
        samples=4,
        turntable_frames=4,
    )
    job = queue.add(spec)
    outbox = Pipeline(paths, config, presets, queue, echo=lambda _: None).run_job(job)

    assert queue.get(job.id).status == JobStatus.DONE
    for view in ("hero", "top"):
        with Image.open(outbox / f"{view}.png") as im:
            assert im.size == (160, 90)
            # Not a blank frame: the model and backdrop give some contrast.
            lo, hi = im.convert("L").getextrema()
            assert hi - lo > 20
    assert (outbox / "contact_sheet.png").exists()
    info = json.loads((paths.job_dir(job.id) / "render" / "blender_info.json").read_text())
    assert info["blender"]
    assert info["normalize"]["bboxMin"][2] == pytest.approx(0.0, abs=1e-6)
    assert info["normalize"]["center"][0] == pytest.approx(0.0, abs=1e-6)
    used = {"Aluminum, anodized, Red", "Light (emissive), Warm white, High", "Steel, machined", "Pine"}
    assert set(info["materialCounts"]) == used  # the overrides replaced the fallback plastic
    # Wood (shared/materials/WOOD.md). With the fetched textures the shelf gets box-projected UVs,
    # 6 faces x 2 triangles. Without them (CI) it falls back to a flat tint and needs no UVs.
    if PINE_ZIP.exists():
        assert info["wood"]["parts"] == {"Shelf": 12}
        assert info["wood"]["textures"] == ["tex_wood_pine"]
        extracted = sorted(p.name for p in (paths.job_dir(job.id) / "scene" / "textures" / "tex_wood_pine").iterdir())
        assert extracted == ["color.jpg", "normal.jpg", "roughness.jpg"]  # never the .blend
    else:
        assert info["wood"]["parts"] == {}
        assert info["wood"]["textures"] == []
        assert "tex_wood_pine" in info["wood"]["fallbacks"]
    from renderq.shading import legend

    resolved = json.loads((paths.job_dir(job.id) / "resolve" / "resolved.json").read_text())
    assert {x["label"] for x in legend(resolved, info["materialCounts"])} == used
    assert info["viewTransform"] == "Khronos PBR Neutral"  # look.json pbr_neutral (ADR 0009)
    # The environment's key light (ADR 0009): a sun, aimed for each view relative to its camera.
    key = json.loads((paths.job_dir(job.id) / "scene" / "job.json").read_text())["environment"]["keyLight"]
    assert info["keyLight"]["strength"] == pytest.approx(key["strength"])
    assert info["keyLight"]["directions"], info["keyLight"]
    for d in info["keyLight"]["directions"].values():
        assert d[2] == pytest.approx(math.sin(math.radians(key["elevationDeg"])), abs=1e-5)
    if sys.platform == "darwin":
        assert info["device"]["device"] == "METAL", info["device"]
    if FFMPEG:
        assert (outbox / "turntable.mp4").stat().st_size > 0
        assert not (paths.job_dir(job.id) / "render" / "turntable").exists()


# -- transparent background and depth of field --------------------------------------------------


def _setup(renderkit_home: Path, tmp_path: Path) -> tuple[Paths, Any, Any, JobQueue]:
    assert BLENDER is not None
    write_config(
        renderkit_home,
        blender_path=f'"{BLENDER}"',
        ffmpeg_path=f'"{FFMPEG or "ffmpeg"}"',
        assets_cache=f'"{REPO_CACHE if PINE_ZIP.exists() else tmp_path / "assets-cache"}"',
    )
    paths = Paths()
    paths.ensure()
    config = load_config(paths)
    return paths, config, load_presets(Path(config.shared_dir)), JobQueue(paths.queue_db)


def _red_boxes(im: Image.Image) -> list[tuple[int, int, int, int]]:
    """Bounding box of the red (cube) pixels in the left and the right half of the image."""
    rgb = im.convert("RGB")
    w, h = rgb.size
    out = []
    for x_lo, x_hi in ((0, w // 2), (w // 2, w)):
        pts = [(x, y) for y in range(h) for x in range(x_lo, x_hi) if (p := rgb.getpixel((x, y)))[0] > p[1] + 40]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        out.append((min(xs), min(ys), max(xs), max(ys)))
    return out


def _edge_strength(im: Image.Image, box: tuple[int, int, int, int]) -> float:
    """Mean over the box's middle rows of the steepest step between neighboring pixels: a sharp
    edge is one big step, a blurred one many small ones. Flat-area sampling noise barely moves it,
    unlike a Laplacian variance at a few samples."""
    lum = im.convert("L")
    x0, y0, x1, y1 = box
    rows = range(y0 + (y1 - y0) // 4, y1 - (y1 - y0) // 4 + 1)
    xs = range(max(0, x0 - 8), min(lum.width - 1, x1 + 8))
    steps = [max(abs(int(lum.getpixel((x + 1, y))) - int(lum.getpixel((x, y)))) for x in xs) for y in rows]
    return sum(steps) / len(steps)


def test_real_blender_transparent_still_and_opaque_turntable(
    renderkit_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from glbgen import Cube, palette_linear, write_glb

    import renderq.pipeline as pipeline_mod

    paths, config, presets, queue = _setup(renderkit_home, tmp_path)
    glb = write_glb(tmp_path / "block.glb", [Cube("Block", (0.0, 0.05, 0.0), 0.1, palette_linear("al_anodized.red"))])
    spec = JobSpec(
        source=str(glb),
        student="Synthetic Student",
        class_name="Tests",
        views=["hero"],
        environment="studio_soft",
        output="slide_16x9",
        quality="draft",
        turntable=True,
        background="transparent",
        shadow_catcher=True,
        width=160,
        height=90,
        samples=16,
        turntable_frames=2,
    )
    frame_modes: list[str] = []

    def fake_encode(ffmpeg: str, frames_dir: Path, out_path: Path, **kw: Any) -> Path:
        # No ffmpeg needed: look at the frames the MP4 would get, then write a stand-in file.
        for f in sorted(frames_dir.glob("frame_*.png")):
            with Image.open(f) as im:
                frame_modes.append(im.mode)
        out_path.write_bytes(b"mp4")
        return out_path

    monkeypatch.setattr(pipeline_mod, "encode_turntable", fake_encode)
    job = queue.add(spec)
    outbox = Pipeline(paths, config, presets, queue, echo=lambda _: None).run_job(job)

    with Image.open(outbox / "hero.png") as im:
        assert im.mode == "RGBA"
        alpha = im.getchannel("A")
        w, h = im.size
        assert alpha.getpixel((0, 0)) == 0  # sky corner: see-through
        assert alpha.getpixel((w // 2, h // 2)) == 255  # the block
        # The ground shadow: partly transparent pixels below the block. Edge antialiasing is only
        # a thin rim, so require a real patch.
        block_rows = [y for y in range(h) if alpha.getpixel((w // 2, y)) == 255]
        below = max(block_rows) + 2
        partial = [a for y in range(below, h) for x in range(w) if 0 < (a := alpha.getpixel((x, y))) < 255]
        assert len(partial) > 20, (below, len(partial))
        assert max(partial) > 40
    assert frame_modes == ["RGB", "RGB"]  # turntable frames are opaque, on the sweep
    info = json.loads((paths.job_dir(job.id) / "render" / "blender_info.json").read_text())
    assert info["background"] == {"stills": "transparent", "shadowCatcher": True}
    assert info["turntable"]["background"] == "sweep" and info["turntable"]["dof"] is False
    prov = json.loads((outbox / "provenance.json").read_text())
    assert prov["background"]["mode"] == "transparent" and prov["background"]["turntable"] == "sweep"
    with Image.open(outbox / "contact_sheet.png") as sheet:
        assert sheet.mode == "RGB"
    log = "".join(p.read_text() for p in (paths.job_dir(job.id) / "logs").glob("blender-*.log"))
    assert "turntable renders on the sweep" in log


def test_real_blender_white_background(renderkit_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """studio_white (ADR 0009): stills and turntable frames come out opaque, on pure white, with a
    gray ground shadow at the preset's shadowOpacity."""
    from glbgen import Cube, palette_linear, write_glb

    import renderq.pipeline as pipeline_mod

    paths, config, presets, queue = _setup(renderkit_home, tmp_path)
    glb = write_glb(tmp_path / "block.glb", [Cube("Block", (0.0, 0.05, 0.0), 0.1, palette_linear("al_anodized.red"))])
    env = presets.environment("studio_white")
    assert env.background == "white"
    spec = JobSpec(
        source=str(glb),
        student="Synthetic Student",
        class_name="Tests",
        views=["hero"],
        environment="studio_white",
        output="slide_16x9",
        quality="draft",
        turntable=True,
        background="white",
        shadow_catcher=True,
        width=160,
        height=90,
        samples=16,
        turntable_frames=2,
    )
    frames: list[tuple[str, Any]] = []

    def fake_encode(ffmpeg: str, frames_dir: Path, out_path: Path, **kw: Any) -> Path:
        for f in sorted(frames_dir.glob("frame_*.png")):
            with Image.open(f) as im:
                frames.append((im.mode, im.convert("RGB").getpixel((0, 0))))
        out_path.write_bytes(b"mp4")
        return out_path

    monkeypatch.setattr(pipeline_mod, "encode_turntable", fake_encode)
    job = queue.add(spec)
    outbox = Pipeline(paths, config, presets, queue, echo=lambda _: None).run_job(job)

    with Image.open(outbox / "hero.png") as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        assert rgb.getpixel((0, 0)) == (255, 255, 255)  # pure white, like Onshape
        assert im.mode == "RGB" or im.getchannel("A").getextrema() == (255, 255)
        # The ground shadow: gray, never black (shadowOpacity 0.5), below the block.
        col = [rgb.getpixel((x, y)) for y in range(h // 2, h) for x in range(w)]
        grays = [p[0] for p in col if p[0] == p[1] == p[2] and 0 < p[0] < 250]
        assert grays, "no ground shadow"
        assert min(grays) >= int(255 * (1 - env.shadow_opacity)) - 2
    assert frames and all(px == (255, 255, 255) for _, px in frames)  # turntable on white too
    prov = json.loads((outbox / "provenance.json").read_text())
    assert prov["background"]["mode"] == "white" and prov["background"]["turntable"] == "white"
    assert prov["background"]["shadowOpacity"] == env.shadow_opacity


def test_real_blender_depth_of_field(renderkit_home: Path, tmp_path: Path) -> None:
    from glbgen import Cube, palette_linear, write_glb
    from test_render_job_math import rj

    from renderq.models import SidecarCamera

    paths, config, presets, queue = _setup(renderkit_home, tmp_path)
    red = palette_linear("al_anodized.red")
    # glTF is Y up: Near sits 0.15 m toward the front camera (glTF +z is Blender -y), Far 0.15 m back.
    glb = write_glb(
        tmp_path / "pair.glb",
        [Cube("Near", (-0.06, 0.03, 0.15), 0.06, red), Cube("Far", (0.06, 0.03, -0.15), 0.06, red)],
    )
    near_point = (-0.06, -0.15, 0.03)  # Near's center after normalizing (center x/y, floor z = 0)
    renders: dict[str, Path] = {}
    infos: dict[str, Any] = {}
    for name, fstop in (("sharp", None), ("dof", 1.4)):
        spec = JobSpec(
            source=str(glb),
            student=f"Synthetic {name}",
            class_name="Tests",
            views=["front"],
            environment="studio_soft",
            output="slide_16x9",
            quality="draft",
            camera=SidecarCamera(view="front", focal_length_mm=100.0),
            dof_fstop=fstop,
            dof_focus_point=near_point if fstop else None,
            width=320,
            height=180,
            samples=16,
            up_axis="+Y",  # glbgen writes glTF's Y up; auto would read it as Z up
        )
        job = queue.add(spec)
        outbox = Pipeline(paths, config, presets, queue, echo=lambda _: None).run_job(job)
        renders[name] = outbox / "front.png"
        infos[name] = json.loads((paths.job_dir(job.id) / "render" / "blender_info.json").read_text())

    assert "dof" not in infos["sharp"]
    dof = infos["dof"]["dof"]
    assert dof["fStop"] == 1.4 and dof["apertureBlades"] == 0
    assert dof["focusPoint"] == list(near_point)
    # The front camera looks along +y, so Near's depth is the camera distance minus 0.15 m.
    radius = infos["dof"]["normalize"]["radius"]
    margin = presets.view("front").margin
    expected = rj.camera_distance(radius, 100.0, 320, 180, margin) - 0.15
    assert dof["focusDistances"]["front"] == pytest.approx(expected, abs=1e-3)

    with Image.open(renders["sharp"]) as sharp, Image.open(renders["dof"]) as blurred:
        near_box, far_box = _red_boxes(sharp)  # Near is on the left, Far on the right
        near = _edge_strength(blurred, near_box) / _edge_strength(sharp, near_box)
        far = _edge_strength(blurred, far_box) / _edge_strength(sharp, far_box)
    # Near, in focus, keeps its edges; Far, 0.3 m behind it at f/1.4, goes soft.
    assert near > 0.7, (near, far)
    assert far < 0.6, (near, far)
    assert far < near - 0.2, (near, far)


# -- normalizer vectors through the real glTF importer ------------------------------------------

_VECTOR_DRIVER = """
import json, sys
sys.path.insert(0, sys.argv[sys.argv.index("--") + 1])
import bpy
import render_job as rj
cases = json.load(open(sys.argv[-2]))
out = {}
for key, (glb, up) in cases.items():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    root, meshes, info = rj.import_and_normalize(glb, up)
    bpy.context.view_layer.update()
    verts = {o.name: [list(o.matrix_world @ v.co) for v in o.data.vertices] for o in meshes}
    out[key] = {"info": info, "vertices": verts}
json.dump(out, open(sys.argv[-1], "w"))
"""


def test_real_blender_normalizer_vectors(tmp_path: Path) -> None:
    """Every case in shared/glb/vectors/ through Blender's glTF importer and import_and_normalize.
    No render: one Blender launch imports each case's GLB and reports the normalized frame."""
    import subprocess

    from glbgen import write_vector_glb
    from test_normalize_vectors import FILES

    assert BLENDER is not None
    expected: dict[str, tuple[float, dict[str, Any]]] = {}
    glbs: dict[str, tuple[str, str]] = {}
    for f in FILES:
        doc = json.loads(f.read_text(encoding="utf-8"))
        for i, case in enumerate(doc["cases"]):
            key = f"{f.stem}#{i} {case['name']}"
            glbs[key] = (str(write_vector_glb(tmp_path / f"{f.stem}_{i}.glb", case)), case.get("upAxis", "auto"))
            expected[key] = (doc["tolerance"], case["expected"])
    (tmp_path / "cases.json").write_text(json.dumps(glbs))
    (tmp_path / "driver.py").write_text(_VECTOR_DRIVER)
    blender_dir = Path(__file__).resolve().parents[1] / "blender"
    cmd = [BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(tmp_path / "driver.py")]
    cmd += ["--", str(blender_dir), str(tmp_path / "cases.json"), str(tmp_path / "out.json")]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    got = json.loads((tmp_path / "out.json").read_text())

    for key, (tol, exp) in expected.items():
        info, verts = got[key]["info"], got[key]["vertices"]
        if "upAxisUsed" in exp:
            assert info["upAxisUsed"] == exp["upAxisUsed"], key
        for k in ("translation", "bboxMin", "bboxMax", "center"):
            assert info[k] == pytest.approx(exp[k], abs=tol), (key, k)
        assert info["radius"] == pytest.approx(exp["radius"], abs=tol), key
        # The real vertex box after normalizing, independent of what normalize_frame reported.
        every = [p for ps in verts.values() for p in ps]
        lo = [min(p[i] for p in every) for i in range(3)]
        hi = [max(p[i] for p in every) for i in range(3)]
        assert lo == pytest.approx(exp["bboxMin"], abs=tol), key
        assert hi == pytest.approx(exp["bboxMax"], abs=tol), key
        for v in exp.get("vertices", []):
            # The importer may reorder vertices, so look for the expected point on that object.
            near = min(math.dist(p, v["at"]) for p in verts[v["node"]])
            assert near <= tol, (key, v)


# -- queue end to end on the synthetic RK stand-ins (docs/plan.md, Component C acceptance) ------
#
# Through the real CLI (`renderq add-glb`, then `renderq run --preset tiny`) with the real Blender:
# RK-01 to RK-04 and RK-06 as drawn by shared/glb/tools/synth.py (look-alikes, not Onshape
# exports), the default views, the contact sheet, and an RK-04 turntable. `--preset tiny` renders
# 128x72 at 4 samples with an 8-frame turntable. Marked slow: conftest.py says when it runs.

SYNTH_DIR = Path(__file__).resolve().parents[2] / "shared" / "glb" / "tools"
FFPROBE = shutil.which("ffprobe")
STANDINS = ("RK-01", "RK-02", "RK-03", "RK-04", "RK-06")
# Swatches each stand-in's legend must show: every color that rendered, with RK-02's deliberate
# one-step export drift (c83c3c and c93c3c) merged into one swatch.
LEGEND_SWATCHES = {"RK-01": 1, "RK-02": 7, "RK-03": 4, "RK-04": 6, "RK-06": 2}


def _cli(*args: str, input: str | None = None) -> tuple[int, str]:
    from typer.testing import CliRunner

    from renderq.cli import app

    result = CliRunner().invoke(app, list(args), input=input)
    return result.exit_code, result.output


def _write_standins(folder: Path) -> dict[str, Path]:
    sys.path.insert(0, str(SYNTH_DIR))
    try:
        import synth
    finally:
        sys.path.remove(str(SYNTH_DIR))
    # glTF is Y up; synth's default is the Z-up variant spike S1 also covers, so ask for Y up.
    return {fx: synth.write_glb(folder / f"{fx}.glb", synth.FIXTURES[fx](), up="yup") for fx in STANDINS}


def _mp4_top_level_boxes(path: Path) -> list[str]:
    data = path.read_bytes()
    boxes, i = [], 0
    while i + 8 <= len(data):
        size = int.from_bytes(data[i : i + 4], "big")
        kind = data[i + 4 : i + 8].decode("latin-1")
        if size == 1:
            size = int.from_bytes(data[i + 8 : i + 16], "big")
        elif size == 0:
            size = len(data) - i
        boxes.append(kind)
        i += max(size, 8)
    return boxes


def _mean_abs_diff(a: Image.Image, b: Image.Image) -> float:
    from PIL import ImageChops, ImageStat

    return sum(ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB"))).mean) / 3


def _check_contact_sheet(outbox: Path, prov: dict[str, Any], student: str, date: str, fx: str) -> None:
    sheet = prov["contactSheet"]
    w, h = sheet["size"]
    by_role: dict[str, list[dict[str, Any]]] = {}
    for it in sheet["items"]:
        by_role.setdefault(it["role"], []).append(it)
        x0, y0, x1, y1 = it["box"]
        assert 0 <= x0 <= x1 < w and 0 <= y0 <= y1 < h, (fx, it)  # nothing drawn off the sheet
    assert [i["text"] for i in by_role["student"]] == [student], fx
    assert by_role["subtitle"][0]["text"].startswith(date), fx
    assert [i["text"] for i in by_role["view"]] == ["Hero", "Front", "Isometric"], fx
    assert [i["text"] for i in by_role["legendHeading"]] == ["Materials"], fx

    # The legend: one swatch per material that rendered, and every rendered label present.
    used = set(prov["blender"]["materialCounts"])
    swatches = by_role["swatch"]
    assert {s["text"] for s in swatches} == used, fx
    assert len(swatches) == LEGEND_SWATCHES[fx], (fx, swatches)
    texts = [t["text"] for t in by_role["legendText"]]
    assert len(set(texts)) == len(texts) == len(swatches), (fx, texts)  # each swatch reads apart
    assert not any(t.endswith("...") for t in texts), (fx, texts)
    with Image.open(outbox / "contact_sheet.png") as im:
        assert im.size == (w, h)
        rgb = im.convert("RGB")
        for s in swatches:
            x0, y0, x1, y1 = s["box"]
            assert rgb.getpixel(((x0 + x1) // 2, (y0 + y1) // 2)) == tuple(s["rgb"]), (fx, s)
        for v in by_role["view"]:  # each cell holds a render, not the flat sheet background
            lo, hi = rgb.crop(tuple(v["box"])).convert("L").getextrema()
            assert hi - lo > 20, (fx, v)


def _check_turntable(outbox: Path, prov: dict[str, Any], tmp_path: Path) -> None:
    import subprocess

    mp4 = outbox / "turntable.mp4"
    frames, fps = prov["turntable"]["frames"], prov["turntable"]["fps"]
    assert (frames, fps) == (8, 24)
    # The closing angle: frame 0 at 0 degrees, the last one step short of 360, so the next loop's
    # frame 0 is one ordinary step after the last frame and nothing repeats at the seam.
    angles = prov["blender"]["turntable"]["anglesDeg"]
    step = 360.0 / frames
    assert angles == pytest.approx([i * step for i in range(frames)])
    assert angles[-1] + step == pytest.approx(360.0)

    # QuickTime and Safari: H.264 (avc1) in yuv420p, with moov before mdat (faststart).
    boxes = _mp4_top_level_boxes(mp4)
    assert "moov" in boxes and "mdat" in boxes and boxes.index("moov") < boxes.index("mdat"), boxes
    if FFPROBE:
        cmd = [FFPROBE, "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_streams"]
        cmd += ["-show_format", "-of", "json", str(mp4)]
        probe = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
        (stream,) = probe["streams"]
        assert stream["codec_name"] == "h264" and stream["codec_tag_string"] == "avc1", stream
        assert stream["pix_fmt"] == "yuv420p", stream
        assert stream["profile"] in ("Constrained Baseline", "Baseline", "Main", "High"), stream
        assert (stream["width"], stream["height"]) == (128, 72)
        assert stream["r_frame_rate"] == f"{fps}/1"
        assert int(stream["nb_read_frames"]) == frames  # no frame added or dropped
        assert float(probe["format"]["duration"]) == pytest.approx(frames / fps, abs=0.5 / fps)

    # Decode it back: every step, the seam's last-to-first included, moves the model a similar
    # amount, and no two neighbors are the same picture.
    out = tmp_path / "decoded"
    out.mkdir()
    subprocess.run([FFMPEG or "ffmpeg", "-v", "error", "-i", str(mp4), str(out / "f_%03d.png")], check=True)
    decoded = [Image.open(p) for p in sorted(out.glob("f_*.png"))]
    assert len(decoded) == frames
    steps = [_mean_abs_diff(decoded[i], decoded[(i + 1) % frames]) for i in range(frames)]
    seam, inner = steps[-1], sorted(steps[:-1])
    median = inner[len(inner) // 2]
    assert min(steps) > 0.5, steps  # nothing duplicated
    assert 0.25 * median < seam < 4 * median, steps  # the seam is an ordinary step


@pytest.mark.slow
@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")
def test_real_blender_queue_e2e_standins(renderkit_home: Path, tmp_path: Path) -> None:
    import time

    assert BLENDER is not None
    t0 = time.monotonic()
    glbs = _write_standins(tmp_path / "submissions")
    write_config(
        renderkit_home,
        blender_path=f'"{BLENDER}"',
        ffmpeg_path=f'"{FFMPEG}"',
        caffeinate="false",
        assets_cache=f'"{REPO_CACHE if PINE_ZIP.exists() else tmp_path / "assets-cache"}"',
    )
    students = {fx: f"Stand-in {fx}" for fx in STANDINS}
    for fx in STANDINS:
        extra = ["--turntable"] if fx == "RK-04" else []
        code, out = _cli("add-glb", str(glbs[fx]), "--class", "E2E", "--student", students[fx], *extra)
        assert code == 0, out

    # The estimate comes first and counts the turntable; a batch with a turntable asks, default no.
    code, out = _cli("run", "--preset", "tiny", input="n\n")
    assert code == 1 and "Start this batch?" in out, out
    assert "Estimated render time" in out and "total:" in out
    assert out.count("3 view(s)") == len(STANDINS)
    assert "job 4: 3 view(s)" in out and "turntable 8 frames" in out
    assert not list(Paths().jobs.glob("*/render/*.png"))  # nothing rendered after "no"

    t_run = time.monotonic()
    code, out = _cli("run", "--preset", "tiny", "--yes")
    run_seconds = time.monotonic() - t_run
    assert code == 0, out
    assert out.index("Estimated render time") < out.index("job 1: RK-01.glb")

    queue = JobQueue(Paths().queue_db)
    jobs = {Path(j.spec.source).stem: j for j in queue.jobs()}
    assert set(jobs) == set(STANDINS)
    for fx, job in jobs.items():
        assert job.status == JobStatus.DONE, (fx, job.error)
        outbox = Path(job.outbox or "")
        for view in ("hero", "front", "iso"):
            with Image.open(outbox / f"{view}.png") as im:
                assert im.size == (128, 72), (fx, view)
                lo, hi = im.convert("L").getextrema()
                assert hi - lo > 20, (fx, view)  # the model is in frame, not a blank backdrop
        assert (outbox / "contact_sheet.png").exists()
        prov = json.loads((outbox / "provenance.json").read_text())
        assert prov["runPreset"] == "tiny"
        date = job.created.astimezone().strftime("%Y-%m-%d")
        _check_contact_sheet(outbox, prov, students[fx], date, fx)
        if fx == "RK-04":
            _check_turntable(outbox, prov, tmp_path)
        else:
            assert not (outbox / "turntable.mp4").exists()
    print(f"\nstand-ins: {time.monotonic() - t0:.1f}s in all, renderq run {run_seconds:.1f}s")
