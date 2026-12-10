"""The six stages. Each writes into its own folder in the job folder and drops a .done marker, so a
failed job resumes at the first unfinished stage.

    jobs/00042/
        fetch/model.glb  (+ the .renderbooth.json sidecar, if any)
        resolve/resolved.json
        scene/job.json
        render/<view>.png, render/turntable/frame_NNNN.png, render/blender_info.json
        post/contact_sheet.png, post/turntable.mp4, post/provenance.json
        deliver/.done
        logs/blender-<n>.log, logs/ffmpeg.log
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image

from renderq import __version__
from renderq.blender import run_blender
from renderq.config import Config, Paths
from renderq.glb import read_gltf_json, summarize
from renderq.models import STAGES, JobStatus
from renderq.post import contact_sheet, encode_turntable, write_provenance
from renderq.presets import Presets
from renderq.queue import Job, JobQueue, now_iso
from renderq.scene import build_blender_job, spec_hash
from renderq.shading import legend, resolve_gltf

Echo = Callable[[str], None]

TURNTABLE_SWEEP_NOTE = "stills are transparent, but the turntable renders on the sweep (an MP4 has no alpha)"
AUTO_Y_UP_NOTE = (
    'auto stood the model Y up: it looks exported with "Y axis up" on (ADR 0008). '
    "If it rendered on its side, queue it again with --up-axis +Z"
)


class StageError(RuntimeError):
    pass


def safe_name(s: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9 ._-]+", "_", s).strip(" ._")
    return cleaned or "unnamed"


class Pipeline:
    def __init__(
        self,
        paths: Paths,
        config: Config,
        presets: Presets,
        queue: JobQueue,
        run_preset: str | None = None,
        echo: Echo = print,
    ) -> None:
        self.paths = paths
        self.config = config
        self.presets = presets
        self.queue = queue
        self.run_preset = run_preset
        self.echo = echo

    # -- markers ---------------------------------------------------------------------------

    @staticmethod
    def _marker(job_dir: Path, stage: str) -> Path:
        return job_dir / stage / ".done"

    def is_done(self, job_dir: Path, stage: str) -> bool:
        return self._marker(job_dir, stage).exists()

    def _mark_done(self, job_dir: Path, stage: str, extra: dict[str, Any] | None = None) -> None:
        m = self._marker(job_dir, stage)
        m.parent.mkdir(parents=True, exist_ok=True)
        m.write_text(json.dumps({"at": now_iso(), **(extra or {})}), encoding="utf-8")

    # -- run -------------------------------------------------------------------------------

    def run_job(self, job: Job) -> Path:
        job_dir = self.paths.job_dir(job.id)
        job_dir.mkdir(parents=True, exist_ok=True)
        self.queue.update(job.id, status=JobStatus.RUNNING, clear_error=True, bump_attempts=True)
        stage = "?"
        try:
            for stage in STAGES:
                # The scene stage is cheap and pure, so it always runs; it decides whether the
                # render must start over (settings or --preset changed since the last attempt).
                if stage != "scene" and self.is_done(job_dir, stage):
                    continue
                self.echo(f"  job {job.id}: {stage}")
                getattr(self, f"stage_{stage}")(job, job_dir)
                self.queue.update(job.id, last_stage=stage)
        except Exception as e:
            self.queue.update(job.id, status=JobStatus.FAILED, error=f"{stage}: {e}")
            raise StageError(f"job {job.id} failed in {stage}: {e}") from e
        outbox = self.outbox_dir(job)
        self.queue.update(job.id, status=JobStatus.DONE, outbox=str(outbox))
        return outbox

    # -- stages ----------------------------------------------------------------------------

    def stage_fetch(self, job: Job, job_dir: Path) -> None:
        spec = job.spec
        if spec.kind != "glb":
            raise StageError("the link road arrives in Phase 5b")
        src = Path(spec.source)
        if not src.is_file():
            raise StageError(f"GLB not found: {src}")
        d = job_dir / "fetch"
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, d / "model.glb")
        if spec.sidecar and Path(spec.sidecar).is_file():
            shutil.copy2(spec.sidecar, d / "model.renderbooth.json")
        self._mark_done(job_dir, "fetch", {"source": src.name})

    def stage_resolve(self, job: Job, job_dir: Path) -> None:
        gltf = read_gltf_json(job_dir / "fetch" / "model.glb")
        resolved = resolve_gltf(gltf, job.spec.overrides)
        resolved["gltf"] = summarize(gltf)
        d = job_dir / "resolve"
        d.mkdir(parents=True, exist_ok=True)
        (d / "resolved.json").write_text(json.dumps(resolved, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        for key in resolved["unmatchedOverrides"]:
            self.echo(f"  job {job.id}: warning: override for part {key!r} matches no node in the GLB")
        self._mark_done(job_dir, "resolve")

    def _resolved(self, job_dir: Path) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((job_dir / "resolve" / "resolved.json").read_text(encoding="utf-8"))
        return data

    def _blender_job(self, job_dir: Path) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((job_dir / "scene" / "job.json").read_text(encoding="utf-8"))
        return data

    def stage_scene(self, job: Job, job_dir: Path) -> None:
        bjob = build_blender_job(
            job.spec,
            self.presets,
            self.config,
            job_dir,
            job_dir / "fetch" / "model.glb",
            self._resolved(job_dir),
            self.run_preset,
        )
        h = spec_hash(bjob)
        d = job_dir / "scene"
        d.mkdir(parents=True, exist_ok=True)
        (d / "job.json").write_text(json.dumps(bjob, indent=2) + "\n", encoding="utf-8")
        hash_file = job_dir / "render" / ".spec_hash"
        if hash_file.exists() and hash_file.read_text(encoding="utf-8").strip() != h:
            self.echo(f"  job {job.id}: settings changed; rendering again")
            for stale in ("render", "post", "deliver"):
                shutil.rmtree(job_dir / stale, ignore_errors=True)
        (job_dir / "render").mkdir(parents=True, exist_ok=True)
        hash_file.write_text(h, encoding="utf-8")
        if bjob.get("turntable") and bjob["environment"]["background"] == "transparent":
            self.echo(f"  job {job.id}: note: {TURNTABLE_SWEEP_NOTE}")
        self._mark_done(job_dir, "scene", {"hash": h})

    def stage_render(self, job: Job, job_dir: Path) -> None:
        bjob = self._blender_job(job_dir)
        logs = job_dir / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        n = len(list(logs.glob("blender-*.log"))) + 1
        run_blender(
            self.config.blender_path,
            job_dir / "scene" / "job.json",
            logs / f"blender-{n}.log",
            scene_timeout=self.config.timeouts.scene_seconds,
            view_timeout=self.config.timeouts.view_seconds,
            caffeinate=self.config.caffeinate,
        )
        self._check_render(bjob, job_dir)
        info_path = job_dir / "render" / "blender_info.json"
        if info_path.exists():
            norm = json.loads(info_path.read_text(encoding="utf-8")).get("normalize") or {}
            if norm.get("upAxis") == "auto" and norm.get("upAxisUsed") == "+Y":
                self.echo(f"  job {job.id}: note: {AUTO_Y_UP_NOTE}")
        self._mark_done(job_dir, "render")

    @staticmethod
    def _check_render(bjob: dict[str, Any], job_dir: Path) -> None:
        render = job_dir / "render"
        w, h = bjob["render"]["width"], bjob["render"]["height"]
        for view in bjob["views"]:
            p = render / f"{view['id']}.png"
            if not p.exists():
                raise StageError(f"Blender did not write {p.name}")
            with Image.open(p) as im:
                if im.size != (w, h):
                    raise StageError(f"{p.name} is {im.size[0]}x{im.size[1]}, expected {w}x{h}")
        tt = bjob.get("turntable")
        if tt:
            frames = list((render / "turntable").glob("frame_*.png"))
            if len(frames) != tt["frames"]:
                raise StageError(f"expected {tt['frames']} turntable frames, found {len(frames)}")

    def stage_post(self, job: Job, job_dir: Path) -> None:
        bjob = self._blender_job(job_dir)
        resolved = self._resolved(job_dir)
        render = job_dir / "render"
        post = job_dir / "post"
        post.mkdir(parents=True, exist_ok=True)
        date = job.created.astimezone().strftime("%Y-%m-%d")
        views = [(v["label"], render / f"{v['id']}.png") for v in bjob["views"]]
        info_path = render / "blender_info.json"
        info: dict[str, Any] = json.loads(info_path.read_text(encoding="utf-8")) if info_path.exists() else {}
        sheet = contact_sheet(
            views,
            post / "contact_sheet.png",
            student=job.spec.student,
            date=date,
            legend=legend(resolved, info.get("materialCounts"), info.get("materialKeys")),
            title=Path(job.spec.source).name,
        )
        tt = bjob.get("turntable")
        if tt and not (post / "turntable.mp4").exists():
            encode_turntable(
                self.config.ffmpeg_path,
                render / "turntable",
                post / "turntable.mp4",
                fps=tt["fps"],
                expected_frames=tt["frames"],
                log_path=job_dir / "logs" / "ffmpeg.log",
                timeout=self.config.timeouts.ffmpeg_seconds,
            )
        write_provenance(
            post / "provenance.json",
            {
                "renderq": __version__,
                "job": job.id,
                "createdAt": job.created_at,
                "renderedAt": now_iso(),
                "source": Path(job.spec.source).name,
                "sidecar": Path(job.spec.sidecar).name if job.spec.sidecar else None,
                "spec": job.spec.model_dump(mode="json", exclude={"source", "sidecar"}),
                "runPreset": self.run_preset,
                "render": bjob["render"],
                "views": bjob["views"],
                "environment": bjob["environment"],
                "look": bjob["look"],
                "turntable": {k: v for k, v in tt.items() if k != "view"} if tt else None,
                "background": background_provenance(bjob),
                "depthOfField": dof_provenance(bjob, info),
                "presetsSha256": self.presets.files_sha256,
                "materialsSha256": resolved.get("materialsSha256"),
                "materials": {
                    "byColor": resolved["byColor"],
                    "parts": resolved["parts"],
                },
                "gltf": resolved.get("gltf"),
                "contactSheet": sheet.to_json(),
                "blender": info,
            },
        )
        self._mark_done(job_dir, "post")

    def outbox_dir(self, job: Job) -> Path:
        date = job.created.astimezone().strftime("%Y-%m-%d")
        return (
            self.paths.outbox / safe_name(job.spec.class_name) / safe_name(job.spec.student) / f"{date}-job{job.id:05d}"
        )

    def stage_deliver(self, job: Job, job_dir: Path) -> None:
        bjob = self._blender_job(job_dir)
        out = self.outbox_dir(job)
        out.mkdir(parents=True, exist_ok=True)
        for v in bjob["views"]:
            shutil.copy2(job_dir / "render" / f"{v['id']}.png", out / f"{v['id']}.png")
        for name in ("contact_sheet.png", "provenance.json", "turntable.mp4"):
            p = job_dir / "post" / name
            if p.exists():
                shutil.copy2(p, out / name)
        self._mark_done(job_dir, "deliver", {"outbox": str(out)})


def background_provenance(bjob: dict[str, Any]) -> dict[str, Any]:
    """Background mode for the stills and the turntable, and how the ground shadow was made."""
    env = bjob["environment"]
    mode = env.get("background", "sweep")
    tt = bjob.get("turntable")
    clear = mode in ("transparent", "white")
    shadow = "shadowCatcher" if clear and env.get("shadowCatcher") else "none"
    out: dict[str, Any] = {"mode": mode, "groundShadow": shadow if clear else None}
    if mode == "white":
        out["shadowOpacity"] = env.get("shadowOpacity", 1.0)
    out["turntable"] = tt.get("background", "sweep") if tt else None
    if tt and mode == "transparent":
        out["note"] = TURNTABLE_SWEEP_NOTE
    return out


def dof_provenance(bjob: dict[str, Any], info: dict[str, Any]) -> dict[str, Any] | None:
    """Depth of field for the stills (as Blender applied it, when blender_info has it)."""
    dof = bjob.get("dof")
    if not dof:
        return None
    out: dict[str, Any] = {
        "fStop": dof["fStop"],
        "focusPoint": dof["focusPoint"],
        "focus": "point" if dof["focusPoint"] is not None else "modelCenter",
        "turntable": "off" if bjob.get("turntable") else None,
    }
    applied = info.get("dof")
    if isinstance(applied, dict):
        out["focusDistances"] = applied.get("focusDistances")
    return out


def job_age_cutoff(days: int) -> datetime:
    from datetime import UTC, timedelta

    return datetime.now(UTC) - timedelta(days=days)
