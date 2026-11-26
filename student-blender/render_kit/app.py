"""One render, from a GLB on disk to a running background Blender. No bpy, so it runs anywhere the
vendored modules do; ui.py wraps it in a panel.

Uses the queue's own modules, copied in by build.py (student-blender/README.md, "One source"):
renderq.pairing (find the setup file), renderq.glb and renderq.shading (resolve materials),
renderq.blender.blender_command (the command line), and render_job.py (the render).
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from . import core
from ._vendor.renderq.blender import blender_command
from ._vendor.renderq.glb import GlbError, read_gltf_json
from ._vendor.renderq.pairing import find_sidecar, single_glb_in_folder
from ._vendor.renderq.shading import resolve_gltf
from .runner import RenderRun

VENDOR = Path(__file__).resolve().parent / "_vendor"
RENDER_JOB = VENDOR / "render_job.py"
ASSET_CONSUMER = "booth"
"""The package ships the booth-sized HDRIs and 1K wood maps (about 17 MB once slimmed)."""
PREVIEW_LONG_SIDE = 640


@cache
def presets() -> core.Presets:
    return core.Presets.load(VENDOR / "presets")


@cache
def assets() -> core.AssetStore:
    return core.AssetStore.load(VENDOR / "assets", ASSET_CONSUMER, VENDOR / "manifest.json")


def work_root() -> Path:
    """Job files, logs, and extracted wood maps. Never the student's GLB folder."""
    env = os.environ.get("RENDERKIT_STUDENT_HOME")
    if env:
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "RenderKit" / "student-blender"
    return Path.home() / ".renderkit" / "student-blender"


def output_dir_for(glb: Path) -> Path:
    """Renders go in a folder beside the GLB: `Name renders/`."""
    return glb.parent / f"{glb.stem} renders"


def preview_size(output: dict[str, int]) -> tuple[int, int]:
    scale = PREVIEW_LONG_SIDE / max(output["width"], output["height"])
    return round(output["width"] * scale), round(output["height"] * scale)


def setup_file_for(glb: Path) -> Path | None:
    if not glb.is_file():
        return None
    return find_sidecar(glb, single_glb_in_folder(glb))


@dataclass
class Prepared:
    glb: Path
    sidecar: Path | None
    job_path: Path
    log_path: Path
    out_dir: Path
    view_ids: list[str]
    command: list[str]
    notes: list[str] = field(default_factory=list)

    def start(self) -> RenderRun:
        run = RenderRun(self.command, self.view_ids, self.log_path)
        run.start()
        return run


def check_glb(glb: Path) -> None:
    if not str(glb) or str(glb) == ".":
        raise core.SetupError("Choose a GLB first (the file you exported from Onshape).")
    if not glb.is_file():
        raise core.SetupError(f"Can't find {glb.name}. Was it moved or renamed?")
    if glb.suffix.lower() != ".glb":
        raise core.SetupError(f"{glb.name} isn't a .glb. In Onshape, export the part or assembly as GLB.")


def prepare(glb: Path, choices: core.Choices, blender_binary: str) -> Prepared:
    """Everything up to starting Blender. Raises core.SetupError with a student-facing message."""
    check_glb(glb)
    glb = glb.resolve()
    sidecar = setup_file_for(glb)
    setup = core.load_setup(sidecar)
    plan = core.plan_job(setup, presets(), choices)
    try:
        gltf = read_gltf_json(glb)
    except (GlbError, OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise core.SetupError(f"{glb.name} couldn't be read as a GLB ({e}). Try exporting it again.") from e
    try:
        resolved = resolve_gltf(gltf, setup.overrides)
    except ValueError as e:
        raise core.SetupError(f"setup file {sidecar.name if sidecar else ''}: {e}") from e

    out_dir = output_dir_for(glb)
    try:
        out_dir.mkdir(exist_ok=True)
    except OSError as e:
        raise core.SetupError(f"Can't make the folder {out_dir.name} next to the GLB ({e}).") from e
    job_dir = work_root() / "jobs" / (re.sub(r"[^\w.-]+", "_", glb.stem) or "model")
    job_dir.mkdir(parents=True, exist_ok=True)
    job = core.build_job(
        plan,
        presets(),
        assets(),
        glb_path=glb,
        output_dir=out_dir,
        texture_dir=work_root() / "textures",
        resolved=resolved,
    )
    view_ids = [v["id"] for v in job["views"]]
    # render_job.py skips views whose PNG exists (the queue's resume). Pressing Render here means
    # "render again", so clear this job's own PNGs and nothing else.
    for vid in view_ids:
        (out_dir / f"{vid}.png").unlink(missing_ok=True)
    job_path = job_dir / "job.json"
    job_path.write_text(json.dumps(job, indent=2), encoding="utf-8")

    notes: list[str] = []
    if resolved["unmatchedOverrides"]:
        n = len(resolved["unmatchedOverrides"])
        notes.append(f"{n} material choice(s) in the setup file name parts this GLB doesn't have.")
    if job["environment"]["hdriPath"] is None:
        notes.append("This package has no HDRI for that environment, so the lighting is plain gray.")
    missing = [t for t, meta in job["textures"].items() if meta["zip"] is None]
    if missing:
        notes.append("Wood textures missing from this package; wood renders as flat color.")
    return Prepared(
        glb=glb,
        sidecar=sidecar,
        job_path=job_path,
        log_path=job_dir / "blender.log",
        out_dir=out_dir,
        view_ids=view_ids,
        command=blender_command(blender_binary, job_path, caffeinate=True, render_job=RENDER_JOB),
        notes=notes,
    )
