"""Tests for gen.py. Run: python -m unittest discover -s shared/codegen (or pytest shared/codegen)."""

from __future__ import annotations

import copy
import json
import re
import shutil
import sys
import tempfile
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


class FeatureScriptEmitterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = gen.build()[gen.OUT_FS]
        lib = gen.load_library()
        self.palette_keys = {p.key for p in gen.assign_palette(lib)}
        self.lib = lib

    def test_swatches_cover_palette_and_part_color_families(self) -> None:
        rows = re.findall(r'\{ "key" : "([a-z0-9_.]+)", "definition"', self.text)
        part_color = {f["id"] for f in self.lib["families"] if f.get("tintMode") == "partColor"}
        self.assertEqual(len(rows), len(set(rows)))
        self.assertEqual(set(rows), self.palette_keys | part_color)

    def test_display_names_follow_template(self) -> None:
        self.assertIn('"al_anodized.red" : "Aluminum, anodized red"', self.text)
        self.assertIn('"steel.natural" : "Steel, machined"', self.text)
        self.assertIn('"light.warm_white.medium" : "Light (emissive) warm white, medium"', self.text)

    def test_every_tint_enum_has_one_conditional_parameter(self) -> None:
        pred = self.text.split("export predicate renderTintParameters", 1)[1].split("\n}\n", 1)[0]
        params = re.findall(r"definition\.(\w+) is (\w+);", pred)
        enums = {e for _, e in params}
        self.assertEqual(len(params), len(enums))
        for _, enum_name in params:
            self.assertIn(f"export enum {enum_name}\n", self.text)
        self.assertIn(("printColor", "PrintColor"), params)
        self.assertIn(("lightBrightness", "LightBrightness"), params)

    def test_param_name_collision_rejected(self) -> None:
        lib = copy.deepcopy(self.lib)
        fam = next(f for f in lib["families"] if f["id"] == "rubber")
        fam["tintEnumName"] = "Family"
        palette = gen.assign_palette(lib)
        model = gen.normalized(lib, palette, "0" * 64)
        model["_raw"] = lib
        with self.assertRaises(gen.LibraryError):
            gen.emit_fs(model, "0" * 64)


class PinTests(unittest.TestCase):
    """gen.py --pin-all and --check-pins (ADR 0001: pin every color at the first Render Prep release)."""

    def setUp(self) -> None:
        self.lib = gen.load_library()
        self.palette = gen.assign_palette(self.lib)
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "materials.json"
        shutil.copy(gen.MATERIALS, self.path)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def test_pin_all_freezes_every_color_without_moving_any(self) -> None:
        before = self.path.read_text(encoding="utf-8")
        added, total = gen.pin_all(self.path)
        self.assertEqual((added, total), (len(self.palette), len(self.palette)))
        lib = gen.load_library(self.path)
        gen.validate_schema(lib)
        gen.validate_semantics(lib)
        pal = gen.assign_palette(lib)
        self.assertEqual([p.rgb for p in pal], [p.rgb for p in self.palette])
        self.assertTrue(all(p.pinned for p in pal))
        # Everything before the new block keeps its hand formatting.
        after = self.path.read_text(encoding="utf-8")
        self.assertTrue(after.startswith(before.rstrip()[:-1].rstrip()))

    def test_pin_all_is_idempotent(self) -> None:
        gen.pin_all(self.path)
        once = self.path.read_text(encoding="utf-8")
        self.assertEqual(gen.pin_all(self.path)[0], 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), once)

    def test_pins_hold_when_library_changes(self) -> None:
        gen.pin_all(self.path)
        lib = gen.load_library(self.path)
        pinned = gen.effective_pins(lib)
        # Reserving a pinned color's neighbor would move it if unpinned; pinned, assignment refuses.
        lib2 = copy.deepcopy(lib)
        fam = next(f for f in lib2["families"] if f["id"] == "al_anodized")
        fam["tints"].insert(0, {"id": "silver", "label": "Silver", "rgb": [190, 190, 196]})
        pal = gen.assign_palette(lib2)
        for p in pal:
            if p.key in pinned:
                self.assertEqual(p.rgb, pinned[p.key], p.key)

    def test_shared_tint_set_families_can_be_pinned(self) -> None:
        lib = copy.deepcopy(self.lib)
        current = next(p for p in self.palette if p.key == "plastic_matte.red")
        lib["palettePins"] = {"plastic_matte.red": list(current.rgb)}
        gen.validate_semantics(lib)
        red = next(p for p in gen.assign_palette(lib) if p.key == "plastic_matte.red")
        self.assertTrue(red.pinned)
        self.assertEqual(red.rgb, current.rgb)

    def test_unknown_or_double_pins_rejected(self) -> None:
        lib = copy.deepcopy(self.lib)
        lib["palettePins"] = {"al_anodized.chartreuse": [100, 200, 30]}
        with self.assertRaises(gen.LibraryError):
            gen.validate_semantics(lib)
        lib = copy.deepcopy(self.lib)
        fam = next(f for f in lib["families"] if f["id"] == "al_anodized")
        fam["tints"][2]["pin"] = [170, 30, 44]
        lib["palettePins"] = {gen.slot_key(fam, fam["tints"][2], None): [170, 30, 44]}
        with self.assertRaises(gen.LibraryError):
            gen.validate_semantics(lib)

    def test_check_pins(self) -> None:
        gen.pin_all(self.path)
        old = gen.load_library(self.path)
        self.assertEqual(gen.check_pins(old, copy.deepcopy(old)), [])
        self.assertEqual(gen.check_pins(self.lib, old), [])  # adding pins is fine
        moved = copy.deepcopy(old)
        moved["palettePins"]["al_anodized.red"] = [171, 34, 41]
        self.assertEqual(len(gen.check_pins(old, moved)), 1)
        dropped = copy.deepcopy(old)
        del dropped["palettePins"]["light.warm_white.medium"]
        self.assertIn("no longer pinned", gen.check_pins(old, dropped)[0])

    def test_cli_check_pins(self) -> None:
        gen.pin_all(self.path)
        moved = json.loads(self.path.read_text(encoding="utf-8"))
        # The committed library has no pins yet, so comparing it against a pinned "old" file fails.
        self.assertEqual(gen.main(["--check-pins", str(self.path)]), 1)
        unpinned = self.tmp / "old.json"
        del moved["palettePins"]
        unpinned.write_text(json.dumps(moved), encoding="utf-8")
        self.assertEqual(gen.main(["--check-pins", str(unpinned)]), 0)


if __name__ == "__main__":
    unittest.main()
