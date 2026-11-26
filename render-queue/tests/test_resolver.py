"""Runs every vector in shared/resolver/vectors/ against the Python resolver."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

from renderq.generated.materials import LIBRARY
from renderq.resolver import (
    COLOR_ENCODINGS,
    RenderTag,
    Resolver,
    ResolverInput,
    part_color,
    resolve,
    srgb8_to_factor,
)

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
            # Each file runs under its own declared encoding (default "linear"), not the library's,
            # so flipping paletteRules.colorEncoding never invalidates a vector.
            encoding = doc.get("colorEncoding", "linear")
            resolver = Resolver.with_overrides(doc.get("libraryOverrides", {}), encoding)
            for case in doc["cases"]:
                total += 1
                with self.subTest(file=path.name, case=case["name"]):
                    if doc["kind"] == "srgb":
                        self.assertEqual(list(part_color(case["linear"], encoding)), case["srgb8"])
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

    def test_both_encodings_have_vectors(self) -> None:
        declared = {
            json.loads(p.read_text(encoding="utf-8")).get("colorEncoding", "linear") for p in VECTORS.glob("*.json")
        }
        self.assertEqual(declared, set(COLOR_ENCODINGS))

    def test_default_resolver_uses_the_library_encoding(self) -> None:
        enc = LIBRARY["paletteRules"]["colorEncoding"]
        self.assertIn(enc, COLOR_ENCODINGS)
        self.assertEqual(Resolver().color_encoding, enc)
        skadis = (0.941176, 0.87451, 0.678431, 1.0)
        self.assertEqual(resolve(ResolverInput(base_color_factor=skadis)).rgb, part_color(skadis, enc))

    def test_srgb8_to_factor_inverts_part_color(self) -> None:
        for enc in COLOR_ENCODINGS:
            for v in range(256):
                f = srgb8_to_factor(v, enc)
                self.assertEqual(part_color((f, f, f), enc), (v, v, v))
        self.assertEqual(srgb8_to_factor(240), srgb8_to_factor(240, LIBRARY["paletteRules"]["colorEncoding"]))

    def test_unknown_encoding_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            Resolver(color_encoding="srgb")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            part_color((1.0, 1.0, 1.0), "srgb")  # type: ignore[arg-type]

    def test_overrides_are_limited(self) -> None:
        with self.assertRaises(ValueError):
            Resolver.with_overrides({"palette": []})


if __name__ == "__main__":
    unittest.main()
