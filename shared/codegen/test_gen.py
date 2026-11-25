"""Tests for gen.py. Run: python -m unittest discover -s shared/codegen (or pytest shared/codegen)."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gen  # noqa: E402


class PaletteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.lib = gen.load_library()
        gen.validate_schema(self.lib)
        gen.validate_semantics(self.lib)
        self.palette = gen.assign_palette(self.lib)

    def test_rules_hold(self) -> None:
        gen.check_palette(self.lib, self.palette)
        rules = self.lib["paletteRules"]
        for i, a in enumerate(self.palette):
            self.assertTrue(all(0 < v < 255 for v in a.rgb), a)
            for b in self.palette[i + 1:]:
                self.assertGreaterEqual(gen.cheb(a.rgb, b.rgb), rules["minSeparation"], (a.key, b.key))

    def test_counts(self) -> None:
        keys = [p.key for p in self.palette]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(sum(1 for p in self.palette if p.family == "light"), 18)
        for fam in ("plastic_matte", "petg_printed", "tpu_printed"):
            self.assertEqual(sum(1 for p in self.palette if p.family == fam), 9)
        self.assertFalse(any(p.family == "plastic_satin" for p in self.palette))

    def test_deterministic(self) -> None:
        again = gen.assign_palette(copy.deepcopy(self.lib))
        self.assertEqual(self.palette, again)

    def test_pin_is_respected(self) -> None:
        lib = copy.deepcopy(self.lib)
        fam = next(f for f in lib["families"] if f["id"] == "al_anodized")
        fam["tints"][2]["pin"] = [170, 30, 44]
        pal = gen.assign_palette(lib)
        red = next(p for p in pal if p.key == "al_anodized.red")
        self.assertEqual(red.rgb, (170, 30, 44))
        self.assertTrue(red.pinned)

    def test_reserved_color_is_avoided(self) -> None:
        lib = copy.deepcopy(self.lib)
        lib["reservedColors"] = [{"label": "default", "rgb": [168, 34, 41]}]
        pal = gen.assign_palette(lib)
        red = next(p for p in pal if p.key == "al_anodized.red")
        self.assertGreaterEqual(gen.cheb(red.rgb, (168, 34, 41)), lib["paletteRules"]["minSeparation"])

    def test_bad_fallback_rejected(self) -> None:
        lib = copy.deepcopy(self.lib)
        lib["fallback"]["family"] = "steel"
        with self.assertRaises(gen.LibraryError):
            gen.validate_semantics(lib)

    def test_overlapping_windows_rejected(self) -> None:
        lib = copy.deepcopy(self.lib)
        lib["paletteRules"]["minSeparation"] = 4
        with self.assertRaises(gen.LibraryError):
            gen.validate_semantics(lib)


class OutputTests(unittest.TestCase):
    def test_committed_files_are_current(self) -> None:
        files = gen.build()
        for path, text in files.items():
            self.assertTrue(path.exists(), path)
            self.assertEqual(path.read_text(encoding="utf-8"), text, f"{path} is stale; run gen.py")

    def test_headers_carry_sha(self) -> None:
        digest = gen.sha256_of(gen.MATERIALS)
        for path, text in gen.build().items():
            self.assertIn(digest, "\n".join(text.split("\n")[:6]), path)


if __name__ == "__main__":
    unittest.main()
