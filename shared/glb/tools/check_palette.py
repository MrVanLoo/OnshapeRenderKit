#!/usr/bin/env python3
"""Spike S2: does an exact RGB survive Onshape's GLB export? Stdlib only.

    uv run --project render-queue python shared/glb/tools/check_palette.py [PATH ...] [options]

PATH is a .glb file or a folder (folders contribute their RK-02*.glb files). With no PATH it reads
RK-02 exports from fixtures/glb/ and the fixture GLB cache. For every primitive it converts
baseColorFactor to 8-bit sRGB with the resolver's own function, then compares it with:

- ``rk02``: the hand-set RK-02 Phase 0 table in docs/fixture-drawings.md (S1 to S8; S8 is
  "as created", so it has no expected value). Swatches are found by part name (S1..S8), or by
  their order along X when names did not survive.
- ``palette``: the generated palette (render-queue/src/renderq/generated/materials.py).

It reports exact matches, the signed per-channel error, whether the resolver's ±N match succeeds,
runs the real Python resolver on each primitive (which step matched), and says whether S4 and S5,
one unit apart, can still be told apart.

Options:
    --against {auto,rk02,palette,both}  auto: rk02 for RK-02 files, palette otherwise
    --json                              machine-readable output
    --strict                            exit 1 if any S1-S7 swatch is outside the match tolerance
    --write-docs                        fill the generated blocks of docs/spikes/S2.md
    --docs-dir DIR                      where S2.md lives (default docs/spikes)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import inspect_glb  # noqa: E402
from glbfile import GlbError, load_glb, transform_box, walk_scene  # noqa: E402
from inspect_glb import alpha8, collect, material_info, parse_name, srgb_hex  # noqa: E402
from renderq.generated.materials import LIBRARY  # noqa: E402
from renderq.resolver import Resolver, ResolverInput, dist  # noqa: E402

TOLERANCE: int = LIBRARY["paletteRules"]["matchTolerance"]

RK02_EXPECTED: dict[str, tuple[tuple[int, int, int] | None, float, str]] = {
    "S1": ((255, 250, 248), 1.0, "Near white"),
    "S2": ((6, 6, 8), 1.0, "Near black"),
    "S3": ((128, 128, 128), 1.0, "Mid gray"),
    "S4": ((200, 60, 60), 1.0, "One unit from S5"),
    "S5": ((201, 60, 60), 1.0, "One unit from S4"),
    "S6": ((32, 82, 192), 1.0, "Saturated blue"),
    "S7": ((60, 160, 90), 0.5, "Translucent green"),
    "S8": (None, 1.0, "Copy of an Onshape default part color (as created)"),
}
"""docs/fixture-drawings.md, "RK-02 Phase 0 swatches". Keep in step with that table."""

SWATCH_RE = re.compile(r"(?<![A-Za-z0-9])S([1-8])(?![0-9])")


def srgb8_to_linear(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def expected_factor(c: int) -> float:
    """The baseColorFactor float an exact export of 8-bit ``c`` carries, per paletteRules.colorEncoding."""
    return srgb8_to_linear(c) if inspect_glb.RESOLVER_ENCODING == "linear" else c / 255.0


def _signed(d: list[int]) -> str:
    return ", ".join(f"{x:+d}" for x in d)


def primitives(path: Path) -> list[dict[str, Any]]:
    """Every primitive instance in the default scene, with its owning part's name and color."""
    glb = load_glb(path)
    g = glb.gltf
    mats = g.get("materials", [])
    parent: dict[int, int | None] = {}
    out = []
    for v in walk_scene(g):
        parent[v.index] = v.parent
        node = g["nodes"][v.index]
        if "mesh" not in node:
            continue
        chain = []
        cur: int | None = v.index
        while cur is not None:
            name = g["nodes"][cur].get("name")
            if name:
                chain.append((cur, name))
            cur = parent.get(cur)
        owner_idx, owner = chain[0] if chain else (v.index, None)
        for j, p in enumerate(g["meshes"][node["mesh"]].get("primitives", [])):
            m = material_info(p.get("material"), mats[p["material"]] if "material" in p else None)
            center_x = None
            pos = p.get("attributes", {}).get("POSITION")
            if pos is not None and "min" in g["accessors"][pos]:
                acc = g["accessors"][pos]
                lo, hi = transform_box(v.world, acc["min"], acc["max"])
                center_x = (lo[0] + hi[0]) / 2
            out.append(
                {
                    "node": v.index,
                    "part": owner,
                    "partNode": owner_idx,
                    "names": [n for _, n in chain],
                    "primitive": j,
                    "material": m,
                    "centerX": center_x,
                }
            )
    return out


def assign_swatches(prims: list[dict[str, Any]]) -> str:
    """Set prim["swatch"] to S1..S8 by name, else by X order of 8 parts. Returns the method."""
    for p in prims:
        p["swatch"] = None
        for name in p["names"]:
            m = SWATCH_RE.search(name)
            if m:
                p["swatch"] = f"S{m[1]}"
                break
    if any(p["swatch"] for p in prims):
        return "part name"
    centers: dict[int, list[float]] = {}
    for p in prims:
        if p["centerX"] is not None:
            centers.setdefault(p["partNode"], []).append(p["centerX"])
    if len(centers) != 8:
        return f"none (no S1..S8 names, and {len(centers)} parts instead of 8 to order along X)"
    order = sorted(centers, key=lambda k: sum(centers[k]) / len(centers[k]))
    by_part = {k: f"S{i + 1}" for i, k in enumerate(order)}
    for p in prims:
        p["swatch"] = by_part.get(p["partNode"])
    return "order along X (names did not carry S1..S8)"


def check_file(path: Path, against: str = "auto", resolver: Resolver | None = None) -> dict[str, Any]:
    res = resolver or Resolver()
    prims = primitives(path)
    fixture = parse_name(path.name)["fixture"]
    modes = {"rk02", "palette"} if against == "both" else {against}
    if against == "auto":
        modes = {"rk02"} if fixture == "RK-02" else {"palette"}
    method = assign_swatches(prims) if "rk02" in modes else None

    rows = []
    for p in prims:
        m = p["material"]
        exported = m["srgb8"]
        r = res.resolve(ResolverInput(base_color_factor=m["baseColorFactor"]))
        best = min(LIBRARY["palette"], key=lambda e: dist(exported, e["rgb"]))
        row: dict[str, Any] = {
            "part": p["part"],
            "node": p["node"],
            "primitive": p["primitive"],
            "swatch": p.get("swatch"),
            "linear": m["baseColorFactor"],
            "srgb8": exported,
            "hex": srgb_hex(exported),
            "alpha": m["alpha"],
            "alpha8": m["alpha8"],
            "transparent": m["transparent"],
            "alphaMode": m["alphaMode"],
            "resolver": {
                "step": r.step,
                "family": r.family,
                "tint": r.tint,
                "level": r.level,
                "paletteKey": r.palette_key,
                "rgb": list(r.rgb),
                "notes": list(r.notes),
            },
            "nearestPalette": {"key": best["key"], "rgb": list(best["rgb"]), "dist": dist(exported, best["rgb"])},
        }
        if "palette" in modes:
            row["nearestPalette"]["matches"] = row["nearestPalette"]["dist"] <= TOLERANCE
        sw = p.get("swatch")
        if sw:
            exp_rgb, exp_alpha, purpose = RK02_EXPECTED[sw]
            row["expected"] = {"rgb": list(exp_rgb) if exp_rgb else None, "alpha": exp_alpha, "purpose": purpose}
            row["alphaDelta8"] = m["alpha8"] - alpha8(exp_alpha)
            if exp_rgb is not None:
                delta = [a - b for a, b in zip(exported, exp_rgb, strict=True)]
                ideal = [expected_factor(c) for c in exp_rgb]
                row["delta"] = delta
                row["dist"] = max(abs(d) for d in delta)
                row["exact"] = row["dist"] == 0
                row["withinTolerance"] = row["dist"] <= TOLERANCE
                row["linearError"] = max(abs(a - b) for a, b in zip(m["baseColorFactor"][:3], ideal, strict=True))
        rows.append(row)
    result: dict[str, Any] = {
        "file": path.name,
        "path": str(path),
        "against": sorted(modes),
        "swatchMethod": method,
        "tolerance": TOLERANCE,
        "rows": rows,
    }
    if "rk02" in modes:
        result["summary"] = summarize_rk02(rows)
    if "palette" in modes:
        steps: dict[str, int] = {}
        for row in rows:
            steps[row["resolver"]["step"]] = steps.get(row["resolver"]["step"], 0) + 1
        result["paletteSummary"] = {
            "primitives": len(rows),
            "matchPalette": sum(1 for row in rows if row["nearestPalette"]["dist"] <= TOLERANCE),
            "exactPalette": sum(1 for row in rows if row["nearestPalette"]["dist"] == 0),
            "steps": steps,
        }
    return result


def summarize_rk02(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["swatch"]:
            by.setdefault(row["swatch"], []).append(row)
    swatches = {}
    for sw in RK02_EXPECTED:
        rs = by.get(sw, [])
        colors = sorted({tuple(r["srgb8"]) for r in rs})
        dists = [r["dist"] for r in rs if "dist" in r]
        swatches[sw] = {
            "primitives": len(rs),
            "colors": [list(c) for c in colors],
            "maxDist": max(dists) if dists else None,
            "exact": bool(dists) and max(dists) == 0,
            "withinTolerance": bool(dists) and max(dists) <= TOLERANCE,
            "steps": sorted({r["resolver"]["step"] for r in rs}),
        }
    checked = [s for k, s in swatches.items() if RK02_EXPECTED[k][0] is not None and s["primitives"]]
    s4, s5 = by.get("S4", []), by.get("S5", [])
    s4c = {tuple(r["srgb8"]) for r in s4}
    s5c = {tuple(r["srgb8"]) for r in s5}
    s4s5: dict[str, Any] = {"present": bool(s4 and s5)}
    if s4 and s5:
        gap = min(dist(a, b) for a in s4c for b in s5c)
        a, b = sorted(s4c)[0], sorted(s5c)[0]
        s4s5.update(
            {
                "s4": [list(c) for c in sorted(s4c)],
                "s5": [list(c) for c in sorted(s5c)],
                "minDist": gap,
                "delta": [y - x for x, y in zip(a, b, strict=True)],
                "distinguishable": gap >= 1 and not (s4c & s5c),
                "linearDelta": [y - x for x, y in zip(s4[0]["linear"][:3], s5[0]["linear"][:3], strict=True)],
            }
        )
    s8 = by.get("S8", [])
    return {
        "swatches": swatches,
        "mapped": sum(len(v) for v in by.values()),
        "unmapped": sum(1 for r in rows if not r["swatch"]),
        "checkedSwatches": len(checked),
        "exactSwatches": sum(1 for s in checked if s["exact"]),
        "withinToleranceSwatches": sum(1 for s in checked if s["withinTolerance"]),
        "maxDist": max((s["maxDist"] for s in checked if s["maxDist"] is not None), default=None),
        "maxLinearError": max((r["linearError"] for r in rows if "linearError" in r), default=None),
        "s4s5": s4s5,
        "s8": sorted({tuple(r["srgb8"]) for r in s8}),
    }


# --- markdown ---------------------------------------------------------------------------------


def _rgb(v: Any) -> str:
    return ", ".join(map(str, v)) if v is not None else "?"


def _resolved(row: dict[str, Any]) -> str:
    r = row["resolver"]
    who = r["paletteKey"] or r["family"] + (f".{r['tint']}" if r["tint"] else "")
    return f"{r['step']} → {who}"


def swatch_table(results: list[dict[str, Any]]) -> str:
    out = [
        "| File | Swatch | Part | Expected | Exported sRGB | Δ (R, G, B) | Max | Exact | ±"
        f"{TOLERANCE} | Alpha exp/got | Resolver step |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for res in results:
        rows = sorted((r for r in res["rows"] if r["swatch"]), key=lambda r: (int(r["swatch"][1:]), r["primitive"]))
        for r in rows:
            exp = r["expected"]
            has = "dist" in r
            out.append(
                f"| {res['file']} | {r['swatch']} | {r['part'] or ''} | {_rgb(exp['rgb'])} | {_rgb(r['srgb8'])} | "
                f"{_signed(r['delta']) if has else 'n/a'} | {r['dist'] if has else ''} | "
                f"{('yes' if r['exact'] else 'no') if has else ''} | "
                f"{('yes' if r['withinTolerance'] else '**no**') if has else ''} | "
                f"{exp['alpha']:g} / {r['alpha']:.4g} | {_resolved(r)} |"
            )
    return "\n".join(out)


def s4s5_text(results: list[dict[str, Any]]) -> str:
    out = []
    for res in results:
        s = res.get("summary", {}).get("s4s5")
        if s is None:
            continue
        if not s["present"]:
            out.append(f"- {res['file']}: S4 or S5 not found ({res['swatchMethod']}).")
            continue
        verdict = "**distinguishable**" if s["distinguishable"] else "**NOT distinguishable**"
        out.append(
            f"- {res['file']}: S4 exported {s['s4']}, S5 exported {s['s5']}; difference S5 − S4 = "
            f"({_signed(s['delta'])}), expected (+1, +0, +0). One unit apart is {verdict} in 8-bit sRGB "
            f"(linear red differs by {s['linearDelta'][0]:.3g})."
        )
    if out:
        out.append(
            f"\nBoth sit within the resolver's ±{TOLERANCE} of each other by design: the palette keeps entries "
            f"{LIBRARY['paletteRules']['minSeparation']} apart, so the resolver never needs to separate colors one "
            "unit apart. This check is about whether the export keeps exact values."
        )
    return "\n".join(out) or "No RK-02 results."


def roundtrip_text(results: list[dict[str, Any]]) -> str:
    out = [
        "| File | Swatches found by | Checked (S1-S7) | Exact | Within ±"
        f"{TOLERANCE} | Max error (8-bit) | Max linear float error | Unmapped prims |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for res in results:
        s = res.get("summary")
        if not s:
            continue
        lin = f"{s['maxLinearError']:.2g}" if s["maxLinearError"] is not None else ""
        out.append(
            f"| {res['file']} | {res['swatchMethod']} | {s['checkedSwatches']} | {s['exactSwatches']} | "
            f"{s['withinToleranceSwatches']} | {s['maxDist'] if s['maxDist'] is not None else ''} | {lin} | "
            f"{s['unmapped']} |"
        )
    return "\n".join(out)


def resolver_table(results: list[dict[str, Any]]) -> str:
    out = [
        "| File | Part | Prim | Exported sRGB | Alpha | Step | Family | Tint | Level | Palette key | Render rgb | "
        "Nearest palette (dist) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for res in results:
        for r in res["rows"][:400]:
            rv, np_ = r["resolver"], r["nearestPalette"]
            out.append(
                f"| {res['file']} | {r['part'] or ''} | {r['primitive']} | {_rgb(r['srgb8'])} | {r['alpha']:.4g} | "
                f"{rv['step']} | {rv['family']} | {rv['tint'] or ''} | {rv['level'] or ''} | "
                f"{rv['paletteKey'] or ''} | {_rgb(rv['rgb'])} | {np_['key']} ({np_['dist']}) |"
            )
        if len(res["rows"]) > 400:
            out.append(
                f"| {res['file']} | ... {len(res['rows']) - 400} more primitives (use --json) | | | | | | | | | | |"
            )
        ps = res.get("paletteSummary")
        if ps:
            out.append(
                f"\n{res['file']}: {ps['matchPalette']} of {ps['primitives']} primitives within ±{TOLERANCE} of a "
                f"palette color ({ps['exactPalette']} exact); steps {ps['steps']}."
            )
    return "\n".join(out)


def s8_text(results: list[dict[str, Any]]) -> str:
    out = []
    for res in results:
        s = res.get("summary")
        if s is None:
            continue
        if not s["s8"]:
            out.append(f"- {res['file']}: S8 not found.")
            continue
        for c in s["s8"]:
            out.append(
                f"- {res['file']}: S8 exported {_rgb(c)} ({srgb_hex(c)}). Candidate `reservedColors` entry: "
                f'`{{ "label": "Onshape default part color", "rgb": [{_rgb(c)}] }}`'
            )
    if out:
        out.append(
            "\nRecord it in `fixtures/onshape-docs.md` and compare with `inspect_glb.py --colors` on RK-06. "
            "Never paste into materials.json without checking in Onshape."
        )
    return "\n".join(out) or "No RK-02 results."


def report_markdown(results: list[dict[str, Any]]) -> str:
    out = ["# Palette check (spike S2)", ""]
    if any("summary" in r for r in results):
        out += [
            "## Swatches against docs/fixture-drawings.md",
            "",
            swatch_table(results),
            "",
            "## S4 vs S5",
            "",
            s4s5_text(results),
            "",
            "## Round-trip error",
            "",
            roundtrip_text(results),
            "",
            "## S8",
            "",
            s8_text(results),
            "",
        ]
    out += ["## Resolver on every primitive", "", resolver_table(results)]
    return "\n".join(out)


def s2_sections(results: list[dict[str, Any]]) -> dict[str, str]:
    files = ["| File | Compared against | Primitives |", "| --- | --- | --- |"]
    for r in results:
        files.append(f"| {r['file']} | {', '.join(r['against'])} | {len(r['rows'])} |")
    return {
        "files": "\n".join(files),
        "swatches": swatch_table(results),
        "s4s5": s4s5_text(results),
        "roundtrip": roundtrip_text(results),
        "resolver": resolver_table(results),
        "s8": s8_text(results),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--against", choices=["auto", "rk02", "palette", "both"], default="auto")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--write-docs", action="store_true")
    ap.add_argument("--docs-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    files = collect(args.paths, pattern="RK-02*.glb")
    if not files:
        print("No RK-02 GLB files found. Pass paths, or put exports in fixtures/glb/.", file=sys.stderr)
        return 1
    resolver = Resolver()
    try:
        results = [check_file(f, args.against, resolver) for f in files]
    except (GlbError, OSError, KeyError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(results, indent=2) if args.json else report_markdown(results))
    if args.write_docs:
        from spike_docs import write_s2

        path = write_s2(s2_sections(results), args.docs_dir, command=" ".join(["check_palette.py", *(argv or [])]))
        print(f"wrote {path}", file=sys.stderr)
    if args.strict:
        bad = [r["file"] for r in results if r.get("summary") and r["summary"]["withinToleranceSwatches"] < 7]
        if bad:
            print(f"outside ±{TOLERANCE} or missing swatches: {bad}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
