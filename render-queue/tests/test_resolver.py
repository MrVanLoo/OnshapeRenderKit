"""Runs every vector in shared/resolver/vectors/ against the Python resolver."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

from renderq.resolver import RenderTag, Resolver, ResolverInput, to_srgb8

VECTORS = Path(__file__).resolve().parents[2] / "shared" / "resolver" / "vectors"


def make_input(raw: dict[str, Any]) -> ResolverInput:
    tag = raw.get("renderTag")
    return ResolverInput(
        base_color_factor=tuple(raw.get("baseColorFactor", (1.0, 1.0, 1.0, 1.0))),
        render_tag=RenderTag(tag["family"], tag.get("tint"), tag.get("level")) if tag else None,
        onshape_material=raw.get("onshapeMaterial"),
    )


class VectorTests(unittest.TestCase):
    def test_vector_files_exist(self) -> None:
        self.assertTrue(sorted(VECTORS.glob("*.json")), "no resolver vectors found")

    def test_all_vectors(self) -> None:
        total = 0
        for path in sorted(VECTORS.glob("*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            resolver = Resolver.with_overrides(doc.get("libraryOverrides", {}))
            for case in doc["cases"]:
                total += 1
                with self.subTest(file=path.name, case=case["name"]):
                    if doc["kind"] == "srgb":
                        self.assertEqual(list(to_srgb8(case["linear"])), case["srgb8"])
                        continue
                    r = resolver.resolve(make_input(case["input"]))
                    exp = case["expected"]
                    got = {
                        "family": r.family,
                        "tint": r.tint,
                        "level": r.level,
                        "step": r.step,
                        "paletteKey": r.palette_key,
                        "rgb": list(r.rgb),
                        "alpha": r.alpha,
                    }
                    want = {k: exp[k] for k in got}
                    self.assertEqual(got, want)
                    if "notes" in exp:
                        self.assertEqual(list(r.notes), exp["notes"])
        self.assertGreater(total, 0)

    def test_overrides_are_limited(self) -> None:
        with self.assertRaises(ValueError):
            Resolver.with_overrides({"palette": []})


if __name__ == "__main__":
    unittest.main()
