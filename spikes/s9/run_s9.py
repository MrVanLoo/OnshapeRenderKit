"""Spike S9 harness: how does Blender 5.2 LTS perform on the M5? (docs/plan.md, Phase 0 spikes)

    uv run --project render-queue python spikes/s9/run_s9.py [--quick] [--glb RK-05.glb] [--write-docs]

Drives Blender through the queue's own code path: renderq.scene.build_blender_job writes the
job.json, renderq.blender.run_blender runs render-queue/blender/render_job.py, and the materials
come from renderq.shading.resolve_gltf. Two optional job keys that only this spike sets turn on
the per-part join ("joinPerPart") and the back-to-back loop ("sustain").

Steps, in order (the machine warms up as it goes, so the sustained run comes last, after a
cooldown): hero (import, join, scene build, and a Good hero), quality_draft, quality_final,
turntable (10 frames), lights_baseline and lights (20 small Light parts, studio_night), sustained.

Results go to <RENDERKIT_HOME>/spikes/s9-results-<mode>-<time>.json; --write-docs also writes
docs/spikes/S9.md. Renders are deleted unless --keep-renders. Makes no Onshape API calls.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import robotgen  # noqa: E402
import s9report  # noqa: E402
import s9stats  # noqa: E402

from renderq.blender import blender_version, run_blender  # noqa: E402
from renderq.config import REPO_ROOT, Config, Paths, load_config  # noqa: E402
from renderq.glb import read_gltf_json  # noqa: E402
from renderq.models import JobSpec, MaterialOverride  # noqa: E402
from renderq.presets import Presets, load_presets  # noqa: E402
from renderq.scene import build_blender_job  # noqa: E402
from renderq.shading import resolve_gltf  # noqa: E402

ALL_STEPS = ("hero", "quality_draft", "quality_final", "turntable", "lights_baseline", "lights", "sustained")
DOC_PATH = REPO_ROOT / "docs" / "spikes" / "S9.md"


def log(msg: str) -> None:
    print(f"[s9 {datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# -- machine info ----------------------------------------------------------------------------


def _cmd(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def machine_info() -> dict[str, Any]:
    if sys.platform != "darwin":
        return {"model": _cmd(["uname", "-a"])}
    mem = _cmd(["sysctl", "-n", "hw.memsize"])
    batt = _cmd(["pmset", "-g", "batt"])
    lpm = re.search(r"lowpowermode\s+(\d)", _cmd(["pmset", "-g"]))
    return {
        "model": _cmd(["sysctl", "-n", "hw.model"]),
        "chip": _cmd(["sysctl", "-n", "machdep.cpu.brand_string"]),
        "memoryGB": round(int(mem) / 2**30) if mem.isdigit() else None,
        "macos": _cmd(["sw_vers", "-productVersion"]),
        "power": "AC" if "AC Power" in batt else ("battery" if "Battery Power" in batt else "unknown"),
        "lowPowerMode": ("on" if lpm.group(1) == "1" else "off") if lpm else "unknown",
    }


def thermal_state() -> list[str]:
    if sys.platform != "darwin":
        return []
    out = _cmd(["pmset", "-g", "therm"])
    return [line.strip() for line in out.splitlines() if line.strip()]


# -- model -----------------------------------------------------------------------------------


def gltf_stats(gltf: dict[str, Any]) -> dict[str, Any]:
    accessors = gltf.get("accessors", [])
    tris = 0
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            if "indices" in prim:
                tris += int(accessors[prim["indices"]]["count"]) // 3
            else:
                tris += int(accessors[prim["attributes"]["POSITION"]]["count"]) // 3
    return {"meshes": len(gltf.get("meshes", [])), "nodes": len(gltf.get("nodes", [])), "triangles": tris}


def part_nodes(gltf: dict[str, Any]) -> dict[int, list[int]]:
    """Part node index to its mesh node indices: the parent of a mesh node when that parent has no
    mesh of its own and isn't a scene root, else the mesh node itself."""
    nodes = gltf.get("nodes", [])
    roots = {n for s in gltf.get("scenes", []) for n in s.get("nodes", [])}
    parent: dict[int, int] = {}
    for i, node in enumerate(nodes):
        for c in node.get("children", []):
            parent[c] = i
    parts: dict[int, list[int]] = {}
    for i, node in enumerate(nodes):
        if "mesh" not in node:
            continue
        p = parent.get(i)
        key = p if p is not None and "mesh" not in nodes[p] and p not in roots else i
        parts.setdefault(key, []).append(i)
    return parts


def pick_small_parts(gltf: dict[str, Any], n: int) -> list[str]:
    """Names of the n parts with the smallest local bounding boxes (unique names only)."""
    nodes, meshes, accessors = gltf.get("nodes", []), gltf.get("meshes", []), gltf.get("accessors", [])
    sized: list[tuple[float, str]] = []
    seen: set[str] = set()
    names = [str(nd.get("name", "")) for nd in nodes]
    dupes = {x for x in names if names.count(x) > 1}
    for part, mesh_nodes in part_nodes(gltf).items():
        name = names[part]
        if not name or name in dupes or name in seen:
            continue
        lo, hi = [float("inf")] * 3, [float("-inf")] * 3
        for mn in mesh_nodes:
            for prim in meshes[nodes[mn]["mesh"]].get("primitives", []):
                acc = accessors[prim["attributes"]["POSITION"]]
                if "min" in acc and "max" in acc:
                    lo = [min(a, b) for a, b in zip(lo, acc["min"], strict=True)]
                    hi = [max(a, b) for a, b in zip(hi, acc["max"], strict=True)]
        if lo[0] == float("inf"):
            continue
        diag = sum((h - lo_) ** 2 for lo_, h in zip(lo, hi, strict=True)) ** 0.5
        sized.append((diag, name))
        seen.add(name)
    sized.sort()
    return [name for _, name in sized[:n]]


def light_overrides(names: list[str]) -> dict[str, MaterialOverride]:
    tints = sorted({k.split(".")[1] for k in robotgen.LIGHT_KEYS})
    return {
        nm: MaterialOverride(family="light", tint=tints[i % len(tints)], level="high") for i, nm in enumerate(names)
    }


# -- profiles --------------------------------------------------------------------------------


def profile(args: argparse.Namespace, presets: Presets) -> dict[str, Any]:
    tt = presets.turntable
    assert tt.turntable is not None
    slide = presets.output("slide_16x9")
    q = {k: v.samples for k, v in presets.quality.items()}
    if args.quick:
        return {
            "hero": (480, 270),
            "qualities": {k: max(2, v // 16) for k, v in q.items()},
            "turntable": {"width": 320, "height": 180, "samples": max(2, tt.turntable.samples // 8), "frames": 4},
            "lightParts": 10,
            "minutes": args.minutes if args.minutes is not None else 1.0,
            "cooldown": args.cooldown if args.cooldown is not None else 0.0,
        }
    return {
        "hero": (slide.width, slide.height),
        "qualities": q,
        "turntable": {"width": tt.width, "height": tt.height, "samples": tt.turntable.samples, "frames": 10},
        "lightParts": 20,
        "minutes": args.minutes if args.minutes is not None else 20.0,
        "cooldown": args.cooldown if args.cooldown is not None else 180.0,
    }


# -- running one Blender job -----------------------------------------------------------------


class Runner:
    def __init__(self, config: Config, presets: Presets, glb: Path, work: Path) -> None:
        self.config, self.presets, self.glb, self.work = config, presets, glb, work
        self.gltf = read_gltf_json(glb)

    def run(
        self,
        name: str,
        *,
        width: int,
        height: int,
        samples: int,
        environment: str | None = None,
        overrides: dict[str, MaterialOverride] | None = None,
        turntable_frames: int | None = None,
        sustain_seconds: float | None = None,
    ) -> dict[str, Any]:
        job_dir = self.work / name
        job_dir.mkdir(parents=True, exist_ok=True)
        env = environment or self.presets.default_environment
        spec = JobSpec(
            source=str(self.glb),
            student="S9 spike",
            class_name="spikes",
            views=[] if turntable_frames else ["hero"],
            environment=env,
            output="slide_16x9",
            quality="good",
            turntable=bool(turntable_frames),
            overrides=overrides or {},
            width=width,
            height=height,
            samples=samples,
            turntable_frames=turntable_frames,
        )
        resolved = resolve_gltf(self.gltf, spec.overrides)
        bjob = build_blender_job(spec, self.presets, self.config, job_dir, self.glb, resolved)
        bjob["joinPerPart"] = True
        if sustain_seconds:
            bjob["sustain"] = {"seconds": sustain_seconds}
        job_json = job_dir / "job.json"
        job_json.write_text(json.dumps(bjob, indent=2), encoding="utf-8")
        log(
            f"{name}: {width}x{height}, {samples} samples, env {env}"
            + (f", {turntable_frames} frames" if turntable_frames else "")
        )
        res = run_blender(
            self.config.blender_path,
            job_json,
            job_dir / "blender.log",
            scene_timeout=self.config.timeouts.scene_seconds,
            view_timeout=self.config.timeouts.view_seconds,
            caffeinate=self.config.caffeinate,
        )
        info: dict[str, Any] = json.loads((job_dir / "render" / "blender_info.json").read_text(encoding="utf-8"))
        render_secs = sum(info["views"].values())
        frames = (info.get("turntable") or {}).get("frameSeconds", [])
        sustain = info.get("sustain") or {}
        sustain_total = sum(r["seconds"] for r in sustain.get("renders", []))
        out: dict[str, Any] = {
            "render": {"width": width, "height": height, "samples": samples, "denoise": True},
            "environment": env,
            "wallSeconds": round(res.seconds, 2),
            "renderSeconds": round(render_secs, 3) if info["views"] else None,
            "sceneReadySeconds": info.get("sceneSeconds"),
            "sceneSeconds": round(res.seconds - render_secs - sum(frames) - sustain_total, 2),
            "sceneTimings": info.get("sceneTimings", {}),
            "meshesBefore": info.get("normalize", {}).get("meshes"),
            "meshesAfterJoin": info.get("meshesAfterJoin"),
            "joinedParts": info.get("joinedParts"),
            "device": info.get("device", {}),
            "blender": info.get("blender"),
            "peakRssMB": info.get("peakRssMB"),
            "materialCounts": info.get("materialCounts", {}),
        }
        if frames:
            out["frameSeconds"] = frames
        if sustain:
            out["sustainRaw"] = sustain
        if out["renderSeconds"] is not None:
            log(f"{name}: render {out['renderSeconds']:.2f} s, Blender wall {res.seconds:.1f} s")
        return out


# -- main ------------------------------------------------------------------------------------


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--quick", action="store_true", help="tiny sizes, few samples, 1-minute sustained: a smoke test")
    p.add_argument("--glb", type=Path, help="measure this GLB (for example RK-05) instead of the synthetic robot")
    p.add_argument("--parts", type=int, help="synthetic robot parts (default 350; quick 60)")
    p.add_argument("--triangles", type=int, help="synthetic robot triangles (default 1,000,000; quick 60,000)")
    p.add_argument("--model-lights", type=int, default=3, help="Light parts built into the synthetic robot")
    p.add_argument("--minutes", type=float, help="sustained run length (default 20; quick 1)")
    p.add_argument("--cooldown", type=float, help="seconds to idle before the sustained run (default 180; quick 0)")
    p.add_argument("--steps", default=",".join(ALL_STEPS), help=f"comma-separated subset of {','.join(ALL_STEPS)}")
    p.add_argument("--blender", help="Blender binary (default: config.toml, else the pinned 5.2 LTS install)")
    p.add_argument("--out", type=Path, help="results folder (default <RENDERKIT_HOME>/spikes)")
    p.add_argument("--keep-renders", action="store_true", help="keep the work folder with PNGs and logs")
    p.add_argument("--write-docs", action="store_true", help=f"write {DOC_PATH.relative_to(REPO_ROOT)}")
    p.add_argument(
        "--report-only", type=Path, metavar="RESULTS_JSON", help="rebuild recommendations and docs from a results JSON"
    )
    return p.parse_args(argv)


def finish(results: dict[str, Any], presets: Presets, write_docs: bool) -> None:
    tt = presets.turntable
    assert tt.turntable is not None
    preset = s9stats.TurntableOption(tt.turntable.frames, tt.width, tt.height, tt.turntable.samples)
    qualities = {k: v.samples for k, v in presets.quality.items()}
    steps = results["steps"]
    if "sustained" in steps:  # recomputed so --report-only picks up changes to the stats
        renders = steps["sustained"].get("renders", [])
        steps["sustained"]["summary"] = s9stats.summarize_sustained([r["seconds"] for r in renders])
        steps["sustained"]["minuteBins"] = s9stats.minute_bins(renders)
    if "turntable" in steps:
        steps["turntable"]["summary"] = s9stats.summarize_frames(steps["turntable"].get("frameSeconds", []))
    results["recommendations"] = s9stats.recommend(results, qualities, preset)
    results["turntableBudgetMinutes"] = s9stats.TURNTABLE_BUDGET_MINUTES
    if write_docs:
        DOC_PATH.write_text(s9report.render_markdown(results), encoding="utf-8")
        log(f"wrote {DOC_PATH}")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    paths = Paths()
    config = load_config(paths, write_default=False)
    if args.blender:
        config = config.model_copy(update={"blender_path": args.blender})
    presets = load_presets(Path(config.shared_dir))
    out_dir = args.out or (paths.root / "spikes")
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.report_only:
        results = json.loads(args.report_only.read_text(encoding="utf-8"))
        finish(results, presets, args.write_docs)
        args.report_only.write_text(json.dumps(results, indent=2), encoding="utf-8")
        log(f"updated {args.report_only}")
        return 0

    steps = [s.strip() for s in args.steps.split(",") if s.strip()]
    unknown = set(steps) - set(ALL_STEPS)
    if unknown:
        raise SystemExit(f"unknown steps: {', '.join(sorted(unknown))}")
    version = blender_version(config.blender_path)
    if version is None:
        raise SystemExit(f"Blender not found at {config.blender_path}; set --blender or install Blender 5.2 LTS")
    mode = "quick" if args.quick else "full"
    prof = profile(args, presets)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    warnings: list[str] = []
    if not version.startswith(config.blender_version):
        warnings.append(f"Blender {version} is not the pinned {config.blender_version} LTS")

    if args.glb:
        glb = args.glb.resolve()
        gltf = read_gltf_json(glb)
        model: dict[str, Any] = {"name": glb.name, "synthetic": False, "bytes": glb.stat().st_size, **gltf_stats(gltf)}
        model["parts"] = len(part_nodes(gltf))
        model["lightParts"] = None
    else:
        parts = args.parts or (60 if args.quick else 350)
        tris = args.triangles or (60_000 if args.quick else 1_000_000)
        log(f"generating the synthetic robot: {parts} parts, ~{tris:,} triangles")
        glb, st = robotgen.cached_robot(paths.root / "cache" / "s9", parts, tris, args.model_lights)
        model = {
            "name": glb.name,
            "synthetic": True,
            "parts": st.parts,
            "meshes": st.meshes,
            "triangles": st.triangles,
            "vertices": st.vertices,
            "bytes": st.bytes,
            "lightParts": st.light_parts,
            "kinds": st.kinds,
        }
    log(f"model {model['name']}: {model['parts']} parts, {model['meshes']} meshes, {model['triangles']:,} triangles")

    work = out_dir / f"s9-work-{mode}-{stamp}"
    runner = Runner(config, presets, glb, work)
    results = {
        "schemaVersion": 1,
        "spike": "S9",
        "mode": mode,
        "startedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "machine": machine_info(),
        "blender": {"path": config.blender_path, "version": version},
        "model": model,
        "profile": prof,
        "steps": {},
        "warnings": warnings,
        "resultsFile": f"s9-results-{mode}-{stamp}.json",
    }
    results_path = out_dir / results["resultsFile"]
    w, h = prof["hero"]
    qs = prof["qualities"]
    t_start = time.monotonic()

    def save() -> None:
        results_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    try:
        for step in steps:
            if step == "hero":
                r = runner.run("hero", width=w, height=h, samples=qs["good"])
                results["blender"]["device"] = r["device"].get("device")
                results["blender"]["gpus"] = r["device"].get("gpus")
                if sys.platform == "darwin" and r["device"].get("device") != "METAL":
                    warnings.append(f"rendered on {r['device'].get('device')}, not Metal")
            elif step.startswith("quality_"):
                q = step.split("_", 1)[1]
                r = runner.run(step, width=w, height=h, samples=qs[q])
            elif step == "turntable":
                t = prof["turntable"]
                r = runner.run(
                    "turntable",
                    width=t["width"],
                    height=t["height"],
                    samples=t["samples"],
                    turntable_frames=t["frames"],
                )
                r["frames"] = t["frames"]
                r["summary"] = s9stats.summarize_frames(r["frameSeconds"])
                log(f"turntable: first {r['summary']['first']:.2f} s, warm median {r['summary']['warmMedian']:.2f} s")
            elif step == "lights_baseline":
                r = runner.run(step, width=w, height=h, samples=qs["good"], environment="studio_night")
            elif step == "lights":
                names = pick_small_parts(runner.gltf, prof["lightParts"])
                r = runner.run(
                    step,
                    width=w,
                    height=h,
                    samples=qs["good"],
                    environment="studio_night",
                    overrides=light_overrides(names),
                )
                r["lightParts"] = len(names)
                r["lightPartNames"] = names
                base = results["steps"].get("lights_baseline")
                if base and base.get("renderSeconds"):
                    r["vsBaselinePct"] = round((r["renderSeconds"] / base["renderSeconds"] - 1) * 100, 1)
            elif step == "sustained":
                if prof["cooldown"] > 0:
                    log(f"cooling down for {prof['cooldown']:.0f} s before the sustained run")
                    time.sleep(prof["cooldown"])
                before = thermal_state()
                r = runner.run(step, width=w, height=h, samples=qs["good"], sustain_seconds=prof["minutes"] * 60)
                raw = r.pop("sustainRaw", {"renders": []})
                times = [x["seconds"] for x in raw["renders"]]
                r.update(
                    minutes=prof["minutes"],
                    cooldownSeconds=prof["cooldown"],
                    coldSeconds=r["renderSeconds"],
                    renders=raw["renders"],
                    summary=s9stats.summarize_sustained(times),
                    minuteBins=s9stats.minute_bins(raw["renders"]),
                    thermalBefore=before,
                    thermalAfter=thermal_state(),
                )
                s = r["summary"]
                if s["count"]:
                    log(
                        f"sustained: {s['count']} renders, first {s['first']:.2f} s, median {s['median']:.2f} s, "
                        f"last-5 {s['last5Avg']:.2f} s, slowdown {s['slowdownPct']:+.1f} %"
                    )
            results["steps"][step] = r
            save()
    finally:
        results["finishedAt"] = datetime.now().astimezone().isoformat(timespec="seconds")
        results["harnessSeconds"] = round(time.monotonic() - t_start, 1)
        save()
        if not args.keep_renders:
            shutil.rmtree(work, ignore_errors=True)

    finish(results, presets, args.write_docs)
    save()
    rec = results["recommendations"]
    log(f"done in {results['harnessSeconds'] / 60:.1f} min; results: {results_path}")
    log(f"proposed [estimate]: {json.dumps(rec['proposedConfig'])}")
    if "turntableProposal" in rec:
        log(f"proposed turntable: {json.dumps(rec['turntableProposal'])}")
    for warning in warnings:
        log(f"warning: {warning}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
