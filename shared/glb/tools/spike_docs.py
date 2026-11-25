#!/usr/bin/env python3
"""Templates and filler for docs/spikes/S1.md and S2.md. Stdlib only.

Each doc holds generated blocks between ``<!-- generated:NAME -->`` and
``<!-- /generated:NAME -->``. ``inspect_glb.py --write-docs`` and ``check_palette.py
--write-docs`` replace only those blocks, so anything Bill writes outside them (findings in his
own words, the Decision section) survives a rerun. A missing doc is created from the template.

    uv run --project render-queue python shared/glb/tools/spike_docs.py --init [--docs-dir DIR]

writes the templates (only for docs that don't exist yet).
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DOCS_DIR = ROOT / "docs" / "spikes"

PLACEHOLDER = "_Not run yet. Filled by the tool when the GLB exports arrive._"


def block(name: str, body: str = PLACEHOLDER) -> str:
    return f"<!-- generated:{name} -->\n{body}\n<!-- /generated:{name} -->"


S1_TEMPLATE = f"""# S1: What exactly is in an Onshape GLB?

Status: **tools ready, waiting for Bill's exports of RK-01 to RK-06.**

Question (from `docs/plan.md`, Phase 0 spikes): export RK-01 to RK-06 from the Onshape UI, as
Part Studio and assembly, Y-up on and off, at Coarse, Medium, and Fine. Dump the node tree,
names, materials, base colors, alpha, UVs, units, and triangle counts. Record Onshape's default
part colors.

Decides: the part grouping key, normalizer rules, the UV plan, and the default-color exclusion
list (`reservedColors`). Writes `shared/glb/GLB.md` from these results. Costs 0 API calls.

## Method

1. Export each fixture from the UI (no API calls) at Coarse, Medium, and Fine, with "Export
   models oriented Y axis up" on and off. Name files like `RK-01_medium_zup.glb` (see "Exports
   for S1" in `docs/plan.md`). Medium exports under 5 MB go in `fixtures/glb/`, the rest in the
   fixture GLB cache (`shared/glb/README.md`).
2. Run `uv run --project render-queue python shared/glb/tools/inspect_glb.py --write-docs` to
   fill the generated blocks below, and `inspect_glb.py --colors` for default colors.
3. Cross-check one file with `npx @gltf-transform/cli inspect <file>` if Node is handy.
4. Write the findings in words under each table, then `shared/glb/GLB.md`.

Last generated:

{block("generated", "_not yet_")}

## Files inspected

{block("files")}

## Findings

### Comparison across exports (Y-up vs Z-up, Coarse/Medium/Fine)

{block("comparison")}

### Structure: nodes, meshes, primitives per face

{block("structure")}

Notes (Bill/Claude): does every face get its own primitive or its own mesh? Which node level is a
"part"? Are pattern instances shared meshes?

### Names: part names, instance names, material names

{block("naming")}

Notes: do part names survive (`Part 1`, `Bracket <1>`)? Does the Onshape Material name appear
anywhere (material name, extras)? Can a name tag like `[rk:al_anodized.red]` work as S2's fallback?

### Materials and colors (Medium exports)

{block("materials")}

### UVs

{block("uv")}

Notes: the UV plan for wood (box-mapped in the renderer if there are no UVs).

### Units and up axis

{block("units")}

### Default colors (candidates for `reservedColors`)

{block("colors")}

Record S8's default color in `fixtures/onshape-docs.md` too. Paste confirmed entries into
`shared/materials/materials.json` by hand, then run `python shared/codegen/gen.py`.

## Open questions

- Does the assembly export differ from the Part Studio export (RK-04) beyond nesting?
- Do linked-document parts (RK-04 standoff) and Standard Content (bolt) keep names and colors?
- Are face appearances (RK-03) separate materials on separate primitives?
- How large are RK-05 exports at Fine, and do they stay under the 5 MB commit limit at Medium?

## Decision (Bill)

- Part grouping key:
- Normalizer rules (units, up axis, mesh merge per part):
- UV plan:
- `reservedColors` entries:
- Anything that changes `docs/plan.md`:
"""

S2_TEMPLATE = f"""# S2: Does an exact RGB survive export?

Status: **tools ready, waiting for Bill's RK-02 swatch export.**

Question (from `docs/plan.md`, Phase 0 spikes): set hand-picked appearances on RK-02, export,
convert the base color back to 8-bit sRGB, and compare.

Decides: the match tolerance (`paletteRules.matchTolerance`, 2 today), and whether palette colors
work at all. The fallback is a tag in the part name, such as `[rk:al_anodized.red]`, if S1 shows
names survive. Costs 0 API calls.

## Method

1. Build RK-02 Phase 0 swatches per `docs/fixture-drawings.md` (S1 to S8, one part each).
2. Export to GLB from the UI (Medium, Z-up and Y-up at least) as `RK-02_medium_zup.glb` etc.
3. Run `uv run --project render-queue python shared/glb/tools/check_palette.py --write-docs`.
   It converts each primitive's `baseColorFactor` with the resolver's own function, compares it
   with the table in `docs/fixture-drawings.md`, and runs the Python resolver on it.

Last generated:

{block("generated", "_not yet_")}

## Files inspected

{block("files")}

## Findings

### Swatches against the hand-set table

{block("swatches")}

### S4 vs S5 (one unit apart)

{block("s4s5")}

### Round-trip error

{block("roundtrip")}

### What the resolver does with each swatch

{block("resolver")}

### S8 (Onshape default color)

{block("s8")}

## Open questions

- Is the error (if any) the same at Coarse/Medium/Fine and Y-up/Z-up? (It should be: color
  doesn't depend on tessellation.)
- Does Onshape round the color it shows in the appearance dialog differently from what it exports?
- Does opacity export as `alpha` with `alphaMode: BLEND`?

## Decision (Bill)

- Palette colors work: yes / no
- Match tolerance: keep 2 / change to:
- Need the name-tag fallback: yes / no
"""

TEMPLATES = {"S1": S1_TEMPLATE, "S2": S2_TEMPLATE}

_BLOCK_RE = re.compile(r"<!-- generated:(?P<name>[a-z0-9_]+) -->\n.*?\n<!-- /generated:(?P=name) -->", re.S)


def block_names(text: str) -> list[str]:
    return [m["name"] for m in _BLOCK_RE.finditer(text)]


def fill(text: str, sections: dict[str, str]) -> str:
    names = set(block_names(text))
    unknown = set(sections) - names
    if unknown:
        raise KeyError(f"doc has no generated blocks named {sorted(unknown)}")

    def sub(m: re.Match[str]) -> str:
        name = m["name"]
        return block(name, sections[name].rstrip("\n")) if name in sections else m.group(0)

    return _BLOCK_RE.sub(sub, text)


def write_doc(spike: str, sections: dict[str, str], docs_dir: Path | None = None, command: str = "") -> Path:
    folder = docs_dir or DEFAULT_DOCS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{spike}.md"
    text = path.read_text(encoding="utf-8") if path.exists() else TEMPLATES[spike]
    stamp = f"`{command}` on {date.today().isoformat()}" if command else date.today().isoformat()
    text = fill(text, {**sections, "generated": stamp})
    path.write_text(text, encoding="utf-8")
    return path


def write_s1(sections: dict[str, str], docs_dir: Path | None = None, command: str = "") -> Path:
    return write_doc("S1", sections, docs_dir, command)


def write_s2(sections: dict[str, str], docs_dir: Path | None = None, command: str = "") -> Path:
    return write_doc("S2", sections, docs_dir, command)


def init(docs_dir: Path | None = None) -> list[Path]:
    folder = docs_dir or DEFAULT_DOCS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for spike, text in TEMPLATES.items():
        path = folder / f"{spike}.md"
        if not path.exists():
            path.write_text(text, encoding="utf-8")
            written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--init", action="store_true", help="write S1.md and S2.md templates if missing")
    ap.add_argument("--docs-dir", type=Path, default=None)
    args = ap.parse_args(argv)
    if not args.init:
        ap.print_help()
        return 2
    for p in init(args.docs_dir):
        print(f"wrote {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
