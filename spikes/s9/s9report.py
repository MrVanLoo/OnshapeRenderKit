"""Render docs/spikes/S9.md from a results JSON written by run_s9.py. Pure: dict in, str out."""

from __future__ import annotations

import json
from typing import Any


def _fmt(v: Any, unit: str = "") -> str:
    if v is None or v == "":
        return "n/a"
    if isinstance(v, float):
        s = f"{v:.2f}" if abs(v) < 100 else f"{v:.0f}"
    else:
        s = str(v)
    return s + unit


def _table(header: list[str], rows: list[Any]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    out += ["| " + " | ".join(_fmt(c) for c in row) + " |" for row in rows]
    return out


def _size(step: dict[str, Any]) -> str:
    r = step["render"]
    dn = ", denoise" if r.get("denoise") else ""
    return f"{r['width']}×{r['height']}, {r['samples']} samples{dn}"


def render_markdown(results: dict[str, Any]) -> str:
    steps: dict[str, Any] = results.get("steps", {})
    machine: dict[str, Any] = results.get("machine", {})
    blender: dict[str, Any] = results.get("blender", {})
    model: dict[str, Any] = results.get("model", {})
    rec: dict[str, Any] = results.get("recommendations", {})
    quick = results.get("mode") == "quick"
    L: list[str] = []
    add = L.append

    add("# S9: How does Blender perform on the M5?")
    add("")
    if quick:
        add(
            "Status: **harness built; the numbers below come from a `--quick` smoke run (tiny sizes, few "
            "samples, 1-minute sustained) and do not count.** Rerun the full measurement with the machine "
            "otherwise idle, then again on RK-05 once it exists."
        )
    elif model.get("synthetic"):
        add(
            "Status: **measured on the synthetic stand-in model.** Rerun on RK-05 (the 300+ part FTC robot) "
            "once it exists, with `--glb`, and compare."
        )
    else:
        add(f"Status: **measured on `{model.get('name', '?')}`.**")
    add("")
    add(
        "Question (from `docs/plan.md`, Phase 0 spikes): import RK-05, join meshes per part, render 1080p at "
        "256 samples with denoising, time 10 turntable frames at the default turntable settings, time one "
        "view with 20 small Light parts, and render hero views back to back for 20 minutes to measure "
        "sustained speed once the fanless MacBook Air heats up."
    )
    add("")
    add(
        "Decides: queue timing targets (the `[estimate]` section of `config.toml`, using the sustained number "
        "and not the first render) and the final `turntable` entry in `shared/presets/outputs.json`. "
        "Look parity moved to Phase 4."
    )
    add("")
    add(
        "Harness: [`spikes/s9/`](../../spikes/s9/README.md). Raw results: "
        f"`{results.get('resultsFile', 's9-results-*.json')}` under `~/Library/Application Support/RenderKit/spikes/`."
    )
    add("")
    add("```bash")
    add("uv run --project render-queue python spikes/s9/run_s9.py --write-docs            # full run")
    add("uv run --project render-queue python spikes/s9/run_s9.py --glb RK-05.glb --write-docs")
    add("```")
    add("")

    add("## Test machine")
    add("")
    rows = [
        ["Model", machine.get("model")],
        ["Chip", machine.get("chip")],
        ["Memory", _fmt(machine.get("memoryGB"), " GB")],
        ["macOS", machine.get("macos")],
        ["Power", machine.get("power")],
        ["Low Power Mode", machine.get("lowPowerMode")],
        ["Blender", f"{blender.get('version', '?')} ({blender.get('path', '?')})"],
        ["Cycles device", f"{blender.get('device', '?')}: {', '.join(blender.get('gpus') or []) or 'none'}"],
        ["Run", f"{results.get('startedAt', '?')} to {results.get('finishedAt', '?')} ({results.get('mode')})"],
    ]
    L += _table(["Field", "Value"], rows)
    add("")

    add("## Model")
    add("")
    synth = "synthetic FTC-robot stand-in (`spikes/s9/robotgen.py`)" if model.get("synthetic") else "supplied GLB"
    rows = [
        ["Source", f"{model.get('name', '?')}, {synth}"],
        ["Parts", model.get("parts")],
        ["Meshes (per-face)", model.get("meshes")],
        ["Triangles", model.get("triangles")],
        ["GLB size", _fmt((model.get("bytes") or 0) / 1e6, " MB")],
        ["Light parts in the model", model.get("lightParts")],
    ]
    L += _table(["Field", "Value"], rows)
    add("")

    hero = steps.get("hero")
    if hero:
        add("## 1. Import, join per part, and scene build")
        add("")
        t = hero.get("sceneTimings", {})
        rows = [
            ["GLB import + normalize", _fmt(t.get("import"), " s")],
            ["Join per part", _fmt(t.get("join"), " s")],
            ["Materials", _fmt(t.get("materials"), " s")],
            ["Backdrop, world, look, Cycles setup", _fmt(t.get("build"), " s")],
            ["Scene ready (inside Blender)", _fmt(hero.get("sceneReadySeconds"), " s")],
            ["Blender process wall time minus renders", _fmt(hero.get("sceneSeconds"), " s")],
            ["Meshes before / after join", f"{hero.get('meshesBefore', 'n/a')} / {hero.get('meshesAfterJoin', 'n/a')}"],
            ["Parts joined", hero.get("joinedParts")],
        ]
        L += _table(["Stage", "Time"], rows)
        add("")
        add(
            "The join rule is provisional (a part is a non-mesh node whose children are its per-face meshes) "
            "until spike S1 writes `shared/glb/GLB.md`."
        )
        add("")
        add("## 2. Hero at Good quality")
        add("")
        L += _table(
            ["Render", "Settings", "Render time", "Blender wall time"],
            [
                [
                    "Hero, first render in a fresh Blender",
                    _size(hero),
                    _fmt(hero.get("renderSeconds"), " s"),
                    _fmt(hero.get("wallSeconds"), " s"),
                ]
            ],
        )
        add("")
    q_rows = []
    for q in ("draft", "good", "final"):
        s = steps.get(f"quality_{q}") or (steps.get("hero") if q == "good" else None)
        if s:
            q_rows.append([q, _size(s), _fmt(s.get("renderSeconds"), " s")])
    if len(q_rows) > 1:
        add("Each quality level, hero view, first render in a fresh Blender:")
        add("")
        L += _table(["Quality", "Settings", "Render time"], q_rows)
        add("")

    tt = steps.get("turntable")
    if tt:
        add("## 3. Turntable frames")
        add("")
        s = tt.get("summary", {})
        add(f"{tt.get('frames')} frames at {_size(tt)}, persistent data on, hero view.")
        add("")
        L += _table(
            ["First frame", "Warm median", "Warm mean", "First / warm"],
            [
                [
                    _fmt(s.get("first"), " s"),
                    _fmt(s.get("warmMedian"), " s"),
                    _fmt(s.get("warmMean"), " s"),
                    _fmt(s.get("firstOverWarm"), "×"),
                ]
            ],
        )
        add("")
        add("Per frame (s): " + ", ".join(_fmt(x) for x in tt.get("frameSeconds", [])))
        add("")

    lights, base = steps.get("lights"), steps.get("lights_baseline")
    if lights:
        add("## 4. Small Light parts")
        add("")
        add(
            f"Hero view in `{lights.get('environment')}`, {_size(lights)}. The {lights.get('lightParts')} smallest "
            "parts are overridden to the Light family (high level, mixed tints) through the sidecar override path."
        )
        add("")
        rows = []
        if base:
            rows.append(["No overrides", _fmt(base.get("renderSeconds"), " s"), ""])
        rows.append(
            [
                f"{lights.get('lightParts')} Light parts",
                _fmt(lights.get("renderSeconds"), " s"),
                _fmt(lights.get("vsBaselinePct"), " %"),
            ]
        )
        L += _table(["Scene", "Render time", "Change"], rows)
        add("")
        add("Check the kept PNGs (`--keep-renders`) for fireflies around the Lights at this sample count.")
        add("")

    sus = steps.get("sustained")
    if sus:
        s = sus.get("summary", {})
        add("## 5. Sustained hero renders")
        add("")
        add(
            f"Hero at {_size(sus)}, back to back for {_fmt(sus.get('minutes'))} minutes in one Blender process "
            f"(after a {_fmt(sus.get('cooldownSeconds'))} s cooldown). The cold first render "
            f"({_fmt(sus.get('coldSeconds'), ' s')}) is not counted."
        )
        add("")
        L += _table(
            ["Renders", "First", "Best 5 in a row", "Median", "Last-5 average", "Slowdown", "Min", "Max"],
            [
                [
                    s.get("count"),
                    _fmt(s.get("first"), " s"),
                    _fmt(s.get("best5Avg"), " s"),
                    _fmt(s.get("median"), " s"),
                    _fmt(s.get("last5Avg"), " s"),
                    _fmt(s.get("slowdownPct"), " %"),
                    _fmt(s.get("min"), " s"),
                    _fmt(s.get("max"), " s"),
                ]
            ],
        )
        add("")
        add(
            "Slowdown is the last-5 average against the fastest 5 renders in a row, not against the first "
            "render, because the loop's first few renders run slow while the GPU warms up."
        )
        add("")
        bins = sus.get("minuteBins", [])
        if bins:
            add("By minute:")
            add("")
            L += _table(
                ["Minute", "Renders", "Average"],
                [[b["minute"], b["renders"], _fmt(b["avgSeconds"], " s")] for b in bins],
            )
            add("")
        for label, key in (("before", "thermalBefore"), ("after", "thermalAfter")):
            if sus.get(key):
                add(f"`pmset -g therm` {label}: `{' / '.join(sus[key])}`")
                add("")

    mem_rows = [[name, _fmt(step.get("peakRssMB"), " MB")] for name, step in steps.items() if step.get("peakRssMB")]
    if mem_rows:
        add("## 6. Memory")
        add("")
        add(
            "Peak resident memory of each Blender process (`getrusage`, recorded by `render_job.py`). Blender 5.2 "
            "prints no Cycles memory stats in background mode, and on Apple silicon GPU buffers live in unified "
            "memory and may not all show in RSS, so read this as a lower bound."
        )
        add("")
        L += _table(["Step", "Peak RSS"], mem_rows)
        add("")

    if rec:
        add("## Recommendations")
        add("")
        thermal = _fmt(rec.get("thermalFactor"))
        add(
            f"Thermal factor (sustained last-5 average over the best 5 in a row): **{thermal}**. "
            "Single-render figures are multiplied by it."
        )
        add("")
        vs = rec.get("viewSeconds1080p", {})
        basis = rec.get("basis", {})
        prop = rec.get("proposedConfig", {})
        pv = prop.get("view_seconds_1080p", {})
        rows = [
            [q, _fmt(vs.get(q), " s"), _fmt(pv.get(q), " s"), basis.get(q, "")]
            for q in ("draft", "good", "final")
            if q in vs
        ]
        if "turntableFrameSeconds" in rec:
            rows.append(
                [
                    "turntable frame",
                    _fmt(rec["turntableFrameSeconds"], " s"),
                    _fmt(prop.get("turntable_frame_seconds"), " s"),
                    "warm median × thermal factor",
                ]
            )
        if "sceneSeconds" in rec:
            rows.append(
                [
                    "scene",
                    _fmt(rec["sceneSeconds"], " s"),
                    _fmt(prop.get("scene_seconds"), " s"),
                    "Blender start, import, join, build",
                ]
            )
        L += _table(
            ["Per view at 1920×1080", "Sustained estimate", "Proposed config value (+10%, rounded up)", "Basis"], rows
        )
        add("")
        add(
            "Proposed `[estimate]` for `config.toml` / `EstimateConfig` (not applied; change the defaults in a "
            "separate PR):"
        )
        add("")
        add("```toml")
        add("[estimate]")
        if "turntable_frame_seconds" in prop:
            add(f"turntable_frame_seconds = {prop['turntable_frame_seconds']}")
        if "scene_seconds" in prop:
            add(f"scene_seconds = {prop['scene_seconds']}")
        add("")
        add("[estimate.view_seconds_1080p]")
        for q in ("draft", "good", "final"):
            if q in pv:
                add(f"{q} = {pv[q]}")
        add("```")
        add("")
        if "good" in pv:
            add(
                f'Acceptance target for "a hero render at 1920×1080, Good quality, finishes within the time S9 sets": '
                f"**{_fmt(pv['good'], ' s')}**."
            )
            add("")
        opts = rec.get("turntableOptions")
        if opts:
            add("### Turntable defaults")
            add("")
            add(
                f"Rule: keep each turntable within {_fmt(results.get('turntableBudgetMinutes', 10.0))} minutes of "
                "sustained GPU time; prefer the 4-second 96-frame loop at 720p, then fewer samples, then fewer "
                "frames, then fewer pixels. Lower sample counts are scaled linearly, which flatters them a little "
                "(denoising and scene sync don't shrink)."
            )
            add("")
            L += _table(
                ["Frames", "Size", "Samples", "Per frame", "Per turntable", "Within budget"],
                [
                    [
                        o["frames"],
                        f"{o['width']}×{o['height']}",
                        o["samples"],
                        _fmt(o["frameSeconds"], " s"),
                        _fmt(o["minutes"], " min"),
                        "yes" if o["fitsBudget"] else "no",
                    ]
                    for o in opts
                ],
            )
            add("")
            p = rec.get("turntableProposal", {})
            add("Proposed `turntable` entry for `shared/presets/outputs.json` (not applied):")
            add("")
            add("```json")
            head = {"id": "turntable", "label": "Turntable MP4", "width": p.get("width"), "height": p.get("height")}
            tt_entry = {"frames": p.get("frames"), "fps": 24, "samples": p.get("samples"), "denoise": True}
            add(json.dumps(head)[:-1] + ', "consumers": ["queue"],')
            add(f'  "turntable": {json.dumps(tt_entry)} }}')
            add("```")
            add("")

    add("## Caveats")
    add("")
    add(
        "- The model is synthetic until RK-05 exists: boxes and cylinders with per-face meshes, palette colors, "
        "and no textures. Real CAD has more varied shading and denser fillets; rerun with `--glb`."
    )
    add(
        "- The first Metal render after installing Blender compiles GPU kernels for minutes; run once before "
        "measuring (the harness's first step absorbs a cached-kernel load, not a compile)."
    )
    add(
        "- Other GPU work on the machine skews the numbers. Run with the laptop otherwise idle, plugged in, "
        "Low Power Mode off."
    )
    if results.get("warnings"):
        add("")
        add("Warnings from this run:")
        add("")
        for w in results["warnings"]:
            add(f"- {w}")
    add("")
    return "\n".join(L)
