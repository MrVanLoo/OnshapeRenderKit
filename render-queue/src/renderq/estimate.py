"""Render-time estimate before a run. The per-view and per-frame seconds are placeholders until S9."""

from __future__ import annotations

from dataclasses import dataclass, field

from renderq.config import EstimateConfig
from renderq.models import JobSpec
from renderq.presets import Presets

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
    if run_preset == "ci":
        ci = presets.ci
        assert ci.ci is not None
        per = _per_view(cfg, presets, ci.ci.samples, ci.width, ci.height)
        n = len(ci.ci.views)
        return JobEstimate(job_id, n, per * n, 0, 0.0, cfg.scene_seconds)
    out = presets.output(spec.output)
    samples = spec.samples or presets.quality_samples(spec.quality)
    per = _per_view(cfg, presets, samples, spec.width or out.width, spec.height or out.height)
    frames = 0
    tt_secs = 0.0
    if spec.turntable:
        tt = presets.turntable
        assert tt.turntable is not None
        frames = spec.turntable_frames or tt.turntable.frames
        scale = (spec.width or tt.width) * (spec.height or tt.height) / (tt.width * tt.height)
        tt_secs = frames * cfg.turntable_frame_seconds * scale
    n = len(spec.views)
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
