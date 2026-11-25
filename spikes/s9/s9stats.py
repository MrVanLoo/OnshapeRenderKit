"""Pure statistics and the derived recommendations for spike S9 (no Blender, no I/O)."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Any

PIXELS_1080P = 1920 * 1080
TURNTABLE_BUDGET_MINUTES = 10.0
"""Proposal rule: one turntable should cost at most this much sustained GPU time."""
MARGIN = 1.10
"""Config values get 10% headroom over the measured sustained time, then round up."""


def summarize_sustained(times: list[float]) -> dict[str, Any]:
    """First, median, last-5 average, and slowdown % of back-to-back renders.

    The slowdown compares the last 5 renders with the fastest run of 5 in a row (best5Avg), not
    with the first render: the quick run showed the loop's first few renders about twice as slow
    as the rest while the GPU warmed up, which would hide any thermal slowdown.
    """
    if not times:
        return {"count": 0}
    k = min(5, len(times))
    last5 = sum(times[-k:]) / k
    best5 = min(sum(times[i : i + k]) / k for i in range(len(times) - k + 1))
    return {
        "count": len(times),
        "first": round(times[0], 3),
        "best5Avg": round(best5, 3),
        "median": round(statistics.median(times), 3),
        "min": round(min(times), 3),
        "max": round(max(times), 3),
        "last5Avg": round(last5, 3),
        "slowdownPct": round((last5 - best5) / best5 * 100.0, 1) if best5 > 0 else 0.0,
    }


def minute_bins(renders: list[dict[str, float]]) -> list[dict[str, Any]]:
    """Average render time per minute of the sustained run, by each render's start offset."""
    bins: dict[int, list[float]] = {}
    for r in renders:
        bins.setdefault(int(r["at"] // 60), []).append(float(r["seconds"]))
    return [
        {"minute": m + 1, "renders": len(v), "avgSeconds": round(sum(v) / len(v), 3)} for m, v in sorted(bins.items())
    ]


def summarize_frames(frame_secs: list[float]) -> dict[str, Any]:
    """Turntable frames: the first (scene sync, BVH build) against the warm ones after it."""
    if not frame_secs:
        return {"count": 0}
    warm = frame_secs[1:] or frame_secs
    return {
        "count": len(frame_secs),
        "first": round(frame_secs[0], 3),
        "warmMedian": round(statistics.median(warm), 3),
        "warmMean": round(sum(warm) / len(warm), 3),
        "firstOverWarm": round(frame_secs[0] / statistics.median(warm), 2) if statistics.median(warm) > 0 else None,
    }


def scale(seconds: float, from_px: int, from_samples: int, to_px: int, to_samples: int) -> float:
    """Linear in pixels times samples, the same model renderq.estimate uses."""
    return seconds * (to_px / from_px) * (to_samples / from_samples)


def config_value(seconds: float) -> float:
    """Measured seconds plus MARGIN, rounded up: to 5 s from 10 s, else to 1 s."""
    v = round(seconds * MARGIN, 6)  # 50 * 1.1 is 55.000000000000007 in floats
    step = 5.0 if v >= 10.0 else 1.0
    return float(math.ceil(v / step) * step)


@dataclass(frozen=True)
class TurntableOption:
    frames: int
    width: int
    height: int
    samples: int


TURNTABLE_OPTIONS: tuple[TurntableOption, ...] = (
    TurntableOption(96, 1280, 720, 64),
    TurntableOption(96, 1280, 720, 32),
    TurntableOption(72, 1280, 720, 32),
    TurntableOption(96, 960, 540, 32),
    TurntableOption(72, 960, 540, 32),
)
"""Most preferred first: keep the 4-second loop and 720p, then fewer samples, then fewer frames,
then fewer pixels."""


def turntable_options(
    frame_seconds: float, measured: TurntableOption, budget_minutes: float = TURNTABLE_BUDGET_MINUTES
) -> tuple[list[dict[str, Any]], int]:
    """Estimated minutes per turntable for each option, and the index of the first within budget
    (the last option if none fits)."""
    rows: list[dict[str, Any]] = []
    pick = -1
    for i, opt in enumerate(TURNTABLE_OPTIONS):
        per = scale(
            frame_seconds, measured.width * measured.height, measured.samples, opt.width * opt.height, opt.samples
        )
        minutes = per * opt.frames / 60.0
        fits = minutes <= budget_minutes
        if fits and pick < 0:
            pick = i
        rows.append(
            {
                "frames": opt.frames,
                "width": opt.width,
                "height": opt.height,
                "samples": opt.samples,
                "frameSeconds": round(per, 2),
                "minutes": round(minutes, 1),
                "fitsBudget": fits,
            }
        )
    return rows, (pick if pick >= 0 else len(TURNTABLE_OPTIONS) - 1)


def recommend(results: dict[str, Any], qualities: dict[str, int], turntable_preset: TurntableOption) -> dict[str, Any]:
    """The [estimate] values and the turntable proposal, from a results JSON (see run_s9.py).

    Every per-render figure is scaled to its target size and samples, and multiplied by the
    thermal factor (sustained last-5 average over the best 5 in a row), because the plan asks for
    the sustained number, not the first render.
    """
    steps = results["steps"]
    sustained = steps.get("sustained", {}).get("summary", {})
    thermal = 1.0
    if sustained.get("count", 0) >= 2 and sustained["best5Avg"] > 0:
        thermal = max(1.0, sustained["last5Avg"] / sustained["best5Avg"])
    out: dict[str, Any] = {"thermalFactor": round(thermal, 3), "viewSeconds1080p": {}, "basis": {}}

    def at_1080p(step: dict[str, Any], samples: int) -> float:
        r = step["render"]
        return scale(step["renderSeconds"], r["width"] * r["height"], r["samples"], PIXELS_1080P, samples)

    good_samples = qualities["good"]
    if sustained.get("count", 0):
        r = steps["sustained"]["render"]
        steady = scale(sustained["last5Avg"], r["width"] * r["height"], r["samples"], PIXELS_1080P, good_samples)
        out["viewSeconds1080p"]["good"] = round(steady, 2)
        out["basis"]["good"] = "sustained last-5 average"
    elif "hero" in steps:
        out["viewSeconds1080p"]["good"] = round(at_1080p(steps["hero"], good_samples) * thermal, 2)
        out["basis"]["good"] = "single hero render (no sustained run)"
    for q, samples in qualities.items():
        key = f"quality_{q}"
        if q == "good" and "good" in out["viewSeconds1080p"]:
            continue
        if key in steps:
            out["viewSeconds1080p"][q] = round(at_1080p(steps[key], samples) * thermal, 2)
            out["basis"][q] = "single render x thermal factor"
        elif "good" in out["viewSeconds1080p"]:
            out["viewSeconds1080p"][q] = round(out["viewSeconds1080p"]["good"] * samples / good_samples, 2)
            out["basis"][q] = "good scaled by samples"

    tt = steps.get("turntable")
    if tt and tt.get("summary", {}).get("count"):
        r = tt["render"]
        measured = TurntableOption(tt["frames"], r["width"], r["height"], r["samples"])
        warm = tt["summary"]["warmMedian"] * thermal
        frame = scale(
            warm,
            measured.width * measured.height,
            measured.samples,
            turntable_preset.width * turntable_preset.height,
            turntable_preset.samples,
        )
        out["turntableFrameSeconds"] = round(frame, 2)
        rows, pick = turntable_options(frame, turntable_preset)
        out["turntableOptions"] = rows
        out["turntableProposal"] = rows[pick]
    hero = steps.get("hero")
    if hero:
        out["sceneSeconds"] = round(hero["sceneSeconds"], 2)

    proposed: dict[str, Any] = {
        "view_seconds_1080p": {q: config_value(v) for q, v in out["viewSeconds1080p"].items()},
    }
    if "turntableFrameSeconds" in out:
        proposed["turntable_frame_seconds"] = config_value(out["turntableFrameSeconds"])
    if "sceneSeconds" in out:
        proposed["scene_seconds"] = config_value(out["sceneSeconds"])
    out["proposedConfig"] = proposed
    return out
