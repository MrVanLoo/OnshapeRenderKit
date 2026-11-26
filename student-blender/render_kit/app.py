"""One render, from a GLB on disk to a running background Blender. No bpy, so it runs anywhere the
vendored modules do; ui.py wraps it in a panel.

Uses the queue's own modules, copied in by build.py (student-blender/README.md, "One source"):
renderq.pairing (find the setup file), renderq.glb and renderq.shading (resolve materials),
renderq.blender.blender_command (the command line), and render_job.py (the render).

Every problem a student can cause or meet before Blender starts (no GLB, a moved or unreadable
GLB, not a GLB, a renders folder that can't be written, a full disk, a render already running into
the same folder, a Blender that moved while open) comes out of prepare() as core.SetupError, whose
message the panel shows as is.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from . import core
from ._vendor.renderq.blender import blender_command
from ._vendor.renderq.glb import GlbError, read_gltf_json
from ._vendor.renderq.pairing import find_sidecar, single_glb_in_folder
from ._vendor.renderq.shading import resolve_gltf
from .runner import Busy, OutputLock, RenderRun

VENDOR = Path(__file__).resolve().parent / "_vendor"
RENDER_JOB = VENDOR / "render_job.py"
ASSET_CONSUMER = "booth"
"""The package ships the booth-sized HDRIs and 1K wood maps (about 17 MB once slimmed)."""
PREVIEW_LONG_SIDE = 640
SPACE_MARGIN = 100 * 1024 * 1024
"""Free space wanted beyond the PNGs themselves (Blender's temp files, the log)."""
BYTES_PER_PIXEL = 8
"""Worst case for one PNG (RGBA, 16 bits per channel, no compression)."""


@cache
def presets() -> core.Presets:
    return core.Presets.load(VENDOR / "presets")


@cache
def assets() -> core.AssetStore:
    return core.AssetStore.load(VENDOR / "assets", ASSET_CONSUMER, VENDOR / "manifest.json")


def work_root() -> Path:
    """Job files, logs, locks, and extracted wood maps. Never the student's GLB folder."""
    env = os.environ.get("RENDERKIT_STUDENT_HOME")
    if env:
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "RenderKit" / "student-blender"
    return Path.home() / ".renderkit" / "student-blender"


def output_dir_for(glb: Path) -> Path:
    """Renders go in a folder beside the GLB: `Name renders/`."""
    return glb.parent / f"{glb.stem} renders"


def job_dir_for(glb: Path) -> Path:
    """One job folder per GLB: its name plus a short hash of its folder, so two Model.glb files in
    different folders never share a job.json or a log."""
    stem = re.sub(r"[^\w.-]+", "_", glb.stem) or "model"
    digest = hashlib.sha1(str(glb.parent).encode("utf-8")).hexdigest()[:8]
    return work_root() / "jobs" / f"{stem}-{digest}"


def lock_for(out_dir: Path) -> OutputLock:
    digest = hashlib.sha1(str(out_dir).encode("utf-8")).hexdigest()[:16]
    return OutputLock(work_root() / "locks" / f"{digest}.lock")


def preview_size(output: dict[str, int]) -> tuple[int, int]:
    scale = PREVIEW_LONG_SIDE / max(output["width"], output["height"])
    return round(output["width"] * scale), round(output["height"] * scale)


def setup_file_for(glb: Path) -> Path | None:
    if not glb.is_file():
        return None
    return find_sidecar(glb, single_glb_in_folder(glb))


def friendly_os_error(e: OSError, what: str) -> str:
    """An OSError in words a student can act on. `what` completes "Render Kit couldn't …"."""
    if e.errno in (errno.ENOSPC, errno.EDQUOT):
        return f"The disk is full, so Render Kit couldn't {what}. Free some space and try again."
    if e.errno == errno.EPERM:
        return (
            f"macOS didn't let Blender {what}. If the GLB is in Downloads, Desktop or Documents, allow "
            "Blender in System Settings → Privacy & Security → Files and Folders, or move the GLB "
            "into a folder of its own in your home folder."
        )
    if e.errno in (errno.EACCES, errno.EROFS):
        return f"Render Kit isn't allowed to {what}. Move the GLB into a folder you own (in Documents, say)."
    return f"Render Kit couldn't {what} ({e.strerror or e})."


def resolve_blender(binary_path: str) -> str:
    """The Blender to run in the background: this one (bpy.app.binary_path). Blender reports an
    absolute path to Contents/MacOS/Blender inside whatever the app is called ("Blender5.2
    LTS.app" works as well as "Blender.app", and the command is a list, so spaces need no quoting).
    If the file is gone, Blender was most likely moved or updated while open; the fix is to reopen
    it, not to render with some other Blender found on disk."""
    path = Path(binary_path) if binary_path else None
    if path is not None and path.suffix == ".app" and path.is_dir():
        path = path / "Contents" / "MacOS" / "Blender"
    if path is None or not path.is_file() or not os.access(path, os.X_OK):
        raise core.SetupError(
            f"Render Kit can't find the Blender program it is running in ({binary_path or 'unknown'}). "
            "If Blender was moved or updated while it was open, quit Blender and open it again."
        )
    return str(path.absolute())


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
    lock: OutputLock | None = None

    def start(self) -> RenderRun:
        """Start the background Blender. The run takes over the output folder's lock and drops it
        when Blender ends (or at once, if Blender can't be started)."""
        run = RenderRun(self.command, self.view_ids, self.log_path, out_dir=self.out_dir, lock=self.lock)
        self.lock = None
        run.start()
        return run

    def release(self) -> None:
        """Drop the output folder's lock without rendering."""
        if self.lock is not None:
            self.lock.release()
            self.lock = None


def check_glb(glb: Path) -> None:
    if not str(glb) or str(glb) == ".":
        raise core.SetupError("Choose a GLB first (the file you exported from Onshape).")
    if glb.is_dir():
        raise core.SetupError(f"{glb.name} is a folder. Choose the .glb file inside it.")
    if not glb.is_file():
        raise core.SetupError(f"Can't find {glb.name}. Was it moved or renamed?")
    if glb.suffix.lower() != ".glb":
        raise core.SetupError(f"{glb.name} isn't a .glb. In Onshape, export the part or assembly as GLB.")
    try:
        with glb.open("rb"):
            pass
    except OSError as e:
        raise core.SetupError(friendly_os_error(e, f"read {glb.name}")) from e


def check_output_dir(out_dir: Path, needed_bytes: int) -> None:
    """Make the renders folder and prove it can be written, before Blender starts, so a read-only
    folder or a full disk is a sentence in the panel rather than a failed render."""
    try:
        out_dir.mkdir(exist_ok=True)
    except FileExistsError:
        raise core.SetupError(
            f"There's a file called {out_dir.name} next to the GLB, where the renders folder goes. Rename or move it."
        ) from None
    except OSError as e:
        raise core.SetupError(friendly_os_error(e, f"make the folder {out_dir.name} next to the GLB")) from e
    probe = out_dir / ".renderkit-write-test"
    try:
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as e:
        raise core.SetupError(friendly_os_error(e, f"save renders in {out_dir.name}")) from e
    try:
        free = shutil.disk_usage(out_dir).free
    except OSError:
        return
    if free < needed_bytes:
        raise core.SetupError(
            f"The disk is nearly full ({free / 1e6:.0f} MB free; this render needs about "
            f"{needed_bytes / 1e6:.0f} MB). Free some space and try again."
        )


def prepare(glb: Path, choices: core.Choices, blender_binary: str) -> Prepared:
    """Everything up to starting Blender. Raises core.SetupError with a student-facing message.
    On success the result holds the output folder's lock: start() it or release() it."""
    try:
        return _prepare(glb, choices, blender_binary)
    except OSError as e:  # anything not caught nearer is still a sentence, never a traceback
        raise core.SetupError(friendly_os_error(e, "get the render ready")) from e


def _prepare(glb: Path, choices: core.Choices, blender_binary: str) -> Prepared:
    check_glb(glb)
    blender = resolve_blender(blender_binary)
    glb = glb.resolve()
    try:
        sidecar = setup_file_for(glb)
    except OSError as e:
        raise core.SetupError(friendly_os_error(e, f"look for the setup file next to {glb.name}")) from e
    setup = core.load_setup(sidecar)
    plan = core.plan_job(setup, presets(), choices)
    try:
        gltf = read_gltf_json(glb)
    except OSError as e:
        raise core.SetupError(friendly_os_error(e, f"read {glb.name}")) from e
    except (GlbError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise core.SetupError(f"{glb.name} couldn't be read as a GLB ({e}). Try exporting it again.") from e
    try:
        resolved = resolve_gltf(gltf, setup.overrides)
    except ValueError as e:
        raise core.SetupError(f"setup file {sidecar.name if sidecar else ''}: {e}") from e

    out_dir = output_dir_for(glb)
    lock = lock_for(out_dir)
    try:
        lock.acquire()
    except Busy:
        raise core.SetupError(
            f"Another render is already saving into {out_dir.name}. Wait for it to finish, or stop it first."
        ) from None
    try:
        return _prepare_locked(glb, sidecar, plan, resolved, out_dir, blender, lock)
    except BaseException:
        lock.release()
        raise


def _prepare_locked(
    glb: Path,
    sidecar: Path | None,
    plan: core.Plan,
    resolved: dict[str, Any],
    out_dir: Path,
    blender: str,
    lock: OutputLock,
) -> Prepared:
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
    check_output_dir(
        out_dir, len(view_ids) * job["render"]["width"] * job["render"]["height"] * BYTES_PER_PIXEL + SPACE_MARGIN
    )
    job_dir = job_dir_for(glb)
    try:
        job_dir.mkdir(parents=True, exist_ok=True)
        job_path = job_dir / "job.json"
        job_path.write_text(json.dumps(job, indent=2), encoding="utf-8")
    except OSError as e:
        raise core.SetupError(friendly_os_error(e, "write the render job")) from e
    # render_job.py skips views whose PNG exists (the queue's resume). Pressing Render here means
    # "render again", so clear this job's own PNGs, any half-written ones a stopped render left,
    # and the last run's blender_info.json. Nothing else in the folder is touched.
    for vid in view_ids:
        (out_dir / f"{vid}.png").unlink(missing_ok=True)
        (out_dir / f"{vid}.png.part.png").unlink(missing_ok=True)
    (out_dir / "blender_info.json").unlink(missing_ok=True)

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
        command=blender_command(blender, job_path, caffeinate=True, render_job=RENDER_JOB),
        notes=notes,
        lock=lock,
    )
