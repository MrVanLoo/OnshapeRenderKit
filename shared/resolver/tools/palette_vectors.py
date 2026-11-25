#!/usr/bin/env python3
"""Writes shared/resolver/vectors/palette_roundtrip.json: one case per palette entry.

Each case feeds the palette color back as a linear glTF baseColorFactor, the way an Onshape GLB
export should carry it, and expects a palette match. Rerun after a palette change and review the
diff: a moved palette color breaks every student part that already carries the old one.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared" / "codegen"))

import gen  # noqa: E402


def srgb8_to_linear(v: int) -> float:
    s = v / 255.0
    lin = s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4
    return round(lin, 6)


def main() -> int:
    lib = gen.load_library()
    gen.validate_schema(lib)
    gen.validate_semantics(lib)
    palette = gen.assign_palette(lib)
    cases = []
    for p in palette:
        fam = next(f for f in lib["families"] if f["id"] == p.family)
        alpha = float(fam.get("viewportAlpha", 1.0))
        cases.append({
            "name": p.key,
            "input": {"baseColorFactor": [srgb8_to_linear(v) for v in p.rgb] + [alpha]},
            "expected": {
                "family": p.family, "tint": p.tint, "level": p.level, "step": "palette",
                "paletteKey": p.key, "rgb": list(p.nominal), "alpha": alpha,
            },
        })
    doc = {
        "description": "Every palette color round trips through a linear baseColorFactor to a palette match. "
                       "Written by shared/resolver/tools/palette_vectors.py; do not edit by hand.",
        "kind": "resolve",
        "materialsSha256": gen.sha256_of(gen.MATERIALS),
        "cases": cases,
    }
    out = ROOT / "shared" / "resolver" / "vectors" / "palette_roundtrip.json"
    text = gen.compact_json(doc) + "\n"
    # One case per line keeps diffs readable.
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({len(cases)} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
