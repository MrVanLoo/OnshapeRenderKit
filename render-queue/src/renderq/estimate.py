"""Render-time estimate before a run, from the [estimate] seconds in config.toml (spike S9)."""

from __future__ import annotations

from dataclasses import dataclass, field

from renderq.config import EstimateConfig
from renderq.models import JobSpec
from renderq.presets import Presets
from renderq.scene import render_plan

PIXELS_1080P = 1920 * 1080


@dataclass
class JobEstimate:
    job_id: int | None
    views: int
    view_seconds: float
    turntable_frames: int
    turntable_seconds: float
    scene_seconds: float

    @property
    def total(self) -> float:
        return self.scene_seconds + self.view_seconds + self.turntable_seconds


@dataclass
class RunEstimate:
    jobs: list[JobEstimate] = field(default_factory=list)

    @property
    def total(self) -> float:
        return sum(j.total for j in self.jobs)

    @property
    def has_turntable(self) -> bool:
        return any(j.turntable_frames for j in self.jobs)


def _per_view(cfg: EstimateConfig, presets: Presets, samples: int, w: int, h: int) -> float:
    """Scale the configured 1080p seconds for the quality whose sample count is closest."""
    ref_id = min(presets.quality, key=lambda q: abs(presets.quality[q].samples - samples))
    ref_samples = presets.quality[ref_id].samples
    base = cfg.view_seconds_1080p.get(ref_id, 60.0)
    return base * (samples / ref_samples) * (w * h / PIXELS_1080P)


def estimate_job(
    spec: JobSpec, presets: Presets, cfg: EstimateConfig, job_id: int | None = None, run_preset: str | None = None
) -> JobEstimate:
    # The same plan the scene stage hands Blender, so --preset ci and tiny are priced as rendered.
    plan = render_plan(spec, presets, run_preset)
    per = _per_view(cfg, presets, plan.samples, plan.width, plan.height)
    frames = 0
    tt_secs = 0.0
    if plan.turntable is not None:
        ref = presets.turntable
        assert ref.turntable is not None
        frames = int(plan.turntable["frames"])
        pixels = plan.turntable["width"] * plan.turntable["height"] / (ref.width * ref.height)
        samples = plan.turntable["samples"] / ref.turntable.samples
        tt_secs = frames * cfg.turntable_frame_seconds * pixels * samples
    n = len(plan.view_ids)
    return JobEstimate(job_id, n, per * n, frames, tt_secs, cfg.scene_seconds)


def fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def needs_confirm(run: RunEstimate, cfg: EstimateConfig) -> bool:
    """Ask before a batch that includes turntables or runs longer than the configured minutes."""
    return run.has_turntable or run.total > cfg.confirm_over_minutes * 60
