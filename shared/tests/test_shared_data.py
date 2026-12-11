"""Checks presets and the asset manifest, and their cross-references. Stdlib only.

Run: python -m unittest discover -s shared/tests (or pytest shared/tests).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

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
            set(ids), {"studio_white", "studio_soft", "studio_dark", "workshop", "outdoor_overcast", "studio_night"}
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
        self.assertEqual(self.look["toneMapping"], "pbr_neutral")  # ADR 0009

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
        m = {
            "allowedHosts": ["dl.polyhaven.org"],
            "assets": [{
                "id": "x", "license": "CC0-1.0",
                "variants": {"booth": {"url": "https://dl.polyhaven.org/x.hdr", "format": "hdr", "sha256": None}},
            }],
        }
        actions = [a for a, *_ in fetch_assets.plan(m, ("booth",), None, record=False)]
        self.assertEqual(actions, ["skip-no-hash"])
        actions = [a for a, *_ in fetch_assets.plan(m, ("booth",), None, record=True)]
        self.assertEqual(actions, ["fetch"])

    def test_verified_entries_are_complete(self) -> None:
        m = fetch_assets.load_manifest()
        hosts = set(m["allowedHosts"])
        for a in m["assets"]:
            if not a.get("verified"):
                continue
            with self.subTest(asset=a["id"]):
                self.assertEqual(a["license"], "CC0-1.0")
                self.assertTrue(a["sourceId"] and a["page"] and a.get("licenseUrl"))
                self.assertEqual(urlparse(a["page"]).scheme, "https")
                self.assertEqual(set(a["variants"]), {"booth", "queue"})
                for v in a["variants"].values():
                    self.assertIsNotNone(v["url"])
                    self.assertIn(urlparse(v["url"]).hostname, hosts)
                    self.assertRegex(v["sha256"] or "", r"^[0-9a-f]{64}$")
                    self.assertIsInstance(v["bytes"], int)
                    self.assertTrue(0 < v["bytes"] <= fetch_assets.MAX_BYTES)
                if a["kind"] == "texture":
                    self.assertEqual(set(a["maps"]), {"color", "roughness", "normal"})
                    self.assertIn(a["grainAxis"], ("u", "v", None))
                    self.assertIn(a["tint"], ("none", "family"))  # shared/materials/WOOD.md

    def test_every_asset_is_verified_and_documented(self) -> None:
        doc = (ROOT / "shared" / "assets" / "ASSETS.md").read_text(encoding="utf-8")
        for a in fetch_assets.load_manifest()["assets"]:
            self.assertTrue(a.get("verified"), a["id"])
            self.assertIn(f"`{a['id']}`", doc)

    def test_material_textures_are_verified(self) -> None:
        with (ROOT / "shared" / "materials" / "materials.json").open(encoding="utf-8") as f:
            lib = json.load(f)
        assets = {a["id"]: a for a in fetch_assets.load_manifest()["assets"]}
        woods = [fam for fam in lib["families"] if fam["texture"] is not None]
        self.assertEqual(len(woods), 8)
        for fam in woods:
            self.assertTrue(assets[fam["texture"]]["verified"], fam["id"])

    def test_redirects_off_allowed_hosts_are_refused(self) -> None:
        handler = fetch_assets._HostCheckingRedirects({"ambientcg.com"})
        req = urllib.request.Request("https://ambientcg.com/get?file=x.zip")
        for bad in ("https://evil.example/x.zip", "http://ambientcg.com/x.zip"):
            with self.assertRaises(fetch_assets.AssetError):
                handler.redirect_request(req, None, 302, "Found", {}, bad)
        ok = handler.redirect_request(req, None, 302, "Found", {}, "https://ambientcg.com/y.zip")
        self.assertEqual(ok.full_url, "https://ambientcg.com/y.zip")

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
