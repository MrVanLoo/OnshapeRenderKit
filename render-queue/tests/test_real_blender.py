"""End to end with the real Blender on a tiny synthetic GLB. Skips when Blender isn't installed.

Set RENDERQ_TEST_BLENDER to point at a Blender binary (for example on a Linux CI runner); otherwise
the installed Blender matching the pinned version (ADR 0003) is used, so the test runs on the
version the queue renders with. The turntable part also needs ffmpeg.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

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
