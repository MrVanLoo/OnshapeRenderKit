"""Checks presets and the asset manifest, and their cross-references. Stdlib only.

Run: python -m unittest discover -s shared/tests (or pytest shared/tests).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared" / "assets"))

import fetch_assets  # noqa: E402

PRESETS = ROOT / "shared" / "presets"


def load(name: str) -> dict:  # type: ignore[type-arg]
    with (PRESETS / name).open(encoding="utf-8") as f:
        return json.load(f)  # type: ignore[no-any-return]


class PresetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = load("environments.json")
        self.views = load("views.json")
        self.outputs = load("outputs.json")
        self.look = load("look.json")
        self.assets = {a["id"]: a for a in fetch_assets.load_manifest()["assets"]}

    def ids(self, items: list) -> list:  # type: ignore[type-arg]
        ids = [i["id"] for i in items]
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        return ids

    def test_environments(self) -> None:
        ids = self.ids(self.env["environments"])
        self.assertIn(self.env["default"], ids)
        self.assertEqual(
            set(ids), {"studio_soft", "studio_dark", "workshop", "outdoor_overcast", "studio_night"}
        )
        for e in self.env["environments"]:
            self.assertIn(e["hdri"], self.assets, e["id"])
            self.assertEqual(self.assets[e["hdri"]]["kind"], "hdri")
            self.assertTrue(all(0 <= c <= 255 for c in e["backdrop"]["rgb"]))
            self.assertTrue(0 <= e["backdrop"]["roughness"] <= 1)

    def test_views(self) -> None:
        ids = self.ids(self.views["views"])
        self.assertIn(self.views["default"], ids)
        hero = next(v for v in self.views["views"] if v["id"] == "hero")
        self.assertEqual((hero["azimuthDeg"], hero["elevationDeg"]), (35, 20))
        for v in self.views["views"]:
            self.assertTrue(-90 <= v["elevationDeg"] <= 90)
            self.assertGreater(v["focalLengthMm"], 0)
            self.assertTrue(0 <= v["margin"] < 1)

    def test_outputs(self) -> None:
        ids = self.ids(self.outputs["outputs"])
        self.assertIn(self.outputs["default"], ids)
        for o in self.outputs["outputs"]:
            self.assertGreater(o["width"], 0)
            self.assertGreater(o["height"], 0)
            self.assertTrue(set(o["consumers"]) <= {"booth", "queue"})
        poster = next(o for o in self.outputs["outputs"] if o["id"] == "poster")
        self.assertEqual(poster["consumers"], ["queue"])
        self.assertEqual([q["samples"] for q in self.outputs["quality"]], [64, 256, 1024])

    def test_look(self) -> None:
        self.assertEqual(self.look["toneMapping"], "agx")

    def test_textures_exist_for_families(self) -> None:
        with (ROOT / "shared" / "materials" / "materials.json").open(encoding="utf-8") as f:
            lib = json.load(f)
        for fam in lib["families"]:
            if fam["texture"] is not None:
                self.assertEqual(self.assets[fam["texture"]]["kind"], "texture", fam["id"])


class ManifestTests(unittest.TestCase):
    def test_manifest_is_clean(self) -> None:
        self.assertEqual(fetch_assets.check_manifest(fetch_assets.load_manifest()), [])

    def test_bad_host_and_license_are_caught(self) -> None:
        m = {
            "allowedHosts": ["dl.polyhaven.org"],
            "assets": [{
                "id": "x", "license": "CC-BY-4.0",
                "variants": {"booth": {"url": "https://evil.example/x.hdr", "format": "hdr", "sha256": None}},
            }],
        }
        errs = fetch_assets.check_manifest(m)
        self.assertTrue(any("approvedBy" in e for e in errs))
        self.assertTrue(any("allowedHosts" in e for e in errs))

    def test_unhashed_variants_need_record(self) -> None:
        m = fetch_assets.load_manifest()
        actions = {a for a, *_ in fetch_assets.plan(m, ("booth",), None, record=False)}
        self.assertNotIn("fetch", actions)

    def test_sha256_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f"
            p.write_bytes(b"abc")
            self.assertEqual(
                fetch_assets.sha256_file(p),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            )


if __name__ == "__main__":
    unittest.main()
