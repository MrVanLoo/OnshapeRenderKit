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
    assert info["viewTransform"] == "AgX"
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
for key, glb in cases.items():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    root, meshes, info = rj.import_and_normalize(glb)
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
    glbs: dict[str, str] = {}
    for f in FILES:
        doc = json.loads(f.read_text(encoding="utf-8"))
        for i, case in enumerate(doc["cases"]):
            key = f"{f.stem}#{i} {case['name']}"
            glbs[key] = str(write_vector_glb(tmp_path / f"{f.stem}_{i}.glb", case))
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
