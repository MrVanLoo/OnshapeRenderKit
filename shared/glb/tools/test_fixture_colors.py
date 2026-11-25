"""Hand-set fixture colors must not be mistaken for palette materials (docs/fixture-drawings.md).

A drawing color within the resolver's match window of a palette color would make the booth and the
queue render that part as a material Bill never chose (S6 once equaled acrylic.blue). The few
colors that match the palette on purpose are listed in INTENTIONAL.
"""

from __future__ import annotations

import json
from pathlib import Path

import inspect_glb
from renderq.generated.materials import PALETTE

ROOT = Path(__file__).resolve().parents[3]

INTENTIONAL = {
    (168, 34, 41): "al_anodized.red stand-in (RK-01, RK-03, RK-04 arm)",
    (30, 30, 32): "RK-04 base plate",
    (182, 186, 191): "RK-04 hub, al_anodized.clear",
}


def _palette() -> list[tuple[int, int, int]]:
    return [(e["rgb"][0], e["rgb"][1], e["rgb"][2]) for e in PALETTE]


def _cheb(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return max(abs(x - y) for x, y in zip(a, b, strict=True))


def test_hand_set_colors_stay_clear_of_the_palette() -> None:
    rules = json.loads((ROOT / "shared" / "materials" / "materials.json").read_text(encoding="utf-8"))["paletteRules"]
    # Clear of the match window, with one unit of slack for export rounding.
    clearance = rules["matchTolerance"] + 2
    palette = _palette()
    assert palette, "no palette colors found"
    for rgb, label in inspect_glb.HAND_SET_COLORS:
        if rgb in INTENTIONAL:
            continue
        nearest = min(palette, key=lambda p: _cheb(p, rgb))
        assert _cheb(nearest, rgb) >= clearance, f"{label} {rgb} is {_cheb(nearest, rgb)} from palette {nearest}"


def test_drawings_doc_matches_the_tools() -> None:
    doc = (ROOT / "docs" / "fixture-drawings.md").read_text(encoding="utf-8")
    for rgb, label in inspect_glb.HAND_SET_COLORS:
        assert ", ".join(map(str, rgb)) in doc, f"{label} {rgb} is not in docs/fixture-drawings.md"
