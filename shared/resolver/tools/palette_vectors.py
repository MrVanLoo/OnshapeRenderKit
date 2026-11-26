#!/usr/bin/env python3
"""Writes the palette round-trip vectors: one case per palette entry, once per color encoding.

- palette_roundtrip.json (colorEncoding "linear"): each palette color goes back in as a linear
  glTF baseColorFactor, the way the glTF spec says an export carries it.
- palette_roundtrip_srgb_in_linear.json (colorEncoding "srgb-in-linear"): each palette color goes
  back in as 8-bit sRGB / 255, the way Onshape may actually write it (docs/spikes/S1.md).

Both expect a palette match, so the palette is proven under either reading of baseColorFactor and
flipping paletteRules.colorEncoding needs no rerun. Rerun after a palette change and review the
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


def srgb8_to_unit(v: int) -> float:
    return round(v / 255.0, 6)


ENCODINGS = {
    "linear": ("palette_roundtrip.json", "a linear baseColorFactor (glTF spec)", srgb8_to_linear),
    "srgb-in-linear": (
        "palette_roundtrip_srgb_in_linear.json",
        "a baseColorFactor holding 8-bit sRGB / 255 (Onshape, if it skips the conversion)",
        srgb8_to_unit,
    ),
}


def main() -> int:
    lib = gen.load_library()
    gen.validate_schema(lib)
    gen.validate_semantics(lib)
    palette = gen.assign_palette(lib)
    for encoding, (filename, how, encode) in ENCODINGS.items():
        cases = []
        for p in palette:
            fam = next(f for f in lib["families"] if f["id"] == p.family)
            alpha = float(fam.get("viewportAlpha", 1.0))
            cases.append({
                "name": p.key,
                "input": {"baseColorFactor": [encode(v) for v in p.rgb] + [alpha]},
                "expected": {
                    "family": p.family, "tint": p.tint, "level": p.level, "step": "palette",
                    "paletteKey": p.key, "rgb": list(p.nominal), "alpha": alpha,
                },
            })
        doc = {
            "description": f"Every palette color round trips through {how} to a palette match. "
                           "Written by shared/resolver/tools/palette_vectors.py; do not edit by hand.",
            "kind": "resolve",
            "colorEncoding": encoding,
            "materialsSha256": gen.sha256_of(gen.MATERIALS),
            "cases": cases,
        }
        out = ROOT / "shared" / "resolver" / "vectors" / filename
        text = gen.compact_json(doc) + "\n"
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out.relative_to(ROOT)} ({len(cases)} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
