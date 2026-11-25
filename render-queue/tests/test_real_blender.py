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
FFMPEG = shutil.which("ffmpeg")

pytestmark = pytest.mark.skipif(BLENDER is None, reason=f"Blender {PINNED_BLENDER_VERSION} is not installed")


def test_real_blender_render(sample_glb: Path, renderkit_home: Path, tmp_path: Path) -> None:
    assert BLENDER is not None
    write_config(
        renderkit_home,
        blender_path=f'"{BLENDER}"',
        ffmpeg_path=f'"{FFMPEG or "ffmpeg"}"',
        assets_cache=f'"{tmp_path / "assets-cache"}"',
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
        overrides={"Bracket": MaterialOverride(family="steel")},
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
    used = {"Aluminum, anodized, Red", "Light (emissive), Warm white, High", "Steel, machined"}
    assert set(info["materialCounts"]) == used  # the override replaced the fallback plastic
    from renderq.shading import legend

    resolved = json.loads((paths.job_dir(job.id) / "resolve" / "resolved.json").read_text())
    assert {x["label"] for x in legend(resolved, info["materialCounts"])} == used
    assert info["viewTransform"] == "AgX"
    if sys.platform == "darwin":
        assert info["device"]["device"] == "METAL", info["device"]
    if FFMPEG:
        assert (outbox / "turntable.mp4").stat().st_size > 0
        assert not (paths.job_dir(job.id) / "render" / "turntable").exists()
